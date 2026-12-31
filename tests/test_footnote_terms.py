"""The footnote-terms tool: English candidates, Chinese notes, pairing, the run.

All note text here is invented; real footnote text is never committed."""
import json
from pathlib import Path

from cue.footnotes.english import Note, candidates, read_notes


def make_vault(root: Path, lines: list[str], abbrev: str = "Rom.", order: int = 45,
               chapter: int = 8) -> Path:
    (root / ".rcv").mkdir(parents=True, exist_ok=True)
    (root / ".rcv" / "books.json").write_text(json.dumps([{"abbrev": abbrev, "order": order}]), "utf-8")
    folder = root / "Romans"
    folder.mkdir(exist_ok=True)
    head = f'---\ntitle: "{abbrev} {chapter} (notes)"\n---\n'
    (folder / f"{abbrev} {chapter} (notes).md").write_text(head + "\n".join(lines) + "\n", "utf-8")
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


def test_candidates_keep_shorter_terms_too():
    notes = [note(v, f"Here the divine dispensing life, case {w}.")
             for v, w in ((1, "one"), (2, "two"), (3, "three"))]
    found = {c.en: c for c in candidates(notes, lambda en: False)}
    assert "divine dispensing life" in found
    assert found["divine dispensing life"].notes == 3
    assert found["divine dispensing life"].verses == [(45, 8, 1), (45, 8, 2), (45, 8, 3)]
    assert found["divine dispensing life"].chapters == [(45, 8)]
    assert "dispensing life" in found          # shorter terms are more versatile: kept too
    assert "divine dispensing" in found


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


# ---------------- pairing

from cue.footnotes.english import Candidate  # noqa: E402
from cue.footnotes.pairing import clean, pair, snippets, verify  # noqa: E402


def cand(en="law of the spirit of life", chapters=((45, 8), (45, 7)), verses=((45, 8, 2),)):
    return Candidate(en, 3, list(chapters), list(verses), False, False, 3.0)


ZH = {
    (45, 8): [ZhNote(45, 8, 5, "這裏說到聖靈。"), ZhNote(45, 8, 2, "這裏的生命之靈的律，是神聖的。")],
    (45, 7): [ZhNote(45, 7, 23, "與生命之靈的律相對。")],
}


def test_clean():
    assert clean("「生命之灵的律」。\nextra") == "生命之灵的律"
    assert clean("NONE") == ""
    assert clean('  "召會"  ') == "召會"


def test_verify_accepts_simplified_answer_and_returns_traditional():
    assert verify("生命之灵的律", cand(), ZH) == ("生命之靈的律", 2)


def test_verify_rejects_text_not_in_notes_and_non_chinese():
    assert verify("生命的律法", cand(), ZH) is None
    assert verify("law", cand(), ZH) is None
    assert verify("律", cand(), ZH) is None


def test_pair_records_reason():
    r = pair(cand(), ZH, lambda prompt: "NONE")
    assert r["zh"] is None and r["reason"] == "none"
    asked = []
    r = pair(cand(chapters=((1, 1),), verses=((1, 1, 1),)), ZH, lambda p: asked.append(p) or "x")
    assert r["reason"] == "no chinese notes" and not asked
    r = pair(cand(), ZH, lambda p: "生命的律法")
    assert r["zh"] is None and r["reason"] == "not in notes"
    r = pair(cand(), ZH, lambda p: "生命之靈的律")
    assert (r["en"], r["zh"], r["confirm"], r["chapters"], r["reason"]) == (
        "law of the spirit of life", "生命之靈的律", 2, 2, "")


def test_snippets_prefer_same_verse():
    s = snippets(cand(), ZH)
    assert s[0].startswith("這裏的生命之靈的律")
    assert len(s) == 3


# ---------------- the run

import shutil  # noqa: E402

import yaml  # noqa: E402

from cue.context.store import ContextStore  # noqa: E402
from cue.footnotes.build import OUT_NAME, run, write_terms  # noqa: E402

