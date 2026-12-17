"""ASR events -> committed fragments -> parallel streaming translations -> interpreter screens."""
from __future__ import annotations

import asyncio
import statistics
import time
from collections import deque
from dataclasses import dataclass, field
from typing import AsyncIterator

from .asr.sources import ASREvent
from .chinese import tw2sp
from .config import Config
from .context.scripture import Ref, ScriptureStore, preload_chapters, scan_refs
from .context.store import ContextStore
from .segmenter import PROFILES, Segmenter
from .translate.backends import Translator
from .translate.prompts import TranslateRequest


# ---------------------------------------------------------------- fan-out to screens
class Hub:
    """Broadcasts events to every connected screen and keeps recent state for late joiners."""

    def __init__(self, keep: int = 40):
        self.clients: set[asyncio.Queue] = set()
        self.segments: dict[int, dict] = {}
        self.order: deque[int] = deque()
        self.keep = keep
        self.partial = ""
        self.scripture: dict | None = None

    def subscribe(self, maxsize: int = 500) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue(maxsize=maxsize)
        self.clients.add(q)
        return q

    def unsubscribe(self, q: asyncio.Queue) -> None:
        self.clients.discard(q)

    def snapshot(self) -> dict:
        return {"type": "snapshot", "segments": [self.segments[i] for i in self.order],
                "partial": self.partial, "scripture": self.scripture}

    def _remember(self, ev: dict) -> None:
        t = ev["type"]
        if t == "segment":
            self.segments[ev["id"]] = {"id": ev["id"], "src": ev["src"], "out": {}}
            self.order.append(ev["id"])
            while len(self.order) > self.keep:
                self.segments.pop(self.order.popleft(), None)
        elif t == "delta" and ev["id"] in self.segments:
            self.segments[ev["id"]]["out"][ev["target"]] = {
                k: ev[k] for k in ("text", "hans", "done", "error") if k in ev}
        elif t == "partial":
            self.partial = ev["text"]
        elif t == "scripture":
            self.scripture = ev
        elif t == "clear":
            self.segments.clear()
            self.order.clear()
            self.partial, self.scripture = "", None

    def publish(self, ev: dict) -> None:
        self._remember(ev)
        for q in list(self.clients):
            try:
                q.put_nowait(ev)
            except asyncio.QueueFull:   # a stalled screen must never slow the pipeline
                try:
                    q.get_nowait()
                    q.put_nowait(ev)
                except Exception:
                    pass


# ---------------------------------------------------------------- pipeline
@dataclass
class Seg:
    id: int
    src: str
    t_commit: float
    out: dict[str, str] = field(default_factory=dict)
    done: dict[str, bool] = field(default_factory=dict)


