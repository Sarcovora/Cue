"""Offline scripture database: importer and verifier.

Every text here is made up ("合成經文 ..."). Never put real verse or note text in this file.
"""
import json
import os
import shutil
import stat
from pathlib import Path

import pytest

import cue.offline_scripture as osc
from cue.context.books import CHAPTERS
from cue.offline_notes import _has_no_acl
from cue.offline_scripture import ScriptureError, import_database, main, verify_database

ROOT = Path(__file__).resolve().parent.parent
SECRET = "機密經文內容"


@pytest.fixture(scope="module")
def posix():
    if os.name != "posix":
        pytest.skip("publishing needs POSIX permissions")


# ---------------- a synthetic Bible: 2 verses per chapter, except Genesis 1 with 11
def make_verses() -> dict:
    return {f"{b} {c}:{v}": f"合成經文，{b} 第{c}章第{v}節。"
            for b, n in CHAPTERS.items() for c in range(1, n + 1)
            for v in range(1, (11 if (b, c) == ("Genesis", 1) else 2) + 1)}


TOTAL = 1189 * 2 + 9


def make_inventory() -> dict:
    counts = {b: [2] * n for b, n in CHAPTERS.items()}
    counts["Genesis"][0] = 11
    return {"schema": 1, "edition": "synthetic", "source": "written by hand for tests",
            "verses": counts, "omitted": {}}


NOTES = {"Genesis 1:1": ["註二：先", "註一：後", "註二：先"], "Revelation 22:2": ["末註"],
         "Psalms 3:0": ["題註二", "題註一"]}


class Files:
    """The input files of one import, and a private parent folder for its output."""

    def __init__(self, tmp: Path):
        self.tmp = tmp
        self.private = tmp / "private"
        self.private.mkdir(mode=0o700)
        self.out = self.private / "db"
        self.verses, self.inventory, self.notes = make_verses(), make_inventory(), None
        self.headings = None
        self.raw: dict[str, bytes] = {}

    def path(self, name: str) -> Path:
        p = self.tmp / f"{name}.json"
        data = self.raw.get(name) or json.dumps(getattr(self, name), ensure_ascii=False).encode()
        p.write_bytes(data)
        return p

    def run(self) -> dict:
        notes = self.path("notes") if self.notes is not None or "notes" in self.raw else None
        headings = self.path("headings") if self.headings is not None or "headings" in self.raw else None
        return import_database(self.path("verses"), self.path("inventory"), self.out, notes, headings)

    def refused(self) -> set:
        """The (kind, where) of every problem; also checks that nothing at all was written."""
        before = sorted(self.private.iterdir())
        with pytest.raises(ScriptureError) as e:
            self.run()
        assert sorted(self.private.iterdir()) == before, "a refused import left files behind"
        return {(i.kind, i.where) for i in e.value.issues}


@pytest.fixture
def inputs(tmp_path):
    return Files(tmp_path)


@pytest.fixture
def files(posix, inputs):
    return inputs


def test_tests_run_against_this_checkout():
    assert Path(osc.__file__).resolve() == ROOT / "cue" / "offline_scripture.py"
    assert osc.REPO == ROOT


# ---------------- what a good import produces
def test_published_layout_follows_the_desktop_contract(files):
    files.notes = NOTES
    returned = files.run()
    manifest = json.loads((files.out / "manifest.json").read_text("utf-8"))
    assert manifest == returned == {"schema": 1, "language": "zh-Hant", "complete": True,
                                    "books": 66, "chapters": 1189, "verses": TOTAL, "notes": 6}
    assert manifest["complete"] is True
    written = {p.relative_to(files.out).as_posix() for p in files.out.rglob("*") if p.is_file()}
    assert len(written) == 1190
    # Genesis is 1, Psalms 19 with 150, Obadiah 31 with a single chapter, Revelation 66 with 22
    assert {"chapters/1/1.json", "chapters/19/150.json", "chapters/31/1.json",
            "chapters/66/22.json"} <= written
    assert not {"chapters/01/1.json", "chapters/31/2.json", "chapters/67/1.json"} & written
    assert json.loads((files.out / "chapters/66/22.json").read_text("utf-8")) == {
        "book": 66, "chapter": 22, "verses": [
            {"verse": 1, "text": "合成經文，Revelation 第22章第1節。", "notes": []},
            {"verse": 2, "text": "合成經文，Revelation 第22章第2節。", "notes": ["末註"]}]}


def test_text_and_note_order_are_kept_exactly(files):
    # leading ideographic space, a line break, nested quotes, a dash, and a compatibility
    # ideograph (U+F967) that Unicode normalization would replace
    text = "　「合成『經文』——第一行；\n第二行、\uf967變…」 "
    files.verses["Genesis 1:1"] = text
    files.notes = NOTES
    files.run()
    first = json.loads((files.out / "chapters/1/1.json").read_bytes().decode("utf-8"))["verses"][0]
    assert first == {"verse": 1, "text": text, "notes": ["註二：先", "註一：後", "註二：先"]}


def test_verses_come_out_in_numeric_order_whatever_the_export_order(files):
    files.verses = dict(sorted(files.verses.items(), reverse=True))
    files.run()
    ch = json.loads((files.out / "chapters/1/1.json").read_text("utf-8"))
    assert [v["verse"] for v in ch["verses"]] == [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11]
    assert ch["verses"][9]["text"] == "合成經文，Genesis 第1章第10節。"


