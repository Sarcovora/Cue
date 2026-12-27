"""Shipped terms that the publisher's Chinese notes settle (checked verse by verse, 2026-12-27)."""
import pytest

from bench import runner


@pytest.fixture(scope="module")
def ctx():
    with runner.clean_context(None) as c:
        yield c


@pytest.mark.parametrize("said, zh", [
    ("we have an organic union with Him", "生機的"),
    ("this is glorification", "得榮"),
    ("come to the Lord's table", "主的筵席"),
    ("we exercise our spirit", "操練我們的靈"),
    ("Our spirit will control our mind", "我們的靈"),
    ("in the human spirit", "人的靈"),
    ("the sevenfold intensified Spirit", "七倍加強的靈"),
    ("the seven Spirits", "七靈"),
    ("our natural man", "天然的人"),
    ("the unsearchable riches of Christ", "基督那追測不盡的豐富"),
    ("Revering God stops us", "敬畏神"),
    ("we are finished, terminated", "了結"),
    ("To abide in Christ", "住在"),
    ("a corporate vessel", "團體的"),
    ("has been wrought into us", "作到……裡面"),
    ("being conformed to the death of Christ", "模成"),
    ("He exposes what is natural", "天然的"),
    ("the sweetest meeting", "甜美的"),
    ("doctrines about Christ", "道理"),
    ("what his ministry was", "職事"),
    ("He enlightens us", "光照"),
    ("Proverbs charges us to trust", "囑咐"),
    ("a brother from the hall called", "會所"),
    ("a positive aspect, germination", "新生的起頭"),
    ("Christ Himself as our person", "人位"),
    ("by the bountiful supply of the Spirit", "全備的供應"),
    ("on the negative side", "消極方面"),
    ("a few minutes of fellowship with the Lord", "交通"),
    ("he stopped coming to the meetings", "聚會"),
    ("the wonderful, processed, all-inclusive Spirit", "包羅萬有的靈"),
    ("the marvelous, processed, all-inclusive, life-giving Spirit", "經過過程的"),
])
def test_base_term(ctx, said, zh):
    assert zh in [e.zh_hant for e in ctx.hits(said)]


def test_plain_words_stay_plain(ctx):
    for said in ("a right person is one who works", "I am positive he came", "the bus terminated here"):
        assert not [e.id for e in ctx.hits(said) if e.id in
                    {"our-person", "positive-side", "negative-side"}]
