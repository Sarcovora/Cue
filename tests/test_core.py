import asyncio
import shutil
from pathlib import Path

import pytest

from cue.chinese import to_cn, tw2sp
from cue.config import ROOT, Config
from cue.context.scripture import find_refs, normalize_spelled_numbers
from cue.context.store import ContextStore
from cue.pipeline import Hub, Pipeline
from cue.asr.sources import ReplaySource
from cue.segmenter import Segmenter
from cue.translate.backends import MockTranslator
from cue.translate.prompts import TranslateRequest, standing_prompt, user_message


@pytest.fixture
def packs(tmp_path):
    shutil.copytree(ROOT / "packs" / "base", tmp_path / "base")
    (tmp_path / "user").mkdir()
    return tmp_path


# ---------------- numbers / scripture
def test_to_cn():
    assert [to_cn(n) for n in (1, 10, 16, 20, 23, 100, 105, 110, 119, 150)] == \
        ["一", "十", "十六", "二十", "二十三", "一百", "一百零五", "一百一十", "一百一十九", "一百五十"]


def test_refs_basic():
    r = find_refs("Let's open to Ephesians 3:8 through 11 and then John 3:16.")
    assert [x.key for x in r] == ["Ephesians 3:8-11", "John 3:16"]
    assert r[0].zh() == "以弗所書三章八至十一節"
    assert r[0].zh(hans=True) == "以弗所书三章八至十一节"


def test_refs_spoken_and_ordinals():
    assert normalize_spelled_numbers("Romans chapter eight verse two") == "Romans chapter 8 verse 2"
    keys = [x.key for x in find_refs("turn to Romans chapter eight verse two, and First Corinthians 15:45")]
    assert keys == ["Romans 8:2", "1 Corinthians 15:45"]
    assert find_refs("Psalm 119:105")[0].zh() == "詩篇一百一十九篇一百零五節"


def test_refs_no_false_positives():
    assert find_refs("Mark 5 minutes later, John 3 people came") == []
    assert [x.key for x in find_refs("look at Mark chapter 5")] == ["Mark 5"]


# ---------------- context store
def test_store_hits_and_overrides(packs):
    ctx = ContextStore(packs)
    ids = [e.id for e in ctx.hits("We pray-read about God's economy in the church life with the saints")]
    assert ids[:4] == ["pray-read", "economy-of-god", "church-life", "saints"]
    assert "church" not in ids   # longest match wins ("the church life" over "church")
    # case-sensitive entries
    assert "the-word" in [e.id for e in ctx.hits("In the beginning was the Word")]
    assert "the-word" not in [e.id for e in ctx.hits("read the word carefully")]
    # book entries
    assert ctx.hits("the book of Ephesians")[0].zh_hant == "以弗所書"
    assert ctx.hits("the Gospel of John")[0].zh_hant == "約翰福音"

    # user edits override, add and disable, and persist
    ctx.upsert({"id": "pray-read", "en": ["pray-read"], "zh_hant": "禱讀(測試)"})
    ctx.upsert({"en": ["sister church"], "zh_hant": "姊妹召會", "category": "church"})
    ctx.delete("vision")
    ctx2 = ContextStore(packs)
    assert ctx2.entries["pray-read"].zh_hant == "禱讀(測試)"
    assert "sister-church" in ctx2.entries
    assert "vision" not in ctx2.entries
    assert ctx2.delete("pray-read") == "reverted to base"
    assert ContextStore(packs).entries["pray-read"].zh_hant == "禱讀"


def test_session_terms(packs):
    ctx = ContextStore(packs)
    ctx.set_session({"title": "Riches", "terms": "the church in Austin = 奧斯汀召會 | la iglesia en Austin"})
    e = ctx.hits("greetings from the church in Austin")[0]
    assert e.zh_hant == "奧斯汀召會" and e.es == "la iglesia en Austin"
    assert "Message title: Riches" in ctx.session.block()


def test_prompts(packs):
    ctx = ContextStore(packs)
    sp = standing_prompt("zh", ctx)
    assert "召會" in sp and "神的經綸" in sp and "Taiwan" in sp
    msg = user_message(TranslateRequest("zh", "we were regenerated", recent=[("Amen", "阿們")],
                                        hits=ctx.hits("we were regenerated"),
                                        ref_hints=["John 3:16 → 約翰福音三章十六節"]))
    assert "<new_text>\nwe were regenerated\n</new_text>" in msg
    assert "重生" in msg and "EN: Amen" in msg and "reference_hints" in msg


