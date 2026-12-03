from typing import Annotated, Literal

import asyncpg
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import Field, StringConstraints

from server.api.deps import CurrentAuth, Db, Jobs
from server.bridge_client import BridgeError
from server.icloud import ICloudBridge
from server.icloud_sync import CATCH_UP, FULL, queue_icloud_sync
from server.schemas import CamelModel

router = APIRouter(prefix="/icloud", tags=["icloud"])


def get_bridge(request: Request) -> ICloudBridge:
    return request.app.state.icloud


Bridge = Annotated[ICloudBridge, Depends(get_bridge)]


class SignIn(CamelModel):
    apple_id: Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=320, pattern=r"^\S+$")]
    password: str = Field(min_length=1, max_length=1024)


class Code(CamelModel):
    code: Annotated[str, StringConstraints(strip_whitespace=True, pattern=r"^\d{6}$")]


class StartSync(CamelModel):
    mode: Literal["full", "catch-up"] = CATCH_UP


def _iso(value: object) -> str | None:
    return value.isoformat() if value is not None else None


def _account_response(row: asyncpg.Record) -> dict:
    return {
        "id": str(row["id"]),
        "appleId": row["apple_id"],
        "authState": row["auth_state"],
        "status": row["status"],
        "statusMessage": row["status_message"],
        "runMode": row["run_mode"],
        "filesTotal": row["files_total"],
        "filesDone": row["files_done"],
        "fullDownloadDone": row["full_download_done"],
        "fullDownloadResumable": row["full_download_resume_before"] is not None,
        "syncedThrough": _iso(row["synced_through"]),
        "lastSyncAt": _iso(row["last_sync_at"]),
    }


async def _account(db: asyncpg.Pool, auth: CurrentAuth) -> asyncpg.Record | None:
    return await db.fetchrow("SELECT * FROM icloud_accounts WHERE owner_id = $1", auth.user_id)


async def _required_account(db: asyncpg.Pool, auth: CurrentAuth) -> asyncpg.Record:
    account = await _account(db, auth)
    if account is None:
        raise HTTPException(status_code=404, detail="Link iCloud first")
    return account


async def _set_auth_state(db: asyncpg.Pool, account_id: object, state: str) -> None:
    await db.execute(
        "UPDATE icloud_accounts SET auth_state = $2, updated_at = now() WHERE id = $1", account_id, state
    )


async def _after_signed_in(db: asyncpg.Pool, jobs: Jobs, auth: CurrentAuth, account: asyncpg.Record) -> None:
    await _set_auth_state(db, account["id"], "signed-in")
    if not account["full_download_done"] and account["last_sync_at"] is None and account["status"] != "running":
        await queue_icloud_sync(db, jobs, auth.user_id, FULL)


@router.get("")
async def get_icloud(auth: CurrentAuth, db: Db) -> dict | None:
    account = await _account(db, auth)
    return _account_response(account) if account else None


@router.post("/sign-in")
async def sign_in(body: SignIn, auth: CurrentAuth, db: Db, jobs: Jobs, bridge: Bridge) -> dict:
    account = await _account(db, auth)
    if account is not None and account["status"] == "running":
        raise HTTPException(status_code=409, detail="Wait for the iCloud download to finish first")
    if account is not None and account["apple_id"].lower() != body.apple_id.lower():
        try:
            await bridge.forget(str(account["id"]))
        except BridgeError as error:
            raise error.as_http() from error
        await db.execute("DELETE FROM icloud_accounts WHERE id = $1", account["id"])
        account = None
    if account is None:
        account = await db.fetchrow(
            "INSERT INTO icloud_accounts (owner_id, apple_id) VALUES ($1, $2) RETURNING *", auth.user_id, body.apple_id
        )
    try:
        state = await bridge.sign_in(str(account["id"]), account["apple_id"], body.password)
    except BridgeError as error:
        await _set_auth_state(db, account["id"], "signed-out")
        raise error.as_http() from error
    if state == "signed-in":
        await _after_signed_in(db, jobs, auth, account)
    else:
        await _set_auth_state(db, account["id"], "needs-code")
    return _account_response(await _required_account(db, auth))


@router.post("/code")
async def submit_code(body: Code, auth: CurrentAuth, db: Db, jobs: Jobs, bridge: Bridge) -> dict:
    account = await _required_account(db, auth)
    try:
        state = await bridge.submit_code(str(account["id"]), body.code)
    except BridgeError as error:
        if error.status == 409:
            await _set_auth_state(db, account["id"], "signed-out")
        raise error.as_http() from error
    if state == "signed-in":
        await _after_signed_in(db, jobs, auth, account)
    return _account_response(await _required_account(db, auth))


@router.post("/check")
async def check_sign_in(auth: CurrentAuth, db: Db, bridge: Bridge) -> dict:
    account = await _required_account(db, auth)
    try:
        result = await bridge.status(str(account["id"]), account["apple_id"])
    except BridgeError as error:
        raise error.as_http() from error
    await _set_auth_state(db, account["id"], result["state"])
    return _account_response(await _required_account(db, auth))


@router.post("/sync", status_code=202)
async def start_sync(body: StartSync, auth: CurrentAuth, db: Db, jobs: Jobs) -> dict:
    account = await _required_account(db, auth)
    if account["auth_state"] != "signed-in":
        raise HTTPException(status_code=409, detail="Sign in to iCloud first")
    if await queue_icloud_sync(db, jobs, auth.user_id, body.mode) is None:
        raise HTTPException(status_code=409, detail="An iCloud download is already running")
    return _account_response(await _required_account(db, auth))


@router.delete("/sync", status_code=204)
async def stop_sync(auth: CurrentAuth, db: Db, bridge: Bridge) -> None:
    account = await _required_account(db, auth)
    try:
        await bridge.stop_run(str(account["id"]))
    except BridgeError as error:
        raise error.as_http() from error


@router.delete("", status_code=204)
async def unlink_icloud(auth: CurrentAuth, db: Db, bridge: Bridge) -> None:
    account = await _required_account(db, auth)
    try:
        await bridge.forget(str(account["id"]))
    except BridgeError as error:
        raise error.as_http() from error
    await db.execute("DELETE FROM icloud_accounts WHERE id = $1", account["id"])
