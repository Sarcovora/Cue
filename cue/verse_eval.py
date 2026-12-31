"""Silent, deterministic evaluation of Scripture navigation. No speech or translation models."""
import argparse
import json
from dataclasses import asdict, dataclass
from itertools import product
from math import ceil
from types import SimpleNamespace

from cue.asr.sources import ASREvent
from cue.config import Config
from cue.pipeline import Hub, Pipeline


@dataclass(frozen=True)
class Goal:
    refs: tuple[str, ...]
    buttons: tuple[str, ...] = ()


@dataclass(frozen=True)
class Move:
    ms: int
    ref: str | None
    buttons: tuple[str, ...] = ()


def score(goal: Goal, moves: list[Move], end: int) -> dict:
    """Score ordered publications and the settled choice independently. None means clear."""
    last = moves[-1] if moves else Move(0, None)
    target = goal.refs[-1] if goal.refs else None
    primary = last.ref == target
    choices = primary and sorted(last.buttons) == sorted(goal.buttons)
    stable = None
    if primary and target:
        for move in reversed(moves):
            if move.ref != target:
                break
            stable = move.ms
    wrong = wrong_ms = 0
    for move, until in zip(moves, moves[1:] + [Move(end, None)]):
        if move.ref and move.ref not in goal.refs:
            wrong += 1
            wrong_ms += until.ms - move.ms
    actual = tuple(m.ref for m in moves)
    first = actual[:len(goal.refs)] == goal.refs if goal.refs else not actual
    return dict(first=first, primary=primary, choices=choices, stable_ms=stable,
                recoverable=primary or (target is not None and target in last.buttons),
                exact=actual == goal.refs,
                wrong_moves=wrong, wrong_ms=wrong_ms)


Trace = tuple[tuple[int, ASREvent], ...]
TAIL = 1500


def replay(events: Trace, profile: str) -> list[Move]:
    """Use production navigation and virtual 100 ms ticks, without translation targets."""
    now = 0
    hub = Hub()
    queue = hub.subscribe(maxsize=0)
    ctx = SimpleNamespace(session=SimpleNamespace(passage='', block=str), fix_asr=str,
                          hits=lambda text: [])
    pipe = Pipeline(Config(profile=profile, targets=[]), ctx, SimpleNamespace(can_flow=lambda: True),
                    hub, clock=lambda: 1 + now / 1000)
    moves = []

    def collect():
        while not queue.empty():
            event = queue.get_nowait()
            if event['type'] == 'scripture':
                moves.append(Move(now, event['ref'], tuple(event.get('alternatives', ()))))
            elif event['type'] == 'scripture_clear':
                moves.append(Move(now, None))

    tick = 100
    for at, update in (*events, (events[-1][0] + TAIL, None)):
        if at < now:
            raise ValueError('out-of-order update')
        while tick <= at:
            now = tick
            pipe.tick()
            collect()
            tick += 100
        now = at
        if update is not None:
            pipe.on_asr(update)
            collect()
    return moves


@dataclass(frozen=True)
class Case:
    name: str
    events: Trace
    goal: Goal