def test_hans_conversion():
    assert tw2sp("召會生活") == "召会生活"
    assert tw2sp("神的經綸") == "神的经纶"


# ---------------- segmenter
def feed_words(seg, text, t0=0.0, dt=0.56, per=2):
    words, out, t = text.split(), [], t0
    for i in range(per, len(words) + per, per):
        out += seg.feed(" ".join(words[:i]), t)
        t += dt
    return out, t


def test_segmenter_balanced():
    seg = Segmenter("balanced")
    out, t = feed_words(seg, "Good morning, saints. Let us open to Ephesians three and read it together slowly")
    assert out[0] == "Good morning, saints."
    assert all(not f.split()[-1].lower() in ("to", "the", "and") for f in out)
    rest = seg.tick(t + 1.0)
    assert " ".join(out + rest).split() == \
        "Good morning, saints. Let us open to Ephesians three and read it together slowly".split()


def test_segmenter_fast_is_smaller():
    text = "the economy of God is to dispense Himself into us so that we may become His expression"
    sizes = {}
    for p in ("fast", "balanced", "accurate"):
        seg = Segmenter(p)
        out, t = feed_words(seg, text)
        out += seg.finish()
        sizes[p] = max(len(f.split()) for f in out)
        assert " ".join(out).split() == text.split()
    assert sizes["fast"] <= sizes["balanced"] <= sizes["accurate"]


def _natural(text):
    seg = Segmenter("natural")
    out, _ = feed_words(seg, text)
    out += seg.finish()
    assert " ".join(out).split() == text.split()       # nothing lost, nothing repeated
    return out


def test_segmenter_natural_cuts_at_breaks_in_the_sentence():
    assert _natural("If you take a coal out of the fire and put it by itself, it doesn't take long "
                    "before it goes out.") == [
        "If you take a coal out of the fire", "and put it by itself,", "it doesn't take long",
        "before it goes out."]
    assert _natural("The reason many of us get discouraged is that we are still trying to live the "
                    "Christian life by ourselves.")[:2] == [
        "The reason many of us get discouraged", "is that we are still trying"]
    # "that" after a preposition points at something: no break there
    assert _natural("he also saved us out of that old community.") == [
        "he also saved us out of that old community."]


def test_segmenter_natural_never_waits_past_ten_words():
    long = "brothers love the Lord Jesus every single day of their whole human life here on earth today"
    assert max(len(f.split()) for f in _natural(long)) <= 10
    assert max(len(f.split()) for f in _natural("it is to be of the and in to it " * 4)) <= 11
    assert min(len(f.split()) for f in _natural("it is to be of the and in to it " * 4)[:-1]) >= 4


def test_segmenter_holds_growing_last_word():
    seg = Segmenter("fast")
    assert seg.feed("we read Ephes", 0) == []          # only 2 stable words
    assert seg.feed("we read Ephesians three", 0.5) == ["we read Ephesians"]


# ---------------- pipeline end to end (mock translator, sped-up replay)
async def test_pipeline_end_to_end(packs):
    cfg = Config(targets=["zh", "es"], profile="balanced")
    ctx = ContextStore(packs)
    hub = Hub()
    q = hub.subscribe(maxsize=0)
    pipe = Pipeline(cfg, ctx, MockTranslator(cfg, ctx, first_ms=5, char_ms=0), hub)
    text = (ROOT / "samples" / "sermon_en.txt").read_text(encoding="utf-8")
    await pipe.run(ReplaySource(text, speed=40).events())
    await pipe.drain()
    evs = []
    while not q.empty():
        evs.append(q.get_nowait())
    segs = [e for e in evs if e["type"] == "segment"]
    done = [e for e in evs if e["type"] == "delta" and e["done"]]
    assert len(done) == 2 * len(segs) and len(segs) > 10
    # every word of the source reached the translator exactly once, in order
    assert " ".join(s["src"] for s in segs).split() == text.split()
    zh = " ".join(e["text"] for e in done if e["target"] == "zh")
    hans = " ".join(e["hans"] for e in done if e["target"] == "zh")
    assert "神的經綸" in zh and "神的经纶" in hans and "禱讀" in zh
    refs = {e["ref"] for e in evs if e["type"] == "scripture"}
    assert {"Ephesians 3:8-11", "Romans 8:2"} <= refs
    snap = hub.snapshot()
    assert snap["segments"][-1]["out"]["zh"]["done"]
    assert pipe.summary()["n"] == 2 * len(segs)


