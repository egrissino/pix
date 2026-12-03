import asyncio
import binascii
import hashlib
from base64 import b64decode
from datetime import datetime
from pathlib import Path
from typing import Annotated, BinaryIO, Literal
from uuid import UUID, uuid4

import asyncpg
from fastapi import APIRouter, File, Form, HTTPException, Query, Response, UploadFile
from fastapi.responses import FileResponse
from pydantic import Field

from server.access import Requester, readable_asset_clause
from server.api.deps import CurrentAuth, CurrentRequester, Db, Jobs, StorageDep
from server.db import Params
from server.ingest import OriginalFile, QuotaExceeded, ingest_original
from server.lifecycle import purge_assets, schedule_file_deletion
from server.media.types import media_type_for
from server.schemas import ASSET_COLUMNS, EXIF_COLUMNS, CamelModel, Visibility, asset_response
from server.storage import Storage
from server.system_config import load_config

router = APIRouter(prefix="/assets", tags=["assets"])

COPY_CHUNK_BYTES = 1024 * 1024
SHA1_HEX_LENGTH = 40
MAX_BULK_IDS = 10_000
PLAYBACK_MIME_OVERRIDES = {"video/quicktime": "video/mp4"}
DERIVED_FILE_CACHE = "private, max-age=86400"
ORIGINAL_FILE_CACHE = "private, max-age=86400, no-transform"

DELETABLE = "(a.library_id IS NULL OR a.is_offline)"

AssetIds = Annotated[list[UUID], Field(min_length=1, max_length=MAX_BULK_IDS)]


class ChecksumItem(CamelModel):
    id: str
    checksum: str


class BulkUploadCheck(CamelModel):
    assets: list[ChecksumItem] = Field(max_length=5000)


class UpdateAsset(CamelModel):
    is_favorite: bool | None = None
    visibility: Visibility | None = None


class BulkUpdateAssets(UpdateAsset):
    ids: AssetIds


class DeleteAssets(CamelModel):
    ids: AssetIds
    force: bool = False


def _decode_checksum(value: str) -> bytes | None:
    try:
        if len(value) == SHA1_HEX_LENGTH:
            return bytes.fromhex(value)
        return b64decode(value, validate=True)
    except (ValueError, binascii.Error):
        return None


def _copy_and_hash(source: BinaryIO, destination: Path) -> tuple[bytes, int]:
    digest = hashlib.sha1(usedforsecurity=False)
    size = 0
    with destination.open("wb") as output:
        while chunk := source.read(COPY_CHUNK_BYTES):
            digest.update(chunk)
            output.write(chunk)
            size += len(chunk)
    return digest.digest(), size


async def get_readable_asset(db: asyncpg.Pool, requester: Requester, asset_id: UUID, columns: str) -> asyncpg.Record:
    params = Params(asset_id)
    condition = readable_asset_clause(requester, params)
    row = await db.fetchrow(
        f"SELECT {columns} FROM assets a LEFT JOIN asset_exif e ON e.asset_id = a.id WHERE a.id = $1 AND {condition}",
        *params.values,
    )
    if row is None:
        raise HTTPException(status_code=404, detail="Asset not found")
    return row


async def get_owned_asset(db: asyncpg.Pool, auth: CurrentAuth, asset_id: UUID, columns: str) -> asyncpg.Record:
    row = await db.fetchrow(
        f"SELECT {columns} FROM assets a LEFT JOIN asset_exif e ON e.asset_id = a.id WHERE a.id = $1 AND a.owner_id = $2",
        asset_id, auth.user_id,
    )
    if row is None:
        raise HTTPException(status_code=404, detail="Asset not found")
    return row


def _file_or_404(storage: Storage, relative_path: str | None) -> Path:
    if relative_path is None:
        raise HTTPException(status_code=404, detail="File not available yet")
    path = storage.absolute(relative_path)
    if not path.is_file():
        raise HTTPException(status_code=404, detail="File missing on disk")
    return path


def shared_asset_response(row: asyncpg.Record, requester: Requester, *, with_exif: bool) -> dict:
    response = asset_response(row, with_exif=with_exif)
    if requester.share and not requester.share.show_metadata:
        response.pop("exifInfo", None)
        response["originalFileName"] = ""
    return response


@router.post("", status_code=201)
async def upload_asset(
    response: Response,
    auth: CurrentAuth,
    db: Db,
    jobs: Jobs,
    storage: StorageDep,
    asset_data: Annotated[UploadFile, File(alias="assetData")],
    file_created_at: Annotated[datetime, Form(alias="fileCreatedAt")],
    file_modified_at: Annotated[datetime, Form(alias="fileModifiedAt")],
    device_asset_id: Annotated[str, Form(alias="deviceAssetId", max_length=500)] = "",
    device_id: Annotated[str, Form(alias="deviceId", max_length=200)] = "WEB",
) -> dict:
    file_name = Path(asset_data.filename or "upload").name
    extension = Path(file_name).suffix.lower()
    media_type = media_type_for(extension)
    if media_type is None:
        raise HTTPException(status_code=400, detail=f"Unsupported file type: {extension or 'none'}")

    temp_path = storage.temp_dir / f"{uuid4().hex}{extension}"
    try:
        checksum, size = await asyncio.to_thread(_copy_and_hash, asset_data.file, temp_path)
        original = OriginalFile(
            path=temp_path,
            checksum=checksum,
            size=size,
            file_name=file_name,
            media_type=media_type,
            created_at=file_created_at,
            modified_at=file_modified_at,
            device_id=device_id,
            device_asset_id=device_asset_id,
        )
        try:
            asset_id, created = await ingest_original(db, storage, auth.user_id, original)
        except QuotaExceeded as error:
            raise HTTPException(status_code=400, detail=str(error)) from error
        if not created:
            response.status_code = 200
            return {"id": str(asset_id), "status": "duplicate"}
    finally:
        temp_path.unlink(missing_ok=True)
        await asset_data.close()

    await jobs.enqueue_job("extract_metadata", str(asset_id))
    return {"id": str(asset_id), "status": "created"}


