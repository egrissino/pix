import argparse
import asyncio
import logging
import os
import plistlib
import posixpath
import sys
import time
from collections import Counter
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from pymobiledevice3.exceptions import (
    ConnectionFailedError,
    DeviceNotFoundError,
    NoDeviceConnectedError,
    NotPairedError,
    PairingError,
    PyMobileDevice3Exception,
)
from pymobiledevice3.lockdown import create_using_mobdev2, create_using_usbmux
from pymobiledevice3.services.afc import AfcService

CAMERA_ROLL = "/DCIM"
CHUNK_BYTES = 4 * 1024 * 1024
SPEED_SAMPLE_BYTES = 64 * 1024 * 1024
PAIR_TIMEOUT_S = 120
CONNECT_TIMEOUT_S = 60
OPERATION_TIMEOUT_S = 60
PARALLEL_REQUESTS = 16
PROGRESS_EVERY = 500


class StepTimedOut(Exception):
    pass


async def within(seconds: float, step: str, awaitable):
    try:
        return await asyncio.wait_for(awaitable, seconds)
    except asyncio.TimeoutError as error:
        raise StepTimedOut(f"{step} got no answer from the phone within {seconds:.0f}s") from error


@dataclass(frozen=True)
class RemoteFile:
    path: str
    size: int
    modified: datetime


def human_bytes(count: float) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if count < 1024:
            return f"{count:.1f} {unit}"
        count /= 1024
    return f"{count:.1f} TB"


def describe(lockdown) -> str:
    values = lockdown.all_values
    return (
        f"{values.get('DeviceName')} ({values.get('ProductType')}, iOS {values.get('ProductVersion')}), "
        f"UDID {lockdown.udid}"
    )


def save_pair_record(lockdown, records_dir: Path) -> Path:
    records_dir.mkdir(parents=True, exist_ok=True)
    records_dir.chmod(0o700)
    destination = records_dir / f"{lockdown.udid}.plist"
    destination.write_bytes(plistlib.dumps(lockdown.pair_record))
    destination.chmod(0o600)
    return destination


async def pair_over_usb(records_dir: Path) -> None:
    print("Looking for an iPhone on USB. Unlock it and tap Trust if it asks.")
    try:
        lockdown = await create_using_usbmux(connection_type="USB", pair_timeout=PAIR_TIMEOUT_S)
    except (NoDeviceConnectedError, ConnectionFailedError, ConnectionRefusedError, FileNotFoundError) as error:
        raise SystemExit(
            f"No iPhone found on USB ({type(error).__name__}). Plug it in, unlock it, and make sure usbmuxd is "
            "installed and running (sudo systemctl start usbmuxd)."
        ) from error
    except PairingError as error:
        raise SystemExit(f"Pairing failed: {type(error).__name__}. Unlock the phone, tap Trust, and run again.") from error
    async with lockdown:
        print(f"Paired with {describe(lockdown)}")
        await lockdown.set_enable_wifi_connections(True)
        enabled = await lockdown.get_enable_wifi_connections()
        print(f"Wi-Fi connections enabled: {enabled}")
        record = save_pair_record(lockdown, records_dir)
        print(f"Pair record saved to {record}")
        print(f"Wi-Fi MAC in pair record: {lockdown.pair_record.get('WiFiMACAddress')}")
    print("Now unplug the phone, keep it on the same Wi-Fi as this machine, and run the check command.")


async def connect_over_wifi(records_dir: Path, host: str | None, udid: str | None):
    if not any(records_dir.glob("*.plist")):
        raise SystemExit(f"No pair records in {records_dir}. Run the pair command with the phone on USB first.")
    where = host or "the network (bonjour)"
    print(f"Connecting over Wi-Fi via {where} ...")
    started = time.monotonic()
    try:
        lockdown = await within(
            CONNECT_TIMEOUT_S,
            "Connecting",
            create_using_mobdev2(hostname=host, udid=udid, pair_records=records_dir),
        )
    except StepTimedOut as error:
        raise SystemExit(f"{error}. Wake the phone (unlock it) and try again, ideally with --host.") from error
    except NoDeviceConnectedError as error:
        raise SystemExit(
            f"No paired iPhone answered over Wi-Fi: {error or 'nothing found'}. Check the phone is unlocked or "
            "charging, on the same network, and try --host with its IP (Settings > Wi-Fi > (i))."
        ) from error
    except (NotPairedError, DeviceNotFoundError) as error:
        raise SystemExit(f"The phone refused the saved pair record: {error}. Run the pair command again.") from error
    print(f"Connected in {time.monotonic() - started:.1f}s to {describe(lockdown)} at {lockdown.hostname}")
    return lockdown