def test_hyphen_insensitive_and_asr_fixes(packs):
    ctx = ContextStore(packs)
    assert ctx.hits("the life giving Spirit")[0].id == "life-giving-spirit"
    assert ctx.hits("we pray read daily")[0].id == "pray-read"
    assert ctx.fix_asr("That is why we pray, read the Word") == "That is why we pray-read the Word"
    ctx.set_user_asr_fixes("brotherly often = Brother Lee often\n")
    assert ctx.fix_asr("Brotherly often said") == "Brother Lee often said"
    assert ctx.fix_asr("brotherly love") == "brotherly love"


def test_scripture_during_websocket_greeting_arrives_once_in_order(packs, monkeypatch):
    from fastapi import WebSocket
    from fastapi.testclient import TestClient
    from cue.server import create_app

    app = create_app(Config(asr="none", translator="mock", packs_dir=str(packs)))
    hub = app.state.core.hub
    hub.publish({"type": "segment", "id": 1, "src": "Read"})
    send = WebSocket.send_json

    async def send_during_greeting(socket, event):
        if event["type"] == "hello":
            for ref in ("Romans 10:8", "John 3:16"):
                hub.publish({"type": "scripture", "ref": ref})
            for text in ("first", "second"):
                hub.publish(dict(type="delta", id=1, src="Read more", target="zh", text=text))
        await send(socket, event)

    monkeypatch.setattr(WebSocket, "send_json", send_during_greeting)
    with TestClient(app) as client, client.websocket_connect("/ws") as ws:
        assert ws.receive_json()["type"] == "hello"
        snapshot = ws.receive_json()
        assert snapshot["type"] == "snapshot" and snapshot["scripture"] is None
        assert snapshot["segments"] == [{"id": 1, "src": "Read", "out": {}}]
        assert [ws.receive_json()["ref"] for _ in range(2)] == ["Romans 10:8", "John 3:16"]
        assert [ws.receive_json()["text"] for _ in range(2)] == ["first", "second"]


async def test_websocket_disconnect_during_failed_send(packs):
    import asyncio
    import gc
    from fastapi import WebSocketDisconnect
    from cue.server import create_app

    app = create_app(Config(asr="none", translator="mock", packs_dir=str(packs)))
    hub = app.state.core.hub
    endpoint = next(r.endpoint for r in app.routes if r.path == "/ws")
    sending = asyncio.Event()
    disconnected = asyncio.Event()

    class Socket:
        query_params = headers = {}

        async def accept(self): pass

        async def receive_text(self):
            await sending.wait()
            disconnected.set()
            raise WebSocketDisconnect()

        async def send_json(self, event):
            if event["type"] == "hello":
                hub.publish({"type": "scripture", "ref": "John 3:16"})
            if event["type"] == "scripture":
                sending.set()
                await disconnected.wait()
                raise RuntimeError("closed")

    loop = asyncio.get_running_loop()
    previous = loop.get_exception_handler()
    errors = []
    loop.set_exception_handler(lambda _, context: errors.append(context["message"]))
    try:
        await asyncio.wait_for(endpoint(Socket()), 2)
        await asyncio.sleep(0)
        gc.collect()
        assert disconnected.is_set() and not hub.clients
        assert not errors
    finally:
        loop.set_exception_handler(previous)


