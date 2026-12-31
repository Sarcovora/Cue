"""Detect Bible references in English speech and render them the way a Chinese reader expects.

If a verse-text file is present (see packs/user/scripture/README.md) the verse itself is shown
to the interpreter; otherwise only the localized reference is shown.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path

from ..chinese import t2s, to_cn
from .books import BOOKS, CHAPTERS
from .verse_limits import LAST_VERSE

_ORDINALS = {
    "1": ["1", "1st", "first", "i"],
    "2": ["2", "2nd", "second", "ii"],
    "3": ["3", "3rd", "third", "iii"],
}

# alias (lowercase, single-spaced) -> (English canonical name, Traditional Chinese name)
_ALIAS: dict[str, tuple[str, str]] = {}
for _en, _aliases, _zh in BOOKS:
    for name in [_en, *_aliases]:
        m = re.match(r"^([123]) (.+)$", name)
        if m:
            _ALIAS[m.group(1) + m.group(2).lower()] = (_en, _zh)
            for o in _ORDINALS[m.group(1)]:
                _ALIAS[f"{o} {m.group(2).lower()}"] = (_en, _zh)
        else:
            _ALIAS[name.lower()] = (_en, _zh)

for name, book in list(_ALIAS.items()):
    if name.endswith("john"):
        _ALIAS[name.removesuffix("john") + "jn"] = book


def _book_pattern(names) -> str:
    return "|".join(re.escape(a).replace(r"\ ", r"\s+")
                    for a in sorted(names, key=len, reverse=True))


_alias_pat = _book_pattern(_ALIAS)
_single_pat = _book_pattern(a for a, (en, _) in _ALIAS.items() if CHAPTERS[en] == 1)
_BOOK_NO = {en: i + 1 for i, (en, _a, _z) in enumerate(BOOKS)}   # 1 = Genesis ... 66 = Revelation
SITE = "https://www.recoveryversion.com.tw"

# ---------------- spoken numbers -> digits
_UNITS = {w: i for i, w in enumerate(
    "zero one two three four five six seven eight nine".split())}
_TEENS = {w: i + 10 for i, w in enumerate(
    "ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen".split())}
_TENS = {w: (i + 2) * 10 for i, w in enumerate(
    "twenty thirty forty fifty sixty seventy eighty ninety".split())}
_OUNITS = {w: i + 1 for i, w in enumerate(
    "first second third fourth fifth sixth seventh eighth ninth".split())}
_OTEENS = {w: i + 10 for i, w in enumerate(
    "tenth eleventh twelfth thirteenth fourteenth fifteenth sixteenth seventeenth eighteenth "
    "nineteenth".split())}
_OTENS = {w: (i + 2) * 10 for i, w in enumerate(
    "twentieth thirtieth fortieth fiftieth sixtieth seventieth eightieth ninetieth".split())}
_WORDVAL = {**_UNITS, **_TEENS, **_TENS, **_OUNITS, **_OTEENS, **_OTENS, "hundredth": 100}


def _alt(words) -> str:
    return "(?:" + "|".join(sorted(words, key=len, reverse=True)) + ")"


_S = r"[\s-]+"
_U, _T, _D = _alt(list(_UNITS)[1:]), _alt(_TEENS), _alt(_TENS)
_OU, _OT, _OD = _alt(_OUNITS), _alt(_OTEENS), _alt(_OTENS)
_REST = rf"(?:{_D}(?:{_S}{_U})?|{_T}|{_U}|zero)"
_OREST = rf"(?:{_D}{_S}{_OU}|{_OD}|{_OT}|{_OU})"
_NUM_RE = re.compile(
    rf"\b(?:(?P<h>{_U}{_S}hundred)(?:{_S}(?:and{_S})?(?:(?P<ro>{_OREST})|(?P<r>{_REST})))?"
    rf"|(?P<hth>{_U}{_S}hundredth)|(?P<o>{_OREST})|(?P<c>{_REST}))\b", re.IGNORECASE)


def _ordinal(n: int) -> str:
    suf = "th" if 10 <= n % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return f"{n}{suf}"


def normalize_spelled_numbers(text: str) -> str:
    """'chapter eight verse two' -> 'chapter 8 verse 2'; 'one hundred and nineteen' -> '119';
    'the third chapter' -> 'the 3rd chapter'. Used only for detection, never shown."""

    return _normalize(text, 0)[0]


def _normalize(text: str, new_from: int, pauses: tuple[int, ...] = ()) -> tuple[str, int, dict[int, bool]]:
    # Preserve the difference between spoken "twenty one" and written 21.
    # Keys are offsets in normalized text; values mark acoustic pauses.
    pairs: dict[int, bool] = {}
    offset = 0
    indices = set(pauses)
    starts = {m.start() for i, m in enumerate(re.finditer(r"\S+", text)) if i in indices} if indices else set()
    boundary = new_from

    def rep(m: re.Match) -> str:
        nonlocal boundary, offset
        n = 0
        for w in re.split(r"[\s-]+", m.group(0).lower()):
            if w == "hundred":
                n = max(n, 1) * 100
            elif w == "hundredth":
                n = max(n, 1) * 100
            elif w != "and":
                n += _WORDVAL[w]
        is_ord = bool(m.group("o") or m.group("ro") or m.group("hth"))
        digits = _ordinal(n) if is_ord else str(n)
        if 20 < n < 100 and not is_ord and len(m[0].split()) == 2:
            if (not _QUANTITY_GUARD.match(text, m.end())
                    and re.search(r"\bchapter\s+$", text[:m.start()], re.I)):
                # "chapter twenty one day later": the unit starts a count.
                digits = f"{n // 10 * 10} {n % 10}"
            else:
                pairs[m.start() + offset] = m.end() - len(m[0].split()[-1]) in starts
        offset += len(digits) - len(m[0])
        if m.end() <= new_from:
            boundary += len(digits) - len(m[0])
        elif m.start() < new_from:
            # Don't reopen an old chapter when the new words start a count
            # ("chapter twenty | one day later") rather than completing it.
            boundary -= new_from - m.start()
            if not _QUANTITY_GUARD.match(text, m.end()):
                boundary += len(digits)
        return digits

    normalized = _NUM_RE.sub(rep, text)
    return normalized, boundary, pairs


@dataclass(frozen=True)
class Ref:
    book: str            # canonical English, e.g. "1 Corinthians"
    zh_book: str         # Traditional Chinese
    chapter: int
    v1: int | None = None
    v2: int | None = None

    @property
    def key(self) -> str:
        if self.v1 is None:
            return f"{self.book} {self.chapter}"
        tail = f"-{self.v2}" if self.v2 else ""
        return f"{self.book} {self.chapter}:{self.v1}{tail}"

    @property
    def url(self) -> str:
        """The passage on the publisher's online Recovery Version (網上聖經恢復本). Cue links to it
        instead of storing verse text, which is copyrighted."""
        u = f"{SITE}/verse/{_BOOK_NO[self.book]}/{self.chapter}"
        return u + (f"?verse={self.v1}" if self.v1 else "")

    @property
    def chapter_url(self) -> str:
        return f"{SITE}/verse/{_BOOK_NO[self.book]}/{self.chapter}"

    def neighbours(self) -> list["Ref"]:
        """The chapters before and after, which the sidebar loads in the background."""
        return [Ref(self.book, self.zh_book, c) for c in (self.chapter - 1, self.chapter + 1)
                if 1 <= c <= CHAPTERS[self.book]]

    def zh(self, hans: bool = False) -> str:
        book = t2s(self.zh_book) if hans else self.zh_book
        unit = "篇" if self.book == "Psalms" else "章"
        verse = "节" if hans else "節"
        if self.v1 is None:
            return f"{book}第{to_cn(self.chapter)}{unit}"
        s = f"{book}{to_cn(self.chapter)}{unit}{to_cn(self.v1)}"
        if self.v2:
            s += f"至{to_cn(self.v2)}"
        return s + verse

    def short(self, hans: bool = False) -> str:
        """Compact form for the on-screen card: 約翰福音 3:16"""
        book = t2s(self.zh_book) if hans else self.zh_book
        if self.v1 is None:
            return f"{book} {self.chapter}"
        return f"{book} {self.chapter}:{self.v1}" + (f"-{self.v2}" if self.v2 else "")


# ---------------- reference patterns (run on normalized text)
# Speakers cite verses in many orders: "John 3:16", "chapter 3 of John, verse 16", "verse 16 of
# John 3", "the third chapter of John", "John says in chapter 3", and follow-ups like "verse 18"
# that only make sense with the passage already open. Each pattern below covers one shape; the
# longest non-overlapping matches win, then follow-ups are resolved against the current passage.
_N = r"\d{1,3}"
_B = rf"(?:the\s+book\s+of\s+)?(?P<book>{_alias_pat})"
_I = re.IGNORECASE

_TIME_MARKER = r"(?:a\.?m\.?|p\.?m\.?|o'?clock|in\s+the\s+(?:morning|afternoon|evening))\b"
# Reject both a single time and the start of a time range ("3 30 to 4 pm").
_CLOCK_END = r"(?:to|through|thru|[-–—])\s*(?:1[0-2]|0?[1-9])(?:[:.\s]+[0-5]\d)?"
_NOT_A_TIME = rf"(?!\s*(?:{_CLOCK_END}\s*)?{_TIME_MARKER})"
_NOT_A_QUANTITY = (
    r"(?!\s*%)(?!\s*(?:st|nd|rd|th|percent|seconds?|minutes?|hours?|days?|nights?|mornings?|"
    r"evenings?|afternoons?|weekends?|weeks?|months?|years?|times?|more|less|other|others|"
    r"people|saints|brothers(?!\s+and\s+sisters\b)|sisters|children|kids|members|meetings?|dollars?|miles?|"
    r"pages?|chapters|of\s+(?:us|them|you))\b)")
_QUANTITY_GUARD = re.compile(_NOT_A_TIME + _NOT_A_QUANTITY, _I)
_NOT_A_COUNT = _NOT_A_QUANTITY + r"(?!\s*of\b)"

# Reject a bad endpoint inside the optional range, not after matching it:
# otherwise an old verse followed by a new count would be emitted again.
_numbered = _book_pattern(a for a in _ALIAS if a[0].isdigit())
_END = rf"(?!(?:{_numbered})\b){_N}\b(?!\s*:|\.\d){_NOT_A_TIME}{_NOT_A_QUANTITY}"
_RANGE = (rf"(?:\s*(?:(?:-|–|—|through|thru|to)\s*(?:verses?\s+)?|,?\s*and\s+)"
          rf"(?P<v2>{_END}))?")
_VERSE = rf"(?:\s*:\s*|\s*[,.]?\s+(?:in\s+)?(?:the\s+)?verses?\s+)(?P<v1>{_N})\b{_RANGE}"
_VERSE_ORD = rf"\s*,?\s+(?:the\s+)?(?P<vo>{_N})(?:st|nd|rd|th)\s+verse\b"

_EXPLICIT = [
    # John 3:16 | John, chapter 3, verse 16 | John chapter 3 | Psalm 23
    re.compile(rf"(?<![\w])(?P<book>{_alias_pat})\.?,?\s+(?P<chw>chapter\s+)?(?P<ch>{_N})\b"
               rf"(?:{_VERSE}|{_VERSE_ORD})?", _I),
    # Single-chapter books need no chapter when the speaker says "verse".
    re.compile(rf"(?<!\w)(?P<book>{_single_pat})\.?,?\s+verses?\s+(?P<v1>{_N})\b{_RANGE}", _I),
    # John 3 16 (speech: "John three sixteen")
    re.compile(rf"(?<!\w)(?P<book>{_alias_pat})\.?,?\s+(?P<ch>{_N})(?:,?\s+|\.)"
               rf"(?P<v1>{_N})\b{_RANGE}{_NOT_A_TIME}{_NOT_A_COUNT}", _I),
    # One hesitation before a complete citation, never a filler plus a lone count.
    re.compile(rf"(?<![\w])(?P<book>{_alias_pat}),?\s+(?:like|um|uh),?\s+(?P<ch>{_N})\b"
               rf"(?:\s*:\s*|,?\s+(?:verses?\s+)?)(?P<v1>{_N})\b{_RANGE}{_NOT_A_TIME}{_NOT_A_COUNT}", _I),
    # chapter 3 of John, verse 16
    re.compile(rf"(?<![\w])(?P<chw>chapter)\s+(?P<ch>{_N})\s+(?:of|in)\s+{_B}\b"
               rf"(?:{_VERSE}|{_VERSE_ORD})?", _I),
    # the third chapter of John, the sixteenth verse
    re.compile(rf"(?<![\w])(?:the\s+)?(?P<cho>{_N})(?:st|nd|rd|th)\s+(?P<chw>chapter)\s+of\s+{_B}\b"
               rf"(?:{_VERSE}|{_VERSE_ORD})?", _I),
    # verse 16 of John 3 | verse 16 in chapter 3 of John
    re.compile(rf"(?<![\w])verses?\s+(?P<v1>{_N})\b{_RANGE}\s+(?:of|in|from)\s+"
               rf"(?:(?P<chw>chapter)\s+(?P<ch>{_N})\s+(?:of|in)\s+{_B}"
               rf"|(?:the\s+book\s+of\s+)?(?P<book2>{_alias_pat})\.?,?\s+(?:chapter\s+)?(?P<ch2>{_N}))\b",
               _I),
    # a whole chapter, said like a citation: "in John 15", "read Romans 8", "from Ephesians 3, …"
    # (a lead-in word, and no counting word after it: "John 3 people" is not a reference)
    re.compile(rf"(?<![\w])(?P<chok>in|from|to|at|read|of)\s+{_B}\.?,?\s+(?P<ch>{_N})\b"
               rf"{_NOT_A_COUNT}{_NOT_A_TIME}(?!\s*(?::|\.\d|,?\s*\d|verses?\b|and\b))", _I),
    # ... or ending the sentence: "… is John 15."
    re.compile(rf"(?<![\w])(?P<book>{_alias_pat})\.?,?\s+(?P<ch>{_N})(?P<chok>)(?=\s*(?:\.(?!\d)|[!?]|$))", _I),
    # John says in chapter 3, verse 16 | In Romans, Paul tells us in chapter 8 verse 2
    re.compile(rf"(?<![\w])(?P<book>{_alias_pat})\b(?P<filler>(?:[\s,]+[A-Za-z']+){{1,6}}?)"
               rf"[\s,]+(?P<chw>chapter)\s+(?P<ch>{_N})\b(?:{_VERSE})?", _I),
]
# follow-ups that need the passage already open
_FOLLOW = [
    re.compile(rf"(?<!\w)(?P<cho>{_N})(?:st|nd|rd|th)\s+chapter\b(?:{_VERSE}|{_VERSE_ORD})?", _I),
    re.compile(rf"(?<!\w)(?P<vo>{_N})(?:st|nd|rd|th)\s+verse\b", _I),
    re.compile(rf"(?<![\w])(?P<chw>chapter)\s+(?P<ch>{_N})\b(?:{_VERSE}|{_VERSE_ORD})?", _I),
    re.compile(rf"(?<![\w])verses?\s+(?P<v1>{_N})\b{_RANGE}", _I),
    # "look at 1:26" in the open book (not a time of day)
    re.compile(rf"(?<![\w:])(?P<ch>{_N})\s*:\s*(?P<v1>{_N})\b{_RANGE}{_NOT_A_TIME}", _I),
    # "also in 1 26" / "and then in 2 7": two bare numbers after a little lead-in word
    re.compile(rf"(?<![\w])(?:in|at|to|and|also|see|read)\s+(?P<ch>{_N})\s+(?P<v1>{_N})\b{_RANGE}"
               rf"{_NOT_A_COUNT}", _I),
]
_DIGIT = re.compile(r"\d")
_TOO_AMBIGUOUS_ALONE = {"Psalms"}   # "Psalm 23" is a complete citation; "John 3" is not


def _g(m: re.Match, name: str) -> str | None:
    return m.groupdict().get(name)


def _build(m: re.Match, ctx: Ref | None, explicit: bool, loose: bool, *, standalone: bool = False) -> Ref | None:
    book_txt = _g(m, "book") or _g(m, "book2")
    if explicit:
        if loose and not (book_txt[0].isupper() or book_txt[0].isdigit()):
            return None   # "his job in chapter 3": only a capitalized book name counts here
        en, zh = _ALIAS[re.sub(r"\s+", " ", book_txt.lower())]
    else:
        if ctx is None:
            return None
        en, zh = ctx.book, ctx.zh_book
    ch_txt = _g(m, "ch") or _g(m, "ch2") or _g(m, "cho")
    v1_txt = _g(m, "v1") or _g(m, "vo")
    v2_txt = _g(m, "v2")
    if ch_txt is None and explicit and CHAPTERS[en] == 1:
        ch = 1
    elif ch_txt is None:          # "verse 18": stays in the open chapter
        if ctx is None or ctx.book != en:
            return None
        ch = ctx.chapter
    else:
        ch = int(ch_txt)
    if explicit and v1_txt is None and not _g(m, "chw"):
        if not _QUANTITY_GUARD.match(m.string, m.end()):
            return None
        if not standalone and _g(m, "chok") is None and en not in _TOO_AMBIGUOUS_ALONE:
            return None
    if not 1 <= ch <= CHAPTERS[en]:
        return None               # "John 22": no such chapter
    v1 = int(v1_txt) if v1_txt else None
    v2 = int(v2_txt) if v2_txt else None
    limit = LAST_VERSE[en][ch - 1]
    if v1 is not None and not 1 <= v1 <= limit:
        return None
    if _g(m, "v1") and not _QUANTITY_GUARD.match(m.string, m.end("v1")):
        return None
    if v2 is not None and (v1 is None or not v1 < v2 <= limit):
        v2 = None
    return Ref(en, zh, ch, v1, v2)


def scan_refs(text: str, ctx: Ref | None = None,
              new_from: int = 0, *, pause_before: tuple[int, ...] = ()) -> tuple[list[Ref], Ref | None]:
    """All references in text, in order, plus the passage that is "open" afterwards. ctx is the
    passage open before the new text, used for follow-ups like "verse 18" or "chapter 4".

    text[:new_from] is speech that was already scanned, included only so that a reference split
    across phrases ("Romans chapter | eight verse two") is still caught. Only references that
    end in the new text are reported or change the open passage; older text is never re-read
    with a different context. A newline marks an utterance boundary without preventing
    references from spanning it."""
    normalized, boundary, pairs = _normalize(text, new_from, pause_before)
    return _scan(normalized, ctx, boundary, pairs)


def _scan(text: str, ctx: Ref | None, boundary: int, pairs: dict[int, bool] | None = None) -> tuple[list[Ref], Ref | None]:
    """scan_refs on text whose numbers are already digits; boundary is where the new part starts."""
    if not _DIGIT.search(text):
        return [], ctx               # every pattern needs a number, and most speech has none
    spans: list[tuple[int, int, re.Match, bool, bool]] = []
    for i, rx in enumerate(_EXPLICIT):
        for m in rx.finditer(text):
            # “John twenty one. Verse three” must resolve the ambiguous number
            # first. Leave the next sentence to the follow-up pattern. Keep
            # unambiguous references spanning cuts ("John three. |Verse 16").
            if (i == 0 and pairs and m.start("ch") in pairs and not m["chw"] and m["v1"]
                    and re.search(r"[.\n]", text[m.end("ch"):m.start("v1")])):
                m = rx.match(text, m.start(), m.end("ch")) or m
            spans.append((m.start(), m.end(), m, True, i == len(_EXPLICIT) - 1))
    for rx in _FOLLOW:
        for m in rx.finditer(text):
            spans.append((m.start(), m.end(), m, False, False))
    # longest first, explicit before follow-up; keep the ones that don't overlap a kept one
    spans.sort(key=lambda s: (-(s[1] - s[0]), not s[3], s[0]))
    kept: list[tuple[int, int, re.Match, bool, bool]] = []
    for s in spans:
        if all(s[1] <= k[0] or s[0] >= k[1] for k in kept):
            kept.append(s)
    kept.sort(key=lambda s: s[0])
    out: list[Ref] = []
    for _s, end, m, explicit, loose in kept:
        if end <= boundary:
            continue                 # already-scanned speech: reported back then
        # A name and number alone can be a citation, but ending a sentence
        # with them ("I gave John three.") is not enough evidence.
        # A recognizer endpoint counts as punctuation; a translation cut does not.
        prefix = text[text.rfind("\n", 0, _s) + 1:_s].rstrip()
        standalone = not prefix or prefix.endswith(('.', '!', '?', ':'))
        at_end = bool(re.match(r"[ \t]*(?:$|\n|[!?]|\.(?!\d))", text[end:]))
        # Resolve in spoken order so a previous citation in this same
        # utterance can supply context. Explicit chapters and verses win.
        if ((standalone or _g(m, 'chok')) and pairs and explicit and _g(m, "book") and _g(m, "ch") and not _g(m, "chw")
                and not _g(m, "v1") and not _g(m, "vo") and m.start("ch") in pairs
                and (at_end or re.match(r"\s*(?:says?|reads?)\b", text[end:], _I))):
            book, zh = _ALIAS[re.sub(r"\s+", " ", m["book"].lower())]
            number = int(m["ch"])
            chapter, unit = number - number % 10, number % 10
            same = ctx is not None and (ctx.book, ctx.chapter) == (book, chapter)
            if (chapter <= CHAPTERS[book] and unit <= LAST_VERSE[book][chapter - 1]
                    and (number > CHAPTERS[book] or pairs[m.start("ch")] or same)):
                r = Ref(book, zh, chapter, unit)
            else:
                r = Ref(book, zh, number) if number <= CHAPTERS[book] else None
        else:
            r = _build(m, ctx, explicit, loose, standalone=standalone and at_end)
        if r is not None:
            # A discarded endpoint cannot make a previously heard verse new.
            if (r.v2 is None and _g(m, "v2") and m.end("v2") == end
                    and m.end("v1") <= boundary):
                continue
            out.append(r)
            ctx = r
    return out, ctx


_CHAPTER_HINT = re.compile(
    rf"(?<![\w])(?P<book>{_alias_pat})\.?,?\s+(?:chapter\s+)?(?P<ch>{_N})\b", _I)


def preload_chapters(text: str, ctx: Ref | None = None) -> list[Ref]:
    """Chapters worth loading in the sidebar now, from speech that may still be unfinished:
    everything scan_refs finds, plus "Romans 8" said before its verse number arrives. A wrong
    guess only costs one background page load, so this is looser than scan_refs."""
    norm = normalize_spelled_numbers(text)
    if not _DIGIT.search(norm):
        return []
    found = [Ref(r.book, r.zh_book, r.chapter) for r in _scan(norm, ctx, 0)[0]]
    for m in _CHAPTER_HINT.finditer(norm):
        en, zh = _ALIAS[re.sub(r"\s+", " ", m.group("book").lower())]
        ch = int(m.group("ch"))
        if 1 <= ch <= CHAPTERS[en]:
            found.append(Ref(en, zh, ch))
    out: list[Ref] = []
    for r in found:
        if r not in out:
            out.append(r)
    return out


def find_refs(text: str) -> list[Ref]:
    """References that stand on their own (no passage open)."""
    return scan_refs(text)[0]


class ScriptureStore:
    """Optional verse text. Looks for JSON files {"John 3:16": "...", ...} in packs/user/scripture/.

    Files: recv_zh_hant.json (Traditional), recv_zh_hans.json (Simplified, optional; otherwise
    converted), recv_es.json (Spanish). Not bundled: the Recovery Version text is copyrighted.
    """

    def __init__(self, folder: Path):
        self.folder = folder
        self.data: dict[str, dict[str, str]] = {}
        self.reload()

    def reload(self) -> None:
        self.data = {}
        for name, key in (("recv_zh_hant.json", "zh_hant"), ("recv_zh_hans.json", "zh_hans"),
                          ("recv_es.json", "es")):
            p = self.folder / name
            if p.exists():
                try:
                    self.data[key] = json.loads(p.read_text(encoding="utf-8"))
                except Exception as e:
                    print(f"[scripture] could not read {p}: {e}")

    @property
    def available(self) -> bool:
        return bool(self.data)

    def _get(self, lang: str, ref: Ref) -> str | None:
        table = self.data.get(lang)
        if not table or ref.v1 is None:
            return None
        last = ref.v2 or ref.v1
        if last - ref.v1 > 12:
            last = ref.v1 + 12
        parts = []
        for v in range(ref.v1, last + 1):
            t = table.get(f"{ref.book} {ref.chapter}:{v}")
            if t is None:
                return None if not parts else " ".join(parts)
            parts.append(t if ref.v1 == last else f"{v} {t}")
        return " ".join(parts)

    def lookup(self, ref: Ref) -> dict[str, str]:
        out: dict[str, str] = {}
        hant = self._get("zh_hant", ref)
        if hant:
            out["zh_hant"] = hant
            out["zh_hans"] = self._get("zh_hans", ref) or t2s(hant)
        es = self._get("es", ref)
        if es:
            out["es"] = es
        return out