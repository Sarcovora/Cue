"""Synthetic speech only; | marks the start of newly received text."""
import pytest

from cue.context.scripture import Ref, scan_refs


ROMANS = Ref("Romans", "羅馬書", 8, 2)


def check(text, *expected, ctx=None):
    old, _, new = text.rpartition("|")
    refs, opened = scan_refs(old + new, ctx, new_from=len(old))
    assert [r.key for r in refs] == list(expected)
    assert opened == (refs[-1] if refs else ctx)


def test_streaming_chapter_before_quantity():
    opened = Ref("John", "約翰福音", 20)
    check("John chapter twenty |one verse two", "John 21:2", ctx=opened)
    check("John chapter twenty |one day later", ctx=opened)
    check("John chapter twenty |one p.m.", ctx=opened)


def test_streaming_compounds():
    check("Romans eight twenty |eight", "Romans 8:28")
    check("Psalm twenty |three verse one", "Psalms 23:1")
    check("John three sixteen. Romans eight twenty-|eight", "Romans 8:28")
    check("Psalm twenty three verse one |continues", ctx=ROMANS)
    check("John three sixteen |verse four", "Romans 8:4", ctx=ROMANS)


@pytest.mark.parametrize("said, key", [
    ("John three, sixteen", "John 3:16"),
    ("John 3:16 brothers and sisters", "John 3:16"),
    ("John three sixteen brothers and sisters", "John 3:16"),
    ("John 3:16-18 brothers and sisters", "John 3:16-18"),
    ("John, three sixteen", "John 3:16"),
    ("John 3.16", "John 3:16"),
    ("John three sixteen through eighteen", "John 3:16-18"),
    ("John three. |Verse sixteen.", "John 3:16"),
    ("Jude verse five", "Jude 1:5"),
    ("Second John, verse six", "2 John 1:6"),
    ("Jn 3:16", "John 3:16"),
    ("1 Jn 4:8", "1 John 4:8"),
    ("2 Jn 1:6", "2 John 1:6"),
    ("3 Jn 1:4", "3 John 1:4"),
    ("1John 4:8", "1 John 4:8"),
    ("1 Cor. thirteen four", "1 Corinthians 13:4"),
    ("the sixteenth verse", "Romans 8:16"),
    ("the third chapter, verse five", "Romans 3:5"),
    ("chapter three, the sixteenth verse", "Romans 3:16"),
])
def test_explicit_and_contextual_speech(said, key):
    check(said, key, ctx=ROMANS)


def test_range_does_not_steal_numbered_book():
    check("John 3:16 and 2 Corinthians 5:17", "John 3:16", "2 Corinthians 5:17")
    check("John 3:16 |and 2 Corinthians 5:17", "2 Corinthians 5:17", ctx=ROMANS)
    check("Romans 8:1 and 2 John verse five", "Romans 8:1", "2 John 1:5")
    check("Romans 8:1 and 2", "Romans 8:1-2")


@pytest.mark.parametrize("tail", ["and twenty people", "through thirty days", "and 20%",
                                  "and 25 minutes", "through 177", "and 30 pm",
                                  "and twenty of us", "and two", "and sixteen"])
def test_invalid_endpoint_keeps_only_the_start(tail):
    check("John 3:16 " + tail, "John 3:16")
    check("verse sixteen |" + tail, ctx=ROMANS)


@pytest.mark.parametrize("said", ["Mark 3:30 pm", "John 3.16 p.m.", "at three thirty pm",
                                  "John three, sixteen people", "John 3:177", "verse 200",
                                  "Psalm 119:177", "John 3:16 minutes"])
def test_not_references(said):
    check(said, ctx=ROMANS)


def test_clock_range_vs_verse_range():
    check("Mark three thirty to thirty two", "Mark 3:30-32")
    check("Mark three thirty to four pm", ctx=ROMANS)


def test_complete_reference_over_chapter_hint():
    check("read John three, sixteen", "John 3:16")
    check("from John 3.16", "John 3:16")
    check("Psalm 119:176", "Psalms 119:176")
