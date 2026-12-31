"""Turn chapter files of Chinese footnotes, already on this machine, into one private JSON file.

    python -m cue.offline_notes SOURCE --audit-only
    python -m cue.offline_notes SOURCE --output /private/folder/notes.json

SOURCE holds <book 1-66>/<chapter>.json, the format cached by cue/footnotes/chinese_notes.py. The
result maps references to notes in number order: {"Psalms 7:0": ["...", "..."]} (verse 0 is a
psalm's heading). Nothing is fetched. Footnote text is copyrighted and this repository is public, so
reports hold only counts and chapter names, and the output must be a new file outside any repository,
in a folder not reached through a link (on a Mac, /tmp is one). That folder must be yours, not writable
by others and, on a Mac, without an access control list of its own (Documents and Desktop have one, a
new folder inside them normally does not). No text is written until the new file is seen to be private
in the same way, with mode 0600. Only a Mac and Linux can export; Windows can audit.

Text is never repaired: a tab, a Windows line break, a byte order mark or any other character that
cue/offline_scripture.py calls damaged blocks the export.
"""
from __future__ import annotations

import argparse
import contextlib
import ctypes
import errno
import json
import os
import re
import stat
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path

from .context.books import BOOKS, CHAPTERS

REPO = Path(__file__).resolve().parent.parent
PSALMS = 19
MAX_VERSE = 176  # Psalm 119, the longest chapter
NAMES = {number: en for number, (en, _aliases, _zh) in enumerate(BOOKS, 1)}
EXPECTED = [(book, chapter) for book, en in NAMES.items() for chapter in range(1, CHAPTERS[en] + 1)]
SYSTEM_FILES = {".DS_Store", "Thumbs.db", "desktop.ini"}
NUMBERS = ("id", "chapter_code", "section_code", "segment_code", "unit_code", "note_loc", "note_num")
# What cue/offline_scripture.py refuses as damaged_text; not imported, as that would load OpenCC for
# an audit. tests/test_offline_roundtrip.py checks that both agree.
_DAMAGE = re.compile("[\x00-\x09\x0b-\x1f\x7f-\x9f\ud800-\udfff\ufeff\ufffd]")

Chapter = tuple[int, int]


class OfflineNotesError(Exception):
    """Refused. The message never contains a path or footnote text."""


def _ranges(numbers: list[int]) -> str:
    """[2, 3, 5] -> "2-3, 5"."""
    spans: list[list[int]] = []
    for n in sorted(set(numbers)):
        if spans and n == spans[-1][1] + 1:
            spans[-1][1] = n
        else:
            spans.append([n, n])
    return ", ".join(str(a) if a == b else f"{a}-{b}" for a, b in spans)


def _by_book(chapters) -> dict[str, str]:
    books = defaultdict(list)
    for book, chapter in sorted(chapters):
        books[book].append(chapter)
    return {NAMES[book]: _ranges(numbers) for book, numbers in books.items()}


@dataclass
class Audit:
    notes: dict[str, list[str]] = field(default_factory=dict, repr=False)
    missing: list[Chapter] = field(default_factory=list)
    rows: int = 0
    empty_chapters: int = 0
    _counts: Counter = field(default_factory=Counter)
    _where: dict[str, set[Chapter]] = field(default_factory=lambda: defaultdict(set))

    def problem(self, code: str, chapter: Chapter | None = None) -> None:
        self._counts[code] += 1
        if chapter:
            self._where[code].add(chapter)

    @property
    def complete(self) -> bool:
        return not self.missing and not self._counts

    def report(self) -> dict:
        """Counts and chapter names only: safe to print."""
        return {
            "complete": self.complete,
            "expected_files": len(EXPECTED),
            "found_files": len(EXPECTED) - len(self.missing),
            "missing_files": len(self.missing),
            "missing_chapters": _by_book(self.missing),
            "empty_chapters": self.empty_chapters,
            "rows": self.rows,
            "notes": sum(map(len, self.notes.values())),
            "verses": len(self.notes),
            "verses_with_number_gaps": self._counts["number_gap"],
            "problems": {code: {"count": n, "chapters": _by_book(self._where.get(code, ()))}
                         for code, n in sorted(self._counts.items())},
        }


