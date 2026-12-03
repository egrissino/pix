import asyncio
import shutil
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import asyncpg

from server.bridge_client import BridgeError
from server.config import get_settings
from server.icloud import ICloudBridge
from server.ingest import OriginalFile, QuotaExceeded, file_sha1, ingest_original
from server.media.types import media_type_for
from server.storage import Storage

POLL_S = 3
SETTLE_S = 5
DATE_MARGIN = timedelta(days=1)
STALE_RUN_MINUTES = 30
FULL = "full"
CATCH_UP = "catch-up"
CODE_REQUESTED = "Apple sent a code to your Apple devices. Enter it above to keep downloading."


async def queue_icloud_sync(db: asyncpg.Pool, redis: Any, owner_id: UUID, mode: str) -> str | None:
    account = await db.fetchrow(
        "UPDATE icloud_accounts SET status = 'queued', status_message = 'Waiting to start', updated_at = now() "
        "WHERE owner_id = $1 AND auth_state = 'signed-in' "
        "AND (status NOT IN ('running', 'queued') OR updated_at < now() - make_interval(mins => $2)) RETURNING id",
        owner_id, STALE_RUN_MINUTES,
    )
    if account is None:
        return None
    await redis.enqueue_job("sync_icloud", str(account["id"]), mode)
    return str(account["id"])


def _ready_files(directory: Path, finished: bool) -> list[Path]:
    if not directory.exists():
        return []
    settled_before = time.time() - SETTLE_S
    ready = []
    for path in directory.rglob("*"):
        if not path.is_file() or path.name.startswith(".") or path.name.endswith(".part"):
            continue
        if finished or path.stat().st_ctime < settled_before:
            ready.append(path)
    return sorted(ready)


async def _ingest(
    db: asyncpg.Pool, storage: Storage, account: asyncpg.Record, directory: Path, path: Path
) -> tuple[UUID, bool, datetime] | None:
    media_type = media_type_for(path.suffix)
    if media_type is None:
        return None
    stat = path.stat()
    created_at = datetime.fromtimestamp(stat.st_mtime, UTC)
    original = OriginalFile(
        path=path,
        checksum=await asyncio.to_thread(file_sha1, path),
        size=stat.st_size,
        file_name=path.name,
        media_type=media_type,
        created_at=created_at,
        modified_at=created_at,
        device_id=f"icloud:{account['apple_id']}",
        device_asset_id=str(path.relative_to(directory)),
    )
    asset_id, created = await ingest_original(db, storage, account["owner_id"], original)
    return asset_id, created, created_at


def _summary(counts: dict[str, int]) -> str:
    return f"{counts['new']} new, {counts['duplicates']} already in Pix, {counts['failed']} failed"


async def _fail(db: asyncpg.Pool, account_id: UUID, message: str, **extra: Any) -> None:
    columns = ["status = 'failed'", "status_message = $2", "updated_at = now()"]
    values: list[Any] = [account_id, message]
    for name, value in extra.items():
        values.append(value)
        columns.append(f"{name} = ${len(values)}")
    await db.execute(f"UPDATE icloud_accounts SET {', '.join(columns)} WHERE id = $1", *values)


async def _remember_resume_point(db: asyncpg.Pool, account_id: UUID, mode: str, oldest: datetime | None) -> None:
    if mode == FULL and oldest is not None:
        await db.execute(
            "UPDATE icloud_accounts SET full_download_resume_before = LEAST(full_download_resume_before, $2) "
            "WHERE id = $1",
            account_id, oldest,
        )


