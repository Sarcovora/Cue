"""Traditional (Taiwan) -> Simplified conversion and Chinese numerals."""
from __future__ import annotations

from functools import lru_cache

try:
    from opencc import OpenCC  # opencc-python-reimplemented (pure Python, works on Mac/Windows)

    _TW2SP = OpenCC("tw2sp")   # Taiwan standard -> Simplified, with mainland phrase substitutions
    _T2S = OpenCC("t2s")       # plain character conversion (used for proper names)
except Exception as e:  # pragma: no cover
    print(f"[chinese] OpenCC unavailable ({e}); Simplified output will equal Traditional")
    _TW2SP = _T2S = None


@lru_cache(maxsize=4096)
def tw2sp(text: str) -> str:
    return _TW2SP.convert(text) if (_TW2SP and text) else text


@lru_cache(maxsize=4096)
def t2s(text: str) -> str:
    return _T2S.convert(text) if (_T2S and text) else text


_DIGITS = "零一二三四五六七八九"


def to_cn(n: int) -> str:
    """1..999 to spoken Chinese numerals, e.g. 16 -> 十六, 119 -> 一百一十九, 105 -> 一百零五."""
    if n < 0 or n > 999:
        return str(n)
    if n < 10:
        return _DIGITS[n]
    if n < 20:
        return "十" + (_DIGITS[n % 10] if n % 10 else "")
    if n < 100:
        return _DIGITS[n // 10] + "十" + (_DIGITS[n % 10] if n % 10 else "")
    h, r = divmod(n, 100)
    head = _DIGITS[h] + "百"
    if r == 0:
        return head
    if r < 10:
        return head + "零" + _DIGITS[r]
    if r < 20:
        return head + "一十" + (_DIGITS[r % 10] if r % 10 else "")
    return head + to_cn(r)
