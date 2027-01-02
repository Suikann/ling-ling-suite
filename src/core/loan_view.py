# -*- coding: utf-8 -*-
"""
外借紀錄的檢視：某一刻的，每個版本借出過的與借過的每一個名字；改的規則在 core/loans.py

使用範例：
    view.loans.of("e1")[0].borrower    # "某某高中國樂社"
    view.loans.borrowers               # ("某某高中國樂社", "某某大學國樂社")
"""
from dataclasses import dataclass
from datetime import date
from functools import cached_property
from typing import Dict, Iterable, List, Tuple

from core.catalog_constants import SHEET_EDITIONS, SHEET_LOANS
from core.catalog_display import text_key
from core.catalog_rows import Row, Rows
from core.typed_date import day_of


@dataclass(frozen=True)
class LoanEntry:
    """借出過的一筆

    Attributes:
        id: 外借紀錄的編號
        date: 哪一天，照存著的寫法；沒有寫的是空字串
        borrower: 借給誰
        items: 給了什麼
        notes: 備註；人在試算表上寫的
        edition: 版本已經刪掉的（LoansView.gone），那個版本那時叫什麼；沒有名稱的是空字串
    """
    id: str
    date: str
    borrower: str
    items: str = ""
    notes: str = ""
    edition: str = ""


class LoansView:
    """某一刻的外借紀錄"""

    def __init__(self, rows: Rows):
        """
        Args:
            rows: 譜庫的每一列
        """
        self._rows = rows

    def of(self, edition_id: str) -> Tuple[LoanEntry, ...]:
        """一個版本借出過的，新的在前；沒有寫日期的在最後，同一天的後記的在前"""
        return self._of.get(edition_id, ())

    def gone(self, piece_id: str) -> Tuple[LoanEntry, ...]:
        """一首刪掉的版本借出過的，先後同 of；那一首還在，看得到它借出過"""
        return self._gone.get(piece_id, ())

    @cached_property
    def borrowers(self) -> Tuple[str, ...]:
        """借過的每一個名字，最近的在前"""
        found: Dict[str, str] = {}
        for each in _newest_first(self._rows[SHEET_LOANS].values()):
            if each.borrower:
                found.setdefault(text_key(each.borrower), each.borrower)
        return tuple(found.values())

    @cached_property
    def _gone(self) -> Dict[str, Tuple[LoanEntry, ...]]:
        """曲目 → 刪掉的版本借出過的"""
        found: Dict[str, List[Row]] = {}
        for row in self._rows[SHEET_LOANS].values():
            if row["piece_id"] and row["edition_id"] not in self._rows[SHEET_EDITIONS]:
                found.setdefault(row["piece_id"], []).append(row)
        return {piece_id: _newest_first(listed) for piece_id, listed in found.items()}

    @cached_property
    def _of(self) -> Dict[str, Tuple[LoanEntry, ...]]:
        """版本 → 借出過的"""
        found: Dict[str, List[Row]] = {}
        for row in self._rows[SHEET_LOANS].values():
            found.setdefault(row["edition_id"], []).append(row)
        return {edition_id: _newest_first(listed) for edition_id, listed in found.items()}


def _newest_first(rows: Iterable[Row]) -> Tuple[LoanEntry, ...]:
    """照日期排；rows 依記下的先後"""
    def when(numbered: Tuple[int, Row]) -> Tuple[date, int]:
        """哪一天，同一天的看第幾個記的"""
        number, row = numbered
        return day_of(row["date"]) or date.min, number
    return tuple(
        LoanEntry(*(row[key].strip() for key in ("id", "date", "borrower", "items", "notes", "edition_title")))
        for _number, row in sorted(enumerate(rows), key=when, reverse=True)
    )
