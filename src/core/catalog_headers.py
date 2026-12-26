# -*- coding: utf-8 -*-
"""
譜庫標題列的語言與欄位字母

譜庫各工作表第一列的欄名可以是中文或英文（core/catalog_constants.py 的 SHEET_HEADER_NAMES_ZH；英文就是
SHEET_HEADERS 的欄位鍵）。程式照欄位位置讀寫、不看標題文字，所以語言只影響試算表上看到的欄名。
新建譜庫時跟著當下的介面語言；之後補欄或新建工作表沿用譜庫已有的語言，不混用；譜庫設定的欄位語言選單可整份改寫。
語言從標題列的第一欄認：是 id 為英文，其他為中文。社團設定兩種語言的標題列相同，不算進譜庫的語言。

使用範例：
    from core.catalog_headers import header_row, header_locale, tables_locale, catalog_header_locale
    row = header_row(SHEET_PARTS, LOCALE_ZH_TW)          # ["編號", "版本編號", ...]
    locale = header_locale(SHEET_PARTS, rows[0])          # 這張表現在的語言；沒有標題列時為 None
    locale = tables_locale({sheet: rows})                 # 讀到的工作表裡第一張認得出語言的；都認不出時為 None
    catalog = catalog_header_locale({sheet: rows[0]})     # 各表一致時的語言；不一致或認不出時為 None
    in_language(("曲名", "Title"), locale)                # 兩種語言各寫一個的，挑出這個語言的
    column_letter(3)                                      # "D"
"""
from typing import List, Mapping, Optional, Sequence, Tuple, TypeVar

from core.catalog_constants import SHEET_HEADER_NAMES_ZH, SHEET_HEADERS
from core.constants import LOCALE_EN, LOCALE_ZH_TW

T = TypeVar("T")


def in_language(texts: Tuple[T, T], locale: str) -> T:
    """（中文，英文）兩種寫法裡，locale 這個欄位語言的那一個"""
    return texts[1] if locale == LOCALE_EN else texts[0]


def other_language(locale: str) -> str:
    """另一種欄位語言"""
    return in_language((LOCALE_EN, LOCALE_ZH_TW), locale)


def column_letter(index: int) -> str:
    """從 0 起算的欄號轉成欄位字母（0 → A、26 → AA）"""
    letters = ""
    index += 1
    while index:
        index, remainder = divmod(index - 1, 26)
        letters = chr(ord("A") + remainder) + letters
    return letters


def localized_sheets() -> List[str]:
    """標題列分中英文的工作表，依 SHEET_HEADERS 的順序"""
    return [sheet for sheet in SHEET_HEADERS if sheet in SHEET_HEADER_NAMES_ZH]


def header_row(sheet: str, locale: str) -> List[str]:
    """一張工作表依語言寫成的完整標題列

    Args:
        sheet: 工作表名稱
        locale: 語言代碼（LOCALE_ZH_TW 或 LOCALE_EN）

    Returns:
        依 SHEET_HEADERS 欄位順序的欄名；不分語言的工作表兩種語言相同
    """
    keys = SHEET_HEADERS[sheet]
    names = SHEET_HEADER_NAMES_ZH.get(sheet)
    if locale != LOCALE_ZH_TW or names is None:
        return list(keys)
    return [names[key] for key in keys]


def header_locale(sheet: str, row: Sequence[str]) -> Optional[str]:
    """從工作表現有的標題列認出語言：第一欄是 id 為英文，其他為中文；第一欄被改成別的字時看其他欄

    Args:
        sheet: 工作表名稱
        row: 工作表的第一列（可能是空的）

    Returns:
        語言代碼；第一欄空白、沒有標題列，或是不分語言的工作表時為 None
    """
    if sheet not in SHEET_HEADER_NAMES_ZH or not row or not row[0].strip():
        return None
    names = SHEET_HEADER_NAMES_ZH[sheet]
    first = next((name.strip() for name in row if name.strip() in names or name.strip() in names.values()), "")
    return LOCALE_EN if first in names else LOCALE_ZH_TW


def tables_locale(tables: Mapping[str, Sequence[Sequence[str]]]) -> Optional[str]:
    """讀到的各工作表（含標題列）裡第一張認得出語言的標題列的語言；都認不出時為 None"""
    found = (header_locale(sheet, rows[0]) for sheet, rows in tables.items() if rows)
    return next((locale for locale in found if locale), None)


def catalog_header_locale(first_rows: Mapping[str, Sequence[str]]) -> Optional[str]:
    """整份譜庫的標題語言：認得出語言的工作表都一致時的那個語言

    Args:
        first_rows: 各工作表的第一列

    Returns:
        語言代碼；各表不一致或都認不出時為 None
    """
    found = {header_locale(sheet, row) for sheet, row in first_rows.items()} - {None}
    return found.pop() if len(found) == 1 else None
