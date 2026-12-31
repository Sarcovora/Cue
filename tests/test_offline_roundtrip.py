"""Chapter files of footnotes -> cue.offline_notes -> cue.offline_scripture import and verify.

Both real command lines run, one on the other's output; nothing is replaced by a stand-in. Every text
is invented. The books, chapter counts and expected results are written out here, not taken from cue.
"""
import json
import os
from pathlib import Path

import pytest

from cue import offline_notes, offline_scripture

pytestmark = pytest.mark.skipif(os.name != "posix", reason="publishing needs POSIX permissions")

CANON = [
    ("Genesis", 50), ("Exodus", 40), ("Leviticus", 27), ("Numbers", 36), ("Deuteronomy", 34),
    ("Joshua", 24), ("Judges", 21), ("Ruth", 4), ("1 Samuel", 31), ("2 Samuel", 24), ("1 Kings", 22),
    ("2 Kings", 25), ("1 Chronicles", 29), ("2 Chronicles", 36), ("Ezra", 10), ("Nehemiah", 13),
    ("Esther", 10), ("Job", 42), ("Psalms", 150), ("Proverbs", 31), ("Ecclesiastes", 12),
    ("Song of Songs", 8), ("Isaiah", 66), ("Jeremiah", 52), ("Lamentations", 5), ("Ezekiel", 48),
    ("Daniel", 12), ("Hosea", 14), ("Joel", 3), ("Amos", 9), ("Obadiah", 1), ("Jonah", 4), ("Micah", 7),
    ("Nahum", 3), ("Habakkuk", 3), ("Zephaniah", 3), ("Haggai", 2), ("Zechariah", 14), ("Malachi", 4),
    ("Matthew", 28), ("Mark", 16), ("Luke", 24), ("John", 21), ("Acts", 28), ("Romans", 16),
    ("1 Corinthians", 16), ("2 Corinthians", 13), ("Galatians", 6), ("Ephesians", 6),
    ("Philippians", 4), ("Colossians", 4), ("1 Thessalonians", 5), ("2 Thessalonians", 3),
    ("1 Timothy", 6), ("2 Timothy", 4), ("Titus", 3), ("Philemon", 1), ("Hebrews", 13), ("James", 5),
    ("1 Peter", 5), ("2 Peter", 3), ("1 John", 5), ("2 John", 1), ("3 John", 1), ("Jude", 1),
    ("Revelation", 22)]
CHAPTERS = [(book, name, chapter) for book, (name, count) in enumerate(CANON, 1)
            for chapter in range(1, count + 1)]

TWO_LINES = "　合成題註，第一行\n第二行\n"  # an ideographic space first and a line break last


class Export:
    """All 1189 chapter files, one note on verse 1 of each, and a two-verse Bible to go with them."""

    def __init__(self, tmp: Path):
        self.source, self.private = tmp / "source", tmp / "private"
        self.source.mkdir()
        self.private.mkdir(mode=0o700)
        self.notes, self.database = self.private / "notes.json", self.private / "db"
        self.verses, self.inventory = tmp / "verses.json", tmp / "inventory.json"
        self.last_id = 0
        for book, _name, chapter in CHAPTERS:
            self.put(book, chapter, [(1, 1, f"合成註{book}之{chapter}")])
        self.verses.write_text(json.dumps(
            {f"{name} {chapter}:{verse}": f"合成經文{book}之{chapter}之{verse}"
             for book, name, chapter in CHAPTERS for verse in (1, 2)}), "utf-8")
        self.inventory.write_text(json.dumps(
            {"schema": 1, "edition": "synthetic", "source": "written by hand for tests",
             "verses": {name: [2] * count for name, count in CANON}, "omitted": {}}), "utf-8")

    def put(self, book: int, chapter: int, notes: list[tuple[int, int, str]]) -> None:
        """Write a chapter file from (verse, note number, text), in the order given."""
        rows = []
        for verse, number, text in notes:
            self.last_id += 1
            rows.append({"id": self.last_id, "chapter_code": str(book), "section_code": str(chapter),
                         "segment_code": str(verse), "unit_code": "1", "note_loc": "0",
                         "note_num": str(number), "note_content": text})
        path = self.source / str(book) / f"{chapter}.json"
        path.parent.mkdir(exist_ok=True)
        path.write_text(json.dumps(rows), "utf-8")

    def export(self) -> int:
        return offline_notes.main([str(self.source), "--output", str(self.notes)])

    def files(self) -> list[str]:
        return ["--verses", str(self.verses), "--inventory", str(self.inventory),
                "--notes", str(self.notes)]

    def install(self) -> int:
        return offline_scripture.main(["import", *self.files(), "--out", str(self.database)])

    def verify(self) -> int:
        return offline_scripture.main(["verify", str(self.database), *self.files()])


@pytest.fixture
def made(tmp_path):
    return Export(tmp_path)


