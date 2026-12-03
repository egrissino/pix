import asyncio
import codecs
import re
import shutil
from collections import deque
from datetime import datetime
from pathlib import Path
from typing import Annotated, Any

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, StringConstraints

from server.config import get_settings
from server.egress import install_egress_guard

ICLOUDPD = "icloudpd"
SIGN_IN_TIMEOUT_S = 90
CODE_TIMEOUT_S = 60
STATUS_TIMEOUT_S = 90
PENDING_CODE_TIMEOUT_S = 10 * 60
STOP_GRACE_S = 10
OUTPUT_LINE_LIMIT = 1024 * 1024
KEPT_LINES = 40

AccountId = Annotated[str, StringConstraints(pattern=r"^[0-9a-f-]{36}$")]
Folder = Annotated[str, StringConstraints(pattern=r"^[0-9a-f-]{36}$")]

CODE_PROMPT = re.compile(r"(two-factor|two-step) authentication code[^\n]*:\s*$", re.IGNORECASE)
RETRY_PROMPT = re.compile(r"Try again", re.IGNORECASE)
DEVICE_PROMPT = re.compile(r"Please choose an option", re.IGNORECASE)
PASSWORD_PROMPT = re.compile(r"iCloud Password for", re.IGNORECASE)
TOTAL_LINE = re.compile(r"\bDownloading (\d+) ")
DOWNLOADED_LINE = re.compile(r"\bINFO\s+Downloaded ")
ERROR_LINE = re.compile(r"^\S+ \S+ ERROR\s+(.*)$")
AUTH_SUCCEEDED = re.compile(r"Authentication completed successfully")
RUN_SUCCEEDED = re.compile(r"\bINFO\s+All .* have been downloaded")
SIGN_IN_NEEDED = re.compile(
    r"no password was provided|None of providers gave password|Authentication required|authentication is required|"
    r"Invalid email/password|Failed to verify|EOFError|EOF when reading",
    re.IGNORECASE,
)
FRIENDLY_ERRORS = [
    (
        re.compile(r"iCloud setup is not complete|ZONE_NOT_FOUND", re.IGNORECASE),
        "iCloud Photos is not turned on for this Apple ID. Turn it on in the iPhone's Settings › [name] › iCloud › Photos.",
    ),
    (
        re.compile(r"Advanced Data Protection|\bADP\b|PCS", re.IGNORECASE),
        "This Apple ID uses Advanced Data Protection. On the iPhone, turn on Settings › [name] › iCloud › "
        "Access iCloud Data on the Web, then try again.",
    ),
    (
        re.compile(r"Invalid email/password|Failed to log ?in|LoginFailed|Failed to initiate srp", re.IGNORECASE),
        "Apple did not accept the Apple ID or password.",
    ),
    (
        re.compile(r"no password was provided|None of providers gave password", re.IGNORECASE),
        "The iCloud sign-in has expired. Sign in again.",
    ),
    (re.compile(r"Failed to verify", re.IGNORECASE), "Apple did not accept the code. Sign in again."),
]

settings = get_settings()
install_egress_guard([])
sessions_dir = settings.icloud_sessions
downloads_dir = settings.icloud_downloads


class BridgeFailure(Exception):
    def __init__(self, status: int, detail: str) -> None:
        super().__init__(detail)
        self.status = status
        self.detail = detail


class SignInRequest(BaseModel):
    apple_id: str = Field(alias="appleId", min_length=3, max_length=320, pattern=r"^[^\s\x00-\x1f]+$")
    password: str = Field(min_length=1, max_length=1024, pattern=r"^[^\n\r\x00]+$")


class CodeRequest(BaseModel):
    code: Annotated[str, StringConstraints(strip_whitespace=True, pattern=r"^\d{6}$")]


class RunRequest(BaseModel):
    apple_id: str = Field(alias="appleId", min_length=3, max_length=320, pattern=r"^[^\s\x00-\x1f]+$")
    folder: Folder
    skip_created_before: datetime | None = Field(default=None, alias="skipCreatedBefore")
    skip_created_after: datetime | None = Field(default=None, alias="skipCreatedAfter")


def _friendly(text: str, fallback: str) -> str:
    for pattern, message in FRIENDLY_ERRORS:
        if pattern.search(text):
            return message
    errors = [match.group(1).strip() for line in text.splitlines() if (match := ERROR_LINE.match(line.strip()))]
    return errors[-1] if errors else fallback


def _cookie_dir(account_id: str) -> Path:
    return sessions_dir / account_id


