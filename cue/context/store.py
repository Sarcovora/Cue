"""Layered context: a shipped base pack + a user pack that can add, override or disable entries,
plus a per-service session context. Everything is plain YAML/JSON so it can be edited by hand
or through the /context page.

packs/base/*.yaml      glossary entries (shipped, reviewed over time)
packs/base/style.yaml  extra translator instructions per target language
packs/edits/glossary.yaml  entries added, changed or turned off in the app (overrides base by
                           id); tracked in git on purpose. The packaged app passes its own path.
packs/user/style.yaml      extra user instructions
packs/user/session.json    title / speaker / passage / notes / quick terms for this service
"""
from __future__ import annotations

import json
import os
import re
import shutil
import tempfile
import time
from copy import copy
from dataclasses import asdict, dataclass, field
from datetime import date
from pathlib import Path

import yaml

from ..chinese import t2s
from .books import BOOKS, FOUR_GOSPELS

TARGETS = ("zh", "es")


def norm_key(v: str, lower: bool = True) -> str:
    """'Life-giving  Spirit' -> 'life giving spirit' (hyphens and spacing don't matter)."""
    v = re.sub(r"[\s\-‐–]+", " ", straight(v).strip())
    return v.lower() if lower else v


def straight(v: str) -> str:
    """A Mac turns ' into ’ while typing; the speech recognizer writes '."""
    return re.sub(r"[‘’ʼ]", "'", v)


def slug(s: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")
    return s or "entry"


@dataclass
class Entry:
    id: str
    en: list[str]
    zh_hant: str = ""
    zh_hans: str = ""          # blank = derive from zh_hant
    es: str = ""
    note: str = ""
    category: str = "term"
    always: bool = False       # always include in the translator's standing instructions
    case_sensitive: bool = False
    review: bool = False       # starter entry that a native speaker should confirm
    disabled: bool = False
    updated: str = ""          # YYYY-MM-DD of the last change made in the app (edits file only)
    layer: str = "base"        # base | user | session | bible (not stored)

    @classmethod
    def from_dict(cls, d: dict, layer: str) -> "Entry":
        en = d.get("en") or []
        if isinstance(en, str):
            en = [en]
        en = [straight(str(x)).strip() for x in en if str(x).strip()]
        eid = str(d.get("id") or (slug(en[0]) if en else "")).strip()
        if not eid:
            raise ValueError("entry needs an id or at least one English variant")
        return cls(
            id=eid, en=en,
            zh_hant=str(d.get("zh_hant") or "").strip(),
            zh_hans=str(d.get("zh_hans") or "").strip(),
            es=str(d.get("es") or "").strip(),
            note=str(d.get("note") or "").strip(),
            category=str(d.get("category") or "term").strip(),
            always=bool(d.get("always", False)),
            case_sensitive=bool(d.get("case_sensitive", False)),
            review=bool(d.get("review", False)),
            disabled=bool(d.get("disabled", False)),
            updated=str(d.get("updated") or "").strip(),
            layer=layer,
        )

    def to_yaml_dict(self) -> dict:
        d = asdict(self)
        d.pop("layer")
        # keep the file tidy: drop defaults
        for k, default in (("zh_hans", ""), ("es", ""), ("note", ""), ("always", False),
                           ("case_sensitive", False), ("review", False), ("disabled", False),
                           ("updated", "")):
            if d.get(k) == default:
                d.pop(k)
        return d

    @property
    def hans(self) -> str:
        return self.zh_hans or t2s(self.zh_hant)

    def render(self, target: str) -> str | None:
        """One glossary line for the prompt, or None if the entry has nothing for this target."""
        val = self.zh_hant if target == "zh" else self.es if target == "es" else ""
        if not val or not self.en:
            return None
        src = " / ".join(f'"{v}"' for v in self.en[:4])
        line = f"- {src} → {val}"
        if self.note:
            line += f"  ({self.note})"
        return line


@dataclass
class Session:
    title: str = ""
    speaker: str = ""
    passage: str = ""
    notes: str = ""
    terms: str = ""   # quick terms, one per line: English = 中文  (optionally  | Español)

    def block(self) -> str:
        parts = []
        if self.title:
            parts.append(f"Message title: {self.title}")
        if self.speaker:
            parts.append(f"Speaker: {self.speaker}")
        if self.passage:
            parts.append(f"Scripture reading: {self.passage}")
        if self.notes:
            parts.append(f"Notes: {self.notes.strip()}")
        return "\n".join(parts)

    def entries(self) -> list[Entry]:
        out = []
        for i, line in enumerate(self.terms.splitlines()):
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            m = re.split(r"\s*(?:=|→|->)\s*", line, maxsplit=1)
            if len(m) != 2 or not m[0] or not m[1]:
                continue
            en, rest = m
            zh, _, es = rest.partition("|")
            out.append(Entry(id=f"session-{i}", en=[en.strip()], zh_hant=zh.strip(),
                             es=es.strip(), category="session", layer="session"))
        return out


def replace_file(tmp: str | Path, path: Path) -> None:
    """os.replace, trying again for a moment: Windows refuses while another program (antivirus, an
    editor) or thread has either file open."""
    try:
        for wait in (0.01, 0.02, 0.04, 0.08):
            try:
                return os.replace(tmp, path)
            except PermissionError:
                time.sleep(wait)
        os.replace(tmp, path)
    except OSError:
        Path(tmp).unlink(missing_ok=True)
        raise


def _atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=path.name, suffix=".tmp")
    with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
    replace_file(tmp, path)


