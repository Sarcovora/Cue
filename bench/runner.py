"""Runs messages through the real Pipeline and notes when everything happened."""
from __future__ import annotations

import asyncio
import hashlib
import platform
import shutil
import subprocess
import tempfile
import time
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from difflib import SequenceMatcher
from pathlib import Path

from cue.config import ROOT, Config
from cue.context.store import ContextStore
from cue.flow import flow_system
from cue.pipeline import Hub, Pipeline
from cue.segmenter import PROFILES, Profile
from cue.translate.models import DEFAULT, weights
from cue.translate.prompts import standing_prompt

from .messages import Message
from .speech import timeline

RESULTS = ROOT / "packs" / "user" / "bench" / "results"     # gitignored: may hold LSM text
# whole sentences, however long the speaker takes: what chunking is compared with
SENTENCE = Profile("sentence", eager=10_000, clause_min=10_000, silence_ms=10_000)
PACES = [*PROFILES, "sentence"]


@dataclass(frozen=True)
class Setup:
    pace: str = "balanced"
    model: str = DEFAULT
    wpm: int = 150

    @property
    def label(self) -> str:
        return f"{self.pace}-{self.model.replace(':', '-').replace('/', '-')}-{self.wpm}wpm"

    def config(self) -> Config:
        """The app's defaults, not this machine's config.toml."""
        cfg = Config(targets=["zh"], openai_model=self.model)
        cfg.profile = SENTENCE if self.pace == "sentence" else self.pace
        return cfg


@contextmanager
def clean_context(m: Message | None):
    """The shipped glossary plus the app's glossary changes, in a temporary copy: nothing from the
    last meeting (packs/user/session.json) gets in, and nothing real is written to."""
    with tempfile.TemporaryDirectory(prefix="cue-bench-") as tmp:
        packs = Path(tmp)
        shutil.copytree(ROOT / "packs" / "base", packs / "base")
        edits = ROOT / "packs" / "edits" / "glossary.yaml"
        if edits.exists():
            (packs / "edits").mkdir()
            shutil.copyfile(edits, packs / "edits" / "glossary.yaml")
        ctx = ContextStore(packs)
        if m is not None and m.terms.strip():
            ctx.set_session({"terms": m.terms})
        yield ctx


def word_times(raw: list[str], times: list[float], shown: list[str]) -> list[float]:
    """When each word of the committed text was spoken. Speech corrections can change words
    ("pray read" -> "pray-read"); a changed word counts from the last word it replaced."""
    out: list[float] = []
    for op, i1, i2, j1, j2 in SequenceMatcher(None, raw, shown, autojunk=False).get_opcodes():
        out += times[i1:i2] if op == "equal" else [times[max(i2 - 1, 0)]] * (j2 - j1)
    return out