def _base_command(apple_id: str, account_id: str, password_provider: str) -> list[str]:
    return [
        ICLOUDPD,
        "--no-progress-bar",
        "--log-level", "info",
        "--password-provider", password_provider,
        "--mfa-provider", "console",
        "--username", apple_id,
        "--cookie-directory", str(_cookie_dir(account_id)),
    ]


async def _spawn(command: list[str], with_stdin: bool) -> asyncio.subprocess.Process:
    return await asyncio.create_subprocess_exec(
        *command,
        stdin=asyncio.subprocess.PIPE if with_stdin else asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
        limit=OUTPUT_LINE_LIMIT,
        start_new_session=True,
    )


async def _stop(process: asyncio.subprocess.Process) -> None:
    if process.returncode is not None:
        return
    process.terminate()
    try:
        await asyncio.wait_for(process.wait(), STOP_GRACE_S)
    except TimeoutError:
        process.kill()
        await process.wait()


class SignIn:
    def __init__(self, process: asyncio.subprocess.Process) -> None:
        self.process = process
        self.output = ""
        self.changed = asyncio.Event()
        self.reader = asyncio.create_task(self._read())
        self.expiry = asyncio.get_running_loop().call_later(PENDING_CODE_TIMEOUT_S, self.expire)

    async def _read(self) -> None:
        assert self.process.stdout is not None
        while chunk := await self.process.stdout.read(4096):
            self.output += chunk.decode(errors="replace")
            self.changed.set()
        await self.process.wait()
        self.changed.set()

    def expire(self) -> None:
        if self.process.returncode is None:
            self.process.kill()

    async def answer(self, text: str) -> None:
        assert self.process.stdin is not None
        self.process.stdin.write(f"{text}\n".encode())
        await self.process.stdin.drain()

    async def wait(self, start: int, timeout: float) -> str:
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout
        while True:
            fresh = self.output[start:]
            if CODE_PROMPT.search(fresh) or DEVICE_PROMPT.search(fresh):
                return "needs-code"
            if len(PASSWORD_PROMPT.findall(self.output)) > 1:
                return "failed"
            if self.reader.done():
                succeeded = self.process.returncode == 0 or AUTH_SUCCEEDED.search(self.output)
                return "signed-in" if succeeded else "failed"
            self.changed.clear()
            remaining = deadline - loop.time()
            if remaining <= 0:
                return "timeout"
            try:
                await asyncio.wait_for(self.changed.wait(), remaining)
            except TimeoutError:
                return "timeout"

    async def close(self) -> None:
        self.expiry.cancel()
        await _stop(self.process)
        await asyncio.gather(self.reader, return_exceptions=True)


def _log(account_id: str, text: str) -> None:
    for line in text.splitlines():
        if line.strip():
            print(f"icloudpd {account_id[:8]}: {line.rstrip()}", flush=True)


