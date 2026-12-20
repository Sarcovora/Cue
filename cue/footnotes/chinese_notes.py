"""Chinese footnotes from the publisher's site, fetched politely and cached locally.

The cache (packs/user/footnotes-cache/zh/) is never committed: footnote text may be kept on this
machine for the extraction run only."""
from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterable

API = ("https://www.recoveryversion.com.tw/api/getFootnotes"
       "?VERSION=1&chapter_code={book}&section_code={chapter}")
USER_AGENT = "Cue-footnote-terms/1.0"


@dataclass
class ZhNote:
    book: int
    chapter: int
    verse: int
    text: str


def _http_get(url: str) -> bytes:
    import httpx

    r = httpx.get(url, headers={"User-Agent": USER_AGENT}, timeout=30)
    r.raise_for_status()
    return r.content


def _notes(book: int, chapter: int, rows: list[dict]) -> list[ZhNote]:
    return [ZhNote(book, chapter, int(r["segment_code"]), str(r["note_content"])) for r in rows]


def fetch_chapters(chapters: Iterable[tuple[int, int]], cache: Path, *,
                   get: Callable[[str], bytes] | None = None, delay: float = 1.0,
                   log=print) -> dict[tuple[int, int], list[ZhNote]]:
    """The Chinese notes of each chapter: from the cache, or fetched once (one request at a time,
    `delay` seconds after each). A chapter that fails twice is left out and tried again next run."""
    get = get or _http_get
    out: dict[tuple[int, int], list[ZhNote]] = {}
    todo = sorted(set(chapters))
    fetched = 0
    for book, chapter in todo:
        path = cache / "zh" / str(book) / f"{chapter}.json"
        if path.exists():
            out[(book, chapter)] = _notes(book, chapter, json.loads(path.read_text("utf-8")))
            continue
        url = API.format(book=book, chapter=chapter)
        rows = None
        for attempt in range(2):
            try:
                rows = json.loads(get(url))
                break
            except Exception as e:  # network, HTTP or JSON error
                log(f"[footnotes] {book}:{chapter} attempt {attempt + 1} failed: {e}")
            finally:
                if delay:
                    time.sleep(delay)
        if not isinstance(rows, list):
            continue
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(rows, ensure_ascii=False), "utf-8")
        os.replace(tmp, path)
        out[(book, chapter)] = _notes(book, chapter, rows)
        fetched += 1
        if fetched % 50 == 0:
            log(f"[footnotes] fetched {fetched} chapters")
    return out
