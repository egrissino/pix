import asyncio
import fnmatch
import hashlib
import os
import shutil
import tempfile
from datetime import UTC, datetime
from functools import partial
from pathlib import Path
from typing import Any
from uuid import UUID

import asyncpg

from server.db import Params
from server.events import publish_event
from server.lifecycle import purge_assets
from server.live_photos import link_live_photo
from server.media import metadata, video
from server.media.types import media_type_for
from server.media.thumbnails import write_image_thumbnails
from server.ml.clip import ClipModel, to_pgvector
from server.schemas import ASSET_COLUMNS, asset_response
from server.storage import Storage
from server.storage_template import candidate_paths, clean_component, render_relative_path
from server.system_config import load_config

ASSET_JOB_COLUMNS = "id, owner_id, type, mime_type, original_path, file_created_at, library_id"
HASH_CHUNK_BYTES = 1024 * 1024
LIBRARY_INSERT_BATCH = 200
USER_STORAGE_FOLDERS = ("upload", "thumbs", "encoded-video")


async def _load_asset(db: asyncpg.Pool, asset_id: str) -> asyncpg.Record | None:
    return await db.fetchrow(f"SELECT {ASSET_JOB_COLUMNS} FROM assets WHERE id = $1", UUID(asset_id))


async def extract_metadata(ctx: dict[str, Any], asset_id: str) -> None:
    db: asyncpg.Pool = ctx["db"]
    storage: Storage = ctx["storage"]
    asset = await _load_asset(db, asset_id)
    if asset is None:
        return
    is_video = asset["type"] == "VIDEO"
    tags = await ctx["exiftool"].read_tags(storage.absolute(asset["original_path"]))
    info = metadata.parse_metadata(tags, is_video=is_video, fallback=asset["file_created_at"])
    exif = info.exif
    async with db.acquire() as conn, conn.transaction():
        await conn.execute(
            "UPDATE assets SET taken_at = $2, local_date_time = $3, width = coalesce($4, width), "
            "height = coalesce($5, height), duration_ms = $6, metadata_extracted_at = now(), updated_at = now() "
            "WHERE id = $1",
            asset["id"], info.taken_at, info.local_date_time, info.width, info.height, info.duration_ms,
        )
        await conn.execute(
            "INSERT INTO asset_exif (asset_id, make, model, lens_model, f_number, exposure_time, iso, focal_length, "
            "latitude, longitude, orientation, description, time_zone, date_time_original, live_photo_cid) "
            "VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13, $14, $15) "
            "ON CONFLICT (asset_id) DO UPDATE SET make = EXCLUDED.make, model = EXCLUDED.model, "
            "lens_model = EXCLUDED.lens_model, f_number = EXCLUDED.f_number, exposure_time = EXCLUDED.exposure_time, "
            "iso = EXCLUDED.iso, focal_length = EXCLUDED.focal_length, latitude = EXCLUDED.latitude, "
            "longitude = EXCLUDED.longitude, orientation = EXCLUDED.orientation, description = EXCLUDED.description, "
            "time_zone = EXCLUDED.time_zone, date_time_original = EXCLUDED.date_time_original, "
            "live_photo_cid = EXCLUDED.live_photo_cid",
            asset["id"], exif["make"], exif["model"], exif["lens_model"], exif["f_number"], exif["exposure_time"],
            exif["iso"], exif["focal_length"], exif["latitude"], exif["longitude"], exif["orientation"],
            exif["description"], info.time_zone, info.date_time_original, exif["live_photo_cid"],
        )
    await apply_storage_template(ctx, asset_id)
    if still_id := await link_live_photo(db, asset["id"]):
        await _announce(ctx, still_id, "asset.updated")
    await ctx["redis"].enqueue_job("generate_thumbnails", asset_id)


