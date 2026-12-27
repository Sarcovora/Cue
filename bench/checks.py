"""Automatic warnings about one translated sentence. They point at places worth reading; they are
not a score: a sentence without warnings can still be wrong."""
from __future__ import annotations

import re
from difflib import SequenceMatcher

from cue.chinese import s2tw, t2s, to_cn
from cue.context.scripture import find_refs

NAMES = {"error": "translation failed", "empty": "nothing translated", "glossary": "glossary term not used",
         "repeat": "repeats the piece before", "length": "unusually short or long",
         "simplified": "Simplified characters", "english": "English left in", "reference": "verse reference differs"}
# characters that are normal in Taiwan although a converter would change them
_BOTH = set("台里只后面于余云松干准范姜沈卜斗谷了周祢污")
_REPEAT = 5


def _han(s: str) -> str:
    return re.sub(r"[^\u4e00-\u9fff]", "", s)


def sentence(en: str, zh: list[str], ctx, errors: int = 0,
             cuts: list[str] | None = None) -> list[tuple[str, str]]:
    """(kind, detail) for the English sentence and its Chinese pieces."""
    out: list[tuple[str, str]] = []
    whole, words = "".join(zh), len(en.split())
    if errors:
        out.append(("error", str(errors)))
    if not _han(whole):
        return out if errors or words < 3 else [*out, ("empty", "")]
    for e in ctx.hits(en):
        if e.zh_hant and _han(e.zh_hant) not in _han(whole):
            out.append(("glossary", f"{e.en[0]} = {e.zh_hant}"))
    cuts = cuts or [""] * len(zh)
    for a, b, ea, eb in zip(zh, zh[1:], cuts, cuts[1:]):
        a, b = _han(a), _han(b)
        ea, eb = ea.lower().split(), eb.lower().split()
        if SequenceMatcher(None, ea, eb, autojunk=False).find_longest_match().size >= 3:
            continue                       # the speaker repeated it
        m = SequenceMatcher(None, a, b, autojunk=False).find_longest_match()
        if m.size >= _REPEAT:
            out.append(("repeat", a[m.a:m.a + m.size]))
    ratio = len(_han(whole)) / words
    if words >= 5 and not 0.7 <= ratio <= 3.5:
        out.append(("length", f"{ratio:.1f} characters per word"))
    if bad := sorted({c for c in _han(whole) if c not in _BOTH and t2s(c) == c and s2tw(c) != c}):
        out.append(("simplified", "".join(bad)))
    if latin := re.findall(r"[A-Za-z]{2,}", whole):
        out.append(("english", " ".join(latin)))
    for r in find_refs(en):
        numbers = [r.chapter, *([r.v1] if r.v1 else []), *([r.v2] if r.v2 else [])]
        if any(to_cn(n) not in whole and str(n) not in whole for n in numbers):
            out.append(("reference", r.zh()))
    return out