class Pipeline:
    def __init__(self, cfg: Config, ctx: ContextStore, translator: Translator, hub: Hub,
                 scripture: ScriptureStore | None = None, clock=time.monotonic):
        self.cfg, self.ctx, self.translator, self.hub = cfg, ctx, translator, hub
        self.scripture = scripture
        self.clock = clock
        self.seg = Segmenter(cfg.profile)
        self.next_id = 1
        self.history: deque[Seg] = deque(maxlen=12)
        # last few fragments, so a reference split across them ("Romans chapter | 8 verse 2")
        # is still caught
        self.recent_src: deque[str] = deque(maxlen=3)
        self.recent_refs: dict[str, float] = {}
        self.open_ref: Ref | None = None
        self.preloaded: dict[str, float] = {}   # chapter url -> when the screens were told   # passage open now, for follow-ups like "verse 18"
        self.metrics: deque[dict] = deque(maxlen=200)
        self.tasks: set[asyncio.Task] = set()
        self._hans_ver, self._hans_over = -1, []

    # ---- public ----
    def set_profile(self, name: str) -> None:
        if name not in PROFILES:
            raise ValueError(name)
        self.cfg.profile = name
        self.seg.set_profile(name)

    def clear(self) -> None:
        self.seg = Segmenter(self.cfg.profile)
        self.history.clear()
        self.recent_src.clear()
        self.recent_refs.clear()
        self.open_ref = None
        self.preloaded.clear()
        self.hub.publish({"type": "clear"})

    async def run(self, events: AsyncIterator[ASREvent]) -> None:
        ticker = asyncio.create_task(self._ticker())
        try:
            async for ev in events:
                self.on_asr(ev)
        finally:
            ticker.cancel()
            for frag in self.seg.finish():
                self._commit(frag)
            self._publish_partial()

    def on_asr(self, ev: ASREvent) -> None:
        frags = self.seg.feed(self.ctx.fix_asr(ev.text), self.clock())
        if ev.final:
            frags += self.seg.finish()
        for f in frags:
            self._commit(f)
        self._publish_partial()

    async def drain(self) -> None:
        while self.tasks:
            await asyncio.gather(*list(self.tasks), return_exceptions=True)

    def summary(self) -> dict:
        firsts = [m["first_ms"] for m in self.metrics if m.get("first_ms") is not None]
        totals = [m["total_ms"] for m in self.metrics if m.get("total_ms") is not None]

        def pct(xs, p):
            if not xs:
                return None
            xs = sorted(xs)
            return round(xs[min(len(xs) - 1, int(p * len(xs)))])

        return {"n": len(firsts), "first_p50_ms": pct(firsts, 0.5), "first_p90_ms": pct(firsts, 0.9),
                "total_p50_ms": pct(totals, 0.5),
                "avg_words": round(statistics.mean(m["words"] for m in self.metrics), 1)
                if self.metrics else None,
                "profile": self.cfg.profile}

    # ---- internals ----
    async def _ticker(self) -> None:
        while True:
            await asyncio.sleep(0.1)
            for f in self.seg.tick(self.clock()):
                self._commit(f)
                self._publish_partial()

    def _publish_partial(self) -> None:
        tail = self.seg.tail
        if tail != self.hub.partial:
            self.hub.publish({"type": "partial", "text": tail})
            self._preload_hint(tail)

    def _preload_hint(self, tail: str) -> None:
        """Tell the screens to start loading a chapter as soon as "Romans 8" is heard, before
        the phrase (and its verse number) is finished: the publisher's page takes ~2.5 s."""
        if not tail:
            return
        text = " ".join([*self.recent_src, tail])
        now = self.clock()
        urls = []
        for r in preload_chapters(text, self.open_ref):
            u = r.chapter_url
            if now - self.preloaded.get(u, -1e9) > 120:
                self.preloaded[u] = now
                urls.append(u)
        if urls:
            self.hub.publish({"type": "scripture_preload", "urls": urls})

    def _hans(self, text: str) -> str:
        if self._hans_ver != self.ctx.version:
            self._hans_over, self._hans_ver = self.ctx.hans_overrides(), self.ctx.version
        out = tw2sp(text)
        for auto, preferred in self._hans_over:
            out = out.replace(auto, preferred)
        return out

    def _passage_ref(self) -> Ref | None:
        """The service's scripture reading (set on /context), as the default open passage."""
        p = getattr(self.ctx.session, "passage", "") or ""
        refs = scan_refs(p)[0] if p else []
        return refs[0] if refs else None

    def _refs(self, refs: list[Ref]) -> list[Ref]:
        now = self.clock()
        new = []
        for r in refs:
            if now - self.recent_refs.get(r.key, -1e9) > 30:
                new.append(r)
            self.recent_refs[r.key] = now
        return new

    def _commit(self, src: str) -> None:
        src = src.strip()
        if not src:
            return
        seg = Seg(self.next_id, src, self.clock())
        self.next_id += 1
        prev = list(self.history)
        self.history.append(seg)
        self.hub.publish({"type": "segment", "id": seg.id, "src": src})

        # scripture: scan the last few fragments so "Romans chapter 8 | verse 2" is still caught
        old = " ".join(self.recent_src)
        old = old + " " if old else ""
        self.recent_src.append(src)
        all_refs, self.open_ref = scan_refs(old + src, self.open_ref or self._passage_ref(),
                                            new_from=len(old))
        for r in self._refs(all_refs):
            ev = {"type": "scripture", "ref": r.key, "id": seg.id, "url": r.url,
                  "near": [n.url for n in r.neighbours()],
                  "zh": {"text": r.short(False), "hans": r.short(True)}}
            if self.scripture is not None and (verse := self.scripture.lookup(r)):
                ev["verse"] = verse
            self.hub.publish(ev)

        hits = self.ctx.hits(" ".join([prev[-1].src, src]) if prev else src)
        session = self.ctx.session.block()
        for target in self.cfg.targets:
            recent = [(s.src, s.out.get(target, "")) for s in prev[-self.cfg.history_pairs:]
                      if s.out.get(target)]
            hints = [f"{r.key} → {r.zh(False)}" for r in all_refs] if target == "zh" else []
            req = TranslateRequest(target=target, new_text=src, recent=recent, hits=hits,
                                   ref_hints=hints, session_block=session)
            task = asyncio.create_task(self._translate(seg, req))
            self.tasks.add(task)
            task.add_done_callback(self.tasks.discard)

    async def _translate(self, seg: Seg, req: TranslateRequest) -> None:
        target = req.target
        out, first = "", None
        try:
            async for delta in self.translator.stream(req):
                if first is None:
                    first = self.clock()
                out += delta
                seg.out[target] = out
                self._send(seg.id, target, out, done=False)
            seg.out[target] = out.strip()
            seg.done[target] = True
            self._send(seg.id, target, seg.out[target], done=True)
        except asyncio.CancelledError:
            raise
        except Exception as e:
            print(f"[translate] segment {seg.id} {target}: {e!r}")
            seg.done[target] = True
            self._send(seg.id, target, out, done=True, error=type(e).__name__)
        finally:
            end = self.clock()
            self.metrics.append({
                "id": seg.id, "target": target, "words": len(seg.src.split()),
                "first_ms": (first - seg.t_commit) * 1000 if first else None,
                "total_ms": (end - seg.t_commit) * 1000,
            })

    def _send(self, sid: int, target: str, text: str, done: bool, error: str | None = None) -> None:
        ev = {"type": "delta", "id": sid, "target": target, "text": text, "done": done}
        if target == "zh":
            ev["hans"] = self._hans(text)
        if error:
            ev["error"] = error
        self.hub.publish(ev)
