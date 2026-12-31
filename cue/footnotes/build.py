"""The whole footnote-terms run: candidates, Chinese notes, pairing, review list, glossary file.

Resumable: every candidate's result is appended to results.jsonl as soon as it is known, and the
Chinese notes are cached per chapter, so a rerun picks up where the last one stopped."""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Callable

import yaml

from ..chinese import t2s
from ..context.store import ContextStore, norm_key, slug
from .chinese_notes import fetch_chapters
from .english import candidates, read_notes
from .pairing import pair

OUT_NAME = "footnote_terms.yaml"
HEADER = """\
# Suggested glossary terms from the Recovery Version footnotes (English and Chinese), made by
# `python -m cue.tools footnote-terms`. Only term pairs, never footnote text.
#
# NOT used in translation. Cue never reads this folder. To use some of them: copy the entries
# you have checked into a new file and add it with Settings > Glossary > Import (or delete the
# wrong ones here first and import this file). Each entry says in how many of the chapters
# that use the English term the Chinese was found; more is more likely right.
"""
GROUPS = [   # (id, heading, fits(confirm, chapters))
    ("likely", "Likely right: the Chinese is in nearly every chapter that uses the English",
     lambda c, n: c >= 5 and c >= 0.8 * n),
    ("possible", "Possible: check these", lambda c, n: c >= 3 and c >= 0.5 * n),
    ("doubtful", "Doubtful: often a different or partial phrase", lambda c, n: True),
]


def _own_ids(path: Path) -> set[str]:
    if not path.exists():
        return set()
    data = yaml.safe_load(path.read_text("utf-8")) or []
    return {str(d["id"]) for d in data if isinstance(d, dict) and "id" in d}


def _known(store: ContextStore, own_ids: set[str]) -> Callable[[str], bool]:
    """English the glossary already has, other than this file's own terms. Terms turned off in
    Settings > Glossary count too, so the run never brings back what an interpreter removed."""
    keys = {norm_key(v) for layer in (store.base_entries, store.user_entries)
            for e in layer.values() if e.id not in own_ids for v in e.en}

    def known(en: str) -> bool:
        if norm_key(en) in keys:
            return True
        e = store.find_english(en)
        return e is not None and e.id not in own_ids
    return known


def write_terms(results: list[dict], store: ContextStore, own_ids: set[str], path: Path) -> int:
    known = _known(store, own_ids)
    taken = (set(store.base_entries) | set(store.user_entries)) - own_ids
    seen: set[str] = set()
    out = []
    for r in sorted((r for r in results if r.get("zh")), key=lambda r: -r["score"]):
        key = norm_key(r["en"])
        if key in seen or known(r["en"]):
            continue
        seen.add(key)
        base = slug(r["en"])
        eid, n = base, 1
        while eid in taken:
            n += 1
            eid = f"{base}-{n}"
        taken.add(eid)
        out.append(({"id": eid, "en": [r["en"]], "zh_hant": r["zh"], "category": "term",
                     "review": True}, r))
    parts = [HEADER]
    for gid, title, fits in GROUPS:
        group = [(e, r) for e, r in out if fits(r.get("confirm", 0), r.get("chapters", 0)) and not e.get("_done")]
        if not group:
            continue
        parts.append(f"\n# ---------------- {title} ({len(group)})\n")
        for e, r in group:
            e["_done"] = True
            d = {k: v for k, v in e.items() if k != "_done"}
            d.update(group=gid, found=[r.get("confirm", 0), r.get("chapters", 0)],
                     refs=[list(v) for v in r.get("verses", [])[:3]])
            body = yaml.safe_dump([d],
                                  allow_unicode=True, sort_keys=False)
            parts.append(f"# confirmed in {r.get('confirm', 0)} of {r.get('chapters', 0)} chapters\n{body}")
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text("".join(parts) if out else HEADER + "[]\n", "utf-8", newline="\n")
    os.replace(tmp, path)
    return len(out)


def _write_review(results: list[dict], path: Path) -> None:
    cols = ["score", "en", "zh", "notes", "confirm", "chapters", "reason"]
    lines = ["\t".join(cols)]
    for r in sorted(results, key=lambda r: -r["score"]):
        lines.append("\t".join("" if r.get(c) is None else str(r[c]) for c in cols))
    path.write_text("\n".join(lines) + "\n", "utf-8")


def run(vault: Path, packs: Path, cache: Path, ask: Callable[[str], str], *, get=None,
        delay: float = 1.0, min_notes: int = 3, limit: int = 1500, log=print) -> list[dict]:
    cache.mkdir(parents=True, exist_ok=True)
    out_path = packs / "suggestions" / OUT_NAME
    own_ids = _own_ids(out_path)
    store = ContextStore(packs)
    known = _known(store, own_ids)

    notes = read_notes(vault)
    cands = candidates(notes, known, min_notes)[:limit]
    log(f"[footnotes] {len(notes)} English notes, {len(cands)} candidates")

    results_path = cache / "results.jsonl"
    done: dict[str, dict] = {}
    if results_path.exists():
        for line in results_path.read_text("utf-8").splitlines():
            if line.strip():
                r = json.loads(line)
                done[r["en"]] = r
    todo = [c for c in cands if c.en not in done]
    if todo:
        zh = fetch_chapters({ch for c in todo for ch in c.chapters}, cache, get=get, delay=delay,
                            log=log)
        with results_path.open("a", encoding="utf-8") as f:
            missing = 0
            for i, c in enumerate(todo, 1):
                if any(ch not in zh for ch in c.chapters):
                    missing += 1       # a chapter failed to download: try this one next run
                    continue
                r = pair(c, zh, ask)
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
                f.flush()
                done[c.en] = r
                if i % 25 == 0:
                    log(f"[footnotes] paired {i}/{len(todo)}")

            if missing:
                log(f"[footnotes] {missing} candidates wait for chapters that failed; run again")

    results = [done[c.en] for c in cands if c.en in done]
    # where each term is used, for the Review page's verse links: verses whose Chinese note has
    # the Chinese first (all from the cache by now), then the rest
    by_en = {c.en: c for c in cands}
    ok = [r for r in results if r.get("zh")]
    zh_notes = fetch_chapters({ch for r in ok for ch in by_en[r["en"]].chapters}, cache, get=get,
                              delay=delay, log=log) if ok else {}
    for r in results:
        vs = by_en[r["en"]].verses
        if r.get("zh"):
            key = t2s(r["zh"])
            hit = {(n.book, n.chapter, n.verse) for ch in by_en[r["en"]].chapters
                   for n in zh_notes.get(ch, []) if key in t2s(n.text)}
            vs = [v for v in vs if v in hit] + [v for v in vs if v not in hit]
        r["verses"] = [list(v) for v in vs[:3]]
    _write_review(results, cache / "review.tsv")
    n = write_terms(results, store, own_ids, out_path)
    log(f"[footnotes] {sum(1 for r in results if r['zh'])} confirmed, {n} written to {out_path}")
    return results
