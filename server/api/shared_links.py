import io
import secrets
from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

import asyncpg
import segno
from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import Field, StringConstraints

from server.api.albums import album_response, fetch_album
from server.api.deps import (
    CurrentAuth,
    CurrentRequester,
    Db,
    load_shared_link,
    share_cookie_name,
    share_key_from,
    share_password_token,
)
from server.auth import hash_password, verify_password
from server.schemas import CamelModel

router = APIRouter(prefix="/shared-links", tags=["shared-links"])

LINK_KEY_BYTES = 32
Description = Annotated[str, StringConstraints(max_length=2000)]
Password = Annotated[str, StringConstraints(max_length=1024)]

LINK_SELECT = """
SELECT sl.*, al.name AS album_name, owner.name AS owner_name,
       CASE WHEN sl.type = 'ALBUM'
            THEN (SELECT count(*) FROM album_assets aa JOIN assets a ON a.id = aa.asset_id
                  WHERE aa.album_id = sl.album_id AND a.deleted_at IS NULL)
            ELSE (SELECT count(*) FROM shared_link_assets sla JOIN assets a ON a.id = sla.asset_id
                  WHERE sla.link_id = sl.id AND a.deleted_at IS NULL)
       END AS asset_count,
       CASE WHEN sl.type = 'ALBUM'
            THEN coalesce(al.thumbnail_asset_id,
                          (SELECT aa.asset_id FROM album_assets aa JOIN assets a ON a.id = aa.asset_id
                           WHERE aa.album_id = sl.album_id AND a.deleted_at IS NULL
                           ORDER BY a.local_date_time DESC LIMIT 1))
            ELSE (SELECT sla.asset_id FROM shared_link_assets sla JOIN assets a ON a.id = sla.asset_id
                  WHERE sla.link_id = sl.id AND a.deleted_at IS NULL ORDER BY a.local_date_time DESC LIMIT 1)
       END AS cover_asset_id
FROM shared_links sl
JOIN users owner ON owner.id = sl.owner_id
LEFT JOIN albums al ON al.id = sl.album_id
"""


class CreateSharedLink(CamelModel):
    type: Literal["ALBUM", "INDIVIDUAL"]
    album_id: UUID | None = None
    asset_ids: list[UUID] = Field(default_factory=list, max_length=10_000)
    description: Description = ""
    password: Password | None = None
    expires_at: datetime | None = None
    allow_download: bool = True
    show_metadata: bool = True


class UpdateSharedLink(CamelModel):
    description: Description | None = None
    password: Password | None = None
    expires_at: datetime | None = None
    allow_download: bool | None = None
    show_metadata: bool | None = None


class SharedLinkLogin(CamelModel):
    password: Password


def link_response(row: asyncpg.Record, *, for_owner: bool) -> dict:
    response = {
        "id": str(row["id"]),
        "type": row["type"],
        "description": row["description"],
        "albumId": str(row["album_id"]) if row["album_id"] else None,
        "albumName": row["album_name"],
        "ownerName": row["owner_name"],
        "assetCount": row["asset_count"],
        "coverAssetId": str(row["cover_asset_id"]) if row["cover_asset_id"] else None,
        "expiresAt": row["expires_at"].isoformat() if row["expires_at"] else None,
        "allowDownload": row["allow_download"],
        "showMetadata": row["show_metadata"],
        "hasPassword": row["password_hash"] is not None,
        "createdAt": row["created_at"].isoformat(),
    }
    if for_owner:
        response["key"] = row["key"]
    return response


