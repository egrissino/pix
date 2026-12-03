import asyncio
import contextlib
import tempfile
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from arq import create_pool as create_job_queue
from arq.connections import RedisSettings
from fastapi import APIRouter, FastAPI, HTTPException, WebSocket, WebSocketDisconnect

from server import __version__
from server.api import (
    admin,
    albums,
    assets,
    auth,
    icloud,
    keys_and_sessions,
    libraries,
    phones,
    photoc,
    search,
    server,
    shared_links,
    timeline,
    trash,
    users,
)
from server.api.deps import authenticate
from server.config import Settings, get_settings
from server.db import create_pool, migrate
from server.egress import install_egress_guard
from server.ml.clip import ClipModel
from server.icloud import ICloudBridge
from server.phones import PhoneBridge
from server.photoc import PhotocBridge
from server.security import SecurityHeadersMiddleware
from server.socket_hub import SocketHub
from server.static_files import AppStaticFiles
from server.storage import Storage


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    if settings.egress_guard:
        install_egress_guard(settings.internal_service_urls)

    hub = SocketHub(authenticate)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        storage = Storage(settings.media_location, settings.external_roots)
        storage.ensure_layout()
        tempfile.tempdir = str(storage.temp_dir)
        app.state.storage = storage
        app.state.db = await create_pool(settings.database_url)
        await migrate(app.state.db)
        app.state.redis = await create_job_queue(RedisSettings.from_dsn(settings.redis_url))
        relay = asyncio.create_task(hub.relay_events(app.state.redis))
        try:
            yield
        finally:
            relay.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await relay
            await app.state.redis.aclose()
            await app.state.db.close()

    app = FastAPI(title="Pix", version=__version__, lifespan=lifespan, docs_url=None, redoc_url=None)
    app.state.hub = hub
    app.state.clip = ClipModel(settings.clip_model_dir, settings.ml_threads)
    app.state.phones = PhoneBridge(settings.phone_bridge_socket)
    app.state.icloud = ICloudBridge(settings.icloud_bridge_socket)
    app.state.photoc = PhotocBridge(settings.photoc_bridge_socket)
    app.add_middleware(SecurityHeadersMiddleware)

    api = APIRouter(prefix="/api")
    for module in (server, auth, users, keys_and_sessions, assets, trash, timeline, albums, shared_links, search, admin, libraries, phones, icloud, photoc):
        api.include_router(module.router)

    @api.websocket("/socket")
    async def socket(websocket: WebSocket) -> None:
        if not await hub.connect(websocket):
            return
        try:
            while True:
                await websocket.receive_text()
        except WebSocketDisconnect:
            pass
        finally:
            hub.disconnect(websocket)

    @api.api_route("/{path:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE"], include_in_schema=False)
    async def unknown_api_route(path: str) -> None:
        raise HTTPException(status_code=404, detail="Not found")

    app.include_router(api)
    app.mount("/", AppStaticFiles(directory=settings.static_dir, html=True), name="static")
    return app


app = create_app()
