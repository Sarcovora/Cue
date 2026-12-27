"""Utterances are cut out of one running recognition. Restarting the recognizer at each cut lost about three words
every 30 s of continuous speech (docs/findings-2026-12-27-flow.md)."""
import numpy as np

from cue.asr.sources import SR, AudioASRSource


class Fake:
    """One entry per 0.5 s of audio: the words recognized in it. A restart loses the words not yet reported."""

    def __init__(self, script):
        self.script, self.i, self.text, self.resets = script, 0, "", 0

    def accept(self, pcm):
        self.text = (self.text + self.script[self.i]).strip() if self.i < len(self.script) else self.text
        self.i += 1
        return self.text

    def flush(self):
        return self.text

    def reset(self):
        self.text, self.resets = "", self.resets + 1


async def _run(script, **kw):
    eng = Fake(script)
    chunks = lambda stop: iter([np.zeros(SR // 2, np.float32)] * len(script))
    ev = [e async for e in AudioASRSource(eng, chunks, **kw).events()]
    return eng, ev


async def test_a_pause_ends_an_utterance_without_a_restart():
    eng, ev = await _run([" We open.", "", "", "", " And then", " he came."])
    assert [e.text for e in ev if e.final] == ["We open.", "And then he came."]
    assert [e.text for e in ev if not e.final] == ["We open.", "And then", "And then he came."]
    assert eng.resets == 1                                  # only at the very end


async def test_long_speech_is_cut_between_words():
    eng, ev = await _run([" one two", " three Eph", "esians four", " five"], max_utterance_s=0.5)
    assert " ".join(e.text for e in ev if e.final) == "one two three Ephesians four five"
    assert eng.resets == 1


async def test_the_recognizer_is_only_restarted_in_a_pause():
    eng, ev = await _run([" one", " two", " three", "", "", "", " four"], restart_s=1)
    assert [e.text for e in ev if e.final] == ["one two three", "four"] and eng.resets == 2
