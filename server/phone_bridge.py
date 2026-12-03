import asyncio
import os
import plistlib
import posixpath
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress
from datetime import UTC
from pathlib import Path, PurePosixPath
from typing import Annotated, Any, Literal
from uuid import uuid4

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, StringConstraints
from pymobiledevice3 import usbmux
from pymobiledevice3.exceptions import (
    NotPairedError,
    PairingDialogResponsePendingError,
    PairingError,
    PyMobileDevice3Exception,
    UserDeniedPairingError,
)
from pymobiledevice3.lockdown import (
    LockdownClient,
    create_using_mobdev2,
    create_using_usbmux,
    get_mobdev2_lockdowns,
)
from pymobiledevice3.services.afc import AfcService

from server.config import get_settings
from server.egress import install_lan_only_guard
from server.storage import Storage

CAMERA_ROLL = "/DCIM"
CHUNK_BYTES = 4 * 1024 * 1024
CONNECT_TIMEOUT_S = 30
OPERATION_TIMEOUT_S = 60
PAIR_TIMEOUT_S = 45
WIFI_BROWSE_S = 8
WIFI_ATTEMPTS = 2
PARALLEL_REQUESTS = 16
MAX_COPY_BATCH = 200

Via = Literal["auto", "usb", "wifi"]
Udid = Annotated[str, StringConstraints(pattern=r"^[0-9A-Fa-f-]{24,64}$")]
CameraRollPath = Annotated[str, StringConstraints(pattern=r"^/DCIM/[^\x00]+$", max_length=1024)]

settings = get_settings()
install_lan_only_guard()
storage = Storage(settings.media_location)
pairings_dir = settings.phone_pairings


class BridgeFailure(Exception):
    def __init__(self, status: int, detail: str) -> None:
        super().__init__(detail)
        self.status = status
        self.detail = detail


class ListRequest(BaseModel):
    via: Via = "auto"


class CopyRequest(BaseModel):
    via: Via = "auto"
    paths: list[CameraRollPath] = Field(min_length=1, max_length=MAX_COPY_BATCH)
    folder: Annotated[str, StringConstraints(pattern=r"^[0-9a-f-]{36}$")]


def _same_udid(left: str, right: str) -> bool:
    return left.replace("-", "").lower() == right.replace("-", "").lower()


def _device_summary(lockdown: LockdownClient, connection: str) -> dict[str, Any]:
    values = lockdown.all_values
    return {
        "udid": lockdown.udid,
        "name": values.get("DeviceName") or "",
        "model": values.get("ProductType") or "",
        "osVersion": values.get("ProductVersion") or "",
        "connection": connection,
        "paired": bool(lockdown.paired),
    }


async def _within(seconds: float, step: str, awaitable: Any) -> Any:
    try:
        return await asyncio.wait_for(awaitable, seconds)
    except asyncio.TimeoutError as error:
        raise BridgeFailure(504, f"{step}: the phone did not answer within {seconds:.0f}s") from error


def _pair_record_path(udid: str) -> Path:
    return pairings_dir / f"{udid.replace('-', '').lower()}.plist"


def _address_path(udid: str) -> Path:
    return pairings_dir / f"{udid.replace('-', '').lower()}.address"


def _remember_address(lockdown: LockdownClient) -> None:
    with suppress(OSError):
        _address_path(lockdown.udid).write_text(lockdown.hostname)


def _has_pair_records() -> bool:
    return any(pairings_dir.glob("*.plist"))


def _save_pair_record(lockdown: LockdownClient) -> None:
    pairings_dir.mkdir(parents=True, exist_ok=True)
    destination = _pair_record_path(lockdown.udid)
    partial = destination.with_suffix(".tmp")
    partial.write_bytes(plistlib.dumps(lockdown.pair_record))
    partial.chmod(0o600)
    partial.replace(destination)


async def _usb_serial(udid: str) -> str | None:
    try:
        devices = await usbmux.list_devices()
    except (PyMobileDevice3Exception, OSError):
        return None
    for device in devices:
        if device.is_usb and _same_udid(device.serial, udid):
            return device.serial
    return None


async def _open_usb(udid: str, autopair: bool) -> LockdownClient | None:
    serial = await _usb_serial(udid)
    if serial is None:
        return None
    return await _within(
        CONNECT_TIMEOUT_S,
        "Connecting over USB",
        create_using_usbmux(serial=serial, connection_type="USB", autopair=autopair, pair_timeout=PAIR_TIMEOUT_S),
    )


async def _connect_wifi(udid: str, hostname: str | None) -> LockdownClient:
    return await _within(
        CONNECT_TIMEOUT_S,
        "Connecting over Wi-Fi",
        create_using_mobdev2(hostname=hostname, udid=udid, pair_records=pairings_dir, timeout=WIFI_BROWSE_S),
    )


