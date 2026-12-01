import re
from datetime import datetime
from collections.abc import Iterator
from pathlib import Path, PurePosixPath

TOKEN = re.compile(r"\{\{\s*(\w+)\s*\}\}")
UNSAFE_CHARACTERS = re.compile(r'[\x00-\x1f/\\:*?"<>|]')
MONTH_NAMES = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
MAX_COLLISION_SUFFIX = 10_000
DEFAULT_TEMPLATE = "{{y}}/{{y}}-{{MM}}-{{dd}}/{{filename}}"


def _tokens(taken: datetime, file_name: str, asset_type: str, asset_id: str) -> dict[str, str]:
    return {
        "y": f"{taken.year:04d}",
        "yy": f"{taken.year % 100:02d}",
        "MM": f"{taken.month:02d}",
        "MMM": MONTH_NAMES[taken.month - 1],
        "dd": f"{taken.day:02d}",
        "hh": f"{taken.hour:02d}",
        "mm": f"{taken.minute:02d}",
        "ss": f"{taken.second:02d}",
        "filename": PurePosixPath(file_name).stem,
        "filetype": "VID" if asset_type == "VIDEO" else "IMG",
        "assetId": asset_id,
    }


SUPPORTED_TOKENS = sorted(_tokens(datetime(2000, 1, 1), "a.jpg", "IMAGE", "id"))


def validate_template(template: str) -> str:
    template = template.strip().strip("/")
    if not template:
        raise ValueError("Template must not be empty")
    unknown = sorted({name for name in TOKEN.findall(template) if name not in SUPPORTED_TOKENS})
    if unknown:
        raise ValueError(f"Unknown variables: {', '.join(unknown)}")
    if not {"filename", "assetId"} & set(TOKEN.findall(template)):
        raise ValueError("Template must include {{filename}} or {{assetId}}")
    if any(part in ("..", ".") for part in template.split("/")):
        raise ValueError("Template must not contain '.' or '..' folders")
    return template


def _clean(component: str) -> str:
    cleaned = UNSAFE_CHARACTERS.sub("_", component).strip().strip(".")
    return cleaned or "_"


def render_relative_path(template: str, *, taken: datetime, file_name: str, asset_type: str, asset_id: str, extension: str) -> Path:
    values = _tokens(taken, file_name, asset_type, asset_id)
    components = [_clean(TOKEN.sub(lambda match: values[match.group(1)], part)) for part in template.split("/") if part]
    components[-1] = f"{components[-1]}{extension.lower()}"
    return Path(*components)


def clean_component(component: str) -> str:
    return _clean(component)


def candidate_paths(desired: Path) -> Iterator[Path]:
    yield desired
    for suffix in range(1, MAX_COLLISION_SUFFIX):
        yield desired.with_name(f"{desired.stem}+{suffix}{desired.suffix}")
