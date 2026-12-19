"""Moving glossary edits between computers: export the edits file's entries, preview what an
imported file would change, and apply it in one save."""
from __future__ import annotations

from dataclasses import asdict

import yaml

from .store import ContextStore, Entry

# what decides whether two versions of a term differ (dates and the layer do not)
_CONTENT = ("en", "zh_hant", "zh_hans", "es", "note", "category", "always", "case_sensitive",
            "review", "disabled")


class NotAGlossary(ValueError):
    """The whole file was refused; the message is shown to the interpreter."""


def export_text(store: ContextStore, today: str) -> str:
    entries = [store.user_entries[k].to_yaml_dict() for k in sorted(store.user_entries)]
    n = len(entries)
    header = (f"# Cue glossary, exported {today}: {n} term{'s' if n != 1 else ''}.\n"
              "# Import it from Settings > Glossary > Import on another computer.\n")
    return header + yaml.safe_dump(entries, allow_unicode=True, sort_keys=False)


def _parse(text: str) -> tuple[list[Entry], int]:
    if not text.strip():
        raise NotAGlossary("This file is empty.")
    if "\x00" in text:
        raise NotAGlossary("This file is not a Cue glossary.")
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError:
        raise NotAGlossary("This file is not a Cue glossary.") from None
    if not isinstance(data, list) or not data:
        raise NotAGlossary("This file is not a Cue glossary.")
    entries, unreadable = [], 0
    for d in data:
        try:
            if not isinstance(d, dict):
                raise ValueError("not an entry")
            e = Entry.from_dict(d, "user")
            if not e.en or not (e.zh_hant or e.es or e.disabled):
                raise ValueError("incomplete")
            entries.append(e)
        except Exception:
            unreadable += 1
    if not entries:
        raise NotAGlossary("This file is not a Cue glossary.")
    return entries, unreadable


def _same(a: Entry, b: Entry) -> bool:
    return all(getattr(a, k) == getattr(b, k) for k in _CONTENT)


def _row(e: Entry) -> dict:
    d = asdict(e)
    d.pop("layer")
    return d


def _plan(store: ContextStore, text: str) -> dict:
    entries, unreadable = _parse(text)
    out = {"new": [], "base_changes": [], "same": 0, "different": [], "unreadable": unreadable,
           "error": None}
    for e in entries:
        mine = store.user_entries.get(e.id)
        if mine is not None:
            if _same(mine, e):
                out["same"] += 1
            else:
                newer = "theirs" if (e.updated or "") > (mine.updated or "") else "mine"
                out["different"].append({"id": e.id, "mine": _row(mine), "theirs": _row(e),
                                         "newer": newer, "replaces": None, "_entry": e})
            continue
        other = None if e.disabled else next(
            (o for v in e.en if (o := store.find_english(v, exclude_id=e.id))), None)
        if other is not None and other.layer != "bible":
            newer = "theirs" if other.layer != "user" or (e.updated or "") > (other.updated or "") else "mine"
            out["different"].append({"id": e.id, "mine": _row(other), "theirs": _row(e),
                                     "newer": newer, "replaces": other.id, "_entry": e})
        elif e.id in store.base_entries:
            if _same(store.base_entries[e.id], e):
                out["same"] += 1
            else:
                out["base_changes"].append(e)
        else:
            out["new"].append(e)
    return out


def preview(store: ContextStore, text: str) -> dict:
    """What importing `text` would change. Changes nothing."""
    try:
        p = _plan(store, text)
    except NotAGlossary as ex:
        return {"new": [], "base_changes": [], "same": 0, "different": [], "unreadable": 0,
                "error": str(ex)}
    p["new"] = [_row(e) for e in p["new"]]
    p["base_changes"] = [_row(e) for e in p["base_changes"]]
    for d in p["different"]:
        d.pop("_entry")
    return p


def apply(store: ContextStore, text: str, keep: dict[str, str]) -> dict:
    """Import `text`: new terms and changes to untouched built-in terms are added; for each
    differing term `keep[id]` ("mine" | "theirs", default: the newer) decides. One save."""
    p = _plan(store, text)
    entries = dict(store.user_entries)
    added = updated = 0
    for e in p["new"]:
        entries[e.id] = e
        added += 1
    for e in p["base_changes"]:
        entries[e.id] = e
        updated += 1
    for d in p["different"]:
        if keep.get(d["id"], d["newer"]) != "theirs":
            continue
        rid = d["replaces"]
        if rid:
            if rid in store.base_entries:
                b = store.base_entries[rid]
                entries[rid] = Entry(**{**asdict(b), "disabled": True, "layer": "user",
                                        "updated": d["_entry"].updated})
            else:
                entries.pop(rid, None)
            added += 1
        else:
            updated += 1
        entries[d["id"]] = d["_entry"]
    store.replace_user_entries(entries)
    return {"added": added, "updated": updated}
