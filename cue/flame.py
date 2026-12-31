"""Flame graphs of the engine's own Python code, after Brendan Gregg's FlameGraph
(github.com/brendangregg/FlameGraph): which functions the time goes to, as one picture.

  python -m cue.tools flame                          sample text through the real pipeline
  python -m cue.tools flame --baseline OLD.folded    also colour what got slower (red) or faster (blue)
  python -m cue.tools flame --wav FILE.wav           a recording through the speech recognizer too

Needs nothing installed and works on Mac and Windows. The .folded files are in FlameGraph's own
format, so its scripts read them as well. Nothing here is imported by the running app.

How to read the numbers: a sample is weighted by the time since the previous one, because Python
only lets the sampler in between bytecodes. A long call into C (a regex, the recognizer) therefore
counts in full, against the Python line that made it. Threads that are waiting are left out.
"""
from __future__ import annotations

import asyncio
import json
import linecache
import sys
import threading
import time
from dataclasses import dataclass, field
from html import escape
from pathlib import Path
from typing import AsyncIterator, NamedTuple

from .config import ROOT, Config, load_config

LINE = "> "          # marks the extra top box that names the exact line inside Cue's own code
_WAITS = {("selectors.py", "select"), ("windows_events.py", "_poll"), ("threading.py", "wait"),
          ("threading.py", "join"), ("threading.py", "_wait_for_tstate_lock"),
          ("queue.py", "get"), ("thread.py", "_worker")}


class Row(NamedTuple):
    name: str
    self_us: int
    total_us: int


class Folded:
    """Call stacks (outermost first) -> microseconds."""

    def __init__(self) -> None:
        self.stacks: dict[tuple[str, ...], int] = {}

    @property
    def total(self) -> int:
        return sum(self.stacks.values())

    def add(self, stack: tuple[str, ...], us: int) -> None:
        key = tuple(s.replace(";", ",").replace("\n", " ") for s in stack)
        self.stacks[key] = self.stacks.get(key, 0) + us

    def text(self) -> str:
        return "".join(f"{';'.join(k)} {v}\n" for k, v in sorted(self.stacks.items()))

    @classmethod
    def parse(cls, text: str) -> "Folded":
        f = cls()
        for line in text.splitlines():
            stack, _, n = line.rpartition(" ")
            if stack:
                f.add(tuple(stack.split(";")), int(n))
        return f

    def without_lines(self) -> "Folded":
        f = Folded()
        for k, v in self.stacks.items():
            f.add(k[:-1] if k[-1].startswith(LINE) else k, v)
        return f

    def table(self) -> list[Row]:
        """Functions, most self time first."""
        own: dict[str, int] = {}
        total: dict[str, int] = {}
        for k, v in self.without_lines().stacks.items():
            own[k[-1]] = own.get(k[-1], 0) + v
            for name in set(k):
                total[name] = total.get(name, 0) + v
        return sorted((Row(n, own.get(n, 0), t) for n, t in total.items()),
                      key=lambda r: (-r.self_us, -r.total_us))

    def lines(self) -> list[tuple[str, int]]:
        out: dict[str, int] = {}
        for k, v in self.stacks.items():
            if k[-1].startswith(LINE):
                out[k[-1][len(LINE):]] = out.get(k[-1][len(LINE):], 0) + v
        return sorted(out.items(), key=lambda x: -x[1])


# ---------------------------------------------------------------- sampling
def _short(path: str) -> str:
    p = Path(path)
    try:
        rel = p.relative_to(ROOT)
        if ".venv" not in rel.parts:
            return rel.as_posix()
    except ValueError:
        pass
    return "/".join(p.parts[-2:])


