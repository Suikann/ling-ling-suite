# -*- coding: utf-8 -*-
"""
這台電腦上一整份譜庫的內容，與它存成檔案的樣子

內容的形狀就是譜庫目錄裡程式用的工作表（core/catalog_constants.py 的 NUMBERED_SHEETS）：工作表 → 編號 → 欄位鍵 → 文字，
保留列的先後，值全是文字。吃工作表列的規則（CatalogContent、add_editions 等）以 tables 換成列就能直接用，跟 Google 上的
那份比對時也是同一個形狀。

內容一律當成不會變的：要改就以 with_tables 換成另一份。

使用範例：
    from core.catalog_state import CatalogState, packed, unpacked
    state = CatalogState.empty(LOCALE_ZH_TW)
    batch = CatalogBatch(state.tables(), set(), state.locale, new_id)
    state = state.with_tables({sheet: batch.result(sheet) for sheet in NUMBERED_SHEETS})
    unpacked(packed(state)) == state
"""
from dataclasses import dataclass, replace
from typing import Any, Collection, Dict, Iterable, List, Mapping, Sequence, Set

from core.catalog_constants import NUMBERED_SHEETS, SHEET_HEADERS, SHEET_PARTS
from core.catalog_headers import header_row
from core.catalog_numbering import is_numbered
from core.catalog_rows import read_records

# 工作表 → 編號 → 欄位鍵 → 文字
Rows = Mapping[str, Mapping[str, Mapping[str, str]]]

# 存成檔案的格式。多一欄、一張工作表或一個鍵時不必改：舊版不認得就不打開（_check_known）；原本就有的東西改了意思才加一
FORMAT = 1
_FORMAT_KEY, _LOCALE_KEY, _ROWS_KEY, _NAME_KEY, _BASE_KEY = "format", "locale", "rows", "name", "base"


class NewerCatalog(Exception):
    """這份譜庫是更新版的泠靈存的：這一版讀了會少東西，所以不打開、也不能蓋掉"""


@dataclass(frozen=True)
class CatalogState:
    """一份譜庫的內容

    Attributes:
        locale: 欄位語言：給人看的頁、資料夾名稱照它，不隨介面語言變
        rows: 每張工作表的列；NUMBERED_SHEETS 每一張都有，每一列每一欄都有
        name: Google 上的譜庫叫什麼；只在這台電腦的、還不知道的是空字串
        base: 上次讀到的 Google 上的內容存在哪個檔（services/local_catalog.py）；還沒讀過時是空字串
    """
    locale: str
    rows: Rows
    name: str = ""
    base: str = ""

    @classmethod
    def empty(cls, locale: str) -> "CatalogState":
        """還沒有東西的譜庫"""
        return cls(locale, {sheet: {} for sheet in NUMBERED_SHEETS})

    def tables(self) -> Dict[str, List[List[str]]]:
        """換成工作表的列（含標題列），欄照 SHEET_HEADERS 的順序"""
        return {
            sheet: [header_row(sheet, self.locale)] + [
                [row[key] for key in SHEET_HEADERS[sheet]] for row in self.rows[sheet].values()
            ]
            for sheet in NUMBERED_SHEETS
        }

    def with_tables(self, tables: Mapping[str, Sequence[Sequence[str]]]) -> "CatalogState":
        """列換成 tables、其他照舊的另一份；給的是 NUMBERED_SHEETS 每一張的全部（含標題列）"""
        return replace(self, rows=rows_of(tables))

    def scores(self) -> Set[str]:
        """用到的譜檔（內容的 MD5）；不在裡面的才能刪"""
        return {row["md5"] for row in self.rows[SHEET_PARTS].values()} - {""}


def rows_of(tables: Mapping[str, Sequence[Sequence[str]]]) -> Rows:
    """工作表的列（含標題列）換成內容的形狀；還沒有自己編號的列不算，補好編號之後才有

    Args:
        tables: NUMBERED_SHEETS 每一張的全部
    """
    return {
        sheet: {record["id"]: record for record in read_records(tables[sheet], sheet) if is_numbered(record["id"])}
        for sheet in NUMBERED_SHEETS
    }


def packed(state: CatalogState) -> Dict[str, Any]:
    """換成可以存成 JSON 的樣子；空白的欄不寫，檔案小很多"""
    return {
        _FORMAT_KEY: FORMAT, _LOCALE_KEY: state.locale, _NAME_KEY: state.name, _BASE_KEY: state.base,
        _ROWS_KEY: {
            sheet: {row_id: {key: value for key, value in row.items() if value} for row_id, row in rows.items()}
            for sheet, rows in state.rows.items()
        },
    }


def unpacked(data: Any) -> CatalogState:
    """packed 的反方向；沒寫的欄是空白

    Raises:
        NewerCatalog: 更新版的泠靈存的：格式比較新，或有這一版不認得的東西
        ValueError: 不是泠靈存的譜庫，或內容壞了
    """
    if not isinstance(data, dict) or type(data.get(_FORMAT_KEY)) is not int:
        raise ValueError("not a catalog")
    if data[_FORMAT_KEY] > FORMAT:
        raise NewerCatalog(f"format {data[_FORMAT_KEY]}")
    _check_known(data, (_FORMAT_KEY, _LOCALE_KEY, _ROWS_KEY, _NAME_KEY, _BASE_KEY))
    locale, stored = data.get(_LOCALE_KEY), data.get(_ROWS_KEY)
    name, base = data.get(_NAME_KEY, ""), data.get(_BASE_KEY, "")
    if not all(isinstance(text, str) for text in (locale, name, base)) or not isinstance(stored, dict):
        raise ValueError("no rows")
    _check_known(stored, NUMBERED_SHEETS)
    rows = {sheet: _unpacked_rows(sheet, stored.get(sheet, {})) for sheet in NUMBERED_SHEETS}
    return CatalogState(locale, rows, name, base)


def _unpacked_rows(sheet: str, stored: Any) -> Dict[str, Dict[str, str]]:
    """一張工作表的列，補回空白的欄"""
    if not isinstance(stored, dict) or not all(isinstance(row, dict) for row in stored.values()):
        raise ValueError(f"unreadable rows in {sheet}")
    if not all(isinstance(value, str) for row in stored.values() for value in row.values()):
        raise ValueError(f"unreadable values in {sheet}")
    _check_known((key for row in stored.values() for key in row), SHEET_HEADERS[sheet])
    return {row_id: {key: row.get(key, "") for key in SHEET_HEADERS[sheet]} for row_id, row in stored.items()}


def _check_known(names: Iterable[str], known: Collection[str]) -> None:
    """有不認得的名稱就是更新版存的：讀進來會少掉它，存回去就不見了"""
    strange = set(names) - set(known)
    if strange:
        raise NewerCatalog(f"unknown: {', '.join(sorted(strange))}")
