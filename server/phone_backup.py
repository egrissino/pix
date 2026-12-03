import asyncio
import shutil
from pathlib import Path, PurePosixPath
from typing import Any
from uuid import UUID

import asyncpg

from server.config import get_settings
from server.ingest import OriginalFile, QuotaExceeded, file_sha1, ingest_original
from server.media.types import media_type_for
from server.phones import CameraRollFile, PhoneBridge, PhoneBridgeError
from server.storage import Storage

BATCH_FILES = 25
BATCH_BYTES = 1024 * 1024 * 1024
STALE_RUN_MINUTES = 30
UNREACHABLE = 404


def _batches(files: list[CameraRollFile]) -> list[list[CameraRollFile]]:
    batches: list[list[CameraRollFile]] = []
    current: list[CameraRollFile] = []
    current_bytes = 0
    for entry in files:
        if current and (len(current) >= BATCH_FILES or current_bytes + entry.size > BATCH_BYTES):
            batches.append(current)
            current, current_bytes = [], 0
        current.append(entry)
        current_bytes += entry.size
    if current:
        batches.append(current)
    return batches


async def _set_status(db: asyncpg.Pool, phone_id: UUID, status: str, message: str, **extra: Any) -> None:
    columns = ["status = $2", "status_message = $3", "updated_at = now()"]
    values: list[Any] = [phone_id, status, message]
    for name, value in extra.items():
        values.append(value)
        columns.append(f"{name} = ${len(values)}")
    await db.execute(f"UPDATE phones SET {', '.join(columns)} WHERE id = $1", *values)


async def _ingest_staged(
    db: asyncpg.Pool, storage: Storage, phone: asyncpg.Record, entry: CameraRollFile, staged: Path
) -> tuple[UUID, bool]:
    checksum = await asyncio.to_thread(file_sha1, staged)
    original = OriginalFile(
        path=staged,
        checksum=checksum,
        size=staged.stat().st_size,
        file_name=PurePosixPath(entry.path).name,
        media_type=media_type_for(PurePosixPath(entry.path).suffix),
        created_at=entry.modified_at,
        modified_at=entry.modified_at,
        device_id=f"phone:{phone['udid']}",
        device_asset_id=entry.path,
    )
    return await ingest_original(db, storage, phone["owner_id"], original)


async def backup_phone(ctx: dict[str, Any], phone_id: str, via: str = "auto", scheduled: bool = False) -> dict[str, int]:
    db: asyncpg.Pool = ctx["db"]
    storage: Storage = ctx["storage"]
    bridge = PhoneBridge(get_settings().phone_bridge_socket)
    phone = await db.fetchrow(
        "UPDATE phones SET status = 'running', status_message = 'Connecting to the phone', files_total = 0, "
        "files_done = 0, bytes_total = 0, bytes_done = 0, updated_at = now() "
        "WHERE id = $1 AND (status <> 'running' OR updated_at < now() - make_interval(mins => $2)) RETURNING *",
        UUID(phone_id), STALE_RUN_MINUTES,
    )
    if phone is None:
        return {}
    staging = storage.phone_staging_dir / phone_id
    counts = {"copied": 0, "duplicates": 0, "failed": 0}
    try:
        try:
            roll = await bridge.camera_roll(phone["udid"], via)
        except PhoneBridgeError as error:
            quiet = scheduled and error.status == UNREACHABLE
            await _set_status(db, phone["id"], "idle" if quiet else "failed", error.detail)
            return counts
        await db.execute("UPDATE phones SET last_seen_at = now() WHERE id = $1", phone["id"])
        known = {
            row["path"]: row["size"]
            for row in await db.fetch("SELECT path, size FROM phone_files WHERE phone_id = $1", phone["id"])
        }
        pending = [
            entry
            for entry in roll.files
            if media_type_for(PurePosixPath(entry.path).suffix) is not None and known.get(entry.path) != entry.size
        ]
        via_label = "USB" if roll.via == "usb" else "Wi-Fi"
        await _set_status(
            db, phone["id"], "running", f"Copying over {via_label}",
            files_total=len(pending), bytes_total=sum(entry.size for entry in pending),
        )
        files_done = bytes_done = 0
        for batch in _batches(pending):
            by_path = {entry.path: entry for entry in batch}
            copied = await bridge.copy(phone["udid"], roll.via, list(by_path), phone_id)
            for result in copied:
                entry = by_path[result.path]
                files_done += 1
                bytes_done += entry.size
                if result.staged is None:
                    counts["failed"] += 1
                    continue
                staged = storage.phone_staging_dir / result.staged
                try:
                    asset_id, created = await _ingest_staged(db, storage, phone, entry, staged)
                finally:
                    staged.unlink(missing_ok=True)
                await db.execute(
                    "INSERT INTO phone_files (phone_id, path, size, asset_id) VALUES ($1, $2, $3, $4) "
                    "ON CONFLICT (phone_id, path) DO UPDATE SET size = EXCLUDED.size, asset_id = EXCLUDED.asset_id, "
                    "copied_at = now()",
                    phone["id"], entry.path, entry.size, asset_id,
                )
                if created:
                    counts["copied"] += 1
                    await ctx["redis"].enqueue_job("extract_metadata", str(asset_id))
                else:
                    counts["duplicates"] += 1
            await db.execute(
                "UPDATE phones SET files_done = $2, bytes_done = $3, updated_at = now() WHERE id = $1",
                phone["id"], files_done, bytes_done,
            )
        summary = f"{counts['copied']} new, {counts['duplicates']} already in Pix, {counts['failed']} failed"
        await db.execute(
            "UPDATE phones SET status = $2, status_message = $3, last_backup_at = now(), last_backup_via = $4, "
            "updated_at = now() WHERE id = $1",
            phone["id"], "failed" if counts["failed"] else "idle", summary, roll.via,
        )
        return counts
    except QuotaExceeded as error:
        await _set_status(db, phone["id"], "failed", f"{error}. Copied {counts['copied']} new files before stopping.")
        return counts
    except PhoneBridgeError as error:
        await _set_status(db, phone["id"], "failed", f"{error.detail} Copied {counts['copied']} new files before stopping.")
        return counts
    except BaseException:
        await _set_status(db, phone["id"], "failed", "The backup stopped unexpectedly. Try again.")
        raise
    finally:
        await asyncio.to_thread(shutil.rmtree, staging, ignore_errors=True)


async def backup_phones_over_wifi(ctx: dict[str, Any]) -> int:
    db: asyncpg.Pool = ctx["db"]
    phone_ids = [
        row["id"]
        for row in await db.fetch("SELECT id FROM phones WHERE auto_backup AND status NOT IN ('running', 'queued')")
    ]
    for phone_id in phone_ids:
        await ctx["redis"].enqueue_job("backup_phone", str(phone_id), "auto", True)
    return len(phone_ids)
