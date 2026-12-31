"""The "flow" pace: the whole sentence is translated again at every update, always starting with the Chinese already
shown, and only what several updates in a row agree on is shown. Shown text never changes."""
import asyncio

import pytest

from bench.runner import clean_context
from cue.asr.sources import ASREvent
from cue.config import Config
from cue.flow import Agreement, FlowWords, flow_message, flow_system, raw_prompt
from cue.pipeline import Hub, Pipeline
from cue.segmenter import Segmenter


# ---------------- what may be shown
def test_shown_only_when_three_updates_agree():
    a = Agreement()
    assert a.update("他們談論的是那個", False, False) == ""
    assert a.update("他們談到那天晚上", False, False) == ""
    assert a.update("他們談到那天晚上，有", False, False) == "他們談"
    assert a.update("他們談到那天晚上，有十一", False, False) == "他們談到那天晚上"


def test_the_faster_flow_needs_only_two():
    a = Agreement(2)
    assert a.update("他們談到那天", False, False) == ""
    assert a.update("他們談到那天晚上", False, False) == "他們談到那天"


async def test_the_pace_decides_how_many_must_agree():
    for pace, n in (("flow", 3), ("flow-fast", 2)):
        with clean_context(None) as ctx:
            pipe, hub, q, tr = _setup(ctx)
            pipe.set_profile(pace)
            for e in _grow("one two three four five six", final=False):
                pipe.on_asr(e)
                await pipe.drain()
                if hub.snapshot()["segments"]:
                    break
        assert len(tr.calls) == n


def test_an_open_sentence_is_never_ended():
    a = Agreement()
    for _ in range(3):
        a.update("我們感謝主。", False, False)
    assert a.shown == "我們感謝主"
    assert a.update("我們感謝主，因為", False, False) == "我們感謝主"
    assert a.update("我們感謝主，因為祂是信實的。", True, False) == "我們感謝主，因為祂是信實的。"


def test_a_pause_shows_everything_said_so_far():
    a = Agreement()
    assert a.update("但是在裡面，", False, True) == "但是在裡面"
    assert a.update("但是在裡面...", False, True) == "但是在裡面"


def test_numbers_and_latin_words_are_not_cut():
    a = Agreement()
    for d in ("他在 iPhone 上", "他在 iPhone", "他在 iPad 上"):
        a.update(d, False, False)
    assert a.shown == "他在 "[:len(a.shown)] and "iP" not in a.shown
    b = Agreement()
    for d in ("有15個", "有15", "有12個"):
        b.update(d, False, False)
    assert b.shown == "有"


# ---------------- which words belong to the sentence
def test_words_run_on_across_utterances_and_split_at_sentence_ends():
    w = FlowWords()
    w.feed("We were getting ready", False)
    assert w.next() == ("We were getting ready", False)
    w.feed("We were getting ready", True)                  # the recognizer's 30 s limit, mid-sentence
    w.feed("for the meeting. And then", False)
    assert w.next() == ("We were getting ready for the meeting.", True)
    w.close()
    assert w.next() == ("And then", False)


def test_abbreviations_do_not_end_a_sentence():
    w = FlowWords()
    w.feed("I met Mr. Chen today", False)
    assert w.next() == ("I met Mr. Chen today", False)


def test_a_sentence_without_an_end_is_split_at_a_comma():
    w = FlowWords()
    w.feed(" ".join(["word"] * 30) + ", " + " ".join(["more"] * 20), False)
    text, closed = w.next()
    assert closed and text.endswith("word,") and len(text.split()) == 30


def test_a_long_sentence_is_not_split_before_words_already_translated():
    w = FlowWords()
    w.feed(" ".join(["word"] * 40) + ", which meant that he had", False)
    assert w.next(done=45) == (" ".join(["word"] * 40) + ", which meant that he had", False)
    w.feed(" ".join(["word"] * 40) + ", which meant that he had to go, and so", False)
    text, closed = w.next(done=45)
    assert closed and text.endswith("to go,")
    w.close(len(text.split()))
    assert w.next() == ("and so", False)


# ---------------- in the pipeline
class Scripted:
    """Translates word by word, but the newest word is always wrong until another follows it."""
    name = "scripted"

    def __init__(self):
        self.calls = []

    def can_flow(self):
        return True

    async def draft(self, req, shown, closed):
        self.calls.append((req.new_text, shown, closed, list(req.recent)))
        await asyncio.sleep(0)
        words = [w.strip(".,").lower() for w in req.new_text.split()]
        full = "".join(f"[{w}]" for w in (words if closed else words[:-1])) + ("。" if closed else "[?]")
        assert full.startswith(shown), (full, shown)
        return full[len(shown):]

    async def stream(self, req):
        yield "<" + req.new_text + ">"

    async def warmup(self): ...


