import asyncio
import contextlib
import re
import shutil
from pathlib import PurePosixPath
from typing import Annotated
from uuid import UUID, uuid4

import asyncpg
from fastapi import APIRouter, Depends, HTTPException, Request, Response, WebSocket
from pydantic import StringConstraints

from server.api.deps import CurrentAuth, Db, Jobs, StorageDep, authenticate
from server.bridge_client import BridgeError
from server.config import get_settings
from server.photoc import PhotocBridge
from server.photoc_sessions import session_folder
from server.schemas import CamelModel
from server.security import origin_matches_host

router = APIRouter(prefix="/photoc", tags=["photoc"])

POLICY_VIOLATION = 1008
SERVER_ERROR = 1011
RELAY_CHUNK_BYTES = 256 * 1024
ACTIVITY_INTERVAL_S = 60
NOVNC_PATH = r"^[A-Za-z0-9_./-]{1,200}$"
UNSAFE_NAME_CHARACTERS = re.compile(r"[^\w.\- ]")


def get_bridge(request: Request) -> PhotocBridge:
    return request.app.state.photoc


Bridge = Annotated[PhotocBridge, Depends(get_bridge)]


class StartSession(CamelModel):
    asset_id: UUID


def _session_response(row: asyncpg.Record, editor_open: bool | None = None) -> dict:
    return {
        "id": str(row["id"]),
        "assetId": str(row["asset_id"]) if row["asset_id"] else None,
        "fileName": row["file_name"],
        "status": row["status"],
        "statusMessage": row["status_message"],
        "importedCount": row["imported_count"],
        "editorOpen": editor_open,
    }


def _safe_file_name(name: str, asset_id: UUID) -> str:
    base = UNSAFE_NAME_CHARACTERS.sub("_", PurePosixPath(name or "").name).lstrip(".")
    return base or f"{asset_id}.jpg"