def test_only_the_owner_can_read_the_result_even_with_an_open_umask(files):
    old = os.umask(0)
    try:
        files.run()
    finally:
        os.umask(old)
    modes = {(p.is_dir(), stat.S_IMODE(p.stat().st_mode))
             for p in [files.out, *files.out.rglob("*")]}
    assert modes == {(True, 0o700), (False, 0o600)}


# ---------------- faults in the verse export
def _drop_chapter(v):
    del v["John 3:1"], v["John 3:2"]


@pytest.mark.parametrize("change, expected", [
    (_drop_chapter, ("missing_chapter", "John 3")),
    (lambda v: v.pop("Genesis 1:5"), ("missing_verse", "Genesis 1:5")),
    (lambda v: v.pop("Genesis 1:11"), ("missing_verse", "Genesis 1:11")),
    (lambda v: v.update({"John 22:1": "合成經文"}), ("extra_chapter", "John 22")),
    (lambda v: v.update({"John 3:3": "合成經文"}), ("extra_verse", "John 3:3")),
    (lambda v: v.update({"John 3:0": "合成經文"}), ("wrong_bounds", "John 3:0")),
    (lambda v: v.update({"John 0:1": "合成經文"}), ("wrong_bounds", "John 0:1")),
    (lambda v: v.update({"John 3:1": ""}), ("empty_text", "John 3:1")),
    (lambda v: v.update({"John 3:1": " 　\n"}), ("empty_text", "John 3:1")),
    (lambda v: v.update({"John 3:1": None}), ("not_text", "John 3:1")),
    (lambda v: v.update({"John 3:1": "合成\ufffd文"}), ("damaged_text", "John 3:1")),
    (lambda v: v.update({"John 3:1": "合成\x00經文"}), ("damaged_text", "John 3:1")),
    (lambda v: v.update({"John 3:1": "TODO"}), ("no_chinese", "John 3:1")),
])
def test_a_fault_in_the_export_is_named_and_nothing_is_installed(files, change, expected):
    change(files.verses)
    assert files.refused() == {expected}


@pytest.mark.parametrize("key", ["John 3:01", "John 3:1-2", "John 3", "John 3:１", "John  3:1",
                                 "Psalm 23:1", "約翰福音 3:1", "John 3:1\n", "John 3:9999999"])
def test_keys_must_be_exactly_the_scripture_store_form(files, key):
    files.verses[key] = "合成經文"
    # named by position, since a broken key could itself hold text
    assert files.refused() == {("bad_key", f"entry {TOTAL + 1}")}


def test_a_repeated_key_is_found_although_json_would_keep_only_the_last(files):
    body = json.dumps(files.verses, ensure_ascii=False)
    files.raw["verses"] = (body[:-1] + ', "John 3:1": "合成經文，另一個"}').encode()
    assert files.refused() == {("duplicate_key", "John 3:1")}


def test_all_faults_are_reported_together(files):
    _drop_chapter(files.verses)
    files.verses["Mark 1:1"] = ""
    files.notes = {"Jude 1:9": ["孤註"]}
    assert files.refused() == {("missing_chapter", "John 3"), ("empty_text", "Mark 1:1"),
                               ("orphan_note", "Jude 1:9")}


def test_a_simplified_export_is_refused(files):
    files.verses = {k: "这是合成的经文" for k in files.verses}
    assert files.refused() == {("not_traditional", "verses")}


@pytest.mark.parametrize("raw", [b"", b"[]", b'{"John 3:1": ', b'{"John 3:1": "\xa4\xa4"}',
                                 b"\xef\xbb\xbf{}", b"[" * 200_000])
@pytest.mark.parametrize("name", ["verses", "notes", "inventory", "headings"])
def test_unreadable_input_is_refused(files, name, raw):
    if not raw:
        raw = b" "
    files.raw[name] = raw
    assert ("bad_file", name) in files.refused()


def test_a_symlinked_input_is_refused(files, tmp_path):
    real = files.path("verses")
    link = tmp_path / "link.json"
    link.symlink_to(real)
    with pytest.raises(ScriptureError) as e:
        import_database(link, files.path("inventory"), files.out)
    assert [(i.kind, i.where) for i in e.value.issues] == [("bad_file", "verses")]


# ---------------- notes
@pytest.mark.parametrize("notes, expected", [
    ({"John 3:3": ["孤註"]}, ("orphan_note", "John 3:3")),
    ({"John 22:1": ["孤註"]}, ("orphan_note", "John 22:1")),
    ({"John 3:1": "不是清單"}, ("not_text", "John 3:1")),
    ({"John 3:1": ["好", 5]}, ("not_text", "John 3:1 note 2")),
    ({"John 3:1": ["好", " "]}, ("empty_text", "John 3:1 note 2")),
    ({"約三1": ["註"]}, ("bad_key", "entry 1")),
])
def test_a_fault_in_the_notes_is_named(files, notes, expected):
    files.notes = notes
    assert files.refused() == {expected}


# ---------------- notes on psalm headings
def _chapter(root, book, chapter):
    return json.loads((root / f"chapters/{book}/{chapter}.json").read_text("utf-8"))


def test_invalid_headings_are_refused(files, capsys):
    files.headings = {"Psalms 3:1": SECRET, "John 3:0": SECRET, "Psalms 151:0": SECRET,
                      "Psalms 1:0": "　\n", "Psalms 2:0": [SECRET], "Psalms 3:0": SECRET + "\x00",
                      SECRET: SECRET}
    assert main([*_args(files, "check"), "--headings", str(files.path("headings"))]) == 1
    said = "".join(capsys.readouterr())
    assert SECRET not in said and "wrong_bounds: 3" in said
    assert files.refused() == {("wrong_bounds", "Psalms 3:1"), ("wrong_bounds", "John 3:0"),
                               ("wrong_bounds", "Psalms 151:0"), ("empty_text", "Psalms 1:0"),
                               ("not_text", "Psalms 2:0"), ("damaged_text", "Psalms 3:0"),
                               ("bad_key", "entry 7")}
    files.raw["headings"] = b'{"Psalms 1:0":"a","Psalms 1:0":"b"}'
    assert files.refused() == {("duplicate_key", "Psalms 1:0")}


