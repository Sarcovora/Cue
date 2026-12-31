"""Web server: interpreter screens (/), context editor (/context), WebSocket feed, editing API.

Run:  python -m cue.server            (reads config.toml)
"""
from __future__ import annotations

import argparse
import asyncio
import copy
import ipaddress
import json
import secrets
from contextlib import asynccontextmanager, suppress
from datetime import date
from pathlib import Path

from fastapi import Body, Depends, FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse

from . import __version__

import numpy as np

from .asr.sources import (AudioASRSource, PcmFeed, ReplaySource, SherpaEngine, mic_chunks,
                          pcm_chunks, wav_chunks)
from .config import ROOT, Config, load_config
from .console import utf8_output
from .context.scripture import ScriptureStore
from .chinese import script_forms
from .context.store import ContextStore, DuplicateEnglish
from .context.transfer import NotAGlossary
from .context.transfer import apply as import_apply
from .context.transfer import export_text
from .context.transfer import preview as import_preview
from .pipeline import Hub, Pipeline
from .segmenter import PROFILES
from .translate.backends import make_translator
from .translate.models import CHOICES

WEB = Path(__file__).parent / "web"
# The desktop app's windows: packaged (Mac, Windows), and `tauri dev`, which serves them itself on 1430.
APP_ORIGINS = ["tauri://localhost", "http://tauri.localhost", "http://127.0.0.1:1430", "http://localhost:1430"]


class App:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        packs = cfg.path(cfg.packs_dir)
        self.ctx = ContextStore(packs, edits=cfg.path(cfg.glossary_edits) if cfg.glossary_edits else None)
        self.scripture = ScriptureStore(packs / "user" / "scripture")
        self.hub = Hub()
        self.translator = make_translator(cfg, self.ctx)
        self.pipeline = Pipeline(cfg, self.ctx, self.translator, self.hub, self.scripture)
        self.engine: SherpaEngine | None = None
        self.source_task: asyncio.Task | None = None
        self.source_name = "idle"
        self.audio_source: AudioASRSource | None = None
        self.pcm = PcmFeed()     # audio pushed by the desktop shell over /audio
        self.keeper: asyncio.Task | None = None        # keeps the translation model in memory
        self.quitting: asyncio.Task | None = None      # the one cleanup of this engine's life

    async def quit_cleanup(self) -> bool:
        """Take the translation model out of memory. Runs once, however often it is asked for, and
        goes on if the caller leaves."""
        if not hasattr(self.translator, "release"):    # mock, anthropic
            return False
        if self.quitting is None:
            self.quitting = asyncio.create_task(self.translator.release(self.keeper))
        return await asyncio.shield(self.quitting)

    async def start_source(self, kind: str) -> None:
        await self.stop_source()
        cfg = self.cfg
        if kind == "demo":
            text = (ROOT / "samples" / "sermon_en.txt").read_text(encoding="utf-8")
            events = ReplaySource(text).events()
        elif kind in ("sherpa", "mic", "wav", "pcm"):
            if self.engine is None:
                self.engine = await asyncio.to_thread(
                    SherpaEngine, cfg.path(cfg.asr_model_dir), cfg.asr_threads, cfg.asr_provider)
            if kind == "wav":
                wav = cfg.path(cfg.asr_wav)
                factory = lambda stop: wav_chunks(wav, pace=True)
            elif kind == "pcm":            # the desktop shell captures; no sounddevice here
                self.pcm.clear()
                factory = lambda stop: pcm_chunks(self.pcm, stop)
            else:
                factory = lambda stop: mic_chunks(cfg.audio_device, stop)
            self.audio_source = AudioASRSource(self.engine, factory, cfg.endpoint_ms,
                                               cfg.max_utterance_s)
            events = self.audio_source.events()
        else:
            raise ValueError(f"unknown source {kind}")
        self.source_name = kind
        self.source_task = asyncio.create_task(self._run(events))

    async def _run(self, events) -> None:
        try:
            await self.pipeline.run(events)
        except asyncio.CancelledError:
            raise
        except Exception as e:
            print(f"[server] source stopped: {e!r}")
        finally:
            self.source_name = "idle"

    async def stop_source(self) -> None:
        if self.audio_source:
            self.audio_source.stop.set()
            self.audio_source = None
        if self.source_task and not self.source_task.done():
            self.source_task.cancel()
            with suppress(asyncio.CancelledError, Exception):
                await self.source_task
        self.source_task = None
        self.source_name = "idle"


