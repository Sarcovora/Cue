"""Reference hints as seen by the translation backend, without a service or model."""
import asyncio
from types import SimpleNamespace

from cue.asr.sources import ASREvent
from cue.config import Config
from cue.pipeline import Hub, Pipeline


class Capture:
    def __init__(self):
        self.requests = []

    def can_flow(self):
        return True

    async def draft(self, req, shown, ended):
        self.requests.append(req)
        return "譯"

    async def stream(self, req):
        self.requests.append(req)
        yield "譯"


def pipeline(profile, clock=lambda: 1.0):
    ctx = SimpleNamespace(session=SimpleNamespace(block=str), fix_asr=str,
                          hits=lambda text: [], version=0, hans_overrides=list)
    return Pipeline(Config(profile=profile, targets=["zh"]), ctx, Capture(), Hub(), clock=clock)


def test_flow_final_keeps_pauses_for_each_sentence():
    async def run():
        pipe = pipeline("flow")
        pipe.on_asr(ASREvent("John twenty one. Romans 8:2.", final=True, pause_before=(2,)))
        await pipe.drain()
        assert pipe.hub.scripture["ref"] == "Romans 8:2"
        assert [(r.new_text, r.ref_hints) for r in pipe.translator.requests] == [
            ("John twenty one.", ["John 20:1 → 約翰福音二十章一節"]),
            ("Romans 8:2.", ["Romans 8:2 → 羅馬書八章二節"]),
        ]

    asyncio.run(run())


def test_queued_flow_sentences_keep_their_own_context_and_pause_offsets():
    async def run():
        pipe = pipeline("flow")
        pipe.on_asr(ASREvent("Listen. John twenty one. Verse three.", final=True, pause_before=(3,)))
        assert pipe.hub.scripture["ref"] == "John 20:3"
        pipe.on_asr(ASREvent("Romans 8:2.", final=True))
        await pipe.drain()
        assert [r.ref_hints for r in pipe.translator.requests] == [
            [], ["John 20:1 → 約翰福音二十章一節"], ["John 20:3 → 約翰福音二十章三節"],
            ["Romans 8:2 → 羅馬書八章二節"],
        ]

    asyncio.run(run())


async def test_flow_keeps_citation_before_unpunctuated_endpoint():
    for continuation, key, hint in [
        ("Romans 8:2.", "Romans 8:2", "Romans 8:2 → 羅馬書八章二節"),
        ("Then verse three.", "John 20:3", "John 20:3 → 約翰福音二十章三節"),
    ]:
        pipe = pipeline("flow")
        pipe.on_asr(ASREvent("John twenty one", final=True, pause_before=(2,)))
        assert pipe.hub.scripture["ref"] == "John 20:1"
        pipe.on_asr(ASREvent(continuation, final=True))
        await pipe.drain()
        assert pipe.hub.scripture["ref"] == key
        assert pipe.translator.requests[-1].ref_hints == ["John 20:1 → 約翰福音二十章一節", hint]


async def test_flow_preserves_unpunctuated_endpoint_inside_sentence():
    pipe = pipeline("flow")
    pipe.on_asr(ASREvent("Some other words", final=True))
    pipe.on_asr(ASREvent("John twenty one.", final=True, pause_before=(2,)))
    await pipe.drain()
    assert pipe.hub.scripture["ref"] == "John 20:1"
    assert pipe.translator.requests[-1].ref_hints == ["John 20:1 → 約翰福音二十章一節"]


def test_phrase_extension_does_not_supply_its_own_chapter_context():
    async def run():
        now = 1.0
        pipe = pipeline("natural", lambda: now)
        pipe.on_asr(ASREvent("John twenty"))
        now += .7
        pipe.tick()
        await asyncio.sleep(0)
        requests = pipe.translator.requests
        assert [r.new_text for r in requests] == ["John twenty"]
        pipe.on_asr(ASREvent("John twenty one", final=True))
        await pipe.drain()
        assert pipe.hub.scripture["ref"] == "John 21"
        assert [r.new_text for r in requests] == ["John twenty", "one"]
        assert requests[1].ref_hints == ["John 21 → 約翰福音第二十一章"]

    asyncio.run(run())
