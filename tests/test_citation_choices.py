"""A space in a transcript is not evidence of a pause."""
import pytest

from cue.context.scripture import Ref, scan_refs

OPEN = Ref('John', '約翰福音', 20, 5)


@pytest.mark.parametrize('words,expected', [
    ('John twenty one', 'John 21'), ('John twenty nine', 'John 20:9'),
    ('John twenty one says', 'John 21'), ('John chapter twenty one p.m.', 'John 20'),
    ('John 3:twenty one minutes', None),
    ('Psalm twenty one days ago', None), ('Psalm 21 says', 'Psalms 21'),
    ('John twenty one verse five', 'John 21:5'), ('John 20:1', 'John 20:1'),
    ('John twenty, one', 'John 20:1'), ('John twenty one days ago', None),
    ('John 3:37', None), ('John three thirty six', 'John 3:36'),
    ('John 3:16-37', 'John 3:16'), ('Revelation 12:18', 'Revelation 12:18'),
    ('Psalms 119:176', 'Psalms 119:176'), ('Jude verse twenty six', None),
])
def test_valid_choices(words, expected):
    assert [r.key for r in scan_refs(words)[0]] == ([] if expected is None else [expected])


@pytest.mark.parametrize('words,expected', [
    ('John twenty one', 'John 20:1'), ('John chapter twenty one', 'John 21'),
    ('John twenty one verse five', 'John 21:5'), ('John 21.', 'John 21'),
    ('John twenty-one.', 'John 21'), ('Psalm twenty one', 'Psalms 21'),
    ('John three twenty one', 'John 3:21'), ('John twenty verse one', 'John 20:1'),
])
def test_open_chapter_is_only_a_tiebreaker(words, expected):
    assert [r.key for r in scan_refs(words, OPEN)[0]] == [expected]


@pytest.mark.parametrize('text', [
    'I gave Mary two tickets and John three.', 'We gave John 3 and Mark 4.',
    'I gave John twenty one.', 'Mary gave John 21.',
])
def test_counts_are_not_chapters(text):
    assert scan_refs(text)[0] == []


def test_most_recent_passage_in_the_same_utterance():
    assert [r.key for r in scan_refs('John 20:4. John twenty one.')[0]] == ['John 20:4', 'John 20:1']
    assert [r.key for r in scan_refs('Romans 8:2. John twenty one.', OPEN)[0]] == ['Romans 8:2', 'John 21']


def test_acoustic_pause_only_breaks_a_real_tie():
    for text, index, expected in [('John twenty one', 2, 'John 20:1'),
                                  ('John chapter twenty one', 3, 'John 21'),
                                  ('John three twenty one', 3, 'John 3:21'),
                                  ('John twenty one verse five', 2, 'John 21:5')]:
        assert [r.key for r in scan_refs(text, pause_before=(index,))[0]] == [expected]