class Sampler:
    """Samples every other thread's Python stack from a background thread."""

    def __init__(self, interval_ms: float = 1.0):
        self.folded = Folded()
        self.interval = interval_ms / 1000
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="flame-sampler", daemon=True)
        self._names: dict[object, tuple[str, bool]] = {}

    def __enter__(self) -> "Sampler":
        self._switch = sys.getswitchinterval()
        self._thread.start()
        return self

    def __exit__(self, *exc) -> None:
        self._stop.set()
        self._thread.join()
        sys.setswitchinterval(self._switch)

    def _run(self) -> None:
        me, last = threading.get_ident(), time.perf_counter()
        # Short, to get in quickly, and the same throughout: the program may take its turn back at
        # any moment, and with a long interval the sampler would then be locked out for that long.
        # Windows counts this wait in whole milliseconds, and a shorter one as no wait at all.
        sys.setswitchinterval(max(self.interval / 10, 0.001 if sys.platform == "win32" else 0))
        while not self._stop.is_set():
            time.sleep(self.interval)
            now = time.perf_counter()
            us = round((now - last) * 1e6)
            last = now
            for ident in sys._current_frames():
                if ident != me and (stack := self._stack(ident)):
                    self.folded.add(stack, us)

    def _stack(self, ident: int) -> tuple[str, ...] | None:
        while True:
            top = frame = sys._current_frames().get(ident)
            if top is None:              # the thread has ended
                return None
            code, codes, line = top.f_code, [], top.f_lineno
            while frame is not None:     # the whole stack first: naming a line reads its file,
                codes.append(frame.f_code)   # and the program runs on meanwhile
                frame = frame.f_back
            # If the program ran on during the reading, the stack may be cut off: read it again.
            # A call that is still running still has all its callers.
            if sys._current_frames().get(ident) is top:
                break
        if (Path(code.co_filename).name, code.co_name) in _WAITS:
            return None
        out = [self._name(c)[0] for c in reversed(codes)]
        if self._name(code)[1]:
            src = linecache.getline(code.co_filename, line).strip()
            out.append(f"{LINE}{_short(code.co_filename)}:{line}  {src}")
        return tuple(out)

    def _name(self, code) -> tuple[str, bool]:
        got = self._names.get(code)
        if got is None:
            where = _short(code.co_filename)
            got = self._names[code] = (f"{code.co_qualname} ({where})", where.startswith("cue/"))
        return got


# ---------------------------------------------------------------- the picture
@dataclass
class _Node:
    name: str
    us: int = 0
    kids: dict[str, "_Node"] = field(default_factory=dict)


def _tree(f: Folded) -> _Node:
    root = _Node("all")
    for stack, us in f.stacks.items():
        root.us += us
        n = root
        for name in stack:
            n = n.kids.setdefault(name, _Node(name))
            n.us += us
    return root


def _warm(name: str) -> str:
    h = sum((i + 1) * ord(c) for i, c in enumerate(name))
    if name.startswith(LINE):
        return f"rgb(250,{215 + h % 25},{120 + h % 40})"
    if "(cue/" in name:
        return f"rgb({225 + h % 30},{95 + h % 60},{40 + h % 30})"
    return f"rgb({205 + h % 25},{180 + h % 35},{150 + h % 35})"


def _delta(us: int, old: int, biggest: int) -> str:
    k = round(200 * min(1.0, abs(us - old) / biggest)) if biggest else 0
    return f"rgb(255,{235 - k},{235 - k})" if us >= old else f"rgb({235 - k},{235 - k},255)"


