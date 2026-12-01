import asyncio
import json
import re
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

DATE_TAGS = [
    "SubSecDateTimeOriginal",
    "DateTimeOriginal",
    "SubSecCreateDate",
    "CreationDate",
    "CreateDate",
    "SubSecMediaCreateDate",
    "MediaCreateDate",
    "DateTimeCreated",
]
OFFSET_TAGS = ["OffsetTimeOriginal", "OffsetTimeDigitized", "OffsetTime"]
DESCRIPTION_TAGS = ["ImageDescription", "Description", "Caption-Abstract"]
LIVE_PHOTO_TAGS = ["ContentIdentifier", "MediaGroupUUID"]
ROTATED_ORIENTATIONS = {5, 6, 7, 8}
EXIF_DATE = re.compile(
    r"^(\d{4}):(\d{2}):(\d{2})[ T](\d{2}):(\d{2}):(\d{2})(\.\d+)?\s*(Z|[+-]\d{2}:?\d{2})?"
)
UTC_OFFSET = re.compile(r"^([+-])(\d{2}):?(\d{2})$")


EXIFTOOL_READY = b"{ready}\n"
EXIFTOOL_TIMEOUT_S = 120
EXIFTOOL_OUTPUT_LIMIT = 32 * 1024 * 1024


class ExifTool:
    def __init__(self) -> None:
        self._process: asyncio.subprocess.Process | None = None
        self._lock = asyncio.Lock()

    async def _ensure_running(self) -> asyncio.subprocess.Process:
        if self._process is None or self._process.returncode is not None:
            self._process = await asyncio.create_subprocess_exec(
                "exiftool", "-stay_open", "True", "-@", "-",
                "-common_args", "-json", "-n", "-api", "largefilesupport=1",
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
                limit=EXIFTOOL_OUTPUT_LIMIT,
            )
        return self._process

    async def read_tags(self, path: Path) -> dict[str, Any]:
        text = str(path)
        if "\n" in text or "\r" in text:
            return {}
        async with self._lock:
            process = await self._ensure_running()
            try:
                process.stdin.write(f"{text}\n-execute\n".encode())
                await process.stdin.drain()
                output = await asyncio.wait_for(process.stdout.readuntil(EXIFTOOL_READY), EXIFTOOL_TIMEOUT_S)
            except (TimeoutError, asyncio.IncompleteReadError, asyncio.LimitOverrunError, ConnectionError):
                process.kill()
                self._process = None
                return {}
        try:
            parsed = json.loads(output[: -len(EXIFTOOL_READY)] or b"[]")
        except json.JSONDecodeError:
            return {}
        return parsed[0] if parsed else {}

    async def close(self) -> None:
        if self._process and self._process.returncode is None:
            self._process.stdin.write(b"-stay_open\nFalse\n")
            await self._process.stdin.drain()
            await self._process.wait()


def _parse_offset(value: Any) -> timezone | None:
    if not isinstance(value, str):
        return None
    if value == "Z":
        return UTC
    match = UTC_OFFSET.match(value.strip())
    if not match:
        return None
    sign, hours, minutes = match.groups()
    delta = timedelta(hours=int(hours), minutes=int(minutes))
    return timezone(-delta if sign == "-" else delta)


def _parse_exif_date(value: Any) -> tuple[datetime, timezone | None] | None:
    if not isinstance(value, str):
        return None
    match = EXIF_DATE.match(value.strip())
    if not match:
        return None
    year, month, day, hour, minute, second, fraction, offset = match.groups()
    try:
        naive = datetime(int(year), int(month), int(day), int(hour), int(minute), int(second))
    except ValueError:
        return None
    if fraction:
        naive += timedelta(microseconds=round(float(fraction) * 1_000_000))
    return naive, _parse_offset(offset) if offset else None


def _first(tags: dict[str, Any], names: list[str]) -> Any:
    return next((tags[name] for name in names if tags.get(name) not in (None, "")), None)