async def _play(pipe, events, gap=0.0):
    async def src():
        for e in events:
            yield e
            await asyncio.sleep(gap)
            await pipe.drain()
    await pipe.run(src())
    await pipe.drain()


def _grow(text, final=True):
    w = text.split()
    ev = [ASREvent(" ".join(w[:i])) for i in range(1, len(w) + 1)]
    return ev + ([ASREvent(text, final=True)] if final else [])


def _setup(ctx):
    hub = Hub()
    q = hub.subscribe(maxsize=0)
    tr = Scripted()
    cfg = Config(targets=["zh"], profile="flow")
    return Pipeline(cfg, ctx, tr, hub), hub, q, tr


def _events(q):
    out = []
    while not q.empty():
        out.append(q.get_nowait())
    return out


async def test_one_growing_line_per_sentence_that_never_changes():
    with clean_context(None) as ctx:
        pipe, hub, q, tr = _setup(ctx)
        await _play(pipe, _grow("He was waiting for me to open. That call helped me a lot."))
    ev = _events(q)
    assert [e["type"] for e in ev].count("segment") == 2
    for i in {e["id"] for e in ev if e["type"] == "segment"}:
        texts = [e["text"] for e in ev if e["type"] == "delta" and e["id"] == i]
        assert len(texts) >= 2
        for a, b in zip(texts, texts[1:]):
            assert b.startswith(a)
    snap = hub.snapshot()["segments"]
    assert [s["src"] for s in snap] == ["He was waiting for me to open.", "That call helped me a lot."]
    assert snap[0]["out"]["zh"] | {"hans": 0} == {
        "text": "[he][was][waiting][for][me][to][open]。", "hans": 0, "done": True}
    # the second sentence saw the first one, finished
    assert tr.calls[-1][3][-1] == ("He was waiting for me to open.", snap[0]["out"]["zh"]["text"])


async def test_flow_spoken_filler_emits_one_scripture_event():
    with clean_context(None) as ctx:
        pipe, hub, q, _ = _setup(ctx)
        await _play(pipe, _grow("Let's look at Romans like ten eight or something and then continue."))
    assert [e["ref"] for e in _events(q) if e["type"] == "scripture"] == ["Romans 10:8"]


async def test_flow_returns_to_a_previous_verse_without_repeating_adjacent_mentions():
    with clean_context(None) as ctx:
        pipe, hub, q, _ = _setup(ctx)
        await _play(pipe, _grow("Read Romans 10:8, Romans 10:8, then John 3:16 and back to Romans 10:8."))
    assert [e["ref"] for e in _events(q) if e["type"] == "scripture"] == [
        "Romans 10:8", "John 3:16", "Romans 10:8"]


def test_suppressed_echo_does_not_extend_citation_cooldown():
    with clean_context(None) as ctx:
        pipe, hub, q, _ = _setup(ctx)
        pipe.clock = iter([0, 20, 31]).__next__
        for sid in (1, 2, 3):
            pipe._find_refs("Romans 10:8.", sid)
    assert [e["id"] for e in _events(q) if e["type"] == "scripture"] == [1, 3]
    assert hub.snapshot()["scripture"]["id"] == 3


async def test_flow_still_finds_scripture_once():
    with clean_context(None) as ctx:
        pipe, hub, q, _ = _setup(ctx)
        await _play(pipe, _grow("We can read this in Romans chapter 8 verse 2 this morning."))
    refs = [e["ref"] for e in _events(q) if e["type"] == "scripture"]
    assert refs == ["Romans 8:2"]


async def test_updates_during_a_translation_are_merged():
    with clean_context(None) as ctx:
        pipe, hub, q, tr = _setup(ctx)
        gate = asyncio.Event()
        inner = tr.draft

        async def slow(*a):
            await gate.wait()
            return await inner(*a)
        tr.draft = slow
        for e in _grow("one two three four five six", final=False):
            pipe.on_asr(e)
            await asyncio.sleep(0)
        gate.set()
        await pipe.drain()
    assert len(tr.calls) == 2 and tr.calls[-1][0] == "one two three four five six"


async def test_a_failed_translation_does_not_stop_the_next_sentence():
    with clean_context(None) as ctx:
        pipe, hub, q, tr = _setup(ctx)
        inner = tr.draft

        async def bad(req, shown, closed):
            if req.new_text.startswith("First"):
                raise RuntimeError("no")
            return await inner(req, shown, closed)
        tr.draft = bad
        await _play(pipe, _grow("First one fails. Second one works."))
    snap = hub.snapshot()["segments"]
    assert snap[0]["out"]["zh"]["error"] and snap[1]["out"]["zh"]["text"] == "[second][one][works]。"


