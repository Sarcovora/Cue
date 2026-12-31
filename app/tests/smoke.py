"""Start a built Cue app with a stand-in engine and check that its window really works.

    python app/tests/smoke.py app/src-tauri/target/debug/cue-app.exe

CI runs this on Windows. It passes when the page loaded, got the engine's port and token from the
shell, and opened the event feed (so the content policy and the web view allow it), and when the
engine then sees its stdin close after the app is killed. No microphone, model or engine is needed.
The app uses its normal settings folder: outside CI, point HOME or APPDATA at an empty folder.
"""
import base64
import hashlib
import os
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path


def upgrade(conn: socket.socket, token: str, note) -> None:
    """Accept only an authenticated WebSocket handshake, never log request data."""
    head = bytearray()
    while b"\r\n\r\n" not in head:
        chunk = conn.recv(8192)
        if not chunk or len(head) + len(chunk) > 32768:
            return
        head.extend(chunk)

    request, *lines = head.partition(b"\r\n\r\n")[0].decode("latin-1").split("\r\n")
    if not token or request != f"GET /ws?token={token} HTTP/1.1":
        return
    headers = {}
    for line in lines:
        name, sep, value = line.partition(":")
        if not sep or name.lower() in headers:
            return
        headers[name.lower()] = value.strip()
    connection = headers.get("connection", "").lower().split(",")
    if (not headers.get("host") or headers.get("upgrade", "").lower() != "websocket"
            or "upgrade" not in (part.strip() for part in connection)
            or headers.get("sec-websocket-version") != "13"):
        return
    key = headers.get("sec-websocket-key", "")
    try:
        if len(base64.b64decode(key, validate=True)) != 16:
            return
    except ValueError:
        return

    challenge = key.encode("ascii") + b"258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
    accept = base64.b64encode(hashlib.sha1(challenge).digest())
    conn.sendall(b"HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\n"
                 b"Connection: Upgrade\r\nSec-WebSocket-Accept: " + accept + b"\r\n\r\n")
    note("window connected")
    conn.recv(4096)  # Leave the feed open while the harness stops the app.


def engine(log: Path) -> None:
    """What the app starts through CUE_ENGINE_CMD (docs/protocol.md)."""
    import json
    import threading

    def note(text: str) -> None:
        with log.open("a", encoding="utf-8") as f:
            f.write(text + "\n")

    token = sys.stdin.buffer.readline().decode().strip()

    def watch() -> None:
        sys.stdin.buffer.read()
        note("stdin closed")
        os._exit(0)

    sock = socket.create_server(("127.0.0.1", 0))
    print("CUE_ENGINE_READY " + json.dumps({"port": sock.getsockname()[1], "version": "0"}), flush=True)
    note("ready")
    threading.Thread(target=watch, daemon=True).start()
    while True:
        conn, _ = sock.accept()
        with conn:
            conn.settimeout(5)
            try:
                upgrade(conn, token, note)
            except OSError:
                continue


def wait_for(log: Path, text: str, secs: float, app: subprocess.Popen) -> bool:
    end = time.monotonic() + secs
    while time.monotonic() < end:
        if log.exists() and text in log.read_text(encoding="utf-8"):
            return True
        if text != "stdin closed" and app.poll() is not None:
            print(f"the app exited with code {app.returncode}")
            return False
        time.sleep(0.2)
    return False


def main(exe: str) -> int:
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        log = Path(tmp) / "engine.log"
        env = {**os.environ, "CUE_SMOKE_LOG": str(log),
               "CUE_ENGINE_CMD": f"{sys.executable} {Path(__file__).resolve()}"}  # no spaces allowed
        app = subprocess.Popen([exe], env=env)
        try:
            opened = wait_for(log, "window connected", 90, app)
        finally:
            app.kill()
            app.wait()
        ended = wait_for(log, "stdin closed", 10, app)
        print(log.read_text(encoding="utf-8") if log.exists() else "the engine was never started")
    print(f"window reached the engine: {opened}; engine ended with the app: {ended}")
    return 0 if opened and ended else 1


if __name__ == "__main__":
    if "--token-stdin" in sys.argv:
        engine(Path(os.environ["CUE_SMOKE_LOG"]))
    else:
        sys.exit(main(sys.argv[1]))