def test_server_api_and_websocket(packs, monkeypatch):
    from fastapi.testclient import TestClient
    from cue.server import create_app
    cfg = Config(asr="none", translator="mock", packs_dir=str(packs))
    app = create_app(cfg)
    with TestClient(app) as c:
        assert c.get("/").status_code == 200 and c.get("/context").status_code == 200
        assert c.get("/api/state").json()["translator"] == "mock"
        r = c.post("/api/context/glossary", json={"en": ["spirit of glory"], "zh_hant": "榮耀的靈"})
        assert r.status_code == 200
        assert any(e["id"] == "spirit-of-glory" for e in c.get("/api/context/glossary").json()["entries"])
        assert c.post("/api/context/glossary", json={"en": ["x"]}).status_code == 400
        assert c.put("/api/context/session", json={"title": "T"}).json()["title"] == "T"
        assert c.post("/api/profile", json={"profile": "fast"}).json()["profile"] == "fast"
        assert "召會" in c.get("/api/context/prompt?target=zh").json()["prompt"]
        with c.websocket_connect("/ws") as ws:
            assert ws.receive_json()["type"] == "hello"
            assert ws.receive_json()["type"] == "snapshot"
            from cue.asr.sources import ASREvent
            core = app.state.core

            async def push():  # must run on the server's event loop
                core.pipeline.on_asr(ASREvent("Good morning, saints.", final=True))

            c.portal.call(push)
            seen = set()
            for _ in range(60):
                ev = ws.receive_json()
                seen.add(ev["type"])
                if ev["type"] == "delta" and ev["done"]:
                    assert ev["text"].endswith("聖徒.") and "hans" in ev
                    break
            assert {"segment", "delta"} <= seen


def test_admin_token_required(packs):
    from fastapi.testclient import TestClient
    from cue.server import create_app
    cfg = Config(asr="none", translator="mock", packs_dir=str(packs), admin_token="s3cret")
    with TestClient(create_app(cfg)) as c:
        body = {"en": ["a b"], "zh_hant": "甲乙"}
        assert c.post("/api/context/glossary", json=body).status_code == 403
        assert c.post("/api/context/glossary", json=body, headers={"X-Admin-Token": "s3cret"}).status_code == 200


# ---------------- Hy-MT2 prompt format (openai_prompt = "hymt")
def _hymt_req(packs, **kw):
    from cue.translate.prompts import TranslateRequest
    ctx = ContextStore(packs)
    req = TranslateRequest(target="zh", new_text="The church is the Body of Christ.",
                           hits=ctx.hits("The church is the Body of Christ."), **kw)
    return ctx, req


def test_hymt_message_uses_official_template(packs):
    from cue.translate.prompts import hymt_message
    ctx, req = _hymt_req(packs)
    msg = hymt_message(req, ctx)
    # official Default instruction, target named the way the model card names it
    assert "将以下文本翻译为繁体中文，注意只需要输出翻译后的结果，不要额外解释：" in msg
    assert msg.rstrip().endswith("The church is the Body of Christ.")
    # official Terminology block: "参考下面的翻译：" then "<en> 翻译成 <zh>" lines
    assert msg.startswith("参考下面的翻译：\n")
    hit = next(e for e in req.hits if e.zh_hant)
    assert f"{hit.en[0]} 翻译成 {hit.zh_hant}" in msg
    # no Claude-style XML tags leak into this format
    assert "<new_text>" not in msg and "<recent>" not in msg


def test_hymt_message_background_and_hints(packs):
    from cue.translate.prompts import hymt_message
    ctx, req = _hymt_req(packs, recent=[("Brothers and sisters,", "弟兄姊妹們，")],
                         ref_hints=["Romans 8:2 → 羅馬書八章二節"],
                         session_block="Message title: The Divine Economy")
    msg = hymt_message(req, ctx)
    assert "【背景信息】" in msg and "弟兄姊妹們，" in msg and "The Divine Economy" in msg
    assert "Romans 8:2 翻译成 羅馬書八章二節" in msg
    # background template wording, and the source text comes last under its own header
    assert "请结合背景信息将以下文本翻译为繁体中文" in msg
    assert msg.index("【待翻译文本】") > msg.index("【背景信息】")


def test_hymt_always_terms_come_first_for_prefix_caching(packs):
    """Always-on terms are a stable prefix, so Ollama can reuse its KV cache across fragments."""
    from cue.translate.prompts import TranslateRequest, hymt_message
    ctx = ContextStore(packs)
    a = hymt_message(TranslateRequest(target="zh", new_text="Amen."), ctx)
    b = hymt_message(TranslateRequest(target="zh", new_text="Hallelujah!", recent=[("x", "y")]), ctx)
    always = [e for e in ctx.entries.values() if e.always and e.zh_hant]
    assert always, "base pack should have always-on terms"
    first_line = f"{always[0].en[0]} 翻译成 {always[0].zh_hant}"
    assert first_line in a and a.split(first_line)[0] == b.split(first_line)[0]


