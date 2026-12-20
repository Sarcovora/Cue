"""The Review page's queue: suggested term pairs waiting for an interpreter. Invented pairs only."""
import shutil
from pathlib import Path

import pytest
import yaml

from cue.context.review import Review
from cue.context.store import ContextStore

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture
def packs(tmp_path):
    shutil.copytree(ROOT / "packs" / "base", tmp_path / "base")
    (tmp_path / "user").mkdir()
    (tmp_path / "suggestions").mkdir()
    entries = [
        {"id": "doubt", "en": ["doubtful pair"], "zh_hant": "可疑", "group": "doubtful", "found": [1, 9],
         "refs": [[45, 8, 2]]},
        {"id": "lamp", "en": ["lampstand oil"], "zh_hant": "燈臺的油", "group": "likely", "found": [9, 10],
         "refs": [[45, 8, 2], [45, 8, 5]]},
        {"id": "shared", "en": ["shared phrase"], "zh_hant": "共有", "group": "possible", "found": [3, 5],
         "refs": []},
        {"id": "known", "en": ["God's economy"], "zh_hant": "神的經綸", "group": "likely", "found": [5, 5]},
    ]
    (tmp_path / "suggestions" / "footnote_terms.yaml").write_text(
        "# header\n" + yaml.safe_dump(entries, allow_unicode=True), "utf-8")
    week = tmp_path / "user" / "outlines" / "2026-12-20-community"
    week.mkdir(parents=True)
    (week / "terms.txt").write_text("communal life = 團體生活\nshared phrase = 共有\n", "utf-8")
    return tmp_path


def review(packs):
    store = ContextStore(packs)
    return store, Review(store, packs)


def test_sources_and_counts(packs):
    _, r = review(packs)
    assert r.sources() == [
        {"id": "footnotes", "label": "Footnotes", "left": 3},
        {"id": "outline:2026-12-20-community", "label": "2026-12-20-community", "left": 2}]


def test_queue_orders_by_group_and_gives_both_scripts_and_links(packs):
    _, r = review(packs)
    q = r.queue("footnotes")
    assert [i["en"] for i in q] == ["lampstand oil", "shared phrase", "doubtful pair"]
    first = q[0]
    assert (first["zh"], first["hans"], first["group"], first["found"]) == ("燈臺的油", "灯台的油", "likely", [9, 10])
    assert first["refs"][0]["url"] == "https://www.recoveryversion.com.tw/verse/45/8?verse=2"
    assert first["refs"][0]["label"] == "Romans 8:2"
    outline = r.queue("outline:2026-12-20-community")
    assert outline[0] == {"en": "communal life", "zh": "團體生活", "hans": "团体生活",
                          "source": "outline:2026-12-20-community", "group": "", "found": None, "refs": []}


def test_known_and_rejected_pairs_are_left_out(packs):
    store, r = review(packs)
    store.upsert({"en": ["doubtful pair"], "zh_hant": "別的"})
    store.delete(store.find_english("doubtful pair").id)          # added, then removed by the user
    store.upsert({"en": ["lampstand oil"], "zh_hant": "燈臺的油"})
    eid = store.find_english("lampstand oil").id
    store.delete("vision")                                         # a base term turned off
    r.reject("shared phrase", "共有", "footnotes")
    assert [i["en"] for i in r.queue("footnotes")] == ["doubtful pair"]
    assert [i["en"] for i in Review(store, packs).queue("outline:2026-12-20-community")] == ["communal life"]
    r.unreject("shared phrase", "共有")
    assert "shared phrase" in [i["en"] for i in Review(store, packs).queue("footnotes")]
    store.delete(eid)
    assert "lampstand oil" in [i["en"] for i in r.queue("footnotes")]


def test_a_turned_off_term_is_not_suggested_again(packs):
    store, r = review(packs)
    (packs / "suggestions" / "footnote_terms.yaml").write_text(yaml.safe_dump(
        [{"id": "v", "en": ["vision"], "zh_hant": "異象", "group": "likely"}], allow_unicode=True), "utf-8")
    store.delete("vision")
    assert r.queue("footnotes") == []


def test_approved_english_leaves_every_source(packs):
    store, r = review(packs)
    store.upsert({"en": ["shared phrase"], "zh_hant": "共有"})
    assert "shared phrase" not in [i["en"] for i in r.queue("footnotes")]
    assert "shared phrase" not in [i["en"] for i in r.queue("outline:2026-12-20-community")]


def test_rejections_are_kept_next_to_the_glossary_edits(packs):
    store, r = review(packs)
    r.reject("doubtful pair", "可疑", "footnotes", today="2026-12-19")
    data = yaml.safe_load((packs / "edits" / "review.yaml").read_text("utf-8"))
    assert data == [{"en": "doubtful pair", "zh": "可疑", "source": "footnotes", "date": "2026-12-19"}]


def test_review_api(packs):
    from fastapi.testclient import TestClient

    from cue.config import Config
    from cue.server import create_app
    cfg = Config(asr="none", translator="mock", packs_dir=str(packs))
    with TestClient(create_app(cfg)) as c:
        assert c.get("/api/review/sources").json()["sources"][0]["left"] == 3
        q = c.get("/api/review/queue", params={"source": "footnotes"}).json()["items"]
        assert q[0]["en"] == "lampstand oil"
        assert c.post("/api/review/reject", json={"en": "lampstand oil", "zh": "燈臺的油",
                                                  "source": "footnotes"}).status_code == 200
        assert c.get("/api/review/sources").json()["sources"][0]["left"] == 2
        assert c.post("/api/review/unreject", json={"en": "lampstand oil", "zh": "燈臺的油"}).status_code == 200
        assert c.get("/api/review/sources").json()["sources"][0]["left"] == 3
        assert c.get("/api/review/queue", params={"source": "nope"}).status_code == 404


def test_this_meetings_terms_can_still_be_reviewed(packs):
    import json
    (packs / "user" / "session.json").write_text(json.dumps({"terms": "communal life = 團體生活"}), "utf-8")
    _, r = review(packs)
    assert "communal life" in [i["en"] for i in r.queue("outline:2026-12-20-community")]


def test_outline_names_cannot_leave_the_outlines_folder(packs):
    (packs / "user" / "terms.txt").write_text("x y = 甲乙\n", "utf-8")
    _, r = review(packs)
    for bad in ("outline:..", "outline:../..", "outline:a\\..\\.."):
        with pytest.raises(KeyError):
            r.queue(bad)