class CameraRollLister:
    def __init__(self, afc: AfcService):
        self.afc = afc
        self.slots = asyncio.Semaphore(PARALLEL_REQUESTS)
        self.files: list[RemoteFile] = []
        self.started = time.monotonic()

    async def stat(self, path: str) -> tuple[str, dict]:
        async with self.slots:
            return path, await within(OPERATION_TIMEOUT_S, f"Reading details of {path}", self.afc.stat(path))

    async def walk(self, folder: str) -> None:
        names = await within(OPERATION_TIMEOUT_S, f"Listing {folder}", self.afc.listdir(folder))
        print(f"  {folder}: {len(names)} entries", flush=True)
        results = await asyncio.gather(*(self.stat(posixpath.join(folder, name)) for name in sorted(names)))
        subfolders = []
        for path, info in results:
            if info["st_ifmt"] == "S_IFDIR":
                subfolders.append(path)
            elif info["st_ifmt"] == "S_IFREG":
                self.files.append(RemoteFile(path=path, size=info["st_size"], modified=info["st_mtime"]))
                if len(self.files) % PROGRESS_EVERY == 0:
                    print(f"  ... {len(self.files)} files so far ({time.monotonic() - self.started:.0f}s)", flush=True)
        for subfolder in subfolders:
            await self.walk(subfolder)


async def list_camera_roll(afc: AfcService) -> list[RemoteFile]:
    print(f"Listing {CAMERA_ROLL} ...", flush=True)
    lister = CameraRollLister(afc)
    await lister.walk(CAMERA_ROLL)
    files = sorted(lister.files, key=lambda entry: entry.path)
    print(f"Listed {len(files)} files in {time.monotonic() - lister.started:.1f}s")
    return files


def summarize(files: list[RemoteFile]) -> None:
    total = sum(entry.size for entry in files)
    print(f"Camera roll: {len(files)} files, {human_bytes(total)}")
    by_extension = Counter(posixpath.splitext(entry.path)[1].upper() or "(none)" for entry in files)
    print("By type: " + ", ".join(f"{extension} {count}" for extension, count in by_extension.most_common()))
    folders = sorted({posixpath.dirname(entry.path) for entry in files})
    print(f"Folders: {len(folders)} ({', '.join(folders[:5])}{', ...' if len(folders) > 5 else ''})")
    if files:
        newest = max(files, key=lambda entry: entry.modified)
        print(f"Newest file: {newest.path} ({newest.modified:%Y-%m-%d %H:%M})")


async def measure_speed(afc: AfcService, files: list[RemoteFile]) -> None:
    if not files:
        return
    sample = max(files, key=lambda entry: entry.size)
    wanted = min(sample.size, SPEED_SAMPLE_BYTES)
    print(f"Measuring read speed on {sample.path} ...", flush=True)
    handle = await within(OPERATION_TIMEOUT_S, f"Opening {sample.path}", afc.fopen(sample.path, "r"))
    started = time.monotonic()
    received = 0
    try:
        while received < wanted:
            chunk = await within(
                OPERATION_TIMEOUT_S, f"Reading {sample.path}", afc.fread(handle, min(CHUNK_BYTES, wanted - received))
            )
            if not chunk:
                break
            received += len(chunk)
    finally:
        await afc.fclose(handle)
    elapsed = max(time.monotonic() - started, 1e-6)
    rate = received / elapsed
    print(f"Read {human_bytes(received)} of {sample.path} in {elapsed:.1f}s: {human_bytes(rate)}/s")
    total = sum(entry.size for entry in files)
    print(f"At that rate the whole camera roll takes about {total / rate / 3600:.1f} hours")


def local_target(destination: Path, remote: RemoteFile) -> Path:
    return destination / remote.path.lstrip("/")


def needs_copy(destination: Path, remote: RemoteFile) -> bool:
    target = local_target(destination, remote)
    return not target.is_file() or target.stat().st_size != remote.size


