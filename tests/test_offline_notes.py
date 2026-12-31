"""Offline footnote export. Every note here is invented: no publisher text, no network, no real cache."""
import ctypes
import errno
import json
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from cue import offline_notes
from cue.offline_notes import audit, main

ROOT = Path(__file__).resolve().parent.parent
SECRET = "測試專用假註解"  # must never show up in a report

# Written out by hand (book number, chapters) so that a slip in the adapter's own table is caught.
CHAPTER_COUNTS = [50, 40, 27, 36, 34, 24, 21, 4, 31, 24, 22, 25, 29, 36, 10, 13, 10, 42, 150, 31, 12,
                  8, 66, 52, 5, 48, 12, 14, 3, 9, 1, 4, 7, 3, 3, 3, 2, 14, 4, 28, 16, 24, 21, 28, 16,
                  16, 13, 6, 6, 4, 4, 5, 3, 6, 4, 3, 1, 13, 5, 5, 3, 5, 1, 1, 1, 22]


def row(id, book, chapter, verse, num=1, text=SECRET, loc=0, **extra):
    return {"id": id, "chapter_code": book, "section_code": chapter, "segment_code": verse,
            "unit_code": 1, "note_loc": loc, "note_num": num, "note_content": text, **extra}


def put(source, book, chapter, rows):
    path = source / str(book) / f"{chapter}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(rows if isinstance(rows, str) else json.dumps(rows, ensure_ascii=False), "utf-8")
    return path


@pytest.fixture
def source(tmp_path):
    path = tmp_path / "source"
    path.mkdir()
    return path


@pytest.fixture
def blank(source):
    """All 1189 chapter files, without a single note."""
    for book, count in enumerate(CHAPTER_COUNTS, 1):
        for chapter in range(1, count + 1):
            put(source, book, chapter, [])
    return source


@pytest.fixture
def full(blank):
    """A set that can be exported, so that a refusal can only come from the guard under test."""
    put(blank, 1, 1, [row(1, 1, 1, 1)])
    return blank


@pytest.fixture
def out(tmp_path):
    if os.name == "nt":
        pytest.skip("export is refused on Windows")
    (tmp_path / "private").mkdir()
    return tmp_path / "private" / "notes.json"


def run(capsys, *args):
    code = main([str(a) for a in args])
    said = capsys.readouterr()
    return code, said.out + said.err


# ---------------------------------------------------------------- export

def test_export_keys_order_and_text(full, out, capsys):
    unsorted = [(10, "十"), (2, " 二\n"), (7, "七"), (1, "一"), (9, "九"), (4, "四"), (3, "三"),
                (8, "八"), (6, "六"), (5, "五")]
    put(full, 1, 1, [*(row(100 + num, 1, 1, 2, num=num, text=text) for num, text in unsorted),
                     row(7, 1, 1, 1, num=1, text="甲")])
    put(full, 19, 7, [row(8, 19, 7, 0, text="題")])
    put(full, 46, 3, [row(9, 46, 3, 4, text="乙")])
    put(full, 66, 22, [row(10, 66, 22, 21, text="末")])
    code, _ = run(capsys, full, "--output", out)
    assert code == 0
    got = json.loads(out.read_text("utf-8"))
    assert got == {"Genesis 1:1": ["甲"],
                   "Genesis 1:2": ["一", " 二\n", "三", "四", "五", "六", "七", "八", "九", "十"],
                   "Psalms 7:0": ["題"], "1 Corinthians 3:4": ["乙"], "Revelation 22:21": ["末"]}
    assert list(got) == ["Genesis 1:1", "Genesis 1:2", "Psalms 7:0", "1 Corinthians 3:4",
                         "Revelation 22:21"]


def test_numbers_may_be_digit_strings_and_still_sort_as_numbers(full, out, capsys):
    unsorted = [("10", "十"), ("9", "九"), ("2", "二"), ("6", "六"), ("1", "一"), ("8", "八"),
                ("3", "三"), ("5", "五"), ("7", "七"), ("4", "四")]
    put(full, 1, 1, [row(f"10{num}", "1", "1", "2", num=num, text=text) for num, text in unsorted])
    assert run(capsys, full, "--output", out)[0] == 0
    assert json.loads(out.read_text("utf-8")) == {
        "Genesis 1:2": ["一", "二", "三", "四", "五", "六", "七", "八", "九", "十"]}


