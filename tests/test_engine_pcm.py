"""The engine side of the desktop app: audio frames from the Rust shell, the per-launch token and
the ready line (see docs/protocol.md)."""
import threading

import numpy as np
from fastapi.testclient import TestClient

from cue.asr.sources import PcmFeed, pcm_chunks
from cue.config import Config
from cue.server import create_app


def test_pcm_feed_is_fifo_and_bounded():
    f = PcmFeed(maxlen=3)
    for i in range(5):
        f.put(np.full(4, i, np.float32))
    assert [int(f.get(0.01)[0]) for _ in range(3)] == [2, 3, 4]
    assert f.get(0.01) is None


def test_pcm_chunks_stops():
    f, stop = PcmFeed(), threading.Event()
    f.put(np.ones(1600, np.float32))
    it = pcm_chunks(f, stop)
    assert len(next(it)) == 1600
    stop.set()
    assert list(it) == []


def test_audio_endpoint_delivers_frames_in_order():
    app = create_app(Config(asr="none", translator="mock"))
    core = app.state.core
    with TestClient(app) as c:
        core.source_name = "pcm"            # as if started; the endpoint checks this
        with c.websocket_connect("/audio") as ws:
            ws.send_bytes(np.arange(1600, dtype="<f4").tobytes())
            ws.send_bytes(b"\x00\x01\x02")               # not a multiple of 4: ignored
            ws.send_bytes(np.full(1600, 7, "<f4").tobytes())
    a, b = core.pcm.get(1), core.pcm.get(1)
    assert a[0] == 0 and a[-1] == 1599 and b[0] == 7 and core.pcm.get(0.05) is None


def test_audio_dropped_when_not_listening():
    app = create_app(Config(asr="none", translator="mock"))
    with TestClient(app) as c, c.websocket_connect("/audio") as ws:
        ws.send_bytes(np.ones(1600, "<f4").tobytes())
    assert app.state.core.pcm.get(0.05) is None


def test_token_required_when_set():
    app = create_app(Config(asr="none", translator="mock", token="s3cret"))
    with TestClient(app) as c:
        assert c.get("/api/state").status_code == 403
        assert c.get("/api/state?token=s3cret").status_code == 200
        assert c.get("/api/state", headers={"X-Cue-Token": "s3cret"}).status_code == 200


def test_ready_line_format():
    from cue.server import ready_line
    assert ready_line(51234).startswith('CUE_ENGINE_READY {"port": 51234')


def test_websockets_rejected_without_token():
    import pytest
    from starlette.websockets import WebSocketDisconnect
    app = create_app(Config(asr="none", translator="mock", token="s3cret"))
    with TestClient(app) as c:
        for path in ("/ws", "/audio"):
            with pytest.raises(WebSocketDisconnect) as e:
                with c.websocket_connect(path) as ws:
                    ws.receive_text()
            assert e.value.code == 4403
        with c.websocket_connect("/ws?token=s3cret") as ws:
            assert ws.receive_json()["type"] == "hello"


def test_engine_exits_when_the_shell_goes_away():
    """The shell keeps the engine's stdin open; if the shell dies the pipe closes and the engine
    must stop, so an orphaned engine never keeps a model in memory."""
    import io
    from cue.server import watch_parent
    fired = threading.Event()
    t = watch_parent(io.BytesIO(b""), fired.set)        # already at EOF: the shell is gone
    t.join(2)
    assert fired.is_set()
    r, w = __import__("os").pipe()
    fired2 = threading.Event()
    watch_parent(open(r, "rb"), fired2.set)
    assert not fired2.wait(0.3)                          # pipe still open: keep running
    __import__("os").close(w)
    assert fired2.wait(2)


def test_no_ready_line_when_speech_recognition_cannot_start(capsys):
    """Review finding: with the recognizer broken (e.g. model missing) the engine must not say
    ready, or the window shows 聆聽中 while nothing can ever appear. It fails startup instead, so
    the shell reports the engine as stopped."""
    import pytest
    app = create_app(Config(asr="pcm", translator="mock", asr_model_dir="models/does-not-exist"))
    with pytest.raises(Exception):
        with TestClient(app):
            pass
    assert "CUE_ENGINE_READY" not in capsys.readouterr().out