def cases():
    """Synthetic labels only. Never ask the parser which answers to expect."""
    def single(name, text, *refs):
        return Case(name, ((0, ASREvent(text, True)),), Goal(refs))

    names = ('John', 'Mark', 'Luke')
    for i, (text, goal) in enumerate((
        ('John twenty one', Goal(('John 21',), ('John 20:1',))),
        ('John chapter three', Goal(('John 3',))),
        ('John three twenty one', Goal(('John 3:21',))),
        ('Psalms one thirty eight palms one twenty five', Goal(('Psalms 138', 'Psalms 125'))),
        ('Genesis twenty one Genesis twenty two', Goal(('Genesis 21', 'Genesis 22'), ('Genesis 20:2',))),
        ('John three Mark four dollars', Goal(())),
    )):
        words = text.split()
        partials = tuple((160*j, ASREvent(' '.join(words[:j+1]))) for j in range(len(words)))
        yield Case(f'growing/{i}', partials + ((partials[-1][0]+1600, ASREvent(text, True)),), goal)
    for book, verse in product(names, range(1, 11)):
        yield single(f'explicit/{book}-{verse}', f'{book} chapter three verse {verse}', f'{book} 3:{verse}')
    for a, b in product(names, repeat=2):
        text = f'{a} three {b} four'
        yield single(f'lists/{a}-{b}', text, f'{a} 3', f'{b} 4')
        for unit in ('dollars', 'minutes', 'tickets'):
            yield single(f'counts/{a}-{b}-{unit}', f'{text} {unit}')
    for n in (120, 125, 130, 138, 145):
        yield single(f'counts/alias-{n}', f'verse two of palms {n}')
    digits = 'one two three four five six seven eight nine'.split()
    for tens, word in ((120, 'twenty'), (130, 'thirty'), (140, 'forty')):
        for unit, digit in enumerate(digits, 1):
            yield single(f'psalms/{tens + unit}', f'Psalm one {word} {digit}', f'Psalms {tens + unit}')

    # Both readings exist in these books. Change the evidence, not the final words.
    for book, unit in product(('Genesis', 'Exodus', 'Numbers', 'Jeremiah', 'Ezekiel'), range(1, 10)):
        digit = digits[unit - 1]
        text = f'{book} twenty {digit}'
        chapter, verse = f'{book} {20 + unit}', f'{book} 20:{unit}'
        key = f'{book}-{unit}'
        final = ASREvent(text, True)
        yield Case(f'ambiguous/{key}', ((0, final),), Goal((chapter,), (verse,)))
        yield Case(f'pause/{key}', ((0, ASREvent(text, True, (2,))),), Goal((verse,), (chapter,)))
        anchor = f'{book} 20:10'
        yield Case(f'context/{key}', ((0, ASREvent(anchor, True)), (900, final)),
                   Goal((anchor, verse), (chapter,)))
        yield single(f'override/{key}', f'{book} chapter twenty {digit}', chapter)
        yield single(f'override/verse-{key}', f'{book} twenty verse {digit}', verse)

    for text in ('John three people arrived', 'I gave Mary two tickets and John three.',
                 'Mark four thirty p.m.', 'Psalm twenty one days ago', 'Acts of kindness',
                 'John 3:99', 'Fourth Kings chapter ten', 'He opened his palms one twenty five times'):
        yield single('negative/' + text, text)
    for text, key in [('First John four eight', '1 John 4:8'), ('Second Timothy three sixteen', '2 Timothy 3:16'),
                      ('Jude verse five', 'Jude 1:5'), ('Romans ten um eight', 'Romans 10:8'),
                      ('Psalm one hundred and thirty eight', 'Psalms 138'), ('John 3:16-18', 'John 3:16-18')]:
        yield single('varied/' + key, text, key)
    for i, (text, refs) in enumerate((
        ('Psalm one thirty eight palms one twenty five', ('Psalms 138', 'Psalms 125')),
        ('Romans ten eight Genesis chapter twenty one', ('Romans 10:8', 'Genesis 21')),
        ('John chapter three verse twenty one', ('John 3:21',)),
        ('First John four verse eight', ('1 John 4:8',)),
        ('John 3:16-18', ('John 3:16-18',)),
        ('Psalm one verse twenty five', ()),
        ('I gave John twenty one tickets', ()),
        ('Mark three thirty to four pm', ()),
    )):
        words = text.split()
        for cut in range(1, len(words)):
            partial = ASREvent(' '.join(words[:cut]))
            yield Case(f'split/{i}-{cut}', ((0, partial), (800, ASREvent(text, True))), Goal(refs))
    for book in names:
        partial = ASREvent(f'{book} 3:16.')
        for delay in (160, 700, 1400):
            for kind, text, refs in [('revise', f'{book} 3:17.', (f'{book} 3:17',)),
                                     ('withdraw', 'The third row.', ())]:
                yield Case(f'{kind}/{book}-{delay}', ((0, partial), (delay, ASREvent(text, True))), Goal(refs))
    for i, texts in enumerate((('John 3:16', 'Romans 8:2', 'John 3:16'), ('John 3:16', 'Verse eighteen'))):
        expected = texts if not i else ('John 3:16', 'John 3:18')
        yield Case(f'follow/{i}', tuple((900*j, ASREvent(t, True)) for j, t in enumerate(texts)), Goal(expected))