def test_openai_payload_hymt_has_no_system_prompt(packs):
    from cue.translate.backends import OpenAICompatTranslator
    cfg = Config(translator="openai", openai_prompt="hymt", openai_model="hy-mt2")
    ctx, req = _hymt_req(packs)
    p = OpenAICompatTranslator(cfg, ctx)._payload(req)
    assert [m["role"] for m in p["messages"]] == ["user"]
    assert p["messages"][0]["content"].startswith("参考下面的翻译：")


def test_openai_payload_chat_unchanged(packs):
    from cue.translate.backends import OpenAICompatTranslator
    cfg = Config(translator="openai")
    ctx, req = _hymt_req(packs)
    p = OpenAICompatTranslator(cfg, ctx)._payload(req)
    assert [m["role"] for m in p["messages"]] == ["system", "user"]
    assert "<new_text>" in p["messages"][1]["content"]


def test_hymt_always_term_heard_in_fragment_lists_spoken_variant(packs):
    """Regression: "God's economy" came out as 神の經綸 because only the always-entry's first
    English form ("the economy of God") was in the prompt."""
    from cue.translate.prompts import TranslateRequest, hymt_message
    ctx = ContextStore(packs)
    f = "This is God's economy, and it is altogether a matter of life"
    msg = hymt_message(TranslateRequest(target="zh", new_text=f, hits=ctx.hits(f)), ctx)
    assert "God's economy 翻译成 神的經綸" in msg


# ---------------- local model preload / keep loaded
class _Resp:
    def __init__(self, code=200):
        self.status_code = code

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(self.status_code)


async def test_openai_warmup_allows_slow_model_load(packs, monkeypatch):
    """A big local model can take ~20 s to load on first use; warmup must not time out at 12 s."""
    from cue.translate.backends import OpenAICompatTranslator
    cfg = Config(translator="openai", targets=["zh"])
    tr = OpenAICompatTranslator(cfg, ContextStore(packs))
    seen = []

    async def post(url, **kw):
        seen.append((url, kw.get("timeout")))
        return _Resp()

    monkeypatch.setattr(tr.client, "post", post)
    await tr.warmup()
    assert seen and all(t >= cfg.load_timeout_s > cfg.request_timeout_s for _, t in seen)


@pytest.mark.parametrize("platform, address", [
    ("darwin", "http://localhost:11434/api/generate"),
    ("win32", "http://127.0.0.1:11434/api/generate"),      # localhost is slow there: see local_url
])
async def test_ollama_keepalive_ping(packs, monkeypatch, platform, address):
    """Ollama unloads idle models after 5 min; the server pings the native API to keep it loaded."""
    from cue.translate.backends import OpenAICompatTranslator
    monkeypatch.setattr("cue.translate.backends.sys.platform", platform)
    cfg = Config(translator="openai", openai_base_url="http://localhost:11434/v1", openai_model="m")
    tr = OpenAICompatTranslator(cfg, ContextStore(packs))
    seen = []

    async def post(url, **kw):
        seen.append((url, kw.get("json")))
        return _Resp(404 if "other" in url else 200)

    monkeypatch.setattr(tr.client, "post", post)
    assert await tr.ping_keep_loaded() is True
    url, body = seen[0]
    assert url == address
    assert body["model"] == "m" and body["keep_alive"] == cfg.keep_loaded
    # a non-Ollama server (no /api/generate) just reports False, and the loop stops
    tr.cfg.openai_base_url = "http://other:1234/v1"
    assert await tr.ping_keep_loaded() is False


# ---------------- scripture references said in any order
from cue.context.scripture import scan_refs


def _keys(text, ctx=None):
    return [r.key for r in scan_refs(text, ctx)[0]]