def ready_line(port: int) -> str:
    """The one line the engine prints when the desktop shell may connect (docs/protocol.md)."""
    return "CUE_ENGINE_READY " + json.dumps({"port": port, "version": __version__})


def _pipe_peek(stream):
    """On Windows, a function that raises OSError once the other end of the pipe `stream` is closed.
    None elsewhere, and when the stream is not a pipe."""
    try:
        import _winapi
        import msvcrt
        handle = msvcrt.get_osfhandle(stream.fileno())
        peek = lambda: _winapi.PeekNamedPipe(handle, 0)
        peek()
    except BrokenPipeError:
        return peek                       # already closed: the first look says so
    except (ImportError, OSError, ValueError):
        return None
    return peek


def watch_parent(stream, on_eof, peek=None, every: float = 0.5) -> "threading.Thread":
    """Call on_eof when `stream` (the engine's stdin, held open by the desktop shell) closes:
    that happens however the shell ends, even a crash, so the engine never outlives it. On Windows a read that waits on
    stdin blocks everything else that looks at stdin, such as a DLL being loaded (the speech
    recognizer): there the pipe is looked at twice a second instead."""
    import threading
    import time
    peek = peek or _pipe_peek(stream)

    def run():
        try:
            while peek:
                peek()
                time.sleep(every)
            while stream.read(1024):
                pass
        except (OSError, ValueError):
            pass
        on_eof()

    t = threading.Thread(target=run, name="watch-parent", daemon=True)
    t.start()
    return t


def bind_socket(host: str, port: int):
    """Bind and listen at once, before the slow model load: the port is reserved from the start
    and connections made after the ready line wait in the backlog. Port 0 picks a free port."""
    import socket
    return socket.create_server((host, port))


def read_token_line(stream) -> str:
    """The desktop shell writes the token as the first line of stdin (argv is visible to other
    local users); the rest of stdin stays open for watch_parent."""
    return stream.readline().decode("utf-8", "replace").strip()


def _loopback(host: str) -> bool:
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return host == "localhost"


def _quit_token_misuse(a: argparse.Namespace, cfg: Config) -> str:
    """Why this launch may not have a quit token, or "": only the desktop app's own launch may."""
    if not (a.token_stdin and a.watch_parent):
        return "needs --token-stdin and --watch-parent"
    if cfg.asr != "pcm":
        return "needs --asr pcm"
    if not _loopback(cfg.host):
        return "needs a loopback --host"
    return ""


def _token_ok(cfg: Config, query, headers) -> bool:
    if not cfg.token:
        return True
    given = query.get("token") or headers.get("x-cue-token") or ""
    return secrets.compare_digest(given, cfg.token)


