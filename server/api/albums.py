import json
from typing import Annotated, Literal
from uuid import UUID

import asyncpg
from fastapi import APIRouter, HTTPException
from pydantic import Field, StringConstraints

from server.access import Requester, album_access_clause, readable_asset_clause
from server.api.assets import AssetIds
from server.api.deps import CurrentAuth, CurrentRequester, Db
from server.db import Params
from server.schemas import CamelModel

router = APIRouter(prefix="/albums", tags=["albums"])

AlbumName = Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)]
Description = Annotated[str, StringConstraints(max_length=10_000)]
Role = Literal["editor", "viewer"]

ALBUM_SELECT = """
SELECT al.id, al.owner_id, al.name, al.description, al.created_at, al.updated_at,
       owner.name AS owner_name, owner.email AS owner_email,
       stats.asset_count, stats.start_date, stats.end_date,
       coalesce(al.thumbnail_asset_id, cover.asset_id) AS cover_asset_id,
       members.album_users,
       EXISTS (SELECT 1 FROM shared_links sl WHERE sl.album_id = al.id) AS has_shared_link
FROM albums al
JOIN users owner ON owner.id = al.owner_id
LEFT JOIN LATERAL (
  SELECT count(*) AS asset_count, min(a.local_date_time) AS start_date, max(a.local_date_time) AS end_date
  FROM album_assets aa JOIN assets a ON a.id = aa.asset_id
  WHERE aa.album_id = al.id AND a.deleted_at IS NULL
) stats ON true
LEFT JOIN LATERAL (
  SELECT aa.asset_id FROM album_assets aa JOIN assets a ON a.id = aa.asset_id
  WHERE aa.album_id = al.id AND a.deleted_at IS NULL ORDER BY a.local_date_time DESC LIMIT 1
) cover ON true
LEFT JOIN LATERAL (
  SELECT coalesce(json_agg(json_build_object('userId', u.id, 'name', u.name, 'email', u.email, 'role', au.role)
                           ORDER BY u.name), '[]') AS album_users
  FROM album_users au JOIN users u ON u.id = au.user_id WHERE au.album_id = al.id
) members ON true
"""


class AlbumUserInput(CamelModel):
    user_id: UUID
    role: Role = "editor"


class CreateAlbum(CamelModel):
    album_name: AlbumName
    description: Description = ""
    asset_ids: list[UUID] = Field(default_factory=list, max_length=10_000)
    album_users: list[AlbumUserInput] = Field(default_factory=list, max_length=200)


class UpdateAlbum(CamelModel):
    album_name: AlbumName | None = None
    description: Description | None = None
    album_thumbnail_asset_id: UUID | None = None


class AlbumAssets(CamelModel):
    ids: AssetIds


class AddAlbumUsers(CamelModel):
    album_users: list[AlbumUserInput] = Field(min_length=1, max_length=200)


class UpdateAlbumUser(CamelModel):
    role: Role


def album_response(row: asyncpg.Record, viewer_id: UUID | None) -> dict:
    album_users = json.loads(row["album_users"])
    my_role = "owner" if row["owner_id"] == viewer_id else next(
        (member["role"] for member in album_users if member["userId"] == str(viewer_id)), "viewer"
    )
    return {
        "id": str(row["id"]),
        "albumName": row["name"],
        "description": row["description"],
        "ownerId": str(row["owner_id"]),
        "owner": {"id": str(row["owner_id"]), "name": row["owner_name"], "email": row["owner_email"]},
        "albumThumbnailAssetId": str(row["cover_asset_id"]) if row["cover_asset_id"] else None,
        "assetCount": row["asset_count"],
        "startDate": row["start_date"].isoformat() if row["start_date"] else None,
        "endDate": row["end_date"].isoformat() if row["end_date"] else None,
        "albumUsers": album_users,
        "shared": bool(album_users) or row["has_shared_link"],
        "hasSharedLink": row["has_shared_link"],
        "role": my_role,
        "createdAt": row["created_at"].isoformat(),
        "updatedAt": row["updated_at"].isoformat(),
    }