@pytest.mark.parametrize("nums, chapter_notes", [([1, 3], 2), ([2], 1), ([3, 2], 2), ([1, 2, 10], 3)])
def test_a_gap_in_note_numbers_blocks_the_export(full, out, capsys, nums, chapter_notes):
    # the export keeps only the order, so notes 1 and 3 would read as notes 1 and 2
    put(full, 1, 1, [row(num, 1, 1, 2, num=num) for num in nums])
    assert main([str(full), "--output", str(out)]) == 1
    assert not out.exists()
    said = capsys.readouterr()
    report = json.loads(said.out)
    assert report["complete"] is False
    assert report["verses_with_number_gaps"] == 1
    assert report["problems"] == {"number_gap": {"count": 1, "chapters": {"Genesis": "1"}}}
    assert (report["rows"], report["notes"], report["verses"]) == (chapter_notes, chapter_notes, 1)
    assert SECRET not in said.out + said.err


def test_a_set_without_any_note_is_not_exported(blank, out, capsys):
    refused(capsys, blank, out)
    assert not out.exists()


def test_chapters_without_notes_are_valid(full, out, capsys):
    assert main([str(full), "--output", str(out)]) == 0
    report = json.loads(capsys.readouterr().out)
    assert (report["empty_chapters"], report["notes"], report["problems"]) == (1188, 1, {})
    assert json.loads(out.read_text("utf-8")) == {"Genesis 1:1": [SECRET]}


def test_a_note_at_several_positions_is_exported_once(full, out, capsys):
    put(full, 1, 1, [row(1, 1, 1, 2, text="", loc=3), row(2, 1, 1, 2, text="文", loc=8),
                     row(3, 1, 1, 2, text=" \n", loc=12)])
    assert run(capsys, full, "--output", out)[0] == 0
    assert json.loads(out.read_text("utf-8")) == {"Genesis 1:2": ["文"]}


def test_one_missing_chapter_blocks_the_export(full, out, capsys):
    (full / "65" / "1.json").unlink()
    assert main([str(full), "--output", str(out)]) == 1
    assert not out.exists()
    report = json.loads(capsys.readouterr().out)
    assert report["missing_chapters"] == {"Jude": "1"}
    assert (report["expected_files"], report["found_files"], report["missing_files"]) == (1189, 1188, 1)


def test_a_bad_row_blocks_the_export_of_a_full_set(full, out, capsys):
    put(full, 1, 1, [row(1, 1, 2, 1)])
    assert run(capsys, full, "--output", out)[0] == 1
    assert not out.exists()


# ---------------------------------------------------------------- audit

def test_audit_reports_gaps_without_text_paths_or_an_export(source, tmp_path, capsys):
    put(source, 1, 1, [row(1, 1, 1, 1), row(2, 1, 1, 1, num=3)])
    put(source, 1, 4, [])
    before = sorted(tmp_path.rglob("*"))
    code, said = run(capsys, source, "--audit-only")
    assert code == 1
    report = json.loads(said)
    assert report["complete"] is False
    assert report["missing_files"] == 1187
    assert report["missing_chapters"]["Genesis"] == "2-3, 5-50"
    assert report["missing_chapters"]["Jude"] == "1"
    assert (report["rows"], report["notes"], report["verses"], report["empty_chapters"]) == (2, 2, 1, 1)
    assert report["verses_with_number_gaps"] == 1
    assert SECRET not in said and str(tmp_path) not in said and ".json" not in said
    assert sorted(tmp_path.rglob("*")) == before


def test_audit_of_a_full_set_passes(full, capsys):
    code, said = run(capsys, full, "--audit-only")
    assert code == 0 and json.loads(said)["complete"] is True


@pytest.mark.parametrize("args", [[], ["--audit-only", "--output", "x.json"]])
def test_exactly_one_mode_must_be_chosen(source, args, capsys):
    with pytest.raises(SystemExit) as e:
        main([str(source), *args])
    assert e.value.code == 2
    assert str(source) not in capsys.readouterr().err


# ---------------------------------------------------------------- validation

def problems(source):
    return audit(source).report()["problems"]


@pytest.mark.parametrize("second", [("1", 1), ("2", 3)], ids=["same file", "other file"])
def test_duplicate_id(source, second):
    book, chapter = second
    rows = [row(7, 1, 1, 1)]
    if book == "1":
        rows.append(row("7", 1, 1, 2))
    else:
        put(source, 2, 3, [row(7, 2, 3, 1)])
    put(source, 1, 1, rows)
    name = {"1": "Genesis", "2": "Exodus"}[book]
    assert problems(source) == {"duplicate_id": {"count": 1, "chapters": {name: str(chapter)}}}