_JS = """
var W=%d,P=10,C=6.7,gs=[].slice.call(document.querySelectorAll('g[data-n]')),
info=document.getElementById('info'),found=document.getElementById('found');
function lay(x0,w0,d0){gs.forEach(function(g){var x=+g.dataset.x,w=+g.dataset.w,d=+g.dataset.d,
under=d<d0&&x<=x0+1e-9&&x+w>=x0+w0-1e-9,a=under?0:(x-x0)/w0,b=under?1:w/w0,
on=under||(d>=d0&&x>=x0-1e-9&&x+w<=x0+w0+1e-9);g.style.display=on?'':'none';if(!on)return;
var px=P+a*(W-2*P),pw=b*(W-2*P),r=g.querySelector('rect'),t=g.querySelector('text'),n=g.dataset.n,
c=Math.floor((pw-6)/C);r.setAttribute('x',px);r.setAttribute('width',Math.max(pw-.5,.3));
t.setAttribute('x',px+3);t.textContent=c<3?'':n.length<=c?n:n.slice(0,c-2)+'..';
g.style.opacity=under?.55:1})}
gs.forEach(function(g){g.onclick=function(){lay(+g.dataset.x,+g.dataset.w,+g.dataset.d)};
g.onmouseover=function(){info.textContent=g.querySelector('title').textContent}});
document.getElementById('reset').onclick=function(){lay(0,1,0)};
document.getElementById('search').onclick=function(){var q=prompt('Find a function (regular expression):');
if(q===null)return;var re=q&&new RegExp(q,'i'),hit=[];gs.forEach(function(g){
var m=re&&re.test(g.dataset.n);g.querySelector('rect').style.fill=m?'rgb(210,60,230)':'';
if(m)hit.push([+g.dataset.x,+g.dataset.x+ +g.dataset.w])});hit.sort(function(a,b){return a[0]-b[0]});
var s=0,e=0;hit.forEach(function(h){if(h[1]>e){s+=h[1]-Math.max(h[0],e);e=h[1]}});
found.textContent=q?'found: '+(100*s).toFixed(1)+'%%':''};
"""


def render_svg(f: Folded, title: str = "Cue engine", before: Folded | None = None,
               width: int = 1200, min_px: float = 0.3) -> str:
    """One self-contained SVG: click a box to zoom, Search to highlight, hover for the numbers."""
    if before is not None:      # line numbers move between versions, so compare whole functions
        f, before = f.without_lines(), before.without_lines()
    root, row, top, pad = _tree(f), 17, 56, 10
    old_root = _tree(before) if before is not None else None
    boxes: list[tuple[_Node, float, int, int]] = []        # node, start, depth, time before

    def walk(n: _Node, x: float, depth: int, old: _Node | None) -> None:
        if not root.us or n.us / root.us * (width - 2 * pad) < min_px:
            return
        boxes.append((n, x, depth, old.us if old else 0))
        for k in sorted(n.kids.values(), key=lambda k: k.name):
            walk(k, x, depth + 1, old.kids.get(k.name) if old else None)
            x += k.us / root.us

    walk(root, 0.0, 0, old_root)
    deepest = max((b[2] for b in boxes), default=0)
    height = top + (deepest + 1) * row + 34
    biggest = max((abs(n.us - old) for n, _x, _d, old in boxes), default=0)
    out = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" width="{width}" '
           f'height="{height}" font-family="Menlo,Consolas,monospace" font-size="11">',
           "<style>g[data-n]{cursor:pointer}g[data-n]:hover rect{stroke:#000}text{pointer-events:none}"
           ".b{cursor:pointer;pointer-events:all;fill:#06c}</style>",
           '<rect width="100%" height="100%" fill="#fffdf5"/>',
           f'<text x="{width / 2}" y="22" text-anchor="middle" font-size="16">{escape(title)}</text>',
           '<text id="reset" class="b" x="10" y="22">Reset zoom</text>',
           f'<text id="search" class="b" x="{width - 10}" y="22" text-anchor="end">Search</text>',
           f'<text id="found" x="{width - 10}" y="42" text-anchor="end"></text>',
           f'<text id="info" x="10" y="{height - 10}"></text>']
    for n, x, depth, old in boxes:
        w = n.us / root.us
        tip = f"{n.name}: {n.us / 1000:,.1f} ms, {100 * w:.1f}%"
        if before is not None:
            tip += f" (before: {old / 1000:,.1f} ms)"
        px, pw = pad + x * (width - 2 * pad), w * (width - 2 * pad)
        chars = int((pw - 6) / 6.7)
        label = "" if chars < 3 else n.name if len(n.name) <= chars else n.name[:chars - 2] + ".."
        y = top + (deepest - depth) * row
        fill = _warm(n.name) if before is None else _delta(n.us, old, biggest)
        out.append(f'<g data-n="{escape(n.name)}" data-x="{x:.7f}" data-w="{w:.7f}" data-d="{depth}">'
                   f'<title>{escape(tip)}</title><rect x="{px:.2f}" y="{y}" width="{max(pw - .5, .3):.2f}" '
                   f'height="{row - 1}" rx="1" fill="{fill}"/>'
                   f'<text x="{px + 3:.2f}" y="{y + 12}">{escape(label)}</text></g>')
    out.append(f"<script><![CDATA[{_JS % width}]]></script></svg>")
    return "\n".join(out)


