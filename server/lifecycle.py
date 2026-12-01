from collections import defaultdict
from typing import NamedTuple
from uuid import UUID

import asyncpg
from arq import ArqRedis

from server.db import Params

FILE_COLUMNS = ("original_path", "thumbnail_path", "preview_path", "encoded_video_path")


class PurgeResult(NamedTuple):
    count: int
    paths: list[str]


async def purge_assets(conn: asyncpg.Connection, condition: str, params: Params) -> PurgeResult:
    rows = await conn.fetch(
        f"WITH target AS (SELECT a.id, a.live_photo_video_id FROM assets a WHERE {condition}) "
        f"DELETE FROM assets a WHERE a.id IN (SELECT id FROM target UNION "
        f"SELECT live_photo_video_id FROM target WHERE live_photo_video_id IS NOT NULL) "
        f"RETURNING a.owner_id, a.file_size, a.library_id, {', '.join(FILE_COLUMNS)}",
        *params.values,
    )
    freed: dict[UUID, int] = defaultdict(int)
    paths: list[str] = []
    for row in rows:
        external = row["library_id"] is not None
        if not external:
            freed[row["owner_id"]] += row["file_size"]
        paths.extend(
            row[column] for column in FILE_COLUMNS if row[column] and not (external and column == "original_path")
        )
    for owner_id, size in freed.items():
        await conn.execute(
            "UPDATE users SET quota_usage_bytes = greatest(0, quota_usage_bytes - $2) WHERE id = $1", owner_id, size
        )
    return PurgeResult(len(rows), paths)


async def schedule_file_deletion(jobs: ArqRedis, paths: list[str]) -> None:
    if paths:
        await jobs.enqueue_job("delete_files", paths)