@pytest.mark.parametrize("book, chapter", [(1, 2), (2, 1)])
def test_row_from_another_chapter(source, book, chapter):
    put(source, 1, 1, [row(1, book, chapter, 1)])
    assert problems(source) == {"wrong_chapter": {"count": 1, "chapters": {"Genesis": "1"}}}


def test_verse_0_is_only_for_psalms(source):
    put(source, 19, 3, [row(1, 19, 3, 0)])
    assert problems(source) == {}
    put(source, 18, 3, [row(2, 18, 3, 0)])
    assert problems(source) == {"heading_outside_psalms": {"count": 1, "chapters": {"Job": "3"}}}


def test_no_verse_is_beyond_the_longest_chapter(source):
    put(source, 19, 119, [row(1, 19, 119, 176)])  # Psalm 119 has 176 verses
    assert problems(source) == {}
    put(source, 19, 119, [row(1, 19, 119, 176), row(2, 19, 119, 177)])
    result = audit(source).report()
    assert result["problems"] == {"verse_out_of_bounds": {"count": 1, "chapters": {"Psalms": "119"}}}
    assert (result["rows"], result["notes"]) == (2, 1)


@pytest.mark.parametrize("texts, code", [
    (["", "  "], "note_without_text"),
    (["甲", "乙"], "several_texts_for_one_note"),
    (["甲", "甲"], "several_texts_for_one_note"),
])
def test_each_note_needs_exactly_one_text(source, texts, code):
    put(source, 1, 1, [row(i, 1, 1, 1, text=t, loc=i) for i, t in enumerate(texts, 1)])
    assert problems(source) == {code: {"count": 1, "chapters": {"Genesis": "1"}}}


# Written out by hand from what the scripture importer refuses: every control character except the
# line break, a byte order mark, and the sign decoders leave for bytes they could not read.
DAMAGED = [*map(chr, range(0x00, 0x0a)), *map(chr, range(0x0b, 0x20)), *map(chr, range(0x7f, 0xa0)),
           "\ufeff", "\ufffd"]


@pytest.mark.parametrize("text", ["假\r\n註", "假\r註", "假\t註", "\ufeff假註", "假註\ufeff", "假\ufffd註",
                                  "假\x00註", "假\x85註", "假註\r\n"])
def test_damaged_text_blocks_the_export(full, out, capsys, text):
    put(full, 1, 1, [row(1, 1, 1, 1, text=text)])
    assert main([str(full), "--output", str(out)]) == 1
    assert not out.exists()
    said = capsys.readouterr()
    assert json.loads(said.out)["problems"] == {
        "damaged_text": {"count": 1, "chapters": {"Genesis": "1"}}}
    assert "假" not in said.out + said.err and "\\u5047" not in said.out + said.err


def test_every_damaged_character_is_found(source):
    put(source, 1, 1, [row(n, 1, 1, 1, num=n, text=f"假{c}註") for n, c in enumerate(DAMAGED, 1)])
    assert problems(source) == {"damaged_text": {"count": 66, "chapters": {"Genesis": "1"}}}


@pytest.mark.parametrize("blank", ["\t", "\r\n", "\x85"])
def test_damage_in_a_blank_position_is_not_dropped_silently(source, blank):
    put(source, 1, 1, [row(1, 1, 1, 1, text=blank, loc=1), row(2, 1, 1, 1, text="文", loc=2)])
    assert problems(source) == {"damaged_text": {"count": 1, "chapters": {"Genesis": "1"}}}


def test_unusual_but_sound_text_is_exported_unchanged(full, out, capsys):
    # line breaks, ideographic and no-break spaces, a compatibility ideograph that normalization
    # would replace, a decomposed accent, and neighbours of the refused characters
    text = "\n　假註\n\n第二行\xa0\uf967e\u0301~\ufffc\U00020000 \n"
    put(full, 1, 1, [row(1, 1, 1, 1, text=text)])
    assert run(capsys, full, "--output", out)[0] == 0
    assert json.loads(out.read_bytes().decode("utf-8")) == {"Genesis 1:1": [text]}