async def generate_thumbnails(ctx: dict[str, Any], asset_id: str) -> None:
    db: asyncpg.Pool = ctx["db"]
    storage: Storage = ctx["storage"]
    asset = await _load_asset(db, asset_id)
    if asset is None:
        return
    image_config = (await load_config(db)).image
    render = partial(
        write_image_thumbnails,
        thumbnail_size=image_config.thumbnail_size,
        preview_size=image_config.preview_size,
        quality=image_config.quality,
    )
    source = storage.absolute(asset["original_path"])
    thumbnail = storage.thumbnail_path(asset["owner_id"], asset["id"])
    preview = storage.preview_path(asset["owner_id"], asset["id"])
    thumbnail.parent.mkdir(parents=True, exist_ok=True)

    if asset["type"] == "VIDEO":
        with tempfile.TemporaryDirectory(dir=storage.temp_dir) as scratch:
            frame = Path(scratch) / "frame.png"
            await video.extract_frame(source, frame)
            width, height, thumbhash = await asyncio.to_thread(render, frame, thumbnail, preview)
    else:
        width, height, thumbhash = await asyncio.to_thread(render, source, thumbnail, preview)

    await db.execute(
        "UPDATE assets SET thumbnail_path = $2, preview_path = $3, width = coalesce(width, $4), "
        "height = coalesce(height, $5), thumbhash = $6, thumbnails_generated_at = now(), updated_at = now() "
        "WHERE id = $1",
        asset["id"], storage.relative(thumbnail), storage.relative(preview), width, height, thumbhash,
    )
    if asset["type"] == "VIDEO":
        await ctx["redis"].enqueue_job("encode_video", asset_id)
    if ctx["clip"].available:
        await ctx["redis"].enqueue_job("encode_clip", asset_id)
    await _announce(ctx, asset["id"], "asset.uploaded")


async def encode_video(ctx: dict[str, Any], asset_id: str) -> None:
    db: asyncpg.Pool = ctx["db"]
    storage: Storage = ctx["storage"]
    asset = await _load_asset(db, asset_id)
    if asset is None or asset["type"] != "VIDEO":
        return
    ffmpeg = (await load_config(db)).ffmpeg
    if ffmpeg.transcode == "disabled":
        return
    source = storage.absolute(asset["original_path"])
    if ffmpeg.transcode == "required" and not video.needs_transcode(await video.probe(source), asset["mime_type"]):
        await db.execute("UPDATE assets SET video_processed_at = now() WHERE id = $1", asset["id"])
        return
    destination = storage.encoded_video_path(asset["owner_id"], asset["id"])
    await video.transcode(source, destination, short_side=ffmpeg.target_resolution, crf=ffmpeg.crf, preset=ffmpeg.preset)
    await db.execute(
        "UPDATE assets SET encoded_video_path = $2, video_processed_at = now(), updated_at = now() WHERE id = $1",
        asset["id"], storage.relative(destination),
    )
    await _announce(ctx, asset["id"], "asset.updated")


async def encode_clip(ctx: dict[str, Any], asset_id: str) -> None:
    db: asyncpg.Pool = ctx["db"]
    storage: Storage = ctx["storage"]
    clip: ClipModel = ctx["clip"]
    preview_path = await db.fetchval("SELECT preview_path FROM assets WHERE id = $1", UUID(asset_id))
    if preview_path is None or not clip.available:
        return
    embedding = await asyncio.to_thread(clip.encode_image, storage.absolute(preview_path))
    await db.execute(
        "INSERT INTO smart_search (asset_id, embedding) VALUES ($1, $2::vector) "
        "ON CONFLICT (asset_id) DO UPDATE SET embedding = EXCLUDED.embedding",
        UUID(asset_id), to_pgvector(embedding),
    )


