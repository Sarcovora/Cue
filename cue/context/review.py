"""Suggested term pairs waiting for an interpreter (Settings > Review).

Sources: the footnote suggestions (packs/suggestions/footnote_terms.yaml, never loaded as glossary)
and each week's outline terms (packs/user/outlines/<folder>/terms.txt). Approving goes through the
glossary itself; rejections are kept in review.yaml next to the glossary edits, so a pair an
interpreter turned down never comes back, on any computer."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

import yaml

from ..chinese import tw2sp
from .books import BOOKS
from .scripture import Ref
from .store import ContextStore, norm_key, replace_file

FOOTNOTES = "footnotes"
OUTLINE = "outline:"
_GROUP_ORDER = {"likely": 0, "possible": 1, "doubtful": 2}
_Loader = getattr(yaml, "CSafeLoader", yaml.SafeLoader)   # the C parser when present: 10x faster
_cache: dict[Path, tuple[float, list]] = {}


def _load(path: Path) -> list:
    """The suggestions file, parsed once per change (it is large and only read)."""
    m = path.stat().st_mtime
    hit = _cache.get(path)
    if not hit or hit[0] != m:
        hit = (m, yaml.load(path.read_text("utf-8"), Loader=_Loader) or [])
        _cache[path] = hit
    return hit[1]


@dataclass
class Suggestion:
    en: str
    zh: str
    source: str
    group: str = ""
    found: list[int] | None = None
    refs: list[list[int]] = field(default_factory=list)


def _ref(book: int, chapter: int, verse: int) -> dict:
    en, _aliases, zh = BOOKS[book - 1]
    r = Ref(en, zh, chapter, verse)
    return {"book": book, "chapter": chapter, "verse": verse, "label": r.key, "url": r.url}


class Review:
    def __init__(self, store: ContextStore, packs: Path):
        self.store = store
        self.packs = packs
        self.path = store.user_glossary.parent / "review.yaml"
        self.footnotes = packs / "suggestions" / "footnote_terms.yaml"
        self.outlines = packs / "user" / "outlines"

    # ---- reading
    def _rejected(self) -> list[dict]:
        if not self.path.exists():
            return []
        data = yaml.safe_load(self.path.read_text("utf-8")) or []
        return [d for d in data if isinstance(d, dict)]

    def _outline_dirs(self) -> list[Path]:
        if not self.outlines.is_dir():
            return []
        return sorted((d for d in self.outlines.iterdir() if (d / "terms.txt").is_file()),
                      key=lambda d: d.name, reverse=True)

    def _suggestions(self, source: str) -> list[Suggestion]:
        if source == FOOTNOTES:
            if not self.footnotes.exists():
                raise KeyError(source)
            out = []
            for d in _load(self.footnotes):
                en = (d.get("en") or [""])[0]
                if en and d.get("zh_hant"):
                    out.append(Suggestion(en, d["zh_hant"], source, d.get("group", ""),
                                          d.get("found"), d.get("refs") or []))
            out.sort(key=lambda s: _GROUP_ORDER.get(s.group, 3))   # stable: file order within a group
            return out
        if source.startswith(OUTLINE):
            name = source[len(OUTLINE):]
            f = self.outlines / name / "terms.txt"
            # only a folder directly inside the outlines folder
            if not name or name in (".", "..") or any(c in name for c in "/\\") or not f.is_file() \
                    or f.resolve().parent.parent != self.outlines.resolve():
                raise KeyError(source)
            out = []
            for line in f.read_text("utf-8").splitlines():
                en, sep, zh = line.partition("=")
                if sep and en.strip() and zh.strip() and not line.lstrip().startswith("#"):
                    out.append(Suggestion(en.strip(), zh.strip(), source))
            return out
        raise KeyError(source)

    def _pending(self, items: list[Suggestion]) -> list[Suggestion]:
        # every English the glossary has, active or turned off (this meeting's quick terms are not
        # the glossary: they are often the very outline terms waiting here)
        known = {norm_key(v) for e in [*self.store.base_entries.values(), *self.store.user_entries.values()]
                 if e.layer != "bible" for v in e.en}
        rejected = {(norm_key(d.get("en", "")), d.get("zh", "")) for d in self._rejected()}
        out, seen = [], set()
        for s in items:
            k = norm_key(s.en)
            if k in known or k in seen or (k, s.zh) in rejected:
                continue
            seen.add(k)
            out.append(s)
        return out

    def sources(self) -> list[dict]:
        out = []
        if self.footnotes.exists():
            out.append({"id": FOOTNOTES, "label": "Footnotes",
                        "left": len(self._pending(self._suggestions(FOOTNOTES)))})
        for d in self._outline_dirs():
            sid = OUTLINE + d.name
            out.append({"id": sid, "label": d.name, "left": len(self._pending(self._suggestions(sid)))})
        return out

    def queue(self, source: str) -> list[dict]:
        return [{"en": s.en, "zh": s.zh, "hans": tw2sp(s.zh), "source": s.source, "group": s.group,
                 "found": s.found, "refs": [_ref(*r) for r in s.refs]}
                for s in self._pending(self._suggestions(source))]

    # ---- writing
    def _write(self, data: list[dict]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        head = "# Suggested terms an interpreter turned down (Settings > Review). Kept so they never come back.\n"
        tmp.write_text(head + yaml.safe_dump(data, allow_unicode=True, sort_keys=False), "utf-8", newline="\n")
        replace_file(tmp, self.path)

    def reject(self, en: str, zh: str, source: str, today: str | None = None) -> None:
        data = [d for d in self._rejected() if not (norm_key(d.get("en", "")) == norm_key(en) and d.get("zh") == zh)]
        data.append({"en": en, "zh": zh, "source": source, "date": today or date.today().isoformat()})
        self._write(data)

    def unreject(self, en: str, zh: str) -> None:
        self._write([d for d in self._rejected()
                     if not (norm_key(d.get("en", "")) == norm_key(en) and d.get("zh") == zh)])