def _no_repeated_keys(pairs: list[tuple[str, object]]) -> dict:
    out = dict(pairs)
    if len(out) != len(pairs):
        raise ValueError("repeated key")
    return out


def _read_rows(path: Path) -> list:
    # O_NOFOLLOW (where it exists) also covers a link swapped in after the folder was listed
    fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0))
    with open(fd, "rb") as f:
        rows = json.loads(f.read().decode("utf-8"), object_pairs_hook=_no_repeated_keys)
    if not isinstance(rows, list):
        raise ValueError("not a list")
    return rows


def _number(value: object) -> int:
    if type(value) is int and value >= 0:
        return value
    if isinstance(value, str) and re.fullmatch(r"[0-9]{1,18}", value):
        return int(value)
    raise ValueError("not a number")


def _parse(row: object) -> tuple[dict[str, int], str]:
    if not isinstance(row, dict):
        raise ValueError("not an object")
    numbers = {name: _number(row[name]) for name in NUMBERS}
    text = row["note_content"]
    if not isinstance(text, str) or numbers["note_num"] == 0:
        raise ValueError("bad note")
    text.encode("utf-8")  # half a surrogate pair cannot be written out again
    return numbers, text


def _read_chapter(result: Audit, chapter: Chapter, rows: list, ids: set[int]) -> None:
    book, number = chapter
    result.rows += len(rows)
    result.empty_chapters += not rows
    verses: dict[int, dict[int, list[str]]] = defaultdict(lambda: defaultdict(list))
    for row in rows:
        try:
            n, text = _parse(row)
        except (KeyError, ValueError):
            result.problem("invalid_row", chapter)
            continue
        if n["id"] in ids:
            result.problem("duplicate_id", chapter)
            continue
        ids.add(n["id"])
        if (n["chapter_code"], n["section_code"]) != chapter:  # their "chapter" is the book
            result.problem("wrong_chapter", chapter)
            continue
        if n["segment_code"] == 0 and book != PSALMS:
            result.problem("heading_outside_psalms", chapter)
            continue
        if n["segment_code"] > MAX_VERSE:
            result.problem("verse_out_of_bounds", chapter)
            continue
        if _DAMAGE.search(text):  # refused, never repaired; even where a blank would be left out
            result.problem("damaged_text", chapter)
        verses[n["segment_code"]][n["note_num"]].append(text)

    for verse, notes in sorted(verses.items()):
        texts = []
        for _num, positions in sorted(notes.items()):
            written = [t for t in positions if t.strip()]
            if len(written) == 1:
                texts.append(written[0])
            else:
                result.problem("several_texts_for_one_note" if written else "note_without_text",
                               chapter)
        if texts:
            result.notes[f"{NAMES[book]} {number}:{verse}"] = texts
        if max(notes) != len(notes):  # must be 1, 2, 3...: the export keeps only the order
            result.problem("number_gap", chapter)


def _entries(folder: Path) -> list[os.DirEntry]:
    with os.scandir(folder) as found:
        return [e for e in found if e.name not in SYSTEM_FILES]


