from typing import Any

import httpx

from server.bridge_client import BridgeError, UnixSocketBridge

START_TIMEOUT_S = 60
STATUS_TIMEOUT_S = 15
FILE_TIMEOUT_S = 30


class PhotocBridge(UnixSocketBridge):
    service_name = "PhotoC service"

    def available(self) -> bool:
        return self.socket_path.exists()

    async def start(self, session_id: str, file_name: str) -> dict[str, Any]:
        return await self._request("POST", f"/sessions/{session_id}", START_TIMEOUT_S, {"file": file_name})

    async def status(self, session_id: str) -> dict[str, Any]:
        return await self._request("GET", f"/sessions/{session_id}", STATUS_TIMEOUT_S)

    async def stop(self, session_id: str) -> None:
        await self._request("DELETE", f"/sessions/{session_id}", STATUS_TIMEOUT_S)

    async def novnc_file(self, path: str) -> tuple[bytes, str]:
        transport = httpx.AsyncHTTPTransport(uds=str(self.socket_path))
        try:
            async with httpx.AsyncClient(
                transport=transport, base_url="http://bridge", timeout=FILE_TIMEOUT_S, trust_env=False
            ) as client:
                response = await client.get(f"/novnc/{path}")
        except (httpx.TransportError, OSError) as error:
            raise BridgeError(503, f"The {self.service_name} is not running.") from error
        if response.is_error:
            raise BridgeError(404 if response.status_code == 404 else 502, "Not found")
        return response.content, response.headers.get("content-type", "application/octet-stream")
