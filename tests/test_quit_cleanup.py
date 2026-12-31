"""POST /api/quit-cleanup: when the desktop app quits, Ollama gives the translation model's memory back.

Nothing here reaches a network: every real httpx transport is replaced by a pretend Ollama."""
import asyncio
import io
import json
import time
from contextlib import asynccontextmanager
from types import SimpleNamespace

import httpx
import pytest

from cue import server
from cue.config import Config
from cue.server import create_app
from cue.translate.models import DEFAULT, STANDARD
from cue.translate.prompts import TranslateRequest

TOKEN = "synthetic-launch-token"
QUIT_TOKEN = "synthetic-quit-secret"
ADMIN = "synthetic-admin"
KEY = "synthetic-api-key"
LARGE = "gemma4:26b"
AUTH = {"X-Cue-Token": TOKEN}                      # what every request of the app carries
QUIT = {**AUTH, "X-Cue-Quit-Token": QUIT_TOKEN}    # what only the request at quit carries
URL = "/api/quit-cleanup"


class Ollama:
    """Remembers every request, and which models are in memory once a request has been served."""

    def __init__(self):
        self.requests, self.loaded, self.cancelled = [], set(), []
        self.hold = lambda path, body: False       # requests that get no answer until `let_go` is set
        self.held, self.let_go = asyncio.Event(), asyncio.Event()
        self.loads_first = False                   # a held request has already put its model in memory
        self.installed = [DEFAULT + ":latest", STANDARD, LARGE]
        self.unload_answer = lambda request: httpx.Response(200, json={"done": True, "done_reason": "unload"})
        self.ps_answer = lambda request: httpx.Response(200, json={"models": [{"name": n} for n in self.loaded]})

    async def serve(self, transport, request: httpx.Request) -> httpx.Response:
        path, body = request.url.path, json.loads(await request.aread() or b"{}")
        self.requests.append((request, body, transport))
        if self.hold(path, body):
            if self.loads_first and "keep_alive" not in body:
                self.loaded.add(body["model"])
            self.held.set()
            try:
                await self.let_go.wait()
            except asyncio.CancelledError:
                self.cancelled.append((path, body.get("model")))
                raise
        if path == "/api/tags":
            return httpx.Response(200, json={"models": [{"name": n} for n in self.installed]})
        if path == "/api/ps":
            return self.ps_answer(request)
        if path == "/api/create":
            return httpx.Response(200, json={"status": "success"})
        if body.get("keep_alive") == 0:
            answer = self.unload_answer(request)
            if answer.status_code == 200:
                self.loaded.discard(body["model"])
            return answer
        self.loaded.add(body["model"])
        if body.get("stream"):
            return httpx.Response(200, text='data: {"choices": [{"delta": {"content": "阿們"}}]}\n\ndata: [DONE]\n')
        return httpx.Response(200, json={"response": "阿們", "choices": []})

    def unloads(self):
        return [(r, b, t) for r, b, t in self.requests if b.get("keep_alive") == 0]

    def unloaded(self):
        return [b["model"] for _, b, _ in self.unloads()]

    def paths(self):
        return [r.url.path for r, _, _ in self.requests]


@pytest.fixture
def ollama(monkeypatch):
    fake = Ollama()

    async def handle(transport, request):
        return await fake.serve(transport, request)
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", handle)
    for name in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY"):
        monkeypatch.delenv(name, raising=False)
        monkeypatch.delenv(name.lower(), raising=False)
    return fake


@asynccontextmanager
async def desktop(tmp_path, client=("127.0.0.1", 50000), create={"quit_token": QUIT_TOKEN}, **kw):
    """The engine as the desktop app starts it (without a recognizer), and a caller."""
    cfg = Config(**{"asr": "pcm", "token": TOKEN, "openai_api_key": KEY, "packs_dir": str(tmp_path), **kw})
    async with running(create_app(cfg, **create), client) as both:
        yield both


@asynccontextmanager
async def running(app, client=("127.0.0.1", 50000)):
    async def no_recognizer(kind):
        pass
    app.state.core.start_source = no_recognizer
    async with app.router.lifespan_context(app):
        await asyncio.sleep(0.01)                  # the first keepalive
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app, client=client),
                                     base_url="http://engine") as c:
            yield c, app.state.core


# ---------------------------------------------------------------- what is sent
async def test_unloads_the_active_model_with_one_exact_request(tmp_path, ollama):
    async with desktop(tmp_path) as (c, _):
        assert ollama.loaded == {DEFAULT}
        r = await c.post(URL, headers=QUIT)
        assert (r.status_code, r.json()) == (200, {"unloaded": True})
    (request, body, _), = ollama.unloads()
    assert (request.method, str(request.url)) == ("POST", "http://127.0.0.1:11434/api/generate")
    assert body == {"model": DEFAULT, "keep_alive": 0}
    assert "authorization" not in request.headers
    for secret in (TOKEN, QUIT_TOKEN):
        assert secret not in str(request.headers) and secret not in str(request.url)
    assert ollama.requests[-1][0] is request and not ollama.loaded


async def test_repeated_and_simultaneous_calls_send_one_unload(tmp_path, ollama):
    async with desktop(tmp_path) as (c, _):
        both = await asyncio.gather(c.post(URL, headers=QUIT), c.post(URL, headers=QUIT))
        again = await c.post(URL, headers=QUIT)
    assert [r.json() for r in (*both, again)] == [{"unloaded": True}] * 3
    assert ollama.unloaded() == [DEFAULT]