async def fetch_album(db: asyncpg.Pool, requester: Requester, album_id: UUID) -> asyncpg.Record:
    params = Params(album_id)
    if requester.share:
        if requester.share.album_id != album_id:
            raise HTTPException(status_code=404, detail="Album not found")
        condition = "true"
    else:
        condition = album_access_clause(requester.user_id, params)
    row = await db.fetchrow(f"{ALBUM_SELECT} WHERE al.id = $1 AND {condition}", *params.values)
    if row is None:
        raise HTTPException(status_code=404, detail="Album not found")
    return row


async def require_album_role(db: asyncpg.Pool, auth: CurrentAuth, album_id: UUID, *, owner: bool = False) -> None:
    params = Params(album_id)
    condition = f"al.owner_id = {params.add(auth.user_id)}" if owner else album_access_clause(auth.user_id, params, editor=True)
    if await db.fetchval(f"SELECT EXISTS (SELECT 1 FROM albums al WHERE al.id = $1 AND {condition})", *params.values):
        return
    await fetch_album(db, Requester(auth=auth), album_id)
    raise HTTPException(status_code=403, detail="Not allowed to change this album")


async def _add_assets(conn: asyncpg.Connection, auth: CurrentAuth, album_id: UUID, asset_ids: list[UUID]) -> list[dict]:
    params = Params(asset_ids)
    readable = {
        row["id"]
        for row in await conn.fetch(
            f"SELECT a.id FROM assets a WHERE a.id = ANY($1::uuid[]) AND {readable_asset_clause(Requester(auth=auth), params)}",
            *params.values,
        )
    }
    inserted = {
        row["asset_id"]
        for row in await conn.fetch(
            "INSERT INTO album_assets (album_id, asset_id, added_by) SELECT $1, unnest($2::uuid[]), $3 "
            "ON CONFLICT DO NOTHING RETURNING asset_id",
            album_id, list(readable), auth.user_id,
        )
    }
    await conn.execute("UPDATE albums SET updated_at = now() WHERE id = $1", album_id)
    results = []
    for asset_id in asset_ids:
        if asset_id in inserted:
            results.append({"id": str(asset_id), "success": True})
        else:
            results.append({"id": str(asset_id), "success": False, "error": "duplicate" if asset_id in readable else "no_permission"})
    return results


async def _check_users_exist(conn: asyncpg.Connection, owner_id: UUID, users: list[AlbumUserInput]) -> None:
    user_ids = [member.user_id for member in users]
    if owner_id in user_ids:
        raise HTTPException(status_code=400, detail="The owner cannot be added as a member")
    found = await conn.fetchval("SELECT count(*) FROM users WHERE id = ANY($1::uuid[]) AND deleted_at IS NULL", user_ids)
    if found != len(set(user_ids)):
        raise HTTPException(status_code=400, detail="Unknown user")


@router.get("")
async def list_albums(auth: CurrentAuth, db: Db, shared: bool | None = None) -> list[dict]:
    params = Params()
    if shared is True:
        user = params.add(auth.user_id)
        condition = (
            f"(EXISTS (SELECT 1 FROM album_users au WHERE au.album_id = al.id AND au.user_id = {user}) "
            f"OR (al.owner_id = {user} AND (EXISTS (SELECT 1 FROM album_users au WHERE au.album_id = al.id) "
            f"OR EXISTS (SELECT 1 FROM shared_links sl WHERE sl.album_id = al.id))))"
        )
    elif shared is False:
        condition = f"al.owner_id = {params.add(auth.user_id)}"
    else:
        condition = album_access_clause(auth.user_id, params)
    rows = await db.fetch(f"{ALBUM_SELECT} WHERE {condition} ORDER BY al.updated_at DESC", *params.values)
    return [album_response(row, auth.user_id) for row in rows]


@router.post("", status_code=201)
async def create_album(body: CreateAlbum, auth: CurrentAuth, db: Db) -> dict:
    async with db.acquire() as conn, conn.transaction():
        if body.album_users:
            await _check_users_exist(conn, auth.user_id, body.album_users)
        album_id = await conn.fetchval(
            "INSERT INTO albums (owner_id, name, description) VALUES ($1, $2, $3) RETURNING id",
            auth.user_id, body.album_name, body.description,
        )
        if body.asset_ids:
            await _add_assets(conn, auth, album_id, body.asset_ids)
        for member in body.album_users:
            await conn.execute(
                "INSERT INTO album_users (album_id, user_id, role) VALUES ($1, $2, $3)", album_id, member.user_id, member.role
            )
    return album_response(await fetch_album(db, Requester(auth=auth), album_id), auth.user_id)


