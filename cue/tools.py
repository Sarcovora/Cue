"""Helper commands.

  python -m cue.tools get-model          download the Nemotron streaming ASR model (≈460 MB)
  python -m cue.tools devices            list audio inputs
  python -m cue.tools bench-asr FILE.wav measure ASR speed on this machine
  python -m cue.tools bench-translate [--model M] [--prompt chat|hymt]   translation latency
  python -m cue.tools transcribe FILE.wav [--translate]   run the whole pipeline on a recording
  python -m cue.tools flame [--baseline OLD.folded] [--wav FILE.wav]   flame graph of the engine
  python -m cue.tools footnote-terms --notes VAULT   glossary terms from the footnotes (resumable)
"""
from __future__ import annotations

import argparse
import asyncio
import statistics
import sys
import tarfile
import time
import urllib.request
from pathlib import Path

from .config import ROOT, load_config
from .console import utf8_output

MODEL_URL = ("https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/"
             "sherpa-onnx-nemotron-speech-streaming-en-0.6b-560ms-int8-2026-04-25.tar.bz2")


def get_model(dest: Path) -> None:
    dest.mkdir(parents=True, exist_ok=True)
    archive = dest / Path(MODEL_URL).name
    if not archive.exists():
        print(f"Downloading {MODEL_URL}")

        def hook(blocks, bs, total):
            if total > 0:
                pct = min(100, blocks * bs * 100 // total)
                sys.stdout.write(f"\r  {pct}%  ({blocks * bs // 1_000_000} MB)")
                sys.stdout.flush()

        urllib.request.urlretrieve(MODEL_URL, archive, hook)
        print()
    print("Extracting…")
    with tarfile.open(archive, "r:bz2") as t:
        try:
            t.extractall(dest, filter="data")
        except TypeError:  # Python < 3.11.4
            t.extractall(dest)
    print(f"Model ready in {dest}")


def devices() -> None:
    import sounddevice as sd
    apis = sd.query_hostapis()         # Windows lists every microphone once for each of its audio systems
    for i, d in enumerate(sd.query_devices()):
        if d["max_input_channels"] > 0:
            api = f", {apis[d['hostapi']]['name']}" if len(apis) > 1 else ""
            mark = "*" if i == sd.default.device[0] else " "
            print(f"{mark} {i:2d}  {d['name']}  ({d['max_input_channels']} ch, {int(d['default_samplerate'])} Hz{api})")
    print("\nSet audio_device in config.toml to the index or part of the name.")


def bench_asr(wav: str) -> None:
    from .asr.sources import CHUNK_S, SR, SherpaEngine, read_wav
    cfg = load_config()
    t = time.perf_counter()
    eng = SherpaEngine(cfg.path(cfg.asr_model_dir), cfg.asr_threads, cfg.asr_provider)
    print(f"model load: {time.perf_counter() - t:.1f}s")
    x = read_wav(wav)
    step = int(CHUNK_S * SR)
    lat = []
    t0 = time.perf_counter()
    for i in range(0, len(x), step):
        s = time.perf_counter()
        eng.accept(x[i:i + step])
        lat.append(time.perf_counter() - s)
    text = eng.flush()
    total = time.perf_counter() - t0
    dur = len(x) / SR
    print(f"audio {dur:.1f}s, compute {total:.1f}s, real-time factor {total / dur:.2f} "
          f"(below 1.0 keeps up; below ~0.5 leaves room for everything else)")
    print(f"worst chunk {max(lat) * 1000:.0f} ms")
    print("text:", text)


async def _bench_translate(n: int, model: str | None = None, prompt: str | None = None,
                           extra: str | None = None) -> None:
    from .context.store import ContextStore
    from .translate.backends import make_translator
    from .translate.prompts import TranslateRequest
    cfg = load_config()
    if model:
        cfg.openai_model = model
    if prompt:
        cfg.openai_prompt = prompt
    if extra:
        import json
        cfg.openai_extra = json.loads(extra)
    ctx = ContextStore(cfg.path(cfg.packs_dir))
    tr = make_translator(cfg, ctx)
    frags = [s for s in (ROOT / "samples" / "sermon_en.txt").read_text(encoding="utf-8")
             .replace("\n", " ").split(". ") if s.strip()][:n]
    t = time.perf_counter()
    await tr.warmup()
    print(f"warmup {time.perf_counter() - t:.2f}s  ({tr.name}"
          + (f", {cfg.openai_model}, prompt={cfg.openai_prompt}" if tr.name == "openai" else "") + ")")
    firsts, totals, recent = [], [], []
    for f in frags:
        req = TranslateRequest(target=cfg.targets[0], new_text=f, recent=recent[-3:], hits=ctx.hits(f))
        s = time.perf_counter()
        first, out = None, ""
        async for d in tr.stream(req):
            if first is None:
                first = time.perf_counter() - s
            out += d
        tot = time.perf_counter() - s
        firsts.append(first or tot)
        totals.append(tot)
        recent.append((f, out))
        print(f"{(first or 0) * 1000:5.0f} ms first / {tot * 1000:5.0f} ms total | {out}")
    print(f"\nfirst token p50 {statistics.median(firsts) * 1000:.0f} ms, "
          f"total p50 {statistics.median(totals) * 1000:.0f} ms")


async def _transcribe(wav: str, translate: bool, profile: str | None) -> None:
    from .asr.sources import AudioASRSource, SherpaEngine, wav_chunks
    from .context.store import ContextStore
    from .pipeline import Hub, Pipeline
    from .translate.backends import MockTranslator, make_translator
    cfg = load_config()
    if profile:
        cfg.profile = profile
    ctx = ContextStore(cfg.path(cfg.packs_dir))
    tr = make_translator(cfg, ctx) if translate else MockTranslator(cfg, ctx, 0, 0)
    hub = Hub()
    pipe = Pipeline(cfg, ctx, tr, hub)
    eng = SherpaEngine(cfg.path(cfg.asr_model_dir), cfg.asr_threads, cfg.asr_provider)
    src = AudioASRSource(eng, lambda stop: wav_chunks(wav, pace=False), cfg.endpoint_ms,
                         cfg.max_utterance_s)
    q = hub.subscribe()
    await pipe.run(src.events())
    await pipe.drain()
    while not q.empty():
        ev = q.get_nowait()
        if ev["type"] == "segment":
            print(f"[{ev['id']:3d}] EN  {ev['src']}")
        elif ev["type"] == "delta" and ev["done"]:
            print(f"      {ev['target'].upper()}  {ev['text']}")
        elif ev["type"] == "scripture":
            print(f"      📖  {ev['ref']}  {ev['zh']['text']}")
    print(f"\nASR real-time factor {src.rtf:.2f}; {pipe.summary()}")


def main() -> None:
    utf8_output()
    ap = argparse.ArgumentParser(prog="python -m cue.tools")
    sub = ap.add_subparsers(dest="cmd", required=True)
    g = sub.add_parser("get-model")
    g.add_argument("--dest", default=str(ROOT / "models"))
    sub.add_parser("devices")
    b = sub.add_parser("bench-asr")
    b.add_argument("wav")
    t = sub.add_parser("bench-translate")
    t.add_argument("-n", type=int, default=8)
    t.add_argument("--model", help="override openai_model (e.g. an Ollama tag)")
    t.add_argument("--prompt", choices=["chat", "hymt"], help="override openai_prompt")
    t.add_argument("--extra", help='override openai_extra as JSON, e.g. \'{"reasoning_effort":"none"}\'')
    tr = sub.add_parser("transcribe")
    tr.add_argument("wav")
    tr.add_argument("--translate", action="store_true", help="use the configured translator")
    tr.add_argument("--profile")
    fl = sub.add_parser("flame", help="flame graph: where the engine's own code spends time")
    fl.add_argument("--rounds", type=int, default=20, help="repeats of the sample sermon")
    fl.add_argument("--wav", help="profile a recording through the speech recognizer instead")
    fl.add_argument("--translate", action="store_true", help="with --wav: use the configured translator")
    fl.add_argument("--baseline", help="a .folded file from an earlier run, to compare with")
    fl.add_argument("--out", default=str(ROOT / "profiles"))
    ft = sub.add_parser("footnote-terms", help="pre-fill the glossary from the footnotes")
    ft.add_argument("--notes", required=True, help="the Obsidian vault with the English notes")
    ft.add_argument("--cache", default=str(ROOT / "packs" / "user" / "footnotes-cache"))
    ft.add_argument("--min-notes", type=int, default=3)
    ft.add_argument("--limit", type=int, default=1500)
    ft.add_argument("--delay", type=float, default=1.0, help="seconds between requests to the site")
    a = ap.parse_args()
    if a.cmd == "get-model":
        get_model(Path(a.dest))
    elif a.cmd == "devices":
        devices()
    elif a.cmd == "bench-asr":
        bench_asr(a.wav)
    elif a.cmd == "bench-translate":
        asyncio.run(_bench_translate(a.n, a.model, a.prompt, a.extra))
    elif a.cmd == "transcribe":
        asyncio.run(_transcribe(a.wav, a.translate, a.profile))
    elif a.cmd == "flame":
        from . import flame
        flame.main(a.out, a.rounds, a.wav, a.translate, a.baseline)
    elif a.cmd == "footnote-terms":
        from .footnotes.build import run
        from .footnotes.pairing import make_ask

        run(Path(a.notes), ROOT / "packs", Path(a.cache), make_ask(load_config()),
            delay=a.delay, min_notes=a.min_notes, limit=a.limit)


if __name__ == "__main__":
    main()