async def test_a_failed_unload_is_not_tried_again(tmp_path, ollama):
    ollama.unload_answer = lambda request: httpx.Response(500)
    async with desktop(tmp_path) as (c, _):
        for _ in range(2):
            r = await c.post(URL, headers=QUIT)
            assert (r.status_code, r.json()) == (503, {"unloaded": False})
    assert ollama.unloaded() == [DEFAULT]


async def test_a_caller_that_leaves_does_not_stop_the_unload(tmp_path, ollama):
    async with desktop(tmp_path) as (c, _):
        real, answer = ollama.serve, asyncio.Event()

        async def slow(transport, request):
            if json.loads(request.content or b"{}").get("keep_alive") == 0:
                ollama.held.set()
                await answer.wait()
            return await real(transport, request)
        ollama.serve = slow
        first = asyncio.create_task(c.post(URL, headers=QUIT))
        await asyncio.wait_for(ollama.held.wait(), 1)
        first.cancel()
        await asyncio.gather(first, return_exceptions=True)
        assert first.cancelled()
        answer.set()
        r = await c.post(URL, headers=QUIT)
        assert (r.status_code, r.json()) == (200, {"unloaded": True})
    assert ollama.unloaded() == [DEFAULT]


async def test_the_caller_cannot_choose_the_model_or_the_address(tmp_path, ollama):
    async with desktop(tmp_path) as (c, _):
        await c.post(URL + "?model=other&url=http://192.0.2.1", headers=QUIT,
                     json={"model": "other", "url": "http://192.0.2.1"})
    (request, body, _), = ollama.unloads()
    assert request.url.host == "127.0.0.1" and body["model"] == DEFAULT


async def test_unloads_the_model_of_a_live_switch(tmp_path, ollama):
    async with desktop(tmp_path) as (c, _):
        assert (await c.post("/api/model", headers=AUTH, json={"model": LARGE})).status_code == 200
        assert ollama.unloaded() == [DEFAULT]      # the switch itself, as before
        await c.post(URL, headers=QUIT)
    assert ollama.unloaded() == [DEFAULT, LARGE] and not ollama.loaded


async def test_a_model_cue_never_got_an_answer_from_is_left_alone(tmp_path, ollama):
    """Cue did not load it, so if it is in memory, another program is using it."""
    real = ollama.serve

    async def down(transport, request):
        if json.loads(request.content or b"{}").get("keep_alive") == 0:
            return await real(transport, request)
        raise httpx.ConnectError("synthetic")
    ollama.serve = down
    async with desktop(tmp_path) as (c, _):
        assert (await c.post(URL, headers=QUIT)).json() == {"unloaded": False}
    assert not ollama.unloads()


# ---------------------------------------------------------------- nothing loads it again
async def test_a_keepalive_under_way_is_cancelled_before_the_unload(tmp_path, ollama):
    ollama.hold = lambda path, body: body.get("keep_alive") == "30m"
    async with desktop(tmp_path) as (c, _):
        await asyncio.wait_for(ollama.held.wait(), 1)
        at_unload, answer = [], ollama.unload_answer
        ollama.unload_answer = lambda request: (at_unload.extend(ollama.cancelled), answer(request))[1]
        assert (await c.post(URL, headers=QUIT)).json() == {"unloaded": True}
    assert at_unload == [("/api/generate", DEFAULT)]
    assert not ollama.loaded


async def test_nothing_reaches_ollama_after_the_unload(tmp_path, ollama):
    async with desktop(tmp_path) as (c, core):
        await c.post(URL, headers=QUIT)
        sent = len(ollama.requests)
        tr, req = core.translator, TranslateRequest(target="zh", new_text="Amen.")
        assert await tr.ping_keep_loaded() is False
        with pytest.raises(RuntimeError):
            await tr.draft(req, "", True)
        with pytest.raises(RuntimeError):
            async for _ in tr.stream(req):
                pass
        with pytest.raises(RuntimeError):
            await tr.warmup()
        assert [b for _, b, _ in ollama.requests[sent:] if b] == []
        assert (await c.post("/api/model", headers=AUTH, json={"model": LARGE})).status_code >= 400
        assert [b for _, b, _ in ollama.requests[sent:] if b] == []     # only the list of models was read
        assert core.cfg.openai_model == DEFAULT
    assert not ollama.loaded


async def test_a_switch_under_way_is_stopped(tmp_path, ollama):
    async with desktop(tmp_path) as (c, core):
        ollama.hold = lambda path, body: body.get("model") == LARGE
        switch = asyncio.create_task(c.post("/api/model", headers=AUTH, json={"model": LARGE}))
        await asyncio.wait_for(ollama.held.wait(), 1)
        assert (await c.post(URL, headers=QUIT)).json() == {"unloaded": True}
        assert (await asyncio.wait_for(switch, 1)).status_code == 502
        assert core.cfg.openai_model == DEFAULT
    assert ollama.unloaded() == [DEFAULT] and not ollama.loaded


async def test_a_switch_that_has_just_loaded_leaves_neither_model_behind(tmp_path, ollama):
    """Its model answered, but the switch does not complete any more."""
    async with desktop(tmp_path) as (c, core):
        ollama.hold = lambda path, body: body.get("model") == LARGE and body.get("raw")
        switch = await switching(c, ollama)
        assert ollama.loaded == {DEFAULT, LARGE}
        assert (await c.post(URL, headers=QUIT)).json() == {"unloaded": True}
        assert (await asyncio.wait_for(switch, 1)).status_code == 502
        assert core.cfg.openai_model == DEFAULT
    assert sorted(ollama.unloaded()) == sorted([DEFAULT, LARGE]) and not ollama.loaded


