"""The translation testbench (bench/): timing of the simulated speech, clean context, reports."""
import asyncio
import json
import random
import time

import pytest

from bench import checks, messages, report, runner, sheet, speech
from cue.config import ROOT


def msg(tmp_path, text, name="m", **files):
    d = tmp_path / name
    d.mkdir()
    (d / "en.txt").write_text(text, encoding="utf-8")
    for k, v in files.items():
        (d / k.replace("_", ".")).write_text(v, encoding="utf-8")
    return messages.load(d)


class Fake:
    """Answers with one Chinese character per English word, after `delay` seconds."""

    name = "fake"

    def __init__(self, delay=0.0, fail_on=""):
        self.delay, self.fail_on = delay, fail_on

    async def warmup(self):
        pass

    async def stream(self, req):
        # A coarse event-loop timer can wake early. Honor the delay on
        # the same high-resolution clock used by the benchmark.
        deadline = time.perf_counter() + self.delay
        await asyncio.sleep(self.delay)
        while (remaining := deadline - time.perf_counter()) > 0:
            await asyncio.sleep(remaining)
        if self.fail_on and self.fail_on in req.new_text:
            raise TimeoutError
        for _ in req.new_text.split():
            yield "字"
            await asyncio.sleep(0)


# ---------------------------------------------------------------- messages
def test_message_pauses_and_comments(tmp_path):
    m = msg(tmp_path, "# a note\nGood morning. [pause 0.8] Let us pray.\n\nAmen, saints.")
    assert [(w.text, w.pause_after) for w in m.words] == [
        ("Good", 0), ("morning.", .8), ("Let", 0), ("us", 0), ("pray.", speech.PARAGRAPH_S),
        ("Amen,", 0), ("saints.", 0)]


def test_a_quoted_verse_is_flagged_and_stops_the_run(tmp_path):
    text = 'Romans 8:2 says, "one two three four five six seven eight nine ten." Amen.'
    m = msg(tmp_path, text)
    assert len(m.quotes) == 1
    with pytest.raises(SystemExit, match="verse"):
        messages.refuse_quotes([m])
    ok = msg(tmp_path, text, "n", message_toml="quotes_checked = true")
    messages.refuse_quotes([ok])
    assert not msg(tmp_path, 'He told me, "Come as you are." I went home.', "o").quotes


# ---------------------------------------------------------------- simulated speech
def test_words_arrive_in_bursts_after_they_are_spoken(tmp_path):
    m = msg(tmp_path, "one two three four five six seven eight")
    tl = speech.timeline(m.words, wpm=150)
    assert tl.spoken[:3] == pytest.approx([.4, .8, 1.2])
    for t, ev in tl.events[:-1]:
        assert tl.spoken[len(ev.text.split()) - 1] <= t + 1e-9
        assert (t / speech.UPDATE_S) == pytest.approx(round(t / speech.UPDATE_S))
    assert tl.events[-1][1].final and tl.events[-1][1].text.split() == [w.text for w in m.words]


def test_a_long_pause_ends_the_utterance_and_so_do_30_seconds(tmp_path):
    m = msg(tmp_path, "Amen, saints.\n\nLet us pray.")
    finals = [e.text for _, e in speech.timeline(m.words, 150).events if e.final]
    assert finals == ["Amen, saints.", "Let us pray."]
    m = msg(tmp_path, " ".join(f"w{i}" for i in range(200)), "long")
    finals = [e.text for _, e in speech.timeline(m.words, 150).events if e.final]
    assert len(finals) == 3 and " ".join(finals).split() == [w.text for w in m.words]


def test_too_slow_speech_is_refused(tmp_path):
    with pytest.raises(ValueError):          # fewer than one word per update makes false pauses
        speech.timeline(msg(tmp_path, "a b c").words, wpm=90)


async def test_fake_waits_out_an_early_timer(monkeypatch):
    from types import SimpleNamespace

    now = 0.0

    async def early_once(delay):
        nonlocal now
        now += min(delay, 0.048) if now == 0 else delay

    monkeypatch.setattr(time, 'perf_counter', lambda: now)
    monkeypatch.setattr(asyncio, 'sleep', early_once)
    stream = Fake(0.05).stream(SimpleNamespace(new_text='one'))
    assert await anext(stream) == '字'
    assert now >= 0.05
    await stream.aclose()


# ---------------------------------------------------------------- running
TEXT = "So saints, what I really want us [pause 0.9] to see this morning is the church life. Amen."


async def test_live_and_quick_cut_the_text_the_same_way(tmp_path):
    m = msg(tmp_path, TEXT)
    quick = await runner.run_message(m, runner.Setup("balanced"), Fake(0.05), live=False)
    live = await runner.run_message(m, runner.Setup("balanced"), Fake(0.05), live=True)
    slow = await runner.run_message(m, runner.Setup("balanced"), Fake(0.8), live=False)
    src = [p["en"] for p in quick["phrases"]]
    assert src == [p["en"] for p in live["phrases"]] == [p["en"] for p in slow["phrases"]]
    assert "So saints, what I really want us" == " ".join(src[:2])    # the pause flushed it
    assert " ".join(src).split() == [w.text for w in m.words]
    p = live["phrases"][0]
    assert 0 < p["wait_s"] < 3 and p["total_s"] >= 0.05 and p["behind_s"] > p["wait_s"]


async def test_sentence_baseline_gets_whole_sentences(tmp_path):
    m = msg(tmp_path, "If you take a coal out of the fire and put it by itself, it goes out. Amen, saints.")
    r = await runner.run_message(m, runner.Setup("sentence"), Fake(), live=False)
    assert [p["en"] for p in r["phrases"]] == [
        "If you take a coal out of the fire and put it by itself, it goes out.", "Amen, saints."]