async def _open_wifi(udid: str) -> LockdownClient:
    if not _pair_record_path(udid).is_file():
        raise BridgeFailure(409, "This phone has not been linked yet. Connect it by USB and link it first.")
    with suppress(OSError):
        remembered = _address_path(udid).read_text().strip()
        if remembered:
            with suppress(PyMobileDevice3Exception, OSError, BridgeFailure):
                return await _connect_wifi(udid, remembered)
    failure: Exception | None = None
    for _ in range(WIFI_ATTEMPTS):
        try:
            lockdown = await _connect_wifi(udid, None)
        except NotPairedError as error:
            raise BridgeFailure(409, "The phone no longer trusts this server. Connect it by USB and link it again.") from error
        except (PyMobileDevice3Exception, OSError, BridgeFailure) as error:
            failure = error
            continue
        _remember_address(lockdown)
        return lockdown
    raise BridgeFailure(404, "The phone is not reachable over Wi-Fi.") from failure


@asynccontextmanager
async def _camera_roll(udid: str, via: Via) -> AsyncIterator[tuple[str, AfcService]]:
    lockdown: LockdownClient | None = None
    used = "usb"
    if via in ("auto", "usb"):
        try:
            lockdown = await _open_usb(udid, autopair=False)
        except PyMobileDevice3Exception as error:
            if via == "usb":
                raise BridgeFailure(404, f"Could not open the phone over USB ({type(error).__name__}).") from error
        if lockdown is not None and not lockdown.paired:
            await lockdown.close()
            raise BridgeFailure(409, "The phone does not trust this server yet. Link it first.")
        if lockdown is None and via == "usb":
            raise BridgeFailure(404, "The phone is not connected by USB.")
    if lockdown is None:
        lockdown = await _open_wifi(udid)
        used = "wifi"
    try:
        async with lockdown:
            async with AfcService(lockdown) as afc:
                yield used, afc
    except PyMobileDevice3Exception as error:
        raise BridgeFailure(502, f"Lost the connection to the phone ({type(error).__name__}).") from error


async def _list_camera_roll(afc: AfcService) -> list[dict[str, Any]]:
    slots = asyncio.Semaphore(PARALLEL_REQUESTS)
    files: list[dict[str, Any]] = []

    async def stat(path: str) -> tuple[str, dict[str, Any]]:
        async with slots:
            return path, await _within(OPERATION_TIMEOUT_S, f"Reading {path}", afc.stat(path))

    async def walk(folder: str) -> None:
        names = await _within(OPERATION_TIMEOUT_S, f"Listing {folder}", afc.listdir(folder))
        results = await asyncio.gather(*(stat(posixpath.join(folder, name)) for name in names))
        for path, info in results:
            if info["st_ifmt"] == "S_IFDIR":
                await walk(path)
            elif info["st_ifmt"] == "S_IFREG":
                modified = info["st_mtime"].astimezone(UTC)
                files.append({"path": path, "size": info["st_size"], "modifiedAt": modified.isoformat()})

    if await _within(OPERATION_TIMEOUT_S, "Opening the camera roll", afc.exists(CAMERA_ROLL)):
        await walk(CAMERA_ROLL)
    files.sort(key=lambda entry: entry["path"])
    return files


async def _copy_file(afc: AfcService, source: str, destination: Path) -> int:
    expected = (await _within(OPERATION_TIMEOUT_S, f"Reading {source}", afc.stat(source)))["st_size"]
    partial = destination.with_name(f".{destination.name}.part")
    handle = await _within(OPERATION_TIMEOUT_S, f"Opening {source}", afc.fopen(source, "r"))
    try:
        with partial.open("wb") as output:
            remaining = expected
            while remaining > 0:
                chunk = await _within(
                    OPERATION_TIMEOUT_S, f"Reading {source}", afc.fread(handle, min(CHUNK_BYTES, remaining))
                )
                if not chunk:
                    break
                output.write(chunk)
                remaining -= len(chunk)
    except BaseException:
        partial.unlink(missing_ok=True)
        raise
    finally:
        with suppress(PyMobileDevice3Exception, asyncio.TimeoutError, BridgeFailure):
            await asyncio.wait_for(afc.fclose(handle), OPERATION_TIMEOUT_S)
    written = partial.stat().st_size
    if written != expected:
        partial.unlink(missing_ok=True)
        raise BridgeFailure(502, f"Copied {written} of {expected} bytes of {source}")
    partial.replace(destination)
    return written


def _error_text(error: BaseException) -> str:
    return f"{type(error).__name__}: {error}" if str(error) else type(error).__name__