@router.post("/bulk-upload-check")
async def bulk_upload_check(body: BulkUploadCheck, auth: CurrentAuth, db: Db) -> dict:
    decoded = {item.id: _decode_checksum(item.checksum) for item in body.assets}
    rows = await db.fetch(
        "SELECT id, checksum FROM assets WHERE owner_id = $1 AND checksum = ANY($2::bytea[]) AND library_id IS NULL",
        auth.user_id, [checksum for checksum in decoded.values() if checksum],
    )
    existing = {row["checksum"]: row["id"] for row in rows}
    results = []
    for item_id, checksum in decoded.items():
        if checksum is None:
            results.append({"id": item_id, "action": "reject", "reason": "invalid-checksum"})
        elif checksum in existing:
            results.append({"id": item_id, "action": "reject", "reason": "duplicate", "assetId": str(existing[checksum])})
        else:
            results.append({"id": item_id, "action": "accept"})
    return {"results": results}


@router.put("", status_code=204)
async def bulk_update_assets(body: BulkUpdateAssets, auth: CurrentAuth, db: Db) -> None:
    await db.execute(
        "UPDATE assets SET is_favorite = coalesce($3, is_favorite), visibility = coalesce($4, visibility), "
        "updated_at = now() WHERE id = ANY($1::uuid[]) AND owner_id = $2",
        body.ids, auth.user_id, body.is_favorite, body.visibility,
    )


@router.delete("", status_code=204)
async def delete_assets(body: DeleteAssets, auth: CurrentAuth, db: Db, jobs: Jobs) -> None:
    config = await load_config(db)
    if body.force or not config.trash.enabled:
        params = Params(body.ids, auth.user_id)
        async with db.acquire() as conn, conn.transaction():
            result = await purge_assets(conn, f"a.id = ANY($1::uuid[]) AND a.owner_id = $2 AND {DELETABLE}", params)
        await schedule_file_deletion(jobs, result.paths)
        return
    await db.execute(
        "UPDATE assets a SET deleted_at = now(), updated_at = now() "
        f"WHERE a.id = ANY($1::uuid[]) AND a.owner_id = $2 AND a.deleted_at IS NULL AND {DELETABLE}",
        body.ids, auth.user_id,
    )


@router.get("/{asset_id}")
async def get_asset(asset_id: UUID, requester: CurrentRequester, db: Db) -> dict:
    row = await get_readable_asset(db, requester, asset_id, f"{ASSET_COLUMNS}, {EXIF_COLUMNS}")
    return shared_asset_response(row, requester, with_exif=True)


@router.put("/{asset_id}")
async def update_asset(asset_id: UUID, body: UpdateAsset, auth: CurrentAuth, db: Db) -> dict:
    await get_owned_asset(db, auth, asset_id, "a.id")
    await db.execute(
        "UPDATE assets SET is_favorite = coalesce($2, is_favorite), visibility = coalesce($3, visibility), "
        "updated_at = now() WHERE id = $1",
        asset_id, body.is_favorite, body.visibility,
    )
    row = await get_owned_asset(db, auth, asset_id, f"{ASSET_COLUMNS}, {EXIF_COLUMNS}")
    return asset_response(row, with_exif=True)


@router.get("/{asset_id}/thumbnail")
async def get_thumbnail(
    asset_id: UUID,
    requester: CurrentRequester,
    db: Db,
    storage: StorageDep,
    size: Literal["thumbnail", "preview"] = Query("thumbnail"),
) -> FileResponse:
    row = await get_readable_asset(db, requester, asset_id, "a.thumbnail_path, a.preview_path")
    path = _file_or_404(storage, row["thumbnail_path"] if size == "thumbnail" else row["preview_path"])
    media_type = "image/webp" if size == "thumbnail" else "image/jpeg"
    return FileResponse(path, media_type=media_type, headers={"Cache-Control": DERIVED_FILE_CACHE})


@router.get("/{asset_id}/original")
async def get_original(asset_id: UUID, requester: CurrentRequester, db: Db, storage: StorageDep) -> FileResponse:
    if requester.share and not requester.share.allow_download:
        raise HTTPException(status_code=403, detail="Downloads are disabled for this link")
    row = await get_readable_asset(db, requester, asset_id, "a.original_path, a.original_file_name, a.mime_type")
    return FileResponse(
        _file_or_404(storage, row["original_path"]),
        media_type=row["mime_type"],
        filename=row["original_file_name"],
        content_disposition_type="inline",
        headers={"Cache-Control": ORIGINAL_FILE_CACHE},
    )


@router.get("/{asset_id}/video/playback")
async def play_video(asset_id: UUID, requester: CurrentRequester, db: Db, storage: StorageDep) -> FileResponse:
    row = await get_readable_asset(db, requester, asset_id, "a.type, a.original_path, a.encoded_video_path, a.mime_type")
    if row["type"] != "VIDEO":
        raise HTTPException(status_code=400, detail="Asset is not a video")
    if row["encoded_video_path"]:
        return FileResponse(_file_or_404(storage, row["encoded_video_path"]), media_type="video/mp4")
    media_type = PLAYBACK_MIME_OVERRIDES.get(row["mime_type"], row["mime_type"])
    return FileResponse(_file_or_404(storage, row["original_path"]), media_type=media_type)