def _number(value: Any) -> float | None:
    return float(value) if isinstance(value, int | float) else None


def _exposure_text(seconds: float | None) -> str | None:
    if not seconds or seconds <= 0:
        return None
    if seconds >= 1:
        return f"{seconds:g}"
    return f"1/{round(1 / seconds)}"


def _coordinates(tags: dict[str, Any]) -> tuple[float | None, float | None]:
    position = tags.get("GPSPosition")
    if isinstance(position, str) and len(position.split()) == 2:
        latitude, longitude = (float(part) for part in position.split())
    else:
        latitude, longitude = _number(tags.get("GPSLatitude")), _number(tags.get("GPSLongitude"))
        if latitude is not None and tags.get("GPSLatitudeRef") == "S":
            latitude = -abs(latitude)
        if longitude is not None and tags.get("GPSLongitudeRef") == "W":
            longitude = -abs(longitude)
    if latitude is None or longitude is None or (latitude == 0 and longitude == 0):
        return None, None
    if not (-90 <= latitude <= 90 and -180 <= longitude <= 180):
        return None, None
    return latitude, longitude


@dataclass
class AssetMetadata:
    taken_at: datetime
    local_date_time: datetime
    time_zone: str | None
    date_time_original: datetime | None
    width: int | None
    height: int | None
    duration_ms: int | None
    exif: dict[str, Any] = field(default_factory=dict)


def parse_metadata(tags: dict[str, Any], *, is_video: bool, fallback: datetime) -> AssetMetadata:
    parsed_date = _parse_exif_date(_first(tags, DATE_TAGS))
    offset = None
    if parsed_date:
        local, offset = parsed_date
        offset = offset or _parse_offset(_first(tags, OFFSET_TAGS))
        if offset is None and is_video:
            offset = UTC
        taken_at = local.replace(tzinfo=offset or UTC)
        if offset is UTC and is_video:
            local = taken_at.replace(tzinfo=None)
    else:
        taken_at = fallback.astimezone(UTC)
        local = taken_at.replace(tzinfo=None)

    width = tags.get("ImageWidth") if isinstance(tags.get("ImageWidth"), int) else None
    height = tags.get("ImageHeight") if isinstance(tags.get("ImageHeight"), int) else None
    orientation = tags.get("Orientation") if isinstance(tags.get("Orientation"), int) else None
    rotation = tags.get("Rotation") if isinstance(tags.get("Rotation"), int | float) else 0
    if orientation in ROTATED_ORIENTATIONS or int(rotation) % 180 == 90:
        width, height = height, width

    duration = _number(tags.get("Duration"))
    latitude, longitude = _coordinates(tags)
    description = _first(tags, DESCRIPTION_TAGS)

    return AssetMetadata(
        taken_at=taken_at,
        local_date_time=local,
        time_zone=taken_at.strftime("%z") if parsed_date and offset else None,
        date_time_original=taken_at if parsed_date else None,
        width=width,
        height=height,
        duration_ms=round(duration * 1000) if is_video and duration else None,
        exif={
            "make": _first(tags, ["Make"]),
            "model": _first(tags, ["Model"]),
            "lens_model": _first(tags, ["LensModel", "LensID", "Lens"]),
            "f_number": _number(_first(tags, ["FNumber", "Aperture"])),
            "exposure_time": _exposure_text(_number(_first(tags, ["ExposureTime", "ShutterSpeed"]))),
            "iso": int(iso) if isinstance(iso := _first(tags, ["ISO"]), int | float) else None,
            "focal_length": _number(tags.get("FocalLength")),
            "latitude": latitude,
            "longitude": longitude,
            "orientation": orientation,
            "description": str(description) if description is not None else "",
            "live_photo_cid": str(cid) if (cid := _first(tags, LIVE_PHOTO_TAGS)) is not None else None,
        },
    )
