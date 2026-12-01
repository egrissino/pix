from fastapi import APIRouter

from server.api.assets import AssetIds
from server.api.deps import CurrentAuth, Db, Jobs
from server.db import Params
from server.lifecycle import purge_assets, schedule_file_deletion
from server.schemas import CamelModel

router = APIRouter(prefix="/trash", tags=["trash"])


class RestoreAssets(CamelModel):
    ids: AssetIds


def _count(status: str) -> int:
    return int(status.split()[-1])


@router.post("/restore/assets")
async def restore_assets(body: RestoreAssets, auth: CurrentAuth, db: Db) -> dict:
    status = await db.execute(
        "UPDATE assets SET deleted_at = NULL, updated_at = now() "
        "WHERE id = ANY($1::uuid[]) AND owner_id = $2 AND deleted_at IS NOT NULL AND NOT is_offline",
        body.ids, auth.user_id,
    )
    return {"count": _count(status)}


@router.post("/restore")
async def restore_all(auth: CurrentAuth, db: Db) -> dict:
    status = await db.execute(
        "UPDATE assets SET deleted_at = NULL, updated_at = now() "
        "WHERE owner_id = $1 AND deleted_at IS NOT NULL AND NOT is_offline",
        auth.user_id,
    )
    return {"count": _count(status)}


@router.post("/empty")
async def empty_trash(auth: CurrentAuth, db: Db, jobs: Jobs) -> dict:
    async with db.acquire() as conn, conn.transaction():
        result = await purge_assets(conn, "a.owner_id = $1 AND a.deleted_at IS NOT NULL", Params(auth.user_id))
    await schedule_file_deletion(jobs, result.paths)
    return {"count": result.count}
