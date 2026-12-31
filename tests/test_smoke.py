"""Exercise the stand-in engine without launching the desktop app."""
import socket

import pytest

from app.tests import smoke


REQUEST = (b"GET /ws?token=synthetic HTTP/1.1\r\nHost: localhost\r\n"
           b"Origin: http://synthetic.localhost\r\n"
           b"Connection: keep-alive, Upgrade\r\nupgrade: WebSocket\r\n"
           b"Sec-WebSocket-Version: 13\r\nSec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\n\r\n")


def exchange(request):
    log = []
    with socket.create_server(("127.0.0.1", 0)) as listener, \
            socket.create_connection(listener.getsockname(), timeout=2) as client:
        conn, _ = listener.accept()
        with conn:
            conn.settimeout(2)
            client.sendall(request)
            client.shutdown(socket.SHUT_WR)
            smoke.upgrade(conn, "synthetic", log.append)
        with client.makefile("rb") as stream:
            response = stream.read()
    assert "synthetic" not in "".join(log)
    return response, log


def test_window_upgrade_across_reads():
    # Force the key beyond the first 8 KiB, regardless of TCP coalescing.
    request = REQUEST.replace(b"Host:", b"X-Pad: " + b"x" * 8192 + b"\r\nHost:")
    response, log = exchange(request)
    assert response.startswith(b"HTTP/1.1 101 ")
    assert b"\r\nUpgrade: websocket\r\n" in response
    assert b"\r\nConnection: Upgrade\r\n" in response
    assert b"\r\nSec-WebSocket-Accept: s3pPLMBiTxaQ9kYGzzhZRbK+xOo=\r\n" in response
    assert b"\r\n\r\n" in response
    assert "window connected" in log


@pytest.mark.parametrize("bad_request", [
    REQUEST.replace(b"token=synthetic", b"token=wrong"),
    b"GET /ws?token=synthetic HTTP/1.1\r\nHost: localhost\r\n\r\n",
    REQUEST[:-1],
    REQUEST.replace(b"keep-alive, Upgrade", b"keep-alive"),
    REQUEST.replace(b"WebSocket\r\n", b"other\r\n"),
    REQUEST.replace(b"Version: 13", b"Version: 12"),
    REQUEST.replace(b"dGhl", b"!!!!"),
], ids=["auth", "plain-http", "incomplete", "connection", "upgrade", "version", "key"])
def test_rejected_request_never_marks_window_connected(bad_request):
    response, log = exchange(bad_request)
    assert not response.startswith(b"HTTP/1.1 101")
    assert "window connected" not in log