async def _owned_session(db: asyncpg.Pool, auth: CurrentAuth, session_id: UUID) -> asyncpg.Record:
    row = await db.fetchrow("SELECT * FROM photoc_sessions WHERE id = $1 AND owner_id = $2", session_id, auth.user_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Editing session not found")
    return row


async def _start_in_bridge(db: asyncpg.Pool, bridge: PhotocBridge, row: asyncpg.Record) -> None:
    try:
        await bridge.start(str(row["id"]), row["file_name"])
    except BridgeError as error:
        await db.execute(
            "UPDATE photoc_sessions SET status = 'failed', status_message = $2, finished_at = now() WHERE id = $1",
            row["id"], error.detail,
        )
        await asyncio.to_thread(shutil.rmtree, session_folder(row["id"]), True)
        raise error.as_http() from error


@router.post("/sessions", status_code=201)
async def start_session(body: StartSession, auth: CurrentAuth, db: Db, storage: StorageDep, bridge: Bridge) -> dict:
    if not bridge.available():
        raise HTTPException(status_code=503, detail="PhotoC is not set up on this server")
    asset = await db.fetchrow(
        "SELECT id, type, original_path, original_file_name, is_offline FROM assets "
        "WHERE id = $1 AND owner_id = $2 AND deleted_at IS NULL",
        body.asset_id, auth.user_id,
    )
    if asset is None:
        raise HTTPException(status_code=404, detail="Photo not found")
    if asset["type"] != "IMAGE" or asset["is_offline"]:
        raise HTTPException(status_code=400, detail="Only photos that are online can be edited")
    existing = await db.fetchrow(
        "SELECT * FROM photoc_sessions WHERE owner_id = $1 AND asset_id = $2 AND status = 'running' "
        "ORDER BY created_at DESC LIMIT 1",
        auth.user_id, asset["id"],
    )
    if existing is not None and session_folder(existing["id"]).exists():
        await _start_in_bridge(db, bridge, existing)
        return _session_response(existing, True)
    session_id = uuid4()
    file_name = _safe_file_name(asset["original_file_name"], asset["id"])
    folder = session_folder(session_id)
    source = storage.absolute(asset["original_path"])

    def copy_original() -> None:
        folder.mkdir(parents=True)
        shutil.copyfile(source, folder / file_name)

    try:
        await asyncio.to_thread(copy_original)
    except OSError as error:
        await asyncio.to_thread(shutil.rmtree, folder, True)
        raise HTTPException(status_code=500, detail="Could not prepare the photo for editing") from error
    row = await db.fetchrow(
        "INSERT INTO photoc_sessions (id, owner_id, asset_id, file_name) VALUES ($1, $2, $3, $4) RETURNING *",
        session_id, auth.user_id, asset["id"], file_name,
    )
    await _start_in_bridge(db, bridge, row)
    return _session_response(row, True)


@router.get("/sessions/{session_id}")
async def get_session(session_id: UUID, auth: CurrentAuth, db: Db, bridge: Bridge) -> dict:
    row = await _owned_session(db, auth, session_id)
    editor_open = None
    if row["status"] == "running":
        try:
            editor_open = (await bridge.status(str(session_id)))["running"]
        except BridgeError:
            editor_open = False
    return _session_response(row, editor_open)


@router.post("/sessions/{session_id}/finish", status_code=202)
async def finish_session(session_id: UUID, auth: CurrentAuth, db: Db, jobs: Jobs) -> dict:
    await _owned_session(db, auth, session_id)
    row = await db.fetchrow(
        "UPDATE photoc_sessions SET status = 'importing', status_message = 'Importing edited photos' "
        "WHERE id = $1 AND status = 'running' RETURNING *",
        session_id,
    )
    if row is None:
        raise HTTPException(status_code=409, detail="This editing session has already ended")
    await jobs.enqueue_job("finish_photoc_session", str(session_id))
    return _session_response(row)


@router.delete("/sessions/{session_id}", status_code=204)
async def discard_session(session_id: UUID, auth: CurrentAuth, db: Db, bridge: Bridge) -> None:
    row = await _owned_session(db, auth, session_id)
    if row["status"] != "running":
        raise HTTPException(status_code=409, detail="This editing session has already ended")
    with contextlib.suppress(BridgeError):
        await bridge.stop(str(session_id))
    await asyncio.to_thread(shutil.rmtree, session_folder(session_id), True)
    await db.execute(
        "UPDATE photoc_sessions SET status = 'discarded', status_message = 'Discarded', finished_at = now() "
        "WHERE id = $1",
        session_id,
    )


@router.get("/novnc/{path:path}")
async def novnc_file(path: Annotated[str, StringConstraints(pattern=NOVNC_PATH)], auth: CurrentAuth, bridge: Bridge) -> Response:
    if ".." in PurePosixPath(path).parts:
        raise HTTPException(status_code=404, detail="Not found")
    try:
        content, media_type = await bridge.novnc_file(path)
    except BridgeError as error:
        raise error.as_http() from error
    return Response(content, media_type=media_type, headers={"Cache-Control": "private, max-age=3600"})


@router.websocket("/sessions/{session_id}/vnc")
async def vnc_relay(websocket: WebSocket, session_id: UUID) -> None:
    if not origin_matches_host(websocket.headers, origin_required=True):
        await websocket.close(code=POLICY_VIOLATION)
        return
    auth = await authenticate(websocket)
    db: asyncpg.Pool = websocket.app.state.db
    if auth is None or await db.fetchval(
        "SELECT 1 FROM photoc_sessions WHERE id = $1 AND owner_id = $2 AND status = 'running'", session_id, auth.user_id
    ) is None:
        await websocket.close(code=POLICY_VIOLATION)
        return
    try:
        reader, writer = await asyncio.open_unix_connection(
            str(get_settings().photoc_vnc_dir / f"{session_id}.sock"), limit=RELAY_CHUNK_BYTES
        )
    except OSError:
        await websocket.close(code=SERVER_ERROR)
        return
    offered = websocket.scope.get("subprotocols") or []
    await websocket.accept(subprotocol="binary" if "binary" in offered else None)

    async def browser_to_editor() -> None:
        while True:
            message = await websocket.receive()
            if message["type"] == "websocket.disconnect":
                return
            data = message.get("bytes") or (message.get("text") or "").encode()
            writer.write(data)
            await writer.drain()

    async def editor_to_browser() -> None:
        while chunk := await reader.read(RELAY_CHUNK_BYTES):
            await websocket.send_bytes(chunk)

    async def mark_active() -> None:
        while True:
            await db.execute("UPDATE photoc_sessions SET last_active_at = now() WHERE id = $1", session_id)
            await asyncio.sleep(ACTIVITY_INTERVAL_S)

    tasks = [asyncio.create_task(job()) for job in (browser_to_editor, editor_to_browser, mark_active)]
    try:
        await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        writer.close()
        with contextlib.suppress(Exception):
            await writer.wait_closed()
        with contextlib.suppress(Exception):
            await websocket.close()
