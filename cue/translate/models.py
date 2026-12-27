"""The translation models offered in Settings > Display, all run by Ollama.

Gemma 4 comes with speculative drafting (it guesses a few tokens ahead and checks them). On short
phrases most guesses are wrong, so the default is the same model with drafting turned off: nearly
identical translations, never slower in our tests. How much sooner depends on Ollama: about a third
on 0.35, little or nothing on 0.40 (docs/findings-2026-12-26-speed.md). Ollama keeps that as a small named variant that
shares the downloaded weights; Cue makes it when it is missing."""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class Choice:
    id: str
    name: str                  # on the button
    base: str = ""             # made from this model when missing
    parameters: dict = field(default_factory=dict)


DEFAULT, STANDARD = "cue-gemma4-e4b", "gemma4:e4b"
CHOICES = {c.id: c for c in (
    Choice(DEFAULT, "Fast", base=STANDARD, parameters={"draft_num_predict": 0}),
    Choice(STANDARD, "Standard"),
    Choice("gemma4:26b", "Large"),
)}


def weights(model: str) -> str:
    """What Ollama actually loads: a variant and its base are one model in memory."""
    c = CHOICES.get(model)
    return (c.base or c.id) if c else model


def has(installed: set[str], model: str) -> bool:
    return model in installed or f"{model}:latest" in installed
