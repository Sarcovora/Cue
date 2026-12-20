"""The footnote-terms tool: English candidates, Chinese notes, pairing, the run.

All note text here is invented; real footnote text is never committed."""
import json
from pathlib import Path

from cue.footnotes.english import Note, candidates, read_notes


def make_vault(root: Path, lines: list[str], abbrev: str = "Rom.", order: int = 45,
               chapter: int = 8) -> Path:
    (root / ".rcv").mkdir(parents=True, exist_ok=True)
    (root / ".rcv" / "books.json").write_text(json.dumps([{"abbrev": abbrev, "order": order}]))
    folder = root / "Romans"
    folder.mkdir(exist_ok=True)
    head = f'---\ntitle: "{abbrev} {chapter} (notes)"\n---\n'
    (folder / f"{abbrev} {chapter} (notes).md").write_text(head + "\n".join(lines) + "\n")
    return root


def note(v: int, text: str, italic: list[str] | None = None, ch: int = 8) -> Note:
    return Note(45, ch, v, text, italic or [])


# ---------------- English notes and candidates

def test_read_notes_strips_markup(tmp_path):
    vault = make_vault(tmp_path, [
        "**8:2 note 1** — The *law* *of* *the* *spirit* *of* *life* frees us, see "
        "[[Rom. 5#^rom-5-16|Rom. 5:16]]. ^fn-rom-8-2-1",
        "not a note line",
    ])
    assert read_notes(vault) == [
        Note(45, 8, 2, "The law of the spirit of life frees us, see Rom. 5:16.",
             ["law of the spirit of life"])]


def test_candidates_counts_notes_and_keeps_longest():
    notes = [note(v, f"Here the divine dispensing life, case {w}.")
             for v, w in ((1, "one"), (2, "two"), (3, "three"))]
    found = {c.en: c for c in candidates(notes, lambda en: False)}
    assert "divine dispensing life" in found
    assert found["divine dispensing life"].notes == 3
    assert found["divine dispensing life"].verses == [(45, 8, 1), (45, 8, 2), (45, 8, 3)]
    assert found["divine dispensing life"].chapters == [(45, 8)]
    assert "dispensing life" not in found
    assert "divine dispensing" not in found


def test_candidates_drop_rules():
    notes = [note(v, "In this verse the organic union grows. Of the mingled spirit we speak. "
                     "Holy temple wording.", ["holy temple wording"])
             for v in (1, 2, 3)]
    notes.append(note(4, "The rare phrase twice. The rare phrase again."))
    notes.append(note(5, "Again the rare phrase."))
    found = {c.en for c in candidates(notes, lambda en: en == "mingled spirit")}
    assert "organic union grows" in found
    assert "of the" not in found                 # stopword edge
    assert "this verse" not in found             # note wording
    assert "verse the organic union" not in found
    assert "rare phrase" not in found            # only 2 notes
    assert "mingled spirit" not in found         # already in the glossary
    assert "holy temple wording" not in found    # only ever quoted verse words


def test_defined_and_italic_rank_higher():
    notes = [note(1, "Organic salvation is life. Judicial redemption came."),
             note(2, "Organic salvation grows. Judicial redemption stood."),
             note(3, "Organic salvation saves. Judicial redemption again.")]
    found = {c.en: c for c in candidates(notes, lambda en: False)}
    assert found["organic salvation"].defined
    assert not found["judicial redemption"].defined
    assert found["organic salvation"].score > found["judicial redemption"].score
    ranked = [c.en for c in candidates(notes, lambda en: False)]
    assert ranked.index("organic salvation") < ranked.index("judicial redemption")


# ---------------- Chinese notes

from cue.footnotes.chinese_notes import ZhNote, fetch_chapters  # noqa: E402

ZH_ROW = {"chapter_code": 45, "section_code": 8, "segment_code": 2, "note_num": 1, "note_loc": 0,
          "note_content": "生命之靈的律"}


def test_fetch_caches_and_never_refetches(tmp_path):
    urls = []

    def get(url):
        urls.append(url)
        return json.dumps([ZH_ROW]).encode()

    first = fetch_chapters([(45, 8)], tmp_path, get=get, delay=0, log=lambda *a: None)
    again = fetch_chapters([(45, 8)], tmp_path, get=get, delay=0, log=lambda *a: None)
    assert first == again == {(45, 8): [ZhNote(45, 8, 2, "生命之靈的律")]}
    assert len(urls) == 1
    assert urls[0].endswith("chapter_code=45&section_code=8")


def test_failed_chapter_is_retried_next_run(tmp_path):
    calls = []

    def get(url):
        calls.append(url)
        raise OSError("offline")

    assert fetch_chapters([(45, 8)], tmp_path, get=get, delay=0, log=lambda *a: None) == {}
    assert len(calls) == 2
    assert not list(tmp_path.rglob("*.json"))
