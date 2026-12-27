# -*- coding: utf-8 -*-
"""
打開譜庫時先做的整理

打開譜庫視窗、連線對話框或連著譜庫的專案時，讀取之前先把人直接在工作表上加的列整理成程式認得的樣子：
編號留空或跟前面的列重複的補上新編號，作曲家編號欄填的是名稱的換成編號；還沒有場次的演出紀錄（舊版泠靈寫的）依日期與
場地併成場次。由譜庫服務的 open_with 經寫入出口
（services/catalog_writer.py）執行，全部改動在同一個請求裡，沒有要整理的就不寫。
收進與更新給人看的頁由寫入出口接在 tidy 之後，看到的是整理好的內容。

使用範例：
    from services.catalog_opening import tidy
    writer.write(tidy, {}, dict.fromkeys(NUMBERED_SHEETS, WHOLE))
"""
from typing import Collection, Dict, List, Mapping, Sequence

from core.catalog_columns import LackingColumns, lacking_columns, recorded_columns
from core.catalog_constants import (
    CATALOG_FORMAT, CLUB_SETTING_FORMAT, NUMBERED_SHEETS, SHEET_CLUB_SETTINGS, SHEET_COMPOSERS, SHEET_HEADERS, SHEET_PAGE_RECORD,
    SHEET_PIECES,
)
from core.catalog_display import composer_named
from core.catalog_errors import CatalogError, CatalogErrorKind
from core.catalog_models import Composer
from core.catalog_numbering import copied_references, has_content, looks_generated, own_ids
from core.catalog_rows import read_models
from core.concerts import place_in_concerts
from services.catalog_writer import CatalogBatch


def check_format(batch: CatalogBatch) -> None:
    """譜庫目錄的格式比這一版新時丟出 CatalogError：看不懂的地方寫進去會弄壞（社團設定的 CLUB_SETTING_FORMAT）"""
    rows = batch.tables.get(SHEET_CLUB_SETTINGS, [])
    written = next((row[1].strip() for row in rows if len(row) > 1 and row[0].strip() == CLUB_SETTING_FORMAT), "")
    if written.isdigit() and int(written) > CATALOG_FORMAT:
        raise CatalogError(CatalogErrorKind.NEWER, f"{CLUB_SETTING_FORMAT}: {written}")


def check_columns(tables: Mapping[str, Sequence[Sequence[str]]], filled: Mapping[str, Collection[str]], locale: str) -> None:
    """工作表都在、欄都在自己的位置才往下做

    Args:
        tables: 讀到的工作表，連同頁面紀錄與選單
        filled: 這台電腦上次讀到有內容的欄
        locale: 譜庫目錄的欄位語言

    Raises:
        LackingColumns: 少了工作表或欄
    """
    troubles = lacking_columns(tables, recorded_columns(tables.get(SHEET_PAGE_RECORD, [])), filled, locale)
    if troubles:
        raise LackingColumns(troubles)


def tidy(batch: CatalogBatch) -> None:
    """把 batch 讀到的各工作表整理好，改動放進 batch"""
    _link_composers(batch, number_rows(batch, NUMBERED_SHEETS))
    batch.show_changes()
    place_in_concerts(batch)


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
    composers = [composer for composer in read_models(tables.get(SHEET_COMPOSERS, []), SHEET_COMPOSERS, Composer) if composer.id]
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
            tables.setdefault(SHEET_COMPOSERS, [list(headers)]).append([getattr(composer, header, "") for header in headers])
        batch.set(SHEET_PIECES, index + 1, "composer_id", composer.id)
        row[column] = composer.id
