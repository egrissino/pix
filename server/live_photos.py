from datetime import timedelta
from pathlib import PurePosixPath
from uuid import UUID

import asyncpg

MAX_FALLBACK_VIDEO_MS = 5_000
MAX_FALLBACK_SKEW = timedelta(seconds=3)
EDITED_SUFFIXES = ("_edited",)

ROW_COLUMNS = (
    "a.id, a.owner_id, a.type, a.library_id, a.original_path, a.original_file_name, a.taken_at, a.duration_ms, "
    "a.deleted_at, a.metadata_extracted_at, e.live_photo_cid"
)
UNPAIRED = (
    "((a.type = 'IMAGE' AND a.live_photo_video_id IS NULL) OR "
    "(a.type = 'VIDEO' AND NOT EXISTS (SELECT 1 FROM assets still WHERE still.live_photo_video_id = a.id)))"
)


def pair_stem(file_name: str) -> str:
    stem = PurePosixPath(file_name).stem.lower()
    for suffix in EDITED_SUFFIXES:
        if stem.endswith(suffix):
            stem = stem[: -len(suffix)]
    return stem


def _lock_keys(row: asyncpg.Record) -> list[str]:
    stem = pair_stem(row["original_file_name"])
    if row["library_id"]:
        folder = str(PurePosixPath(row["original_path"]).parent)
        keys = [f"live:{row['library_id']}:{folder}:{stem}"]
    else:
        keys = [f"live:{row['owner_id']}:upload:{stem}"]
    if row["live_photo_cid"]:
        keys.append(f"live:{row['owner_id']}:cid:{row['live_photo_cid']}")
    return sorted(keys)


async def _partner_by_cid(conn: asyncpg.Connection, row: asyncpg.Record, other_type: str) -> asyncpg.Record | None:
    if not row["live_photo_cid"]:
        return None
    return await conn.fetchrow(
        f"SELECT {ROW_COLUMNS} FROM assets a JOIN asset_exif e ON e.asset_id = a.id "
        f"WHERE a.owner_id = $1 AND a.type = $2 AND e.live_photo_cid = $3 AND a.id <> $4 "
        f"AND a.deleted_at IS NULL AND {UNPAIRED} ORDER BY a.created_at LIMIT 1",
        row["owner_id"], other_type, row["live_photo_cid"], row["id"],
    )


async def _partner_by_name(conn: asyncpg.Connection, row: asyncpg.Record, other_type: str) -> asyncpg.Record | None:
    stem = pair_stem(row["original_file_name"])
    if row["library_id"]:
        folder = str(PurePosixPath(row["original_path"]).parent)
        candidates = await conn.fetch(
            f"SELECT {ROW_COLUMNS} FROM assets a LEFT JOIN asset_exif e ON e.asset_id = a.id "
            f"WHERE a.library_id = $1 AND a.type = $2 AND a.id <> $3 AND a.deleted_at IS NULL "
            f"AND a.metadata_extracted_at IS NOT NULL AND a.original_path LIKE $4 AND {UNPAIRED}",
            row["library_id"], other_type, row["id"], folder.replace("%", r"\%").replace("_", r"\_") + "/%",
        )
        candidates = [item for item in candidates if str(PurePosixPath(item["original_path"]).parent) == folder]
    else:
        candidates = await conn.fetch(
            f"SELECT {ROW_COLUMNS} FROM assets a LEFT JOIN asset_exif e ON e.asset_id = a.id "
            f"WHERE a.owner_id = $1 AND a.library_id IS NULL AND a.type = $2 AND a.id <> $3 AND a.deleted_at IS NULL "
            f"AND a.metadata_extracted_at IS NOT NULL AND a.taken_at BETWEEN $4 AND $5 AND {UNPAIRED}",
            row["owner_id"], other_type, row["id"], row["taken_at"] - MAX_FALLBACK_SKEW, row["taken_at"] + MAX_FALLBACK_SKEW,
        )
    matches = [item for item in candidates if pair_stem(item["original_file_name"]) == stem]
    for item in matches:
        video = item if other_type == "VIDEO" else row
        if video["duration_ms"] is not None and video["duration_ms"] <= MAX_FALLBACK_VIDEO_MS:
            return item
    return None


async def link_live_photo(db: asyncpg.Pool, asset_id: UUID) -> UUID | None:
    async with db.acquire() as conn, conn.transaction():
        row = await conn.fetchrow(
            f"SELECT {ROW_COLUMNS}, a.live_photo_video_id FROM assets a "
            f"LEFT JOIN asset_exif e ON e.asset_id = a.id WHERE a.id = $1",
            asset_id,
        )
        if row is None or row["deleted_at"] is not None or row["live_photo_video_id"] is not None:
            return None
        for key in _lock_keys(row):
            await conn.execute("SELECT pg_advisory_xact_lock(hashtextextended($1, 0))", key)
        if row["type"] == "VIDEO" and await conn.fetchval(
            "SELECT EXISTS (SELECT 1 FROM assets WHERE live_photo_video_id = $1)", asset_id
        ):
            return None
        other_type = "VIDEO" if row["type"] == "IMAGE" else "IMAGE"
        partner = await _partner_by_cid(conn, row, other_type) or await _partner_by_name(conn, row, other_type)
        if partner is None:
            return None
        still, video = (row, partner) if row["type"] == "IMAGE" else (partner, row)
        await conn.execute(
            "UPDATE assets SET live_photo_video_id = $2, updated_at = now() WHERE id = $1", still["id"], video["id"]
        )
        await conn.execute("UPDATE assets SET visibility = 'hidden', updated_at = now() WHERE id = $1", video["id"])
        return still["id"]