async def apply_storage_template(ctx: dict[str, Any], asset_id: str) -> None:
    db: asyncpg.Pool = ctx["db"]
    storage: Storage = ctx["storage"]
    template = (await load_config(db, fresh=True)).storage_template
    if not template.enabled:
        return
    row = await db.fetchrow(
        "SELECT a.id, a.owner_id, a.type, a.original_path, a.original_file_name, a.local_date_time, a.library_id, "
        "u.storage_label FROM assets a JOIN users u ON u.id = a.owner_id WHERE a.id = $1",
        UUID(asset_id),
    )
    if row is None or row["library_id"] is not None:
        return
    current = storage.absolute(row["original_path"])
    relative = render_relative_path(
        template.template,
        taken=row["local_date_time"],
        file_name=row["original_file_name"],
        asset_type=row["type"],
        asset_id=str(row["id"]),
        extension=current.suffix,
    )
    folder = clean_component(row["storage_label"] or str(row["owner_id"]))
    desired = storage.root / "library" / folder / relative
    if current == desired or (current.parent == desired.parent and current.stem.startswith(f"{desired.stem}+")):
        return
    desired.parent.mkdir(parents=True, exist_ok=True)
    for candidate in candidate_paths(desired):
        try:
            os.link(current, candidate)
            break
        except FileExistsError:
            continue
    else:
        raise FileExistsError(f"no free file name near {desired}")
    try:
        await db.execute(
            "UPDATE assets SET original_path = $2, updated_at = now() WHERE id = $1", row["id"], storage.relative(candidate)
        )
    except BaseException:
        candidate.unlink(missing_ok=True)
        raise
    current.unlink(missing_ok=True)


def _sha1(path: Path) -> bytes:
    digest = hashlib.sha1(usedforsecurity=False)
    with path.open("rb") as source:
        while chunk := source.read(HASH_CHUNK_BYTES):
            digest.update(chunk)
    return digest.digest()


def _walk_library(roots: list[Path], exclusions: list[str]) -> dict[str, os.stat_result]:
    found: dict[str, os.stat_result] = {}
    for root in roots:
        for directory, subdirectories, files in os.walk(root):
            subdirectories[:] = [name for name in subdirectories if not name.startswith(".")]
            for name in files:
                if name.startswith(".") or media_type_for(Path(name).suffix) is None:
                    continue
                path = os.path.join(directory, name)
                if any(fnmatch.fnmatch(path, pattern) for pattern in exclusions):
                    continue
                try:
                    found[path] = os.stat(path)
                except OSError:
                    continue
    return found


def _modified_at(stat: os.stat_result) -> datetime:
    return datetime.fromtimestamp(stat.st_mtime, UTC)


async def scan_library(ctx: dict[str, Any], library_id: str) -> dict[str, int]:
    db: asyncpg.Pool = ctx["db"]
    storage: Storage = ctx["storage"]
    library = await db.fetchrow("SELECT * FROM libraries WHERE id = $1", UUID(library_id))
    if library is None:
        return {}
    roots = [Path(path) for path in library["import_paths"] if storage.is_external(Path(path)) and Path(path).is_dir()]
    found = await asyncio.to_thread(_walk_library, roots, list(library["exclusion_patterns"]))
    existing = {
        row["original_path"]: row
        for row in await db.fetch(
            "SELECT id, original_path, file_modified_at, file_size, is_offline FROM assets WHERE library_id = $1",
            library["id"],
        )
    }
    to_process: list[str] = []
    added = changed = 0
    new_paths = [path for path in found if path not in existing]
    for start in range(0, len(new_paths), LIBRARY_INSERT_BATCH):
        for path in new_paths[start : start + LIBRARY_INSERT_BATCH]:
            stat = found[path]
            media_type = media_type_for(Path(path).suffix)
            try:
                checksum = await asyncio.to_thread(_sha1, Path(path))
            except OSError:
                continue
            modified = _modified_at(stat)
            asset_id = await db.fetchval(
                "INSERT INTO assets (id, owner_id, library_id, type, original_path, original_file_name, mime_type, "
                "checksum, file_size, device_id, file_created_at, file_modified_at, taken_at, local_date_time) "
                "VALUES (gen_random_uuid(), $1, $2, $3, $4, $5, $6, $7, $8, 'LIBRARY', $9, $9, $9, $10) "
                "ON CONFLICT DO NOTHING RETURNING id",
                library["owner_id"], library["id"], media_type.asset_type, path, Path(path).name, media_type.mime_type,
                checksum, stat.st_size, modified, modified.replace(tzinfo=None),
            )
            if asset_id:
                added += 1
                to_process.append(str(asset_id))
    for path, row in existing.items():
        stat = found.get(path)
        if stat is None:
            continue
        if row["file_modified_at"] != _modified_at(stat) or row["file_size"] != stat.st_size:
            try:
                checksum = await asyncio.to_thread(_sha1, Path(path))
            except OSError:
                continue
            await db.execute(
                "UPDATE assets SET checksum = $2, file_size = $3, file_modified_at = $4, updated_at = now() WHERE id = $1",
                row["id"], checksum, stat.st_size, _modified_at(stat),
            )
            changed += 1
            to_process.append(str(row["id"]))
    missing = [row["id"] for path, row in existing.items() if path not in found and not row["is_offline"]]
    returned = [row["id"] for path, row in existing.items() if path in found and row["is_offline"]]
    await db.execute(
        "UPDATE assets SET is_offline = true, deleted_at = coalesce(deleted_at, now()), updated_at = now() "
        "WHERE id = ANY($1::uuid[])",
        missing,
    )
    await db.execute(
        "UPDATE assets SET is_offline = false, deleted_at = NULL, updated_at = now() WHERE id = ANY($1::uuid[])",
        returned,
    )
    await db.execute("UPDATE libraries SET refreshed_at = now() WHERE id = $1", library["id"])
    for asset_id in to_process:
        await ctx["redis"].enqueue_job("extract_metadata", asset_id)
    return {"added": added, "changed": changed, "offline": len(missing), "returned": len(returned)}