async def _discover_usb(problems: list[str]) -> list[dict[str, Any]]:
    socket_path = os.environ.get("USBMUXD_SOCKET_ADDRESS") or usbmux.USBMUXD_PIPE
    if Path(socket_path).is_dir():
        problems.append(
            f"USB: {socket_path} is a folder, not the usbmuxd socket. usbmuxd was not running when the "
            "phones container started; see docs/iphone-backup.md."
        )
        return []
    try:
        devices = [device for device in await usbmux.list_devices() if device.is_usb]
    except (PermissionError, ConnectionRefusedError) as error:
        problems.append(
            f"USB: {socket_path} in the phones container is an old copy, not the host's current usbmuxd socket "
            f"({_error_text(error)}). usbmuxd was restarted after the container started; run "
            "'docker-compose up -d --force-recreate phones' on the host."
        )
        return []
    except (PyMobileDevice3Exception, OSError) as error:
        problems.append(f"USB: cannot reach usbmuxd at {socket_path} ({_error_text(error)}). Is usbmuxd running on the host?")
        return []
    if not devices:
        problems.append("USB: usbmuxd sees no phone. Check the cable carries data, and unlock the phone.")
    found = []
    for device in devices:
        try:
            lockdown = await _within(
                CONNECT_TIMEOUT_S,
                "Reading the USB phone",
                create_using_usbmux(serial=device.serial, connection_type="USB", autopair=False),
            )
        except (PyMobileDevice3Exception, OSError, BridgeFailure) as error:
            problems.append(f"USB: found phone {device.serial} but could not read it ({_error_text(error)}). Unlock it and scan again.")
            found.append(
                {"udid": device.serial, "name": "", "model": "", "osVersion": "", "connection": "usb", "paired": False}
            )
            continue
        async with lockdown:
            found.append(_device_summary(lockdown, "usb"))
    return found


async def _discover_wifi(problems: list[str]) -> list[dict[str, Any]]:
    if not _has_pair_records():
        return []
    found = []
    lockdowns = get_mobdev2_lockdowns(pair_records=pairings_dir, only_paired=True, timeout=WIFI_BROWSE_S)
    try:
        async for _, lockdown in lockdowns:
            async with lockdown:
                _remember_address(lockdown)
                found.append(_device_summary(lockdown, "wifi"))
    except (PyMobileDevice3Exception, OSError) as error:
        problems.append(f"Wi-Fi: search failed ({_error_text(error)}).")
    finally:
        await lockdowns.aclose()
    return found


app = FastAPI(title="Pix phone bridge", docs_url=None, redoc_url=None, openapi_url=None)


@app.exception_handler(BridgeFailure)
async def bridge_failure(request: Request, error: BridgeFailure) -> JSONResponse:
    return JSONResponse(status_code=error.status, content={"detail": error.detail})


@app.get("/devices")
async def devices() -> dict[str, Any]:
    problems: list[str] = []
    usb, wifi = await asyncio.gather(_discover_usb(problems), _discover_wifi(problems))
    seen = {device["udid"].replace("-", "").lower() for device in usb}
    found = usb + [device for device in wifi if device["udid"].replace("-", "").lower() not in seen]
    return {"devices": found, "problems": problems}


@app.post("/devices/{udid}/pair")
async def pair(udid: Udid) -> dict[str, Any]:
    try:
        lockdown = await _open_usb(udid, autopair=True)
    except PairingDialogResponsePendingError as error:
        raise BridgeFailure(409, "Unlock the phone and tap Trust, then try again.") from error
    except UserDeniedPairingError as error:
        raise BridgeFailure(409, "Trust was declined on the phone. Unplug and reconnect it to be asked again.") from error
    except PairingError as error:
        raise BridgeFailure(409, f"Pairing failed ({type(error).__name__}). Unlock the phone and try again.") from error
    if lockdown is None:
        raise BridgeFailure(404, "The phone is not connected by USB.")
    async with lockdown:
        if not lockdown.paired:
            raise BridgeFailure(409, "Unlock the phone and tap Trust, then try again.")
        await lockdown.set_enable_wifi_connections(True)
        _save_pair_record(lockdown)
        return _device_summary(lockdown, "usb")


@app.delete("/devices/{udid}/pairing", status_code=204)
async def forget(udid: Udid) -> None:
    _pair_record_path(udid).unlink(missing_ok=True)
    _address_path(udid).unlink(missing_ok=True)


@app.post("/devices/{udid}/files")
async def list_files(udid: Udid, body: ListRequest) -> dict[str, Any]:
    async with _camera_roll(udid, body.via) as (used, afc):
        return {"via": used, "files": await _list_camera_roll(afc)}


@app.post("/devices/{udid}/copy")
async def copy_files(udid: Udid, body: CopyRequest) -> dict[str, Any]:
    folder = storage.phone_staging_dir / body.folder
    folder.mkdir(parents=True, exist_ok=True)
    results = []
    async with _camera_roll(udid, body.via) as (used, afc):
        for path in body.paths:
            if ".." in PurePosixPath(path).parts:
                results.append({"path": path, "error": "invalid path"})
                continue
            destination = folder / f"{uuid4().hex}{PurePosixPath(path).suffix.lower()}"
            try:
                size = await _copy_file(afc, path, destination)
            except BridgeFailure as error:
                if error.status == 504:
                    raise
                results.append({"path": path, "error": error.detail})
                continue
            except PyMobileDevice3Exception as error:
                results.append({"path": path, "error": f"{type(error).__name__}: {error}"})
                continue
            results.append({"path": path, "file": f"{body.folder}/{destination.name}", "size": size})
    return {"via": used, "results": results}