def create_app(cfg: Config, *, quit_token: str | None = None) -> FastAPI:
    """`quit_token`: the desktop app's own secret for /api/quit-cleanup. It is kept here and not in
    `cfg`, and allows nothing else. Without one, that request is always refused."""
    state = App(cfg)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        try:
            await state.translator.warmup()
            print(f"[server] translator '{state.translator.name}' warmed up")
        except Exception as e:
            print(f"[server] translator warmup failed (will retry on first use): {e!r}")
        if cfg.asr in ("sherpa", "mic", "wav", "pcm"):
            try:
                await state.start_source(cfg.asr)
                print(f"[server] listening ({cfg.asr})")
            except Exception as e:
                print(f"[server] could not start ASR: {e}")
                if cfg.asr == "pcm":
                    # under the desktop app: never report ready without a recognizer; failing
                    # startup lets the app show the engine as stopped (docs/protocol.md)
                    raise
        elif cfg.asr == "replay":
            await state.start_source("demo")
        if hasattr(state.translator, "keep_loaded"):
            state.keeper = asyncio.create_task(state.translator.keep_loaded())
        print(ready_line(cfg.port), flush=True)
        yield
        if state.keeper:
            state.keeper.cancel()
        await state.stop_source()

    app = FastAPI(title="Cue", lifespan=lifespan)

    @app.middleware("http")
    async def require_token(request: Request, call_next):
        if not _token_ok(cfg, request.query_params, request.headers):
            return JSONResponse({"detail": "token required"}, status_code=403)
        return await call_next(request)
    # Added after the token check so it wraps it: a CORS preflight carries no token. Only the
    # desktop app's own windows may read the answers. x-cue-quit-token is left out on purpose: the
    # shell sends it itself, and no page may.
    app.add_middleware(CORSMiddleware, allow_origins=APP_ORIGINS, allow_methods=["*"],
                       allow_headers=["x-cue-token", "x-admin-token", "content-type"])
    app.state.core = state

    def is_local(request: Request) -> bool:
        host = request.client.host if request.client else ""
        return _loopback(host) or host == "testclient"

    def admin(request: Request) -> None:
        token = request.headers.get("x-admin-token") or request.query_params.get("token") or ""
        if cfg.admin_token:
            if token != cfg.admin_token:
                raise HTTPException(403, "admin token required")
            return
        if not is_local(request):
            raise HTTPException(403, "set admin_token in config.toml to edit from other devices")

    def desktop_quit(request: Request) -> None:
        """Only the desktop app that started this engine: "pcm" is its audio, and it gave both
        tokens. Both must be in their headers; in the address they are not enough. The admin token
        plays no part: it is the operator's, and the app does not know it."""
        def given(header: str, secret: str) -> bool:
            return secrets.compare_digest((request.headers.get(header) or "").encode(), secret.encode())
        if not (quit_token and cfg.token and cfg.asr == "pcm" and is_local(request)
                and given("x-cue-token", cfg.token) and given("x-cue-quit-token", quit_token)):
            raise HTTPException(403, "only for the desktop app")

    # ---------------- pages
    @app.get("/")
    async def interpreter_page():
        return FileResponse(WEB / "interpreter.html")

    @app.get("/context")
    async def context_page():
        return FileResponse(WEB / "context.html")

    # ---------------- live feed
    @app.websocket("/audio")
    async def audio(websocket: WebSocket):
        """16 kHz mono float32 little-endian frames from the desktop shell (docs/protocol.md)."""
        if not _token_ok(cfg, websocket.query_params, websocket.headers):
            await websocket.close(code=4403)
            return
        await websocket.accept()
        try:
            while True:
                data = await websocket.receive_bytes()
                if len(data) % 4 or state.source_name != "pcm":
                    continue
                state.pcm.put(np.frombuffer(data, "<f4").copy())
        except (WebSocketDisconnect, RuntimeError):
            pass

    @app.websocket("/ws")
    async def ws(websocket: WebSocket):
        if not _token_ok(cfg, websocket.query_params, websocket.headers):
            await websocket.close(code=4403)
            return
        await websocket.accept()
        q = state.hub.subscribe()
        recv = get = None
        try:
            # Take the snapshot before yielding: new citations already enter q.
            snapshot = copy.deepcopy(state.hub.snapshot())
            await websocket.send_json({"type": "hello", "targets": cfg.targets,
                                       "profile": cfg.profile, "source": state.source_name})
            await websocket.send_json(snapshot)
            recv = asyncio.create_task(websocket.receive_text())
            while True:
                get = asyncio.create_task(q.get())
                done, _ = await asyncio.wait({get, recv}, return_when=asyncio.FIRST_COMPLETED)
                if recv in done:
                    break
                await websocket.send_json(get.result())
        except (WebSocketDisconnect, RuntimeError):
            pass
        finally:
            state.hub.unsubscribe(q)
            for task in (recv, get):
                if task is not None:
                    if not task.done():
                        task.cancel()
                    elif not task.cancelled():
                        task.exception()  # disconnect may coincide with a failed send

    # ---------------- status / control
    @app.get("/api/state")
    async def get_state():
        a = state.audio_source
        return {"source": state.source_name, "targets": cfg.targets, "profile": cfg.profile,
                "profiles": list(PROFILES), "translator": state.translator.name,
                "asr_rtf": round(a.rtf, 3) if a and a.rtf else None,
                "scripture_text": state.scripture.available,
                "metrics": state.pipeline.summary()}

    @app.post("/api/source/{kind}", dependencies=[Depends(admin)])
    async def start(kind: str):
        if kind == "stop":
            await state.stop_source()
        else:
            try:
                await state.start_source(kind)
            except Exception as e:
                raise HTTPException(400, str(e))
        return {"source": state.source_name}

    @app.post("/api/clear", dependencies=[Depends(admin)])
    async def clear():
        state.pipeline.clear()
        return {"ok": True}

    @app.post("/api/profile", dependencies=[Depends(admin)])
    async def set_profile(body: dict = Body(...)):
        try:
            state.pipeline.set_profile(body.get("profile", ""))
        except ValueError:
            raise HTTPException(400, f"profile must be one of {list(PROFILES)}")
        return {"profile": cfg.profile}

    @app.get("/api/model")
    async def get_model():
        tr = state.translator
        if not hasattr(tr, "model_choices"):       # mock, anthropic
            return {"model": None, "choices": []}
        return {"model": cfg.openai_model, "choices": await tr.model_choices()}

    @app.post("/api/model", dependencies=[Depends(admin)])
    async def set_model(body: dict = Body(...)):
        """Answers when the new model is loaded and in use (up to a minute for a large one)."""
        if not hasattr(state.translator, "switch"):
            raise HTTPException(400, "this translator has no choice of models")
        try:
            await state.translator.switch(str(body.get("model") or ""))
        except ValueError as e:
            raise HTTPException(400, str(e))
        except Exception as e:
            print(f"[server] model switch failed: {e!r}")
            raise HTTPException(502, "That model could not be loaded.")
        return {"model": cfg.openai_model}

    @app.post("/api/quit-cleanup", dependencies=[Depends(desktop_quit)])
    async def quit_cleanup():
        """The desktop app is about to quit and stop this engine. Not for the end of a meeting:
        nothing is translated afterwards. Answers within a second: 200 if the model's memory was
        given back, otherwise 503."""
        unloaded = await state.quit_cleanup()
        return JSONResponse({"unloaded": unloaded}, status_code=200 if unloaded else 503)

    # ---------------- context editing
    edit_lock = asyncio.Lock()

    async def edit(operation, *args):
        async with edit_lock:
            draft = state.ctx.edit_snapshot()
            worker = asyncio.get_running_loop().run_in_executor(None, operation, draft, *args)
            # A cancelled request cannot stop a file replacement. Keep the lock until
            # it finishes and publish a successful save before propagating cancellation.
            cancelled = None
            while not worker.done():
                try:
                    await asyncio.wait([worker])
                except asyncio.CancelledError as exc:
                    cancelled = exc
            result = worker.result()
            state.ctx.publish(draft)
            if cancelled is not None:
                raise cancelled
            return result

    @app.get("/api/context/glossary")
    async def glossary():
        return {"entries": state.ctx.list_entries()}

    @app.post("/api/context/glossary", dependencies=[Depends(admin)])
    async def upsert(body: dict = Body(...)):
        try:
            e = await edit(ContextStore.upsert, body)
        except DuplicateEnglish as ex:
            raise HTTPException(400, {"message": str(ex), "existing_id": ex.existing_id})
        except ValueError as ex:
            raise HTTPException(400, str(ex))
        return {"id": e.id}

    @app.get("/api/context/script")
    async def script(text: str = ""):
        return script_forms(text)

    @app.get("/api/context/glossary/export")
    async def glossary_export():
        today = date.today().isoformat()
        return {"text": export_text(state.ctx, today), "count": len(state.ctx.user_entries),
                "filename": f"Cue glossary {today}.yaml"}

    @app.post("/api/context/glossary/import/preview", dependencies=[Depends(admin)])
    async def glossary_import_preview(body: dict = Body(...)):
        return import_preview(state.ctx, str(body.get("text") or ""))

    @app.post("/api/context/glossary/import", dependencies=[Depends(admin)])
    async def glossary_import(body: dict = Body(...)):
        try:
            return await edit(import_apply, str(body.get("text") or ""), dict(body.get("keep") or {}))
        except NotAGlossary as ex:
            raise HTTPException(400, str(ex))

    @app.delete("/api/context/glossary/{eid}", dependencies=[Depends(admin)])
    async def delete(eid: str):
        try:
            return {"result": await edit(ContextStore.delete, eid)}
        except KeyError:
            raise HTTPException(404, "no such entry")

    # ---------------- review: suggested terms waiting for an interpreter
    def _review(ctx):
        from .context.review import Review
        return Review(ctx, ctx.base_dir.parent)

    @app.get("/api/review/sources", dependencies=[Depends(admin)])
    async def review_sources():
        return {"sources": await asyncio.to_thread(_review(state.ctx.edit_snapshot()).sources)}

    @app.get("/api/review/queue", dependencies=[Depends(admin)])
    async def review_queue(source: str = ""):
        try:
            return {"items": await asyncio.to_thread(_review(state.ctx.edit_snapshot()).queue, source)}
        except KeyError:
            raise HTTPException(404, "no such list of suggestions")

    @app.post("/api/review/reject", dependencies=[Depends(admin)])
    async def review_reject(body: dict = Body(...)):
        await edit(lambda ctx: _review(ctx).reject(str(body.get("en", "")), str(body.get("zh", "")),
                                                 str(body.get("source", ""))))
        return {"ok": True}

    @app.post("/api/review/unreject", dependencies=[Depends(admin)])
    async def review_unreject(body: dict = Body(...)):
        await edit(lambda ctx: _review(ctx).unreject(str(body.get("en", "")), str(body.get("zh", ""))))
        return {"ok": True}

    @app.get("/api/context/session")
    async def get_session():
        from dataclasses import asdict
        return asdict(state.ctx.session)

    @app.put("/api/context/session", dependencies=[Depends(admin)])
    async def put_session(body: dict = Body(...)):
        from dataclasses import asdict
        return asdict(await edit(ContextStore.set_session, body))

    @app.get("/api/context/asr_fixes")
    async def get_fixes():
        return {"text": await asyncio.to_thread(state.ctx.edit_snapshot().user_asr_fixes)}

    @app.put("/api/context/asr_fixes", dependencies=[Depends(admin)])
    async def put_fixes(body: dict = Body(...)):
        return {"rules": await edit(ContextStore.set_user_asr_fixes, str(body.get("text", "")))}

    @app.post("/api/context/reload", dependencies=[Depends(admin)])
    async def reload_ctx():
        await edit(ContextStore.reload)
        state.scripture.reload()
        return {"entries": len(state.ctx.entries), "scripture_text": state.scripture.available}

    @app.get("/api/context/prompt")
    async def preview_prompt(target: str = "zh"):
        from .translate.prompts import standing_prompt
        return {"target": target, "prompt": standing_prompt(target, state.ctx)}

    return app


