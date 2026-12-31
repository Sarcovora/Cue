"""The "flow" pace: one line per sentence that grows while the speaker talks and never changes.

A phrase translated on its own cannot be put right when the rest of the sentence arrives, and Chinese often
needs another order than English. So here the whole sentence so far is translated again at every update from the
recognizer, always starting with the Chinese already shown (the model continues it), and more is
shown only where three updates in a row agree (two in "flow-fast": sooner, a little less accurate). In the literature: re-translation with a forced prefix and a
LocalAgreement policy. Measurements: docs/findings-2026-12-27-flow.md."""
from __future__ import annotations

import re
from collections import deque

from .context.store import ContextStore
from .segmenter import is_clause_end, is_sentence_end
from .translate.prompts import TranslateRequest, glossary_lines, standing_prompt

MIN_WORDS = 3              # nothing to translate before this many words
SOFT_LIMIT, HARD_LIMIT = 30, 60    # words in a sentence before it is split at the next comma, or anywhere
_ENDS = "。！？…」』.!?"
_BREAKS = "，、；： ,;:"

_RULES = """Rules:
1. The speech arrives while the speaker is still talking. You get the sentence so far and translate it from its beginning. When it is marked unfinished, translate only what has been said: do not guess the rest, and do not close the sentence.
2. Output only the translation. No quotation marks around it, no notes, labels, romanization or explanations.
3. Write complete, natural spoken {lang}. Put time, place and manner where that language puts them; do not add them at the end as an afterthought.
4. Drop filler and false starts ("um", "uh", repeated words) but keep the meaning, emphasis and tone.
5. Scripture references: when <reference_hints> are given, use those exact forms. When the speaker quotes a verse, translate what they actually said; do not substitute a remembered wording.
"""


# ---------------------------------------------------------------- the request
def flow_system(target: str, ctx: ContextStore) -> str:
    """Cue's standing prompt with the rules for whole sentences instead of fragments."""
    text = standing_prompt(target, ctx)
    start, end = text.index("Rules:\n"), text.index("\n6. ") + 1
    return text[:start] + _RULES.format(lang="Chinese" if target == "zh" else "Spanish") + text[end:]


def flow_message(req: TranslateRequest, finished: bool) -> str:
    label = "ZH" if req.target == "zh" else "ES"
    parts = []
    if req.session_block:
        parts.append(f"<session_context>\n{req.session_block}\n</session_context>")
    if req.recent:
        parts.append("<previous>\n" + "\n".join(f"EN: {s}\n{label}: {o}" for s, o in req.recent) + "\n</previous>")
    if glossary := glossary_lines(req):
        parts.append("<glossary_hits>\n" + "\n".join(glossary) + "\n</glossary_hits>")
    if req.ref_hints:
        parts.append("<reference_hints>\n" + "\n".join(req.ref_hints) + "\n</reference_hints>")
    parts.append(f"<sentence{'' if finished else ' unfinished'}>\n{req.new_text}\n</sentence>")
    return "\n".join(parts)


def raw_prompt(model: str, system: str, user: str, shown: str) -> str:
    """Gemma 4's chat format, left open after the Chinese already shown so that the model goes on from there.
    (Ollama's chat endpoint sometimes starts the answer again instead.) The 26B model expects an empty
    thinking block first."""
    think = "<|channel>thought\n<channel|>" if "26b" in model or "31b" in model else ""
    return f"<|turn>system\n{system}<turn|>\n<|turn>user\n{user}<turn|>\n<|turn>model\n{think}{shown}"


# ---------------------------------------------------------------- what may be shown
def _common(a: str, b: str) -> str:
    n = 0
    while n < min(len(a), len(b)) and a[n] == b[n]:
        n += 1
    return a[:n]