def test_headings_count_towards_chapter_size(files):
    files.headings = {"Psalms 1:0": "x" * MIB4}
    assert files.refused() == {("too_large", "Psalms 1")}


def test_psalm_heading_notes_are_kept_apart_from_the_verses(files):
    files.notes = {"Psalms 3:0": ["題註二", "題註一", "題註二"], "Psalms 3:1": ["節註"],
                   "Psalms 150:0": ["末題註"], "Psalms 4:0": []}
    manifest = files.run()
    assert _chapter(files.out, 19, 3) == {
        "book": 19, "chapter": 3, "heading_notes": ["題註二", "題註一", "題註二"], "verses": [
            {"verse": 1, "text": "合成經文，Psalms 第3章第1節。", "notes": ["節註"]},
            {"verse": 2, "text": "合成經文，Psalms 第3章第2節。", "notes": []}]}
    assert _chapter(files.out, 19, 150)["heading_notes"] == ["末題註"]
    assert manifest["notes"] == 5 and manifest["verses"] == TOTAL
    # the field is only there when the heading has notes
    with_field = {p.relative_to(files.out).as_posix() for p in files.out.rglob("*.json")
                  if "heading_notes" in json.loads(p.read_text("utf-8"))}
    assert with_field == {"chapters/19/3.json", "chapters/19/150.json"}
    assert verify_database(files.out, files.path("inventory")) == manifest


@pytest.mark.parametrize("notes, expected", [
    ({"John 3:0": ["題註"]}, ("wrong_bounds", "John 3:0")),
    ({"Psalms 151:0": ["題註"]}, ("wrong_bounds", "Psalms 151:0")),
    ({"Psalms 0:0": ["題註"]}, ("wrong_bounds", "Psalms 0:0")),
    ({"Psalms 0:1": ["題註"]}, ("wrong_bounds", "Psalms 0:1")),
    ({"Psalms 3:00": ["題註"]}, ("bad_key", "entry 1")),
    ({"Psalms 3:0": "不是清單"}, ("not_text", "Psalms 3:0")),
    ({"Psalms 3:0": ["好", ""]}, ("empty_text", "Psalms 3:0 note 2")),
])
def test_only_a_real_psalm_can_have_heading_notes(files, notes, expected):
    files.notes = notes
    assert files.refused() == {expected}


def test_a_psalm_heading_is_never_a_verse(files):
    files.verses["Psalms 3:0"] = "合成標題"
    assert files.refused() == {("wrong_bounds", "Psalms 3:0")}
    del files.verses["Psalms 3:0"]
    files.inventory["omitted"] = {"Psalms 3:0": "a heading"}
    assert files.refused() == {("bad_inventory", "Psalms 3:0")}


def test_repeated_heading_notes_are_found(files):
    files.raw["notes"] = '{"Psalms 3:0": ["甲"], "Psalms 3:0": ["乙"]}'.encode()
    assert files.refused() == {("duplicate_key", "Psalms 3:0")}


# ---------------- what the desktop app is willing to read
MIB4 = 4 * 1024 * 1024
J3 = "chapters/43/3.json"


def test_a_chapter_may_fill_the_desktop_limit_but_not_pass_it(files):
    files.notes = {"John 3:1": ["x"]}
    files.run()
    room = MIB4 - (files.out / J3).stat().st_size
    shutil.rmtree(files.out)
    files.notes = {"John 3:1": ["x" * (room + 2)]}      # one byte too many
    assert files.refused() == {("too_large", "John 3")}
    files.notes = {"John 3:1": ["x" * (room + 1)]}
    files.run()
    assert (files.out / J3).stat().st_size == MIB4
    verify_database(files.out, files.path("inventory"))


def test_the_longest_psalm_fits_and_a_longer_chapter_is_refused(files):
    files.verses |= {f"Psalms 119:{v}": "合成經文" for v in range(3, 177)}
    files.inventory["verses"]["Psalms"][118] = 176
    files.run()
    assert _chapter(files.out, 19, 119)["verses"][-1]["verse"] == 176
    shutil.rmtree(files.out)
    files.verses["Psalms 119:177"] = "合成經文"
    files.inventory["verses"]["Psalms"][118] = 177
    assert ("bad_inventory", "Psalms 119") in files.refused()


# ---------------- the inventory and its explicit exceptions
def test_a_declared_omission_is_accepted_and_never_filled_in(files):
    del files.verses["Matthew 17:1"]
    assert files.refused() == {("missing_verse", "Matthew 17:1")}
    files.inventory["omitted"] = {"Matthew 17:1": "not printed in this edition"}
    assert files.run()["verses"] == TOTAL - 1
    ch = json.loads((files.out / "chapters/40/17.json").read_text("utf-8"))
    assert [v["verse"] for v in ch["verses"]] == [2]


def test_a_declared_omission_that_is_present_is_refused(files):
    files.inventory["omitted"] = {"Matthew 17:1": "not printed in this edition"}
    assert files.refused() == {("unexpected_verse", "Matthew 17:1")}


def _set(d, *path, value):
    for k in path[:-1]:
        d = d[k]
    d[path[-1]] = value


