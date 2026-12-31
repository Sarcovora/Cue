"""Which passage a spoken number means, and which other reading is worth a button.

Synthetic speech only; | marks the start of newly received text."""
import pytest

from cue.context.scripture import Ref, scan_refs

JOHN_20 = Ref("John", "約翰福音", 20, 5)
PSALM = Ref("Psalms", "詩篇", 138)


def scan(text, ctx=None, pauses=()):
    old, _, new = text.rpartition("|")
    return scan_refs(old + new, ctx, new_from=len(old), pause_before=pauses)[0]


def keys(*args, **kwargs):
    return [r.key for r in scan(*args, **kwargs)]


def choices(*args, **kwargs):
    return [(r.key, [a.key for a in r.alternatives]) for r in scan(*args, **kwargs)]


# ---------------- ranking the two readings of "twenty one"
@pytest.mark.parametrize("text, ctx, pauses, first, others", [
    ("John twenty one", None, (), "John 21", ["John 20:1"]),
    ("John twenty one", None, (2,), "John 20:1", ["John 21"]),
    ("John twenty one", JOHN_20, (), "John 20:1", ["John 21"]),
    ("John twenty one", PSALM, (), "John 21", ["John 20:1"]),
    ("Genesis thirty six.", None, (), "Genesis 36", ["Genesis 30:6"]),
    ("John twenty one says", None, (), "John 21", ["John 20:1"]),
    ("This is from John twenty one, where Jesus stood", None, (), "John 21", ["John 20:1"]),
    ("Today we sing Psalm twenty one together", None, (), "Psalms 21", ["Psalms 20:1"]),
    # Only one reading exists: John has 21 chapters, Exodus 40, and Psalm 70 has 5 verses.
    ("John twenty nine", None, (), "John 20:9", []),
    ("Exodus forty one", None, (), "Exodus 40:1", []),
    ("Psalm seventy nine", None, (2,), "Psalms 79", []),
])
def test_readings_are_ranked_by_evidence(text, ctx, pauses, first, others):
    assert choices(text, ctx, pauses) == [(first, others)]


@pytest.mark.parametrize("text, key", [
    ("John chapter twenty one", "John 21"), ("chapter twenty one of John", "John 21"),
    ("John twenty one verse five", "John 21:5"), ("John twenty verse one", "John 20:1"),
    ("John three twenty one", "John 3:21"), ("John 21.", "John 21"), ("John 20:1", "John 20:1"),
    ("John twenty-one.", "John 21"), ("John 3:16-18", "John 3:16-18"),
])
@pytest.mark.parametrize("ctx, pauses", [(None, ()), (JOHN_20, ()), (None, (1, 2, 3))])
def test_explicit_wording_and_digits_have_one_reading(text, key, ctx, pauses):
    assert choices(text, ctx, pauses) == [(key, [])]


@pytest.mark.parametrize('text, expected', [
    ('John 3 2 Corinthians 5 17', ['John 3', '2 Corinthians 5:17']),
    ('John 3 1 John 4 8', ['John 3', '1 John 4:8']),
    ('John 3, 1 John 4.', ['John 3', '1 John 4']),
    ('John 3 1 John 4 and Luke 5', ['John 3', '1 John 4', 'Luke 5']),
    ('John 3 2 Corinthians 5', ['John 3', '2 Corinthians 5']),
    ('John 3 1', ['John 3:1']),
    ('John 3 2 John 4 8', ['John 3:2', 'John 4:8']),
    ('John 3 2 John 4 8 and Luke 5', ['John 3:2', 'John 4:8', 'Luke 5']),
    ('John 3 2 John 4', ['John 3:2', 'John 4']),
    ('John 3 1 John 4 30', ['John 3:1', 'John 4:30']),
    ('John 3 1 John 4:30', ['John 3:1', 'John 4:30']),
    ('John 3 1 John 4 dollars', []),
    ('I gave John three, um four apples.', []),
    ('I owe John three, uh four bucks.', []),
])
def test_adjacent_number_or_count(text, expected):
    assert keys(text) == expected


def test_hesitation_between_numbers():
    assert keys('Romans ten um eight') == ['Romans 10:8']
    assert keys('John three uh four tickets') == []
    assert keys('Mark three um thirty pm') == []


def test_alternatives_are_plain_refs_and_not_part_of_identity():
    ref, = scan("John twenty one")
    plain = Ref("John", "約翰福音", 21)
    assert plain.alternatives == ()
    assert ref.alternatives == (Ref("John", "約翰福音", 20, 1),)
    assert ref.alternatives[0].alternatives == ()
    # The pipeline compares references to spot repeats: a button must not make one look new.
    assert ref == plain and len({ref, plain}) == 1


# ---------------- "Psalm one thirty eight"
@pytest.mark.parametrize("text, key", [
    ("Psalm one thirty eight", "Psalms 138"), ("Psalms one twenty five.", "Psalms 125"),
    ("Psalm one ten", "Psalms 110"), ("Psalm one fifty", "Psalms 150"),
    ("Psalm one twenty-five", "Psalms 125"),
    ("Psalm chapter one thirty eight", "Psalms 138"),
    ("Psalm one nineteen verse eleven", "Psalms 119:11"),
    ("Psalm one nineteen, verses nine to eleven", "Psalms 119:9-11"),
    ("Psalm one hundred and thirty eight", "Psalms 138"),
    ("Psalm one five", "Psalms 1:5"),               # Psalm 1 really has a verse 5
    ("Psalm one fifty three", "Psalms 150:3"),      # there is no Psalm 153
    ("Psalm one thirty |eight", "Psalms 138"),
])
def test_psalm_hundreds_shorthand(text, key):
    assert choices(text) == [(key, [])]


