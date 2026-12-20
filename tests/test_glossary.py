"""The glossary as the desktop app's Glossary page uses it: the edits file, origins, dates, ids,
duplicates, script forms, export and import."""
import shutil
from pathlib import Path

import pytest

from cue.chinese import script_forms
from cue.context.store import ContextStore, DuplicateEnglish
from cue.context.transfer import NotAGlossary, apply, export_text, preview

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


# ---------------- script forms
def test_script_forms():
    assert script_forms(" 神的经纶 ") == {"hant": "神的經綸", "hans": "神的经纶", "typed": "hans"}
    assert script_forms("神的經綸") == {"hant": "神的經綸", "hans": "神的经纶", "typed": "hant"}
    assert script_forms("神的經纶")["hant"] == "神的經綸"     # mixed scripts


# ---------------- export and import
def test_export_holds_only_edits(packs):
    ctx = ContextStore(packs)
    ctx.upsert({"en": ["sister church"], "zh_hant": "姊妹召會"}, today="2026-12-19")
    text = export_text(ctx, today="2026-12-19")
    head = "\n".join(text.splitlines()[:3])
    assert text.startswith("#") and "1 term" in head and "2026-12-19" in head
    assert "sister-church" in text and "church-life" not in text


def test_preview_and_apply(packs, tmp_path):
    here = ContextStore(packs)
    here.upsert({"id": "pray-read", "en": ["pray-read"], "zh_hant": "禱讀甲"}, today="2026-12-01")
    there = ContextStore(packs, edits=tmp_path / "there.yaml")
    there.upsert({"en": ["sister church"], "zh_hant": "姊妹召會"}, today="2026-12-10")
    there.upsert({"id": "pray-read", "en": ["pray-read"], "zh_hant": "禱讀乙"}, today="2026-12-10")
    there.upsert({"id": "vision", "en": ["vision"], "zh_hant": "異象乙"}, today="2026-12-10")
    text = export_text(there, "2026-12-10")
    p = preview(here, text)
    assert p["error"] is None
    assert [r["id"] for r in p["new"]] == ["sister-church"]
    assert [r["id"] for r in p["base_changes"]] == ["vision"]
    assert [d["id"] for d in p["different"]] == ["pray-read"] and p["different"][0]["newer"] == "theirs"
    assert apply(here, text, keep={"pray-read": "mine"}) == {"added": 1, "updated": 1}
    assert here.entries["pray-read"].zh_hant == "禱讀甲"
    assert here.entries["vision"].zh_hant == "異象乙"
    assert ContextStore(packs).entries["sister-church"].zh_hant == "姊妹召會"   # saved


def test_importing_your_own_export_changes_nothing(packs):
    ctx = ContextStore(packs)
    ctx.upsert({"en": ["sister church"], "zh_hant": "姊妹召會"})
    p = preview(ctx, export_text(ctx, "2026-12-19"))
    assert (p["new"], p["base_changes"], p["different"], p["same"]) == ([], [], [], 1)


def test_same_english_under_another_id_is_a_difference(packs, tmp_path):
    here = ContextStore(packs)
    here.upsert({"en": ["sister church"], "zh_hant": "甲"})
    there = ContextStore(packs, edits=tmp_path / "t.yaml")
    there.upsert({"id": "sis", "en": ["Sister Church"], "zh_hant": "乙"})
    text = export_text(there, "2026-12-19")
    d = preview(here, text)["different"][0]
    assert d["id"] == "sis" and d["replaces"] == "sister-church"
    apply(here, text, keep={"sis": "theirs"})
    assert "sister-church" not in here.entries and here.entries["sis"].zh_hant == "乙"


@pytest.mark.parametrize("bad", ["", "title: hello\n", "\x00\x01binary", "- just a string\n", "- id: [x\n"])
def test_not_a_glossary_is_refused(packs, bad):
    ctx = ContextStore(packs)
    ctx.upsert({"en": ["sister church"], "zh_hant": "姊妹召會"})
    before = ctx.list_entries()
    assert preview(ctx, bad)["error"]
    with pytest.raises(NotAGlossary):
        apply(ctx, bad, keep={})
    assert ctx.list_entries() == before


# ---------------- the engine's API for the Glossary page
def _client(packs, edits=""):
    from fastapi.testclient import TestClient
    from cue.config import Config
    from cue.server import create_app
    cfg = Config(asr="none", translator="mock", packs_dir=str(packs), token="t", glossary_edits=edits)
    return TestClient(create_app(cfg), headers={"x-cue-token": "t"})


def test_api_duplicate_names_the_existing_term(packs):
    with _client(packs) as c:
        r = c.post("/api/context/glossary", json={"en": ["God's economy"], "zh_hant": "甲"})
        assert r.status_code == 400
        assert r.json()["detail"]["existing_id"] == "economy-of-god"
        assert "神的經綸" in r.json()["detail"]["message"]
        rows = c.get("/api/context/glossary").json()["entries"]
        assert {r["origin"] for r in rows} == {"built_in"}


