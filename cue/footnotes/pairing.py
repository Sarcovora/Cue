"""The Chinese for an English candidate: the local model proposes it, the Chinese notes confirm it.

A proposal is accepted only if it occurs verbatim in the Chinese notes of chapters where the
English term is used, so the model can pick the publisher's wording but never invent its own."""
from __future__ import annotations

import re
from typing import Callable

from ..chinese import s2tw, t2s
from ..config import Config
from .chinese_notes import ZhNote
from .english import Candidate

Notes = dict[tuple[int, int], list[ZhNote]]

PROMPT = """These Chinese footnotes come from the Chinese Recovery Version (the ministry of \
Watchman Nee and Witness Lee). They are on verses whose English footnotes use the term \
"{en}".

{snippets}

Which Chinese words in these footnotes translate "{en}"? Reply with only those words, copied \
exactly as they are written above, and nothing else. If no words there translate it, reply NONE."""

_CJK = re.compile(r"^[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]{2,12}$")


def snippets(c: Candidate, zh: Notes, limit: int = 4, width: int = 300) -> list[str]:
    """Chinese notes for the prompt: those on the same verses first, then the chapters' others."""
    verses = set(c.verses)
    same, other = [], []
    for ch in c.chapters:
        for n in zh.get(ch, []):
            (same if (n.book, n.chapter, n.verse) in verses else other).append(n.text[:width])
    out: list[str] = []
    for t in same + other:
        if t not in out:
            out.append(t)
        if len(out) == limit:
            break
    return out


def make_ask(cfg: Config, max_tokens: int = 40) -> Callable[[str], str]:
    import httpx

    client = httpx.Client(base_url=cfg.openai_base_url.rstrip("/"),
                          headers={"Authorization": f"Bearer {cfg.openai_api_key}"},
                          timeout=cfg.load_timeout_s)

    def ask(prompt: str) -> str:
        r = client.post("/chat/completions", json={
            "model": cfg.openai_model, "messages": [{"role": "user", "content": prompt}],
            "temperature": 0, "max_tokens": max_tokens, **cfg.openai_extra})
        r.raise_for_status()
        return r.json()["choices"][0]["message"].get("content") or ""

    return ask


def clean(answer: str) -> str:
    first = (answer or "").strip().splitlines()[0] if (answer or "").strip() else ""
    first = first.strip().strip("\"'“”‘’「」『』《》").strip()
    first = first.rstrip("。.，,；;：:！!？?").strip("\"'“”‘’「」『』《》").strip()
    return "" if first.upper() == "NONE" else first


def verify(zh: str, c: Candidate, notes: Notes) -> tuple[str, int] | None:
    """(the Chinese as the notes write it, how many of the term's chapters contain it), or None."""
    if not _CJK.match(zh or ""):
        return None
    key = t2s(zh)
    found, confirm = "", 0
    for ch in c.chapters:
        hit = False
        for n in notes.get(ch, []):
            simple = t2s(n.text)
            i = simple.find(key)
            if i < 0:
                continue
            hit = True
            if not found:
                found = n.text[i: i + len(key)] if len(simple) == len(n.text) else s2tw(zh)
        confirm += hit
    return (found, confirm) if confirm else None


def pair(c: Candidate, notes: Notes, ask: Callable[[str], str]) -> dict:
    r = {"en": c.en, "zh": None, "notes": c.notes, "chapters": len(c.chapters), "confirm": 0,
         "score": c.score, "reason": ""}
    texts = snippets(c, notes)
    if not texts:
        r["reason"] = "no chinese notes"
        return r
    body = "\n".join(f"{i + 1}. {t}" for i, t in enumerate(texts))
    proposal = clean(ask(PROMPT.format(en=c.en, snippets=body)))
    if not proposal:
        r["reason"] = "none"
        return r
    ok = verify(proposal, c, notes)
    if not ok:
        r["reason"] = "not in notes"
        return r
    r["zh"], r["confirm"] = ok
    return r