# ---------------------------------------------------------------- quitting in the middle of a switch
def loading(model):
    """Requests that load `model`: everything that names it except unloading it."""
    return lambda path, body: body.get("model") == model and body.get("keep_alive") != 0


async def switching(c, ollama, model=LARGE):
    """Start a switch and wait until Ollama holds one of its requests."""
    ollama.held.clear()
    task = asyncio.create_task(c.post("/api/model", headers=AUTH, json={"model": model}))
    await asyncio.wait_for(ollama.held.wait(), 1)
    return task


async def test_a_model_that_loads_before_its_first_answer_is_not_left_behind(tmp_path, ollama):
    async with desktop(tmp_path) as (c, core):
        ollama.hold, ollama.loads_first = loading(LARGE), True
        switch = await switching(c, ollama)
        assert ollama.loaded == {DEFAULT, LARGE}
        for _ in range(2):                             # asking again repeats nothing
            r = await c.post(URL, headers=QUIT)
            assert (r.status_code, r.json()) == (200, {"unloaded": True})
        assert (await asyncio.wait_for(switch, 1)).status_code == 502
        assert core.cfg.openai_model == DEFAULT
    assert sorted(ollama.unloaded()) == sorted([DEFAULT, LARGE]) and not ollama.loaded
    looks = [r for r, _, _ in ollama.requests if r.url.path == "/api/ps"]
    assert [(r.method, str(r.url)) for r in looks] == [("GET", "http://127.0.0.1:11434/api/ps")]
    assert "authorization" not in looks[0].headers


async def test_a_model_ready_for_one_of_two_languages_is_not_left_behind(tmp_path, ollama):
    async with desktop(tmp_path, targets=["zh", "es"], profile="flow") as (c, core):
        ollama.hold = lambda path, body: body.get("model") == LARGE and body.get("raw")
        switch = await switching(c, ollama)
        sent = len(ollama.requests)
        assert (await c.post(URL, headers=QUIT)).json() == {"unloaded": True}
        assert (await asyncio.wait_for(switch, 1)).status_code == 502
        assert core.cfg.openai_model == DEFAULT
    assert all(b.get("keep_alive") == 0 for _, b, _ in ollama.requests[sent:])     # Spanish is not begun
    assert sorted(ollama.unloaded()) == sorted([DEFAULT, LARGE]) and not ollama.loaded


async def test_a_model_that_shows_up_just_after_the_first_look_is_found(tmp_path, ollama):
    async with desktop(tmp_path) as (c, _):
        ollama.hold, listed = loading(LARGE), ollama.ps_answer

        def late(request):
            answer = listed(request)
            ollama.loaded.add(LARGE)
            return answer
        ollama.ps_answer = late
        switch = await switching(c, ollama)
        assert (await c.post(URL, headers=QUIT)).json() == {"unloaded": True}
        await asyncio.wait_for(switch, 1)
    assert sorted(ollama.unloaded()) == sorted([DEFAULT, LARGE])


@pytest.mark.parametrize("answer", [
    lambda request: _raise(request),
    lambda request: httpx.Response(500, json={"models": []}),
    lambda request: httpx.Response(200),
    lambda request: httpx.Response(200, text="<html>"),
    lambda request: httpx.Response(200, json=[]),
    lambda request: httpx.Response(200, json={"error": "synthetic"}),
    lambda request: httpx.Response(200, json={"models": None}),
    lambda request: httpx.Response(200, json={"models": [{"size": 1}]}),
    lambda request: httpx.Response(307, headers={"location": "http://192.0.2.1/api/ps"}),
], ids=["no-connection", "status", "empty", "not-json", "list", "error", "no-models", "no-name", "redirect"])
async def test_not_knowing_what_is_in_memory_is_no_success(tmp_path, ollama, answer):
    async with desktop(tmp_path) as (c, _):
        ollama.hold, ollama.ps_answer = loading(LARGE), answer
        switch = await switching(c, ollama)
        r = await c.post(URL, headers=QUIT)
        assert (r.status_code, r.json()) == (503, {"unloaded": False})
        await asyncio.wait_for(switch, 1)
    assert ollama.unloaded() == [DEFAULT]              # the one it does know about
    assert "192.0.2.1" not in {r.url.host for r, _, _ in ollama.requests}      # no redirect followed


async def test_a_look_that_hangs_does_not_hold_up_the_rest(tmp_path, ollama):
    async with desktop(tmp_path) as (c, _):
        ollama.hold = lambda path, body: path == "/api/ps" or loading(LARGE)(path, body)
        switch = await switching(c, ollama)
        t0 = time.monotonic()
        assert (await c.post(URL, headers=QUIT)).json() == {"unloaded": False}
        assert time.monotonic() - t0 < 1.0
        await asyncio.wait_for(switch, 1)
    assert ollama.unloaded() == [DEFAULT] and DEFAULT not in ollama.loaded