async def sync_icloud(ctx: dict[str, Any], account_id: str, mode: str = CATCH_UP) -> dict[str, int]:
    db: asyncpg.Pool = ctx["db"]
    storage: Storage = ctx["storage"]
    settings = get_settings()
    bridge = ICloudBridge(settings.icloud_bridge_socket)
    account = await db.fetchrow(
        "UPDATE icloud_accounts SET status = 'running', status_message = 'Connecting to iCloud', files_total = 0, "
        "files_done = 0, updated_at = now() "
        "WHERE id = $1 AND auth_state = 'signed-in' "
        "AND (status <> 'running' OR updated_at < now() - make_interval(mins => $2)) RETURNING *",
        UUID(account_id), STALE_RUN_MINUTES,
    )
    if account is None:
        return {}
    gap_since = await db.fetchval("SELECT min(gap_since) FROM phones WHERE owner_id = $1", account["owner_id"])
    since = min((value for value in (gap_since, account["synced_through"]) if value is not None), default=None)
    skip_before = skip_after = None
    if mode == CATCH_UP and since is not None:
        skip_before = since - DATE_MARGIN
    else:
        mode = FULL
        if account["full_download_resume_before"] is not None:
            skip_after = account["full_download_resume_before"] + DATE_MARGIN
    await db.execute("UPDATE icloud_accounts SET run_mode = $2 WHERE id = $1", account["id"], mode)

    started = datetime.now(UTC)
    folder = str(uuid4())
    directory = settings.icloud_downloads / folder
    counts = {"new": 0, "duplicates": 0, "failed": 0}
    oldest: datetime | None = None
    running_label = "Downloading from iCloud" if mode == FULL else f"Fetching photos since {skip_before:%-d %b %Y} from iCloud"
    started_run = False
    asked_for_code = False
    try:
        await bridge.start_run(account_id, account["apple_id"], folder, skip_before, skip_after)
        started_run = True
        while True:
            state = await bridge.run_status(account_id)
            finished = not state["running"]
            if state.get("needsCode") != asked_for_code:
                asked_for_code = bool(state.get("needsCode"))
                await db.execute(
                    "UPDATE icloud_accounts SET auth_state = $2 WHERE id = $1 AND auth_state <> 'signed-out'",
                    account["id"], "needs-code" if asked_for_code else "signed-in",
                )
            for path in await asyncio.to_thread(_ready_files, directory, finished):
                try:
                    result = await _ingest(db, storage, account, directory, path)
                except OSError:
                    counts["failed"] += 1
                    continue
                finally:
                    path.unlink(missing_ok=True)
                if result is None:
                    continue
                asset_id, created, created_at = result
                oldest = created_at if oldest is None else min(oldest, created_at)
                if created:
                    counts["new"] += 1
                    await ctx["redis"].enqueue_job("extract_metadata", str(asset_id))
                else:
                    counts["duplicates"] += 1
            await db.execute(
                "UPDATE icloud_accounts SET status_message = $2, files_total = $3, files_done = $4, updated_at = now() "
                "WHERE id = $1",
                account["id"], CODE_REQUESTED if asked_for_code else running_label, state["total"] or 0,
                sum(counts.values()),
            )
            if finished:
                break
            await asyncio.sleep(POLL_S)

        if state["exitCode"] != 0:
            await _remember_resume_point(db, account["id"], mode, oldest)
            if asked_for_code:
                await _fail(
                    db, account["id"],
                    f"Apple asked for a code and none was entered in time. Start the download again. ({_summary(counts)} so far)",
                    auth_state="signed-in",
                )
            elif state["needsSignIn"]:
                await _fail(
                    db, account["id"],
                    f"The iCloud sign-in has expired. Sign in again to continue. ({_summary(counts)} so far)",
                    auth_state="signed-out",
                )
            elif state["exitCode"] is not None and state["exitCode"] < 0:
                await _fail(db, account["id"], f"Stopped. Download everything again to continue. ({_summary(counts)} so far)")
            else:
                await _fail(db, account["id"], f"{state['error']} ({_summary(counts)} so far)")
            return counts

        await db.execute(
            "UPDATE icloud_accounts SET status = 'idle', status_message = $2, last_sync_at = now(), "
            "synced_through = GREATEST(synced_through, $3), "
            "full_download_done = full_download_done OR $4, "
            "full_download_resume_before = CASE WHEN $4 THEN NULL ELSE full_download_resume_before END, "
            "updated_at = now() WHERE id = $1",
            account["id"], _summary(counts), started, mode == FULL,
        )
        await db.execute(
            "UPDATE phones SET gap_since = NULL WHERE owner_id = $1 AND ($2::timestamptz IS NULL OR gap_since >= $2)",
            account["owner_id"], skip_before,
        )
        return counts
    except QuotaExceeded as error:
        await _remember_resume_point(db, account["id"], mode, oldest)
        await _fail(db, account["id"], f"{error}. {_summary(counts)} before stopping.")
        return counts
    except BridgeError as error:
        await _remember_resume_point(db, account["id"], mode, oldest)
        await _fail(db, account["id"], f"{error.detail} ({_summary(counts)} so far)")
        return counts
    except BaseException:
        await _remember_resume_point(db, account["id"], mode, oldest)
        await _fail(db, account["id"], f"The iCloud download stopped unexpectedly. ({_summary(counts)} so far)")
        raise
    finally:
        if asked_for_code:
            await db.execute(
                "UPDATE icloud_accounts SET auth_state = 'signed-in' WHERE id = $1 AND auth_state = 'needs-code'",
                account["id"],
            )
        if started_run:
            try:
                await bridge.stop_run(account_id)
            except BridgeError:
                pass
        await asyncio.to_thread(shutil.rmtree, directory, True)