@pytest.mark.parametrize("said, key", [
    # book, chapter, verse in the usual order, with speech-style punctuation and numbers
    ("John 3:16", "John 3:16"),
    ("John, chapter 3, verse 16", "John 3:16"),
    ("John chapter three, verse sixteen", "John 3:16"),
    ("John three sixteen", "John 3:16"),
    ("Romans 8 28", "Romans 8:28"),
    ("Psalm one hundred and nineteen, verse one hundred and five", "Psalms 119:105"),
    # chapter first
    ("chapter 3 of John, verse 16", "John 3:16"),
    ("chapter eight of Romans", "Romans 8"),
    ("chapter 3 in the book of John verse 16", "John 3:16"),
    ("the third chapter of John, the sixteenth verse", "John 3:16"),
    ("the third chapter of John, verse sixteen", "John 3:16"),
    # verse first
    ("verse 16 of John 3", "John 3:16"),
    ("verse sixteen of John chapter three", "John 3:16"),
    ("verse 16 in chapter 3 of John", "John 3:16"),
    ("verses 16 and 17 of John 3", "John 3:16-17"),
    # "so-and-so says": the book named, a few words, then the chapter
    ("John says in chapter 3, verse 16", "John 3:16"),
    ("In Romans, Paul tells us in chapter 8 verse 2", "Romans 8:2"),
    ("Paul says in Romans 8:2", "Romans 8:2"),
    # Psalms are usually cited with no "chapter"
    ("Psalm 23", "Psalms 23"),
    ("First Corinthians fifteen forty-five", "1 Corinthians 15:45"),
])
def test_refs_any_order(said, key):
    assert _keys(said) == [key]


def test_refs_spoken_filler_requires_chapter_and_verse():
    assert _keys("Romans like ten eight or something") == ["Romans 10:8"]
    assert _keys("John, like, 3:16-17") == ["John 3:16-17"]
    assert _keys("Luke um four verse two") == ["Luke 4:2"]
    prefix = "We read Romans like ten "
    assert [r.key for r in scan_refs(prefix + "eight", new_from=len(prefix))[0]] == ["Romans 10:8"]
    for words in ("Romans like ten", "Mark like five minutes", "John like 3 16 people",
                  "Romans like 10:08 pm", "Romans like seventeen eight", "John likes three sixteen"):
        assert _keys(words) == [], words


def test_refs_any_order_no_false_positives():
    assert _keys("Mark 5 minutes later, John 3 people came") == []
    assert _keys("his job in chapter 3 of the story") == []          # lower-case "job" is not Job
    assert _keys("the one who first loved us, verse after verse") == []
    assert _keys("in verse 18 he says") == []                         # no book known yet


def test_refs_follow_up_uses_current_passage():
    refs, ctx = scan_refs("Turn to John 3:16.")
    assert ctx.key == "John 3:16"
    assert _keys("And look at verse 18.", ctx) == ["John 3:18"]
    assert _keys("Then in chapter 4, verse 14", ctx) == ["John 4:14"]
    assert _keys("verses 17 and 18 say", ctx) == ["John 3:17-18"]
    # a new explicit book replaces the context for what follows in the same breath
    assert _keys("Romans 8:2, and then verse 6", ctx) == ["Romans 8:2", "Romans 8:6"]
    # "and verse 28" right after a reference is a new verse, not a range 2-28
    assert _keys("Romans 8:2 and verse 28") == ["Romans 8:2", "Romans 8:28"]


def test_ref_link_to_recoveryversion_site():
    r = scan_refs("John 3:16")[0][0]
    assert r.url == "https://www.recoveryversion.com.tw/verse/43/3?verse=16"
    assert scan_refs("Revelation chapter 22")[0][0].url == \
        "https://www.recoveryversion.com.tw/verse/66/22"
    assert scan_refs("Genesis 1:1")[0][0].url.startswith(
        "https://www.recoveryversion.com.tw/verse/1/1")


async def test_pipeline_scripture_event_has_link_and_follows_context(packs):
    from cue.translate.backends import MockTranslator

    cfg = Config(targets=["zh"])
    ctx = ContextStore(packs)
    hub = Hub()
    pipe = Pipeline(cfg, ctx, MockTranslator(cfg, ctx, 0, 0), hub)
    q = hub.subscribe()
    pipe._commit("Let's read John 3:16.")
    pipe._commit("Now look at verse 18.")
    await pipe.drain()
    evs = []
    while not q.empty():
        evs.append(q.get_nowait())
    sc = [e for e in evs if e["type"] == "scripture"]
    assert [e["ref"] for e in sc] == ["John 3:16", "John 3:18"]
    assert sc[1]["url"] == "https://www.recoveryversion.com.tw/verse/43/3?verse=18"


