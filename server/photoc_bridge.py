import json
import mimetypes
import os
import re
import signal
import socketserver
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler
from pathlib import Path

SOCKET_PATH = Path(os.environ.get("PHOTOC_BRIDGE_SOCKET", "/run/pix-photoc/bridge.sock"))
VNC_DIR = Path(os.environ.get("PHOTOC_VNC_DIR", "/run/pix-photoc/vnc"))
SESSIONS_DIR = Path(os.environ.get("PHOTOC_SESSIONS_DIR", "/photoc-sessions"))
HOMES_DIR = Path(os.environ.get("PHOTOC_HOMES_DIR", "/tmp/photoc-homes"))
NOVNC_DIR = Path(os.environ.get("PHOTOC_NOVNC_DIR", "/usr/share/novnc"))
X_SOCKETS = Path("/tmp/.X11-unix")
MAX_SESSIONS = int(os.environ.get("PHOTOC_MAX_SESSIONS", "2"))
FIRST_DISPLAY = 10
DISPLAY_WAIT_S = 10
STOP_GRACE_S = 5
SESSION_ID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
SCREEN = os.environ.get("PHOTOC_GEOMETRY", "1920x1080")

mimetypes.add_type("text/javascript", ".js")


class Failure(Exception):
    def __init__(self, status: int, detail: str) -> None:
        super().__init__(detail)
        self.status = status
        self.detail = detail


class Session:
    def __init__(self, session_id: str, display: int, processes: list[subprocess.Popen]) -> None:
        self.id = session_id
        self.display = display
        self.processes = processes
        self.started = time.time()

    @property
    def editor(self) -> subprocess.Popen:
        return self.processes[-1]

    def running(self) -> bool:
        return self.editor.poll() is None

    def stop(self) -> None:
        for process in reversed(self.processes):
            if process.poll() is None:
                try:
                    os.killpg(process.pid, signal.SIGTERM)
                except ProcessLookupError:
                    pass
        deadline = time.time() + STOP_GRACE_S
        for process in self.processes:
            try:
                process.wait(max(0.1, deadline - time.time()))
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                process.wait()
        vnc_socket(self.id).unlink(missing_ok=True)
        (X_SOCKETS / f"X{self.display}").unlink(missing_ok=True)


sessions: dict[str, Session] = {}
lock = threading.Lock()


def vnc_socket(session_id: str) -> Path:
    return VNC_DIR / f"{session_id}.sock"


def _free_display() -> int:
    used = {session.display for session in sessions.values()}
    display = FIRST_DISPLAY
    while display in used or (X_SOCKETS / f"X{display}").exists() or Path(f"/tmp/.X{display}-lock").exists():
        display += 1
    return display


def _spawn(command: list[str], env: dict[str, str], cwd: Path) -> subprocess.Popen:
    return subprocess.Popen(
        command, env=env, cwd=cwd, stdin=subprocess.DEVNULL, start_new_session=True
    )


def start_session(session_id: str, file_name: str) -> dict:
    folder = SESSIONS_DIR / session_id
    image = (folder / file_name).resolve()
    if not image.is_file() or image.parent != folder.resolve():
        raise Failure(404, "The image to edit is missing.")
    with lock:
        if session_id in sessions and sessions[session_id].running():
            return describe(sessions[session_id])
        if session_id in sessions:
            sessions.pop(session_id).stop()
        if sum(session.running() for session in sessions.values()) >= MAX_SESSIONS:
            raise Failure(409, f"PhotoC is already open {MAX_SESSIONS} times. Close one first.")
        display = _free_display()
        home = HOMES_DIR / session_id
        home.mkdir(parents=True, exist_ok=True)
        VNC_DIR.mkdir(parents=True, exist_ok=True)
        vnc_socket(session_id).unlink(missing_ok=True)
        env = {
            "PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"),
            "DISPLAY": f":{display}",
            "HOME": str(home),
            "LIBGL_ALWAYS_SOFTWARE": "1",
            "NO_AT_BRIDGE": "1",
        }
        processes: list[subprocess.Popen] = []
        try:
            _launch(session_id, display, env, folder, image, processes)
        except Exception:
            if processes:
                Session(session_id, display, processes).stop()
            raise
        sessions[session_id] = Session(session_id, display, processes)
        return describe(sessions[session_id])


