"""Synthetic cumulative speech; the fake clock never sleeps."""
from types import SimpleNamespace

import pytest

from cue.asr.sources import ASREvent
from cue.config import Config
from cue.pipeline import Hub, Pipeline


@pytest.fixture
def stream():
    now = 0.0
    hub = Hub()
    queue = hub.subscribe()
    ctx = SimpleNamespace(session=SimpleNamespace(passage="", block=lambda: ""),
                          fix_asr=lambda text: text, hits=lambda text: [])
    pipe = Pipeline(Config(profile="natural", targets=[]), ctx, None, hub, clock=lambda: now)

    def step(text=None, *, final=False, advance=0, pauses=()):
        nonlocal now
        if text is not None:
            pipe.on_asr(ASREvent(text, final=final, pause_before=pauses))
        if advance:
            now += advance
            pipe.tick()
        events = [queue.get_nowait() for _ in range(queue.qsize())]
        return [e["ref"] for e in events if e["type"] == "scripture"]

    return pipe, step


@pytest.mark.parametrize("prior", ["Some other words.", "Some other words"])
def test_pause_evidence_survives_previous_text_and_final(stream, prior):
    pipe, step = stream
    assert step(prior, final=True) == []
    assert step('John twenty one.', pauses=(2,)) == ['John 20:1']
    assert step('John twenty one.', final=True, pauses=(2,)) == []
    assert pipe.history[-1].src == 'John twenty one.'


def test_ambiguous_snapshot_has_navigable_alternative(stream):
    pipe, step = stream
    assert step('John twenty one', final=True) == ['John 21']
    ev = pipe.hub.snapshot()['scripture']
    assert ev.get('alternatives') == ['John 20:1']
    alt, = ev['choices']
    assert alt['ref'] == 'John 20:1'
    assert alt['url'].endswith('/verse/43/20?verse=1')
    assert alt['zh']['text'] and alt['zh']['hans']
    assert 'choices' not in alt


@pytest.mark.parametrize('partial, final, expected', [
    ('John twenty one.', 'John chapter twenty one.', []),
    ('John 21.', 'John twenty one.', ['John 20:1']),
])
@pytest.mark.parametrize('endpoint', [False, True])
def test_choice_revision(stream, partial, final, expected, endpoint):
    pipe, step = stream
    assert step(partial, final=endpoint) == ['John 21']
    assert step(final, final=True) == ['John 21']
    event = pipe.hub.snapshot()['scripture']
    assert event.get('alternatives', []) == expected
    assert [choice['ref'] for choice in event.get('choices', [])] == expected
    assert step(final, final=True) == []


def test_hold_second_psalm_prefix(stream):
    _, step = stream
    prefix = 'Psalm one thirty eight palms one'
    assert step(prefix, advance=.7) == ['Psalms 138']
    assert step(prefix + ' twenty five', final=True) == ['Psalms 125']


def test_hold_psalm_shorthand(stream):
    _, step = stream
    assert step('Psalm one twenty', advance=.7) == []
    assert step('Psalm one twenty five', final=True) == ['Psalms 125']


def test_fragment_cut_is_not_an_utterance_boundary(stream):
    _, step = stream
    assert step("I gave", advance=.7) == []
    assert step("I gave John twenty one.") == []
    assert step("I gave John twenty one.", final=True) == []


def test_final_pause_corrects_partial_and_is_not_reused(stream):
    _, step = stream
    assert step('John twenty one.') == ['John 21']
    assert step('John twenty one.', final=True, pauses=(2,)) == ['John 20:1']
    assert step('Romans 8:2.', final=True) == ['Romans 8:2']
    assert step('John twenty one.', final=True) == ['John 21']


def test_split_is_not_previous_chapter_context(stream):
    _, step = stream
    assert step('John twenty', advance=.7) == []
    assert step('John twenty one', final=True) == ['John 21']


