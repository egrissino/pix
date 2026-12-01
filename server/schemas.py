from base64 import b64encode
from typing import Annotated, Any, Literal

import asyncpg
from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from pydantic.alias_generators import to_camel

Email = Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=320, pattern=r"^[^@\s]+@[^@\s]+$")]
NewPassword = Annotated[str, StringConstraints(min_length=8, max_length=1024)]
Name = Annotated[str, StringConstraints(strip_whitespace=True, max_length=200)]
Visibility = Literal["timeline", "archive", "hidden"]


class CamelModel(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True, extra="forbid")


def user_response(row: asyncpg.Record) -> dict[str, Any]:
    return {
        "id": str(row["id"]),
        "email": row["email"],
        "name": row["name"],
        "isAdmin": row["is_admin"],
        "shouldChangePassword": row["should_change_password"],
        "storageLabel": row["storage_label"],
        "quotaSizeInBytes": row["quota_size_bytes"],
        "quotaUsageInBytes": row["quota_usage_bytes"],
        "createdAt": row["created_at"].isoformat(),
        "updatedAt": row["updated_at"].isoformat(),
    }


ASSET_COLUMNS = (
    "a.id, a.owner_id, a.type, a.original_file_name, a.mime_type, a.file_size, a.file_created_at, "
    "a.file_modified_at, a.taken_at, a.local_date_time, a.width, a.height, a.duration_ms, a.is_favorite, "
    "a.visibility, a.thumbhash, a.created_at, a.updated_at, a.deleted_at, "
    "a.live_photo_video_id, a.thumbnail_path IS NOT NULL AS has_thumbnail"
)

EXIF_COLUMNS = (
    "e.make, e.model, e.lens_model, e.f_number, e.exposure_time, e.iso, e.focal_length, e.latitude, "
    "e.longitude, e.orientation, e.description, e.time_zone, e.date_time_original"
)


def _optional_iso(value: Any) -> str | None:
    return value.isoformat() if value is not None else None


def asset_response(row: asyncpg.Record, *, with_exif: bool = False) -> dict[str, Any]:
    response = {
        "id": str(row["id"]),
        "ownerId": str(row["owner_id"]),
        "type": row["type"],
        "originalFileName": row["original_file_name"],
        "originalMimeType": row["mime_type"],
        "fileSize": row["file_size"],
        "fileCreatedAt": row["file_created_at"].isoformat(),
        "fileModifiedAt": row["file_modified_at"].isoformat(),
        "takenAt": row["taken_at"].isoformat(),
        "localDateTime": row["local_date_time"].isoformat(),
        "width": row["width"],
        "height": row["height"],
        "duration": row["duration_ms"],
        "isFavorite": row["is_favorite"],
        "visibility": row["visibility"],
        "livePhotoVideoId": str(row["live_photo_video_id"]) if row["live_photo_video_id"] else None,
        "thumbhash": b64encode(row["thumbhash"]).decode() if row["thumbhash"] else None,
        "hasThumbnail": row["has_thumbnail"],
        "isTrashed": row["deleted_at"] is not None,
        "createdAt": row["created_at"].isoformat(),
        "updatedAt": row["updated_at"].isoformat(),
    }
    if with_exif:
        response["exifInfo"] = {
            "make": row["make"],
            "model": row["model"],
            "lensModel": row["lens_model"],
            "fNumber": row["f_number"],
            "exposureTime": row["exposure_time"],
            "iso": row["iso"],
            "focalLength": row["focal_length"],
            "latitude": row["latitude"],
            "longitude": row["longitude"],
            "orientation": row["orientation"],
            "description": row["description"] or "",
            "timeZone": row["time_zone"],
            "dateTimeOriginal": _optional_iso(row["date_time_original"]),
        }
    return response


class Paging(CamelModel):
    limit: int = Field(default=100, ge=1, le=1000)