async def test_switching_pace_in_the_middle_keeps_every_word_once():
    with clean_context(None) as ctx:
        pipe, hub, q, tr = _setup(ctx)
        ev = _grow("We were driving home and nobody said a word. Then my son laughed at us all.")
        for e in ev[:4]:
            pipe.on_asr(e)
            await pipe.drain()
        pipe.set_profile("natural")
        for e in ev[4:10]:
            pipe.on_asr(e)
            await pipe.drain()
        pipe.set_profile("flow")
        for e in ev[10:]:
            pipe.on_asr(e)
            await pipe.drain()
    src = " ".join(s["src"] for s in hub.snapshot()["segments"])
    assert src == "We were driving home and nobody said a word. Then my son laughed at us all."


async def test_without_a_model_that_can_continue_flow_falls_back_to_natural():
    with clean_context(None) as ctx:
        pipe, hub, q, tr = _setup(ctx)
        tr.can_flow = lambda: False
        await _play(pipe, _grow("He was waiting for me to open."))
    assert "<" in hub.snapshot()["segments"][0]["out"]["zh"]["text"]


# ---------------- the request
def test_prompt_is_cacheable_and_forces_the_shown_text():
    with clean_context(None) as ctx:
        s = flow_system("zh", ctx)
        assert "<new_text>" not in s and "召會" in s and "6. Use Taiwan" in s
    p = raw_prompt("gemma4:e4b", s, "U", "已經")
    assert p.startswith("<|turn>system\n" + s) and p.endswith("<|turn>model\n已經")
    assert "<|channel>" not in p
    assert raw_prompt("gemma4:26b", s, "U", "已經").endswith("<|channel>thought\n<channel|>已經")


def test_message_says_when_the_sentence_is_unfinished():
    from cue.translate.prompts import TranslateRequest
    r = TranslateRequest(target="zh", new_text="They talk about", recent=[("A.", "甲。")])
    assert "<sentence unfinished>\nThey talk about\n</sentence>" in flow_message(r, False)
    assert "<sentence>\nThey talk about\n</sentence>" in flow_message(r, True)


async def test_a_pause_shows_the_rest_even_right_after_a_natural_cut():
    now = [0.0]
    with clean_context(None) as ctx:
        hub, tr = Hub(), Scripted()
        pipe = Pipeline(Config(targets=["zh"], profile="flow"), ctx, tr, hub, clock=lambda: now[0])
        for e in _grow("When we came into the meeting hall that evening,", final=False):
            now[0] += 0.4
            pipe.on_asr(e)
            await pipe.drain()
        pipe.seg.finish_words()                                    # as after a cut at the last word heard
        before = hub.snapshot()["segments"][0]["out"]["zh"]["text"]
        now[0] += 0.8
        pipe.tick()
        await pipe.drain()
        calls = len(tr.calls)
        pipe.tick()                                                # once per pause
        await pipe.drain()
    after = hub.snapshot()["segments"][0]["out"]["zh"]["text"]
    assert len(after) > len(before) and after.startswith(before) and len(tr.calls) == calls


def _server(answers):
    """An OpenAICompatTranslator whose /api/generate gives these answers, one after another."""
    import httpx
    from cue.translate.backends import OpenAICompatTranslator

    def handle(request):
        code, body = answers.pop(0)
        return httpx.Response(code, json=body)
    ctx = clean_context(None).__enter__()
    tr = OpenAICompatTranslator(Config(profile="flow"), ctx)
    tr.client = httpx.AsyncClient(transport=httpx.MockTransport(handle))
    return tr


async def test_only_a_server_without_plain_completions_turns_flow_off():
    from cue.translate.prompts import TranslateRequest
    r = TranslateRequest(target="zh", new_text="They talk about")
    tr = _server([(500, {"error": "busy"}), (404, {"error": "model 'x' not found"}), (200, {"response": "他們"}),
                  (404, {"detail": "Not Found"})])
    for on, works in ((True, False), (True, False), (True, True), (False, False)):
        try:
            assert await tr.draft(r, "", False) == "他們" and works
        except Exception:
            assert not works
        assert tr.can_flow() is on


def test_flowing_is_the_default_pace_everywhere():
    """The engine, the example config and the app's main window must agree (the shell's own test is in settings.rs)."""
    import re
    import tomllib
    from pathlib import Path

    root = Path(__file__).parents[1]
    assert Config().profile == "flow"
    assert Segmenter().profile.name == "flow"
    assert tomllib.loads((root / "config.example.toml").read_text(encoding="utf-8"))["profile"] == "flow"
    main_js = (root / "app/ui/main.js").read_text(encoding="utf-8")
    defaults = re.search(r'const DEFAULTS\s*=\s*\{([^}]*)\}', main_js)
    assert defaults and re.findall(r'\bprofile\s*:\s*"([^"]+)"', defaults[1]) == ['flow']
    assert re.search(r'const S\s*=\s*\{\s*\.\.\.DEFAULTS\s*\}', main_js)
