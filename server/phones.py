from datetime import datetime
from pathlib import Path
from typing import Any, NamedTuple

import httpx

DISCOVER_TIMEOUT_S = 60
PAIR_TIMEOUT_S = 90
LIST_TIMEOUT_S = 30 * 60
COPY_TIMEOUT_S = 60 * 60


class PhoneBridgeError(Exception):
    def __init__(self, status: int, detail: str) -> None:
        super().__init__(detail)
        self.status = status
        self.detail = detail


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


class PhoneBridge:
    def __init__(self, socket_path: Path) -> None:
        self.socket_path = socket_path

    async def _request(self, method: str, path: str, timeout: float, body: dict | None = None) -> Any:
        transport = httpx.AsyncHTTPTransport(uds=str(self.socket_path))
        try:
            async with httpx.AsyncClient(
                transport=transport, base_url="http://phone-bridge", timeout=timeout, trust_env=False
            ) as client:
                response = await client.request(method, path, json=body)
        except httpx.TimeoutException as error:
            raise PhoneBridgeError(504, "The phone service did not answer in time.") from error
        except (httpx.TransportError, OSError) as error:
            raise PhoneBridgeError(503, "The phone service is not running.") from error
        if response.is_error:
            try:
                detail = response.json().get("detail")
            except ValueError:
                detail = None
            raise PhoneBridgeError(response.status_code, detail if isinstance(detail, str) else "The phone service failed.")
        return None if response.status_code == 204 else response.json()

    async def devices(self) -> list[dict[str, Any]]:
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
