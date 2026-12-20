"""The whole footnote-terms run: candidates, Chinese notes, pairing, review list, glossary file.

Resumable: every candidate's result is appended to results.jsonl as soon as it is known, and the
Chinese notes are cached per chapter, so a rerun picks up where the last one stopped."""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Callable

import yaml

from ..context.store import ContextStore, norm_key, slug
from .chinese_notes import fetch_chapters
from .english import candidates, read_notes
from .pairing import pair

OUT_NAME = "footnote_terms.yaml"
HEADER = """\
# Recovery terms found in the Recovery Version footnotes (English and Chinese), made by
# `python -m cue.tools footnote-terms`. Only the term pairs are kept here, never footnote text.
# Every entry needs checking by a native-speaking saint (review: true). Terms in the other
# base files win over these; change or turn off any of them in Settings > Glossary.

"""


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
        out.append({"id": eid, "en": [r["en"]], "zh_hant": r["zh"], "category": "term",
                    "review": True})
    tmp = path.with_suffix(".tmp")
    tmp.write_text(HEADER + (yaml.safe_dump(out, allow_unicode=True, sort_keys=False) if out else "[]\n"),
                   "utf-8")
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
    out_path = packs / "base" / OUT_NAME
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
    _write_review(results, cache / "review.tsv")
    n = write_terms(results, store, own_ids, out_path)
    log(f"[footnotes] {sum(1 for r in results if r['zh'])} confirmed, {n} written to {out_path}")
    return results