class DownloadRun:
    def __init__(self, account_id: str, process: asyncio.subprocess.Process) -> None:
        self.account_id = account_id
        self.process = process
        self.total: int | None = None
        self.downloaded = 0
        self.lines: deque[str] = deque(maxlen=KEPT_LINES)
        self.line_count = 0
        self.partial = ""
        self.waiting_for_code = False
        self.code_timer: asyncio.TimerHandle | None = None
        self.sign_in_needed = False
        self.succeeded = False
        self.changed = asyncio.Event()
        self.reader = asyncio.create_task(self._read())

    async def _read(self) -> None:
        assert self.process.stdout is not None
        decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
        while chunk := await self.process.stdout.read(65536):
            self.partial += decoder.decode(chunk)
            *complete, self.partial = self.partial.split("\n")
            for line in complete:
                self._take_line(line.rstrip())
            if not self.waiting_for_code and (CODE_PROMPT.search(self.partial) or DEVICE_PROMPT.search(self.partial)):
                self._ask_for_code()
            self.changed.set()
        self._take_line((self.partial + decoder.decode(b"", final=True)).rstrip())
        await self.process.wait()
        self._cancel_code_timer()
        self.changed.set()

    def _take_line(self, line: str) -> None:
        if not line.strip():
            return
        self.waiting_for_code = False
        self.line_count += 1
        self.lines.append(line)
        _log(self.account_id, line)
        if DOWNLOADED_LINE.search(line):
            self.downloaded += 1
        elif self.total is None and (match := TOTAL_LINE.search(line)):
            self.total = int(match.group(1))
        if SIGN_IN_NEEDED.search(line):
            self.sign_in_needed = True
        if RUN_SUCCEEDED.search(line):
            self.succeeded = True

    def _ask_for_code(self) -> None:
        self.waiting_for_code = True
        _log(self.account_id, self.partial)
        self._cancel_code_timer()
        self.code_timer = asyncio.get_running_loop().call_later(PENDING_CODE_TIMEOUT_S, self._give_up_on_code)

    def _give_up_on_code(self) -> None:
        if self.waiting_for_code and self.process.returncode is None:
            self.process.kill()

    def _cancel_code_timer(self) -> None:
        if self.code_timer is not None:
            self.code_timer.cancel()
            self.code_timer = None

    async def answer_code(self, code: str, timeout: float) -> str:
        assert self.process.stdin is not None
        lines_before = self.line_count
        self._cancel_code_timer()
        self.process.stdin.write(f"{code}\n".encode())
        await self.process.stdin.drain()
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout
        while True:
            if self.reader.done():
                return "exited"
            if self.line_count > lines_before:
                return "needs-code" if self.waiting_for_code else "accepted"
            self.changed.clear()
            remaining = deadline - loop.time()
            if remaining <= 0:
                return "timeout"
            try:
                await asyncio.wait_for(self.changed.wait(), remaining)
            except TimeoutError:
                return "timeout"

    def state(self) -> dict[str, Any]:
        finished = self.reader.done()
        exit_code = self.process.returncode if finished else None
        if finished and self.succeeded:
            exit_code = 0
        failed = finished and exit_code != 0
        return {
            "running": not finished,
            "needsCode": not finished and self.waiting_for_code,
            "exitCode": exit_code,
            "total": self.total,
            "downloaded": self.downloaded,
            "needsSignIn": failed and self.sign_in_needed,
            "error": _friendly("\n".join(self.lines), "The iCloud download stopped with an error.") if failed else None,
        }

    async def close(self) -> None:
        self._cancel_code_timer()
        await _stop(self.process)
        await asyncio.gather(self.reader, return_exceptions=True)


sign_ins: dict[str, SignIn] = {}
runs: dict[str, DownloadRun] = {}
account_locks: dict[str, asyncio.Lock] = {}


def _lock(account_id: str) -> asyncio.Lock:
    return account_locks.setdefault(account_id, asyncio.Lock())


async def _drop_sign_in(account_id: str) -> None:
    if pending := sign_ins.pop(account_id, None):
        await pending.close()


app = FastAPI(title="Pix iCloud bridge", docs_url=None, redoc_url=None, openapi_url=None)


@app.exception_handler(BridgeFailure)
async def bridge_failure_handler(_: Request, error: BridgeFailure) -> JSONResponse:
    return JSONResponse({"detail": error.detail}, status_code=error.status)


@app.post("/accounts/{account_id}/sign-in")
async def sign_in(account_id: AccountId, body: SignInRequest) -> dict[str, str]:
    async with _lock(account_id):
        if account_id in runs and runs[account_id].state()["running"]:
            raise BridgeFailure(409, "Wait for the iCloud download to finish before signing in again.")
        await _drop_sign_in(account_id)
        _cookie_dir(account_id).mkdir(parents=True, exist_ok=True)
        command = [*_base_command(body.apple_id, account_id, "console"), "--auth-only"]
        pending = SignIn(await _spawn(command, with_stdin=True))
        await pending.answer(body.password)
        result = await pending.wait(0, SIGN_IN_TIMEOUT_S)
        if result == "needs-code":
            sign_ins[account_id] = pending
            return {"state": "needs-code"}
        output = pending.output
        await pending.close()
        if result != "signed-in":
            _log(account_id, output)
        if result == "signed-in":
            return {"state": "signed-in"}
        if result == "timeout":
            raise BridgeFailure(504, "Apple did not answer in time. Try again.")
        raise BridgeFailure(400, _friendly(output, "Signing in to iCloud failed."))


