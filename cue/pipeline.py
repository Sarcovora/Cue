"""ASR events -> committed fragments -> parallel streaming translations -> interpreter screens."""
from __future__ import annotations

import asyncio
import re
import statistics
import time
from collections import deque
from dataclasses import dataclass, field
from typing import AsyncIterator

from .asr.sources import ASREvent
from .chinese import tw2sp
from .config import Config
from .context.scripture import (Ref, ScriptureStore, normalize_spelled_numbers,
                                preload_chapters, scan_refs)
from .context.store import ContextStore
from .flow import MIN_WORDS, Agreement, FlowWords
from .segmenter import PROFILES, Segmenter, is_sentence_end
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
            if "src" in ev:                       # flow: the line's English grows too
                self.segments[ev["id"]]["src"] = ev["src"]
            self.segments[ev["id"]]["out"][ev["target"]] = {
                k: ev[k] for k in ("text", "hans", "done", "error") if k in ev}
        elif t == "partial":
            self.partial = ev["text"]
        elif t == "scripture":
            self.scripture = ev
        elif t == "scripture_clear":
            self.scripture = None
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


@dataclass
class _RefStart:
    recent: tuple[str, ...]
    context: Ref | None
    displayed: dict | None
    citation: tuple[tuple[str, ...], float] | None


@dataclass
class _PendingRef:
    ref: Ref
    sid: int
    deadline: float | None  # None: wait for a connector to complete, not a number timeout.
    end: int