async def _owned_link(db: asyncpg.Pool, auth: CurrentAuth, link_id: UUID) -> asyncpg.Record:
    row = await db.fetchrow(f"{LINK_SELECT} WHERE sl.id = $1 AND sl.owner_id = $2", link_id, auth.user_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Shared link not found")
    return row


@router.get("")
async def list_links(auth: CurrentAuth, db: Db) -> list[dict]:
    rows = await db.fetch(f"{LINK_SELECT} WHERE sl.owner_id = $1 ORDER BY sl.created_at DESC", auth.user_id)
    return [link_response(row, for_owner=True) for row in rows]


@router.post("", status_code=201)
async def create_link(body: CreateSharedLink, auth: CurrentAuth, db: Db) -> dict:
    if body.type == "ALBUM":
        if body.album_id is None:
            raise HTTPException(status_code=400, detail="albumId is required for album links")
        owns_album = await db.fetchval(
            "SELECT EXISTS (SELECT 1 FROM albums WHERE id = $1 AND owner_id = $2)", body.album_id, auth.user_id
        )
        if not owns_album:
            raise HTTPException(status_code=404, detail="Album not found")
    elif not body.asset_ids:
        raise HTTPException(status_code=400, detail="assetIds is required for individual links")

    async with db.acquire() as conn, conn.transaction():
        if body.type == "INDIVIDUAL":
            owned = await conn.fetchval(
                "SELECT count(*) FROM assets WHERE id = ANY($1::uuid[]) AND owner_id = $2", body.asset_ids, auth.user_id
            )
            if owned != len(set(body.asset_ids)):
                raise HTTPException(status_code=400, detail="You can only share your own assets")
        link_id = await conn.fetchval(
            "INSERT INTO shared_links (key, owner_id, type, album_id, description, password_hash, expires_at, "
            "allow_download, show_metadata) VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9) RETURNING id",
            secrets.token_urlsafe(LINK_KEY_BYTES), auth.user_id, body.type,
            body.album_id if body.type == "ALBUM" else None, body.description,
            hash_password(body.password) if body.password else None, body.expires_at,
            body.allow_download, body.show_metadata,
        )
        if body.type == "INDIVIDUAL":
            await conn.execute(
                "INSERT INTO shared_link_assets (link_id, asset_id) SELECT $1, unnest($2::uuid[]) ON CONFLICT DO NOTHING",
                link_id, list(set(body.asset_ids)),
            )
    return link_response(await _owned_link(db, auth, link_id), for_owner=True)


@router.get("/me")
async def my_link(requester: CurrentRequester, db: Db) -> dict:
    if requester.share is None:
        raise HTTPException(status_code=400, detail="Missing share key")
    row = await db.fetchrow(f"{LINK_SELECT} WHERE sl.id = $1", requester.share.link_id)
    response = link_response(row, for_owner=False)
    if row["album_id"]:
        album = album_response(await fetch_album(db, requester, row["album_id"]), None)
        response["album"] = album | {"albumUsers": [], "owner": {"name": album["owner"]["name"]}}
    return response


@router.post("/login")
async def login_to_link(body: SharedLinkLogin, request: Request, response: Response) -> dict:
    key = share_key_from(request)
    if key is None:
        raise HTTPException(status_code=400, detail="Missing share key")
    link = await load_shared_link(request, key)
    if link["password_hash"] is None:
        return {"successful": True}
    if not verify_password(link["password_hash"], body.password):
        raise HTTPException(status_code=401, detail="Wrong password")
    response.set_cookie(
        share_cookie_name(link["id"]), share_password_token(link["key"], link["password_hash"]),
        httponly=True, samesite="lax", secure=request.url.scheme == "https", path="/",
        max_age=7 * 24 * 60 * 60,
    )
    return {"successful": True}


@router.patch("/{link_id}")
async def update_link(link_id: UUID, body: UpdateSharedLink, auth: CurrentAuth, db: Db) -> dict:
    await _owned_link(db, auth, link_id)
    changes = body.model_fields_set
    assignments, values = [], [link_id]
    for field, column in [("description", "description"), ("allow_download", "allow_download"),
                          ("show_metadata", "show_metadata"), ("expires_at", "expires_at")]:
        if field in changes and (getattr(body, field) is not None or field == "expires_at"):
            values.append(getattr(body, field))
            assignments.append(f"{column} = ${len(values)}")
    if "password" in changes:
        values.append(hash_password(body.password) if body.password else None)
        assignments.append(f"password_hash = ${len(values)}")
    if assignments:
        await db.execute(f"UPDATE shared_links SET {', '.join(assignments)} WHERE id = $1", *values)
    return link_response(await _owned_link(db, auth, link_id), for_owner=True)


@router.delete("/{link_id}", status_code=204)
async def delete_link(link_id: UUID, auth: CurrentAuth, db: Db) -> None:
    await _owned_link(db, auth, link_id)
    await db.execute("DELETE FROM shared_links WHERE id = $1", link_id)


@router.get("/{link_id}")
async def get_link(link_id: UUID, auth: CurrentAuth, db: Db) -> dict:
    return link_response(await _owned_link(db, auth, link_id), for_owner=True)



@router.get("/{link_id}/qr.svg")
async def link_qr_code(link_id: UUID, request: Request, auth: CurrentAuth, db: Db) -> Response:
    link = await _owned_link(db, auth, link_id)
    url = f"{str(request.base_url).rstrip('/')}/share/{link['key']}"
    buffer = io.BytesIO()
    segno.make(url, error="m").save(buffer, kind="svg", scale=6, border=2, xmldecl=False, svgns=True)
    return Response(buffer.getvalue(), media_type="image/svg+xml", headers={"Cache-Control": "private, max-age=3600"})
