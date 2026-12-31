"""Synthetic 16 kHz audio and stream-relative Sherpa token times (including priming)."""
import numpy as np
import pytest

from cue.asr.sources import ASREvent, AudioASRSource, SherpaEngine, SR


class Recognizer:
    def __init__(self, results):
        self.results = iter(results)

    def create_stream(self):
        return self

    def accept_waveform(self, rate, pcm):
        pass

    def input_finished(self):
        pass

    def is_ready(self, stream):
        return False

    def get_result(self, stream):
        self.text, self.pieces, self.times = next(self.results, self.current)
        self.current = self.text, self.pieces, self.times
        return self.text

    current = ("", [], [])

    def tokens(self, stream):
        return self.pieces

    def timestamps(self, stream):
        return self.times


def audio(*segments):
    return np.concatenate([np.full(abs(ms) * SR // 1000, 0.1 if ms > 0 else 0, np.float32)
                           for ms in segments])


async def events(chunks, results, **kw):
    engine = SherpaEngine.__new__(SherpaEngine)
    engine.rec = Recognizer(results)
    engine.reset()
    src = AudioASRSource(engine, lambda stop: iter(chunks), **kw)
    return [e async for e in src.events()]


PAIR = ("hello there", ["▁hel", "lo", "▁there"], [0.64, 0.76, 1.44])


@pytest.mark.parametrize("middle, expected", [(-500, (1,)), (500, ())])
async def test_same_update_requires_real_quiet(middle, expected):
    result = await events([audio(300, middle, 300)], [PAIR])
    assert [(e.final, e.pause_before) for e in result] == [(False, expected), (True, expected)]
    assert ASREvent("legacy").pause_before == ()


async def test_cap_rebases_carried_word_and_flush_extends_it():
    first = ("hello", ["▁hello"], [0.64])
    flushed = ("hello there again", ["▁hello", "▁there", "▁again"], [0.64, 1.44, 2.24])
    result = await events([audio(300), audio(-500, 300, -500, 300)],
                          [first, PAIR, flushed], max_utterance_s=1)
    assert result == [ASREvent("hello"), ASREvent("hello there", False, (1,)),
                      ASREvent("hello", True), ASREvent("there", False, (0,)),
                      ASREvent("there again", True, (0, 1))]


@pytest.mark.parametrize("times", [[0.8, 0.7, 1.44], [float("nan"), 0.76, 1.44],
                                   [-1, 0.76, 1.44], [0.64], None])
async def test_unreliable_timing_keeps_text_only(times):
    result = await events([audio(300, -500, 300)], [(PAIR[0], PAIR[1], times)])
    assert result == [ASREvent(PAIR[0]), ASREvent(PAIR[0], True)]


async def test_endpoint_prefix_and_restart_clear_old_alignment():
    more = ("hello there next", ["▁hello", "▁there", "▁next"], [0.64, 1.44, 2.24])
    result = await events([audio(300, -500, 300), audio(-500), audio(300),
                           audio(-500), audio(1100)], [PAIR, PAIR, more, more, PAIR],
                          endpoint_ms=450, restart_s=2)
    assert [e for e in result if e.final] == [ASREvent("hello there", True, (1,)),
                                             ASREvent("next", True, (0,)),
                                             ASREvent("hello there", True)]


@pytest.mark.parametrize("gap, expected", [(380, ()), (400, (1,))])
async def test_gap_threshold_independent_of_chunk_boundaries(gap, expected):
    pcm = audio(300, -gap, 400)
    empty = ("", [], [])
    result = await events(np.split(pcm, [4871, 6833]), [empty, empty, PAIR])
    assert result[-1] == ASREvent(PAIR[0], True, expected)


async def test_one_token_per_word_and_mismatched_tokens():
    pcm = audio(300, -500, 300)
    for pieces, expected in [(["hello", "there"], (1,)), (["hello", "here"], ())]:
        result = await events([pcm], [(PAIR[0], pieces, [0.64, 1.44])])
        assert result[-1] == ASREvent(PAIR[0], True, expected)


async def test_nonfinite_energy_is_not_evidence_of_quiet():
    pcm = audio(300, -500, 300)
    pcm[SR // 2] = np.nan
    result = await events([pcm], [PAIR])
    assert result[-1] == ASREvent(PAIR[0], True)


async def test_optional_timing_failure_preserves_speech(monkeypatch, capsys):
    def broken(self, stream):
        raise IndexError("private timing details")

    monkeypatch.setattr(Recognizer, "timestamps", broken)
    result = await events([audio(300, -500, 300)], [PAIR])
    assert result == [ASREvent(PAIR[0]), ASREvent(PAIR[0], True)]
    assert "private timing details" not in str(capsys.readouterr())