class _Flow:
    """The open sentence of one target language (pace "flow", see cue/flow.py)."""

    def __init__(self, pipe: "Pipeline", target: str, lines: dict[int, Seg]):
        self.pipe, self.target = pipe, target
        self.lines = lines                # sentence number -> its line on screen, for all languages
        self.words = FlowWords()
        self.ref_context = pipe.open_ref  # navigation can be several sentences ahead
        self.index = 0                    # of the open sentence
        self.open()
        self.dirty = self.pause = self.stop = False
        self.task: asyncio.Task | None = None

    def open(self) -> None:
        self.agree, self.sent = Agreement(self.pipe.seg.profile.flow or 3), 0

    def kick(self, pause: bool = False, stop: bool = False) -> None:
        """There is something new. While a translation runs, updates only add up to one more."""
        self.dirty, self.pause, self.stop = True, self.pause or pause, self.stop or stop
        if self.task is None or self.task.done():
            self.task = asyncio.create_task(self._work())
            self.pipe.tasks.add(self.task)
            self.task.add_done_callback(self.pipe.tasks.discard)

    async def _work(self) -> None:
        while self.dirty:
            self.dirty = False
            pause, stop, self.pause, self.stop = self.pause, self.stop, False, False
            while True:
                text, closed = self.words.next(self.sent)
                last = stop and not closed
                if text and (closed or pause or last or len(text.split()) >= MIN_WORDS):
                    await self._translate(text, closed or last, pause)
                if not closed:
                    break

    async def _translate(self, text: str, close: bool, pause: bool) -> None:
        pipe, n, t0 = self.pipe, len(text.split()), self.pipe.clock()
        ended = close and is_sentence_end(text.split()[-1])
        error = None
        try:
            req = pipe.flow_request(self, text, close=close)
            more = await pipe.translator.draft(req, self.agree.shown, ended)
            self.agree.update(self.agree.shown + more, ended, pause or close)
        except asyncio.CancelledError:
            raise
        except Exception as e:
            error = type(e).__name__
            print(f"[translate] sentence {self.index} {self.target}: {e!r}")
        ms = (pipe.clock() - t0) * 1000
        pipe.metrics.append(m := {"id": self.index, "target": self.target, "words": max(n - self.sent, 0),
                             "first_ms": ms, "total_ms": ms})
        pipe.on_call(m)
        self.sent = n
        if self.agree.shown or (error and close):
            pipe.flow_show(self, text, close, error if close else None)
        if close:
            self.words.close(n)
            self.index += 1
            self.open()
        pipe._publish_partial()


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
        self.last_citation: tuple[tuple[str, ...], float] | None = None
        self.open_ref: Ref | None = None
        self.preloaded: dict[str, float] = {}   # chapter url -> when the screens were told   # passage open now, for follow-ups like "verse 18"
        self.metrics: deque[dict] = deque(maxlen=200)
        self.tasks: set[asyncio.Task] = set()
        self._hans_ver, self._hans_over = -1, []
        self.on_call = lambda metrics: None      # for the testbench
        self._new_flow()

    # ---- the flow pace ----
    def _new_flow(self) -> None:
        self.flows: list[_Flow] | None = None      # None: phrases are being translated instead
        self._paused = 0.0                         # the last change after which a pause was handled
        self._ref_start: _RefStart | None = None
        self._before_number: Ref | None = None
        self._pending_ref: _PendingRef | None = None
        self._ref_sid = 0
        self._ref_keys: list[tuple[str, ...]] = []
        self._ref_cuts: list[int] = []
        self._ref_pauses: tuple[int, ...] = ()

    def _choose(self) -> None:
        """Follow the pace set, and whether the model can do it, from one update to the next."""
        want = self.seg.profile.flow and getattr(self.translator, "can_flow", lambda: False)()
        if want and self.flows is None:
            lines: dict[int, Seg] = {}
            self.flows = [_Flow(self, t, lines) for t in self.cfg.targets]
            for f in self.flows:
                f.words.start_at(self.seg.words, self.seg.committed)
        elif not want and self.flows is not None:
            for f in self.flows:                    # they finish what was said until now
                f.kick(stop=True)
            self.flows = None
            for src in self.seg.finish_words():
                self._find_refs(src, self.next_id)

    def flow_request(self, f: _Flow, text: str, *, close: bool = False) -> TranslateRequest:
        recent = [(s.src, s.out[f.target]) for s in list(self.history)
                  if s.done.get(f.target) and s.out.get(f.target)][-self.cfg.history_pairs:]
        refs = []
        if f.target == "zh":
            refs, context = scan_refs(f.words.reference_text(text), f.ref_context or self._passage_ref(),
                                      pause_before=f.words.pause_before)
            if close and refs:  # drafts re-read the sentence from its original context
                f.ref_context = context
        return TranslateRequest(target=f.target, new_text=text, recent=recent, hits=self.ctx.hits(text),
                                ref_hints=[f"{r.key} → {r.zh(False)}" for r in refs],
                                session_block=self.ctx.session.block())

    def flow_show(self, f: _Flow, src: str, done: bool, error: str | None) -> None:
        line = f.lines.get(f.index)
        if line is None:
            line = f.lines[f.index] = Seg(self.next_id, src, self.clock())
            self.next_id += 1
            self.history.append(line)
            self.hub.publish({"type": "segment", "id": line.id, "src": src})
        line.src, line.out[f.target], line.done[f.target] = src, f.agree.shown, done
        self._send(line.id, f.target, f.agree.shown, done, error, src=src)

    # ---- public ----
    def set_profile(self, name: str) -> None:
        if name not in PROFILES:
            raise ValueError(name)
        self.cfg.profile = name
        self.seg.set_profile(name)

    def clear(self) -> None:
        self.seg = Segmenter(self.cfg.profile)
        for f in self.flows or []:
            if f.task:
                f.task.cancel()
        self._new_flow()
        self.history.clear()
        self.recent_src.clear()
        self.last_citation = None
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
            self._finish_utterance(" ".join(self.seg.words), [])
            for f in self.flows or []:
                f.kick(stop=True)
            self._publish_partial()

    def on_asr(self, ev: ASREvent) -> None:
        self._choose()
        text = self.ctx.fix_asr(ev.text)
        # Word positions belong to this hypothesis, not the previous update.
        pauses = ev.pause_before if text.split() == ev.text.split() else ()
        self._ref_pauses = pauses
        frags = self.seg.feed(text, self.clock())
        if ev.final:
            self._finish_utterance(text, frags)
        else:
            for frag in frags:
                self._heard(frag)
        for f in self.flows or []:
            f.words.feed(text, ev.final, pauses)
            f.kick()
        self._publish_partial()

    def _finish_utterance(self, text: str, frags: list[str]) -> None:
        # Even a final-only update can contain several translation cuts.
        for frag in frags + self.seg.finish():
            self._heard(frag, publish=False)
        if self._ref_start is not None:
            self._final_refs(text)
        self._reset_refs()

    async def drain(self) -> None:
        self._release_ref()
        while self.tasks:
            await asyncio.gather(*list(self.tasks), return_exceptions=True)
            await asyncio.sleep(0)      # finished tasks leave the set in a callback: let it run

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
            self.tick()

    def tick(self) -> None:
        """Has the speaker paused?"""
        for frag in self.seg.tick(self.clock()):
            self._heard(frag)
            self._publish_partial()
        if (self._pending_ref and self._pending_ref.deadline is not None
                and self.clock() >= self._pending_ref.deadline):
            self._release_ref()
        since = self.seg.last_change
        if self.flows and since != self._paused and self.clock() - since >= self.seg.profile.silence_ms / 1000:
            self._paused = since                # show everything said, once per pause
            for f in self.flows:
                f.kick(pause=True)

    def _publish_partial(self) -> None:
        tail = self.seg.tail
        if self.flows:                       # what has been said since the line was last extended
            tail = " ".join(self.flows[0].words.pending[self.flows[0].sent if self.flows[0].agree.shown else 0:])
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
            # Suppress adjacent echoes, not a return after a different passage.
            last = self.last_citation
            if last is None or last[0] != r.display_key or now - last[1] > 30:
                new.append(r)
                self.last_citation = (r.display_key, now)
        return new

    def _heard(self, src: str, *, publish: bool = True) -> None:
        """A phrase is complete: translate it, or in flow (which has its own way) only look for references."""
        if self.flows is None:
            self._commit(src, publish=publish)
        elif src.strip():
            self._find_refs(src.strip(), self.next_id, publish=publish)

    def _commit(self, src: str, *, publish: bool = True) -> None:
        src = src.strip()
        if not src:
            return
        seg = Seg(self.next_id, src, self.clock())
        self.next_id += 1
        prev = list(self.history)
        self.history.append(seg)
        self.hub.publish({"type": "segment", "id": seg.id, "src": src})

        all_refs = self._find_refs(src, seg.id, publish=publish)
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

    def _find_refs(self, src: str, sid: int, *, publish: bool = True) -> list[Ref]:
        """Tells the screens about new scripture references. Scans the last few fragments, so that
        "Romans chapter 8 | verse 2" is still caught."""
        if self._ref_start is None:
            self._ref_start = _RefStart(tuple(self.recent_src), self.open_ref,
                                        self.hub.scripture, self.last_citation)
        start = self._ref_cuts[-1] if self._ref_cuts else 0
        end = start + len(src.split())
        self._ref_cuts.append(end)
        self._ref_sid = sid
        if not publish and self.flows is not None:
            return []  # Flow finals use the whole utterance; only phrase translation needs hints.
        old = " ".join(self.recent_src)
        if old:
            old += " " if start else "\n"
        offset = len(old.split()) - start
        current = context = self.open_ref or self._passage_ref()
        # A split number cannot supply its own preceding chapter context.
        if (start and context and context.v1 is None and self.recent_src
                and self._extendible(self.recent_src[-1], context)
                and re.fullmatch(r"[1-9]\W*", normalize_spelled_numbers(src.split()[0]))):
            context = self._before_number
        self.recent_src.append(src)
        all_refs, after = scan_refs(old + src, context, new_from=len(old),
                                    pause_before=self._pauses_at(offset))
        self._before_number = all_refs[-2] if len(all_refs) > 1 else context
        self.open_ref = after if all_refs else current
        if publish:
            ready = all_refs
            if pending := self._pending_ref:
                # A cut may bisect a spoken number. Re-read the committed prefix.
                refs, self.open_ref = self._utterance_refs(self.seg.words[:end])
                ready = self._unheard_refs(refs)
                if ready and ready[0] == pending.ref and self._unit_follows(pending):
                    # Mixed ASR forms ("20 one") may still be awaiting a rewrite.
                    ready = ready[1:]
                    if not ready:
                        return all_refs
                self._pending_ref = None
            # A dangling connector needs more words, not a longer silence.
            if ready and self._unfinished_ref(self.seg.words, ready[-1], end):
                self._pending_ref = _PendingRef(ready[-1], sid, None, end)
                ready = ready[:-1]
            elif ready and self._extendible(src, ready[-1]):
                self._pending_ref = _PendingRef(ready[-1], sid, self.clock() + .45, end)
                ready = ready[:-1]
            self._ref_keys.extend(r.display_key for r in ready)
            self._publish_refs(ready, sid)
        return all_refs

    @staticmethod
    def _unfinished_ref(words: list[str], ref: Ref, end: int) -> bool:
        # A comma can commit the chapter before the already heard word "verse".
        if end < len(words) and re.fullmatch(r'(?:verses?|to|through|thru)\W*', words[end], re.I):
            end += 1
        tail = normalize_spelled_numbers(' '.join(words[max(0, end - 6):end]))
        if ref.v1 is None:
            return bool(re.search(rf'\b{ref.chapter},?\s+verses?\W*$', tail, re.I))
        # A descending endpoint like 3:30 to 4 can still acquire a pm marker.
        # Never hold a valid verse range, even if it ends in a clock hour.
        return ref.v2 is None and bool(re.search(
            rf'\b{ref.v1}\s*(?:to|through|thru|[-–—])\s*(?:verses?|1[0-2]|0?[1-9])?\W*$', tail, re.I))

    @staticmethod
    def _extendible(src: str, ref: Ref) -> bool:
        number = ref.v2 or ref.v1 or ref.chapter
        psalm_prefix = ref.book == "Psalms" and ref.v1 is None and number in (1, 120, 130, 140, 150)
        if not psalm_prefix and number not in range(20, 100, 10):
            return False
        return bool(re.search(rf"\b{number}\W*$", normalize_spelled_numbers(src)))

    def _unit_follows(self, pending: _PendingRef) -> bool:
        if pending.deadline is None:
            return False
        following = self.seg.words[pending.end:pending.end + 1]
        return bool(following and re.fullmatch(r"[1-9]\W*", normalize_spelled_numbers(following[0])))

    def _release_ref(self) -> None:
        if self._pending_ref and not self._unit_follows(self._pending_ref):
            ref, sid = self._pending_ref.ref, self._pending_ref.sid
            # Even an uncommitted tail can disprove a tentative number.
            if self._unfinished_ref(self.seg.words, ref, len(self.seg.words)):
                return
            refs, _ = self._utterance_refs(self.seg.words)
            ready = self._unheard_refs(refs)
            if not ready or ready[0] != ref:
                return
            self._pending_ref = None
            self._ref_keys.append(ref.display_key)
            self._publish_refs([ref], sid)

    def _reset_refs(self) -> None:
        self._before_number = None
        self._ref_pauses = ()
        self._pending_ref = None
        self._ref_start = None
        self._ref_cuts.clear()
        self._ref_keys.clear()

    def _pauses_at(self, offset: int) -> tuple[int, ...]:
        return tuple(i + offset for i in self._ref_pauses if i + offset >= 0)

    def _utterance_refs(self, words: list[str]) -> tuple[list[Ref], Ref | None]:
        assert self._ref_start is not None
        prior = self._ref_start.recent
        old = " ".join(prior) + "\n" if prior else ""
        return scan_refs(old + " ".join(words), self._ref_start.context or self._passage_ref(),
                         new_from=len(old), pause_before=self._pauses_at(len(old.split())))

    def _final_refs(self, text: str) -> None:
        # Translation cannot un-say a committed word. Scripture can use the
        # recognizer's complete final, including edits behind that cursor.
        assert self._ref_start is not None
        before = self._ref_start
        prior = before.recent
        words = text.split()
        refs, self.open_ref = self._utterance_refs(words)
        self.recent_src.clear()
        self.recent_src.extend(prior)
        start = 0
        for end in self._ref_cuts:
            if start >= len(words):
                break
            self.recent_src.append(" ".join(words[start:end]))
            start = end

        if not refs:
            # The session passage can supply context without ever being shown.
            if self.hub.scripture is not before.displayed:
                self.last_citation = before.citation if before.displayed else None
                self.hub.publish(before.displayed or {"type": "scripture_clear"})
            return

        self._publish_refs(self._unheard_refs(refs), self._ref_sid)

    def _unheard_refs(self, refs: list[Ref]) -> list[Ref]:
        """Match mentions, not fragment counts: a chapter can become a verse."""
        if not refs or not self._ref_keys:
            return refs
        # A substitution earlier in the utterance may match the last key.
        # Keep the display when the final mention is still in its old slot.
        if len(refs) == len(self._ref_keys) and refs[-1].display_key == self._ref_keys[-1]:
            return []

        # Only navigate beyond the last confirmed mention. An earlier edit
        # must not consume the entire heard iterator searching for a missing
        # key, then replay later passages. Both cursors move forward only.
        last = {key: i for i, key in enumerate(self._ref_keys)}
        cursor = pending = 0
        for i, ref in enumerate(refs):
            if last.get(ref.display_key, -1) >= cursor:
                cursor = self._ref_keys.index(ref.display_key, cursor) + 1
                pending = i + 1
        if pending < len(refs):
            return refs[pending:]
        # A shortened final can remove the last mention. Restore the preceding one.
        return refs[-1:] if self._ref_keys[-1] != refs[-1].display_key else []

    @staticmethod
    def _passage(r: Ref) -> dict:
        return {"ref": r.key, "url": r.url, "near": [n.url for n in r.neighbours()],
                "zh": {"text": r.short(False), "hans": r.short(True)}}

    def _publish_refs(self, all_refs: list[Ref], sid: int) -> None:
        for r in self._refs(all_refs):
            ev = {"type": "scripture", "id": sid, **self._passage(r)}
            if r.alternatives:
                ev["alternatives"] = [alt.key for alt in r.alternatives]
                ev["choices"] = [self._passage(alt) for alt in r.alternatives]
            if self.scripture is not None and (verse := self.scripture.lookup(r)):
                ev["verse"] = verse
            self.hub.publish(ev)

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

    def _send(self, sid: int, target: str, text: str, done: bool, error: str | None = None,
              src: str | None = None) -> None:
        ev = {"type": "delta", "id": sid, "target": target, "text": text, "done": done}
        if src is not None:
            ev["src"] = src
        if target == "zh":
            ev["hans"] = self._hans(text)
        if error:
            ev["error"] = error
        self.hub.publish(ev)