@pytest.mark.parametrize("text", [
    "Psalm one verse twenty five", "Psalm 1:38", "Psalm 1 38", "Psalm one sixty",
    "Psalm one thirty p.m.", "Psalm one twenty people", "Psalm one twenty five days ago",
])
def test_not_psalm_shorthand(text):
    assert keys(text) == []


def test_psalm_shorthand_offers_the_verse_only_with_evidence():
    text = "Psalm one twenty five"
    assert choices(text, pauses=(3,)) == [("Psalms 120:5", ["Psalms 125"])]
    assert choices(text, Ref("Psalms", "詩篇", 120, 1)) == [("Psalms 120:5", ["Psalms 125"])]
    assert choices(text, pauses=(2,)) == [("Psalms 125", [])]


# ---------------- "palms" heard for "Psalms"
@pytest.mark.parametrize("text, ctx, expected", [
    ("Psalm one thirty eight palms one twenty five", None, ["Psalms 138", "Psalms 125"]),
    ("Psalm one thirty eight and palms one twenty five.", None, ["Psalms 138", "Psalms 125"]),
    ("Psalm one thirty eight |palms one twenty five", PSALM, ["Psalms 125"]),
    ("Palms one twenty five.", PSALM, ["Psalms 125"]),
    ("Turn to palms twenty three", PSALM, ["Psalms 23"]),
    ("verse two of palms one twenty five", PSALM, ["Psalms 125:2"]),
    ("palms one nineteen verse eleven", PSALM, ["Psalms 119:11"]),
])
def test_palms_in_psalm_context(text, ctx, expected):
    assert keys(text, ctx) == expected


@pytest.mark.parametrize("text", [
    "palms one twenty five", "Palms 23.", "verse two of palms one twenty five",
    "verse two of palms 125", "turn to palms twenty three", "palms one nineteen verse eleven",
])
@pytest.mark.parametrize("ctx", [None, JOHN_20])
def test_palms_without_psalm_context(text, ctx):
    assert keys(text, ctx) == []


@pytest.mark.parametrize("text", [
    "He opened his palms one twenty five times", "He lifted his palms twenty one",
    "They cut branches of palms 23", "Palms twenty people",
    "Psalm one thirty eight palms one twenty five times",
])
def test_ordinary_palms_even_in_psalm_context(text):
    assert "Psalms 125" not in keys(text, PSALM)
    assert [k for k in keys(text, PSALM) if k != "Psalms 138"] == []


def test_a_newer_book_ends_the_psalm_context():
    assert keys("Romans 8:2. Palms one twenty five.", PSALM) == ["Romans 8:2"]


# ---------------- chapter lists without punctuation
@pytest.mark.parametrize("text, expected", [
    ("John three Mark four", ["John 3", "Mark 4"]),
    ("John three John four", ["John 3", "John 4"]),
    ("John 3, Mark 4 and Luke 5.", ["John 3", "Mark 4", "Luke 5"]),
    ("Let us read John three and Mark four.", ["John 3", "Mark 4"]),
    ("John three Mark four verse two", ["John 3", "Mark 4:2"]),
    ("John three |Mark four", ["Mark 4"]),
    # The number after a book is its chapter, not the start of "3 John" ...
    ("John three John one", ["John 3", "John 1"]),
    ("John three John four sixteen", ["John 3", "John 4:16"]),
    # ... unless only the numbered book makes sense.
    ("Please mark two Corinthians five seventeen", ["2 Corinthians 5:17"]),
    ("Please mark one John four eight", ["1 John 4:8"]),
    ("Please mark 1 John 4:8", ["1 John 4:8"]),
    ("mark 1 John 4:8", ["1 John 4:8"]),
    ("Please mark 2 Corinthians 5:17", ["2 Corinthians 5:17"]),
    ("John three First John four", ["John 3", "1 John 4"]),
])
def test_chapter_lists(text, expected):
    assert choices(text) == [(key, []) for key in expected]


@pytest.mark.parametrize("text", [
    "John three Mark four dollars", "John three Mark four tickets each", "John three Mark four people",
    "John three |Mark four dollars", "I gave John three Mark four.", "We gave John 3, Mark 4.",
    "I gave it to John three Mark four dollars", "John three Mark forty", "John three Mark four thirty p.m.",
    "John three Mark four verse ninety nine", "John twenty one Mark four dollars",
    "John three Mark went home",
])
def test_a_list_counts_only_as_a_whole(text):
    assert keys(text) == []


def test_a_rejected_list_does_not_supply_context():
    refs, opened = scan_refs("John three Mark four dollars. Verse five.")
    assert refs == [] and opened is None
    refs, opened = scan_refs("John three Mark four dollars. Verse five.", JOHN_20)
    assert [r.key for r in refs] == ["John 20:5"]


def test_repeated_book_in_a_list_moves_to_the_next_chapter():
    twenty_one = ("Genesis 21", ["Genesis 20:1"])
    assert choices("Genesis twenty one Genesis twenty two") == [
        twenty_one, ("Genesis 22", ["Genesis 20:2"])]
    assert choices("Genesis twenty Genesis twenty one") == [("Genesis 20", []), twenty_one]
    assert choices("Genesis chapter twenty, Genesis twenty one.") == [("Genesis 20", []), twenty_one]
    # A verse already cited there, or a pause before "one", still means verse one.
    verse_one = ("Genesis 20:1", ["Genesis 21"])
    assert choices("Genesis 20:10, Genesis twenty one.") == [("Genesis 20:10", []), verse_one]
    assert choices("Genesis twenty Genesis twenty one", pauses=(4,)) == [("Genesis 20", []), verse_one]
