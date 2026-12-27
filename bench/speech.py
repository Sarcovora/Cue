"""Written words as the recognizer would deliver them: spoken at an even pace, reported in 560 ms
bursts, with an utterance ending after a pause or 30 seconds (cue/asr/sources.py)."""
from __future__ import annotations

from dataclasses import dataclass

from cue.asr.sources import ASREvent
from cue.config import Config

UPDATE_S = 0.56          # one Nemotron chunk
PARAGRAPH_S = 2.0        # a pause long enough to end the utterance
PARTIAL_MIN = 7          # letters: shorter words are recognized in one go
MIN_WPM = 110            # slower than one word per update looks like pauses that are not there


@dataclass
class Word:
    text: str
    pause_after: float = 0.0


@dataclass
class Timeline:
    spoken: list[float]                      # when each word was finished, in seconds
    events: list[tuple[float, ASREvent]]     # when the recognizer reports what


def timeline(words: list[Word], wpm: float = 150) -> Timeline:
    if wpm < MIN_WPM:
        raise ValueError(f"at least {MIN_WPM} words a minute")
    cfg = Config()
    endpoint, longest = cfg.endpoint_ms / 1000, cfg.max_utterance_s
    spoken, t = [], 0.0
    for w in words:
        t += 60 / wpm
        spoken.append(t)
        t += w.pause_after
    events: list[tuple[float, ASREvent]] = []
    start = shown = step = 0                 # first word of the utterance, words reported so far
    began = changed = 0.0
    def text(now: float | None = None) -> str:
        """The words so far; a long word that is half spoken already shows its beginning."""
        out = [w.text for w in words[start:shown]]
        if now is not None and shown < len(words):
            w, begun = words[shown].text, spoken[shown] - 60 / wpm
            if len(w) >= PARTIAL_MIN and now - begun >= 30 / wpm:
                out.append(w[:len(w) // 2])
        return " ".join(out)

    while shown < len(words):
        step += 1
        now = step * UPDATE_S
        if shown > start and now - changed >= endpoint:
            events.append((changed + endpoint, ASREvent(text(), final=True)))
            start = shown
        n = shown
        while n < len(words) and spoken[n] <= now + 1e-9:
            n += 1
        if n > shown:
            if shown == start:
                began = now
            shown, changed = n, now
            events.append((now, ASREvent(text(now))))
        if shown > start and now - began >= longest:
            events.append((now, ASREvent(text(), final=True)))
            start = shown
    if shown > start:
        events.append((changed + endpoint, ASREvent(text(), final=True)))
    return Timeline(spoken, events)
