import asyncio
import errno
import hashlib
import os
import shutil
from datetime import UTC, datetime
from pathlib import Path
from typing import NamedTuple
from uuid import UUID, uuid4

import asyncpg

from server.media.types import MediaType
from server.storage import Storage

HASH_CHUNK_BYTES = 1024 * 1024


class QuotaExceeded(Exception):
    pass


class IngestResult(NamedTuple):
    asset_id: UUID
    created: bool


class OriginalFile(NamedTuple):
    path: Path
    checksum: bytes
    size: int
    file_name: str
    media_type: MediaType
    created_at: datetime
    modified_at: datetime
    device_id: str
    device_asset_id: str


def file_sha1(path: Path) -> bytes:
    digest = hashlib.sha1(usedforsecurity=False)
    with path.open("rb") as source:
        while chunk := source.read(HASH_CHUNK_BYTES):
            digest.update(chunk)
    return digest.digest()


def move_file(source: Path, destination: Path) -> None:
    try:
        os.replace(source, destination)
    except OSError as error:
        if error.errno != errno.EXDEV:
            raise
        partial = destination.with_name(f".{destination.name}.part")
        try:
            shutil.copyfile(source, partial)
            os.replace(partial, destination)
        finally:
            partial.unlink(missing_ok=True)
        source.unlink()


def as_utc(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value


async def existing_duplicate(db: asyncpg.Pool, owner_id: UUID, checksum: bytes) -> UUID | None:
    return await db.fetchval(
        "SELECT id FROM assets WHERE owner_id = $1 AND checksum = $2 AND library_id IS NULL", owner_id, checksum
    )


async def ingest_original(db: asyncpg.Pool, storage: Storage, owner_id: UUID, original: OriginalFile) -> IngestResult:
    if duplicate_id := await existing_duplicate(db, owner_id, original.checksum):
        return IngestResult(duplicate_id, False)

    quota = await db.fetchrow("SELECT quota_size_bytes, quota_usage_bytes FROM users WHERE id = $1", owner_id)
    if quota["quota_size_bytes"] is not None and quota["quota_usage_bytes"] + original.size > quota["quota_size_bytes"]:
        raise QuotaExceeded("Quota has been exceeded")

    asset_id = uuid4()
    extension = Path(original.file_name).suffix.lower()
    final_path = storage.original_path(owner_id, asset_id, extension)
    final_path.parent.mkdir(parents=True, exist_ok=True)
    await asyncio.to_thread(move_file, original.path, final_path)
    created_at = as_utc(original.created_at)
    try:
        async with db.acquire() as conn, conn.transaction():
            await conn.execute(
                "INSERT INTO assets (id, owner_id, type, original_path, original_file_name, mime_type, checksum, "
                "file_size, device_asset_id, device_id, file_created_at, file_modified_at, taken_at, local_date_time) "
                "VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $11, $13)",
                asset_id, owner_id, original.media_type.asset_type, storage.relative(final_path), original.file_name,
                original.media_type.mime_type, original.checksum, original.size, original.device_asset_id,
                original.device_id, created_at, as_utc(original.modified_at),
                created_at.astimezone(UTC).replace(tzinfo=None),
            )
            await conn.execute(
                "UPDATE users SET quota_usage_bytes = quota_usage_bytes + $2 WHERE id = $1", owner_id, original.size
            )
    except asyncpg.UniqueViolationError:
        final_path.unlink(missing_ok=True)
        return IngestResult(await existing_duplicate(db, owner_id, original.checksum), False)
    return IngestResult(asset_id, True)