# ---------------------------------------------------------------- the workload
# Stand-in translations, so a run needs no model and measures only Cue's code. Written for this
# file; about the length and vocabulary of the real ones.
_ZH = ["所以聖徒們，我們今天早上需要看見，", "召會生活不是我們只在主日做的一件事。",
       "主把我們從罪中拯救出來，也把我們帶進基督的身體裡，", "一位弟兄邀請我到他家裡吃晚飯，",
       "我從來沒有看過人那樣彼此相愛。", "神的經綸乃是要把祂自己分賜到我們裡面，",
       "我們需要天天禱讀主的話，", "並且憑著那靈而行，不是靠自己努力。",
       "如果你把一塊炭從火裡拿出來，單獨放著，", "過不了多久它就會熄滅。"]


class CannedTranslator:
    """Streams a prepared Chinese phrase, two characters at a time like the real model."""

    name = "canned"

    async def warmup(self) -> None:
        return None

    async def stream(self, req) -> AsyncIterator[str]:
        from .chinese import tw2sp
        if clear := getattr(tw2sp, "cache_clear", None):
            clear()                  # real translations are new text: don't let repeats look free
        text = _ZH[sum(map(ord, req.new_text)) % len(_ZH)]
        for i in range(0, len(text), 2):
            yield text[i:i + 2]
            await asyncio.sleep(0)


@dataclass
class Run:
    folded: Folded | None = None
    fragments: int = 0
    deltas: int = 0
    asr_us: list[float] = field(default_factory=list)     # each update from the recognizer
    send_us: list[float] = field(default_factory=list)    # each piece of translation shown


def _timed(fn, into: list[float]):
    def call(*a, **kw):
        t = time.perf_counter()
        try:
            return fn(*a, **kw)
        finally:
            into.append((time.perf_counter() - t) * 1e6)
    return call


async def _drive(cfg: Config, ctx, translator, events, run: Run, timed: bool) -> None:
    from .pipeline import Hub, Pipeline
    hub = Hub()
    pipe = Pipeline(cfg, ctx, translator, hub)
    if timed:
        pipe.on_asr = _timed(pipe.on_asr, run.asr_us)
        pipe._send = _timed(pipe._send, run.send_us)
    q = hub.subscribe(maxsize=0)

    async def screen() -> None:      # what the server does for each connected screen
        while True:
            ev = await q.get()
            json.dumps(ev, separators=(",", ":"), ensure_ascii=False)
            run.fragments += ev["type"] == "segment"
            run.deltas += ev["type"] == "delta" and not ev["done"]
            q.task_done()

    task = asyncio.create_task(screen())
    await pipe.run(events)
    await pipe.drain()
    await q.join()
    task.cancel()


