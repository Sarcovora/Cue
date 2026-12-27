"""Prompt construction. The standing (system) prompt is identical across requests so providers can
cache it; everything that changes per fragment goes in the short user message."""
from __future__ import annotations

from dataclasses import dataclass, field

from ..context.store import ContextStore, Entry

_TARGET_DESC = {
    "zh": "Taiwan Mandarin written in Traditional Chinese characters (繁體中文)",
    "es": "Latin American Spanish",
}

_BASE = """You are the real-time translation engine inside a tool used by a human interpreter at a church service. A speaker is talking in English. Your output appears on the interpreter's screen and is read aloud immediately, so it must be natural, spoken-style {lang}.

The church uses the Recovery Version of the Bible and the ministry of Watchman Nee and Witness Lee. Use that community's established terminology. When a glossary term appears, use the glossary rendering exactly.

Rules:
1. Speech arrives in short fragments. Translate only the text inside <new_text>. Continue seamlessly from the previous translation shown in <recent>; never repeat it, and never complete a sentence beyond what the speaker has said.
2. Output only the translation. No quotation marks around it, no notes, labels, romanization or explanations.
3. Drop filler and false starts ("um", "uh", repeated words) but keep the meaning, emphasis and tone.
4. Scripture references: when <reference_hints> are given, use those exact forms. When the speaker quotes a verse, translate what they actually said; do not substitute a remembered wording.
5. If <new_text> is only a few words, output a correspondingly short phrase. If it is unintelligible, output nothing.
{extra}"""

_ZH_EXTRA = """6. Use Taiwan vocabulary and full-width punctuation (，。？！：；、). Write chapter and verse numbers as spoken (三章十六節); keep years, phone numbers and other large figures as Arabic digits.
"""
_ES_EXTRA = """6. Write numbers as a Spanish speaker would read them aloud.
"""


def standing_prompt(target: str, ctx: ContextStore) -> str:
    text = _BASE.format(lang=_TARGET_DESC[target], extra=_ZH_EXTRA if target == "zh" else _ES_EXTRA)
    if ctx.style.get(target):
        text += "\nStyle:\n" + "\n".join(f"- {s}" for s in ctx.style[target]) + "\n"
    always = ctx.always_lines(target)
    if always:
        text += "\nCore glossary (always applies):\n" + "\n".join(always) + "\n"
    return text


@dataclass
class TranslateRequest:
    target: str
    new_text: str
    recent: list[tuple[str, str]] = field(default_factory=list)   # (source, translation)
    hits: list[Entry] = field(default_factory=list)
    ref_hints: list[str] = field(default_factory=list)
    session_block: str = ""


def glossary_lines(req: TranslateRequest) -> list[str]:
    """The terms heard, without those that are always in the standing prompt."""
    return [ln for e in req.hits if not e.always and (ln := e.render(req.target))]


def user_message(req: TranslateRequest) -> str:
    parts = []
    if req.session_block:
        parts.append(f"<session_context>\n{req.session_block}\n</session_context>")
    if req.recent:
        label = "ZH" if req.target == "zh" else "ES"
        lines = []
        for src, out in req.recent:
            lines.append(f"EN: {src}")
            lines.append(f"{label}: {out}")
        parts.append("<recent>\n" + "\n".join(lines) + "\n</recent>")
    if glossary := glossary_lines(req):
        parts.append("<glossary_hits>\n" + "\n".join(glossary) + "\n</glossary_hits>")
    if req.ref_hints:
        parts.append("<reference_hints>\n" + "\n".join(req.ref_hints) + "\n</reference_hints>")
    parts.append(f"<new_text>\n{req.new_text}\n</new_text>")
    return "\n".join(parts)


# ---------------- Hy-MT2 / Hy-MT format (translation-only models from Tencent)
# These models take no system prompt and were trained on fixed Chinese templates (model card,
# huggingface.co/tencent/Hy-MT2-7B): a Terminology block ("参考下面的翻译" + "X 翻译成 Y" lines),
# a Background block (【背景信息】 ... 【待翻译文本】) and the Default instruction. Strings are
# kept exactly as the card writes them (Simplified), because that is what the model has seen.
_HYMT_LANG = {"zh": "繁体中文", "es": "西班牙语"}
_HYMT_DEFAULT = "将以下文本翻译为{lang}，注意只需要输出翻译后的结果，不要额外解释：\n\n{src}"
_HYMT_BACKGROUND = ("【背景信息】\n{bg}\n\n请结合背景信息将以下文本翻译为{lang}，"
                    "注意只需要输出翻译后的结果，不要额外解释。\n\n【待翻译文本】\n{src}")


def _term_val(e: Entry, target: str) -> str:
    return e.zh_hant if target == "zh" else e.es if target == "es" else ""


def hymt_message(req: TranslateRequest, ctx: ContextStore) -> str:
    """One user message in Hy-MT2's own template. Order is stable-first: always-on terms, then
    this fragment's terms and scripture forms, then background, then the text, so a local server
    can reuse its cache for the shared prefix."""
    lang = _HYMT_LANG[req.target]
    pairs: list[str] = []
    # stable prefix: every always-on term, by its first English form
    for e in ctx.entries.values():
        if e.always and (val := _term_val(e, req.target)):
            pairs.append(f"{e.en[0]} 翻译成 {val}")
    # this fragment: terms actually heard, with the English forms the speaker used. Always-on
    # terms are repeated here when heard, since the speaker may use a form not listed above.
    low = req.new_text.lower()
    for e in req.hits:
        val = _term_val(e, req.target)
        if not val:
            continue
        heard = [v for v in e.en if (v if e.case_sensitive else v.lower())
                 in (req.new_text if e.case_sensitive else low)]
        for v in heard or e.en[:1]:
            line = f"{v} 翻译成 {val}"
            if line not in pairs:
                pairs.append(line)
    for h in req.ref_hints:
        src, _, dst = h.partition(" → ")
        if dst:
            pairs.append(f"{src} 翻译成 {dst}")
    parts = []
    if pairs:
        parts.append("参考下面的翻译：\n" + "\n".join(pairs))
    bg = []
    if req.session_block:
        bg.append(req.session_block)
    for src, out in req.recent:
        bg.append(f"{src}\n{out}")
    if bg:
        parts.append(_HYMT_BACKGROUND.format(bg="\n".join(bg), lang=lang, src=req.new_text))
    else:
        parts.append(_HYMT_DEFAULT.format(lang=lang, src=req.new_text))
    return "\n\n".join(parts)
