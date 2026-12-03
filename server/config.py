from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

PACKAGE_DIR = Path(__file__).resolve().parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="PIX_", env_file=".env", extra="ignore")

    database_url: str = "postgresql://pix:pix@database:5432/pix"
    redis_url: str = "redis://redis:6379/0"
    media_location: Path = Path("./data")
    external_roots: list[Path] = [Path("/external")]
    static_dir: Path = PACKAGE_DIR.parent / "static"
    egress_guard: bool = True
    model_dir: Path = PACKAGE_DIR.parent / "models"
    clip_model: str = "ViT-B-32__openai"
    ml_threads: int = 4
    phone_bridge_socket: Path = Path("/run/pix-phones/bridge.sock")
    phone_pairings: Path = Path("/pairings")
    icloud_bridge_socket: Path = Path("/run/pix-icloud/bridge.sock")
    icloud_sessions: Path = Path("/icloud-sessions")
    icloud_downloads: Path = Path("/icloud-downloads")
    photoc_bridge_socket: Path = Path("/run/pix-photoc/bridge.sock")
    photoc_vnc_dir: Path = Path("/run/pix-photoc/vnc")
    photoc_sessions: Path = Path("/photoc-sessions")

    @property
    def clip_model_dir(self) -> Path:
        return self.model_dir / self.clip_model

    @property
    def internal_service_urls(self) -> list[str]:
        return [self.database_url, self.redis_url]


@lru_cache
def get_settings() -> Settings:
    return Settings()
