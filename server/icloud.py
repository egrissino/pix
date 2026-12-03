from datetime import datetime
from typing import Any
from urllib.parse import quote

from server.bridge_client import UnixSocketBridge

SIGN_IN_TIMEOUT_S = 120
STATUS_TIMEOUT_S = 120
RUN_TIMEOUT_S = 60


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


class ICloudBridge(UnixSocketBridge):
    service_name = "iCloud service"

    async def sign_in(self, account_id: str, apple_id: str, password: str) -> str:
        result = await self._request(
            "POST", f"/accounts/{account_id}/sign-in", SIGN_IN_TIMEOUT_S, {"appleId": apple_id, "password": password}
        )
        return result["state"]

    async def submit_code(self, account_id: str, code: str) -> str:
        result = await self._request("POST", f"/accounts/{account_id}/code", SIGN_IN_TIMEOUT_S, {"code": code})
        return result["state"]

    async def status(self, account_id: str, apple_id: str) -> dict[str, Any]:
        return await self._request("GET", f"/accounts/{account_id}?apple_id={quote(apple_id)}", STATUS_TIMEOUT_S)

    async def forget(self, account_id: str) -> None:
        await self._request("DELETE", f"/accounts/{account_id}", RUN_TIMEOUT_S)

    async def start_run(
        self,
        account_id: str,
        apple_id: str,
        folder: str,
        skip_created_before: datetime | None,
        skip_created_after: datetime | None,
    ) -> dict[str, Any]:
        body = {
            "appleId": apple_id,
            "folder": folder,
            "skipCreatedBefore": _iso(skip_created_before),
            "skipCreatedAfter": _iso(skip_created_after),
        }
        return await self._request("POST", f"/accounts/{account_id}/run", RUN_TIMEOUT_S, body)

    async def run_status(self, account_id: str) -> dict[str, Any]:
        return await self._request("GET", f"/accounts/{account_id}/run", RUN_TIMEOUT_S)

    async def stop_run(self, account_id: str) -> None:
        await self._request("DELETE", f"/accounts/{account_id}/run", RUN_TIMEOUT_S)
