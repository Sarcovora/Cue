"""Numbers and a readable report for one or more setups run on the same messages."""
from __future__ import annotations

import statistics as st
from collections import Counter

from . import checks
from .runner import clean_context
from .sheet import sentences

AUDIO_S = 0.2      # microphone path (0.13 s) and recognizer (0.05-0.07 s), measured 2026-12-26
WARM = 2           # the first phrases of a run are left out of the timing


def _p(xs: list[float], p: float) -> float:
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(p * len(xs)))]


def speed(runs: list[dict]) -> dict:
    everything = [p for r in runs for p in r["phrases"]]
    good = [p for r in runs for p in r["phrases"][WARM if len(r["phrases"]) > 2 * WARM else 0:] if not p["error"]]
    if not good:
        return {"phrases": len(everything), "failed": len(everything)}
    first = [p["first_s"] for p in good if p["first_s"] is not None] or [0.0]
    total, behind = [p["total_s"] for p in good], [p["behind_s"] for p in good]
    drift = []         # does the delay grow over a message?
    for r in runs:
        b = [p["total_s"] for p in r["phrases"] if not p["error"]]
        if len(b) >= 6:
            drift.append(st.mean(b[-(len(b) // 3):]) - st.mean(b[:len(b) // 3]))
    return {"phrases": len(everything), "failed": sum(bool(p["error"]) for p in everything),
            "words": st.mean(len(p["en"].split()) for p in good),
            "wait": st.mean(p["wait_s"] for p in good), "first": st.median(first),
            "total": st.median(total), "total_p90": _p(total, .9), "total_max": max(total),
            "behind": st.median(behind), "behind_p90": _p(behind, .9),
            "drift": st.mean(drift) if drift else 0.0,
            "previous": Counter(p["previous"] for p in everything if p["previous"] != "none")}


def warnings(runs: list[dict], msgs: dict) -> list[dict]:
    """Of the first repeat only, so that repeats do not count twice."""
    out = []
    for r in runs:
        if r["repeat"]:
            continue
        with clean_context(msgs.get(r["message"])) as ctx:
            for i, s in enumerate(sentences(r)):
                for kind, detail in checks.sentence(s["en"], s["zh"], ctx, s["errors"], s["cuts"]):
                    out.append({"message": r["message"], "n": i, "kind": kind, "detail": detail, **s})
    return out


def same_output(runs: list[dict]) -> tuple[int, int] | None:
    """Sentences translated identically in every repeat: the rest is this setup's own noise."""
    by: dict[tuple, set] = {}
    if max((r["repeat"] for r in runs), default=0) == 0:
        return None
    for r in runs:
        for i, s in enumerate(sentences(r)):
            by.setdefault((r["message"], i), set()).add("".join(s["zh"]))
    return sum(len(v) == 1 for v in by.values()), len(by)


def render(results: list[dict], msgs: dict) -> str:
    live = results[0]["runs"][0]["live"]
    first = results[0]["setup"]
    names = sorted({r["message"] for r in results[0]["runs"]})
    out = ["# Testbench report", "",
           f"{'Live' if live else 'Quick'} run, {len(names)} messages: {', '.join(names)}.",
           f"Commit {first['commit']}{' with local changes' if first['changed_files'] else ''}, glossary "
           f"{first['glossary']}, prompt {first['prompt']}, Ollama {first.get('ollama', '?')}.",
           "Written text with written punctuation: real speech will do somewhat worse.", "", "## Speed", ""]
    out += ["| Setup | Phrases | Words each | Wait for words | First characters | Phrase done | slow (p90) | worst | Failed |"
            + (" Behind the speaker | slow (p90) | Slows down |" if live else ""),
            "|---|---|---|---|---|---|---|---|---|" + ("---|---|---|" if live else "")]
    for r in results:
        s, x = speed(r["runs"]), r["setup"]
        name = f"{x['pace']}, {x['model']}, {x['wpm']} wpm"
        if "total" not in s:
            out.append(f"| {name} | {s['phrases']} | all failed |")
            continue
        row = (f"| {name} | {s['phrases']} | {s['words']:.1f} | {s['wait']:.2f} s | {s['first']:.2f} s | "
               f"{s['total']:.2f} s | {s['total_p90']:.2f} s | {s['total_max']:.2f} s | {s['failed']} |")
        if live:
            row += f" {s['behind'] + AUDIO_S:.2f} s | {s['behind_p90'] + AUDIO_S:.2f} s | {s['drift']:+.2f} s |"
        out.append(row)
    out += ["", "Times after \"wait for words\" start when the phrase is sent to the model."]
    if live:
        out.append(f"\"Behind the speaker\": from a word being spoken to the matching place in the Chinese being on screen, with {AUDIO_S} s "
                   "added as an estimate for the microphone and recognizer. \"Slows down\": last third of a "
                   "message against its first third.")
    else:
        out.append("Quick run: the previous translation is always finished, which flatters accuracy a little. "
                   "Decide on live runs.")
    out += ["", "## Warnings", "", "Places to read, not a score.", ""]
    lists, counts = [], []
    for r in results:
        w = warnings(r["runs"], msgs)
        lists.append(w)
        counts.append(Counter(x["kind"] for x in w))
    label = [f"{r['setup']['pace']}, {r['setup']['model']}, {r['setup']['wpm']} wpm" for r in results]
    total = sum(len(sentences(r)) for r in results[0]["runs"] if not r["repeat"])
    out += ["| | " + " | ".join(label) + " |", "|---|" + "---|" * len(results)]
    out += [f"| {text} | " + " | ".join(str(c[k]) for c in counts) + " |"
            for k, text in checks.NAMES.items() if any(c[k] for c in counts)]
    out.append(f"| sentences with any, of {total} | "
               + " | ".join(str(len({(x['message'], x['n']) for x in w})) for w in lists) + " |")
    for name, r in zip(label, results):
        prev, same = speed(r["runs"]).get("previous", {}), same_output(r["runs"])
        note = []
        if same:
            note.append(f"{same[0]} of {same[1]} sentences identical in every repeat")
        if prev.get("partial") or prev.get("missing"):
            note.append(f"{prev['partial'] + prev['missing']} of {sum(prev.values())} phrases started "
                        "before the previous translation was finished")
        if note:
            out += ["", f"{name}: " + "; ".join(note) + "."]
    for name, w in zip(label, lists):
        out += ["", f"### {name}", ""]
        if not w:
            out.append("None.")
        at = None
        for x in w:
            if (x["message"], x["n"]) != at:
                at = (x["message"], x["n"])
                out += [f"- **{x['message']}** {' / '.join(x['cuts'])}", f"  {' / '.join(x['zh'])}"]
            out.append(f"  - {checks.NAMES[x['kind']]}: {x['detail']}")
    return "\n".join(out) + "\n"
