from datetime import datetime
from typing import Any, NamedTuple

from server.bridge_client import UnixSocketBridge

DISCOVER_TIMEOUT_S = 60
PAIR_TIMEOUT_S = 90
LIST_TIMEOUT_S = 30 * 60
COPY_TIMEOUT_S = 60 * 60


class CameraRollFile(NamedTuple):
    path: str
    size: int
    modified_at: datetime


class CameraRoll(NamedTuple):
    via: str
    files: list[CameraRollFile]


class CopiedFile(NamedTuple):
    path: str
    staged: str | None
    error: str | None


class PhoneBridge(UnixSocketBridge):
    service_name = "phone service"

    async def devices(self) -> dict[str, Any]:
        return await self._request("GET", "/devices", DISCOVER_TIMEOUT_S)

    async def pair(self, udid: str) -> dict[str, Any]:
        return await self._request("POST", f"/devices/{udid}/pair", PAIR_TIMEOUT_S)

    async def forget(self, udid: str) -> None:
        await self._request("DELETE", f"/devices/{udid}/pairing", DISCOVER_TIMEOUT_S)

    async def camera_roll(self, udid: str, via: str) -> CameraRoll:
        result = await self._request("POST", f"/devices/{udid}/files", LIST_TIMEOUT_S, {"via": via})
        files = [
            CameraRollFile(entry["path"], entry["size"], datetime.fromisoformat(entry["modifiedAt"]))
            for entry in result["files"]
        ]
        return CameraRoll(result["via"], files)

    async def copy(self, udid: str, via: str, paths: list[str], folder: str) -> list[CopiedFile]:
        result = await self._request(
            "POST", f"/devices/{udid}/copy", COPY_TIMEOUT_S, {"via": via, "paths": paths, "folder": folder}
        )
        return [CopiedFile(entry["path"], entry.get("file"), entry.get("error")) for entry in result["results"]]
