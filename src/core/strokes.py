# -*- coding: utf-8 -*-
"""
曲名與人名依筆畫排：筆畫少的在前，同樣筆畫的照部首；第一個字相同時比下一個字

標點與空白不算。英文字母與數字排在漢字前面；查不到筆畫的漢字排在最後。筆畫照台灣的寫法（core/stroke_table.py），
不靠系統，每台電腦排出來都一樣。

使用範例：
    from core.strokes import stroke_key
    sorted(["春天", "《四季》", "十面埋伏"], key=stroke_key)    # 十面埋伏、《四季》、春天
"""
import unicodedata
from typing import Tuple

from core.stroke_table import DIGITS, FIRST, STROKES

# 查不到筆畫的漢字當成這麼多畫：比每一個查得到的都多
_UNKNOWN = len(DIGITS)

StrokeKey = Tuple[Tuple[int, str], ...]


def stroke_key(words: str) -> StrokeKey:
    """排序的鍵：每個字的（筆畫，字）；同樣筆畫的字，Unicode 的順序就是部首的順序"""
    return tuple((_strokes(char), char) for char in unicodedata.normalize("NFKC", words).casefold() if char.isalnum())


def _strokes(char: str) -> int:
    """一個字幾畫；不是漢字時是 0"""
    place = ord(char) - FIRST
    if 0 <= place < len(STROKES):
        return DIGITS.index(STROKES[place]) or _UNKNOWN
    return _UNKNOWN if unicodedata.name(char, "").startswith("CJK ") else 0