REPO = Path(__file__).resolve().parent.parent
TERM_LINES = [f"**8:{v} note 1** — The organic lampstand union grows, and God's economy "
              f"is there, case {w}. ^fn-rom-8-{v}-1"
              for v, w in ((1, "one"), (2, "two"), (3, "three"))]
TERM_ZH = [{"chapter_code": 45, "section_code": 8, "segment_code": 1, "note_num": 1,
            "note_loc": 0, "note_content": "這是生機燈臺聯結的長大。"}]


def run_setup(tmp_path):
    vault = make_vault(tmp_path / "vault", TERM_LINES)
    packs = tmp_path / "packs"
    shutil.copytree(REPO / "packs" / "base", packs / "base")
    (packs / "user").mkdir()
    return vault, packs, tmp_path / "cache"


def answer(prompt):
    return "生機燈臺聯結" if '"organic lampstand union' in prompt else "NONE"


def go(vault, packs, cache, ask=answer):
    return run(vault, packs, cache, ask, get=lambda url: json.dumps(TERM_ZH).encode(), delay=0,
               log=lambda *a: None)


def test_run_writes_terms_and_review_list(tmp_path):
    vault, packs, cache = run_setup(tmp_path)
    go(vault, packs, cache)
    entries = yaml.safe_load((packs / "suggestions" / OUT_NAME).read_text("utf-8"))
    mine = [e for e in entries if e["en"] == ["organic lampstand union"]]
    assert len(mine) == 1
    e = mine[0]
    assert e["en"] == [e["en"][0]] and "organic lampstand union" in e["en"][0]
    assert e["review"] is True and e["category"] == "term"
    assert "note" not in e and "always" not in e
    rows = (cache / "review.tsv").read_text("utf-8").splitlines()
    assert rows[0].split("\t")[:3] == ["score", "en", "zh"]
    assert any("生機燈臺聯結" in r for r in rows[1:])
    # suggestions only: never live in translation until someone checks and imports them
    assert ContextStore(packs).find_english(e["en"][0]) is None


def test_run_resumes(tmp_path):
    vault, packs, cache = run_setup(tmp_path)
    first = go(vault, packs, cache)

    def boom(prompt):
        raise AssertionError("asked again")

    assert go(vault, packs, cache, ask=boom) == first


def test_rerun_keeps_its_own_terms(tmp_path):
    vault, packs, cache = run_setup(tmp_path)
    go(vault, packs, cache)
    (cache / "results.jsonl").unlink()
    go(vault, packs, cache)
    entries = yaml.safe_load((packs / "suggestions" / OUT_NAME).read_text("utf-8"))
    assert any(e["zh_hant"] == "生機燈臺聯結" for e in entries)


def test_existing_glossary_wins(tmp_path):
    vault, packs, cache = run_setup(tmp_path)
    prompts = []
    go(vault, packs, cache, ask=lambda p: prompts.append(p) or answer(p))
    assert prompts and not any("\"god's economy" in p for p in prompts)


def test_ids_do_not_clash(tmp_path):
    packs = tmp_path / "packs"
    shutil.copytree(REPO / "packs" / "base", packs / "base")
    store = ContextStore(packs)
    results = [{"en": "lamp stand union", "zh": "甲乙", "score": 2.0},
               {"en": "lamp: stand union", "zh": "丙丁", "score": 1.0},
               {"en": "the church", "zh": "召會", "score": 5.0}]
    path = packs / "suggestions" / OUT_NAME
    path.parent.mkdir()
    assert write_terms(results, store, set(), path) == 2
    ids = [e["id"] for e in yaml.safe_load(path.read_text("utf-8"))]
    assert ids == ["lamp-stand-union", "lamp-stand-union-2"]


def test_candidates_drop_text_notes_and_dangling_possessives():
    notes = [note(v, "Some mss read lampstand oil. According to God's word. The Greek word "
                     "signifies Christ's life.") for v in (1, 2, 3)]
    found = {c.en for c in candidates(notes, lambda en: False)}
    assert "lampstand oil" in found
    assert not any(p.endswith("'s") for p in found)
    assert not any(w in p.split() for p in found for w in ("mss", "greek", "signifies"))