@pytest.mark.parametrize("change", [
    {"id": None}, {"id": True}, {"segment_code": 1.0}, {"segment_code": -1}, {"note_num": "一"},
    {"note_num": 0}, {"note_loc": "x"}, {"unit_code": []}, {"note_content": None},
    {"note_content": "\ud800"},
])
def test_malformed_fields(source, change):
    put(source, 1, 1, json.dumps([{**row(1, 1, 1, 1), **change}]))
    assert problems(source) == {"invalid_row": {"count": 1, "chapters": {"Genesis": "1"}}}


@pytest.mark.parametrize("field", list(row(1, 1, 1, 1)))
def test_missing_fields(source, field):
    r = row(1, 1, 1, 1)
    del r[field]
    put(source, 1, 1, [r])
    assert problems(source)["invalid_row"]["count"] == 1


@pytest.mark.parametrize("content", [
    "", "not json", '{"error": 1}', "[" * 200_000,
    # a repeated key would otherwise silently replace the first text
    '[{"id": 1, "note_content": "a", "note_content": "b"}]',
], ids=["empty", "not json", "not a list", "too deep", "repeated key"])
def test_unreadable_chapter_file(source, content):
    put(source, 1, 1, content)
    assert problems(source) == {"invalid_file": {"count": 1, "chapters": {"Genesis": "1"}}}


def test_files_outside_the_canon_are_reported(source):
    for book, chapter in [(1, 51), (67, 1), ("01", 1), (1, "01")]:
        put(source, book, chapter, [])
    (source / ".DS_Store").write_text("")
    assert problems(source) == {"unexpected_entry": {"count": 4, "chapters": {}}}


def test_symlinks_are_refused(source, tmp_path):
    elsewhere = put(tmp_path / "elsewhere", 1, 1, [row(1, 1, 1, 1)])
    (source / "1").mkdir()
    try:
        (source / "1" / "1.json").symlink_to(elsewhere)
        (source / "2").symlink_to(elsewhere.parent, target_is_directory=True)
        (tmp_path / "link").symlink_to(source, target_is_directory=True)
    except OSError:
        pytest.skip("this system does not allow symlinks")
    result = audit(source).report()
    assert result["problems"]["symlink"]["count"] == 2
    assert result["rows"] == 0 and result["found_files"] == 0
    with pytest.raises(offline_notes.OfflineNotesError):
        audit(tmp_path / "link")


# ---------------------------------------------------------------- output guards

def refused(capsys, source, output):
    code, said = run(capsys, source, "--output", output)
    assert code == 2
    assert str(source) not in said and str(output.parent) not in said and SECRET not in said


def test_never_overwrites(full, out, capsys):
    out.write_text("keep me")
    refused(capsys, full, out)
    assert out.read_text() == "keep me"


def test_a_file_that_appears_during_the_audit_is_kept(full, out, capsys, monkeypatch):
    def slow_audit(path):
        result = audit(path)
        out.write_text("keep me")
        return result

    monkeypatch.setattr(offline_notes, "audit", slow_audit)
    refused(capsys, full, out)
    assert out.read_text() == "keep me"


def test_dangling_symlink_is_not_written_through(full, out, tmp_path, capsys):
    try:
        out.symlink_to(tmp_path / "target.json")
    except OSError:
        pytest.skip("this system does not allow symlinks")
    refused(capsys, full, out)
    assert not (tmp_path / "target.json").exists()


@pytest.mark.parametrize("folder", ["loop", "loop/sub", "alias", "alias/sub", "alias/../private"])
def test_output_folder_behind_a_link_is_refused(full, out, tmp_path, capsys, folder):
    (out.parent / "sub").mkdir()
    try:
        (tmp_path / "loop").symlink_to(tmp_path / "loop", target_is_directory=True)
        (tmp_path / "alias").symlink_to(out.parent, target_is_directory=True)
    except OSError:
        pytest.skip("this system does not allow symlinks")
    refused(capsys, full, tmp_path / folder / "notes.json")
    assert list(tmp_path.rglob("notes.json")) == []


def test_export_is_refused_on_windows_but_the_audit_works(full, tmp_path, capsys, monkeypatch):
    class Windows:
        """`os` as offline_notes sees it; changing the real os.name would break pathlib."""
        name = "nt"

        def __getattr__(self, attribute):
            return getattr(os, attribute)

    monkeypatch.setattr(offline_notes, "os", Windows())
    refused(capsys, full, tmp_path / "notes.json")  # mode 0o600 does not keep others out there
    assert not (tmp_path / "notes.json").exists()
    assert run(capsys, full, "--audit-only")[0] == 0


