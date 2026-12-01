import json
import time
from typing import Literal

import asyncpg
from pydantic import ConfigDict, Field, field_validator

from server.schemas import CamelModel
from server.storage_template import DEFAULT_TEMPLATE, validate_template

CONFIG_KEY = "system-config"
CACHE_TTL_S = 10


class ConfigSection(CamelModel):
    model_config = ConfigDict(extra="ignore")


class TrashConfig(ConfigSection):
    enabled: bool = True
    days: int = Field(default=30, ge=1, le=3650)


class ImageConfig(ConfigSection):
    thumbnail_size: int = Field(default=250, ge=64, le=1024)
    preview_size: int = Field(default=1440, ge=480, le=4096)
    quality: int = Field(default=80, ge=30, le=100)


class FfmpegConfig(ConfigSection):
    transcode: Literal["required", "all", "disabled"] = "required"
    target_resolution: int = Field(default=720, ge=240, le=4320)
    crf: int = Field(default=23, ge=0, le=51)
    preset: Literal["ultrafast", "superfast", "veryfast", "faster", "fast", "medium", "slow", "slower"] = "veryfast"


class StorageTemplateConfig(ConfigSection):
    enabled: bool = False
    template: str = DEFAULT_TEMPLATE

    @field_validator("template")
    @classmethod
    def _valid_template(cls, value: str) -> str:
        return validate_template(value)


class LibraryConfig(ConfigSection):
    nightly_scan: bool = True


class SystemConfig(ConfigSection):
    trash: TrashConfig = TrashConfig()
    image: ImageConfig = ImageConfig()
    ffmpeg: FfmpegConfig = FfmpegConfig()
    storage_template: StorageTemplateConfig = StorageTemplateConfig()
    library: LibraryConfig = LibraryConfig()


_cache: tuple[float, SystemConfig] | None = None


async def load_config(db: asyncpg.Pool, *, fresh: bool = False) -> SystemConfig:
    global _cache
    if not fresh and _cache and time.monotonic() - _cache[0] < CACHE_TTL_S:
        return _cache[1]
    stored = await db.fetchval("SELECT value FROM system_metadata WHERE key = $1", CONFIG_KEY)
    config = SystemConfig.model_validate(json.loads(stored)) if stored else SystemConfig()
    _cache = (time.monotonic(), config)
    return config


async def save_config(db: asyncpg.Pool, config: SystemConfig) -> SystemConfig:
    global _cache
    await db.execute(
        "INSERT INTO system_metadata (key, value) VALUES ($1, $2::jsonb) "
        "ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value",
        CONFIG_KEY, config.model_dump_json(by_alias=True),
    )
    _cache = (time.monotonic(), config)
    return config
