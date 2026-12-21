# -*- coding: utf-8 -*-
"""
一次寫入譜庫的改動放在哪裡

core/ 的規則（時長怎麼寫、收進）把要改的格子與新增的列放進 SheetEdits，不管怎麼送出；實作是寫入出口的
CatalogBatch（services/catalog_writer.py），全部改動在一個請求裡送出。

使用範例：
    from core.catalog_edits import SheetEdits
    def rename(edits: SheetEdits, row: int) -> None:
        edits.set(SHEET_PIECES, row, "title", "春江花月夜")
"""
from typing import Dict, List, Mapping, Protocol


class SheetEdits(Protocol):
    """一次寫入：看著讀到的內容放進要改的格子、新增與刪掉的列

    Attributes:
        tables: 各工作表的列（含標題列），第 i 個是第 i + 1 列；還沒建立的不在裡面
        locale: 譜庫目錄的欄位語言
    """
    tables: Dict[str, List[List[str]]]
    locale: str

    def set(self, sheet: str, row: int, column: str, value: str) -> None:
        """改一格，列號以 tables 為準"""

    def add(self, sheet: str, record: Mapping[str, str]) -> str:
        """新增一列，回傳它的 ID；id 沒給時新抽一個"""

    def delete(self, sheet: str, row: int) -> None:
        """刪掉一列，列號以 tables 為準；其他列的列號不變"""

    def new_id(self, sheet: str) -> str:
        """抽一個在 sheet 沒用過的 ID（之後以 add 給，沒用到也無妨）"""

    def show_changes(self) -> None:
        """讓 tables 反映已經放進來的改動；新增的列接在後面，刪掉的留下空的一列，列號不變，之後照樣可以改"""
