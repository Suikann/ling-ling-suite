# -*- coding: utf-8 -*-
"""
看譜的規則：線要加深多少，與總譜從哪一頁開始有樂譜

數字是看過真的譜定的（規格 #155〈看譜與切譜〉）：縮得越小，五線譜的線越淡，把灰的加深一點，放大以後不加；十一份總譜量下來，
封面最多 6 條橫貫線，有樂譜的頁至少 25 條。

使用範例：
    page.gamma_with(line_depth(wide / page.rect.width))
    start = next((page for page in range(COVER_PAGES) if has_music(gray_of(page), COVER_PAGE_WIDTH)), 0)
"""
# 以每點幾個像素計：到 _FAINT 為止都用 _DEEPEST，放大到 _CLEAR 就不加深
_FAINT, _CLEAR, _DEEPEST = 1.0, 2.2, 1.6
# 總譜在前幾頁裡找第一頁有樂譜的，找的時候一頁畫多寬（像素）
COVER_PAGES = 8
COVER_PAGE_WIDTH = 900
# 多暗算黑、黑的超過多寬算一條橫貫線，幾條以上算有樂譜
_DARK = 225
_LONG = 0.45
_MUSIC_LINES = 20

_BLACK = bytes(value < _DARK for value in range(256))


def line_depth(scale: float) -> float:
    """這個大小下灰的要加深多少（gamma）；1 是照原樣

    Args:
        scale: 一點畫成幾個像素
    """
    faded = min(1.0, max(0.0, (scale - _FAINT) / (_CLEAR - _FAINT)))
    return _DEEPEST - (_DEEPEST - 1) * faded


def has_music(gray: bytes, wide: int) -> bool:
    """這一頁有沒有樂譜，不是封面：數有幾條橫貫的線；上下兩列合起來看，稍微歪的也算得到，相連的幾列是同一條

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
    return count >= _MUSIC_LINES