@router.get("/{album_id}")
async def get_album(album_id: UUID, requester: CurrentRequester, db: Db) -> dict:
    return album_response(await fetch_album(db, requester, album_id), requester.user_id)


@router.patch("/{album_id}")
async def update_album(album_id: UUID, body: UpdateAlbum, auth: CurrentAuth, db: Db) -> dict:
    await require_album_role(db, auth, album_id, owner=True)
    if body.album_thumbnail_asset_id and not await db.fetchval(
        "SELECT EXISTS (SELECT 1 FROM album_assets WHERE album_id = $1 AND asset_id = $2)", album_id, body.album_thumbnail_asset_id
    ):
        raise HTTPException(status_code=400, detail="Cover must be an asset in the album")
    await db.execute(
        "UPDATE albums SET name = coalesce($2, name), description = coalesce($3, description), "
        "thumbnail_asset_id = coalesce($4, thumbnail_asset_id), updated_at = now() WHERE id = $1",
        album_id, body.album_name, body.description, body.album_thumbnail_asset_id,
    )
    return album_response(await fetch_album(db, Requester(auth=auth), album_id), auth.user_id)


@router.delete("/{album_id}", status_code=204)
async def delete_album(album_id: UUID, auth: CurrentAuth, db: Db) -> None:
    await require_album_role(db, auth, album_id, owner=True)
    await db.execute("DELETE FROM albums WHERE id = $1", album_id)


@router.put("/{album_id}/assets")
async def add_assets(album_id: UUID, body: AlbumAssets, auth: CurrentAuth, db: Db) -> list[dict]:
    await require_album_role(db, auth, album_id)
    async with db.acquire() as conn, conn.transaction():
        return await _add_assets(conn, auth, album_id, body.ids)


@router.delete("/{album_id}/assets")
async def remove_assets(album_id: UUID, body: AlbumAssets, auth: CurrentAuth, db: Db) -> list[dict]:
    await require_album_role(db, auth, album_id)
    removed = {
        row["asset_id"]
        for row in await db.fetch(
            "DELETE FROM album_assets WHERE album_id = $1 AND asset_id = ANY($2::uuid[]) RETURNING asset_id",
            album_id, body.ids,
        )
    }
    await db.execute(
        "UPDATE albums SET updated_at = now(), thumbnail_asset_id = CASE WHEN thumbnail_asset_id = ANY($2::uuid[]) "
        "THEN NULL ELSE thumbnail_asset_id END WHERE id = $1",
        album_id, list(removed),
    )
    return [{"id": str(asset_id), "success": asset_id in removed} for asset_id in body.ids]


@router.put("/{album_id}/users")
async def add_users(album_id: UUID, body: AddAlbumUsers, auth: CurrentAuth, db: Db) -> dict:
    await require_album_role(db, auth, album_id, owner=True)
    async with db.acquire() as conn, conn.transaction():
        await _check_users_exist(conn, auth.user_id, body.album_users)
        for member in body.album_users:
            await conn.execute(
                "INSERT INTO album_users (album_id, user_id, role) VALUES ($1, $2, $3) "
                "ON CONFLICT (album_id, user_id) DO UPDATE SET role = EXCLUDED.role",
                album_id, member.user_id, member.role,
            )
    return album_response(await fetch_album(db, Requester(auth=auth), album_id), auth.user_id)


@router.put("/{album_id}/user/{user_id}", status_code=204)
async def update_user_role(album_id: UUID, user_id: UUID, body: UpdateAlbumUser, auth: CurrentAuth, db: Db) -> None:
    await require_album_role(db, auth, album_id, owner=True)
    await db.execute("UPDATE album_users SET role = $3 WHERE album_id = $1 AND user_id = $2", album_id, user_id, body.role)


@router.delete("/{album_id}/user/{user_id}", status_code=204)
async def remove_user(album_id: UUID, user_id: UUID, auth: CurrentAuth, db: Db) -> None:
    if user_id != auth.user_id:
        await require_album_role(db, auth, album_id, owner=True)
    await db.execute("DELETE FROM album_users WHERE album_id = $1 AND user_id = $2", album_id, user_id)