@pytest.mark.parametrize("change, where", [
    (lambda i: i["verses"].pop("Jude"), "Jude"),
    (lambda i: i["verses"]["John"].pop(), "John"),
    (lambda i: _set(i, "verses", "John", 2, value=0), "John 3"),
    (lambda i: _set(i, "verses", "John", 2, value=True), "John 3"),
    (lambda i: _set(i, "verses", "John", 2, value="2"), "John 3"),
    (lambda i: _set(i, "verses", "Tobit", value=[1]), "verses"),
    (lambda i: _set(i, "source", value=" "), "source"),
    (lambda i: i.pop("edition"), "inventory"),
    (lambda i: _set(i, "schema", value=2), "schema"),
    (lambda i: _set(i, "omitted", value={"John 3:1": ""}), "John 3:1"),
    (lambda i: _set(i, "omitted", value={"John 3:3": "why"}), "John 3:3"),
    (lambda i: _set(i, "omitted", value={"John 3:1": "a", "John 3:2": "b"}), "John 3"),
])
def test_a_faulty_inventory_is_refused(files, change, where):
    change(files.inventory)
    assert ("bad_inventory", where) in files.refused()


# ---------------- where it may be published
@pytest.mark.parametrize("make", [
    lambda p: p.mkdir(), lambda p: p.write_text("mine"), lambda p: p.symlink_to("nowhere")])
def test_an_existing_destination_is_never_touched(files, make):
    make(files.out)
    assert files.refused() == {("bad_destination", "out")}
    if files.out.is_file():
        assert files.out.read_text() == "mine"


def test_unsafe_parents_are_refused(files, tmp_path):
    (tmp_path / "link").symlink_to(files.private)
    shared = tmp_path / "shared"
    shared.mkdir()
    shared.chmod(0o777)
    checkout = tmp_path / "checkout"
    (checkout / ".git").mkdir(parents=True)
    (checkout / "deep").mkdir()
    for out in (tmp_path / "link" / "db", shared / "db", checkout / "deep" / "db",
                tmp_path / "missing" / "db", files.private / ".." / "db"):
        files.out = out
        assert files.refused() == {("bad_destination", "out")}, out
        assert not os.path.lexists(out), out


def test_inside_this_repository_is_refused(files, monkeypatch):
    monkeypatch.setattr(osc, "REPO", files.tmp)
    assert files.refused() == {("bad_destination", "out")}


def test_refused_where_file_modes_do_not_protect(inputs, monkeypatch):
    monkeypatch.setattr(osc, "POSIX", False)
    assert inputs.refused() == {("bad_destination", "out")}


# ---------------- all or nothing
def test_replaced_parent_cannot_receive_writes_or_cleanup(files, monkeypatch):
    moved = files.tmp / "original"
    real = osc._write_file

    def swap(*args):
        if not moved.exists():
            stage, = _staging(files)
            files.private.rename(moved)
            files.private.mkdir(mode=0o700)
            decoy = stage / "chapters/1"
            decoy.mkdir(parents=True, mode=0o700)
            (decoy / "keep").write_bytes(b"untouched")
            real(*args)
            assert not (decoy / "1.json").exists()
        else:
            real(*args)

    monkeypatch.setattr(osc, "_write_file", swap)
    with pytest.raises(ScriptureError) as error:
        files.run()
    assert error.value.issues[0].kind == "bad_destination"
    assert list(moved.iterdir()) == []
    stage, = _staging(files)
    assert (stage / "chapters/1/keep").read_bytes() == b"untouched"
    assert not files.out.exists()


@pytest.mark.parametrize("error", [OSError(28, "disk full"), KeyboardInterrupt()])
def test_an_interrupted_write_leaves_nothing(files, monkeypatch, error):
    real, calls = osc._write_file, []

    def failing(fd, path, data):
        calls.append(path)
        if len(calls) == 500:
            raise error
        real(fd, path, data)

    monkeypatch.setattr(osc, "_write_file", failing)
    with pytest.raises(type(error)):
        files.run()
    assert len(calls) == 500
    assert list(files.private.iterdir()) == []


def test_nothing_is_visible_at_the_destination_until_it_is_complete(files, monkeypatch):
    real, seen = osc._write_file, []

    def watching(fd, path, data):
        seen.append(os.path.lexists(files.out))
        real(fd, path, data)

    monkeypatch.setattr(osc, "_write_file", watching)
    files.run()
    assert len(seen) == 1190 and not any(seen)
    assert [p.name for p in files.private.iterdir()] == ["db"]


def test_a_destination_that_appears_meanwhile_is_not_overwritten(files, monkeypatch):
    real = osc._write_file

    def racing(fd, path, data):
        real(fd, path, data)
        files.out.mkdir(exist_ok=True)
        (files.out / "theirs").write_text("keep")

    monkeypatch.setattr(osc, "_write_file", racing)
    with pytest.raises((ScriptureError, OSError)):
        files.run()
    assert [p.name for p in files.private.iterdir()] == ["db"]
    assert [p.name for p in files.out.iterdir()] == ["theirs"]


def test_an_empty_folder_that_wins_the_final_race_is_not_replaced(files, monkeypatch):
    """It appears after the last check, just before the move. A plain rename() would replace it."""
    real, made = osc._publish, []

    def racing(*args):
        files.out.mkdir()
        made.append(files.out.stat().st_ino)
        real(*args)

    monkeypatch.setattr(osc, "_publish", racing)
    with pytest.raises(ScriptureError) as e:
        files.run()
    assert [(i.kind, i.where) for i in e.value.issues] == [("bad_destination", "out")]
    assert made == [files.out.stat().st_ino]
    assert [p.name for p in files.private.iterdir()] == ["db"]
    assert list(files.out.iterdir()) == []