async def test_both_are_asked_at_once_within_the_same_second(tmp_path, ollama):
    async with desktop(tmp_path) as (c, _):
        ollama.loads_first = True
        ollama.hold = lambda path, body: body.get("keep_alive") == 0 or loading(LARGE)(path, body)
        switch = await switching(c, ollama)
        t0 = time.monotonic()
        assert (await c.post(URL, headers=QUIT)).json() == {"unloaded": False}
        assert time.monotonic() - t0 < 1.0
        await asyncio.wait_for(switch, 1)
    assert sorted(ollama.unloaded()) == sorted([DEFAULT, LARGE])       # neither waited for the other


@pytest.mark.parametrize("failing, other", [(DEFAULT, LARGE), (LARGE, DEFAULT)])
async def test_one_of_two_is_not_a_success(tmp_path, ollama, failing, other):
    async with desktop(tmp_path) as (c, _):
        ollama.hold, ollama.loads_first, good = loading(LARGE), True, ollama.unload_answer
        ollama.unload_answer = lambda request: (
            httpx.Response(500) if json.loads(request.content)["model"] == failing else good(request))
        switch = await switching(c, ollama)
        for _ in range(2):
            r = await c.post(URL, headers=QUIT)
            assert (r.status_code, r.json()) == (503, {"unloaded": False})
        await asyncio.wait_for(switch, 1)
    assert sorted(ollama.unloaded()) == sorted([DEFAULT, LARGE])       # each once, the good one too
    assert ollama.loaded == {failing}


async def test_a_switch_waiting_its_turn_is_neither_started_nor_unloaded(tmp_path, ollama):
    ollama.installed = ["mine:7b", LARGE, STANDARD]    # the Fast variant would have to be made
    async with desktop(tmp_path, openai_model="mine:7b") as (c, core):
        ollama.loaded.add(DEFAULT)                     # another program's
        ollama.hold, ollama.loads_first = loading(LARGE), True
        first = await switching(c, ollama)
        queued = asyncio.create_task(c.post("/api/model", headers=AUTH, json={"model": DEFAULT}))
        await asyncio.sleep(0.02)
        assert (await c.post(URL, headers=QUIT)).json() == {"unloaded": True}
        for task in (first, queued):
            assert (await asyncio.wait_for(task, 1)).status_code == 502
        assert core.cfg.openai_model == "mine:7b"
    assert sorted(ollama.unloaded()) == sorted(["mine:7b", LARGE]) and ollama.loaded == {DEFAULT}
    assert "/api/create" not in ollama.paths()


async def test_a_switch_that_has_not_begun_to_load_touches_nothing(tmp_path, ollama):
    """It is still asking which models are installed. The one in memory is another program's."""
    ollama.installed = ["mine:7b", STANDARD]
    async with desktop(tmp_path, openai_model="mine:7b") as (c, core):
        ollama.loaded.add(DEFAULT)
        lists = []
        ollama.hold = lambda path, body: path == "/api/tags" and (lists.append(1), len(lists) == 2)[1]
        switch = await switching(c, ollama, DEFAULT)
        assert (await c.post(URL, headers=QUIT)).json() == {"unloaded": True}
        ollama.let_go.set()                            # the list arrives after the cleanup
        assert (await asyncio.wait_for(switch, 1)).status_code == 502
        assert core.cfg.openai_model == "mine:7b"
    assert ollama.unloaded() == ["mine:7b"] and ollama.loaded == {DEFAULT}
    assert not {"/api/create", "/api/pull", "/api/ps"} & set(ollama.paths())


async def test_a_load_that_was_never_sent_touches_nothing(tmp_path, ollama):
    """The app quits when the first request is made but not on its way yet."""
    async with desktop(tmp_path) as (_, core):
        ollama.loaded.add(LARGE)                       # another program's
        switch = asyncio.create_task(core.translator.switch(LARGE))
        async with asyncio.timeout(1):
            while core.translator._loading is None:
                await asyncio.sleep(0)
        assert await core.translator.release(core.keeper) is True      # directly: a request comes a step too late
        with pytest.raises(RuntimeError):
            await switch
    assert not any(loading(LARGE)(r.url.path, b) for r, b, _ in ollama.requests)
    assert ollama.unloaded() == [DEFAULT] and ollama.loaded == {LARGE}


async def test_a_model_used_earlier_is_looked_up_again(tmp_path, ollama):
    """It answered once, but was given back since: that answer says nothing about now."""
    async with desktop(tmp_path) as (c, _):
        for model in (LARGE, DEFAULT):
            assert (await c.post("/api/model", headers=AUTH, json={"model": model})).status_code == 200
        ollama.hold = loading(LARGE)
        switch = await switching(c, ollama)
        before = len(ollama.unloads())
        assert (await c.post(URL, headers=QUIT)).json() == {"unloaded": True}
        await asyncio.wait_for(switch, 1)
    assert ollama.unloaded()[before:] == [DEFAULT] and "/api/ps" in ollama.paths()


async def test_two_names_of_one_loaded_model_are_unloaded_once(tmp_path, ollama):
    async with desktop(tmp_path) as (c, _):
        ollama.hold, ollama.loads_first = loading(STANDARD), True
        switch = await switching(c, ollama, STANDARD)
        assert (await c.post(URL, headers=QUIT)).json() == {"unloaded": True}
        await asyncio.wait_for(switch, 1)
    assert ollama.unloaded() == [DEFAULT]