async def scan_all_libraries(ctx: dict[str, Any]) -> int:
    if not (await load_config(ctx["db"], fresh=True)).library.nightly_scan:
        return 0
    library_ids = [row["id"] for row in await ctx["db"].fetch("SELECT id FROM libraries")]
    for library_id in library_ids:
        await ctx["redis"].enqueue_job("scan_library", str(library_id))
    return len(library_ids)


async def delete_files(ctx: dict[str, Any], paths: list[str]) -> int:
    storage: Storage = ctx["storage"]
    deleted = 0
    for relative_path in paths:
        try:
            storage.absolute(relative_path).unlink()
            deleted += 1
        except (FileNotFoundError, ValueError):
            continue
    return deleted


async def purge_trash(ctx: dict[str, Any]) -> int:
    db: asyncpg.Pool = ctx["db"]
    days = (await load_config(db, fresh=True)).trash.days
    async with db.acquire() as conn, conn.transaction():
        result = await purge_assets(
            conn, "a.deleted_at IS NOT NULL AND a.deleted_at < now() - make_interval(days => $1)", Params(days)
        )
    await delete_files(ctx, result.paths)
    return result.count


async def delete_user(ctx: dict[str, Any], user_id: str) -> None:
    db: asyncpg.Pool = ctx["db"]
    storage: Storage = ctx["storage"]
    owner_id = UUID(user_id)
    async with db.acquire() as conn, conn.transaction():
        result = await purge_assets(conn, "a.owner_id = $1", Params(owner_id))
        await conn.execute("DELETE FROM users WHERE id = $1 AND deleted_at IS NOT NULL", owner_id)
    await delete_files(ctx, result.paths)
    for folder in USER_STORAGE_FOLDERS:
        await asyncio.to_thread(shutil.rmtree, storage.root / folder / user_id, ignore_errors=True)


async def _announce(ctx: dict[str, Any], asset_id: UUID, event: str) -> None:
    row = await ctx["db"].fetchrow(f"SELECT {ASSET_COLUMNS} FROM assets a WHERE a.id = $1", asset_id)
    if row:
        await publish_event(ctx["redis"], event, asset_response(row), user_id=str(row["owner_id"]))


async def ping(ctx: dict[str, Any], nonce: str) -> str:
    await publish_event(ctx["redis"], "job.ping", {"nonce": nonce})
    return nonce