def test_parent_replaced_after_last_check_cannot_redirect_publish(files, monkeypatch):
    moved = files.tmp / "original"
    real = osc._publish

    def swap(*args):
        stage, = _staging(files)
        files.private.rename(moved)
        stage.mkdir(parents=True)
        (stage / "keep").touch()
        real(*args)

    monkeypatch.setattr(osc, "_publish", swap)
    manifest = files.run()
    assert not files.out.exists()
    stage, = _staging(files)
    assert (stage / "keep").is_file()
    assert verify_database(moved / "db", files.path("inventory")) == manifest


def test_without_an_exclusive_move_nothing_is_published(posix, tmp_path, monkeypatch):
    (tmp_path / "staging").mkdir()
    monkeypatch.setattr(osc.sys, "platform", "unknown")
    with pytest.raises(ScriptureError):
        with osc._open_folder(tmp_path, "out") as parent:
            osc._publish(parent, "staging", "db")
    assert [p.name for p in tmp_path.iterdir()] == ["staging"]


# ---------------- access control lists, which can let others in whatever the mode says
def _pretend_acl(monkeypatch, has_acl):
    """An ACL on each open file or folder for which has_acl(fd); the system is asked about others."""
    monkeypatch.setattr(osc, "_has_no_acl", lambda fd: not has_acl(fd) and _has_no_acl(fd),
                        raising=False)


def _is_at(fd, path) -> bool:
    return os.path.samestat(os.fstat(fd), os.stat(path))


def test_a_parent_with_an_acl_is_refused(files, monkeypatch):
    _pretend_acl(monkeypatch, lambda fd: _is_at(fd, files.private))
    assert files.refused() == {("bad_destination", "out")}


def test_an_acl_further_up_is_accepted(files, monkeypatch):
    """A Mac puts one on every home folder ("everyone deny delete")."""
    _pretend_acl(monkeypatch, lambda fd: _is_at(fd, files.tmp))
    assert files.run()["verses"] == TOTAL
    assert verify_database(files.out, files.path("inventory"))["verses"] == TOTAL


def _staging(files) -> list[Path]:
    return list(files.private.glob(".db.partial-*"))


def test_nothing_is_written_in_a_staging_folder_with_an_acl(files, monkeypatch):
    contents = []

    def has_acl(fd):
        if not any(_is_at(fd, p) for p in _staging(files)):
            return False
        contents.append(os.listdir(fd))
        return True

    _pretend_acl(monkeypatch, has_acl)
    assert files.refused() == {("not_private", "out")}
    assert contents == [[]]


def test_nothing_is_written_in_a_staging_folder_with_an_open_mode(files, monkeypatch):
    real, written = os.mkdir, []

    def shared(name, mode, *, dir_fd):
        real(name, mode, dir_fd=dir_fd)
        os.chmod(name, 0o750, dir_fd=dir_fd)

    monkeypatch.setattr(os, "mkdir", shared)
    monkeypatch.setattr(osc, "_write_file", lambda fd, path, data: written.append(path))
    assert files.refused() == {("not_private", "out")}
    assert written == []


def test_a_new_file_with_an_acl_never_receives_text(files, monkeypatch):
    sizes = []

    def has_acl(fd):
        info = os.fstat(fd)
        if stat.S_ISREG(info.st_mode):
            sizes.append(info.st_size)
            return True
        return False

    _pretend_acl(monkeypatch, has_acl)
    assert files.refused() == {("not_private", "out")}
    assert sizes == [0]


def test_text_that_changed_on_its_way_to_disk_is_caught(files, monkeypatch):
    real = osc._write_file
    monkeypatch.setattr(osc, "_write_file", lambda fd, path, data: real(
        fd, path, data.replace("第22章第2節".encode(), "第22章第3節".encode())))
    assert files.refused() == {("write_mismatch", "out")}


def test_a_published_import_is_not_reported_as_failed(files, monkeypatch):
    """Syncing the parent folder comes after publishing; some file systems don't support it."""
    real = os.fsync

    def failing(fd):
        if _is_at(fd, files.private):
            raise OSError(22, "Invalid argument")
        real(fd)

    monkeypatch.setattr(os, "fsync", failing)
    assert files.run()["verses"] == TOTAL
    assert (files.out / "manifest.json").exists()


# ---------------- the verifier
@pytest.fixture(scope="module")
def published(posix, tmp_path_factory):
    f = Files(tmp_path_factory.mktemp("published"))
    f.notes = NOTES
    f.run()
    return f


@pytest.fixture
def db(published, tmp_path):
    return Path(shutil.copytree(published.out, tmp_path / "db"))


def _edit(rel, change):
    def apply(db):
        p = db / rel
        doc = json.loads(p.read_text("utf-8"))
        change(doc)
        p.write_text(json.dumps(doc, ensure_ascii=False), "utf-8")
    return apply


def _drop_verse_and_fix_the_count(db):
    _edit("chapters/43/3.json", lambda d: d["verses"].pop())(db)
    _edit("manifest.json", lambda d: d.update(verses=TOTAL - 1))(db)


def _symlink(db):
    p = db / "chapters/43/3.json"
    p.rename(db.parent / "moved.json")
    p.symlink_to(db.parent / "moved.json")


def _repeat_json_key(db):
    p = db / "chapters/43/3.json"
    p.write_text(p.read_text("utf-8").replace('"book"', '"book":43,"book"', 1), "utf-8")


