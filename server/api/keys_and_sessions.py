from uuid import UUID

import asyncpg
from fastapi import APIRouter, HTTPException

from server.api.deps import CurrentAuth, Db
from server.auth import hash_secret, new_secret
from server.schemas import CamelModel, Name

router = APIRouter(tags=["api-keys", "sessions"])


class CreateApiKey(CamelModel):
    name: Name = "API Key"


def _api_key_response(row: asyncpg.Record) -> dict:
    return {
        "id": str(row["id"]),
        "name": row["name"],
        "permissions": row["permissions"],
        "createdAt": row["created_at"].isoformat(),
        "updatedAt": row["updated_at"].isoformat(),
    }


@router.post("/api-keys", status_code=201)
async def create_api_key(body: CreateApiKey, auth: CurrentAuth, db: Db) -> dict:
    secret = new_secret()
    row = await db.fetchrow(
        "INSERT INTO api_keys (user_id, name, key_hash, permissions) VALUES ($1, $2, $3, '{all}') "
        "RETURNING id, name, permissions, created_at, updated_at",
        auth.user_id, body.name, hash_secret(secret),
    )
    return {"secret": secret, "apiKey": _api_key_response(row)}


@router.get("/api-keys")
async def list_api_keys(auth: CurrentAuth, db: Db) -> list[dict]:
    rows = await db.fetch(
        "SELECT id, name, permissions, created_at, updated_at FROM api_keys WHERE user_id = $1 ORDER BY created_at",
        auth.user_id,
    )
    return [_api_key_response(row) for row in rows]


@router.delete("/api-keys/{key_id}", status_code=204)
async def delete_api_key(key_id: UUID, auth: CurrentAuth, db: Db) -> None:
    if await db.execute("DELETE FROM api_keys WHERE id = $1 AND user_id = $2", key_id, auth.user_id) == "DELETE 0":
        raise HTTPException(status_code=404, detail="API key not found")


@router.get("/sessions")
async def list_sessions(auth: CurrentAuth, db: Db) -> list[dict]:
    rows = await db.fetch(
        "SELECT id, device_type, device_os, created_at, updated_at FROM sessions WHERE user_id = $1 "
        "ORDER BY created_at DESC",
        auth.user_id,
    )
    return [
        {
            "id": str(row["id"]),
            "deviceType": row["device_type"],
            "deviceOS": row["device_os"],
            "current": row["id"] == auth.session_id,
            "createdAt": row["created_at"].isoformat(),
            "updatedAt": row["updated_at"].isoformat(),
        }
        for row in rows
    ]


@router.delete("/sessions/{session_id}", status_code=204)
async def delete_session(session_id: UUID, auth: CurrentAuth, db: Db) -> None:
    if await db.execute("DELETE FROM sessions WHERE id = $1 AND user_id = $2", session_id, auth.user_id) == "DELETE 0":
        raise HTTPException(status_code=404, detail="Session not found")
