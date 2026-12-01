import asyncio
import json
from pathlib import Path
from typing import Any

BROWSER_VIDEO_CODECS = {"h264", "vp9", "av1"}
BROWSER_AUDIO_CODECS = {"aac", "mp3", "opus", "vorbis", "flac"}
BROWSER_PIXEL_FORMATS = {"yuv420p", "yuvj420p"}
BROWSER_CONTAINER_MIME_TYPES = {"video/mp4", "video/quicktime", "video/webm"}


def scale_filter(short_side: int) -> str:
    return (
        f"scale=w='if(gt(iw,ih),-2,trunc(min(iw,{short_side})/2)*2)'"
        f":h='if(gt(iw,ih),trunc(min(ih,{short_side})/2)*2,-2)'"
    )


class VideoError(RuntimeError):
    pass


async def _run(*command: str) -> bytes:
    process = await asyncio.create_subprocess_exec(
        *command, stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
    )
    output, errors = await process.communicate()
    if process.returncode != 0:
        raise VideoError(f"{command[0]} failed: {errors.decode(errors='replace')[-500:]}")
    return output


async def probe(source: Path) -> dict[str, Any]:
    output = await _run("ffprobe", "-v", "error", "-print_format", "json", "-show_streams", "-show_format", str(source))
    return json.loads(output)


def _first_stream(info: dict[str, Any], codec_type: str) -> dict[str, Any] | None:
    return next((stream for stream in info.get("streams", []) if stream.get("codec_type") == codec_type), None)


def needs_transcode(info: dict[str, Any], mime_type: str) -> bool:
    video = _first_stream(info, "video")
    audio = _first_stream(info, "audio")
    if video is None or mime_type not in BROWSER_CONTAINER_MIME_TYPES:
        return True
    if video.get("codec_name") not in BROWSER_VIDEO_CODECS or video.get("pix_fmt") not in BROWSER_PIXEL_FORMATS:
        return True
    return audio is not None and audio.get("codec_name") not in BROWSER_AUDIO_CODECS


async def extract_frame(source: Path, destination: Path) -> None:
    await _run(
        "ffmpeg", "-nostdin", "-y", "-v", "error", "-i", str(source),
        "-vf", "thumbnail=30", "-frames:v", "1", "-update", "1", str(destination),
    )


async def transcode(source: Path, destination: Path, *, short_side: int, crf: int, preset: str) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    partial = destination.with_suffix(".partial.mp4")
    await _run(
        "ffmpeg", "-nostdin", "-y", "-v", "error", "-i", str(source),
        "-map", "0:v:0", "-map", "0:a:0?",
        "-c:v", "libx264", "-preset", preset, "-crf", str(crf), "-pix_fmt", "yuv420p", "-vf", scale_filter(short_side),
        "-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart", str(partial),
    )
    partial.replace(destination)