def evaluate(samples, profile, run=replay):
    rows, groups = [], {}
    seen = set()
    for case in samples:
        if case.name in seen:
            raise ValueError('duplicate case')
        seen.add(case.name)
        moves = run(case.events, profile)
        final = case.events[-1][0]
        result = score(case.goal, moves, final + TAIL)
        # A final update often repeats the already complete partial.
        evidence, last = case.events[-1]
        for at, update in reversed(case.events[:-1]):
            if update.final or update.text != last.text or update.pause_before != last.pause_before:
                break
            evidence = at
        stable = result['stable_ms']
        result['delay_ms'] = None if stable is None else max(0, stable - evidence)
        row = dict(asdict(case), moves=[asdict(m) for m in moves], **result)
        rows.append(row)
        groups.setdefault(case.name.split('/')[0], []).append(row)
    if not rows:
        raise ValueError('empty suite')
    summary = {}
    for name, data in groups.items():
        delays = sorted(r['delay_ms'] for r in data if r['delay_ms'] is not None)
        fields = ('first', 'primary', 'recoverable', 'choices', 'exact', 'wrong_moves', 'wrong_ms')
        summary[name] = dict(n=len(data), **{k: sum(r[k] for r in data) for k in fields},
                             p95_ms=delays[ceil(.95 * len(delays)) - 1] if delays else None)
    return dict(version=1, profile=profile, groups=summary, rows=rows)


def compare(old, new):
    def identity(report):
        inputs = [(r['name'], r['events'], r['goal']) for r in report['rows']]
        return json.dumps([report['version'], report['profile'], inputs], sort_keys=True)
    if identity(old) != identity(new):
        raise ValueError('different suite, labels or profile')
    changes = {'regressions': [], 'improvements': []}
    for a, b in zip(old['rows'], new['rows'], strict=True):
        for key, before, after in [('regressions', a, b), ('improvements', b, a)]:
            if (any(before[k] and not after[k] for k in ('exact', 'first', 'primary', 'recoverable', 'choices'))
                    or any(before[k] < after[k] for k in ('wrong_moves', 'wrong_ms'))
                    or (before['delay_ms'] is not None and after['delay_ms'] is not None
                        and before['delay_ms'] < after['delay_ms'])):
                changes[key].append(a['name'])
    return changes


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--profile', choices=('natural', 'flow'), default='flow')
    parser.add_argument('--json', action='store_true')
    parser.add_argument('--baseline', type=argparse.FileType('r', encoding='utf-8'))
    args = parser.parse_args()
    report = evaluate(cases(), args.profile)
    if args.baseline:
        try:
            report['comparison'] = compare(json.load(args.baseline), report)
        except (ValueError, KeyError, TypeError) as error:
            parser.error(f'incompatible baseline: {error}')
    if args.json:
        print(json.dumps(report, sort_keys=True))
    else:
        print(args.profile, len(report['rows']), 'cases; counts except virtual milliseconds')
        for group, stats in report['groups'].items():
            print(group, ' '.join(f'{k}={v}' for k, v in stats.items()))
        if args.baseline:
            print(report['comparison'])
    return int(bool(args.baseline and report['comparison']['regressions']))


if __name__ == '__main__':
    raise SystemExit(main())
