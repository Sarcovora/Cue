"""Exercise the async handlers directly, with no server or audio source."""
import asyncio
import threading

import pytest

from cue.config import Config
from cue.context import store
from cue.server import create_app


async def test_blocked_save_keeps_loop_live_and_serializes_cancelled_edit(tmp_path, monkeypatch):
    app = create_app(Config(asr="none", translator="mock", packs_dir=str(tmp_path)))
    upsert = next(r.endpoint for r in app.routes if r.name == "upsert")
    ctx = app.state.core.ctx
    loop = asyncio.get_running_loop()
    entered = asyncio.Event()
    release = threading.Event()
    replace = store.replace_file

    def blocked(tmp, path):
        loop.call_soon_threadsafe(entered.set)
        if not release.wait(2):
            raise AssertionError("event loop could not release the blocked write")
        replace(tmp, path)

    monkeypatch.setattr(store, "replace_file", blocked)
    first = asyncio.create_task(upsert({"en": "first", "es": "uno"}))
    try:
        await asyncio.wait_for(entered.wait(), 3)
        if first.done():
            await first
        assert not ctx.user_entries and not ctx.hits("first")
        first.cancel()
        await asyncio.sleep(0)
        first.cancel()
        second = asyncio.create_task(upsert({"en": "second", "es": "dos"}))
        await asyncio.sleep(0)
        assert not first.done() and not second.done()
    finally:
        release.set()
    with pytest.raises(asyncio.CancelledError):
        await first
    await second
    assert [e.id for e in ctx.hits("first second")] == ["first", "second"]
    assert set(store.ContextStore(tmp_path).user_entries) == {"first", "second"}
