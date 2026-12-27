"""Test messages. Each is a folder: en.txt, and optionally zh.txt (the official Chinese, shown to
the rater), terms.txt (this meeting's terms, "English = 中文") and message.toml (settings)."""
from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from cue.config import ROOT
from cue.context.scripture import find_refs

from .speech import PARAGRAPH_S, Word

SAMPLES = ROOT / "bench" / "samples"                      # written for the bench, committed
PRIVATE = ROOT / "packs" / "user" / "bench" / "messages"  # everything else: never committed
_QUOTE = re.compile(r"[\"“]([^\"“”]+)[\"”]")
_PAUSE = re.compile(r"\[pause\s+([\d.]+)\]")
QUOTE_WORDS, NEAR = 8, 120      # a quotation this long, this many characters from a reference


@dataclass
class Message:
    name: str
    words: list[Word]
    quotes: list[str] = field(default_factory=list)
    en_paragraphs: list[str] = field(default_factory=list)
    zh_paragraphs: list[str] = field(default_factory=list)
    terms: str = ""
    held_out: bool = False
    quotes_checked: bool = False


def _paragraphs(text: str) -> list[str]:
    text = "\n".join(ln for ln in text.splitlines() if not ln.lstrip().startswith("#"))
    return [" ".join(p.split()) for p in re.split(r"\n\s*\n", text) if p.strip()]


def _words(paragraphs: list[str]) -> list[Word]:
    out: list[Word] = []
    for i, p in enumerate(paragraphs):
        if i and out:
            out[-1].pause_after = max(out[-1].pause_after, PARAGRAPH_S)
        for part in re.split(r"(\[pause\s+[\d.]+\])", p):
            if m := _PAUSE.fullmatch(part):
                if out:
                    out[-1].pause_after = float(m.group(1))
            else:
                out += [Word(w) for w in part.split()]
    return out


def likely_verses(text: str) -> list[str]:
    """Long quotations next to a Bible reference: probably Recovery Version text, which is
    copyrighted and must not be stored, not even for tests (CLAUDE.md)."""
    return [m.group(1) for m in _QUOTE.finditer(text) if len(m.group(1).split()) >= QUOTE_WORDS
            and find_refs(text[max(0, m.start() - NEAR):m.start()] + " . " + text[m.end():m.end() + NEAR])]


def load(folder: Path) -> Message:
    read = lambda n: (folder / n).read_text(encoding="utf-8") if (folder / n).exists() else ""
    opts = tomllib.loads(read("message.toml"))
    en = _paragraphs(read("en.txt"))
    return Message(folder.name, _words(en), likely_verses("\n".join(en)),
                   [" ".join(_PAUSE.sub(" ", p).split()) for p in en], _paragraphs(read("zh.txt")),
                   read("terms.txt"), bool(opts.get("held_out")), bool(opts.get("quotes_checked")))


def load_all(names: list[str] | None = None, held_out: bool = False) -> list[Message]:
    """Every message, or those named. Held-out ones only when asked for: they are for final
    decisions, and stop being a fair test once something was tuned on them."""
    found = {d.name: d for base in (SAMPLES, PRIVATE) if base.exists()
             for d in sorted(base.iterdir()) if (d / "en.txt").exists()}
    if missing := set(names or []) - set(found):
        raise SystemExit(f"no such message: {', '.join(sorted(missing))}. There are: {', '.join(found)}")
    msgs = [load(d) for n, d in found.items() if not names or n in names]
    return [m for m in msgs if m.held_out == held_out or names]


def refuse_quotes(msgs: list[Message]) -> None:
    bad = [m for m in msgs if m.quotes and not m.quotes_checked]
    if bad:
        raise SystemExit("These look like quoted Bible verses, which must not be stored. Cut each one "
                         "down to its reference:\n" + "\n".join(
                             f"  {m.name}: \"{q[:70]}…\"" for m in bad for q in m.quotes)
                         + "\nIf they are not verses, put quotes_checked = true in message.toml.")