def lag(pieces: list[tuple[float, int]], spoken: list[float], began: float) -> float:
    """From a word being spoken to the matching place in the Chinese being on screen, averaged over the
    characters (matched by position in the phrase, which is the same for every pace)."""
    total, at, out = sum(n for _, n in pieces), 0, 0.0
    for t, n in pieces:
        for _ in range(n):
            at += 1
            out += t - began - spoken[max(0, -(-at * len(spoken) // total) - 1)]
    return out / total if total else 0.0


class _Clock:
    now = 0.0

    def __call__(self) -> float:
        return self.now


class _Log(Hub):
    """The real hub, also noting when each phrase was sent, first shown and finished."""

    def __init__(self, clock):
        super().__init__()
        self.clock, self.log = clock, {}

    def publish(self, ev: dict) -> None:
        super().publish(ev)
        now = time.perf_counter()
        if ev["type"] == "segment":
            self.log[ev["id"]] = {"en": ev["src"], "zh": "", "sent": self.clock(), "t0": now,
                                  "first": None, "end": None, "error": None, "pieces": []}
        elif ev["type"] == "delta":
            p = self.log[ev["id"]]
            if p["first"] is None and ev["text"]:
                p["first"] = now
            if len(ev["text"]) > len(p["zh"]):
                p["pieces"].append((self.clock(), len(ev["text"]) - len(p["zh"])))
            p["zh"], p["en"] = ev["text"], ev.get("src", p["en"])
            if ev["done"]:
                p["end"], p["error"] = now, ev.get("error")


class _Requests:
    """The translator, noting how much of the previous translation each phrase could see."""

    def __init__(self, inner, log: _Log):
        self.inner, self.name, self.log = inner, inner.name, log
        for f in ("can_flow", "draft"):
            if hasattr(inner, f):
                setattr(self, f, getattr(inner, f))
        self.seen: list[str] = []

    async def stream(self, req):
        done = [p for p in self.log.log.values()]
        i = next((k for k, p in enumerate(done) if p["en"] == req.new_text and k >= len(self.seen)), 0)
        prev = done[i - 1] if i else None
        self.seen.append("none" if prev is None else "missing"
                         if not req.recent or req.recent[-1][0] != prev["en"] else
                         "full" if prev["end"] is not None else "partial")
        async for d in self.inner.stream(req):
            yield d


async def run_message(m: Message, setup: Setup, translator, live: bool) -> dict:
    """One message through a fresh pipeline. Live: in real time. Quick: the speaker waits for each
    translation, on a clock of its own, so slow phrases cannot be mistaken for silence."""
    tl = timeline(m.words, setup.wpm)
    cfg = setup.config()
    clock = time.monotonic if live else _Clock()
    began = clock()
    silence = (cfg.profile if isinstance(cfg.profile, Profile) else PROFILES[cfg.profile]).silence_ms / 1000

    with clean_context(m) as ctx:
        log = _Log(clock)
        tr = _Requests(translator, log)
        pipe = Pipeline(cfg, ctx, tr, log, clock=clock)
        calls: dict[int, list[float]] = {}
        pipe.on_call = lambda c: calls.setdefault(c["id"], []).append(c["total_ms"] / 1000)

        async def events():
            for i, (t, ev) in enumerate(tl.events):
                if live:
                    await asyncio.sleep(max(0.0, began + t - clock()))
                else:
                    before = tl.events[i - 1][0] if i else 0.0
                    if pipe.seg.tail and t - before > silence + 0.1:
                        clock.now = before + silence + 0.1     # let the pipeline notice the pause
                        await asyncio.sleep(0.15)
                        await pipe.drain()
                    clock.now = t
                yield ev
                if not live:
                    await pipe.drain()

        await pipe.run(events())
        await pipe.drain()

    log_ = list(log.log.values())
    shown = [w for p in log_ for w in p["en"].split()]
    times = word_times([w.text for w in m.words], tl.spoken, shown)
    phrases, at, flow = [], 0, pipe.flows is not None
    for k, p in enumerate(log_):
        seen = tr.seen[k] if k < len(tr.seen) else "none"
        n = len(p["en"].split())
        spoken = times[at:at + n]
        at += n
        sent = p["sent"] - began
        waits = [sent - s for s in spoken]
        total = p["end"] - p["t0"]
        behind = lag(p["pieces"], spoken, began) if live else sum(waits) / n + total
        if flow:                      # a line is not sent once: the time of one model call instead
            total = sum(calls.get(k, [0])) / len(calls.get(k, [0]))
            waits, p["first"] = [behind - total] * n, p["t0"] + total
        phrases.append({
            "en": p["en"], "zh": p["zh"], "error": p["error"], "previous": seen, "sent_s": round(sent, 3),
            "wait_s": round(sum(waits) / n, 3), "wait_max_s": round(max(waits), 3),
            "first_s": round(p["first"] - p["t0"], 3) if p["first"] else None,
            "total_s": round(total, 3),
            "behind_s": round(behind, 3)})
    return {"message": m.name, "live": live, "phrases": phrases}


# ---------------------------------------------------------------- what was tested
def _git(*a: str) -> str:
    try:
        return subprocess.run(["git", *a], cwd=ROOT, capture_output=True, text=True).stdout.strip()
    except OSError:
        return ""


async def describe(setup: Setup, translator) -> dict:
    """Enough to tell later whether two results can be compared."""
    with clean_context(None) as ctx:
        glossary = repr(sorted((e.id, e.en, e.zh_hant, e.zh_hans, e.always) for e in ctx.entries.values()))
        prompt = standing_prompt("zh", ctx)
        if setup.pace.startswith("flow"):
            prompt = flow_system("zh", ctx)
    h = lambda s: hashlib.sha256(s.encode()).hexdigest()[:12]
    cfg = asdict(setup.config())
    info = {**asdict(setup), "commit": _git("rev-parse", "--short", "HEAD"),
            "changed_files": _git("status", "--porcelain", "--", "cue", "bench", "packs/base"),
            "glossary": h(glossary), "prompt": h(prompt), "machine": platform.platform(),
            "config": {k: cfg[k] for k in ("openai_extra", "openai_prompt", "max_output_tokens",
                                           "history_pairs", "request_timeout_s")}}
    if hasattr(translator, "_root"):
        try:
            info["ollama"] = (await translator.client.get(f"{translator._root}/api/version")).json()["version"]
            tags = (await translator.client.get(f"{translator._root}/api/tags")).json()["models"]
            info["model_digest"] = next((t["digest"][:12] for t in tags
                                         if t["name"] in (setup.model, setup.model + ":latest")), "")
        except Exception:
            pass
    return info


async def others_loaded(translator, model: str) -> list[str]:
    """Models in Ollama's memory other than the one under test: they would spoil the timing."""
    r = await translator.client.get(f"{translator._root}/api/ps")
    return [m["name"] for m in r.json()["models"]
            if weights(m["name"].removesuffix(":latest")) != weights(model)]
