# -*- coding: utf-8 -*-
"""
看譜的規則：線要加深多少，與總譜從哪一頁開始有樂譜

數字是看過真的譜定的（規格 #155〈看譜與切譜〉）：縮得越小，五線譜的線越淡，把灰的加深一點，放大以後不加；十一份總譜量下來，
封面最多 6 條橫貫線，有樂譜的頁至少 25 條。

使用範例：
    page.gamma_with(line_depth(wide / page.rect.width))
    first_music(count_long_lines(gray, wide) for gray, wide in pages)
"""
from itertools import islice
from typing import Iterable

# 以每點幾個像素計：到 _FAINT 為止都用 _DEEPEST，放大到 _CLEAR 就不加深
_FAINT, _CLEAR, _DEEPEST = 1.0, 2.2, 1.6
# 找封面時一頁畫多寬（像素）；多暗算黑、黑的超過多寬算一條橫貫線；前幾頁裡找，幾條以上算有樂譜
COVER_PAGE_WIDTH = 900
_DARK = 225
_LONG = 0.45
_COVER_PAGES = 8
_MUSIC_LINES = 20

_BLACK = bytes(value < _DARK for value in range(256))


def line_depth(scale: float) -> float:
    """這個大小下灰的要加深多少（gamma）；1 是照原樣

    Args:
        scale: 一點畫成幾個像素
    """
    faded = min(1.0, max(0.0, (scale - _FAINT) / (_CLEAR - _FAINT)))
    return _DEEPEST - (_DEEPEST - 1) * faded


def count_long_lines(gray: bytes, wide: int) -> int:
    """一頁有幾條橫貫的線；上下兩列合起來看，稍微歪的也算得到，相連的幾列是同一條

    Args:
        gray: 灰階的像素，由左到右、由上到下
        wide: 一列有幾個像素
    """
    rows = [int.from_bytes(gray[start:start + wide].translate(_BLACK), "big") for start in range(0, len(gray), wide)]
    count, inside = 0, False
    for above, below in zip(rows, rows[1:]):
        long = (above | below).bit_count() > wide * _LONG
        count += long and not inside
        inside = long
    return count


def first_music(lines: Iterable[int]) -> int:
    """第一頁有樂譜的是第幾頁（從 0 起算）；前幾頁都看不出來時是第一頁

    Args:
        lines: 每一頁有幾條橫貫的線；找到了就不再往下看
    """
    return next((number for number, count in enumerate(islice(lines, _COVER_PAGES)) if count >= _MUSIC_LINES), 0)
