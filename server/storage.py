from pathlib import Path
from uuid import UUID


def _shard(asset_id: UUID) -> Path:
    text = str(asset_id)
    return Path(text[:2]) / text[2:4]


class Storage:
    def __init__(self, root: Path, external_roots: list[Path] | None = None) -> None:
        self.root = root.resolve()
        self.temp_dir = self.root / "tmp"
        self.phone_staging_dir = self.temp_dir / "phones"
        self.external_roots = [path.resolve() for path in external_roots or []]

    def is_external(self, path: Path) -> bool:
        resolved = path.resolve()
        return any(resolved.is_relative_to(root) for root in self.external_roots)

    def ensure_layout(self) -> None:
        for name in ("upload", "library", "thumbs", "encoded-video", "tmp"):
            (self.root / name).mkdir(parents=True, exist_ok=True)

    def absolute(self, relative_path: str) -> Path:
        if Path(relative_path).is_absolute():
            if not self.is_external(Path(relative_path)):
                raise ValueError(f"path outside allowed library roots: {relative_path}")
            return Path(relative_path).resolve()
        path = (self.root / relative_path).resolve()
        if not path.is_relative_to(self.root):
            raise ValueError(f"path escapes media root: {relative_path}")
        return path

    def relative(self, path: Path) -> str:
        return str(path.relative_to(self.root))

    def original_path(self, owner_id: UUID, asset_id: UUID, extension: str) -> Path:
        return self.root / "upload" / str(owner_id) / _shard(asset_id) / f"{asset_id}{extension}"

    def thumbnail_path(self, owner_id: UUID, asset_id: UUID) -> Path:
        return self.root / "thumbs" / str(owner_id) / _shard(asset_id) / f"{asset_id}-thumbnail.webp"

    def preview_path(self, owner_id: UUID, asset_id: UUID) -> Path:
        return self.root / "thumbs" / str(owner_id) / _shard(asset_id) / f"{asset_id}-preview.jpeg"

    def encoded_video_path(self, owner_id: UUID, asset_id: UUID) -> Path:
        return self.root / "encoded-video" / str(owner_id) / _shard(asset_id) / f"{asset_id}.mp4"