async def test_a_switch_to_a_cloud_model_is_left_alone(tmp_path, ollama):
    cloud = "some-model:cloud"
    async with desktop(tmp_path, openai_model=cloud) as (c, _):
        assert (await c.post("/api/model", headers=AUTH, json={"model": LARGE})).status_code == 200
        ollama.hold, ollama.loads_first = loading(cloud), True
        switch = await switching(c, ollama, cloud)
        before = len(ollama.unloads())
        assert (await c.post(URL, headers=QUIT)).json() == {"unloaded": True}
        await asyncio.wait_for(switch, 1)
    assert ollama.unloaded()[before:] == [LARGE] and "/api/ps" not in ollama.paths()


async def test_a_switch_on_another_computer_is_left_alone(tmp_path, ollama):
    async with desktop(tmp_path, openai_base_url="http://192.0.2.1:11434/v1") as (c, _):
        ollama.hold, ollama.loads_first = loading(LARGE), True
        switch = await switching(c, ollama)
        before = len(ollama.requests)
        assert (await c.post(URL, headers=QUIT)).json() == {"unloaded": False}
        await asyncio.wait_for(switch, 1)
        assert len(ollama.requests) == before


async def test_a_load_that_will_not_stop_is_no_success(tmp_path, ollama):
    """Its model may still arrive in memory after the unload."""
    async with desktop(tmp_path) as (c, _):
        real, finish = ollama.serve, asyncio.Event()

        async def stubborn(transport, request):
            body = json.loads(request.content or b"{}")
            if loading(LARGE)(request.url.path, body):
                ollama.held.set()
                while not finish.is_set():
                    try:
                        await finish.wait()
                    except asyncio.CancelledError:
                        pass
            return await real(transport, request)
        ollama.serve = stubborn
        switch = await switching(c, ollama)
        t0 = time.monotonic()
        try:
            r = await c.post(URL, headers=QUIT)
        finally:
            finish.set()
        assert time.monotonic() - t0 < 1.0
        assert (r.status_code, r.json()) == (503, {"unloaded": False})
        assert (await asyncio.wait_for(switch, 1)).status_code == 502
    assert ollama.unloaded() == [DEFAULT]


@pytest.mark.parametrize("answered", [True, False])
async def test_the_old_model_being_given_back_is_waited_for_not_asked_again(tmp_path, ollama, answered):
    async with desktop(tmp_path) as (c, core):
        ollama.hold = lambda path, body: body == {"model": DEFAULT, "keep_alive": 0}
        switch = await switching(c, ollama)
        assert core.cfg.openai_model == LARGE          # this switch is already in use
        if answered:
            asyncio.get_running_loop().call_later(0.4, ollama.let_go.set)
        t0 = time.monotonic()
        r = await c.post(URL, headers=QUIT)
        assert time.monotonic() - t0 < 1.0
        assert r.json() == {"unloaded": answered}
        ollama.let_go.set()
        await asyncio.wait_for(switch, 1)
    assert ollama.unloaded() == [DEFAULT, LARGE]


@pytest.mark.parametrize("how", ["stream", "draft"])
async def test_a_translation_under_way_is_cancelled(tmp_path, ollama, how):
    async with desktop(tmp_path) as (c, core):
        ollama.hold = lambda path, body: "keep_alive" not in body
        req = TranslateRequest(target="zh", new_text="Amen.")

        async def translate():
            if how == "draft":
                return await core.translator.draft(req, "", True)
            return [x async for x in core.translator.stream(req)]
        task = asyncio.create_task(translate())
        await asyncio.wait_for(ollama.held.wait(), 1)
        assert (await c.post(URL, headers=QUIT)).json() == {"unloaded": True}
        assert task.done()
        await asyncio.gather(task, return_exceptions=True)
    assert len(ollama.cancelled) == 1 and not ollama.loaded


async def test_cancelling_a_translation_still_works_as_before(tmp_path, ollama):
    """"Clear" cancels the open sentence: the caller must see a cancellation, not an error."""
    async with desktop(tmp_path) as (_, core):
        ollama.hold = lambda path, body: "keep_alive" not in body
        task = asyncio.create_task(core.translator.draft(TranslateRequest(target="zh", new_text="Amen."), "", True))
        await asyncio.wait_for(ollama.held.wait(), 1)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    assert len(ollama.cancelled) == 1


# ---------------------------------------------------------------- failures and time
def _raise(request):
    raise httpx.ConnectError(f"synthetic {KEY}")


@pytest.mark.parametrize("answer", [
    _raise,
    lambda request: httpx.Response(404, json={"error": "model not found"}),
    lambda request: httpx.Response(307, headers={"location": "http://192.0.2.1/api/generate"}),
    # 200 alone does not say that the memory was given back
    lambda request: httpx.Response(200),
    lambda request: httpx.Response(200, text="<html>"),
    lambda request: httpx.Response(200, json=[]),
    lambda request: httpx.Response(200, json={}),
    lambda request: httpx.Response(200, json={"error": "synthetic"}),
    lambda request: httpx.Response(200, json={"error": "synthetic", "done": True, "done_reason": "unload"}),
    lambda request: httpx.Response(200, json={"done": False, "done_reason": "unload"}),
    lambda request: httpx.Response(200, json={"done": "true", "done_reason": "unload"}),
    lambda request: httpx.Response(200, json={"done": True, "done_reason": "load"}),
    lambda request: httpx.Response(200, json={"done": True}),
], ids=["no-connection", "missing-model", "redirect", "empty", "not-json", "list", "no-fields", "error",
        "error-and-done", "not-done", "done-as-text", "loaded-instead", "no-reason"])
