import json
from collections.abc import Awaitable, Callable
from typing import Any

from fastapi import WebSocket
from redis.asyncio import Redis
from starlette.requests import HTTPConnection

from server import __version__
from server.auth import Auth
from server.events import EVENTS_CHANNEL
from server.security import origin_matches_host

POLICY_VIOLATION = 1008

Authenticator = Callable[[HTTPConnection], Awaitable[Auth | None]]


class SocketHub:
    def __init__(self, authenticate: Authenticator) -> None:
        self._authenticate = authenticate
        self._clients: set[WebSocket] = set()

    async def connect(self, websocket: WebSocket) -> bool:
        if not origin_matches_host(websocket.headers, origin_required=True):
            await websocket.close(code=POLICY_VIOLATION)
            return False
        auth = await self._authenticate(websocket)
        if auth is None:
            await websocket.close(code=POLICY_VIOLATION)
            return False
        await websocket.accept()
        websocket.state.user_id = str(auth.user_id)
        self._clients.add(websocket)
        await websocket.send_json({"event": "hello", "userId": websocket.state.user_id, "data": {"version": __version__}})
        return True

    def disconnect(self, websocket: WebSocket) -> None:
        self._clients.discard(websocket)

    async def deliver(self, message: dict[str, Any]) -> None:
        recipient = message.get("userId")
        for websocket in list(self._clients):
            if recipient is not None and websocket.state.user_id != recipient:
                continue
            try:
                await websocket.send_json(message)
            except Exception:
                self.disconnect(websocket)

    async def relay_events(self, redis: Redis) -> None:
        pubsub = redis.pubsub()
        await pubsub.subscribe(EVENTS_CHANNEL)
        try:
            async for item in pubsub.listen():
                if item["type"] == "message":
                    await self.deliver(json.loads(item["data"]))
        finally:
            await pubsub.aclose()