async def download(afc: AfcService, remote: RemoteFile, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    partial = target.with_name(f".{target.name}.part")
    handle = await within(OPERATION_TIMEOUT_S, f"Opening {remote.path}", afc.fopen(remote.path, "r"))
    try:
        with partial.open("wb") as output:
            remaining = remote.size
            while remaining > 0:
                chunk = await within(
                    OPERATION_TIMEOUT_S, f"Reading {remote.path}", afc.fread(handle, min(CHUNK_BYTES, remaining))
                )
                if not chunk:
                    break
                output.write(chunk)
                remaining -= len(chunk)
    finally:
        await afc.fclose(handle)
    if partial.stat().st_size != remote.size:
        partial.unlink()
        raise OSError(f"short read: got {partial.stat().st_size if partial.exists() else 0} of {remote.size} bytes")
    modified = remote.modified.timestamp()
    os.utime(partial, (modified, modified))
    partial.replace(target)


async def pull(afc: AfcService, files: list[RemoteFile], destination: Path, dry_run: bool, limit: int | None) -> None:
    pending = [entry for entry in files if needs_copy(destination, entry)]
    pending_bytes = sum(entry.size for entry in pending)
    print(f"Already in {destination}: {len(files) - len(pending)} files. To copy: {len(pending)} files, {human_bytes(pending_bytes)}")
    if limit is not None:
        pending = pending[:limit]
    if dry_run:
        for entry in pending[:20]:
            print(f"  would copy {entry.path} ({human_bytes(entry.size)}) -> {local_target(destination, entry)}")
        if len(pending) > 20:
            print(f"  ... and {len(pending) - 20} more")
        print("Dry run: nothing was copied.")
        return
    started = time.monotonic()
    copied_bytes = 0
    failures = 0
    for index, entry in enumerate(pending, start=1):
        try:
            await download(afc, entry, local_target(destination, entry))
        except (OSError, PyMobileDevice3Exception, StepTimedOut) as error:
            failures += 1
            print(f"  [{index}/{len(pending)}] FAILED {entry.path}: {error}", file=sys.stderr)
            continue
        copied_bytes += entry.size
        elapsed = max(time.monotonic() - started, 1e-6)
        print(f"  [{index}/{len(pending)}] {entry.path} ({human_bytes(entry.size)}, {human_bytes(copied_bytes / elapsed)}/s)")
    print(f"Copied {len(pending) - failures} files, {human_bytes(copied_bytes)}; {failures} failed")
    if failures:
        raise SystemExit(1)


async def over_wifi(args: argparse.Namespace) -> None:
    lockdown = await connect_over_wifi(args.records, args.host, args.udid)
    async with lockdown:
        print("Opening the camera roll service ...", flush=True)
        async with AfcService(lockdown) as afc:
            files = await list_camera_roll(afc)
            if args.command == "check":
                summarize(files)
                await measure_speed(afc, files)
            else:
                await pull(afc, files, args.dest, args.dry_run, args.limit)


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Copy an iPhone's camera roll over Wi-Fi, without iCloud or an app on the phone."
    )
    parser.add_argument(
        "--records",
        type=Path,
        default=Path.home() / ".config" / "pix" / "iphone-pairing",
        help="Folder holding the phone's pair record (private: it grants access to the phone).",
    )
    parser.add_argument("--debug", action="store_true", help="Log every step pymobiledevice3 takes.")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("pair", help="Once, with the phone on USB: pair, allow Wi-Fi connections, save the pair record.")
    for name, summary in (
        ("check", "Over Wi-Fi: find the phone, list the camera roll, and measure read speed."),
        ("pull", "Over Wi-Fi: copy camera-roll files that are not already in --dest. Never deletes anything."),
    ):
        command = commands.add_parser(name, help=summary)
        command.add_argument("--host", help="Phone's IP address, to skip bonjour discovery.")
        command.add_argument("--udid", help="Only connect to this phone.")
        if name == "pull":
            command.add_argument("--dest", type=Path, required=True, help="Folder to copy into, e.g. under EXTERNAL_LIBRARY_PATH.")
            command.add_argument("--dry-run", action="store_true", help="Only report what would be copied.")
            command.add_argument("--limit", type=int, help="Copy at most this many files.")
    args = parser.parse_args()
    logging.basicConfig(level=logging.DEBUG if args.debug else logging.WARNING, format="%(asctime)s %(name)s: %(message)s")
    try:
        if args.command == "pair":
            asyncio.run(pair_over_usb(args.records))
        else:
            asyncio.run(over_wifi(args))
    except KeyboardInterrupt:
        raise SystemExit("Interrupted.") from None
    except StepTimedOut as error:
        raise SystemExit(f"Stopped: {error}. The phone may have gone to sleep or dropped off Wi-Fi.") from None


if __name__ == "__main__":
    main()
