# -*- coding: utf-8 -*-
"""
打開譜庫時先做的整理

打開譜庫視窗、連線對話框或連著譜庫的專案時，讀取之前先把人直接在工作表上加的列整理成程式認得的樣子：
編號留空或跟前面的列重複的補上新編號，作曲家編號欄填的是名稱的換成編號。由譜庫服務的 tidy_on_open 經寫入出口
（services/catalog_writer.py）執行，全部改動在同一個請求裡，沒有要整理的就不寫。
之後打開時要一起做的事接在 tidy 後面，看著它交回的、整理好的各工作表決定。

使用範例：
    from services.catalog_opening import tidy
    writer.write(tidy, {}, dict.fromkeys(NUMBERED_SHEETS, WHOLE))
"""
from typing import Dict, List, Sequence

from core.catalog_constants import NUMBERED_SHEETS, SHEET_COMPOSERS, SHEET_HEADERS, SHEET_PIECES
from core.catalog_display import composer_named
from core.catalog_models import Composer
from core.catalog_numbering import copied_references, has_content, looks_generated, own_ids
from services.catalog_writer import CatalogBatch


def tidy(batch: CatalogBatch) -> Dict[str, List[List[str]]]:
    """把 batch 讀到的各工作表整理好，改動放進 batch

    Returns:
        整理好的各工作表（含標題列），列號跟讀到的相同，這次新增的列接在後面；還沒建立的不在裡面
    """
    tables = number_rows(batch, NUMBERED_SHEETS)
    _link_composers(batch, tables)
    return tables


def number_rows(batch: CatalogBatch, sheets: Sequence[str]) -> Dict[str, List[List[str]]]:
    """替 sheets 裡沒有自己編號的列（留空，或跟前面的列重複）補上新編號，改動放進 batch

    Args:
        batch: 讀到 sheets 全部欄的一次寫入
        sheets: 要補的工作表

    Returns:
        補好編號的各工作表（含標題列），列號跟讀到的相同；還沒建立的不在裡面
    """
    tables = {}
    for sheet in sheets:
        if sheet not in batch.tables:
            continue
        headers = SHEET_HEADERS[sheet]
        rows = [row + [""] * (len(headers) - len(row)) for row in batch.tables[sheet]]
        originals: Dict[str, List[str]] = {}
        for index, own in enumerate(own_ids(rows)):
            row = rows[index]
            if own:
                originals[own] = row
            if index == 0 or own or not has_content(row):
                continue
            changes = {"id": batch.new_id(sheet)}
            if row[0] in originals:
                original = dict(zip(headers, originals[row[0]]))
                changes.update(dict.fromkeys(copied_references(sheet, dict(zip(headers, row)), original), ""))
            for column, value in changes.items():
                batch.set(sheet, index + 1, column, value)
                row[headers.index(column)] = value
        tables[sheet] = rows
    return tables


def _link_composers(batch: CatalogBatch, tables: Dict[str, List[List[str]]]) -> None:
    """作曲家編號欄填的是名稱的曲目，換成那位作曲家的編號；還沒有這位就新增，改動放進 batch 與 tables

    已經不在作曲家工作表的編號（looks_generated）不當成名稱，留著不動。

    Args:
        batch: 讀到曲目與作曲家的一次寫入
        tables: 補好編號的各工作表（number_rows）
    """
    headers = SHEET_HEADERS[SHEET_COMPOSERS]
    composers = [Composer(**dict(zip(headers, row))) for row in tables.get(SHEET_COMPOSERS, [])[1:] if row[0]]
    known = {composer.id for composer in composers}
    column = SHEET_HEADERS[SHEET_PIECES].index("composer_id")
    for index, row in enumerate(tables.get(SHEET_PIECES, [])):
        name = row[column].strip()
        if index == 0 or not name or name in known or looks_generated(name):
            continue
        composer = composer_named(name, composers)
        if composer is None:
            composer = Composer(id=batch.add(SHEET_COMPOSERS, {"name": name}), name=name)
            composers.append(composer)
            tables.setdefault(SHEET_COMPOSERS, [list(headers)]).append([getattr(composer, header) for header in headers])
        batch.set(SHEET_PIECES, index + 1, "composer_id", composer.id)
        row[column] = composer.id
