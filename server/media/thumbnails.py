import subprocess
import tempfile
from pathlib import Path

import pyvips

from server.media.thumbhash import MAX_SIDE, rgba_to_thumbhash

EMBEDDED_PREVIEW_TAGS = ["JpgFromRaw", "PreviewImage", "OtherImage"]


class ThumbnailError(RuntimeError):
    pass


def _to_srgb(image: pyvips.Image) -> pyvips.Image:
    if image.hasalpha():
        image = image.flatten(background=[0, 0, 0])
    if image.interpretation not in ("srgb", "b-w"):
        image = image.colourspace("srgb")
    if image.format != "uchar":
        image = image.cast("uchar")
    return image


def _load_preview(source: Path, long_side: int) -> pyvips.Image:
    return pyvips.Image.thumbnail(str(source), long_side, height=long_side, size="down")


def _extract_embedded_preview(source: Path, destination: Path) -> bool:
    for tag in EMBEDDED_PREVIEW_TAGS:
        with destination.open("wb") as output:
            subprocess.run(["exiftool", "-b", f"-{tag}", str(source)], stdout=output, stderr=subprocess.DEVNULL, check=False)
        if destination.stat().st_size > 0:
            return True
    return False


def _open_image(source: Path, scratch_dir: Path, long_side: int) -> pyvips.Image:
    try:
        return _load_preview(source, long_side)
    except pyvips.Error as load_error:
        embedded = scratch_dir / "embedded.jpg"
        if not _extract_embedded_preview(source, embedded):
            raise ThumbnailError(f"cannot decode {source.name}: {load_error}") from load_error
        return _load_preview(embedded, long_side).copy_memory()


def write_image_thumbnails(
    source: Path, thumbnail: Path, preview: Path, *, thumbnail_size: int, preview_size: int, quality: int
) -> tuple[int, int, bytes]:
    thumbnail.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=thumbnail.parent) as scratch:
        image = _to_srgb(_open_image(source, Path(scratch), preview_size)).copy_memory()
        image.jpegsave(str(preview), Q=quality, strip=True, optimize_coding=True)
        scale = min(1.0, thumbnail_size / min(image.width, image.height))
        small = image.resize(scale) if scale < 1 else image
        small.webpsave(str(thumbnail), Q=quality, strip=True)
        return image.width, image.height, _thumbhash(image)


def _thumbhash(image: pyvips.Image) -> bytes:
    tiny = image.thumbnail_image(MAX_SIDE, height=MAX_SIDE)
    if tiny.bands < 3:
        tiny = tiny.colourspace("srgb")
    rgba = tiny.bandjoin(255).cast("uchar")
    return rgba_to_thumbhash(rgba.width, rgba.height, rgba.write_to_memory())