async def test_a_failed_unload_is_reported_quietly(tmp_path, ollama, answer, capfd, caplog):
    ollama.unload_answer = answer
    async with desktop(tmp_path) as (c, _):
        before = len(ollama.requests)
        with caplog.at_level("DEBUG"):
            r = await c.post(URL, headers=QUIT)
        assert (r.status_code, r.json()) == (503, {"unloaded": False})
        assert len(ollama.requests) == before + 1          # no retry, redirect not followed, no pull
    logged = "".join(capfd.readouterr()) + caplog.text
    assert TOKEN not in logged and QUIT_TOKEN not in logged and KEY not in logged


async def test_answers_within_a_second_when_ollama_hangs(tmp_path, ollama):
    async with desktop(tmp_path) as (c, _):
        ollama.hold = lambda path, body: body.get("keep_alive") == 0
        t0 = time.monotonic()
        r = await c.post(URL, headers=QUIT)
        assert time.monotonic() - t0 < 1.0
        assert (r.status_code, r.json()) == (503, {"unloaded": False})
    assert ollama.cancelled == [("/api/generate", DEFAULT)]


async def test_a_keepalive_that_will_not_stop_does_not_use_up_the_time(tmp_path, ollama):
    async with desktop(tmp_path) as (c, core):
        core.keeper.cancel()
        finish = asyncio.Event()

        async def stubborn():
            while not finish.is_set():
                try:
                    await finish.wait()
                except asyncio.CancelledError:
                    pass
        core.keeper = asyncio.create_task(stubborn())
        await asyncio.sleep(0)
        t0 = time.monotonic()
        try:
            r = await c.post(URL, headers=QUIT)
        finally:
            finish.set()
        assert time.monotonic() - t0 < 1.0
        assert r.json() == {"unloaded": True}


# ---------------------------------------------------------------- where it may go
@pytest.mark.parametrize("url", [
    "http://192.0.2.1:11434/v1", "https://api.example.com/v1", "http://localhost.example.com:11434/v1",
    "http://127.0.0.1.example.com/v1", "http://0.0.0.0:11434/v1", "http://user:pw@127.0.0.1:11434/v1",
    "http://127.0.0.1@192.0.2.1/v1", "https://127.0.0.1:11434/v1", "http://127.0.0.1:11434/elsewhere/v1",
    "http://127.0.0.1:11434/v1?to=x",
])
async def test_other_addresses_are_never_contacted(tmp_path, ollama, url):
    async with desktop(tmp_path, openai_base_url=url) as (c, _):
        before = len(ollama.requests)
        assert (await c.post(URL, headers=QUIT)).json() == {"unloaded": False}
        assert len(ollama.requests) == before


@pytest.mark.parametrize("url, sent", [
    ("http://127.0.0.1:12345/v1/", "http://127.0.0.1:12345/api/generate"),
    ("http://[::1]:11434/v1", "http://[::1]:11434/api/generate"),
    ("http://LOCALHOST:11434", "http://127.0.0.1:11434/api/generate"),
])
async def test_loopback_addresses_are_used(tmp_path, ollama, url, sent):
    async with desktop(tmp_path, openai_base_url=url) as (c, _):
        assert (await c.post(URL, headers=QUIT)).json() == {"unloaded": True}
    assert [str(r.url) for r, _, _ in ollama.unloads()] == [sent]


@pytest.mark.parametrize("model", ["gpt-oss:120b-cloud", "some-model:cloud"])
async def test_ollamas_cloud_models_are_left_alone(tmp_path, ollama, model):
    """The local Ollama passes requests for these on to its cloud."""
    async with desktop(tmp_path, openai_model=model) as (c, _):
        assert (await c.post(URL, headers=QUIT)).json() == {"unloaded": False}
    assert not ollama.unloads()


async def test_proxy_settings_are_ignored(tmp_path, ollama, monkeypatch):
    monkeypatch.setenv("HTTP_PROXY", "http://192.0.2.1:3128")
    monkeypatch.setenv("ALL_PROXY", "http://192.0.2.1:3128")
    async with desktop(tmp_path) as (c, _):
        await c.post(URL, headers=QUIT)
    (_, _, transport), = ollama.unloads()
    assert "Proxy" not in type(transport._pool).__name__
    # the check can tell: a client that reads the settings does go through the proxy
    async with httpx.AsyncClient() as other:
        await other.post("http://192.0.2.9/", json={"model": "x"})
    assert "Proxy" in type(ollama.requests[-1][2]._pool).__name__