def audit(source: Path) -> Audit:
    """Check every file under `source`. Problems are collected, not raised."""
    source = Path(source)
    if source.is_symlink() or not source.is_dir():
        raise OfflineNotesError("the source must be a folder, not a link")
    result = Audit()
    expected = set(EXPECTED)
    books = {str(book): book for book in NAMES}
    files: dict[Chapter, Path] = {}
    for folder in _entries(source):
        if folder.is_symlink():
            result.problem("symlink")
            continue
        if folder.name not in books or not folder.is_dir(follow_symlinks=False):
            result.problem("unexpected_entry")
            continue
        names = {f"{c}.json": (b, c) for b, c in expected if b == books[folder.name]}
        for entry in _entries(Path(folder.path)):
            if entry.is_symlink():
                result.problem("symlink", names.get(entry.name))
            elif entry.name not in names or not entry.is_file(follow_symlinks=False):
                result.problem("unexpected_entry")
            else:
                files[names[entry.name]] = Path(entry.path)

    ids: set[int] = set()
    for chapter in EXPECTED:
        if chapter not in files:
            result.missing.append(chapter)
            continue
        try:
            rows = _read_rows(files[chapter])
        except (OSError, ValueError, RecursionError):
            result.problem("invalid_file", chapter)
            continue
        _read_chapter(result, chapter, rows, ids)
    return result


def _open_folder(name: str, inside: int | None = None) -> int:
    return os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=inside)


def _exists(name: str, folder: int) -> bool:
    try:
        os.stat(name, dir_fd=folder, follow_symlinks=False)
    except FileNotFoundError:
        return False
    return True


def _refuse_repository_or_source(folder: int, source: Path) -> None:
    """Climb from the open folder to the root, comparing by identity: spelling can differ."""
    repo = os.stat(REPO)
    source_is = os.stat(source) if source.exists() else None
    here = os.dup(folder)
    try:
        while True:
            now = os.fstat(here)
            if os.path.samestat(now, repo) or _exists(".git", here):
                raise OfflineNotesError("the output must be outside any repository")
            if source_is and os.path.samestat(now, source_is):
                raise OfflineNotesError("the output must be outside the source folder")
            up = _open_folder("..", here)
            os.close(here)
            here = up
            if os.path.samestat(os.fstat(here), now):  # the root is its own parent
                return
    finally:
        os.close(here)


def _refuse_shared_folder(folder: int) -> None:
    """Only the folder itself: a Mac's home folders have harmless ACLs further up."""
    info = os.fstat(folder)
    if info.st_uid != os.geteuid() or info.st_mode & 0o022:
        raise OfflineNotesError("the output folder must be yours, and not writable by others")
    if not _has_no_acl(folder):
        raise OfflineNotesError("the output folder has, or may have, an access control list;"
                                " choose another folder")


def _open_output_folder(source: Path, output: Path) -> int:
    """A descriptor of the folder to write in, or a refusal. Writing through it, not through the
    path, means that a link put in the path later leads nowhere."""
    if os.name != "posix":  # elsewhere mode 0o600 is ignored and the folder's permissions apply
        raise OfflineNotesError("export needs owner-only files, which this system does not guarantee")
    parent = output.parent.absolute()  # keeps "..", so a link before it is seen too
    folder = _open_folder(parent.anchor)
    try:
        for part in parent.parts[1:]:  # one at a time: O_NOFOLLOW only looks at the last part
            inner = _open_folder(part, folder)
            os.close(folder)
            folder = inner
        if not output.name or _exists(output.name, folder):
            raise OfflineNotesError("the output already exists; choose a new file name")
        _refuse_repository_or_source(folder, source)
        _refuse_shared_folder(folder)
    except BaseException as e:
        os.close(folder)
        if isinstance(e, FileNotFoundError):
            raise OfflineNotesError("the output folder does not exist") from None
        if isinstance(e, OSError) and e.errno in (errno.ELOOP, errno.ENOTDIR):
            raise OfflineNotesError("the output needs a real folder, not reached through a link") from None
        raise
    return folder


def _refuse_changed_folder(before: os.stat_result, source: Path, output: Path) -> None:
    """The path must still pass every check and lead to the same folder, with the same permissions."""
    again = _open_output_folder(source, output)
    try:
        now = os.fstat(again)
    finally:
        os.close(again)
    if not os.path.samestat(before, now):
        raise OfflineNotesError("the output folder was replaced during the audit")
    if (now.st_uid, now.st_mode) != (before.st_uid, before.st_mode):
        raise OfflineNotesError("the output folder's permissions changed during the audit")


