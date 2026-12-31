"""python -m bench check | run | report | sheet | score     (from the repository root; see bench/README.md)"""
from __future__ import annotations

import argparse
import asyncio
import json
import random
import time
from pathlib import Path

from cue.console import utf8_output
from cue.context.store import ContextStore  # noqa: F401  (fails early outside the repository)
from cue.translate.backends import make_translator
from cue.translate.models import DEFAULT

from . import messages, report, runner, sheet


def check() -> None:
    for held in (False, True):
        for m in messages.load_all(held_out=held):
            flags = [f"{len(m.quotes)} possible quoted verses"] if m.quotes and not m.quotes_checked else []
            if m.zh_paragraphs and len(m.zh_paragraphs) != len(m.en_paragraphs):
                flags.append(f"{len(m.en_paragraphs)} English but {len(m.zh_paragraphs)} Chinese paragraphs: "
                             "the rater will not see the published Chinese")
            print(f"{m.name:<22}{len(m.words):5d} words  {'held out  ' if held else ''}{'; '.join(flags) or 'ok'}")


async def run(a) -> None:
    msgs = messages.load_all(a.messages, a.held_out)
    if not msgs:
        raise SystemExit("no messages")
    messages.refuse_quotes(msgs)
    live = not a.quick
    setups = [runner.Setup(p, m, w) for p in a.pace for m in a.model for w in a.wpm]
    if live:
        s = sum(len(m.words) / x.wpm * 60 + sum(w.pause_after for w in m.words) for x in setups for m in msgs)
        print(f"Live run: about {s * a.repeat / 60:.0f} minutes. Leave the computer alone and Cue closed.")
    folder = runner.RESULTS / time.strftime("%Y%m%d-%H%M%S")
    folder.mkdir(parents=True)
    with runner.clean_context(None) as ctx:
        trs = {x: make_translator(x.config(), ctx) for x in setups}
        results = {}
        for x in setups:
            results[x] = {"setup": await runner.describe(x, trs[x]), "runs": []}
        for rep in range(a.repeat):
            for i, m in enumerate(msgs):
                # setups take turns, in alternating order, so slow drifts of the machine even out
                for x in setups if (rep + i) % 2 == 0 else setups[::-1]:
                    tr = trs[x]
                    # each message has its own context (terms); the translator must see it too
                    with runner.clean_context(m) as mctx:
                        tr.system.ctx = tr.ctx = mctx
                        tr.system._cache.clear()
                        await tr.warmup()
                        if tr.cfg.openai_model != x.model:
                            raise SystemExit(f"{x.model} is not available in Ollama")
                        if live and (other := await runner.others_loaded(tr, x.model)) and len({s.model for s in setups}) == 1:
                            raise SystemExit(f"Ollama has {', '.join(other)} loaded, which would spoil the timing. "
                                             f"Free it with: ollama stop {other[0]}")
                        r = await runner.run_message(m, x, tr, live)
                    results[x]["runs"].append({**r, "repeat": rep})
                    print(f"  {rep + 1}/{a.repeat} {m.name:<22} {x.label}: {len(r['phrases'])} phrases", flush=True)
                    (folder / f"{x.label}.json").write_text(
                        json.dumps(results[x], ensure_ascii=False, indent=1), encoding="utf-8")
    text = report.render(list(results.values()), {m.name: m for m in msgs})
    (folder / "report.md").write_text(text, encoding="utf-8")
    print("\n" + text.split("\n### ")[0].split("## Speed")[1].strip())
    print(f"\nResults: {folder}")


def again(a) -> None:
    """The report once more from saved results, for example after a change to the checks."""
    results = [json.loads(p.read_text(encoding="utf-8")) for p in sorted(Path(a.folder).glob("*.json"))]
    every = {m.name: m for held in (False, True) for m in messages.load_all(held_out=held)}
    text = report.render(results, every)
    (Path(a.folder) / "report.md").write_text(text, encoding="utf-8")
    print(text)


def make_sheet(a) -> None:
    A, B = (json.loads(Path(p).read_text(encoding="utf-8")) for p in (a.a, a.b))
    every = {m.name: m for held in (False, True) for m in messages.load_all(held_out=held)}
    items, key = sheet.build(A, B, a.n, random.Random(a.seed), msgs=every)
    folder = runner.RESULTS / time.strftime("sheet-%Y%m%d-%H%M%S")
    folder.mkdir(parents=True)
    (folder / "sheet.html").write_text(sheet.page(items), encoding="utf-8")
    (folder / "key.json").write_text(json.dumps(key, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"{len(items)} sentences for the interpreter: {folder / 'sheet.html'}\n"
          f"Keep key.json to yourself. With the answers: python -m bench score {folder} answers.json")


def show_score(a) -> None:
    key = json.loads((Path(a.folder) / "key.json").read_text(encoding="utf-8"))
    s = sheet.score(key, json.loads(Path(a.answers).read_text(encoding="utf-8")))
    name = {x: f"{key[x]['pace']} ({key[x]['model']})" for x in "ab"}
    print(f"A = {name['a']}\nB = {name['b']}\n{s['rated']} sentences rated\n")
    for q, title in (("meaning", "Meaning"), ("live", "Reading aloud")):
        w, avg = s[q], s["average"]
        print(f"{title:<14} A better {w['a']:3d}   B better {w['b']:3d}   same {w['tie']:3d}   "
              f"average A {avg.get(q + '_a', 0):.2f}  B {avg.get(q + '_b', 0):.2f}  (0 to 2)")
        for m, x in sorted(s["by_message"].items()):
            print(f"   {m:<20} {x[q]['a']:3d} / {x[q]['b']:3d} / {x[q]['tie']:3d}")
    print(f"\nSame answer for a sentence shown twice: {s['steady'][0]} of {s['steady'][1]}")


def main() -> None:
    utf8_output()
    ap = argparse.ArgumentParser(prog="python -m bench")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("check", help="list the messages and look for quoted verses")
    r = sub.add_parser("run", help="translate the messages with one or more setups")
    r.add_argument("--pace", nargs="+", default=["balanced"], choices=runner.PACES)
    r.add_argument("--model", nargs="+", default=[DEFAULT], help="Ollama models")
    r.add_argument("--wpm", nargs="+", type=int, default=[150], help="words a minute (150; 180 is a fast speaker)")
    r.add_argument("--quick", action="store_true", help="do not wait for the speaker; for trying ideas")
    r.add_argument("--repeat", type=int, default=1)
    r.add_argument("--messages", nargs="+", help="only these")
    r.add_argument("--held-out", action="store_true", help="only the messages kept for final decisions")
    p = sub.add_parser("report", help="write the report again from saved results")
    p.add_argument("folder")
    s = sub.add_parser("sheet", help="blind side-by-side sheet from two result files")
    s.add_argument("a")
    s.add_argument("b")
    s.add_argument("-n", type=int, default=45)
    s.add_argument("--seed", type=int, default=1)
    c = sub.add_parser("score", help="the interpreter's answers, with the key")
    c.add_argument("folder")
    c.add_argument("answers")
    a = ap.parse_args()
    if a.cmd == "run":
        asyncio.run(run(a))
    else:
        {"check": lambda _: check(), "report": again, "sheet": make_sheet, "score": show_score}[a.cmd](a)


if __name__ == "__main__":
    main()