# ---------------------------------------------------------------- who may ask
@pytest.mark.parametrize("kw, client, path, headers", [
    # the launch token is missing, wrong or in the wrong place; the quit token is right
    ({}, "127.0.0.1", URL, {"X-Cue-Quit-Token": QUIT_TOKEN}),
    ({}, "127.0.0.1", URL, {**QUIT, "X-Cue-Token": "wrong"}),
    ({}, "127.0.0.1", f"{URL}?token={TOKEN}", {"X-Cue-Quit-Token": QUIT_TOKEN}),
    ({"token": ""}, "127.0.0.1", URL, {"X-Cue-Quit-Token": QUIT_TOKEN}),
    ({"token": ""}, "127.0.0.1", URL, {**QUIT, "X-Cue-Token": ""}),
    ({"token": ""}, "127.0.0.1", URL, QUIT),
    # the launch token is right; the quit token is not
    ({}, "127.0.0.1", URL, AUTH),
    ({}, "127.0.0.1", URL, {**AUTH, "X-Cue-Quit-Token": ""}),
    ({}, "127.0.0.1", URL, {**AUTH, "X-Cue-Quit-Token": "wrong"}),
    ({}, "127.0.0.1", URL, {**AUTH, "X-Cue-Quit-Token": b"\xe9"}),
    ({}, "127.0.0.1", URL, {**AUTH, "X-Cue-Quit-Token": TOKEN}),
    ({}, "127.0.0.1", f"{URL}?quit_token={QUIT_TOKEN}&x-cue-quit-token={QUIT_TOKEN}", AUTH),
    ({"admin_token": ADMIN}, "127.0.0.1", URL, {**AUTH, "X-Admin-Token": ADMIN}),
    ({"admin_token": ADMIN}, "127.0.0.1", URL, {**AUTH, "X-Cue-Quit-Token": ADMIN}),
    # both are right, but this is not the desktop app's engine, or not this computer
    ({}, "192.0.2.7", URL, QUIT),
    ({"admin_token": ADMIN}, "192.0.2.7", URL, {**QUIT, "X-Admin-Token": ADMIN}),
    ({"asr": "sherpa"}, "127.0.0.1", URL, QUIT),
    ({"asr": "none"}, "127.0.0.1", URL, QUIT),
], ids=["no-token", "wrong-token", "token-in-url", "none-configured", "none-configured-empty",
        "none-configured-given", "no-quit-token", "empty-quit-token", "wrong-quit-token",
        "non-ascii-quit-token", "launch-token-twice", "quit-token-in-url", "admin-instead",
        "admin-as-quit-token", "other-device", "admin-on-other-device", "command-line-server",
        "no-audio-server"])
async def test_refused_callers_change_nothing(tmp_path, ollama, kw, client, path, headers):
    async with desktop(tmp_path, client=(client, 50000), **kw) as (c, core):
        before = len(ollama.requests)
        assert (await c.post(path, headers=headers)).status_code == 403
        assert len(ollama.requests) == before and not core.keeper.done()
        assert await core.translator.ping_keep_loaded()             # still at work
    assert not ollama.unloads()


@pytest.mark.parametrize("create", [{}, {"quit_token": None}, {"quit_token": ""}],
                         ids=["left-out", "none", "empty"])
@pytest.mark.parametrize("admin_token", ["", ADMIN], ids=["no-admin", "admin"])
async def test_without_a_quit_token_at_launch_nobody_may_ask(tmp_path, ollama, create, admin_token):
    async with desktop(tmp_path, create=create, admin_token=admin_token) as (c, core):
        for given in ({}, {"X-Cue-Quit-Token": ""}, {"X-Cue-Quit-Token": "None"}, {"X-Cue-Quit-Token": QUIT_TOKEN}):
            r = await c.post(URL, headers={**AUTH, "X-Admin-Token": admin_token, **given})
            assert r.status_code == 403
        assert not core.keeper.done() and await core.translator.ping_keep_loaded()
    assert not ollama.unloads()


async def test_the_quit_token_is_enough_with_an_admin_token_set_but_opens_nothing_else(tmp_path, ollama):
    async with desktop(tmp_path, admin_token=ADMIN) as (c, _):
        for method, path in [("POST", "/api/clear"), ("POST", "/api/source/stop"), ("POST", "/api/profile"),
                             ("POST", "/api/model"), ("PUT", "/api/context/session"),
                             ("GET", "/api/review/sources")]:
            body = {"json": {}} if method != "GET" else {}
            assert (await c.request(method, path, headers=QUIT, **body)).status_code == 403, path
        assert (await c.post("/api/clear", headers={**AUTH, "X-Admin-Token": ADMIN})).status_code == 200
        r = await c.post(URL, headers=QUIT)
        assert (r.status_code, r.json()) == (200, {"unloaded": True})


async def test_the_quit_token_does_not_replace_the_launch_token(tmp_path, ollama):
    async with desktop(tmp_path) as (c, _):
        for headers in ({"X-Cue-Quit-Token": QUIT_TOKEN}, {"X-Cue-Token": QUIT_TOKEN}):
            assert (await c.get("/api/state", headers=headers)).status_code == 403


async def test_web_pages_may_not_send_the_quit_token(tmp_path, ollama):
    """Only the shell itself (Rust) asks: no page, not even the app's own windows."""
    async with desktop(tmp_path) as (c, _):
        ask = {"Origin": "tauri://localhost", "Access-Control-Request-Method": "POST"}
        r = await c.options(URL, headers={**ask, "Access-Control-Request-Headers": "x-cue-token"})
        assert r.status_code == 200
        r = await c.options(URL, headers={**ask, "Access-Control-Request-Headers": "x-cue-token,x-cue-quit-token"})
        assert r.status_code == 400


# ---------------------------------------------------------------- how the engine gets the quit token
LAUNCH = ["--asr", "pcm", "--watch-parent", "--token-stdin", "--quit-token-stdin", "--host", "127.0.0.1", "--port", "0"]