@pytest.mark.parametrize("number,expected", [
    ("twenty", 20), ("20", 20), ("thirty", 30), ("40", 40), ("fifty", 50),
    ("60", 60), ("seventy", 70), ("80", 80), ("ninety", 90),
])
def test_round_tens_wait_once_without_blocking_segment(stream, number, expected):
    pipe, step = stream
    text = f"Psalms chapter {number}"
    assert step(text, advance=.7) == []
    assert pipe.history[-1].src == text
    assert step(text, advance=.449) == []
    assert step(advance=.002) == [f"Psalms {expected}"]
    assert step(text, final=True, advance=31) == []


@pytest.mark.parametrize("prefix,key", [
    ("John chapter twenty", "John 21"),
    ("John chapter three verse twenty", "John 3:21"),
])
def test_uncommitted_unit_blocks_stale_timer(stream, prefix, key):
    pipe, step = stream
    assert step(prefix, advance=.7) == []
    assert step(prefix + " one", advance=.5) == []
    assert pipe.seg.tail == "one"
    assert step(advance=.2) == [key]
    assert step(prefix + " one", final=True) == []


def test_pending_before_distinct_reference_keeps_order(stream):
    _, step = stream
    assert step("John chapter twenty.") == []
    assert step("John chapter twenty. Romans 8:2.", advance=1) == ["John 20", "Romans 8:2"]


@pytest.mark.parametrize("text,key", [
    ("John chapter twenty", "John 20"),
    ("Let us all read together John chapter three verse twenty one", "John 3:21"),
])
def test_final_only_uses_whole_utterance(stream, text, key):
    _, step = stream
    assert step(text, final=True) == [key]
    assert step(advance=1) == []


@pytest.mark.asyncio
async def test_end_of_stream_reconciles_pending(stream):
    pipe, step = stream

    async def events():
        yield ASREvent("John chapter twenty.", final=False)
        yield ASREvent("John chapter twenty one", final=False)

    await pipe.run(events())
    await pipe.drain()
    assert step(advance=1) == ["John 21"]


@pytest.mark.asyncio
async def test_drain_releases_once_unless_cleared(stream):
    pipe, step = stream
    assert step("John chapter twenty.") == []
    pipe.clear()
    await pipe.drain()
    assert step(advance=1) == []
    assert step("John chapter twenty.") == []
    await pipe.drain()
    assert step() == ["John 20"]
    assert step("John chapter twenty.", final=True, advance=1) == []


@pytest.mark.parametrize("unit", ["one", "1"])
def test_digit_tens_wait_for_recognizer_rewrite(stream, unit):
    _, step = stream
    assert step("John chapter 20", advance=.7) == []
    assert step(f"John chapter 20 {unit}", advance=.5) == []
    assert step(advance=.2) == []
    assert step("John chapter 21", final=True) == ["John 21"]


def test_revision_behind_commit_cancels_timeout(stream):
    _, step = stream
    assert step("John chapter twenty", advance=.7) == []
    assert step("John chapter twelve", advance=.5) == []
    assert step("John chapter twelve", final=True) == ["John 12"]


def test_ten_word_partial_cut_with_unit_already_visible(stream):
    _, step = stream
    text = "Let us all read together John chapter three verse twenty one"
    assert step(text, advance=.5) == []
    assert step(text, final=True) == ["John 3:21"]


def test_rewritten_digit_with_later_citation_does_not_flash(stream):
    _, step = stream
    assert step("John chapter 20", advance=.7) == []
    assert step("John chapter 20 one and Romans 8:2.") == ["Romans 8:2"]
    assert step("John chapter 21 and Romans 8:2.", final=True) == []


@pytest.mark.parametrize("suffix,expected", [("", "John 3:20"), (" one", "John 3:21")])
def test_verse_refines_published_chapter_before_next_book(stream, suffix, expected):
    _, step = stream
    chapter = "John chapter three"
    verse = chapter + " verse twenty"
    assert step(chapter, advance=.7) == ["John 3"]
    assert step(verse, advance=.7) == []
    assert step(verse + suffix, advance=.7) == [expected]
    both = verse + suffix + " and Romans 8:2."
    assert step(both) == ["Romans 8:2"]
    assert step(both, final=True) == []