def _pad(rel, size):
    """Make a file exactly this long without changing what its JSON says."""
    def apply(db):
        p = db / rel
        p.write_bytes(p.read_bytes().ljust(size))
        assert p.stat().st_size == size
    return apply


P3, P4 = "chapters/19/3.json", "chapters/19/4.json"     # Psalm 3 has heading notes, Psalm 4 has none


def _heading(value, rel=P4):
    return _edit(rel, lambda d: d.update(heading_notes=value))


def test_headings_verify_exact_map(published, db, tmp_path, capsys):
    _edit(P3, lambda d: d.update(heading=SECRET + " "))(db)
    _edit(P4, lambda d: d.update(heading="extra"))(db)
    args = ["verify", str(db), "--inventory", str(published.path("inventory"))]
    assert main(args) == 0
    assert "headings not compared" in capsys.readouterr().out
    path = tmp_path / "original.json"
    path.write_text(json.dumps({"Psalms 3:0": SECRET, "Psalms 5:0": "missing"}))
    assert main([*args, "--headings", str(path)]) == 1
    said = "".join(capsys.readouterr())
    assert "heading_mismatch: 3" in said and SECRET not in said
    path.write_text("{}")
    assert main([*args, "--headings", str(path)]) == 1
    assert "heading_mismatch: 2" in capsys.readouterr().err


def test_a_published_database_verifies(published, db):
    inventory = published.path("inventory")
    assert verify_database(db, inventory)["verses"] == TOTAL


def test_files_exactly_at_the_desktop_limits_verify(published, db):
    _pad(J3, MIB4)(db)
    _pad("manifest.json", 64 * 1024)(db)
    assert verify_database(db, published.path("inventory"))["verses"] == TOTAL


@pytest.mark.parametrize("change, expected", [
    (_edit("manifest.json", lambda d: d.update(verses=1)), ("bad_manifest", "verses")),
    (_edit("manifest.json", lambda d: d.update(notes=0)), ("bad_manifest", "notes")),
    (_edit("manifest.json", lambda d: d.update(complete=False)), ("bad_manifest", "complete")),
    (_edit("manifest.json", lambda d: d.update(schema=True)), ("bad_manifest", "schema")),
    (_edit("manifest.json", lambda d: d.update(more=1)), ("bad_manifest", "manifest.json")),
    (lambda db: (db / "manifest.json").unlink(), ("missing_file", "manifest.json")),
    (lambda db: (db / J3).unlink(), ("missing_file", J3)),
    (lambda db: (db / "chapters/43/03.json").write_text("{}"),
     ("unexpected_file", "chapters/43")),
    (_symlink, ("symlink", J3)),
    (lambda db: (db / J3).chmod(0o640), ("not_private", J3)),
    (lambda db: (db / "chapters").chmod(0o750), ("not_private", "chapters")),
    (lambda db: db.chmod(0o755), ("not_private", ".")),
    (_edit(J3, lambda d: d.update(chapter=4)), ("bad_chapter", J3)),
    (_edit(J3, lambda d: d["verses"].reverse()), ("bad_chapter", J3)),
    (_edit(J3, lambda d: d["verses"].append(d["verses"][-1])), ("bad_chapter", J3)),
    (_edit(J3, lambda d: d["verses"][0].pop("notes")), ("bad_chapter", J3)),
    (_edit(J3, lambda d: d["verses"][0].update(text=" ")), ("empty_text", "John 3:1")),
    (_repeat_json_key, ("bad_chapter", J3)),
    (_edit(P4, lambda d: d.update(heading=" ")), ("empty_text", "Psalms 4:0")),
    (_edit(P4, lambda d: d.update(heading=[])), ("not_text", "Psalms 4:0")),
    (_edit(J3, lambda d: d.update(heading="synthetic")), ("bad_chapter", J3)),
    (_heading(["題註"]), ("bad_manifest", "notes")),
    (_heading(["題註", " "]), ("empty_text", "Psalms 4:0 note 2")),
    (_heading([5]), ("not_text", "Psalms 4:0 note 1")),
    (_heading([]), ("bad_chapter", P4)),
    (_heading("題註"), ("bad_chapter", P4)),
    (_heading({"題": "註"}), ("bad_chapter", P4)),
    (_heading(["題註"], J3), ("bad_chapter", J3)),
    (_edit(P3, lambda d: d.pop("heading_notes")), ("bad_manifest", "notes")),
    (_edit(J3, lambda d: d["verses"].insert(0, {"verse": 0, "text": "合成標題", "notes": []})),
     ("bad_chapter", J3)),
    (_edit(J3, lambda d: d["verses"].append({"verse": 177, "text": "合成經文", "notes": []})),
     ("bad_chapter", J3)),
    (_pad(J3, MIB4 + 1), ("too_large", J3)),
    (_pad("manifest.json", 64 * 1024 + 1), ("too_large", "manifest.json")),
    (lambda db: (db / J3).write_text("{"), ("bad_file", J3)),
    (_drop_verse_and_fix_the_count, ("missing_verse", "John 3:2")),
])
def test_the_verifier_catches_damage(published, db, change, expected):
    change(db)
    with pytest.raises(ScriptureError) as e:
        verify_database(db, published.path("inventory"))
    assert expected in {(i.kind, i.where) for i in e.value.issues}


def test_the_verifier_refuses_a_symlinked_root(published, db, tmp_path):
    (tmp_path / "link").symlink_to(db)
    with pytest.raises(ScriptureError) as e:
        verify_database(tmp_path / "link", published.path("inventory"))
    assert [i.kind for i in e.value.issues] == ["symlink"]