async def run_text(rounds: int = 20, sample: bool = False, max_words: int | None = None,
                   packs: Path | None = None) -> Run:
    """The sample sermon through the real pipeline, as fast as it goes. sample=True takes the
    flame graph; otherwise each step is timed (separately, so neither disturbs the other)."""
    from .asr.sources import ReplaySource
    from .context.store import ContextStore
    cfg = load_config()
    cfg.targets = ["zh"]
    ctx = ContextStore(packs or cfg.path(cfg.packs_dir))
    text = (ROOT / "samples" / "sermon_en.txt").read_text(encoding="utf-8")
    if max_words:
        text = " ".join(text.split()[:max_words])
    run, sampler = Run(), Sampler() if sample else None
    if sampler:
        sampler.__enter__()
    try:
        for _ in range(rounds):
            await _drive(cfg, ctx, CannedTranslator(), ReplaySource(text, speed=1e9).events(), run,
                         timed=not sample)
    finally:
        if sampler:
            sampler.__exit__()
            run.folded = sampler.folded
    return run


async def run_wav(wav: str, translate: bool) -> Run:
    """A recording through the recognizer and the pipeline, unpaced."""
    from .asr.sources import AudioASRSource, SherpaEngine, wav_chunks
    from .context.store import ContextStore
    from .translate.backends import make_translator
    cfg = load_config()
    ctx = ContextStore(cfg.path(cfg.packs_dir))
    tr = make_translator(cfg, ctx) if translate else CannedTranslator()
    await tr.warmup()
    eng = SherpaEngine(cfg.path(cfg.asr_model_dir), cfg.asr_threads, cfg.asr_provider)
    src = AudioASRSource(eng, lambda stop: wav_chunks(wav, pace=False), cfg.endpoint_ms,
                         cfg.max_utterance_s)
    run = Run()
    with Sampler() as s:
        await _drive(cfg, ctx, tr, src.events(), run, timed=False)
    run.folded = s.folded
    return run


# ---------------------------------------------------------------- the command
def _pcts(name: str, us: list[float]) -> str:
    xs = sorted(us)
    at = lambda p: xs[min(len(xs) - 1, int(p * len(xs)))] / 1000
    return f"  {name:<34} p50 {at(.5):7.3f} ms   p99 {at(.99):7.3f} ms   worst {xs[-1] / 1000:7.3f} ms"


def main(out: str, rounds: int, wav: str | None, translate: bool, baseline: str | None) -> None:
    old = Folded.parse(Path(baseline).read_text(encoding="utf-8")) if baseline else None
    if wav:
        run = asyncio.run(run_wav(wav, translate))
    else:
        steps = asyncio.run(run_text(rounds))
        run = asyncio.run(run_text(rounds, sample=True))
        print(f"Time Cue's own code adds, {rounds} rounds of the sample sermon:")
        print(_pcts("speech update (on_asr)", steps.asr_us))
        print(_pcts("piece of translation (_send)", steps.send_us))
    f = run.folded
    print(f"\n{f.total / 1000:,.0f} ms sampled, {run.fragments} fragments\n\nFunctions by own time:")
    for r in f.table()[:12]:
        print(f"  {100 * r.self_us / f.total:5.1f}% own  {100 * r.total_us / f.total:5.1f}% with calls  {r.name}")
    print("\nHottest lines in Cue:")
    for name, us in f.lines()[:10]:
        print(f"  {100 * us / f.total:5.1f}%  {name[:120]}")
    d = Path(out)
    d.mkdir(parents=True, exist_ok=True)
    stem = d / time.strftime("flame-%Y%m%d-%H%M%S")
    stem.with_suffix(".folded").write_text(f.text(), encoding="utf-8")
    stem.with_suffix(".svg").write_text(render_svg(f), encoding="utf-8")
    print(f"\nFlame graph (open in a browser): {stem.with_suffix('.svg')}\n"
          f"Stacks (for --baseline):         {stem.with_suffix('.folded')}")
    if old is not None:
        p = stem.with_name(stem.name + "-diff.svg")
        p.write_text(render_svg(f, "Cue engine: red slower, blue faster", before=old), encoding="utf-8")
        print(f"Compared with the baseline:      {p}")
