from datetime import date
from typing import Annotated
from uuid import UUID

import asyncpg
from fastapi import APIRouter, HTTPException, Query

from server.access import Requester, album_access_clause, direct_readable_clause
from server.api.deps import CurrentRequester, Db
from server.db import Params
from server.schemas import ASSET_COLUMNS, Visibility
from server.api.assets import shared_asset_response

router = APIRouter(prefix="/timeline", tags=["timeline"])

AlbumId = Annotated[UUID | None, Query(alias="albumId")]
IsFavorite = Annotated[bool | None, Query(alias="isFavorite")]
IsTrashed = Annotated[bool, Query(alias="isTrashed")]


async def _require_album_access(db: asyncpg.Pool, requester: Requester, album_id: UUID) -> None:
    if requester.share:
        if requester.share.album_id != album_id:
            raise HTTPException(status_code=404, detail="Album not found")
        return
    params = Params(album_id)
    allowed = await db.fetchval(
        f"SELECT EXISTS (SELECT 1 FROM albums al WHERE al.id = $1 AND {album_access_clause(requester.user_id, params)})",
        *params.values,
    )
    if not allowed:
        raise HTTPException(status_code=404, detail="Album not found")


async def build_filters(
    db: asyncpg.Pool,
    requester: Requester,
    params: Params,
    *,
    visibility: Visibility,
    is_favorite: bool | None,
    is_trashed: bool,
    album_id: UUID | None,
) -> str:
    if album_id:
        await _require_album_access(db, requester, album_id)
        return (
            f"a.deleted_at IS NULL AND a.visibility <> 'hidden' AND EXISTS (SELECT 1 FROM album_assets aa WHERE aa.asset_id = a.id "
            f"AND aa.album_id = {params.add(album_id)})"
        )
    if requester.share:
        return f"{direct_readable_clause(requester, params, 'a')} AND a.visibility <> 'hidden'"
    clauses = [f"a.owner_id = {params.add(requester.user_id)}"]
    if is_trashed:
        clauses.append("a.deleted_at IS NOT NULL")
    else:
        clauses += ["a.deleted_at IS NULL", f"a.visibility = {params.add(visibility)}"]
    if is_favorite is not None:
        clauses.append(f"a.is_favorite = {params.add(is_favorite)}")
    return " AND ".join(clauses)


@router.get("/buckets")
async def get_buckets(
    requester: CurrentRequester,
    db: Db,
    visibility: Visibility = "timeline",
    is_favorite: IsFavorite = None,
    is_trashed: IsTrashed = False,
    album_id: AlbumId = None,
) -> list[dict]:
    params = Params()
    where = await build_filters(
        db, requester, params, visibility=visibility, is_favorite=is_favorite, is_trashed=is_trashed, album_id=album_id
    )
    rows = await db.fetch(
        f"SELECT date_trunc('month', a.local_date_time) AS bucket, count(*) AS count FROM assets a "
        f"WHERE {where} GROUP BY 1 ORDER BY 1 DESC",
        *params.values,
    )
    return [{"timeBucket": row["bucket"].date().isoformat(), "count": row["count"]} for row in rows]


@router.get("/bucket")
async def get_bucket(
    requester: CurrentRequester,
    db: Db,
    time_bucket: Annotated[date, Query(alias="timeBucket")],
    visibility: Visibility = "timeline",
    is_favorite: IsFavorite = None,
    is_trashed: IsTrashed = False,
    album_id: AlbumId = None,
) -> list[dict]:
    params = Params()
    where = await build_filters(
        db, requester, params, visibility=visibility, is_favorite=is_favorite, is_trashed=is_trashed, album_id=album_id
    )
    start = params.add(time_bucket.replace(day=1))
    rows = await db.fetch(
        f"SELECT {ASSET_COLUMNS} FROM assets a WHERE {where} "
        f"AND a.local_date_time >= {start}::date::timestamp "
        f"AND a.local_date_time < {start}::date::timestamp + interval '1 month' "
        f"ORDER BY a.local_date_time DESC, a.id",
        *params.values,
    )
    return [shared_asset_response(row, requester, with_exif=False) for row in rows]