@app.post("/accounts/{account_id}/code")
async def submit_code(account_id: AccountId, body: CodeRequest) -> dict[str, str]:
    async with _lock(account_id):
        run = runs.get(account_id)
        if account_id not in sign_ins and run is not None and run.state()["needsCode"]:
            return await _answer_run_code(run, body.code)
        pending = sign_ins.get(account_id)
        if pending is None or pending.reader.done():
            await _drop_sign_in(account_id)
            raise BridgeFailure(409, "The sign-in expired. Enter the password again.")
        start = len(pending.output)
        await pending.answer(body.code)
        result = await pending.wait(start, CODE_TIMEOUT_S)
        if result == "needs-code" and RETRY_PROMPT.search(pending.output[start:]):
            raise BridgeFailure(400, "That code was not accepted. Enter the six-digit code shown on your Apple device.")
        if result == "needs-code":
            raise BridgeFailure(400, "Apple asked for another code. Enter the newest code shown on your Apple device.")
        output = pending.output
        await _drop_sign_in(account_id)
        if result != "signed-in":
            _log(account_id, output)
        if result == "signed-in":
            return {"state": "signed-in"}
        if result == "timeout":
            raise BridgeFailure(504, "Apple did not answer in time. Sign in again.")
        raise BridgeFailure(400, _friendly(output, "Apple did not accept the code. Sign in again."))


async def _answer_run_code(run: DownloadRun, code: str) -> dict[str, str]:
    result = await run.answer_code(code, CODE_TIMEOUT_S)
    if result == "accepted":
        return {"state": "signed-in"}
    if result == "needs-code":
        raise BridgeFailure(400, "That code was not accepted. Enter the six-digit code shown on your Apple device.")
    if result == "timeout":
        raise BridgeFailure(504, "Apple did not answer in time. Start the download again.")
    if run.state()["exitCode"] == 0:
        return {"state": "signed-in"}
    raise BridgeFailure(400, run.state()["error"] or "Apple did not accept the code. Start the download again.")


@app.get("/accounts/{account_id}")
async def account_status(account_id: AccountId, apple_id: Annotated[str, StringConstraints(min_length=3, max_length=320)]) -> dict[str, Any]:
    if account_id in sign_ins and not sign_ins[account_id].reader.done():
        return {"state": "needs-code"}
    if (run := runs.get(account_id)) is not None and run.state()["needsCode"]:
        return {"state": "needs-code"}
    if not _cookie_dir(account_id).exists():
        return {"state": "signed-out"}
    process = await _spawn([*_base_command(apple_id, account_id, "parameter"), "--auth-only"], with_stdin=False)
    try:
        output, _ = await asyncio.wait_for(process.communicate(), STATUS_TIMEOUT_S)
    except TimeoutError as error:
        await _stop(process)
        raise BridgeFailure(504, "Apple did not answer in time.") from error
    text = output.decode(errors="replace")
    if process.returncode == 0 or AUTH_SUCCEEDED.search(text):
        return {"state": "signed-in"}
    return {"state": "signed-out", "detail": _friendly(text, "The iCloud sign-in has expired.")}


@app.delete("/accounts/{account_id}", status_code=204)
async def forget_account(account_id: AccountId) -> None:
    async with _lock(account_id):
        await _drop_sign_in(account_id)
        if run := runs.pop(account_id, None):
            await run.close()
        await asyncio.to_thread(shutil.rmtree, _cookie_dir(account_id), True)


@app.post("/accounts/{account_id}/run", status_code=202)
async def start_run(account_id: AccountId, body: RunRequest) -> dict[str, Any]:
    async with _lock(account_id):
        if account_id in sign_ins:
            raise BridgeFailure(409, "Finish signing in to iCloud first.")
        current = runs.get(account_id)
        if current is not None and current.state()["running"]:
            raise BridgeFailure(409, "An iCloud download is already running.")
        if not _cookie_dir(account_id).exists():
            raise BridgeFailure(409, "Sign in to iCloud first.")
        destination = downloads_dir / body.folder
        destination.mkdir(parents=True, exist_ok=True)
        command = [
            *_base_command(body.apple_id, account_id, "parameter"),
            "--directory", str(destination),
            "--folder-structure", "{:%Y/%m}",
            "--size", "original",
            "--live-photo-size", "original",
            "--live-photo-mov-filename-policy", "original",
        ]
        if body.skip_created_before is not None:
            command += ["--skip-created-before", body.skip_created_before.date().isoformat()]
        if body.skip_created_after is not None:
            command += ["--skip-created-after", body.skip_created_after.date().isoformat()]
        runs[account_id] = DownloadRun(account_id, await _spawn(command, with_stdin=True))
        return runs[account_id].state()


@app.get("/accounts/{account_id}/run")
async def run_status(account_id: AccountId) -> dict[str, Any]:
    run = runs.get(account_id)
    if run is None:
        raise BridgeFailure(404, "No iCloud download has run since the iCloud service started.")
    return run.state()


@app.delete("/accounts/{account_id}/run", status_code=204)
async def stop_run(account_id: AccountId) -> None:
    if run := runs.get(account_id):
        await run.close()