def test_output_inside_this_repository_is_refused(full, tmp_path, capsys, monkeypatch):
    # a stand-in repository, so that a broken guard cannot write into the real one
    assert offline_notes.REPO == ROOT
    repo = tmp_path / "repo"
    (repo / "packs").mkdir(parents=True)
    monkeypatch.setattr(offline_notes, "REPO", repo)
    refused(capsys, full, repo / "packs" / "notes.json")
    try:
        (tmp_path / "alias").symlink_to(repo / "packs", target_is_directory=True)
    except OSError:
        return
    refused(capsys, full, tmp_path / "alias" / "notes.json")
    assert list((repo / "packs").iterdir()) == []


@pytest.mark.parametrize("worktree", [False, True])
def test_output_inside_any_git_checkout_is_refused(full, tmp_path, worktree, capsys):
    other = tmp_path / "other"
    (other / "sub").mkdir(parents=True)
    (other / ".git").write_text("gitdir: x") if worktree else (other / ".git").mkdir()
    refused(capsys, full, other / "sub" / "notes.json")
    assert list((other / "sub").iterdir()) == []


def test_output_inside_the_source_is_refused(full, capsys):
    refused(capsys, full, full / "notes.json")
    assert not (full / "notes.json").exists()


def test_output_folder_must_exist(full, tmp_path, capsys):
    refused(capsys, full, tmp_path / "nowhere" / "notes.json")
    assert not (tmp_path / "nowhere").exists()


@pytest.mark.skipif(os.name == "nt", reason="POSIX permissions")
def test_export_is_readable_by_its_owner_only(full, out, capsys):
    assert run(capsys, full, "--output", out)[0] == 0
    assert out.stat().st_mode & 0o777 == 0o600


def test_failed_write_leaves_no_partial_file(full, out, capsys, monkeypatch):
    def disk_full(fd):
        raise OSError(28, "No space left on device", str(out))

    monkeypatch.setattr(offline_notes.os, "fsync", disk_full)
    refused(capsys, full, out)
    assert not out.exists()


def test_a_failed_write_does_not_delete_a_file_someone_else_put_there(full, out, capsys, monkeypatch):
    def swapped_then_full(fd):
        out.unlink()
        out.write_text("keep me")
        raise OSError(28, "No space left on device", str(out))

    monkeypatch.setattr(offline_notes.os, "fsync", swapped_then_full)
    refused(capsys, full, out)
    assert out.read_text() == "keep me"


# ---------------------------------------------------------------- the new file is private before any text

@pytest.fixture
def umask():
    """Set the umask; the old one comes back afterwards."""
    before = os.umask(0o022)
    yield os.umask
    os.umask(before)


@pytest.fixture
def created(monkeypatch):
    """Sizes of the files created, read through a second descriptor: works after they are deleted."""
    real, copies = os.open, []

    class Created:
        mode = None  # what a file system that ignores the requested mode would give
        before = staticmethod(lambda: None)

        def sizes(self):
            return [os.fstat(fd).st_size for fd in copies]

    spy = Created()

    def spying_open(path, flags, mode=0o777, **kw):
        if not flags & os.O_CREAT:
            return real(path, flags, mode, **kw)
        spy.before()
        fd = real(path, flags, mode if spy.mode is None else spy.mode, **kw)
        copies.append(os.dup(fd))
        return fd

    monkeypatch.setattr(offline_notes.os, "open", spying_open)
    yield spy
    for fd in copies:
        os.close(fd)


@pytest.fixture
def mac_acl(monkeypatch):
    """Stand in for the Mac's C library: no real ACL is ever made or changed. With `only`, just that
    path gives this answer and everything else has no ACL."""
    none = errno.ENOENT

    def install(acl, errno=0, missing=False, only=None):
        def acl_get_fd_np(fd, kind):
            info = os.fstat(fd)  # must be an open descriptor
            assert kind == 0x100  # ACL_TYPE_EXTENDED in <sys/acl.h>
            if only is not None and not os.path.samestat(info, os.stat(only)):
                ctypes.set_errno(none)
                return None
            ctypes.set_errno(errno)
            return acl

        library = SimpleNamespace(acl_free=lambda acl: 0)
        if not missing:
            library.acl_get_fd_np = acl_get_fd_np
        monkeypatch.setattr(ctypes, "CDLL", lambda *a, **kw: library)
        monkeypatch.setattr(offline_notes.sys, "platform", "darwin")
    return install


