import asyncio
import shutil
from typing import Literal

from fastapi import APIRouter

from server.api.deps import AdminAuth, Db, Jobs, StorageDep
from server.schemas import CamelModel
from server.system_config import SystemConfig, load_config, save_config

router = APIRouter(tags=["admin"])

JobName = Literal["metadata", "thumbnails", "video", "smartSearch", "storageTemplate"]
JOB_TARGETS: dict[str, tuple[str, str]] = {
    "metadata": ("extract_metadata", "metadata_extracted_at IS NULL"),
    "thumbnails": ("generate_thumbnails", "thumbnails_generated_at IS NULL"),
    "video": ("encode_video", "type = 'VIDEO' AND video_processed_at IS NULL"),
    "smartSearch": (
        "encode_clip",
        "thumbnails_generated_at IS NOT NULL AND NOT EXISTS (SELECT 1 FROM smart_search s WHERE s.asset_id = assets.id)",
    ),
    "storageTemplate": ("apply_storage_template", "library_id IS NULL AND original_path LIKE 'upload/%'"),
}
ENQUEUE_BATCH = 500


class JobCommand(CamelModel):
    force: bool = False


@router.get("/server/statistics")
async def statistics(auth: AdminAuth, db: Db) -> dict:
    rows = await db.fetch(
        "SELECT u.id, u.name, u.email, u.quota_size_bytes, u.quota_usage_bytes, "
        "count(a.id) FILTER (WHERE a.type = 'IMAGE') AS photos, count(a.id) FILTER (WHERE a.type = 'VIDEO') AS videos, "
        "coalesce(sum(a.file_size), 0)::bigint AS usage "
        "FROM users u LEFT JOIN assets a ON a.owner_id = u.id WHERE u.deleted_at IS NULL "
        "GROUP BY u.id ORDER BY u.created_at"
    )
    by_user = [
        {
            "userId": str(row["id"]),
            "userName": row["name"] or row["email"],
            "photos": row["photos"],
            "videos": row["videos"],
            "usage": row["usage"],
            "quotaSizeInBytes": row["quota_size_bytes"],
        }
        for row in rows
    ]
    return {
        "photos": sum(user["photos"] for user in by_user),
        "videos": sum(user["videos"] for user in by_user),
        "usage": sum(user["usage"] for user in by_user),
        "usageByUser": by_user,
    }


@router.get("/server/storage")
async def storage_usage(auth: AdminAuth, storage: StorageDep) -> dict:
    usage = await asyncio.to_thread(shutil.disk_usage, storage.root)
    return {
        "diskSize": usage.total,
        "diskUse": usage.used,
        "diskAvailable": usage.free,
        "diskUsagePercentage": round(usage.used / usage.total * 100, 2) if usage.total else 0,
    }


@router.get("/admin/jobs")
async def job_status(auth: AdminAuth, db: Db, jobs: Jobs) -> dict:
    queued = await jobs.zcard("arq:queue")
    in_progress = 0
    async for _ in jobs.scan_iter(match="arq:in-progress:*"):
        in_progress += 1
    pending = {}
    for name, (_, condition) in JOB_TARGETS.items():
        pending[name] = await db.fetchval(f"SELECT count(*) FROM assets WHERE deleted_at IS NULL AND {condition}")
    return {"queued": queued, "active": in_progress, "missing": pending}


@router.post("/admin/jobs/{name}")
async def run_job(name: JobName, body: JobCommand, auth: AdminAuth, db: Db, jobs: Jobs) -> dict:
    function, missing_condition = JOB_TARGETS[name]
    condition = "type = 'VIDEO'" if name == "video" and body.force else ("true" if body.force else missing_condition)
    rows = await db.fetch(f"SELECT id FROM assets WHERE deleted_at IS NULL AND {condition} ORDER BY created_at")
    for start in range(0, len(rows), ENQUEUE_BATCH):
        await asyncio.gather(*(jobs.enqueue_job(function, str(row["id"])) for row in rows[start : start + ENQUEUE_BATCH]))
    return {"queued": len(rows)}


@router.get("/system-config")
async def get_system_config(auth: AdminAuth, db: Db) -> dict:
    return (await load_config(db, fresh=True)).model_dump(by_alias=True)


@router.get("/system-config/defaults")
async def get_default_config(auth: AdminAuth) -> dict:
    return SystemConfig().model_dump(by_alias=True)


@router.put("/system-config")
async def update_system_config(body: SystemConfig, auth: AdminAuth, db: Db) -> dict:
    return (await save_config(db, body)).model_dump(by_alias=True)