# ---------------- sidebar preloading
def test_chapter_counts_cover_the_bible():
    from cue.context.books import BOOKS, CHAPTERS
    assert len(CHAPTERS) == len(BOOKS) == 66
    assert sum(CHAPTERS.values()) == 1189
    assert CHAPTERS["Psalms"] == 150 and CHAPTERS["Obadiah"] == 1 and CHAPTERS["John"] == 21


def test_refs_reject_chapters_that_do_not_exist():
    assert _keys("John 22:1") == []
    assert _keys("Jude 2:1") == []
    assert _keys("Psalm 151") == []
    assert _keys("Revelation 22:21") == ["Revelation 22:21"]


def test_preload_chapters_from_unfinished_speech():
    from cue.context.scripture import preload_chapters
    # the verse has not been said yet: load the chapter now
    assert [r.key for r in preload_chapters("turn with me to Romans 8")] == ["Romans 8"]
    assert [r.key for r in preload_chapters("chapter 3 of John")] == ["John 3"]
    assert [r.key for r in preload_chapters("John 3:16")] == ["John 3"]
    assert preload_chapters("we had a good time") == []
    assert preload_chapters("John 30") == []           # no such chapter


def test_ref_neighbours():
    r = scan_refs("Romans 8:2")[0][0]
    assert [n.key for n in r.neighbours()] == ["Romans 7", "Romans 9"]
    assert [n.key for n in scan_refs("Genesis 1:1")[0][0].neighbours()] == ["Genesis 2"]
    assert scan_refs("Obadiah 1:1")[0][0].neighbours() == []
    assert r.chapter_url == "https://www.recoveryversion.com.tw/verse/45/8"


async def test_pipeline_preload_hints_and_scripture_neighbours(packs):
    from cue.asr.sources import ASREvent
    from cue.translate.backends import MockTranslator

    cfg = Config(targets=["zh"])
    ctx = ContextStore(packs)
    hub = Hub()
    pipe = Pipeline(cfg, ctx, MockTranslator(cfg, ctx, 0, 0), hub)
    q = hub.subscribe()
    pipe.on_asr(ASREvent(text="turn with me to Romans 8", final=False))
    pipe.on_asr(ASREvent(text="turn with me to Romans 8 verse 2.", final=True))
    await pipe.drain()
    evs = []
    while not q.empty():
        evs.append(q.get_nowait())
    pre = [e for e in evs if e["type"] == "scripture_preload"]
    assert pre and pre[0]["urls"] == ["https://www.recoveryversion.com.tw/verse/45/8"]
    first_preload = evs.index(pre[0])
    sc = [e for e in evs if e["type"] == "scripture"]
    assert evs.index(sc[0]) > first_preload          # the hint came before the reference
    assert sc[0]["near"] == ["https://www.recoveryversion.com.tw/verse/45/7",
                             "https://www.recoveryversion.com.tw/verse/45/9"]
    # the same chapter is not hinted twice in a row
    assert len([u for e in pre for u in e["urls"]]) == 1


async def test_pipeline_does_not_reread_old_fragments_with_new_context(packs):
    """Regression: 'Romans chapter | eight verse two.' was right, but two fragments later the
    window started at 'eight verse two.' and re-read it as Ephesians 3:2."""
    from cue.translate.backends import MockTranslator

    cfg = Config(targets=["zh"])
    ctx = ContextStore(packs)
    hub = Hub()
    pipe = Pipeline(cfg, ctx, MockTranslator(cfg, ctx, 0, 0), hub)
    q = hub.subscribe()
    for frag in ["Let's open to Ephesians 3:8 through 11.", "Paul says that grace was given",
                 "Turn with me to Romans chapter", "eight verse two.", "The law of the Spirit",
                 "of life has freed us.", "Amen!", "We are being transformed,"]:
        pipe._commit(frag)
    await pipe.drain()
    refs = []
    while not q.empty():
        ev = q.get_nowait()
        if ev["type"] == "scripture":
            refs.append(ev["ref"])
    assert refs == ["Ephesians 3:8-11", "Romans 8:2"]
    assert pipe.open_ref.key == "Romans 8:2"


