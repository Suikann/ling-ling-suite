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
from typing import Collection, Dict, Iterable, List, Mapping, Sequence, Tuple, Type, TypeVar

from core.catalog_constants import CORE_SETTINGS, SHEET_CLUB_SETTINGS, SHEET_HEADERS
from core.catalog_numbering import has_content, is_numbered, row_ids

T = TypeVar("T")

# 一列：欄位鍵 → 文字；一份內容（core/catalog_state.py）：工作表 → 編號 → 那一列
Row = Mapping[str, str]
Rows = Mapping[str, Mapping[str, Row]]


def as_model(row: Row, model_class: Type[T]) -> T:
    """一列換成資料模型（只取模型有的欄）"""
    return model_class(**{each.name: row[each.name] for each in fields(model_class) if each.name in row})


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


def models_where(
    rows: Sequence[Sequence[str]], sheet: str, model_class: Type[T], column: str, values: Collection[str],
) -> List[Tuple[int, T]]:
    """numbered_models，只要 column 是 values 其中一個的列：先看那一欄再轉，一張幾百列、只找一列時不必每一列都轉"""
    place = SHEET_HEADERS[sheet].index(column)
    ids = row_ids(rows, sheet)
    chosen = [
        index for index, row in enumerate(rows) if index > 0 and has_content(row)
        and (ids[index] if place == 0 else row[place] if place < len(row) else "") in values
    ]
    names = [(name, i) for i, name in enumerate(SHEET_HEADERS[sheet]) if i > 0 and name in {each.name for each in fields(model_class)}]
    return [
        (index + 1, model_class(id=ids[index], **{name: rows[index][i] if i < len(rows[index]) else "" for name, i in names}))
        for index in chosen
    ]


def read_models(rows: Sequence[Sequence[str]], sheet: str, model_class: Type[T]) -> List[T]:
    """把工作表讀到的列轉成資料模型；標題列與空列略過"""
    return [model for _, model in numbered_models(rows, sheet, model_class)]


def as_model(row: Row, model_class: Type[T]) -> T:
    """一列換成資料模型（只取模型有的欄）"""
    return model_class(**{each.name: row[each.name] for each in fields(model_class) if each.name in row})


def read_records(rows: Sequence[Sequence[str]], sheet: str) -> List[Dict[str, str]]:
    """把工作表讀到的列轉成欄位名稱對值；標題列與空列略過"""
    return [record for _, record in numbered_records(rows, sheet)]


def shared(rows: Rows, others: Rows) -> Rows:
    """跟 rows 一樣的另一份，內容跟 others 相同的列換成 others 的那一個：之後比兩份時，不必一格一格看"""
    return {
        sheet: {row_id: other if (other := others[sheet].get(row_id)) == row else row for row_id, row in found.items()}
        for sheet, found in rows.items()
    }


def row_id_of(row: Row) -> str:
    """譜庫核心留著的一列以什麼當編號：編號欄；社團設定的是鍵"""
    return row["id"] if "id" in row else row[SHEET_HEADERS[SHEET_CLUB_SETTINGS][0]]


def core_records(rows: Sequence[Sequence[str]], sheet: str) -> Dict[str, Tuple[int, Dict[str, str]]]:
    """譜庫核心留著的每一列（CORE_SHEETS）：編號 → 從 1 起算的列號與那一列

    還沒有自己編號的不在裡面。社團設定以鍵當編號，只留 CORE_SETTINGS 的；同一個鍵有好幾列時是最前面的，跟讀設定的規則一樣。
    """
    column = SHEET_HEADERS[sheet][0]
    found: Dict[str, Tuple[int, Dict[str, str]]] = {}
    for number, record in numbered_records(rows, sheet):
        row_id = record[column]
        if sheet == SHEET_CLUB_SETTINGS:
            row_id = record[column] = row_id.strip()
            if row_id not in CORE_SETTINGS:
                continue
        elif not is_numbered(row_id):
            continue
        found.setdefault(row_id, (number, record))
    return found
def model_of(row: Row, model_class: Type[T]) -> T:
    """譜庫內容的一列換成資料模型（只取模型有的欄）"""
    return model_class(**{each.name: row[each.name] for each in fields(model_class) if each.name in row})


def models_of(rows: Iterable[Row], model_class: Type[T]) -> List[T]:
    """譜庫內容的每一列換成資料模型"""
    return [model_of(row, model_class) for row in rows]