def nothing_was_written(created, out):
    assert created.sizes() == [0]  # it got as far as creating the file, and no further
    assert not out.exists()


@pytest.mark.parametrize("mask", [0o000, 0o022, 0o077])
def test_the_usual_umasks_give_an_owner_only_file(full, out, capsys, umask, created, mask):
    umask(mask)
    assert run(capsys, full, "--output", out)[0] == 0
    assert out.stat().st_mode & 0o7777 == 0o600
    assert created.sizes() == [out.stat().st_size] and out.stat().st_size > 0


@pytest.mark.parametrize("mode", [0o644, 0o640, 0o606, 0o700, 0o400])
def test_no_text_is_written_when_the_file_gets_another_mode(full, out, capsys, umask, created, mode):
    umask(0)
    created.mode = mode
    refused(capsys, full, out)
    nothing_was_written(created, out)


def test_no_text_is_written_when_the_umask_takes_the_owners_rights(full, out, capsys, umask, created):
    umask(0o277)
    refused(capsys, full, out)
    nothing_was_written(created, out)


# The folder passes its own checks first, so these faults only start as the file is created.

def test_no_text_is_written_to_a_file_of_another_owner(full, out, capsys, created, monkeypatch):
    other = out.parent.stat().st_uid + 1
    created.before = lambda: monkeypatch.setattr(offline_notes.os, "geteuid", lambda: other)
    refused(capsys, full, out)
    nothing_was_written(created, out)


def test_no_text_is_written_to_a_file_with_an_acl(full, out, capsys, umask, created, mac_acl):
    umask(0o077)  # the mode is 0o600: only the ACL lets others in
    created.before = lambda: mac_acl(acl=0x7F0000001000)
    refused(capsys, full, out)
    nothing_was_written(created, out)


UNREADABLE_ACL = pytest.mark.parametrize("answer", [
    {"errno": errno.EPERM}, {"errno": errno.ENOTSUP}, {"errno": 0}, {"missing": True},
], ids=["denied", "not supported", "no reason given", "no such function"])


@UNREADABLE_ACL
def test_no_text_is_written_when_the_acl_cannot_be_read(full, out, capsys, created, mac_acl, answer):
    created.before = lambda: mac_acl(acl=None, **answer)
    refused(capsys, full, out)
    nothing_was_written(created, out)


def test_a_file_without_an_acl_is_exported(full, out, capsys, mac_acl):
    mac_acl(acl=None, errno=errno.ENOENT)  # how the Mac says "none"
    assert run(capsys, full, "--output", out)[0] == 0
    assert json.loads(out.read_text("utf-8")) == {"Genesis 1:1": [SECRET]}


def test_no_text_is_written_on_a_system_whose_acls_are_unknown(full, out, capsys, created, monkeypatch):
    created.before = lambda: monkeypatch.setattr(offline_notes.sys, "platform", "freebsd14")
    refused(capsys, full, out)
    nothing_was_written(created, out)


# ---------------------------------------------------------------- the output folder is private from the start

@pytest.fixture
def refused_at_once(full, out, capsys, created, monkeypatch):
    """Refused before the source is read, and without creating a file even for a moment."""
    def check():
        monkeypatch.setattr(offline_notes, "audit", lambda path: pytest.fail("the audit was started"))
        refused(capsys, full, out)
        assert created.sizes() == [] and list(out.parent.iterdir()) == []
    return check


@pytest.mark.parametrize("mode", [0o720, 0o702, 0o775, 0o777, 0o1777])
def test_a_folder_others_can_write_in_is_refused(out, refused_at_once, mode):
    out.parent.chmod(mode)
    refused_at_once()


@pytest.mark.parametrize("mode", [0o700, 0o755])
def test_a_folder_only_its_owner_can_write_in_is_accepted(full, out, capsys, mode):
    out.parent.chmod(mode)
    assert run(capsys, full, "--output", out)[0] == 0
    assert json.loads(out.read_text("utf-8")) == {"Genesis 1:1": [SECRET]}


def test_a_folder_of_another_owner_is_refused(out, refused_at_once, monkeypatch):
    other = out.parent.stat().st_uid + 1
    monkeypatch.setattr(offline_notes.os, "geteuid", lambda: other)
    refused_at_once()