def test_api_script_forms(packs):
    with _client(packs) as c:
        assert c.get("/api/context/script", params={"text": "神的经纶"}).json()["hant"] == "神的經綸"


def test_api_export_then_import_on_another_computer(packs, tmp_path):
    with _client(packs) as c:
        c.post("/api/context/glossary", json={"en": ["sister church"], "zh_hant": "姊妹召會"})
        ex = c.get("/api/context/glossary/export").json()
    assert ex["count"] == 1 and ex["filename"].startswith("Cue glossary ") and ex["filename"].endswith(".yaml")
    with _client(packs, edits=str(tmp_path / "other.yaml")) as c2:
        p = c2.post("/api/context/glossary/import/preview", json={"text": ex["text"]}).json()
        assert [r["id"] for r in p["new"]] == ["sister-church"]
        assert c2.post("/api/context/glossary/import", json={"text": ex["text"], "keep": {}}).json() == \
            {"added": 1, "updated": 0}
        assert c2.post("/api/context/glossary/import", json={"text": "title: x", "keep": {}}).status_code == 400
        assert c2.post("/api/context/glossary/import/preview", json={"text": "title: x"}).json()["error"]
    assert (tmp_path / "other.yaml").exists()


def test_api_lets_the_app_windows_read_answers(packs):
    with _client(packs) as c:
        pre = {"Access-Control-Request-Method": "POST", "Access-Control-Request-Headers": "x-cue-token,content-type"}
        ok = c.options("/api/context/glossary", headers={"Origin": "tauri://localhost", **pre})
        assert ok.status_code == 200 and ok.headers["access-control-allow-origin"] == "tauri://localhost"
        bad = c.options("/api/context/glossary", headers={"Origin": "http://evil.example", **pre})
        assert "access-control-allow-origin" not in bad.headers
        got = c.get("/api/context/glossary", headers={"Origin": "http://tauri.localhost"})
        assert got.headers["access-control-allow-origin"] == "http://tauri.localhost"


def test_glossary_edits_flag():
    from cue.server import config_from_args
    assert config_from_args(["--glossary-edits", "/x/g.yaml"]).glossary_edits == "/x/g.yaml"
    assert config_from_args(["--port", "0"]).port == 0


def test_curly_apostrophes_are_straightened(packs):
    # regression: a term typed on a Mac ("Christ’s body") never matched the speech ("Christ's body")
    ctx = ContextStore(packs)
    with pytest.raises(DuplicateEnglish):
        ctx.upsert({"en": ["God’s economy"], "zh_hant": "甲"})
    e = ctx.upsert({"en": ["Christ’s bride"], "zh_hant": "基督的新婦"})
    assert e.en == ["Christ's bride"]
    assert e.id in [x.id for x in ctx.hits("the church is Christ's bride")]


@pytest.mark.parametrize("origin", ["http://127.0.0.1:1430", "http://localhost:1430"])
def test_api_answers_the_app_in_tauri_dev(packs, origin):
    # regression: `tauri dev` serves the windows from its own server on port 1430, and the
    # Glossary page showed "No terms yet." because the engine refused that origin
    with _client(packs) as c:
        got = c.get("/api/context/glossary", headers={"Origin": origin})
        assert got.headers.get("access-control-allow-origin") == origin
        other = c.get("/api/context/glossary", headers={"Origin": "http://localhost:8080"})
        assert "access-control-allow-origin" not in other.headers


def test_this_meetings_terms_are_listed(packs):
    import json
    (packs / "user" / "session.json").write_text(json.dumps(
        {"title": "t", "terms": "royal priesthood = 君尊的祭司體系\n# a comment"}), "utf-8")
    rows = [r for r in ContextStore(packs).list_entries() if r["origin"] == "this_meeting"]
    assert [(r["en"], r["zh_hant"]) for r in rows] == [(["royal priesthood"], "君尊的祭司體系")]


# ---------------- speed with a big glossary (footnote terms add hundreds of entries)

def test_hits_stay_fast_with_a_big_glossary(packs):
    import time

    import yaml
    extra = [{"id": f"big-{i}", "en": [f"term number {i} phrase"], "zh_hant": "詞", "review": True}
             for i in range(2000)]
    (packs / "base" / "big.yaml").write_text(yaml.safe_dump(extra), "utf-8")
    store = ContextStore(packs)
    fragments = [f"and so brothers the economy of God is that term number {i} phrase "
                 f"is wrought into us day by day in the church life" for i in range(200)]
    store.hits(fragments[0])
    t = time.perf_counter()
    for f in fragments:
        assert store.hits(f)
    per_call = (time.perf_counter() - t) / len(fragments)
    assert per_call < 0.001, f"{per_call * 1000:.2f} ms per fragment"