def test_a_complete_export_is_imported_and_verified_unchanged(made, capsys):
    # ten notes out of order, so that sorting them as text would put 10 before 2
    made.put(1, 1, [(1, n, f"創註{n}") for n in (10, 2, 9, 1, 8, 3, 7, 4, 6, 5)]
             + [(2, 1, ""), (2, 1, "只在一處")])
    made.put(19, 3, [(1, 1, "節註"), (0, 2, "題註二"), (0, 1, TWO_LINES)])

    assert made.export() == 0
    assert made.install() == 0
    capsys.readouterr()
    assert made.verify() == 0
    said = capsys.readouterr().out
    # 1187 chapters with 1 note, Genesis 1 with 11 and Psalm 3 with 3
    assert "1189 chapters, 2378 verses, 1201 notes" in said
    assert "verses match the original" in said and "notes match the original" in said

    special = {
        (1, 1): {"book": 1, "chapter": 1, "verses": [
            {"verse": 1, "text": "合成經文1之1之1",
             "notes": ["創註1", "創註2", "創註3", "創註4", "創註5", "創註6", "創註7", "創註8", "創註9",
                       "創註10"]},
            {"verse": 2, "text": "合成經文1之1之2", "notes": ["只在一處"]}]},
        (19, 3): {"book": 19, "chapter": 3,
                  "heading_notes": ["　合成題註，第一行\n第二行\n", "題註二"], "verses": [
                      {"verse": 1, "text": "合成經文19之3之1", "notes": ["節註"]},
                      {"verse": 2, "text": "合成經文19之3之2", "notes": []}]}}
    # the files themselves, not what the verifier says about them
    for book, _name, chapter in CHAPTERS:
        path = made.database / "chapters" / str(book) / f"{chapter}.json"
        usual = {"book": book, "chapter": chapter, "verses": [
            {"verse": 1, "text": f"合成經文{book}之{chapter}之1", "notes": [f"合成註{book}之{chapter}"]},
            {"verse": 2, "text": f"合成經文{book}之{chapter}之2", "notes": []}]}
        assert json.loads(path.read_bytes().decode("utf-8")) == special.get((book, chapter), usual)
    manifest = json.loads((made.database / "manifest.json").read_text("utf-8"))
    assert (manifest["complete"], manifest["chapters"], manifest["notes"]) == (True, 1189, 1201)


def test_a_windows_line_break_is_refused_by_both_sides_and_never_repaired(made, capsys):
    text = "合成題註，第一行\r\n第二行"
    made.put(19, 3, [(0, 1, text)])
    assert made.export() == 1
    said = capsys.readouterr()
    assert json.loads(said.out)["problems"] == {
        "damaged_text": {"count": 1, "chapters": {"Psalms": "3"}}}
    assert "合成" not in said.out + said.err
    assert list(made.private.iterdir()) == []

    # the same note put past the exporter by hand
    made.notes.write_text(json.dumps({"Psalms 3:0": [text]}), "utf-8")
    assert made.install() == 1
    said = capsys.readouterr()
    assert "damaged_text: 1\n  Psalms 3:0 note 1\n" in said.err
    assert "合成" not in said.out + said.err
    assert list(made.private.iterdir()) == [made.notes]


# Every control character, and others that look risky. True: may be in a note.
CHARACTERS = {**{chr(c): False for c in [*range(0x00, 0x20), *range(0x7f, 0xa0), 0xfeff, 0xfffd]},
              "\n": True, " ": True, "~": True, "\xa0": True, "\u200b": True, "\u2028": True,
              "\u3000": True, "\ue000": True, "\uf967": True, "\ufffc": True, "\U00020000": True}


def test_both_sides_agree_on_every_risky_character(made, capsys):
    # one character per chapter, because the exporter names chapters and not notes
    places = dict(zip(CHARACTERS, CHAPTERS))
    for c, (book, _name, chapter) in places.items():
        made.put(book, chapter, [(1, 1, f"合{c}成")])
    sound = {place for c, place in places.items() if CHARACTERS[c]}
    damaged = {place for c, place in places.items() if not CHARACTERS[c]}
    assert (len(sound), len(damaged)) == (11, 66)

    result = offline_notes.audit(made.source)
    report = result.report()["problems"]
    assert list(report) == ["damaged_text"] and report["damaged_text"]["count"] == 66
    for book, name, chapter in sound | damaged:  # each chapter on its own, as only names are given
        spans = report["damaged_text"]["chapters"].get(name, "")
        named = any(int(a) <= chapter <= int(b or a)
                    for a, _dash, b in (s.partition("-") for s in spans.split(", ") if s))
        assert named == ((book, name, chapter) in damaged), (name, chapter)

    made.notes.write_text(json.dumps({f"{name} {chapter}:1": [f"合{c}成"]
                                      for c, (_book, name, chapter) in places.items()}), "utf-8")
    with pytest.raises(offline_scripture.ScriptureError) as e:
        offline_scripture.check_export(made.verses, made.inventory, made.notes)
    assert {(i.kind, i.where) for i in e.value.issues} == {
        ("damaged_text", f"{name} {chapter}:1 note 1") for _book, name, chapter in damaged}