def test_failed_chapter_is_fetched_again_on_the_next_run(tmp_path):
    vault, packs, cache = run_setup(tmp_path)

    def offline(url):
        raise OSError("offline")

    run(vault, packs, cache, answer, get=offline, delay=0, log=lambda *a: None)
    results = go(vault, packs, cache)
    assert any(r["zh"] == "生機燈臺聯結" for r in results)


def test_a_turned_off_term_is_not_added_back(tmp_path):
    vault, packs, cache = run_setup(tmp_path)
    (packs / "edits").mkdir()
    (packs / "edits" / "glossary.yaml").write_text(
        "- id: mine\n  en: [organic lampstand union grows]\n  zh_hant: 甲乙\n  disabled: true\n", "utf-8")
    prompts = []
    go(vault, packs, cache, ask=lambda p: prompts.append(p) or answer(p))
    assert not any('"organic lampstand union grows"' in p for p in prompts)
    entries = yaml.safe_load((packs / "suggestions" / OUT_NAME).read_text("utf-8"))
    assert not any(e["en"] == ["organic lampstand union grows"] for e in entries)


def test_verify_stores_traditional_even_when_conversion_changes_length(monkeypatch):
    import cue.footnotes.pairing as pairing
    monkeypatch.setattr(pairing, "t2s", lambda t: t.replace("靈", "灵") + ("。" if len(t) > 8 else ""))
    assert verify("生命之灵的律", cand(), ZH) == ("生命之靈的律", 2)


def test_suggestions_are_grouped_by_confidence_with_evidence(tmp_path):
    packs = tmp_path / "packs"
    shutil.copytree(REPO / "packs" / "base", packs / "base")
    path = packs / "suggestions" / OUT_NAME
    path.parent.mkdir()
    results = [{"en": "doubtful term", "zh": "甲乙", "score": 9.0, "confirm": 1, "chapters": 12},
               {"en": "likely term", "zh": "丙丁", "score": 2.0, "confirm": 9, "chapters": 10},
               {"en": "possible term", "zh": "戊己", "score": 5.0, "confirm": 3, "chapters": 5}]
    write_terms(results, ContextStore(packs), set(), path)
    text = path.read_text("utf-8")
    order = [text.index(t) for t in ("likely term", "possible term", "doubtful term")]
    assert order == sorted(order)
    assert "# confirmed in 9 of 10 chapters" in text
    assert [e["en"] for e in yaml.safe_load(text)] == [["likely term"], ["possible term"], ["doubtful term"]]


def test_suggestions_carry_group_found_and_refs(tmp_path):
    from cue.context.transfer import preview
    packs = tmp_path / "packs"
    shutil.copytree(REPO / "packs" / "base", packs / "base")
    path = packs / "suggestions" / OUT_NAME
    path.parent.mkdir()
    store = ContextStore(packs)
    write_terms([{"en": "likely term", "zh": "丙丁", "score": 2, "confirm": 9, "chapters": 10,
                  "verses": [[45, 8, 2]]}], store, set(), path)
    e = yaml.safe_load(path.read_text("utf-8"))[0]
    assert (e["group"], e["found"], e["refs"]) == ("likely", [9, 10], [[45, 8, 2]])
    assert len(preview(store, path.read_text("utf-8"))["new"]) == 1


def test_verse_links_prefer_verses_whose_chinese_has_the_term(tmp_path):
    vault, packs, cache = run_setup(tmp_path)
    rows = [dict(TERM_ZH[0], segment_code=1, note_content="別的話。"),
            dict(TERM_ZH[0], segment_code=3, note_content="這是生機燈臺聯結的長大。")]
    run(vault, packs, cache, answer, get=lambda url: json.dumps(rows).encode(), delay=0,
        log=lambda *a: None)
    e = next(e for e in yaml.safe_load((packs / "suggestions" / OUT_NAME).read_text("utf-8"))
             if e["en"] == ["organic lampstand union"])
    assert e["refs"][0] == [45, 8, 3]
