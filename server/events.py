import json
from typing import Any

from redis.asyncio import Redis

EVENTS_CHANNEL = "pix:events"


async def publish_event(redis: Redis, event: str, data: Any, user_id: str | None = None) -> None:
    await redis.publish(EVENTS_CHANNEL, json.dumps({"event": event, "userId": user_id, "data": data}))
