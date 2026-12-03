from pathlib import Path
from typing import Any

import httpx
from fastapi import HTTPException

PASSED_THROUGH_STATUSES = (400, 404, 409, 503, 504)


class BridgeError(Exception):
    def __init__(self, status: int, detail: str) -> None:
        super().__init__(detail)
        self.status = status
        self.detail = detail

    def as_http(self) -> HTTPException:
        status = self.status if self.status in PASSED_THROUGH_STATUSES else 502
        return HTTPException(status_code=status, detail=self.detail)


class UnixSocketBridge:
    service_name = "service"

    def __init__(self, socket_path: Path) -> None:
        self.socket_path = socket_path

    async def _request(self, method: str, path: str, timeout: float, body: dict | None = None) -> Any:
        transport = httpx.AsyncHTTPTransport(uds=str(self.socket_path))
        try:
            async with httpx.AsyncClient(
                transport=transport, base_url="http://bridge", timeout=timeout, trust_env=False
            ) as client:
                response = await client.request(method, path, json=body)
        except httpx.TimeoutException as error:
            raise BridgeError(504, f"The {self.service_name} did not answer in time.") from error
        except (httpx.TransportError, OSError) as error:
            raise BridgeError(503, f"The {self.service_name} is not running.") from error
        if response.is_error:
            try:
                detail = response.json().get("detail")
            except ValueError:
                detail = None
            raise BridgeError(
                response.status_code, detail if isinstance(detail, str) else f"The {self.service_name} failed."
            )
        return None if response.status_code == 204 else response.json()
