# -*- coding: utf-8 -*-
"""
把譜庫工作表讀到的列轉成資料模型

工作表的一列是照 SHEET_HEADERS 欄位順序的文字，結尾的空格不一定讀得到；這裡依欄位位置轉成欄位名稱對值或
core/catalog_models.py 的資料模型，標題列與空列略過。沒有自己編號的列的 id 是暫時的編號（core/catalog_numbering.py）。

使用範例：
    from core.catalog_rows import numbered_models, read_models
    pieces = read_models(rows, SHEET_PIECES, Piece)
    for row, part in numbered_models(rows, SHEET_PARTS, Part): ...   # row 是從 1 起算的列號
"""
from dataclasses import fields
from typing import Dict, List, Mapping, Sequence, Tuple, Type, TypeVar

from core.catalog_constants import SHEET_HEADERS
from core.catalog_numbering import has_content, row_ids

T = TypeVar("T")

# 一列：欄位鍵 → 文字；一份內容（core/catalog_state.py）：工作表 → 編號 → 那一列
Row = Mapping[str, str]
Rows = Mapping[str, Mapping[str, Row]]


def numbered_records(rows: Sequence[Sequence[str]], sheet: str) -> List[Tuple[int, Dict[str, str]]]:
    """把工作表讀到的列（含標題列）依程式的欄位常數轉成欄位名稱對值，連同從 1 起算的列號；標題列與空列略過

    沒有自己編號的列（留空，或跟前面的列重複）的 id 是暫時的編號（core/catalog_numbering.py），不會跟別的列混在一起。
    其他列轉資料模型的寫法都從這裡來。
    """
    headers = SHEET_HEADERS[sheet]
    ids = row_ids(rows, sheet)
    return [
        (index + 1, {
            header: (row[i] if i < len(row) else "") for i, header in enumerate(headers)
        } | {headers[0]: ids[index]})
        for index, row in enumerate(rows) if index > 0 and has_content(row)
    ]


def numbered_models(rows: Sequence[Sequence[str]], sheet: str, model_class: Type[T]) -> List[Tuple[int, T]]:
    """把工作表讀到的列轉成資料模型（只取模型有的欄位），連同從 1 起算的列號；標題列與空列略過"""
    names = {f.name for f in fields(model_class)}
    return [
        (row, model_class(**{name: value for name, value in record.items() if name in names}))
        for row, record in numbered_records(rows, sheet)
    ]


def read_models(rows: Sequence[Sequence[str]], sheet: str, model_class: Type[T]) -> List[T]:
    """把工作表讀到的列轉成資料模型；標題列與空列略過"""
    return [model for _, model in numbered_models(rows, sheet, model_class)]


def read_records(rows: Sequence[Sequence[str]], sheet: str) -> List[Dict[str, str]]:
    """把工作表讀到的列轉成欄位名稱對值；標題列與空列略過"""
    return [record for _, record in numbered_records(rows, sheet)]


def shared(rows: Rows, others: Rows) -> Rows:
    """跟 rows 一樣的另一份，內容跟 others 相同的列換成 others 的那一個：之後比兩份時，不必一格一格看"""
    return {
        sheet: {row_id: other if (other := others[sheet].get(row_id)) == row else row for row_id, row in found.items()}
        for sheet, found in rows.items()
    }
