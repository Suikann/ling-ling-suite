# -*- coding: utf-8 -*-
"""
頁上看不懂的那一格，人在泠靈裡看到之後有沒有改過它

看到了才改的，頁上打的字換成新的。改的時候還沒看到的（離線時改的、另一台剛要送的）不換：打的字留在頁上、列出來，不會無聲不見。

使用範例：
    listed = {(cell.spot.cell, cell.typed): state.rows for cell in report.unread}      # 列出來的那一刻，這台電腦的內容
    changed_since(report.unread, listed, state)                                        # 之後在泠靈裡改過的是哪幾格
"""
from typing import Dict, Iterable, Mapping, Set, Tuple

from core.catalog_pages import PAGES, CatalogContent, LinkedText, PageRow
from core.catalog_rows import Rows
from core.catalog_state import CatalogState
from core.catalog_take_in_report import UnreadCell

# 哪一頁的哪一格（PageSpot.cell）
Cell = Tuple[str, str, str]


def changed_since(cells: Iterable[UnreadCell], listed: Mapping[Tuple[Cell, str], Rows], state: CatalogState) -> Set[Cell]:
    """這幾格裡，列出來之後又在泠靈裡改過的

    Args:
        cells: 看不懂的每一格
        listed: 列出來過的（哪一格，打了什麼）→ 第一次列出來時這台電腦的內容
        state: 這台電腦現在的
    """
    found: Set[Cell] = set()
    known: Dict[Tuple[int, str], Dict[str, PageRow]] = {}

    def shown(rows: Rows, page_title: str, row_id: str, key: str) -> LinkedText:
        """照這份內容，頁上的那一格該寫什麼；沒有那一列時是空白"""
        place = id(rows), page_title
        if place not in known:
            page = next(page for page in PAGES if page.title == page_title)
            known[place] = {row.id: row for row in page.rows(CatalogContent(CatalogState(state.locale, rows).tables(), state.locale))}
        row = known[place].get(row_id)
        return LinkedText() if row is None else row.cells[key]
    for each in cells:
        before = listed.get((each.spot.cell, each.typed))
        if before is not None and before is not state.rows and shown(before, *each.spot.cell) != shown(state.rows, *each.spot.cell):
            found.add(each.spot.cell)
    return found
