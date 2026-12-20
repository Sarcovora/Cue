"""English footnotes from the Obsidian vault, and the recurring phrases worth a glossary entry."""
from __future__ import annotations

import json
import re
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterator

STOPWORDS = set("""
a an the and or but nor so yet for of to in on at by with from into onto upon about above below
over under through during before after between among against without within along across toward
towards as than then that this these those there here which who whom whose what when where why
how all any both each every few more most other some such no not only own same too very can
could may might must shall should will would do does did done doing be is are was were been
being am have has had having it its it's he him his she her they them their theirs we us our
ours you your yours i me my mine one ones also just even still again further once if because
while until since though although whether either neither like unless now thus therefore however
hence i.e e.g etc further let lets s
""".split())
# note apparatus and text-critical wording: never part of a term
NOTE_WORDS = {"note", "notes", "verse", "verses", "chapter", "chapters", "cf", "see", "v", "vv", "ch",
              "mss", "ms", "lit", "greek", "hebrew", "aramaic", "signifies", "signify", "refers",
              "indicates", "denotes", "means", "read", "reads"}

_LINE = re.compile(r"^\*\*(\d+):(\d+) note \S+\*\* — (.*)$")
_ITALIC_RUN = re.compile(r"\*[^*\s]+\*(?:\s+\*[^*\s]+\*)*")
_CLAUSE = re.compile(r"[.,;:!?()\[\]{}\"“”‘—–/|]+|\s-\s")
_WORD = re.compile(r"[A-Za-z0-9][A-Za-z0-9'’]*(?:-[A-Za-z0-9]+)*")


@dataclass
class Note:
    book: int
    chapter: int
    verse: int
    text: str
    italic: list[str]


@dataclass
class Candidate:
    en: str
    notes: int
    chapters: list[tuple[int, int]]
    verses: list[tuple[int, int, int]]
    italic: bool
    defined: bool
    score: float


def _clean(text: str) -> tuple[str, list[str]]:
    text = re.sub(r"\s*\^fn-\S+\s*$", "", text)
    text = re.sub(r"\[\[[^\]|]*\|([^\]]*)\]\]", r"\1", text)
    text = re.sub(r"\[\[([^\]#]*)(?:#[^\]]*)?\]\]", r"\1", text)
    italic = []
    for m in _ITALIC_RUN.finditer(text):
        words = [w.strip("*").strip(".,;:!?'\"“”’") for w in m.group(0).split()]
        italic.append(" ".join(w for w in words if w).lower())
    text = re.sub(r"\*([^*\s]+)\*", r"\1", text)
    return text.strip(), italic


def read_notes(vault: Path) -> list[Note]:
    books = {b["abbrev"]: b["order"] for b in json.loads((vault / ".rcv" / "books.json").read_text())}
    notes: list[Note] = []
    for p in sorted(vault.glob("**/* (notes).md")):
        abbrev, _, ch = p.name[: -len(" (notes).md")].rpartition(" ")
        if abbrev not in books or not ch.isdigit():
            continue
        for line in p.read_text(encoding="utf-8").splitlines():
            m = _LINE.match(line.strip())
            if not m:
                continue
            text, italic = _clean(m.group(3))
            notes.append(Note(books[abbrev], int(m.group(1)), int(m.group(2)), text, italic))
    return notes


def _ngrams(text: str) -> Iterator[str]:
    """Phrases of 2 to 6 words within one clause, never crossing a number, never starting or
    ending with a stopword, never containing note wording ("this verse")."""
    for clause in _CLAUSE.split(text):
        run: list[str] = []
        for w in _WORD.findall(clause.replace("’", "'")):
            w = w.lower()
            if any(ch.isdigit() for ch in w) or w in NOTE_WORDS:
                yield from _grams(run)
                run = []
            else:
                run.append(w)
        yield from _grams(run)


def _grams(words: list[str]) -> Iterator[str]:
    for i, first in enumerate(words):
        if first in STOPWORDS:
            continue
        for n in range(2, 7):
            if i + n > len(words):
                break
            last = words[i + n - 1]
            if last not in STOPWORDS and not last.endswith("'s"):
                yield " ".join(words[i: i + n])


def _plain(n: Note) -> str:
    """The note with its italic runs (quoted verse words) cut out."""
    text = n.text
    for run in n.italic:
        words = [re.escape(w) for w in run.split()]
        text = re.sub(r"\b" + r"\W+".join(words) + r"\b", " | ", text, flags=re.I)
    return text


def candidates(notes: list[Note], known: Callable[[str], bool], min_notes: int = 3) -> list[Candidate]:
    counts: Counter[str] = Counter()
    for n in notes:
        counts.update(set(_ngrams(n.text)))
    frequent = {p for p, k in counts.items() if k >= min_notes}
    del counts

    where: dict[str, list[int]] = defaultdict(list)
    plain: set[str] = set()
    italic: set[str] = set()
    for i, n in enumerate(notes):
        for p in set(_ngrams(n.text)) & frequent:
            where[p].append(i)
        plain.update(set(_ngrams(_plain(n))) & frequent)
        for run in n.italic:
            italic.update(set(_grams(run.split())) & frequent)

    kept = {p for p in frequent if p in plain}
    # keep only the longest form: drop a phrase a longer kept phrase contains with the same count
    # (before dropping known terms, so the parts of a glossary term go with it)
    shadowed = set()
    for q in kept:
        words = q.split()
        for n in range(2, len(words)):
            for i in range(len(words) - n + 1):
                p = " ".join(words[i: i + n])
                if p in kept and len(where[p]) == len(where[q]):
                    shadowed.add(p)
    out = []
    for p in kept - shadowed:
        if known(p):
            continue
        idx = where[p]
        defined_rx = re.compile(r"\b" + re.escape(p) + r"\s+(?:is|refers to|means|denotes)\b", re.I)
        defined = any(defined_rx.search(notes[i].text) for i in idx)
        score = len(idx) * (1.5 if p in italic else 1) * (1.5 if defined else 1)
        out.append(Candidate(
            en=p, notes=len(idx),
            chapters=sorted({(notes[i].book, notes[i].chapter) for i in idx}),
            verses=sorted({(notes[i].book, notes[i].chapter, notes[i].verse) for i in idx}),
            italic=p in italic, defined=defined, score=score))
    out.sort(key=lambda c: (-c.score, -c.notes, c.en))
    return out