class Agreement:
    def __init__(self, agree: int = 3):
        self.shown = ""
        self._before: deque[str] = deque(maxlen=agree - 1)

    def update(self, full: str, ended: bool, pause: bool) -> str:
        """`full` is the newest translation of the sentence, starting with what is shown. Ended: the sentence is
        complete, so all of it is shown. Pause: the speaker stopped in the middle, so everything said is."""
        if ended:
            self.shown = full.rstrip()
            return self.shown
        if m := re.search(r"\.\.|…|⋯", full[len(self.shown):]):       # the model marking the gap
            full = full[:len(self.shown) + m.start()]
        if pause:
            new = full.rstrip(_ENDS + _BREAKS)
        elif len(self._before) < self._before.maxlen:
            new = ""
        else:
            new = full
            for old in self._before:
                new = _common(new, old)
            new = self._whole_words(new, full).rstrip(_ENDS)
        self._before.append(full)
        if len(new) > len(self.shown):
            self.shown = new
        return self.shown

    @staticmethod
    def _whole_words(new: str, full: str) -> str:
        """Never part of a number or of a Latin word: "iPhone" / "iPad" do not agree on "iP"."""
        if full[len(new):len(new) + 1].isascii() and full[len(new):len(new) + 1].isalnum():
            return re.sub(r"[A-Za-z0-9]+$", "", new)
        return new


# ---------------------------------------------------------------- which words belong to the sentence
class FlowWords:
    """The recognizer's utterances as sentences. An utterance can end in the middle of a sentence (a pause, or
    the 30 s limit); the sentence then goes on in the next one."""

    def __init__(self):
        self._carry: list[str] = []      # of the open sentence, from utterances that ended
        self._words: list[str] = []      # the current utterance
        self._taken = 0                  # its words already used

        self.pause_before: tuple[int, ...] = ()  # indexed in pending, like the words they qualify
        self._endpoints: list[int] = []

    def feed(self, text: str, final: bool, pause_before: tuple[int, ...] = ()) -> None:
        self._words = text.split()
        self._taken = min(self._taken, len(self._words))
        carry = len(self._carry)
        self.pause_before = tuple(i for i in self.pause_before if i < carry) + tuple(
            carry + i - self._taken for i in pause_before if self._taken <= i < len(self._words))
        if final:
            self._carry += self._words[self._taken:]
            if len(self._carry) > carry:
                self._endpoints.append(len(self._carry))
            self._words, self._taken = [], 0

    def reference_text(self, text: str) -> str:
        """Keep recognizer boundaries for citations without changing the translation input."""
        words = text.split()
        for end in self._endpoints:
            if end >= len(words):
                break
            words[end] = "\n" + words[end]
        return " ".join(words)

    def start_at(self, words: list[str], taken: int) -> None:
        self.pause_before = ()
        self._endpoints.clear()
        self._carry, self._words, self._taken = [], list(words), min(taken, len(words))

    @property
    def pending(self) -> list[str]:
        return self._carry + self._words[self._taken:]

    def _end(self, done: int = 0) -> int:
        """How many words the first sentence has, or 0 while it is unfinished. The recognizer sometimes misses a full
        stop, so a very long one is split at a comma, but only after the `done` words translated already: their
        Chinese may be on screen."""
        words = self.pending
        for i, w in enumerate(words):
            if is_sentence_end(w):
                return i + 1
        for i in range(max(done, SOFT_LIMIT) - 1, len(words)):
            if is_clause_end(words[i]):
                return i + 1
        return len(words) if len(words) >= HARD_LIMIT else 0

    def next(self, done: int = 0) -> tuple[str, bool]:
        """The sentence to translate, and whether it is complete."""
        n = self._end(done)
        return " ".join(self.pending[:n] if n else self.pending), bool(n)

    def close(self, count: int | None = None) -> None:
        """Go on to the next sentence."""
        n = self._end() if count is None else count
        self.pause_before = tuple(i - n for i in self.pause_before if i >= n)
        self._endpoints = [i - n for i in self._endpoints if i > n]
        old = min(n, len(self._carry))
        self._carry = self._carry[old:]
        self._taken += n - old
