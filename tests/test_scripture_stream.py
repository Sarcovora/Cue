"""Synthetic cumulative ASR updates; no microphone, model, or scripture store."""
from types import SimpleNamespace

import pytest

from cue.asr.sources import ASREvent
from cue.config import Config
from cue.pipeline import Hub, Pipeline


@pytest.fixture
def stream():
    now = 1.0
    hub = Hub()
    queue = hub.subscribe(maxsize=0)
    ctx = SimpleNamespace(session=SimpleNamespace(passage="", block=lambda: ""),
                          fix_asr=lambda text: text, hits=lambda text: [])
    pipe = Pipeline(Config(profile="natural", targets=[]), ctx, None, hub, clock=lambda: now)

    def send(text, *, final=False, pause=False):
        nonlocal now
        pipe.on_asr(ASREvent(text, final=final))
        if pause:
            now += 0.7
            pipe.tick()
        events = [queue.get_nowait() for _ in range(queue.qsize())]
        return [e["ref"] for e in events if e["type"] == "scripture"]

    return pipe, send


def test_early_correction_does_not_navigate_away_from_unchanged_tail(stream):
    pipe, send = stream
    assert send("John 3:16. Romans 8:2. Hebrews 2:1.") == ["John 3:16", "Romans 8:2", "Hebrews 2:1"]
    assert send("John 3:17. Romans 8:2. Hebrews 2:1.", final=True) == []
    assert pipe.hub.snapshot()["scripture"]["ref"] == "Hebrews 2:1"
    assert send("Verse 4.", final=True) == ["Hebrews 2:4"]


@pytest.mark.parametrize("partial, final, pause", [
    ("John 3", "John 3:16.", True),
    ("Please read John 3,", "Please read John 3:16.", False),
])
def test_revised_committed_chapter(stream, partial, final, pause):
    pipe, send = stream
    send(partial, pause=pause)
    assert [s.src for s in pipe.history] == [partial]
    assert send(final, final=True) == ["John 3:16"]
    assert [s.src for s in pipe.history] == [partial]
    assert send("Verse 18.", final=True) == ["John 3:18"]


def test_natural_cut_inside_spoken_verse(stream):
    pipe, send = stream
    text = "Let us all read together John chapter three verse twenty one"
    refs = send(text)
    assert [s.src for s in pipe.history] == [text.removesuffix(" one")]
    refs += send(text + ".", final=True)
    assert refs[-1] == "John 3:21"
    assert refs.count("John 3:21") == 1


def test_no_replay_of_committed_references(stream):
    _, send = stream
    text = "John 3:16. Romans 8:2."
    assert send(text) == ["John 3:16", "Romans 8:2"]
    assert send(text, final=True) == []
    assert send("Verse 4.", final=True) == ["Romans 8:4"]


def test_correction_before_new_reference(stream):
    _, send = stream
    assert send("John 3:16. Romans 8:2.") == ["John 3:16", "Romans 8:2"]
    assert send("John 3:16. Romans 8:3. Verse 4.", final=True) == ["Romans 8:3", "Romans 8:4"]


def test_final_revises_last_mention_back_to_previous_passage(stream):
    _, send = stream
    assert send("John 3:16. Romans 8:2.") == ["John 3:16", "Romans 8:2"]
    assert send("John 3:16. Amen.", final=True) == ["John 3:16"]
    assert send("Verse 4.", final=True) == ["John 3:4"]


def test_early_correction_matching_last_does_not_replay_tail(stream):
    pipe, send = stream
    assert send("John 3:16. Romans 8:2. Hebrews 2:1.") == ["John 3:16", "Romans 8:2", "Hebrews 2:1"]
    assert send("Hebrews 2:1. Romans 8:2. Hebrews 2:1.", final=True) == []
    assert pipe.hub.snapshot()["scripture"]["ref"] == "Hebrews 2:1"


def test_removed_provisional_restores_original_event_and_cooldown(stream):
    pipe, send = stream
    assert send("John 3:16.", final=True) == ["John 3:16"]
    original = pipe.hub.snapshot()["scripture"].copy()
    pipe.clock = lambda: 20.0
    assert send("Romans 8:2.") == ["Romans 8:2"]
    assert send("Amen.", final=True) == ["John 3:16"]
    assert pipe.hub.snapshot()["scripture"] == original
    assert send("John 3:16.", final=True) == []
    pipe.clock = lambda: 32.0
    assert send("John 3:16.", final=True) == ["John 3:16"]


def test_removed_provisional_clears_display_not_session_context(stream):
    pipe, send = stream
    pipe.ctx.session.passage = "Hebrews 2:1"
    send("Welcome.", final=True)
    assert send("Romans 8:2.") == ["Romans 8:2"]
    before = pipe.hub.snapshot()
    events = pipe.hub.subscribe()
    assert send("Amen.", final=True) == []
    assert [events.get_nowait() for _ in range(events.qsize())] == [{"type": "scripture_clear"}]
    assert pipe.hub.snapshot() == {**before, "scripture": None}
    assert pipe.open_ref.key == "Hebrews 2:1"
    assert send("Romans 8:2.", final=True) == ["Romans 8:2"]


def test_scripture_clear_preserves_partial_and_segments():
    hub = Hub()
    hub.publish({"type": "segment", "id": 1, "src": "Welcome."})
    hub.publish({"type": "partial", "text": "Next"})
    before = hub.snapshot()
    hub.publish({"type": "scripture", "ref": "Romans 8:2"})
    hub.publish({"type": "scripture_clear"})
    assert hub.snapshot() == before


def test_clear_drops_pending_reconciliation(stream):
    pipe, send = stream
    assert send("John 3:16.") == ["John 3:16"]
    pipe.clear()
    assert send("Verse 4.", final=True) == []
    assert send("John 3:16.", final=True) == ["John 3:16"]


def test_clear_does_not_restore_the_previous_meetings_context(stream):
    pipe, send = stream
    assert send("John 3:16.", final=True) == ["John 3:16"]
    send("More discussion.")
    pipe.clear()
    assert send("Verse 4.", final=True) == []


def test_uncommitted_partial_is_not_published(stream):
    _, send = stream
    assert send("John 3:16") == []
    assert send("Just ordinary words.", final=True) == []
    assert send("Verse 4.", final=True) == []