def _has_no_acl(fd: int) -> bool:
    """True only when the system says so: an ACL can let others in although the mode looks private."""
    if sys.platform == "linux":
        return True  # a POSIX ACL grants no more than the mode's group bits, which callers check
    if sys.platform != "darwin":
        return False
    try:
        libc = ctypes.CDLL(None, use_errno=True)
        libc.acl_get_fd_np.restype = ctypes.c_void_p
        libc.acl_get_fd_np.argtypes = [ctypes.c_int, ctypes.c_int]
        libc.acl_free.argtypes = [ctypes.c_void_p]
        ctypes.set_errno(0)
        acl = libc.acl_get_fd_np(fd, 0x100)  # ACL_TYPE_EXTENDED, the only type a Mac has
        reason = ctypes.get_errno()
        if acl:
            libc.acl_free(acl)
            return False
        return reason == errno.ENOENT  # any other reason: the ACL could not be read
    except (OSError, AttributeError):
        return False


def _refuse_unless_private(fd: int) -> None:
    """Check the open file itself: the mode asked for is not always the mode given."""
    made = os.fstat(fd)
    if not stat.S_ISREG(made.st_mode) or made.st_nlink != 1:
        raise OfflineNotesError("the output is not a new regular file")
    if made.st_uid != os.geteuid() or stat.S_IMODE(made.st_mode) != 0o600 or not _has_no_acl(fd):
        raise OfflineNotesError("the output file would not be private to you; choose another folder")


def _write_new(folder: int, name: str, data: bytes) -> None:
    """Create `name` in the open folder, for this user only. Fails if it exists; never leaves half a
    file behind."""
    try:
        fd = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=folder)
    except FileExistsError:
        raise OfflineNotesError("the output already exists; choose a new file name") from None
    made = None
    try:
        with open(fd, "wb") as f:
            made = os.fstat(fd)
            _refuse_unless_private(fd)
            f.write(data)
            f.flush()
            os.fsync(fd)
    except BaseException:
        with contextlib.suppress(FileNotFoundError):  # and only ours, not one put in its place
            if made and os.path.samestat(made, os.stat(name, dir_fd=folder, follow_symlinks=False)):
                os.unlink(name, dir_fd=folder)
        raise


class _Parser(argparse.ArgumentParser):
    def error(self, message: str):  # argparse would repeat the arguments, which may be paths
        self.exit(2, f"{self.format_usage()}error: invalid arguments, see --help\n")


def main(argv: list[str] | None = None) -> int:
    """0: complete (and exported, unless --audit-only). 1: gaps or problems. 2: refused."""
    ap = _Parser(prog="python -m cue.offline_notes",
                 description="Export footnotes already on this machine to one private JSON file.")
    ap.add_argument("source", type=Path, help="folder with <book>/<chapter>.json files")
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument("--output", type=Path, help="new file, outside any repository")
    mode.add_argument("--audit-only", action="store_true", help="report gaps, export nothing")
    args = ap.parse_args(argv)
    folder = None
    try:
        if not args.audit_only:
            folder = _open_output_folder(args.source, args.output)
            before = os.fstat(folder)
        result = audit(args.source)
        if folder is not None and result.complete:
            if not result.notes:  # single chapters may be empty, all 1189 cannot be right
                raise OfflineNotesError("nothing to export, every chapter is empty")
            data = json.dumps(result.notes, ensure_ascii=False, indent=1).encode("utf-8")
            _refuse_changed_folder(before, args.source, args.output)
            _write_new(folder, args.output.name, data)
    except OfflineNotesError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    except OSError as e:  # its own message would show the path
        print(f"error: {e.strerror or 'file error'}", file=sys.stderr)
        return 2
    finally:
        if folder is not None:
            os.close(folder)
    print(json.dumps(result.report(), indent=2))
    if folder is not None and not result.complete:
        print("error: nothing exported, the set is incomplete or has problems", file=sys.stderr)
    return 0 if result.complete else 1


if __name__ == "__main__":
    sys.exit(main())