def _launch(
    session_id: str, display: int, env: dict[str, str], folder: Path, image: Path, processes: list[subprocess.Popen]
) -> None:
    xvnc = [
        "Xvnc", f":{display}", "-geometry", SCREEN, "-depth", "24", "-SecurityTypes", "None",
        "-AlwaysShared", "-rfbport", "-1", "-rfbunixpath", str(vnc_socket(session_id)),
    ]
    processes.append(_spawn(xvnc, env, folder))
    deadline = time.time() + DISPLAY_WAIT_S
    while not ((X_SOCKETS / f"X{display}").exists() and vnc_socket(session_id).exists()):
        if time.time() > deadline or processes[0].poll() is not None:
            raise Failure(500, "The PhotoC screen did not start.")
        time.sleep(0.1)
    processes.append(_spawn(["openbox"], env, folder))
    processes.append(_spawn(["photoc", str(image)], env, folder))


def describe(session: Session | None) -> dict:
    if session is None:
        return {"running": False, "exitCode": None}
    return {"running": session.running(), "exitCode": session.editor.poll()}


def stop_session(session_id: str) -> None:
    with lock:
        session = sessions.pop(session_id, None)
    if session is not None:
        session.stop()


def reap_forever() -> None:
    while True:
        time.sleep(2)
        with lock:
            finished = [session for session in sessions.values() if not session.running()]
        for session in finished:
            for process in session.processes[:-1]:
                if process.poll() is None:
                    try:
                        os.killpg(process.pid, signal.SIGTERM)
                    except ProcessLookupError:
                        pass


def novnc_file(path: str) -> Path:
    candidate = (NOVNC_DIR / path).resolve()
    if not candidate.is_relative_to(NOVNC_DIR.resolve()) or not candidate.is_file():
        raise Failure(404, "Not found")
    return candidate


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, format: str, *args: object) -> None:
        print(f"{self.command} {self.path.split('?')[0]} {args[1] if len(args) > 1 else ''}", flush=True)

    def address_string(self) -> str:
        return "pix"

    def _send(self, status: int, body: bytes, content_type: str = "application/json") -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _json(self, status: int, value: object) -> None:
        self._send(status, json.dumps(value).encode())

    def _body(self) -> dict:
        length = int(self.headers.get("Content-Length") or 0)
        try:
            value = json.loads(self.rfile.read(length) or b"{}")
        except ValueError as error:
            raise Failure(400, "Invalid JSON") from error
        if not isinstance(value, dict):
            raise Failure(400, "Invalid JSON")
        return value

    def _session_id(self, parts: list[str]) -> str:
        if len(parts) < 2 or not SESSION_ID.match(parts[1]):
            raise Failure(404, "Not found")
        return parts[1]

    def _dispatch(self) -> None:
        parts = [part for part in self.path.split("?")[0].split("/") if part]
        if parts[:1] == ["novnc"] and self.command in ("GET", "HEAD"):
            path = novnc_file("/".join(parts[1:]))
            content_type = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
            self._send(200, path.read_bytes(), content_type)
            return
        if parts[:1] != ["sessions"]:
            raise Failure(404, "Not found")
        session_id = self._session_id(parts)
        if self.command == "POST" and len(parts) == 2:
            file_name = self._body().get("file")
            if not isinstance(file_name, str) or "/" in file_name or file_name in ("", ".", ".."):
                raise Failure(400, "Invalid file name")
            self._json(200, start_session(session_id, file_name))
        elif self.command == "GET" and len(parts) == 2:
            with lock:
                self._json(200, describe(sessions.get(session_id)))
        elif self.command == "DELETE" and len(parts) == 2:
            stop_session(session_id)
            self._send(204, b"")
        else:
            raise Failure(404, "Not found")

    def _handle(self) -> None:
        try:
            self._dispatch()
        except Failure as failure:
            self._json(failure.status, {"detail": failure.detail})
        except Exception as error:
            self._json(500, {"detail": f"PhotoC service error: {type(error).__name__}"})
            raise

    do_GET = do_POST = do_DELETE = do_HEAD = _handle


class Server(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    daemon_threads = True


def main() -> None:
    SOCKET_PATH.parent.mkdir(parents=True, exist_ok=True)
    SOCKET_PATH.unlink(missing_ok=True)
    for stale in VNC_DIR.glob("*.sock") if VNC_DIR.exists() else []:
        stale.unlink(missing_ok=True)
    threading.Thread(target=reap_forever, daemon=True).start()
    with Server(str(SOCKET_PATH), Handler) as server:
        os.chmod(SOCKET_PATH, 0o660)
        print(f"PhotoC bridge listening on {SOCKET_PATH}", flush=True)
        server.serve_forever()


if __name__ == "__main__":
    main()