@pytest.mark.parametrize("where", [".", "chapters", "chapters/43", J3, "manifest.json"])
def test_the_verifier_refuses_an_acl_anywhere(published, db, monkeypatch, where):
    if where == J3:
        (db / J3).write_text("{")      # not reported as well: it is refused before it is read
    _pretend_acl(monkeypatch, lambda fd: _is_at(fd, db / where))
    with pytest.raises(ScriptureError) as e:
        verify_database(db, published.path("inventory"))
    assert [(i.kind, i.where) for i in e.value.issues] == [("not_private", where)]


@pytest.mark.parametrize("after_the_scan", [False, True])
@pytest.mark.parametrize("where", ["chapters", "chapters/43"])
def test_the_verifier_never_goes_through_a_linked_folder(published, db, monkeypatch, where,
                                                         after_the_scan):
    def swap():
        (db / where).rename(db.parent / "moved")
        (db / where).symlink_to(db.parent / "moved")

    real = osc._scan_files

    def scan_then_swap(root):
        issues = real(root)
        swap()
        return issues

    if after_the_scan:
        monkeypatch.setattr(osc, "_scan_files", scan_then_swap)
    else:
        swap()
    with pytest.raises(ScriptureError) as e:
        verify_database(db, published.path("inventory"))
    assert ("symlink", where) in {(i.kind, i.where) for i in e.value.issues}


# ---------------- comparing a database with the authorized originals
@pytest.fixture
def differences(published, db, tmp_path):
    """The (kind, where) of every difference between db and these originals."""
    def compare(verses=None, notes=None) -> set:
        paths = []
        for name, value in (("verses", verses), ("notes", notes)):
            paths.append(None if value is None else tmp_path / f"original-{name}.json")
            if value is not None:
                paths[-1].write_text(json.dumps(value, ensure_ascii=False), "utf-8")
        with pytest.raises(ScriptureError) as e:
            verify_database(db, published.path("inventory"), *paths)
        return {(i.kind, i.where) for i in e.value.issues}
    return compare


def test_altered_wording_is_found_only_with_the_originals(published, db, differences):
    inventory = published.path("inventory")
    assert verify_database(db, inventory, published.path("verses"), published.path("notes"))
    # an altered verse, one verse's notes in another order, an altered heading note: no count changes
    _edit(J3, lambda d: d["verses"][1].update(text="合成經文，改過。"))(db)
    _edit("chapters/1/1.json", lambda d: d["verses"][0].update(notes=["註一：後", "註二：先", "註二：先"]))(db)
    _heading(["題註二", "改過"], P3)(db)
    verify_database(db, inventory)

    wrong_notes = {("note_mismatch", "Genesis 1:1 note 1"), ("note_mismatch", "Genesis 1:1 note 2"),
                   ("note_mismatch", "Psalms 3:0 note 2")}
    assert differences(verses=make_verses()) == {("verse_mismatch", "John 3:2")}
    assert differences(notes=NOTES) == wrong_notes
    assert differences(make_verses(), NOTES) == {("verse_mismatch", "John 3:2")} | wrong_notes


def test_a_difference_that_unicode_normalization_would_hide_is_found(db, differences):
    _edit(J3, lambda d: d["verses"][0].update(text="合成\u4e0d變"))(db)
    assert differences(make_verses() | {"John 3:1": "合成\uf967變"}) == {("verse_mismatch", "John 3:1")}


def test_references_on_one_side_only_are_found(differences):
    verses = make_verses() | {"John 3:3": "合成經文"}
    del verses["John 3:1"]
    notes = {"Genesis 1:1": NOTES["Genesis 1:1"][:2], "Revelation 22:2": ["末註"],
             "John 3:2": ["孤註"], "John 3:1": []}
    assert differences(verses, notes) == {
        ("verse_mismatch", "John 3:1"), ("verse_mismatch", "John 3:3"),
        ("note_mismatch", "Psalms 3:0"), ("note_mismatch", "Genesis 1:1"),
        ("note_mismatch", "John 3:2")}


def test_an_unsound_original_is_refused(differences):
    assert differences({"約三1": "合成經文"}) == {("bad_key", "entry 1")}
    assert differences(notes={"John 3:1": "註"}) == {("not_text", "John 3:1")}
    assert differences(make_verses() | {"John 3:1": None}) == {("not_text", "John 3:1")}


# ---------------- the command line
def _args(files, command):
    return [command, "--verses", str(files.path("verses")), "--inventory",
            str(files.path("inventory"))]


def test_unknown_option_does_not_echo_paths(capsys):
    with pytest.raises(SystemExit) as exit_info:
        main(["check", "--verses", "v", "--inventory", "i", "--headingz", "/private/SYNTHETIC.json"])
    assert exit_info.value.code == 2
    out, err = capsys.readouterr()
    assert not out and "SYNTHETIC" not in err
    assert "invalid arguments, see --help" in err


def test_unresolvable_output_home_is_refused_without_echoing_path(files, capsys, monkeypatch):
    # An unknown user leaves the tilde unchanged; don't query the host's user directory.
    monkeypatch.setattr(os.path, "expanduser", lambda path: path)
    assert main([*_args(files, "import"), "--out", "~nosuch_synthetic_user/db"]) == 1
    out, err = capsys.readouterr()
    assert not out and "bad_destination" in err
    assert "nosuch_synthetic_user" not in err and "Traceback" not in err


