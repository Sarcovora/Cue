"""Build and verify an offline Traditional Chinese scripture database from an authorized local export.

    python -m cue.offline_scripture check  --verses V.json --inventory I.json [--notes N.json] [--headings H.json]
    python -m cue.offline_scripture import --verses V.json --inventory I.json [--notes N.json] [--headings H.json] --out DIR
    python -m cue.offline_scripture verify DIR --inventory I.json [--verses V.json] [--notes N.json] [--headings H.json]

This module never uses the network, never changes the text it is given, never prints it, and
installs all of it or nothing. It does not turn on the desktop app's reader. File formats, what an
export needs, and the permissions required first: docs/OFFLINE_SCRIPTURE.md.
"""
from __future__ import annotations

import contextlib
import ctypes
import errno
import json
import os
import re
import secrets
import shutil
import stat
import sys
from collections.abc import Iterator
from dataclasses import dataclass
from itertools import groupby
from pathlib import Path

from .chinese import t2s
from .context.books import BOOKS, CHAPTERS
from .offline_notes import _Parser, _has_no_acl

REPO = Path(__file__).resolve().parent.parent
POSIX = os.name == "posix"     # elsewhere, mode bits don't keep other users out

Loc = tuple[int, int, int]     # book 1-66, chapter, verse
Verses = dict[Loc, str]
Headings = dict[Loc, str]
Notes = dict[Loc, list[str]]   # only places that have notes; verse 0 is the heading of a psalm

_NAMES = [en for en, _aliases, _zh in BOOKS]
_BOOK_NO = {en: i for i, en in enumerate(_NAMES, 1)}
_PSALMS = _BOOK_NO["Psalms"]
# what the desktop app is willing to read
MAX_CHAPTER_BYTES = 4 * 1024 * 1024
MAX_MANIFEST_BYTES = 64 * 1024
MAX_VERSE = 176
_KEY = re.compile(r"(.+) (0|[1-9][0-9]{0,2}):(0|[1-9][0-9]{0,2})")
# control characters other than a line break, lone surrogates, a stray BOM, and the character
# decoders put in place of bytes they could not read
_DAMAGE = re.compile("[\x00-\x09\x0b-\x1f\x7f-\x9f\ud800-\udfff\ufeff\ufffd]")
_HAN = re.compile("[\u3400-\u9fff\uf900-\ufaff\U00020000-\U0003ffff]")


@dataclass(frozen=True)
class Issue:
    """One problem. `where` and `detail` name places only: never put text from a file in them."""
    kind: str
    where: str
    detail: str = ""


class ScriptureError(Exception):
    """The data or destination was refused. `issues` has every problem found."""

    def __init__(self, issues: list[Issue]):
        super().__init__(f"{len(issues)} problem(s): " + ", ".join(sorted({i.kind for i in issues})))
        self.issues = issues


@dataclass(frozen=True)
class Inventory:
    last_verse: dict[tuple[int, int], int]   # (book, chapter) -> number of its last verse
    omitted: frozenset[Loc]                  # numbers this edition does not print


def _label(loc: Loc) -> str:
    return f"{_NAMES[loc[0] - 1]} {loc[1]}:{loc[2]}"


def _parse_key(key: str) -> Loc | None:
    m = _KEY.fullmatch(key)
    if not m or m[1] not in _BOOK_NO:
        return None
    return _BOOK_NO[m[1]], int(m[2]), int(m[3])


def _is_heading(loc: Loc) -> bool:
    """Whether loc is the heading of a real psalm: a place for notes, never a verse."""
    book, chapter, verse = loc
    return book == _PSALMS and verse == 0 and 1 <= chapter <= CHAPTERS["Psalms"]


# ---------------- access
def _is_private(fd: int) -> bool:
    """Whether only this user can reach the open file or folder, by its mode or by an ACL."""
    info = os.fstat(fd)
    return info.st_uid == os.getuid() and not info.st_mode & 0o077 and _has_no_acl(fd)


def _not_private(where: str) -> Issue:
    return Issue("not_private", where, "other users may have access")