def test_a_folder_with_an_acl_is_refused(out, refused_at_once, mac_acl):
    out.parent.chmod(0o700)
    mac_acl(acl=0x7F0000001000, only=out.parent)
    refused_at_once()


@UNREADABLE_ACL
def test_a_folder_whose_acl_cannot_be_read_is_refused(out, refused_at_once, mac_acl, answer):
    mac_acl(acl=None, only=out.parent, **answer)
    refused_at_once()


def test_an_acl_further_up_does_not_matter(full, out, tmp_path, capsys, mac_acl):
    mac_acl(acl=0x7F0000001000, only=tmp_path)  # as on a Mac's own home folders
    assert run(capsys, full, "--output", out)[0] == 0
    assert json.loads(out.read_text("utf-8")) == {"Genesis 1:1": [SECRET]}


def test_an_acl_put_on_the_folder_during_the_audit_is_refused(full, out, capsys, created, mac_acl,
                                                              monkeypatch):
    def slow_audit(path):
        result = audit(path)
        mac_acl(acl=0x7F0000001000, only=out.parent)
        return result

    monkeypatch.setattr(offline_notes, "audit", slow_audit)
    refused(capsys, full, out)
    assert created.sizes() == [] and not out.exists()


# ---------------------------------------------------------------- the output folder during the audit

def moved(out):
    out.parent.rename(out.parent.with_name("moved"))


def replaced_by_a_link(out):
    moved(out)
    out.parent.symlink_to(out.parent.with_name("elsewhere"), target_is_directory=True)


def replaced_by_a_link_to_itself(out):
    moved(out)
    out.parent.symlink_to(out.parent.with_name("moved"), target_is_directory=True)


def replaced_by_a_folder(out):
    moved(out)
    out.parent.mkdir()


def opened_to_everyone(out):
    out.parent.chmod(0o777)


def opened_to_readers(out):
    out.parent.chmod(0o755)  # fine from the start, but not as a change


def made_a_repository(out):
    (out.parent / ".git").mkdir()


@pytest.mark.parametrize("change", [moved, replaced_by_a_link, replaced_by_a_link_to_itself,
                                    replaced_by_a_folder, opened_to_everyone, opened_to_readers,
                                    made_a_repository])
def test_a_folder_that_changes_during_the_audit_is_refused(full, out, tmp_path, capsys, monkeypatch,
                                                           change):
    (tmp_path / "elsewhere").mkdir()
    out.parent.chmod(0o700)

    def slow_audit(path):
        result = audit(path)
        change(out)
        return result

    monkeypatch.setattr(offline_notes, "audit", slow_audit)
    refused(capsys, full, out)
    assert list(tmp_path.rglob("notes.json")) == []


def test_a_parent_replaced_by_a_link_during_the_audit_is_refused(full, out, tmp_path, capsys,
                                                                 monkeypatch):
    (out.parent / "sub").mkdir()
    (tmp_path / "elsewhere" / "sub").mkdir(parents=True)

    def slow_audit(path):
        result = audit(path)
        replaced_by_a_link(out)
        return result

    monkeypatch.setattr(offline_notes, "audit", slow_audit)
    refused(capsys, full, out.parent / "sub" / "notes.json")
    assert list(tmp_path.rglob("notes.json")) == []


def test_a_link_swapped_in_as_the_file_is_created_is_not_followed(full, out, tmp_path, capsys, created):
    (tmp_path / "elsewhere").mkdir()
    created.before = lambda: replaced_by_a_link(out)
    run(capsys, full, "--output", out)
    assert created.sizes() != []
    assert list((tmp_path / "elsewhere").iterdir()) == []


def test_missing_source(tmp_path, capsys):
    code, said = run(capsys, tmp_path / "nope", "--audit-only")
    assert code == 2 and str(tmp_path) not in said


def test_command_line_runs_without_network_code(source):
    script = ("import sys; from cue.offline_notes import main; code = main(sys.argv[1:]);"
              "bad = {'socket', 'httpx', 'urllib.request', 'http.client'} & set(sys.modules);"
              "sys.exit(f'network code loaded: {bad}' if bad else code)")
    r = subprocess.run([sys.executable, "-B", "-c", script, str(source), "--audit-only"], cwd=ROOT,
                       capture_output=True, text=True)
    assert r.returncode == 1, r.stderr
    assert json.loads(r.stdout)["missing_files"] == 1189
