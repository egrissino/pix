import tempfile
from typing import Any

from arq import cron, func
from arq.connections import RedisSettings

from server import icloud_sync, jobs, phone_backup, photoc_sessions
from server.config import get_settings
from server.db import create_pool, migrate
from server.egress import install_egress_guard
from server.media.metadata import ExifTool
from server.ml.clip import ClipModel
from server.storage import Storage

VIDEO_ENCODE_TIMEOUT_S = 6 * 60 * 60
IMAGE_JOB_TIMEOUT_S = 10 * 60
MAINTENANCE_TIMEOUT_S = 60 * 60
LIBRARY_SCAN_TIMEOUT_S = 12 * 60 * 60
PHONE_BACKUP_TIMEOUT_S = 24 * 60 * 60
ICLOUD_SYNC_TIMEOUT_S = 7 * 24 * 60 * 60

settings = get_settings()
if settings.egress_guard:
    install_egress_guard(settings.internal_service_urls)


async def startup(ctx: dict[str, Any]) -> None:
    storage = Storage(settings.media_location, settings.external_roots)
    storage.ensure_layout()
    tempfile.tempdir = str(storage.temp_dir)
    ctx["storage"] = storage
    ctx["clip"] = ClipModel(settings.clip_model_dir, settings.ml_threads)
    ctx["exiftool"] = ExifTool()
    ctx["db"] = await create_pool(settings.database_url)
    await migrate(ctx["db"])


async def shutdown(ctx: dict[str, Any]) -> None:
    await ctx["exiftool"].close()
    await ctx["db"].close()


class WorkerSettings:
    functions = [
        func(jobs.ping),
        func(jobs.extract_metadata, timeout=IMAGE_JOB_TIMEOUT_S),
        func(jobs.generate_thumbnails, timeout=IMAGE_JOB_TIMEOUT_S),
        func(jobs.encode_video, timeout=VIDEO_ENCODE_TIMEOUT_S, max_tries=2),
        func(jobs.encode_clip, timeout=IMAGE_JOB_TIMEOUT_S),
        func(jobs.apply_storage_template, timeout=IMAGE_JOB_TIMEOUT_S),
        func(jobs.scan_library, timeout=LIBRARY_SCAN_TIMEOUT_S),
        func(jobs.scan_all_libraries, timeout=MAINTENANCE_TIMEOUT_S),
        func(jobs.delete_files, timeout=MAINTENANCE_TIMEOUT_S),
        func(jobs.delete_user, timeout=MAINTENANCE_TIMEOUT_S),
        func(phone_backup.backup_phone, timeout=PHONE_BACKUP_TIMEOUT_S, max_tries=1),
        func(phone_backup.backup_phones_over_wifi, timeout=MAINTENANCE_TIMEOUT_S),
        func(icloud_sync.sync_icloud, timeout=ICLOUD_SYNC_TIMEOUT_S, max_tries=1),
        func(photoc_sessions.finish_photoc_session, timeout=MAINTENANCE_TIMEOUT_S, max_tries=1),
        func(photoc_sessions.close_idle_photoc_sessions, timeout=MAINTENANCE_TIMEOUT_S),
    ]
    cron_jobs = [
        cron(jobs.purge_trash, hour={3}, minute={15}, timeout=MAINTENANCE_TIMEOUT_S),
        cron(jobs.scan_all_libraries, hour={2}, minute={30}, timeout=MAINTENANCE_TIMEOUT_S),
        cron(phone_backup.backup_phones_over_wifi, minute={20}, timeout=MAINTENANCE_TIMEOUT_S),
        cron(photoc_sessions.close_idle_photoc_sessions, minute=set(range(0, 60, 5)), timeout=MAINTENANCE_TIMEOUT_S),
    ]
    on_startup = startup
    on_shutdown = shutdown
    redis_settings = RedisSettings.from_dsn(settings.redis_url)
    max_jobs = 4