def config_from_args(argv: list[str] | None = None) -> Config:
    a = _parser().parse_args(argv)
    cfg = load_config(a.config)
    for k in ("asr", "translator", "host", "port", "token", "glossary_edits"):
        if getattr(a, k) is not None:       # --port 0 is a real value: pick a free port
            setattr(cfg, k, getattr(a, k))
    if a.model in CHOICES and cfg.openai_prompt == "chat":
        cfg.own_model, cfg.openai_model = cfg.openai_model, a.model
    return cfg


def _parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default=None)
    ap.add_argument("--asr", help="override: sherpa | wav | replay | pcm | none")
    ap.add_argument("--translator", help="override: anthropic | openai | mock")
    ap.add_argument("--model", help="translation model chosen in the app (cue/translate/models.py)")
    ap.add_argument("--host")
    ap.add_argument("--port", type=int)
    ap.add_argument("--token", help="require this token on every request (set by the desktop app)")
    ap.add_argument("--token-stdin", action="store_true",
                    help="read the token from the first line of stdin (the desktop app sends it)")
    ap.add_argument("--quit-token-stdin", action="store_true",
                    help="read the secret for /api/quit-cleanup from the second line of stdin (desktop app only)")
    ap.add_argument("--watch-parent", action="store_true",
                    help="exit when stdin closes (the desktop app holds it open)")
    ap.add_argument("--glossary-edits", help="the file for glossary changes made in the app")
    return ap


def main() -> None:
    utf8_output()
    a = _parser().parse_args()
    cfg = config_from_args()
    import os
    import sys

    import uvicorn
    if a.quit_token_stdin and (why := _quit_token_misuse(a, cfg)):
        sys.exit(f"[server] --quit-token-stdin {why}")
    if a.token_stdin:
        cfg.token = read_token_line(sys.stdin.buffer)
        if not cfg.token:
            sys.exit("[server] --token-stdin: no token on stdin")
    quit_token = None
    if a.quit_token_stdin:
        quit_token = read_token_line(sys.stdin.buffer)
        if not quit_token or quit_token == cfg.token:
            sys.exit("[server] --quit-token-stdin: no second, different token on stdin")
    if a.watch_parent:
        watch_parent(sys.stdin.buffer, lambda: os._exit(0))
    sock = bind_socket(cfg.host, cfg.port)
    cfg.port = sock.getsockname()[1]          # the real port when 0 was asked for
    print(f"[server] interpreter screen: http://{cfg.host}:{cfg.port}/   context: /context")
    server = uvicorn.Server(uvicorn.Config(create_app(cfg, quit_token=quit_token), log_level="warning"))
    server.run(sockets=[sock])


if __name__ == "__main__":
    main()
