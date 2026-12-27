"""Turns a growing ASR hypothesis into committed source fragments for translation.

The latency/quality trade-off lives here: smaller fragments reach the interpreter sooner but give
the translator less to work with. Profiles:

  fast      commit every ~3 stable words, split on any comma
  balanced  commit every ~6 words, split on clause punctuation after 4+ words  (default)
  natural   commit at breaks in the sentence (before "that", "because", "but", ...), 4 to 10 words:
            a little slower than balanced, but the pieces make sense on their own
  flow      not cut for translation: the whole sentence is translated again at every update (cue/flow.py).
            The natural cuts are still made, for finding scripture references, and are the pace itself
            when the model cannot continue a translation. flow-fast shows text sooner, a little less accurate.
  accurate  wait for sentence ends (or ~12 words)

A word is "stable" once the recognizer has moved past it (a later word exists) or it carries
punctuation; the last word of a hypothesis may still be growing ("Ephes" -> "Ephesians").
"""
from __future__ import annotations

from dataclasses import dataclass

_SENT_END = (".", "?", "!")
_CLAUSE_END = (",", ";", ":", "—", "–")
_CLOSERS = "\"'”’)]"
_ABBREV = {"mr.", "mrs.", "ms.", "dr.", "st.", "vs.", "no.", "e.g.", "i.e.", "etc.", "jr.", "sr.",
           "gen.", "exo.", "lev.", "num.", "deut.", "rom.", "cor.", "gal.", "eph.", "phil.",
           "col.", "heb.", "rev.", "matt.", "v.", "vv.", "ch."}
_FUNCTION = set("""a an the of in on at to for with and or but nor that which who whom whose from
by as is are was were be been being am we you i he she it they this these those my your our his
her their its not so if than then when while into onto about through over under between among
because since unless until upon unto shall will would can could should may might must do does
did has have had very just even also""".split())

# natural: words that open a new part of the sentence, prepositions, and forms of "be"
_OPENERS = set("""that because when who whom which if but and or so as while where before after
until unless though although since than whether what how why""".split())
_PREPOSITIONS = set("""in on at from for with by out about into through without to under over
between among against toward during of""".split())
_BE = {"is", "are", "was", "were", "am", "be"}
_NATURAL_MIN = 4


@dataclass(frozen=True)
class Profile:
    name: str
    eager: int        # commit once this many stable words are pending (backing off function words)
    clause_min: int   # minimum words before a clause-punctuation split
    silence_ms: int   # flush everything (including the unstable last word) after this much quiet
    natural: bool = False   # cut at breaks in the sentence; `eager` is then the longest wait
    flow: int = 0          # cue/flow.py instead of cuts: how many updates in a row must agree


PROFILES = {
    "fast": Profile("fast", eager=3, clause_min=2, silence_ms=450),
    "balanced": Profile("balanced", eager=6, clause_min=4, silence_ms=650),
    "natural": Profile("natural", eager=10, clause_min=3, silence_ms=650, natural=True),
    "flow": Profile("flow", eager=10, clause_min=3, silence_ms=650, natural=True, flow=3),
    "flow-fast": Profile("flow-fast", eager=10, clause_min=3, silence_ms=650, natural=True, flow=2),
    "accurate": Profile("accurate", eager=12, clause_min=8, silence_ms=900),
}


def _strip(w: str) -> str:
    return w.rstrip(_CLOSERS)


def is_sentence_end(w: str) -> bool:
    s = _strip(w)
    return s.endswith(_SENT_END) and s.lower() not in _ABBREV


def is_clause_end(w: str) -> bool:
    return _strip(w).endswith(_CLAUSE_END)


def _bare(w: str) -> str:
    return _strip(w).strip(".,;:!?").lower()


def _is_function(w: str) -> bool:
    return _bare(w) in _FUNCTION


def _opens_part(prev: str, word: str) -> bool:
    """A new part of the sentence starts at `word`: "… | because we failed", but not "of that old
    community" or "and when"."""
    return (_bare(word) in _OPENERS and _bare(prev) not in _OPENERS
            and _bare(prev) not in _PREPOSITIONS)


class Segmenter:
    def __init__(self, profile: Profile | str = "balanced"):
        self.profile = PROFILES[profile] if isinstance(profile, str) else profile
        self.words: list[str] = []
        self.committed = 0
        self.last_change = 0.0

    # ---- inputs ----
    def feed(self, text: str, now: float) -> list[str]:
        words = text.split()
        if words != self.words:
            self.last_change = now
        self.words = words
        if self.committed > len(words):          # recognizer revised/shortened; never un-say
            self.committed = len(words)
        return self._emit()

    def tick(self, now: float) -> list[str]:
        if self.committed < len(self.words) and now - self.last_change >= self.profile.silence_ms / 1000:
            return self._flush()
        return []

    def finish(self) -> list[str]:
        out = self._flush()
        self.words, self.committed = [], 0
        return out

    def finish_words(self) -> list[str]:
        """Count everything heard so far as used, but stay in the utterance."""
        return self._flush()

    # ---- state ----
    @property
    def tail(self) -> str:
        return " ".join(self.words[self.committed:])

    def set_profile(self, name: str) -> None:
        self.profile = PROFILES[name]

    # ---- internals ----
    def _stable_count(self) -> int:
        if not self.words:
            return 0
        last = self.words[-1]
        return len(self.words) if (is_sentence_end(last) or is_clause_end(last)) else len(self.words) - 1

    def _flush(self) -> list[str]:
        rest = self.words[self.committed:]
        self.committed = len(self.words)
        return [" ".join(rest)] if rest else []

    def _cut_natural(self, pending: list[str]) -> int:
        p, low = self.profile, _NATURAL_MIN
        for i, w in enumerate(pending):
            if is_sentence_end(w) or (is_clause_end(w) and i + 1 >= p.clause_min):
                return i + 1
            if i >= low and _opens_part(pending[i - 1], w):
                # "... discouraged | is that we ...": the verb goes with what follows
                return i - 1 if _bare(pending[i - 1]) in _BE and i - 1 >= low else i
        if len(pending) < p.eager:
            return 0
        for i in range(len(pending) - 1, low - 1, -1):      # no break came: before a preposition
            if _bare(pending[i]) in _PREPOSITIONS and not _is_function(pending[i - 1]):
                return i
        cut = len(pending)
        while cut > low and _is_function(pending[cut - 1]):
            cut -= 1
        return cut

    def _cut(self, pending: list[str]) -> int:
        p = self.profile
        if p.natural:
            return self._cut_natural(pending)
        for i, w in enumerate(pending):
            if is_sentence_end(w):
                return i + 1
            if is_clause_end(w) and i + 1 >= p.clause_min:
                return i + 1
        if len(pending) >= p.eager:
            cut = len(pending)
            while cut > 1 and _is_function(pending[cut - 1]):
                cut -= 1
            # don't strand a single dangling word at the front of a long run
            return cut if cut >= min(p.eager, 2) else 0
        return 0

    def _emit(self) -> list[str]:
        out = []
        stable = self._stable_count()
        while self.committed < stable:
            pending = self.words[self.committed:stable]
            cut = self._cut(pending)
            if cut <= 0:
                break
            out.append(" ".join(pending[:cut]))
            self.committed += cut
        return out