def test_headings_cli_round_trip(files, capsys):
    files.headings = {"Psalms 3:0": f" {SECRET}\n", "Psalms 150:0": "synthetic"}
    files.notes = NOTES
    h = ["--headings", str(files.path("headings"))]
    args = [*h, "--notes", str(files.path("notes"))]
    assert main([*_args(files, "check"), *args]) == 0
    assert not files.out.exists()
    assert main([*_args(files, "import"), *args, "--out", str(files.out)]) == 0
    chapter = _chapter(files.out, 19, 3)
    assert chapter["heading"] == f" {SECRET}\n"
    assert chapter["heading_notes"] == NOTES["Psalms 3:0"]
    assert [v["verse"] for v in chapter["verses"]] == [1, 2]
    assert "heading" not in _chapter(files.out, 19, 4)
    assert _chapter(files.out, 19, 150)["heading"] == "synthetic"
    verify = ["verify", str(files.out), "--inventory", str(files.path("inventory"))]
    assert main([*verify, *h]) == 0
    said = "".join(capsys.readouterr())
    assert "headings match" in said and f"{TOTAL} verses, 6 notes" in said
    assert SECRET not in said


def test_check_reports_without_writing(inputs, capsys):
    assert main(_args(inputs, "check")) == 0
    assert str(TOTAL) in capsys.readouterr().out
    assert list(inputs.private.iterdir()) == []


def test_import_then_verify_from_the_command_line(files, capsys):
    assert main([*_args(files, "import"), "--out", str(files.out)]) == 0
    verify = ["verify", str(files.out), "--inventory", str(files.path("inventory"))]
    assert main(verify) == 0
    assert "合成" not in "".join(capsys.readouterr())
    (files.out / J3).unlink()
    assert main(verify) == 1
    assert J3 in capsys.readouterr().err


def test_problems_never_print_text(files, capsys):
    files.verses["John 3:1"] = SECRET + "\x00"
    files.verses[SECRET] = SECRET
    files.verses["John 3:9"] = SECRET
    files.notes = {"John 3:7": [SECRET], SECRET: [SECRET]}
    args = [*_args(files, "import"), "--notes", str(files.path("notes")), "--out", str(files.out)]
    assert main(args) == 1
    said = "".join(capsys.readouterr())
    assert "John 3:9" in said and "bad_key" in said
    assert SECRET not in said and SECRET[:2] not in said


def test_broken_json_does_not_print_text(inputs, capsys):
    inputs.raw["verses"] = ('{"John 3:1": "' + SECRET + '" oops}').encode()
    assert main(_args(inputs, "check")) == 1
    said = "".join(capsys.readouterr())
    assert "bad_file" in said and SECRET[:2] not in said


def test_verify_compares_with_the_originals_without_printing_text(files, capsys):
    files.notes = {"Psalms 3:0": [SECRET]}
    files.verses["John 3:1"] = SECRET
    files.run()
    base = ["verify", str(files.out), "--inventory", str(files.path("inventory"))]
    verses, notes = ["--verses", str(files.path("verses"))], ["--notes", str(files.path("notes"))]
    said = []

    def run(*args):
        code = main([*base, *args])
        said.append("".join(capsys.readouterr()))
        return code

    # what was not compared has to be said, so that success is not taken for more than it is
    assert run() == 0 and "verses not compared" in said[-1] and "notes not compared" in said[-1]
    assert run(*verses) == 0 and "verses match" in said[-1] and "notes not compared" in said[-1]
    assert run(*verses, *notes) == 0 and "notes match" in said[-1] and "headings not compared" in said[-1]
    files.headings = {}
    assert run(*verses, *notes, "--headings", str(files.path("headings"))) == 0
    assert "not compared" not in said[-1]
    files.verses["John 3:1"] = SECRET + "改"
    files.notes = {"Psalms 3:0": [SECRET + "改"]}
    files.path("verses")
    files.path("notes")
    assert run(*verses, *notes) == 1
    assert "verse_mismatch: 1" in said[-1] and "note_mismatch: 1" in said[-1]
    assert "John 3:1" in said[-1] and "Psalms 3:0 note 1" in said[-1]
    assert SECRET[:2] not in "".join(said) and "改" not in "".join(said)


def test_sensitive_filenames_are_not_reported(db, published, capsys):
    name = "SYNTHETIC-SECRET"
    (db / name).touch()
    (db / "chapters/43" / name).symlink_to("missing")
    inventory = published.path("inventory")
    with pytest.raises(ScriptureError) as error:
        verify_database(db, inventory)
    assert name not in repr(error.value.issues)
    assert main(["verify", str(db), "--inventory", str(inventory), "--all"]) == 1
    said = "".join(capsys.readouterr())
    assert "unexpected_file" in said and "symlink" in said
    assert name not in said and str(db) not in said


def test_sensitive_paths_are_not_reported_on_io_error(files, capsys, monkeypatch):
    def fail(*args):
        raise OSError(5, str(files.out))

    def cleanup_failure(*args, **kwargs):
        raise OSError(5, str(files.out))

    monkeypatch.setattr(osc, "_write_file", fail)
    monkeypatch.setattr(shutil, "rmtree", cleanup_failure)
    assert main([*_args(files, "import"), "--out", str(files.out)]) == 1
    said = "".join(capsys.readouterr())
    assert "unfinished copy" in said and str(files.tmp) not in said


def test_a_full_disk_is_reported_and_refused(files, capsys, monkeypatch):
    def full(fd, path, data):
        raise OSError(28, "No space left on device", str(path))
    monkeypatch.setattr(osc, "_write_file", full)
    assert main([*_args(files, "import"), "--out", str(files.out)]) == 1
    assert "No space left" in capsys.readouterr().err
    assert list(files.private.iterdir()) == []