async def test_failures_are_counted_not_timed(tmp_path):
    m = msg(tmp_path, "The first sentence is fine. The second one is broken. The third is fine.")
    r = await runner.run_message(m, runner.Setup("sentence"), Fake(fail_on="broken"), live=False)
    assert [bool(p["error"]) for p in r["phrases"]] == [False, True, False]
    assert report.speed([r])["failed"] == 1 and report.speed([r])["phrases"] == 3


def test_context_is_clean_and_the_real_files_are_untouched(tmp_path):
    real = ROOT / "packs" / "user" / "session.json"
    before = real.read_bytes() if real.exists() else None
    m = msg(tmp_path, "The living room was full.", terms_txt="living room = 客廳")
    with runner.clean_context(m) as ctx:
        assert ctx.session.block() == ""
        assert [e.zh_hant for e in ctx.hits("the living room")] == ["客廳"]
        assert len(ctx.session.entries()) == 1
        assert ctx.hits("God's economy")
    assert (real.read_bytes() if real.exists() else None) == before


def test_spoken_times_survive_a_speech_correction():
    assert runner.word_times(["we", "pray", "read", "daily"], [1, 2, 3, 4],
                             ["we", "pray-read", "daily"]) == [1, 3, 4]


# ---------------------------------------------------------------- warnings
def warn(en, *zh, **kw):
    with runner.clean_context(None) as ctx:
        return {k for k, _ in checks.sentence(en, list(zh), ctx, **kw)}


def test_warnings():
    good = ("We need to see God's economy.", "我們需要看見", "神的經綸。")
    assert warn(*good) == set()
    assert warn("We need to see God's economy.", "我們需要看見神的計劃。") == {"glossary"}
    assert warn("We need to see this today.", "") == {"empty"}
    assert warn("We need to see this today.", "我们需要看见这个。") == {"simplified"}
    assert warn("We need to see this today.", "我們需要看見 morning。") == {"english"}
    assert warn("the old way of living that we had", "舊有的生活方式", "我們舊有的生活方式") == {"repeat"}
    assert warn("I need You right now, Lord Jesus.", "主耶穌，我現在需要祢，我被玷污了。") == set()
    # the English repeats itself, so the Chinese may too
    assert warn("he saved us out of sin, he saved us out of that", "祂從罪中拯救了我們，", "祂從那裡拯救了我們",
                cuts=["he saved us out of sin,", "he saved us out of that"]) == set()
    assert "length" in warn("We need to see this today.", "看")
    assert warn("Turn to Romans 8:2 with me now.", "請和我一起翻到羅馬書八章三節。") == {"reference"}
    assert warn("Turn to Romans 8:2 with me now.", "請和我一起翻到羅馬書八章二節。") == set()


# ---------------------------------------------------------------- sentences, blind sheet
def fake_run(pace, cuts, zh):
    return {"setup": {"pace": pace, "model": "x"}, "runs": [{"message": "m", "repeat": 0, "phrases": [
        {"en": e, "zh": z, "error": None} for e, z in zip(cuts, zh)]}]}


A = fake_run("balanced", ["we see", "this today.", "Amen, saints."], ["我們看見", "今天這個。", "阿們。"])
B = fake_run("natural", ["we see this today.", "Amen, saints."], ["我們今天看見這個。", "阿們。"])


def test_sentences_line_up_whatever_the_cuts():
    a, b = (sheet.sentences(r["runs"][0]) for r in (A, B))
    assert [s["en"] for s in a] == [s["en"] for s in b] == ["we see this today.", "Amen, saints."]
    assert a[0]["zh"] == ["我們看見", "今天這個。"]


def test_the_sheet_is_blind_and_the_key_undoes_it():
    items, key = sheet.build(A, B, n=10, rng=random.Random(3), same=0, again=1)
    assert len(items) == 2 and key["items"][1]["again"] == key["items"][0]["id"]
    html = sheet.page(items)
    assert "balanced" not in html and "natural" not in html and "</script><" not in json.dumps(items)
    k = key["items"][0]
    side = "left" if k["left"] == "b" else "right"
    other = "right" if side == "left" else "left"
    r = {k["id"]: {f"meaning_{side}": 2, f"meaning_{other}": 1, f"live_{side}": 2, f"live_{other}": 2}}
    s = sheet.score(key, r)
    assert s["meaning"] == {"a": 0, "b": 1, "tie": 0} and s["live"] == {"a": 0, "b": 0, "tie": 1}
    assert s["by_message"]["m"]["meaning"]["b"] == 1


def test_results_can_only_go_to_the_private_folder():
    assert runner.RESULTS.relative_to(ROOT / "packs" / "user")


async def test_flow_lines_are_measured_too(tmp_path):
    from tests.test_flow import Scripted
    m = msg(tmp_path, "He was waiting for me to open. That call helped me a lot today.")
    r = await runner.run_message(m, runner.Setup(pace="flow", wpm=240), Scripted(), live=True)
    assert [p["en"] for p in r["phrases"]] == ["He was waiting for me to open.", "That call helped me a lot today."]
    assert all(0 < p["behind_s"] < 4 and p["zh"].endswith("。") for p in r["phrases"])


def test_long_words_arrive_in_parts(tmp_path):
    words = msg(tmp_path, "unsearchable riches unsearchable riches unsearchable riches").words
    texts = [e.text for _, e in speech.timeline(words, 150).events]
    assert any(t.endswith("unsear") for t in texts) and texts[-1].endswith("riches")
