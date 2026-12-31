from cue import verse_eval as ev


def test_first_choice_is_not_rescued_by_a_button():
    want = ev.Goal(('John 21',), ('John 20:1',))
    wrong = ev.Move(0, 'John 20:1', ('John 21',))
    result = ev.score(want, [wrong], 1000)
    assert not result['primary'] and result['recoverable']
    assert not result['choices'] and result['wrong_ms'] == 1000
    assert result['stable_ms'] is None
    right = ev.Move(300, 'John 21', ('John 20:1',))
    result = ev.score(want, [wrong, right], 1000)
    assert result['primary'] and result['choices'] and not result['exact']
    assert result['stable_ms'] == result['wrong_ms'] == 300
    assert ev.score(want, [right], 1000)['exact']
    assert not ev.score(want, [ev.Move(0, 'John 21')], 1000)['choices']


def test_clear_does_not_hide_false_jump_or_flicker():
    jump = ev.Move(50, 'John 3')
    clear = ev.Move(150, None)
    result = ev.score(ev.Goal(()), [jump, clear], 500)
    assert not result['exact'] and result['wrong_ms'] == 100
    assert result['wrong_moves'] == 1
    want = ev.Goal(('John 3', 'Romans 8:2'))
    assert not ev.score(want, [ev.Move(50, 'Romans 8:2')], 500)['exact']
    assert not ev.score(want, [jump, clear], 500)['primary']


def test_replay_keeps_context_within_trace_only():
    bare = ev.ASREvent('John twenty one', True)
    paused = ev.ASREvent('John twenty one', True, (2,))
    anchor = ev.ASREvent('John 20:4', True)
    for profile in ('natural', 'flow'):
        assert ev.replay(((0, anchor), (800, bare)), profile) == [
            ev.Move(0, 'John 20:4'), ev.Move(800, 'John 20:1', ('John 21',))]
        assert ev.replay(((0, bare),), profile) == [ev.Move(0, 'John 21', ('John 20:1',))]
        assert ev.replay(((0, paused),), profile) == [ev.Move(0, 'John 20:1', ('John 21',))]


def test_replay_runs_timers_and_captures_withdrawal():
    events = ((0, ev.ASREvent('John chapter three')),
              (1600, ev.ASREvent('We met after lunch.', True)))
    moves = ev.replay(events, 'natural')
    assert moves[0].ref == 'John 3' and 0 < moves[0].ms < 1600
    assert moves[1:] == [ev.Move(1600, None)]


def test_report_counts_misses_and_rejects_changed_labels():
    import pytest
    cases = list(ev.cases())
    assert len(cases) >= 300 and len({case.name for case in cases}) == len(cases)
    assert all(case.events[-1][1].final for case in cases)
    assert any(case.goal == ev.Goal(('Psalms 138', 'Psalms 125')) for case in cases)
    report = ev.evaluate(cases, 'natural', run=lambda events, profile: [])
    assert report['groups']['explicit']['primary'] == 0
    assert report['groups']['counts']['wrong_moves'] == 0
    assert report['groups']['ambiguous']['choices'] == 0
    assert report['groups']['explicit']['p95_ms'] is None
    sample = ev.Case('basic/one', ((0, ev.ASREvent('Mark 4:2', True)),), ev.Goal(('Mark 4:2',)))
    old = ev.evaluate([sample], 'natural')
    new = ev.evaluate([sample], 'natural', run=lambda events, profile: [])
    assert ev.compare(old, new)['regressions'] == ['basic/one']
    new['rows'][0]['goal']['refs'] = ['Luke 4']
    with pytest.raises(ValueError):
        ev.compare(old, new)


def test_correct_final_does_not_mask_intermediate_wrong_move():
    case = ev.Case('correction/one', ((500, ev.ASREvent('Mark 4:2', True)),), ev.Goal(('Mark 4:2',)))
    def flicker(events, profile):
        return [ev.Move(500, 'Mark 4'), ev.Move(800, 'Mark 4:2')]
    report = ev.evaluate([case], 'flow', run=flicker)
    group = report['groups']['correction']
    assert group['primary'] == 1 and group['exact'] == 0
    assert group['p95_ms'] == group['wrong_ms'] == 300
    assert group['wrong_moves'] == 1


def test_reference_labels_exist_in_the_edition():
    import re
    from cue.context.verse_limits import LAST_VERSE
    for case in ev.cases():
        for ref in case.goal.refs + case.goal.buttons:
            book, address = ref.rsplit(' ', 1)
            chapter, *verses = map(int, re.split('[:-]', address))
            assert 1 <= chapter <= len(LAST_VERSE[book]), case.name
            assert all(1 <= v <= LAST_VERSE[book][chapter-1] for v in verses), case.name


def test_first_default_is_scored_separately_from_correction():
    want = ev.Goal(('Genesis 21',), ('Genesis 20:1',))
    moves = [ev.Move(0, 'Genesis 20:1'), ev.Move(200, 'Genesis 21', ('Genesis 20:1',))]
    assert not ev.score(want, moves, 1000)['first']
    assert ev.score(want, moves[1:], 1000)['first']


def test_complete_partial_starts_delay_clock_before_final():
    case = ev.Case('hold/full', ((0, ev.ASREvent('John chapter three')),
                                (1600, ev.ASREvent('John chapter three', True))), ev.Goal(('John 3',)))
    report = ev.evaluate([case], 'natural')
    assert 0 < report['groups']['hold']['p95_ms'] < 1600
    slower = ev.evaluate([case], 'natural', run=lambda *_: [ev.Move(1800, 'John 3')])
    assert ev.compare(report, slower)['regressions'] == ['hold/full']
