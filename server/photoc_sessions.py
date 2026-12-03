import asyncio
import shutil
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import UUID

import asyncpg

from server.bridge_client import BridgeError
from server.config import get_settings
from server.ingest import OriginalFile, QuotaExceeded, file_sha1, ingest_original
from server.media.types import media_type_for
from server.photoc import PhotocBridge
from server.storage import Storage

IDLE_MINUTES = 30
IMPORTABLE_TYPES = {"IMAGE"}


def session_folder(session_id: UUID | str) -> Path:
    return get_settings().photoc_sessions / str(session_id)


def _edited_files(folder: Path) -> list[Path]:
    if not folder.exists():
        return []
    files = []
    for path in sorted(folder.iterdir()):
        if not path.is_file() or path.name.startswith(".") or path.name.endswith(".part"):
            continue
        media_type = media_type_for(path.suffix)
        if media_type is not None and media_type.asset_type in IMPORTABLE_TYPES:
            files.append(path)
    return files


async def finish_photoc_session(ctx: dict[str, Any], session_id: str) -> dict[str, int]:
    db: asyncpg.Pool = ctx["db"]
    storage: Storage = ctx["storage"]
    session = await db.fetchrow(
        "UPDATE photoc_sessions SET status = 'importing', status_message = 'Importing edited photos' "
        "WHERE id = $1 AND status IN ('running', 'importing') RETURNING *",
        UUID(session_id),
    )
    if session is None:
        return {}
    bridge = PhotocBridge(get_settings().photoc_bridge_socket)
    try:
        await bridge.stop(session_id)
    except BridgeError:
        pass
    original = await db.fetchrow(
        "SELECT checksum, taken_at FROM assets WHERE id = $1", session["asset_id"]
    )
    folder = session_folder(session_id)
    counts = {"imported": 0, "unchanged": 0, "duplicates": 0}
    try:
        for path in await asyncio.to_thread(_edited_files, folder):
            checksum = await asyncio.to_thread(file_sha1, path)
            if original is not None and checksum == original["checksum"]:
                counts["unchanged"] += 1
                continue
            stat = path.stat()
            created_at = original["taken_at"] if original is not None else datetime.fromtimestamp(stat.st_mtime, UTC)
            edited = OriginalFile(
                path=path,
                checksum=checksum,
                size=stat.st_size,
                file_name=path.name,
                media_type=media_type_for(path.suffix),
                created_at=created_at,
                modified_at=created_at,
                device_id="photoc",
                device_asset_id=f"{session_id}/{path.name}",
            )
            asset_id, created = await ingest_original(db, storage, session["owner_id"], edited)
            if created:
                counts["imported"] += 1
                await ctx["redis"].enqueue_job("extract_metadata", str(asset_id))
            else:
                counts["duplicates"] += 1
        message = (
            f"Imported {counts['imported']} edited photo{'s' if counts['imported'] != 1 else ''}"
            if counts["imported"]
            else "No edited photos to import. Export a JPEG, PNG, TIFF or WebP into the session folder to import it."
        )
        await db.execute(
            "UPDATE photoc_sessions SET status = 'done', status_message = $2, imported_count = $3, "
            "finished_at = now() WHERE id = $1",
            session["id"], message, counts["imported"],
        )
        return counts
    except QuotaExceeded as error:
        await db.execute(
            "UPDATE photoc_sessions SET status = 'failed', status_message = $2, imported_count = $3, "
            "finished_at = now() WHERE id = $1",
            session["id"], f"{error}. Imported {counts['imported']} before stopping.", counts["imported"],
        )
        return counts
    except BaseException:
        await db.execute(
            "UPDATE photoc_sessions SET status = 'failed', status_message = 'Importing the edited photos failed.', "
            "imported_count = $2, finished_at = now() WHERE id = $1",
            session["id"], counts["imported"],
        )
        raise
    finally:
        await asyncio.to_thread(shutil.rmtree, folder, True)


async def close_idle_photoc_sessions(ctx: dict[str, Any]) -> int:
    db: asyncpg.Pool = ctx["db"]
    rows = await db.fetch(
        "SELECT id FROM photoc_sessions WHERE status = 'running' AND last_active_at < now() - make_interval(mins => $1)",
        IDLE_MINUTES,
    )
    for row in rows:
        await ctx["redis"].enqueue_job("finish_photoc_session", str(row["id"]))
    return len(rows)
