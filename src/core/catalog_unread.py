# -*- coding: utf-8 -*-
"""
頁上看不懂的那一格，人在泠靈裡看到之後有沒有改過它

看到了才改的，頁上打的字換成新的。改的時候還沒看到的（離線時改的、另一台剛要送的）不換：打的字留在頁上、列出來，不會無聲不見。
只看人改的：頁上的時長是每個樂章加起來的，從別台收進另一個樂章也會變，那不是這裡的人改了這一格。

使用範例：
    seen = still_listed({}, report.unread)                      # 列出來了
    seen = with_edit(seen, before.rows, after.rows)             # 人改了一次，不管改什麼
    changed_since(report.unread, seen, state.locale)            # 之後改到的是哪幾格
"""
from typing import Dict, Iterable, Mapping, Set, Tuple

from core.catalog_pages import PAGES, CatalogContent, LinkedText, PageRow
from core.catalog_rows import Rows
from core.catalog_state import CatalogState
from core.catalog_take_in_report import UnreadCell

# 哪一頁的哪一格（PageSpot.cell）
Cell = Tuple[str, str, str]
# 列出來過的（哪一格，打了什麼）→ 之後人改的每一段：（改之前的內容，改之後的）；連著改的併成一段
Seen = Mapping[Tuple[Cell, str], Tuple[Tuple[Rows, Rows], ...]]
# 每一格最多記幾段：看不懂的字可能放好幾天，一段是整份內容。忘掉早就送過的，頂多是字還留在頁上
_KEPT = 8


def still_listed(seen: Seen, cells: Iterable[UnreadCell]) -> Seen:
    """現在列著的是這些：不再列的不必記，新列出來的從現在起記

    Args:
        seen: 原本記著的
        cells: 現在列著的
    """
    return {key: seen.get(key, ()) for key in ((each.spot.cell, each.typed) for each in cells)}


def with_edit(seen: Seen, before: Rows, after: Rows) -> Seen:
    """人又改了一次；只記下改之前與之後，改到哪一格等要送的時候才看

    Args:
        seen: 原本記著的
        before: 改之前的內容
        after: 改之後的
    """
    return {
        key: (*edits[:-1], (edits[-1][0], after)) if edits and edits[-1][1] is before else (*edits, (before, after))[-_KEPT:]
        for key, edits in seen.items()
    }


def changed_since(cells: Iterable[UnreadCell], seen: Seen, locale: str) -> Set[Cell]:
    """這幾格裡，列出來之後人在泠靈裡改過的

    Args:
        cells: 看不懂的每一格
        seen: 記著的
        locale: 譜庫目錄的欄位語言
    """
    known: Dict[Tuple[int, str], Dict[str, PageRow]] = {}

    def shown(rows: Rows, page_title: str, row_id: str, key: str) -> LinkedText:
        """照這份內容，頁上的那一格該寫什麼；沒有那一列時是空白"""
        place = id(rows), page_title
        if place not in known:
            page = next(page for page in PAGES if page.title == page_title)
            known[place] = {row.id: row for row in page.rows(CatalogContent(CatalogState(locale, rows).tables(), locale))}
        row = known[place].get(row_id)
        return LinkedText() if row is None else row.cells[key]
    return {
        each.spot.cell for each in cells
        if any(shown(before, *each.spot.cell) != shown(after, *each.spot.cell) for before, after in seen.get((each.spot.cell, each.typed), ()))
    }
