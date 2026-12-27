# -*- coding: utf-8 -*-
"""
看譜的規則：線要加深多少，總譜從哪一頁開始有樂譜，與一頁的第一行五線譜在哪裡

數字是看過真的譜定的（規格 #155〈看譜與切譜〉）：縮得越小，五線譜的線越淡，把灰的加深一點，放大以後不加；十一份總譜量下來，
封面最多 6 條橫貫線，有樂譜的頁至少 25 條。

使用範例：
    page.gamma_with(line_depth(wide / page.rect.width))
    start = next((page for page in range(COVER_PAGES) if has_music(gray_of(page), COVER_PAGE_WIDTH)), 0)
    top = head_top(first_staff(gray_of(page), HEAD_PAGE_WIDTH), page_height, strip_height)
"""
from typing import List, Optional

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


# --- 頁首：切譜時一頁只看第一行五線譜那一帶，聲部名稱就印在它上面或左邊 ---

# 找第一行五線譜時一頁畫多寬（像素）、看頁面上面多少（高的比例）
HEAD_PAGE_WIDTH = 900
HEAD_SEARCH = 0.55
# 只看頁首時一條的高是頁寬的幾倍；五線譜在條子裡多低的地方，與找不到五線譜（封面、空白頁、簡譜）時當成在頁面多低的地方
HEAD_TALL = 0.22
_STAFF_IN_HEAD = 0.8
_NO_STAFF = 0.2
# 頁面由左到右分幾段各自找，譜掃歪了，一段裡的線還是平的；幾段都看到才算，曲名的底線、章與框線不會每一段都有
_BANDS, _BANDS_SEEN = (0.10, 0.28, 0.46, 0.64, 0.82), 2
_BAND_WIDTH = 0.16
# 一段裡黑的占多少算一條線；一行至少看得到幾條（掃描會斷一條）；兩條線最遠隔多少（頁寬的比例）
_LINE, _STAFF_LINES, _WIDEST_GAP = 0.6, 4, 0.03
# 比紙暗多少算黑：紙不一定是白的
_DARKER = 0.82


def first_staff(gray: bytes, wide: int) -> Optional[int]:
    """第一行五線譜最上面那條線在第幾列；沒有五線譜時為 None

    五線譜是間隔一樣的幾條橫線：曲名底線、框線、章都不是，所以封面與空白頁找不到。

    Args:
        gray: 灰階的像素，由左到右、由上到下
        wide: 一列有幾個像素
    """
    sample = sorted(gray[::101])
    if not sample:
        return None
    limit = sample[len(sample) // 2] * _DARKER
    black = bytes(value < limit for value in range(256))
    rows = [gray[start:start + wide].translate(black) for start in range(0, len(gray), wide)]
    found = (_staff_in(rows, int(wide * band), int(wide * _BAND_WIDTH), wide) for band in _BANDS)
    tops = sorted(top for top in found if top is not None)
    # 譜歪的時候各段看到的高度差一點；差很多的是別行
    near = wide * _WIDEST_GAP * 2
    return next((top for place, top in enumerate(tops) if sum(other - top <= near for other in tops[place:]) >= _BANDS_SEEN), None)


def _staff_in(rows: List[bytes], left: int, across: int, wide: int) -> Optional[int]:
    """一段裡第一行五線譜最上面那條線在第幾列；沒有時為 None

    Args:
        rows: 每一列，黑的是 1
        left: 這一段從哪裡開始（像素）
        across: 這一段多寬
        wide: 一頁多寬
    """
    inks = [int.from_bytes(row[left:left + across], "big") for row in rows]
    counts = [(above | below).bit_count() for above, below in zip(inks, inks[1:])]  # 稍微歪的、斷斷續續的，上下兩列合起來看
    lines, start = [], None  # 每一條線在第幾列（粗的取中間）
    for number, count in enumerate((*counts, 0)):
        if count > across * _LINE:
            start = number if start is None else start
        elif start is not None:
            lines.append((start + number - 1) / 2)
            start = None
    for place, (top, below) in enumerate(zip(lines, lines[1:])):
        gap = below - top
        if gap <= wide * _WIDEST_GAP:
            slack = max(1.0, gap * 0.25)
            seen = sum(any(abs(line - top - gap * step) <= slack for line in lines[place:]) for step in range(5))
            if seen >= _STAFF_LINES:
                return round(top)
    return None


def head_top(staff: Optional[float], tall: float, strip: float) -> float:
    """只看頁首時，條子從頁面多高的地方開始；單位跟 tall 一樣

    Args:
        staff: 第一行五線譜在哪裡；沒有時為 None
        tall: 頁面多高
        strip: 條子多高
    """
    return min(max(0.0, (tall * _NO_STAFF if staff is None else staff) - strip * _STAFF_IN_HEAD), max(0.0, tall - strip))
