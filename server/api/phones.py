from typing import Annotated, Literal
from uuid import UUID

import asyncpg
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import StringConstraints

from server.api.deps import CurrentAuth, Db, Jobs
from server.phones import PhoneBridge, PhoneBridgeError
from server.schemas import CamelModel

router = APIRouter(prefix="/phones", tags=["phones"])

STALE_MINUTES = 30

PHONE_SELECT = (
    "SELECT p.*, (SELECT count(*) FROM phone_files f WHERE f.phone_id = p.id AND f.asset_id IS NOT NULL) AS file_count "
    "FROM phones p"
)

Udid = Annotated[str, StringConstraints(strip_whitespace=True, pattern=r"^[0-9A-Fa-f-]{24,64}$")]


def get_bridge(request: Request) -> PhoneBridge:
    return request.app.state.phones


Bridge = Annotated[PhoneBridge, Depends(get_bridge)]


class LinkPhone(CamelModel):
    udid: Udid


class UpdatePhone(CamelModel):
    auto_backup: bool


class StartBackup(CamelModel):
    via: Literal["auto", "usb", "wifi"] = "auto"


def _iso(value: object) -> str | None:
    return value.isoformat() if value is not None else None


def _normalized(udid: str) -> str:
    return udid.replace("-", "").lower()


def _phone_response(row: asyncpg.Record) -> dict:
    return {
        "id": str(row["id"]),
        "udid": row["udid"],
        "name": row["name"],
        "model": row["model"],
        "osVersion": row["os_version"],
        "autoBackup": row["auto_backup"],
        "status": row["status"],
        "statusMessage": row["status_message"],
        "filesTotal": row["files_total"],
        "filesDone": row["files_done"],
        "bytesTotal": row["bytes_total"],
        "bytesDone": row["bytes_done"],
        "fileCount": row["file_count"],
        "lastBackupAt": _iso(row["last_backup_at"]),
        "lastBackupVia": row["last_backup_via"],
        "lastSeenAt": _iso(row["last_seen_at"]),
        "createdAt": row["created_at"].isoformat(),
    }


def _bridge_failure(error: PhoneBridgeError) -> HTTPException:
    status = error.status if error.status in (404, 409, 503, 504) else 502
    return HTTPException(status_code=status, detail=error.detail)


async def _owned_phone(db: asyncpg.Pool, auth: CurrentAuth, phone_id: UUID) -> asyncpg.Record:
    row = await db.fetchrow(f"{PHONE_SELECT} WHERE p.id = $1 AND p.owner_id = $2", phone_id, auth.user_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Phone not found")
    return row


@router.get("")
async def list_phones(auth: CurrentAuth, db: Db) -> list[dict]:
    rows = await db.fetch(f"{PHONE_SELECT} WHERE p.owner_id = $1 ORDER BY p.created_at", auth.user_id)
    return [_phone_response(row) for row in rows]


@router.get("/discover")
async def discover_phones(auth: CurrentAuth, db: Db, bridge: Bridge) -> dict:
    try:
        discovery = await bridge.devices()
    except PhoneBridgeError as error:
        raise _bridge_failure(error) from error
    devices = discovery["devices"]
    linked = {
        _normalized(row["udid"]): row
        for row in await db.fetch(
            "SELECT id, udid, owner_id FROM phones WHERE replace(lower(udid), '-', '') = ANY($1::text[])",
            [_normalized(device["udid"]) for device in devices],
        )
    }
    found = []
    for device in devices:
        row = linked.get(_normalized(device["udid"]))
        if row is not None and row["owner_id"] != auth.user_id:
            continue
        if row is None and device["connection"] != "usb":
            continue
        found.append({**device, "phoneId": str(row["id"]) if row else None})
    return {"devices": found, "problems": discovery["problems"]}


@router.post("", status_code=201)
async def link_phone(body: LinkPhone, auth: CurrentAuth, db: Db, bridge: Bridge) -> dict:
    owner = await db.fetchval(
        "SELECT owner_id FROM phones WHERE replace(lower(udid), '-', '') = $1", _normalized(body.udid)
    )
    if owner is not None and owner != auth.user_id:
        raise HTTPException(status_code=409, detail="This phone is linked to another account")
    try:
        device = await bridge.pair(body.udid)
    except PhoneBridgeError as error:
        raise _bridge_failure(error) from error
    phone_id = await db.fetchval(
        "INSERT INTO phones (owner_id, udid, name, model, os_version, last_seen_at) "
        "VALUES ($1, $2, $3, $4, $5, now()) "
        "ON CONFLICT (udid) DO UPDATE SET name = EXCLUDED.name, model = EXCLUDED.model, "
        "os_version = EXCLUDED.os_version, last_seen_at = now(), updated_at = now() "
        "WHERE phones.owner_id = $1 RETURNING id",
        auth.user_id, device["udid"], device["name"], device["model"], device["osVersion"],
    )
    if phone_id is None:
        raise HTTPException(status_code=409, detail="This phone is linked to another account")
    return _phone_response(await _owned_phone(db, auth, phone_id))


@router.put("/{phone_id}")
async def update_phone(phone_id: UUID, body: UpdatePhone, auth: CurrentAuth, db: Db) -> dict:
    await _owned_phone(db, auth, phone_id)
    await db.execute(
        "UPDATE phones SET auto_backup = $2, updated_at = now() WHERE id = $1", phone_id, body.auto_backup
    )
    return _phone_response(await _owned_phone(db, auth, phone_id))


@router.post("/{phone_id}/backup", status_code=202)
async def start_backup(phone_id: UUID, body: StartBackup, auth: CurrentAuth, db: Db, jobs: Jobs) -> dict:
    await _owned_phone(db, auth, phone_id)
    queued = await db.fetchval(
        "UPDATE phones SET status = 'queued', status_message = 'Waiting to start', updated_at = now() "
        "WHERE id = $1 AND (status NOT IN ('running', 'queued') OR updated_at < now() - make_interval(mins => $2)) "
        "RETURNING id",
        phone_id, STALE_MINUTES,
    )
    if queued is None:
        raise HTTPException(status_code=409, detail="A backup of this phone is already running")
    await jobs.enqueue_job("backup_phone", str(phone_id), body.via, False)
    return _phone_response(await _owned_phone(db, auth, phone_id))


@router.delete("/{phone_id}", status_code=204)
async def unlink_phone(phone_id: UUID, auth: CurrentAuth, db: Db, bridge: Bridge) -> None:
    phone = await _owned_phone(db, auth, phone_id)
    if phone["status"] == "running":
        raise HTTPException(status_code=409, detail="Wait for the running backup to finish first")
    try:
        await bridge.forget(phone["udid"])
    except PhoneBridgeError as error:
        raise _bridge_failure(error) from error
    await db.execute("DELETE FROM phones WHERE id = $1", phone_id)
