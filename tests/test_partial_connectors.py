"""Visible scripture actions on synthetic, cumulative ASR updates."""
import pytest

from cue.asr.sources import ASREvent
from cue.verse_eval import Move, replay

pytestmark = pytest.mark.parametrize('profile', ['flow', 'natural'])


@pytest.mark.parametrize('prefix, suffix, target', [
    ('Psalm one verse', ' two', 'Psalms 1:2'),
    ('John chapter three verse', ' sixteen', 'John 3:16'),
    ('John chapter three, verse', ' sixteen', 'John 3:16'),
    ('John 3:16 to verse', ' eighteen', 'John 3:16-18'),
    ('Mark three thirty to', ' four pm', None),
    ('Mark three thirty to four', ' pm', None),
])
def test_wait_for_connector_completion(profile, prefix, suffix, target):
    text = prefix + suffix
    events = ((0, ASREvent(prefix, False)), (1600, ASREvent(text, False)),
              (3200, ASREvent(text, True)))
    assert replay(events, profile) == ([Move(2300, target)] if target else [])


def test_connector_completion_before_next_book(profile):
    prefix = 'Mark three thirty to'
    text = prefix + ' four and then read John 3:16'
    events = ((0, ASREvent(prefix)), (1600, ASREvent(text)), (4200, ASREvent(text, True)))
    assert [m.ref for m in replay(events, profile)] == ['Mark 3:30', 'John 3:16']


@pytest.mark.parametrize('start, connector, target', [
    ('Psalm one', ' verse', 'Psalms 1'),
    ('Mark three thirty', ' to', 'Mark 3:30'),
])
def test_connector_arriving_before_number_timeout_waits_for_final(profile, start, connector, target):
    text = start + connector
    events = ((0, ASREvent(start, False)), (900, ASREvent(text, False)),
              (2600, ASREvent(text, True)))
    assert replay(events, profile) == [Move(2600, target)]


@pytest.mark.parametrize('text, target, ms', [
    ('John chapter three', 'John 3', 700),
    ('John chapter three verse sixteen', 'John 3:16', 700),
    ('Mark three thirty', 'Mark 3:30', 1200),
    ('Mark three thirty to thirty two', 'Mark 3:30-32', 700),
    ('Mark 3:4-8', 'Mark 3:4-8', 700),
])
def test_complete_partial_keeps_existing_timing(profile, text, target, ms):
    assert replay(((0, ASREvent(text, False)),), profile) == [Move(ms, target)]