def _bible_entries() -> list[Entry]:
    """'the book of Ephesians' / 'the Gospel of John' -> book names. Bare names like 'John' or
    'Job' are deliberately not matched (people / ordinary words); references like 'John 3:16'
    are handled by the scripture detector instead."""
    out = []
    for en, _aliases, zh in BOOKS:
        variants = [f"the book of {en}", f"book of {en}"]
        if en in FOUR_GOSPELS:
            variants += [f"the Gospel of {en}", f"Gospel of {en}", f"the Gospel according to {en}"]
        out.append(Entry(id=f"book-{slug(en)}", en=variants, zh_hant=zh, category="bible book",
                         layer="bible"))
    return out


class DuplicateEnglish(ValueError):
    """An English variant already belongs to another active entry."""

    def __init__(self, english: str, existing: Entry):
        super().__init__(f"'{english}' is already in the glossary as {existing.zh_hant or existing.es}.")
        self.existing_id = existing.id


def _today(today: str | None) -> str:
    return today or date.today().isoformat()


class ContextStore:
    def __init__(self, packs_dir: Path, edits: Path | None = None):
        self.base_dir = packs_dir / "base"
        self.user_dir = packs_dir / "user"
        self.user_glossary = edits or packs_dir / "edits" / "glossary.yaml"
        self._legacy_glossary = self.user_dir / "glossary.yaml"   # before the edits file existed
        self._damaged_edits = False   # the edits file did not parse: keep a copy before writing it
        self.session_path = self.user_dir / "session.json"
        self.version = 0
        self.entries: dict[str, Entry] = {}
        self.base_entries: dict[str, Entry] = {}
        self.user_entries: dict[str, Entry] = {}
        self.style: dict[str, list[str]] = {t: [] for t in TARGETS}
        self.session = Session()
        self.asr_fixes_path = self.user_dir / "asr_fixes.txt"
        self._asr_fixes: list[tuple[re.Pattern, str]] = []
        self._ci_re: re.Pattern | None = None
        self._cs_re: re.Pattern | None = None
        self._ci_map: dict[str, Entry] = {}
        self._cs_map: dict[str, Entry] = {}
        self.reload()

    # ---------- loading ----------
    @staticmethod
    def _read_entries(path: Path, layer: str) -> list[Entry]:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or []
        if isinstance(data, dict):
            data = data.get("entries", [])
        out = []
        for d in data:
            try:
                out.append(Entry.from_dict(d, layer))
            except Exception as e:
                print(f"[context] skipping bad entry in {path.name}: {e}")
        return out

    def reload(self) -> None:
        self.base_entries = {e.id: e for e in _bible_entries()}
        self.style = {t: [] for t in TARGETS}
        for folder, layer in ((self.base_dir, "base"), (self.user_dir, "user")):
            if not folder.exists():
                continue
            for p in sorted(folder.glob("*.yaml")):
                if p.name == "style.yaml":
                    data = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
                    for t in TARGETS:
                        self.style[t] += [str(x) for x in (data.get(t) or [])]
                    continue
                if layer == "user" and p.name == "glossary.yaml":
                    continue  # the editable user layer, read below
                # base files, and any extra YAML a user drops into packs/user (e.g. an imported
                # term list), form the lower layer; glossary.yaml can override or disable them.
                for e in self._read_entries(p, "base" if layer == "base" else "import"):
                    self.base_entries[e.id] = e
        self.user_entries = {}
        if not self.user_glossary.exists() and self._legacy_glossary.exists():
            self.user_glossary.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(self._legacy_glossary), self.user_glossary)
            print(f"[context] moved the user glossary to {self.user_glossary}")
        self._damaged_edits = False
        if self.user_glossary.exists():
            try:
                self.user_entries = {e.id: e for e in self._read_entries(self.user_glossary, "user")}
            except Exception as e:
                self._damaged_edits = True
                print(f"[context] cannot read {self.user_glossary.name} ({e}); it is kept as it is "
                      "and copied aside before the next save")
        self._load_asr_fixes()
        if self.session_path.exists():
            try:
                self.session = Session(**json.loads(self.session_path.read_text(encoding="utf-8")))
            except Exception as e:
                print(f"[context] bad session.json: {e}")
        self._rebuild()

    def _rebuild(self) -> None:
        merged = dict(self.base_entries)
        merged.update(self.user_entries)
        self.entries = {k: v for k, v in merged.items() if not v.disabled}
        active = list(self.entries.values()) + self.session.entries()
        self._ci_map, self._cs_map = {}, {}
        for e in active:
            for v in e.en:
                if e.case_sensitive:
                    self._cs_map[norm_key(v, lower=False)] = e
                else:
                    self._ci_map[norm_key(v)] = e
        self._ci_re = self._compile(self._ci_map, re.IGNORECASE)
        self._cs_re = self._compile(self._cs_map, 0)
        self.version += 1

    @staticmethod
    def _compile(m: dict[str, Entry], flags: int) -> re.Pattern | None:
        if not m:
            return None
        alts = "|".join(re.escape(v).replace(r"\ ", r"[\s\-‐–]+")
                        for v in sorted(m, key=len, reverse=True))
        return re.compile(rf"(?<![\w])({alts})(?:s|es|'s|’s)?(?![\w])", flags)

    # ---------- ASR corrections ----------
    @staticmethod
    def _parse_fixes(text: str) -> list[tuple[re.Pattern, str]]:
        out = []
        for line in text.splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            heard, meant = (x.strip() for x in line.split("=", 1))
            if heard and meant:
                pat = re.escape(heard).replace(r"\ ", r"\s+")
                out.append((re.compile(rf"(?<![\w]){pat}(?![\w])", re.IGNORECASE), meant))
        return out

    def _load_asr_fixes(self) -> None:
        fixes = []
        for p in (self.base_dir / "asr_fixes.txt", self.asr_fixes_path):
            if p.exists():
                fixes += self._parse_fixes(p.read_text(encoding="utf-8"))
        self._asr_fixes = fixes

    def fix_asr(self, text: str) -> str:
        """Apply 'heard = meant' corrections for words the recognizer reliably gets wrong."""
        for rx, meant in self._asr_fixes:
            text = rx.sub(meant, text)
        return text

    def user_asr_fixes(self) -> str:
        return self.asr_fixes_path.read_text(encoding="utf-8") if self.asr_fixes_path.exists() else ""

    def set_user_asr_fixes(self, text: str) -> int:
        _atomic_write(self.asr_fixes_path, text)
        self._load_asr_fixes()
        return len(self._asr_fixes)

    # ---------- queries ----------
    def hits(self, text: str) -> list[Entry]:
        """Entries whose English appears in text, in order of first appearance."""
        found: list[tuple[int, int, Entry]] = []
        for rx, table, lower in ((self._cs_re, self._cs_map, False),
                                 (self._ci_re, self._ci_map, True)):
            if rx is None:
                continue
            for m in rx.finditer(text):
                e = table.get(norm_key(m.group(1), lower=lower))
                if e:
                    found.append((m.start(), m.end(), e))
        # longest match wins where the two passes overlap ("God's economy" beats "God")
        found.sort(key=lambda x: (x[0], -(x[1] - x[0])))
        kept, end = [], -1
        for s, t, e in found:
            if s >= end:
                kept.append(e)
                end = t
        seen, out = set(), []
        for e in kept:
            if e.id not in seen:
                seen.add(e.id)
                out.append(e)
        return out

    def always_lines(self, target: str) -> list[str]:
        return [ln for e in self.entries.values() if e.always and (ln := e.render(target))]

    def hans_overrides(self) -> list[tuple[str, str]]:
        """(auto-converted simplified, preferred simplified) for entries with an explicit zh_hans."""
        from ..chinese import tw2sp
        out = []
        for e in list(self.entries.values()) + self.session.entries():
            if e.zh_hant and e.zh_hans:
                auto = tw2sp(e.zh_hant)
                if auto != e.zh_hans:
                    out.append((auto, e.zh_hans))
        return sorted(out, key=lambda x: len(x[0]), reverse=True)

    # ---------- editing ----------
    def edit_snapshot(self) -> ContextStore:
        """Copy on write: edits replace entries, session, and derived indexes wholesale.
        Only the user mapping itself is changed in place by upsert/delete.
        """
        draft = copy(self)
        draft.user_entries = self.user_entries.copy()
        return draft

    def publish(self, draft: ContextStore) -> None:
        """Keep the store identity held by the pipeline and translator."""
        self.__dict__.update(vars(draft))

    def origin(self, e: Entry) -> str:
        """built_in | added | changed | turned_off | this_meeting, as the Glossary page shows it."""
        if e.layer == "session":
            return "this_meeting"
        if e.layer != "user":
            return "built_in"
        if e.id not in self.base_entries:
            return "added"
        return "turned_off" if e.disabled else "changed"

    def list_entries(self) -> list[dict]:
        """Every glossary entry, with its origin; generated Bible-book names are left out."""
        rows = []
        merged = dict(self.base_entries)
        merged.update(self.user_entries)
        # this meeting's quick terms too (read-only there), so it is easy to see they are loaded
        for e in [*merged.values(), *self.session.entries()]:
            if e.layer == "bible":
                continue
            d = asdict(e)
            d["zh_hans_auto"] = e.hans
            d["overrides_base"] = e.layer == "user" and e.id in self.base_entries
            d["origin"] = self.origin(e)
            rows.append(d)
        rows.sort(key=lambda d: (d["category"] == "bible book", d["category"],
                                 d["en"][0].lower() if d["en"] else ""))
        return rows

    def _save_user(self, today: str | None = None) -> None:
        if self._damaged_edits and self.user_glossary.exists():
            shutil.copyfile(self.user_glossary,
                            self.user_glossary.with_name(f"{self.user_glossary.name}.broken-{_today(today)}"))
            self._damaged_edits = False
        data = [self.user_entries[k].to_yaml_dict() for k in sorted(self.user_entries)]
        header = ("# Glossary changes made in the Cue app. Entries here override the shipped\n"
                  "# glossary (packs/base) with the same id; disabled: true turns one off.\n")
        _atomic_write(self.user_glossary,
                      header + yaml.safe_dump(data, allow_unicode=True, sort_keys=False))

    def find_english(self, english: str, exclude_id: str = "") -> Entry | None:
        """The active entry that owns this English (case, spacing and hyphens ignored, except for
        case-sensitive entries), other than `exclude_id`."""
        for e in self.entries.values():
            if e.id == exclude_id:
                continue
            for v in e.en:
                if norm_key(v, lower=not e.case_sensitive) == norm_key(english, lower=not e.case_sensitive):
                    return e
        return None

    def _new_id(self, english: str) -> str:
        base = slug(english)
        eid, n = base, 1
        while eid in self.base_entries or eid in self.user_entries:
            n += 1
            eid = f"{base}-{n}"
        return eid

    def upsert(self, d: dict, today: str | None = None) -> Entry:
        e = Entry.from_dict(d, "user")
        if not e.en:
            raise ValueError("at least one English variant is required")
        if not (e.zh_hant or e.es or e.disabled):
            raise ValueError("give a Chinese or Spanish rendering")
        if not str(d.get("id") or "").strip():
            e.id = self._new_id(e.en[0])
        if not e.disabled:
            for v in e.en:
                other = self.find_english(v, exclude_id=e.id)
                if other:
                    raise DuplicateEnglish(v, other)
        e.updated = _today(today)
        self.user_entries[e.id] = e
        self._save_user(today)
        self._rebuild()
        return e

    def replace_user_entries(self, entries: dict[str, Entry]) -> None:
        """All of the edits at once (an import): one save, one rebuild."""
        self.user_entries = dict(entries)
        self._save_user()
        self._rebuild()

    def delete(self, eid: str, today: str | None = None) -> str:
        """Remove a user entry. Deleting a base entry (with no user override) disables it."""
        if eid in self.user_entries:
            del self.user_entries[eid]
            result = "reverted to base" if eid in self.base_entries else "deleted"
        elif eid in self.base_entries:
            b = self.base_entries[eid]
            self.user_entries[eid] = Entry(**{**asdict(b), "disabled": True, "layer": "user",
                                              "updated": _today(today)})
            result = "disabled"
        else:
            raise KeyError(eid)
        self._save_user(today)
        self._rebuild()
        return result

    def set_session(self, d: dict) -> Session:
        allowed = {k: str(d.get(k, "") or "") for k in Session.__dataclass_fields__}
        self.session = Session(**allowed)
        _atomic_write(self.session_path, json.dumps(asdict(self.session), ensure_ascii=False, indent=2))
        self._rebuild()
        return self.session