@contextlib.contextmanager
def _open_folder(path, where: str, inside: int | None = None) -> Iterator[int]:
    """A descriptor of a real folder, never of what a link leads to. With `inside`, an open folder,
    path is a name in it."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=inside)
    except FileNotFoundError:
        raise ScriptureError([Issue("missing_file", where, "no such folder")]) from None
    except OSError as e:
        if e.errno not in (errno.ELOOP, errno.ENOTDIR):
            raise
        link = stat.S_ISLNK(os.stat(path, dir_fd=inside, follow_symlinks=False).st_mode)
        raise ScriptureError([Issue("symlink", where) if link
                              else Issue("unexpected_file", where, "not a folder")]) from None
    try:
        yield fd
    finally:
        os.close(fd)


# ---------------- reading JSON
class _Pairs(list):
    """A JSON object as its (key, value) pairs, so that repeated keys are not lost."""


def _too_large(where: str, limit: int) -> Issue:
    return Issue("too_large", where, f"the desktop app reads at most {limit} bytes")


def _read_json(path, where: str, limit: int | None = None, inside: int | None = None) -> _Pairs:
    """The top-level object of a regular UTF-8 JSON file. Errors never quote the content.
    With `inside`, an open folder of the database, path is a name in it and must be private."""
    def bad(detail: str) -> ScriptureError:
        return ScriptureError([Issue("bad_file", where, detail)])

    try:
        if not stat.S_ISREG(os.stat(path, dir_fd=inside, follow_symlinks=False).st_mode):
            raise bad("not a regular file (links are not followed)")
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0),
                     dir_fd=inside)
        with os.fdopen(fd, "rb") as f:
            if inside is not None and not _is_private(fd):
                raise ScriptureError([_not_private(where)])
            raw = f.read() if limit is None else f.read(limit + 1)
    except OSError:
        raise bad("could not be read") from None
    if limit is not None and len(raw) > limit:
        raise ScriptureError([_too_large(where, limit)])
    try:
        value = json.loads(raw.decode("utf-8"), object_pairs_hook=_Pairs)
    except UnicodeDecodeError as e:
        raise bad(f"not UTF-8 at byte {e.start}") from None
    except json.JSONDecodeError as e:
        raise bad(f"not valid JSON at line {e.lineno}, column {e.colno}") from None
    except (ValueError, RecursionError):
        raise bad("not valid JSON") from None
    if not isinstance(value, _Pairs):
        raise bad("must be a JSON object")
    return value


def _fields(value, names: set[str]) -> dict | None:
    """value as a dict if it is an object with exactly these keys, each once."""
    if not isinstance(value, _Pairs) or len(value) != len(names) or {k for k, _ in value} != names:
        return None
    return dict(value)


def _is_int(value) -> bool:
    return type(value) is int      # True is an int to Python, but not in the format


def _text_problem(text, chinese: bool) -> str | None:
    if not isinstance(text, str):
        return "not_text"
    if not text.strip():
        return "empty_text"
    if _DAMAGE.search(text):
        return "damaged_text"
    return "no_chinese" if chinese and not _HAN.search(text) else None


def _note_issues(loc: Loc, items: list) -> list[Issue]:
    problems = ((n, _text_problem(text, chinese=False)) for n, text in enumerate(items, 1))
    return [Issue(problem, f"{_label(loc)} note {n}") for n, problem in problems if problem]


# ---------------- the inputs
def _references(pairs: _Pairs, file: str, issues: list[Issue], headings: bool = False):
    """(loc, value) for each usable key of a reference map; the others are reported."""
    seen = set()
    for n, (key, value) in enumerate(pairs, 1):
        loc = _parse_key(key)
        if loc is None:            # not echoed: a broken key could hold text
            issues.append(Issue("bad_key", f"entry {n}", f"{file}: not like \"1 Corinthians 15:45\""))
        elif 0 in loc and not (headings and _is_heading(loc)):
            issues.append(Issue("wrong_bounds", _label(loc), f"{file}: numbers start at 1"
                                " (only headings and notes may use Psalms 1:0 to 150:0)"))
        elif loc in seen:
            issues.append(Issue("duplicate_key", _label(loc), f"{file}: entry {n}"))
        else:
            seen.add(loc)
            yield loc, value


def _load_verses(path: Path, issues: list[Issue]) -> Verses:
    verses: Verses = {}
    for loc, text in _references(_read_json(path, "verses"), "verses", issues):
        verses[loc] = text
        problem = _text_problem(text, chinese=True)
        if problem:
            issues.append(Issue(problem, _label(loc)))
    texts = [t for t in verses.values() if isinstance(t, str) and _HAN.search(t)]
    if texts and all(t2s(t) == t for t in texts):
        issues.append(Issue("not_traditional", "verses", "no Traditional character in the whole file"))
    return verses


def _load_notes(path: Path, issues: list[Issue]) -> Notes:
    notes: Notes = {}
    for loc, items in _references(_read_json(path, "notes"), "notes", issues, headings=True):
        if not isinstance(items, list) or isinstance(items, _Pairs):
            issues.append(Issue("not_text", _label(loc), "notes must be a list of strings"))
            items = []
        issues += _note_issues(loc, items)
        notes[loc] = items
    return notes


def _with_notes(notes: Notes) -> Notes:
    """Without the places whose list is empty: the database does not record those."""
    return {loc: items for loc, items in notes.items() if items}


def _load_inventory(path: Path) -> Inventory:
    issues: list[Issue] = []

    def bad(where: str, detail: str) -> None:
        issues.append(Issue("bad_inventory", where, detail))

    top = _fields(_read_json(path, "inventory"), {"schema", "edition", "source", "verses", "omitted"})
    if top is None:
        bad("inventory", "needs exactly schema, edition, source, verses, omitted")
        raise ScriptureError(issues)
    if not _is_int(top["schema"]) or top["schema"] != 1:
        bad("schema", "must be 1")
    for name in ("edition", "source"):
        if not isinstance(top[name], str) or not top[name].strip():
            bad(name, "must say which edition this is and where the counts came from")

    last: dict[tuple[int, int], int] = {}
    pairs = top["verses"] if isinstance(top["verses"], _Pairs) else _Pairs()
    if len({k for k, _ in pairs}) != len(pairs) or not {k for k, _ in pairs} <= set(_NAMES):
        bad("verses", "a book is repeated or is not one of the 66")
    table = dict(pairs)
    for book, name in enumerate(_NAMES, 1):
        counts = table.get(name)
        if not isinstance(counts, list) or len(counts) != CHAPTERS[name]:
            bad(name, f"needs a list of {CHAPTERS[name]} verse counts")
            continue
        for chapter, count in enumerate(counts, 1):
            if not _is_int(count) or not 1 <= count <= MAX_VERSE:
                bad(f"{name} {chapter}", f"not a verse count from 1 to {MAX_VERSE}")
            else:
                last[book, chapter] = count

    omitted: set[Loc] = set()
    if not isinstance(top["omitted"], _Pairs):
        bad("omitted", "must be an object of reference: reason")
    else:
        for n, (key, reason) in enumerate(top["omitted"], 1):
            loc = _parse_key(key)
            if loc is None or loc in omitted:
                bad(f"omitted entry {n}", "repeated, or not a reference")
                continue
            if not isinstance(reason, str) or not reason.strip():
                bad(_label(loc), "an omission needs a reason")
            if not 1 <= loc[2] <= last.get(loc[:2], 0):
                bad(_label(loc), "omitted, but outside the chapter")
            omitted.add(loc)
    for (book, chapter), count in last.items():
        if all((book, chapter, v) in omitted for v in range(1, count + 1)):
            bad(f"{_NAMES[book - 1]} {chapter}", "every verse is omitted")
    if issues:
        raise ScriptureError(issues)
    return Inventory(last, frozenset(omitted))


def _compare(verses: Verses, notes: Notes, inventory: Inventory) -> list[Issue]:
    """Everything that is missing from, or should not be in, a complete Bible of this edition."""
    issues: list[Issue] = []
    chapters: dict[tuple[int, int], set[int]] = {}
    for book, chapter, verse in verses:
        chapters.setdefault((book, chapter), set()).add(verse)
    for (book, chapter), count in inventory.last_verse.items():
        have = chapters.pop((book, chapter), None)
        if have is None:
            issues.append(Issue("missing_chapter", f"{_NAMES[book - 1]} {chapter}"))
            continue
        for verse in sorted(have | set(range(1, count + 1))):
            loc = (book, chapter, verse)
            if verse > count:
                issues.append(Issue("extra_verse", _label(loc), f"the inventory ends at {count}"))
            elif verse in have and loc in inventory.omitted:
                issues.append(Issue("unexpected_verse", _label(loc), "the inventory says omitted"))
            elif verse not in have and loc not in inventory.omitted:
                issues.append(Issue("missing_verse", _label(loc)))
    for book, chapter in sorted(chapters):
        name = _NAMES[book - 1]
        issues.append(Issue("extra_chapter", f"{name} {chapter}", f"{name} has {CHAPTERS[name]}"))
    for loc in sorted(notes.keys() - verses.keys()):
        if not _is_heading(loc):
            issues.append(Issue("orphan_note", _label(loc), "no such verse in the export"))
    return issues


def _record_heading(headings: Headings, loc: Loc, text, issues: list[Issue]) -> None:
    problem = _text_problem(text, chinese=False)
    if problem:
        issues.append(Issue(problem, _label(loc)))
    else:
        headings[loc] = text


def _load_headings(path: Path, issues: list[Issue]) -> Headings:
    headings: Headings = {}
    pairs = _read_json(path, "headings")
    for loc, text in _references(pairs, "headings", issues, headings=True):
        if not _is_heading(loc):
            issues.append(Issue("wrong_bounds", _label(loc), "headings require Psalms 1:0 to 150:0"))
        else:
            _record_heading(headings, loc, text, issues)
    return headings


def check_export(verses_path, inventory_path, notes_path=None, headings_path=None) -> tuple[Verses, Notes]:
    """Validate all inputs and retain the original two-map return contract."""
    return _checked_export(verses_path, inventory_path, notes_path, headings_path)[:2]


def _checked_export(verses_path, inventory_path, notes_path, headings_path) -> tuple[Verses, Notes, Headings]:
    """The export, if it is complete and sound; otherwise ScriptureError with every problem."""
    issues: list[Issue] = []

    def attempt(load, *args):
        try:
            return load(*args)
        except ScriptureError as e:
            issues.extend(e.issues)
            return None

    inventory = attempt(_load_inventory, Path(inventory_path))
    verses = attempt(_load_verses, Path(verses_path), issues)
    notes = attempt(_load_notes, Path(notes_path), issues) if notes_path is not None else {}
    headings = attempt(_load_headings, Path(headings_path), issues) if headings_path is not None else {}
    if inventory is not None and verses is not None:
        issues.extend(_compare(verses, notes or {}, inventory))
    if issues:
        raise ScriptureError(issues)
    notes = _with_notes(notes)
    issues = [_too_large(f"{_NAMES[book - 1]} {chapter}", MAX_CHAPTER_BYTES)
              for book, chapter, data in _chapter_files(verses, notes, headings)
              if len(data) > MAX_CHAPTER_BYTES]
    if issues:
        raise ScriptureError(issues)
    return verses, notes, headings


# ---------------- the database format
def _manifest(verses: Verses, notes: Notes) -> dict:
    return {"schema": 1, "language": "zh-Hant", "complete": True, "books": len(BOOKS),
            "chapters": sum(CHAPTERS.values()), "verses": len(verses),
            "notes": sum(len(items) for items in notes.values())}


def _chapter_path(book: int, chapter: int) -> str:
    return f"chapters/{book}/{chapter}.json"


def _encode(value: dict) -> bytes:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def _refuse_unless_private(fd: int) -> None:
    """Check what was really made: it can inherit an ACL, and a mode asked for is not always given."""
    if not _is_private(fd):
        raise ScriptureError([Issue("not_private", "out", "what is made there is not private to you;"
                                                          " choose another folder")])


def _write_file(folder: int, name: str, data: bytes) -> None:
    fd = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600,
                 dir_fd=folder)
    with os.fdopen(fd, "wb") as f:
        _refuse_unless_private(fd)
        f.write(data)
        f.flush()
        os.fsync(f.fileno())


@contextlib.contextmanager
def _make_folder(parent: int, name: str) -> Iterator[int]:
    os.mkdir(name, 0o700, dir_fd=parent)
    with _open_folder(name, "out", parent) as fd:
        _refuse_unless_private(fd)
        yield fd
        os.fsync(fd)


def _chapter_files(verses: Verses, notes: Notes, headings: Headings) -> Iterator[tuple[int, int, bytes]]:
    """(book, chapter, content) of every chapter file."""
    chapters: dict[tuple[int, int], list[dict]] = {}
    for loc in sorted(verses):
        chapters.setdefault(loc[:2], []).append(
            {"verse": loc[2], "text": verses[loc], "notes": notes.get(loc, [])})
    for (book, chapter), items in chapters.items():
        doc: dict = {"book": book, "chapter": chapter}
        if (book, chapter, 0) in headings:
            doc["heading"] = headings[book, chapter, 0]
        if notes.get((book, chapter, 0)):
            doc["heading_notes"] = notes[book, chapter, 0]
        yield book, chapter, _encode(doc | {"verses": items})


def _write_database(root: int, verses: Verses, notes: Notes, headings: Headings) -> None:
    """Fill the empty folder root, once it is seen to be private; the manifest goes last."""
    _refuse_unless_private(root)
    with _make_folder(root, "chapters") as chapters:
        for book, group in groupby(_chapter_files(verses, notes, headings), key=lambda row: row[0]):
            with _make_folder(chapters, str(book)) as folder:
                for _, chapter, data in group:
                    _write_file(folder, f"{chapter}.json", data)
    _write_file(root, "manifest.json", _encode(_manifest(verses, notes)))
    os.fsync(root)


def _scan_files(root: int) -> list[Issue]:
    """In the open folder root: exactly the right files and folders, none of them links, and the
    folders private to this user. (Files are checked when they are opened to be read.)"""
    files = {"manifest.json"} | {_chapter_path(b, c) for b, name in enumerate(_NAMES, 1)
                                 for c in range(1, CHAPTERS[name] + 1)}
    folders = {"chapters"} | {f"chapters/{b}" for b in range(1, len(BOOKS) + 1)}
    issues: list[Issue] = []
    found: set[str] = set()

    def scan(fd: int, folder: str) -> None:
        if not _is_private(fd):
            issues.append(_not_private(folder or "."))
        with os.scandir(fd) as entries:
            for entry in entries:
                rel = f"{folder}/{entry.name}" if folder else entry.name
                if entry.is_symlink():
                    where = rel if rel in files or rel in folders else folder or "."
                    issues.append(Issue("symlink", where))
                    found.add(rel)
                elif rel in folders and entry.is_dir(follow_symlinks=False):
                    with _open_folder(entry.name, rel, fd) as inner:
                        scan(inner, rel)
                elif rel in files and entry.is_file(follow_symlinks=False):
                    found.add(rel)
                else:
                    issues.append(Issue("unexpected_file", folder or "."))

    scan(root, "")
    issues += [Issue("missing_file", rel) for rel in sorted(files - found)]
    return issues


def _read_chapter(folder: int, book: int, chapter: int, verses: Verses, notes: Notes,
                  headings: Headings) -> list[Issue]:
    """Read a chapter from the open folder of its book."""
    rel = _chapter_path(book, chapter)
    bad = [Issue("bad_chapter", rel, "does not follow the format")]
    top = _read_json(f"{chapter}.json", rel, MAX_CHAPTER_BYTES, folder)
    heading = (book, chapter, 0)
    names = {"book", "chapter", "verses"}
    if _is_heading(heading):
        names.update(k for k, _ in top if k in ("heading", "heading_notes"))
    doc = _fields(top, names)
    if (doc is None or not _is_int(doc["book"]) or not _is_int(doc["chapter"])
            or (doc["book"], doc["chapter"]) != (book, chapter)
            or not isinstance(doc["verses"], list)):
        return bad
    issues: list[Issue] = []
    if "heading" in doc:
        _record_heading(headings, heading, doc["heading"], issues)
    if "heading_notes" in doc:
        items = doc["heading_notes"]
        if not isinstance(items, list) or isinstance(items, _Pairs) or not items:
            return bad             # without heading notes the field is left out, never empty
        notes[heading] = items
        issues += _note_issues(heading, items)
    previous = 0
    for item in doc["verses"]:
        item = _fields(item, {"verse", "text", "notes"})
        if (item is None or not _is_int(item["verse"])
                or not previous < item["verse"] <= MAX_VERSE
                or not isinstance(item["notes"], list) or isinstance(item["notes"], _Pairs)):
            return bad
        previous = item["verse"]
        loc = (book, chapter, previous)
        verses[loc] = item["text"]
        if item["notes"]:
            notes[loc] = item["notes"]
        problem = _text_problem(item["text"], chinese=True)
        if problem:
            issues.append(Issue(problem, _label(loc)))
        issues += _note_issues(loc, item["notes"])
    return issues


def _read_database(root: Path | int) -> tuple[dict, Verses, Notes, Headings]:
    """A database whose files, format and manifest are all right; otherwise ScriptureError."""
    if not POSIX:
        raise ScriptureError([Issue("not_private", ".", "privacy can't be checked on this system yet")])
    verses: Verses = {}
    notes: Notes = {}
    headings: Headings = {}
    with (contextlib.nullcontext(root) if isinstance(root, int) else _open_folder(root, ".")) as top:
        issues = _scan_files(top)
        if issues:
            raise ScriptureError(issues)
        with _open_folder("chapters", "chapters", top) as chapters:
            for book, name in enumerate(_NAMES, 1):
                with _open_folder(str(book), f"chapters/{book}", chapters) as folder:
                    for chapter in range(1, CHAPTERS[name] + 1):
                        try:
                            issues += _read_chapter(folder, book, chapter, verses, notes, headings)
                        except ScriptureError as e:
                            issues += e.issues
        if issues:
            raise ScriptureError(issues)
        expected = _manifest(verses, notes)
        manifest = _fields(_read_json("manifest.json", "manifest.json", MAX_MANIFEST_BYTES, top),
                           set(expected))
    if manifest is None:
        raise ScriptureError([Issue("bad_manifest", "manifest.json", "does not follow the format")])
    issues = [Issue("bad_manifest", k, "does not match the chapters") for k, v in expected.items()
              if type(manifest[k]) is not type(v) or manifest[k] != v]
    if issues:
        raise ScriptureError(issues)
    return manifest, verses, notes, headings


def _differences(kind: str, original: dict, installed: dict) -> list[Issue]:
    """Where the database is not exactly the original. Says which note differs, never how."""
    issues: list[Issue] = []
    for loc in sorted(original.keys() | installed.keys()):
        if loc not in installed:
            issues.append(Issue(kind, _label(loc), "only in the original"))
        elif loc not in original:
            issues.append(Issue(kind, _label(loc), "only in the database"))
        elif original[loc] == installed[loc]:
            continue
        elif isinstance(original[loc], str):
            issues.append(Issue(kind, _label(loc), "the text differs"))
        elif len(original[loc]) != len(installed[loc]):
            issues.append(Issue(kind, _label(loc), f"{len(original[loc])} notes in the original, "
                                                   f"{len(installed[loc])} in the database"))
        else:
            issues += [Issue(kind, f"{_label(loc)} note {n}", "the text differs")
                       for n, (a, b) in enumerate(zip(original[loc], installed[loc]), 1) if a != b]
    return issues


def verify_database(root, inventory_path, verses_path=None, notes_path=None, headings_path=None) -> dict:
    """The manifest of a complete, private, well-formed database; otherwise ScriptureError.
    With an original export file, its text must also be exactly what the database holds."""
    inventory = _load_inventory(Path(inventory_path))
    manifest, verses, notes, headings = _read_database(Path(root))
    issues = _compare(verses, notes, inventory)
    if issues:
        raise ScriptureError(issues)
    unsound: list[Issue] = []
    old_verses = _load_verses(Path(verses_path), unsound) if verses_path is not None else verses
    old_notes = _load_notes(Path(notes_path), unsound) if notes_path is not None else notes
    old_headings = _load_headings(Path(headings_path), unsound) if headings_path is not None else headings
    if unsound:      # comparing with a faulty original would mislead
        raise ScriptureError([Issue(i.kind, i.where, i.detail or "in the original export")
                              for i in unsound])
    issues = (_differences("verse_mismatch", old_verses, verses)
              + _differences("note_mismatch", _with_notes(old_notes), notes)
              + _differences("heading_mismatch", old_headings, headings))
    if issues:
        raise ScriptureError(issues)
    return manifest


# ---------------- publishing
@contextlib.contextmanager
def _destination(out) -> Iterator[tuple[Path, int]]:
    """Keep the checked parent open. Never follow a link in any component."""
    def bad(detail: str) -> ScriptureError:
        return ScriptureError([Issue("bad_destination", "out", detail)])

    if not POSIX:
        raise bad("this system's file permissions are not supported yet")
    try:
        out = Path.cwd() / Path(out).expanduser()
    except RuntimeError:
        raise bad("cannot determine home directory") from None
    if ".." in out.parts or not out.name:
        raise bad("give a plain path without ..")
    with contextlib.ExitStack() as stack:
        try:
            fd = None
            for part in out.parent.parts:
                fd = stack.enter_context(_open_folder(part, "out", fd))
                if os.path.samestat(os.fstat(fd), REPO.stat()):
                    raise bad("inside a source repository")
                try:
                    os.stat(".git", dir_fd=fd, follow_symlinks=False)
                except FileNotFoundError:
                    continue
                raise bad("inside a source repository")
            assert fd is not None
            info = os.fstat(fd)
            no_acl = _has_no_acl(fd)
        except ScriptureError as e:
            if e.issues[0].kind == "bad_destination":
                raise
            raise bad("the parent path must contain only real folders") from None
        except OSError:
            raise bad("the parent is not a folder that can be opened") from None
        if info.st_uid != os.getuid() or info.st_mode & 0o022:
            raise bad("the parent folder must be yours, and not writable by others")
        if not no_acl:
            raise bad("the parent folder has an access control list, or it could not be read")
        try:
            os.stat(out.name, dir_fd=fd, follow_symlinks=False)
        except FileNotFoundError:
            pass
        else:
            raise bad("already exists; nothing is ever overwritten")
        yield out, fd


def _publish(parent: int, staging: str, out: str) -> None:
    """Move staging to out in one step, or refuse. os.rename() would replace an empty folder."""
    def bad(detail: str) -> ScriptureError:
        return ScriptureError([Issue("bad_destination", "out", detail)])

    unsupported = "this system or disk can't publish without the risk of overwriting"
    old, new = os.fsencode(staging), os.fsencode(out)
    try:
        libc = ctypes.CDLL(None, use_errno=True)
        if sys.platform == "darwin":
            rename = libc.renameatx_np
            flags = 0x4                              # RENAME_EXCL
        elif sys.platform == "linux":
            rename = libc.renameat2
            flags = 0x1                              # RENAME_NOREPLACE
        else:
            raise bad(unsupported)
    except AttributeError:                            # an older C library
        raise bad(unsupported) from None
    rename.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint]
    rename.restype = ctypes.c_int
    ctypes.set_errno(0)
    if rename(parent, old, parent, new, flags) == 0:
        return
    code = ctypes.get_errno()
    if code == errno.EEXIST:
        raise bad("already exists; nothing is ever overwritten")
    if code in (errno.ENOTSUP, errno.ENOSYS, errno.EINVAL):
        raise bad(unsupported)
    raise OSError(code, os.strerror(code))


def import_database(verses_path, inventory_path, out, notes_path=None, headings_path=None) -> dict:
    """Check the export, then publish it as the new folder out in one step. Returns the manifest."""
    with _destination(out) as (out, parent):
        verses, notes, headings = _checked_export(verses_path, inventory_path, notes_path, headings_path)
        staging = f".{out.name}.partial-{secrets.token_hex(16)}"
        os.mkdir(staging, 0o700, dir_fd=parent)
        try:
            with _open_folder(staging, "out", parent) as root:
                _write_database(root, verses, notes, headings)
                manifest, *written = _read_database(root)
                if written != [verses, notes, headings]:
                    raise ScriptureError([Issue("write_mismatch", "out", "the disk copy differs")])
                with _destination(out) as (_, current):
                    if not os.path.samestat(os.fstat(parent), os.fstat(current)):
                        raise ScriptureError([Issue("bad_destination", "out", "parent changed")])
                _publish(parent, staging, out.name)
        except BaseException:
            try:
                shutil.rmtree(staging, dir_fd=parent)
            except OSError:
                print("[offline] unfinished copy could not be removed", file=sys.stderr)
            raise
        with contextlib.suppress(OSError):     # already published; this only guards a power cut
            os.fsync(parent)
        return manifest


# ---------------- command line
def _report(issues: list[Issue], limit: int | None) -> None:
    kinds: dict[str, list[Issue]] = {}
    for issue in issues:
        kinds.setdefault(issue.kind, []).append(issue)
    print(f"Refused: {len(issues)} problem(s).", file=sys.stderr)
    for kind, group in kinds.items():
        print(f"{kind}: {len(group)}", file=sys.stderr)
        for issue in group[:limit]:
            line = f"  {issue.where}" + (f" ({issue.detail})" if issue.detail else "")
            print(line.encode("ascii", "backslashreplace").decode(), file=sys.stderr)
        if limit is not None and len(group) > limit:
            print(f"  ... and {len(group) - limit} more (--all)", file=sys.stderr)


def main(argv: list[str] | None = None) -> int:
    ap = _Parser(prog="python -m cue.offline_scripture",
                 description="Offline scripture database from an authorized export")
    sub = ap.add_subparsers(dest="command", required=True)
    for name, text in (("check", "check an export; writes nothing"),
                       ("import", "check an export and publish it as a new private folder"),
                       ("verify", "check a published folder")):
        p = sub.add_parser(name, help=text)
        verify = name == "verify"
        if verify:
            p.add_argument("root")
        p.add_argument("--verses", required=not verify,
                       help="original verses, to compare the text with" if verify else None)
        p.add_argument("--notes", help="original notes, to compare the text with" if verify else None)
        p.add_argument("--headings", help="original psalm headings keyed by Psalms N:0")
        p.add_argument("--inventory", required=True)
        if name == "import":
            p.add_argument("--out", required=True)
        p.add_argument("--all", action="store_true", help="list every problem, not 10 of each kind")
    a = ap.parse_args(argv)
    try:
        if a.command == "check":
            counts = _manifest(*check_export(a.verses, a.inventory, a.notes, a.headings))
        elif a.command == "import":
            counts = import_database(a.verses, a.inventory, a.out, a.notes, a.headings)
        else:
            counts = verify_database(a.root, a.inventory, a.verses, a.notes, a.headings)
    except ScriptureError as e:
        _report(e.issues, None if a.all else 10)
        return 1
    except OSError as e:
        reason = "No space left on device" if e.errno == errno.ENOSPC else "file operation failed"
        print(f"Failed, nothing was published: {reason}", file=sys.stderr)
        return 1
    done = {"check": "The export is complete (nothing written)", "import": "Published",
            "verify": "Verified"}[a.command]
    print(f"{done}: {counts['chapters']} chapters, {counts['verses']} verses, {counts['notes']} notes")
    if a.command == "verify":
        for name, path in (("verses", a.verses), ("notes", a.notes), ("headings", a.headings)):
            print(f"{name} match the original" if path is not None
                  else f"{name} not compared with an original (--{name})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
