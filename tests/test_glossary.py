"""The glossary as the desktop app's Glossary page uses it: the edits file, origins, dates, ids,
duplicates, script forms, export and import."""
import shutil
from pathlib import Path

import pytest

from cue.context.store import ContextStore, DuplicateEnglish

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture
def packs(tmp_path):
    shutil.copytree(ROOT / "packs" / "base", tmp_path / "base")
    (tmp_path / "user").mkdir()
    return tmp_path


# ---------------- the edits file
def test_edits_go_to_the_edits_file(packs):
    ctx = ContextStore(packs)
    ctx.upsert({"en": ["sister church"], "zh_hant": "姊妹召會"}, today="2026-12-19")
    f = packs / "edits" / "glossary.yaml"
    assert f.exists() and not (packs / "user" / "glossary.yaml").exists()
    assert "2026-12-19" in f.read_text(encoding="utf-8")
    assert ContextStore(packs).entries["sister-church"].zh_hant == "姊妹召會"


def test_edits_path_can_be_given(packs, tmp_path):
    other = tmp_path / "elsewhere" / "g.yaml"
    ContextStore(packs, edits=other).upsert({"en": ["x y"], "zh_hant": "甲乙"})
    assert other.exists()


def test_old_user_glossary_moves_once(packs):
    (packs / "user" / "glossary.yaml").write_text(
        "- id: pray-read\n  en: [pray-read]\n  zh_hant: 禱讀X\n", encoding="utf-8")
    ctx = ContextStore(packs)
    assert ctx.entries["pray-read"].zh_hant == "禱讀X"
    assert (packs / "edits" / "glossary.yaml").exists()


def test_damaged_edits_file_is_kept_before_saving(packs):
    f = packs / "edits" / "glossary.yaml"
    f.parent.mkdir()
    f.write_text("- id: [unclosed\n", encoding="utf-8")
    ctx = ContextStore(packs)
    ctx.upsert({"en": ["x y"], "zh_hant": "甲乙"}, today="2026-12-19")
    kept = packs / "edits" / "glossary.yaml.broken-2026-12-19"
    assert kept.read_text(encoding="utf-8") == "- id: [unclosed\n"


def test_edits_file_is_ordered_by_id(packs):
    ctx = ContextStore(packs)
    for en in ("zz term", "aa term"):
        ctx.upsert({"en": [en], "zh_hant": "甲"})
    text = (packs / "edits" / "glossary.yaml").read_text(encoding="utf-8")
    assert text.index("aa-term") < text.index("zz-term")


# ---------------- origins, ids, duplicates
def test_origins_and_no_bible_books(packs):
    ctx = ContextStore(packs)
    ctx.upsert({"en": ["sister church"], "zh_hant": "姊妹召會"})
    ctx.upsert({"id": "pray-read", "en": ["pray-read"], "zh_hant": "禱讀(改)"})
    ctx.delete("vision")
    rows = {r["id"]: r for r in ctx.list_entries()}
    assert rows["sister-church"]["origin"] == "added"
    assert rows["pray-read"]["origin"] == "changed"
    assert rows["vision"]["origin"] == "turned_off"
    assert rows["church"]["origin"] == "built_in"
    assert not any(r["category"] == "bible book" for r in rows.values())


def test_new_ids_never_collide(packs):
    ctx = ContextStore(packs)
    assert ctx.upsert({"en": ["the vision"], "zh_hant": "異象二"}).id == "the-vision"
    ctx.delete("vision")                      # frees the English "vision"; the id stays taken
    assert ctx.upsert({"en": ["Vision"], "zh_hant": "異象三"}).id == "vision-2"


def test_duplicate_english_is_refused(packs):
    ctx = ContextStore(packs)
    with pytest.raises(DuplicateEnglish) as ex:
        ctx.upsert({"en": ["the  Divine-Economy"], "zh_hant": "甲"})  # case, spacing, hyphens ignored
    assert ex.value.existing_id == "economy-of-god"
    assert "神的經綸" in str(ex.value)
    ctx.upsert({"id": "economy-of-god", "en": ["God's economy"], "zh_hant": "神的經綸"})  # itself: fine


def test_english_of_a_turned_off_term_is_free(packs):
    ctx = ContextStore(packs)
    ctx.delete("vision")
    ctx.upsert({"en": ["vision"], "zh_hant": "新異象"})
    assert any(e.zh_hant == "新異象" for e in ctx.hits("we need a vision"))
