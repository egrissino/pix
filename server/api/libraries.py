from pathlib import Path
from typing import Annotated
from uuid import UUID

import asyncpg
from fastapi import APIRouter, HTTPException
from pydantic import Field, StringConstraints

from server.api.deps import AdminAuth, Db, Jobs, StorageDep
from server.db import Params
from server.lifecycle import purge_assets, schedule_file_deletion
from server.schemas import CamelModel
from server.storage import Storage

router = APIRouter(prefix="/libraries", tags=["libraries"])

LibraryName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
PathText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4096)]

LIBRARY_SELECT = """
SELECT l.*, u.name AS owner_name, u.email AS owner_email,
       (SELECT count(*) FROM assets a WHERE a.library_id = l.id AND NOT a.is_offline) AS asset_count,
       (SELECT count(*) FROM assets a WHERE a.library_id = l.id AND a.is_offline) AS offline_count
FROM libraries l JOIN users u ON u.id = l.owner_id
"""


class LibraryInput(CamelModel):
    name: LibraryName
    owner_id: UUID
    import_paths: list[PathText] = Field(min_length=1, max_length=50)
    exclusion_patterns: list[PathText] = Field(default_factory=list, max_length=100)


def _library_response(row: asyncpg.Record) -> dict:
    return {
        "id": str(row["id"]),
        "name": row["name"],
        "ownerId": str(row["owner_id"]),
        "ownerName": row["owner_name"] or row["owner_email"],
        "importPaths": list(row["import_paths"]),
        "exclusionPatterns": list(row["exclusion_patterns"]),
        "assetCount": row["asset_count"],
        "offlineCount": row["offline_count"],
        "createdAt": row["created_at"].isoformat(),
        "refreshedAt": row["refreshed_at"].isoformat() if row["refreshed_at"] else None,
    }


def _validated_paths(storage: Storage, paths: list[str]) -> list[str]:
    allowed = ", ".join(str(root) for root in storage.external_roots) or "none configured"
    cleaned = []
    for text in dict.fromkeys(paths):
        path = Path(text)
        if not path.is_absolute() or not storage.is_external(path):
            raise HTTPException(status_code=400, detail=f"{text} is outside the allowed library folders ({allowed})")
        if not path.is_dir():
            raise HTTPException(status_code=400, detail=f"{text} is not a folder the server can read")
        cleaned.append(str(path.resolve()))
    return cleaned


async def _check_owner(db: asyncpg.Pool, owner_id: UUID) -> None:
    if not await db.fetchval("SELECT EXISTS (SELECT 1 FROM users WHERE id = $1 AND deleted_at IS NULL)", owner_id):
        raise HTTPException(status_code=400, detail="Unknown owner")


async def _fetch(db: asyncpg.Pool, library_id: UUID) -> asyncpg.Record:
    row = await db.fetchrow(f"{LIBRARY_SELECT} WHERE l.id = $1", library_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Library not found")
    return row


@router.get("/roots")
async def allowed_roots(auth: AdminAuth, storage: StorageDep) -> list[str]:
    return [str(root) for root in storage.external_roots]


@router.get("")
async def list_libraries(auth: AdminAuth, db: Db) -> list[dict]:
    return [_library_response(row) for row in await db.fetch(f"{LIBRARY_SELECT} ORDER BY l.created_at")]


@router.post("", status_code=201)
async def create_library(body: LibraryInput, auth: AdminAuth, db: Db, jobs: Jobs, storage: StorageDep) -> dict:
    await _check_owner(db, body.owner_id)
    paths = _validated_paths(storage, body.import_paths)
    library_id = await db.fetchval(
        "INSERT INTO libraries (owner_id, name, import_paths, exclusion_patterns) VALUES ($1, $2, $3, $4) RETURNING id",
        body.owner_id, body.name, paths, body.exclusion_patterns,
    )
    await jobs.enqueue_job("scan_library", str(library_id))
    return _library_response(await _fetch(db, library_id))


@router.put("/{library_id}")
async def update_library(library_id: UUID, body: LibraryInput, auth: AdminAuth, db: Db, storage: StorageDep) -> dict:
    current = await _fetch(db, library_id)
    if body.owner_id != current["owner_id"]:
        raise HTTPException(status_code=400, detail="The owner of a library cannot be changed")
    paths = _validated_paths(storage, body.import_paths)
    await db.execute(
        "UPDATE libraries SET name = $2, import_paths = $3, exclusion_patterns = $4, updated_at = now() WHERE id = $1",
        library_id, body.name, paths, body.exclusion_patterns,
    )
    return _library_response(await _fetch(db, library_id))


@router.post("/{library_id}/scan", status_code=202)
async def scan(library_id: UUID, auth: AdminAuth, db: Db, jobs: Jobs) -> dict:
    await _fetch(db, library_id)
    await jobs.enqueue_job("scan_library", str(library_id))
    return {"queued": True}


@router.delete("/{library_id}", status_code=204)
async def delete_library(library_id: UUID, auth: AdminAuth, db: Db, jobs: Jobs) -> None:
    await _fetch(db, library_id)
    async with db.acquire() as conn, conn.transaction():
        result = await purge_assets(conn, "a.library_id = $1", Params(library_id))
        await conn.execute("DELETE FROM libraries WHERE id = $1", library_id)
    await schedule_file_deletion(jobs, result.paths)