def test_scan_refs_new_from_only_reports_refs_ending_in_new_text():
    old = "Turn with me to Romans chapter "
    refs, ctx = scan_refs(old + "eight verse two.", None, new_from=len(old))
    assert [r.key for r in refs] == ["Romans 8:2"]       # spans the boundary: reported
    old2 = "eight verse two. The law of the Spirit "
    refs, ctx = scan_refs(old2 + "Amen!", scan_refs("Ephesians 3:8")[0][0], new_from=len(old2))
    assert refs == []                                    # "verse two" is old text: not re-read


# ---------------- bare chapter and verse after a passage is open ("also in 1 26")
@pytest.mark.parametrize("said, key", [
    ("also in 1 26", "Genesis 1:26"),
    ("also in one twenty six", "Genesis 1:26"),
    ("look at 1:26", "Genesis 1:26"),
    ("and then in 2 7, the Lord God formed man", "Genesis 2:7"),
    ("see 1:26 through 28", "Genesis 1:26-28"),
])
def test_bare_chapter_verse_follows_the_open_book(said, key):
    ctx = scan_refs("gen 1:1")[0][0]
    assert _keys(said, ctx) == [key]


@pytest.mark.parametrize("said", [
    "we met at 1:30 pm",          # a time
    "at 7:30 in the morning",
    "in 2 weeks",                  # one number only
    "in 51 3",                     # Genesis has 50 chapters
    "he was 1 of 12",
])
def test_bare_numbers_that_are_not_references(said):
    ctx = scan_refs("gen 1:1")[0][0]
    assert _keys(said, ctx) == []


def test_bare_chapter_verse_needs_an_open_book():
    assert _keys("also in 1 26") == []
    assert _keys("look at 1:26") == []


# ---------------- a whole chapter: "in John fifteen"
@pytest.mark.parametrize("said, key", [
    ("The vine and the branches in John fifteen", "John 15"),
    ("let's read Romans 8.", "Romans 8"),
    ("this is from Ephesians 3, where Paul", "Ephesians 3"),
    ("turn to John 15", "John 15"),
])
def test_whole_chapter_citations(said, key):
    assert _keys(said) == [key]


@pytest.mark.parametrize("said", [
    "Mark 5 minutes later, John 3 people came",
    "I talked to John 2 days ago",
    "in John 15 years ago he said",
    "John 3 and Peter went up",
    "We meet in Mark 2 nights a week",
    "Talk to Daniel 1 more time",
    "I sent it to John 4 other saints",
])
def test_names_with_numbers_are_not_chapters(said):
    assert _keys(said) == []


async def test_whole_chapter_split_across_phrases(packs):
    """The case from a live test: 'The vine on the branches in John' | 'Fifteen'."""
    from cue.translate.backends import MockTranslator
    cfg = Config(targets=["zh"])
    ctx = ContextStore(packs)
    hub = Hub()
    pipe = Pipeline(cfg, ctx, MockTranslator(cfg, ctx, 0, 0), hub)
    q = hub.subscribe()
    pipe._commit("The vine on the branches in John")
    pipe._commit("Fifteen")
    await pipe.drain()
    refs = []
    while not q.empty():
        ev = q.get_nowait()
        if ev["type"] == "scripture":
            refs.append(ev["ref"])
    assert refs == ["John 15"]


def test_speech_without_a_number_skips_the_reference_patterns(monkeypatch):
    """Every pattern needs a number, and most updates have none: this runs on each of them."""
    from cue.context import scripture

    class Never:
        def finditer(self, text):
            raise AssertionError("pattern run on text without a number")

    ctx = scan_refs("Romans 8:2")[0][0]
    monkeypatch.setattr(scripture, "_EXPLICIT", [Never()])
    monkeypatch.setattr(scripture, "_FOLLOW", [Never()])
    monkeypatch.setattr(scripture, "_CHAPTER_HINT", Never())
    assert scan_refs("John says that the Lord loves us", ctx) == ([], ctx)
    assert scripture.preload_chapters("John says that the Lord loves us", ctx) == []