def launch(monkeypatch, tmp_path, args, stdin: bytes):
    """Run main() up to where it would serve: no socket, no web server, no exit with the parent."""
    seen = SimpleNamespace(app=None, bound=False, watched=None)
    conf = tmp_path / "config.toml"
    conf.write_text(f"packs_dir = '{tmp_path.as_posix()}'\nadmin_token = '{ADMIN}'\n", encoding="utf-8")

    def bind(host, port):
        seen.bound = True
        return SimpleNamespace(getsockname=lambda: (host, 50999))

    class Uvicorn:
        def __init__(self, config):
            seen.app = config.app

        def run(self, sockets):
            pass
    monkeypatch.setattr("sys.argv", ["cue.server", "--config", str(conf), *args])
    monkeypatch.setattr("sys.stdin", SimpleNamespace(buffer=io.BytesIO(stdin)))
    monkeypatch.setattr(server, "bind_socket", bind)
    monkeypatch.setattr(server, "watch_parent", lambda stream, on_eof: setattr(seen, "watched", stream.read()))
    monkeypatch.setattr("uvicorn.Server", Uvicorn)
    try:
        server.main()
        seen.exit = None
    except SystemExit as e:
        seen.exit = str(e.code)
    return seen


async def test_launched_like_the_shell_takes_both_tokens_from_stdin(monkeypatch, tmp_path, ollama, capfd, caplog):
    with caplog.at_level("DEBUG"):
        seen = launch(monkeypatch, tmp_path, LAUNCH, f"{TOKEN}\n{QUIT_TOKEN}\n".encode())
        assert seen.exit is None and seen.watched == b""       # both lines read before the watch starts
        async with running(seen.app) as (c, _):
            assert (await c.post(URL, headers=AUTH)).status_code == 403
            swapped = {"X-Cue-Token": QUIT_TOKEN, "X-Cue-Quit-Token": TOKEN}
            assert (await c.post(URL, headers=swapped)).status_code == 403
            for path in ("/", "/context", "/api/state", "/openapi.json"):
                assert QUIT_TOKEN not in (await c.get(path, headers=AUTH)).text
            r = await c.post(URL, headers=QUIT)
            assert (r.status_code, r.json()) == (200, {"unloaded": True})
            assert QUIT_TOKEN not in str(r.headers)
    logged = "".join(capfd.readouterr()) + caplog.text
    assert "CUE_ENGINE_READY" in logged                        # the check does see the output
    assert TOKEN not in logged and QUIT_TOKEN not in logged


async def test_an_older_shell_still_launches_but_cannot_ask(monkeypatch, tmp_path, ollama):
    args = [a for a in LAUNCH if a != "--quit-token-stdin"]
    seen = launch(monkeypatch, tmp_path, args, f"{TOKEN}\nmore".encode())
    assert seen.exit is None and seen.watched == b"more"       # no second line is taken
    async with running(seen.app) as (c, _):
        assert (await c.get("/api/state", headers=AUTH)).status_code == 200
        assert (await c.post(URL, headers=QUIT)).status_code == 403


def swap(old, new):
    return [new if a == old else a for a in LAUNCH]


BOTH = f"{TOKEN}\n{QUIT_TOKEN}\n"


@pytest.mark.parametrize("args, stdin", [
    ([a for a in LAUNCH if a != "--token-stdin"], BOTH),
    ([a for a in LAUNCH if a != "--token-stdin"] + ["--token", TOKEN], BOTH),
    ([a for a in LAUNCH if a != "--watch-parent"], BOTH),
    (swap("pcm", "none"), BOTH),
    (swap("pcm", "sherpa"), BOTH),
    (swap("127.0.0.1", "0.0.0.0"), BOTH),
    (swap("127.0.0.1", "192.0.2.7"), BOTH),
    (swap("127.0.0.1", "engine.example.com"), BOTH),
    (swap("127.0.0.1", ""), BOTH),
    (LAUNCH, f"{TOKEN}\n"),
    (LAUNCH, f"{TOKEN}\n\n"),
    (LAUNCH, f"{TOKEN}\n{TOKEN}\n"),
], ids=["no-token-stdin", "token-in-argv", "no-watch-parent", "no-audio", "microphone", "all-interfaces",
        "lan-address", "host-name", "empty-host", "no-second-line", "empty-second-line", "same-token-twice"])
def test_a_quit_token_is_refused_at_any_other_launch(monkeypatch, tmp_path, args, stdin, capfd):
    seen = launch(monkeypatch, tmp_path, args, stdin.encode())
    assert seen.exit and "--quit-token-stdin" in seen.exit
    assert not seen.bound and seen.app is None
    said = seen.exit + "".join(capfd.readouterr())
    assert TOKEN not in said and QUIT_TOKEN not in said


async def test_only_post(tmp_path, ollama):
    async with desktop(tmp_path) as (c, _):
        assert (await c.get(URL, headers=QUIT)).status_code == 405
    assert not ollama.unloads()


async def test_a_translator_without_ollama_has_nothing_to_unload(tmp_path, ollama):
    async with desktop(tmp_path, translator="mock") as (c, _):
        r = await c.post(URL, headers=QUIT)
        assert (r.status_code, r.json()) == (503, {"unloaded": False})
    assert not ollama.requests


async def test_ending_a_meeting_and_a_normal_shutdown_keep_the_model(tmp_path, ollama):
    async with desktop(tmp_path) as (c, core):
        assert (await c.post("/api/source/stop", headers=AUTH)).status_code == 200
        assert (await c.post("/api/clear", headers=AUTH)).status_code == 200
        assert not core.keeper.done()
    assert not ollama.unloads() and ollama.loaded == {DEFAULT}
