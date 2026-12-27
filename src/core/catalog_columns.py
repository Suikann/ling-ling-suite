# -*- coding: utf-8 -*-
"""
程式用的工作表現在的欄對不對：程式照位置讀寫，欄被刪掉或移動過時照讀會讀成別的欄，少了的會被當成人清空了

讀進來先核對標題列（中英文欄名都認得）。少了欄、少了工作表的，這一次不寫也不合併，本機那份照舊，讓人看得到是哪一張表、
哪一欄。分不出來的當成少了：

    - 該有的欄：譜庫目錄自己記著的（頁面紀錄，寫法同 core/catalog_page_layout.py），加上這台電腦上次讀到有內容的
    - 這一版才加的欄，舊的譜庫本來就沒有，不算少，寫入時補上
    - 只有一欄的欄名改成不認得的字、後面的都還在原位時，是改了欄名，照常讀；最後一欄分不出來，當成少了
    - 人在程式用的欄右邊加的欄不是程式的：補欄時插在它前面（room_for_columns），人的字往右移，不會被讀成新的欄

使用範例：
    lacks = lacking_columns(tables, recorded_columns(tables[SHEET_PAGE_RECORD]), filled, locale)
    room = room_for_columns(SHEET_PIECES, rows)          # 要插在第幾欄、插幾欄；不必插時為 None
    rows = with_room(rows, room)
"""
from dataclasses import dataclass
from enum import Enum
from typing import Collection, Dict, List, Mapping, NamedTuple, Optional, Sequence, Set, Tuple

from core.catalog_constants import (
    COLUMNS_BEFORE_LAYOUTS, NUMBERED_SHEETS, SHEET_HEADER_NAMES_ZH, SHEET_HEADERS, SHEET_MENU, SHEET_PAGE_RECORD,
)
from core.catalog_errors import CatalogError, CatalogErrorKind
from core.catalog_headers import header_row
from core.catalog_page_layout import LAYOUTS_PAGE, read_keys
from core.catalog_pages import CORE_SOURCES


class SheetTroubleKind(Enum):
    """譜庫目錄哪裡有問題"""
    LACKS_SHEET = "lacks_sheet"    # 少了一張工作表
    LACKS_COLUMN = "lacks_column"  # 一張工作表少了一欄，或欄不在自己的位置
    PAGE_MOVED = "page_moved"      # 給人看的一頁，欄被移動過：不收也不寫
    PAGE_FAILED = "page_failed"    # 給人看的一頁收進時出錯：不收也不寫
    READ_ONLY = "read_only"        # 這個帳號只能看
    UNWRITTEN = "unwritten"        # 寫不進去，過一會兒再試


@dataclass(frozen=True)
class SheetTrouble:
    """譜庫目錄的一個問題

    Attributes:
        kind: 哪一種
        sheet: 哪一張工作表；整份的問題是空字串
        column: 哪一欄（欄名）；不是一欄的問題時是空字串
        found: 那一欄現在在哪裡（欄位字母）；不見了的是空字串
        expected: 它該在哪裡
        detail: 出了什麼錯、在程式的哪裡，寫進紀錄檔；不是程式出錯時是空字串
    """
    kind: SheetTroubleKind
    sheet: str = ""
    column: str = ""
    found: str = ""
    expected: str = ""
    detail: str = ""

    @property
    def is_page(self) -> bool:
        """給人看的一頁停了：不收也不寫"""
        return self.kind in (SheetTroubleKind.PAGE_MOVED, SheetTroubleKind.PAGE_FAILED)


class LackingColumns(CatalogError):
    """譜庫目錄少了工作表或欄：照讀會把少了的當成人清空了，所以什麼都沒寫，讀到的也不能用"""

    def __init__(self, troubles: Sequence[SheetTrouble]):
        """
        Args:
            troubles: 少了什麼（lacking_columns）
        """
        super().__init__(CatalogErrorKind.LACKING, ", ".join(f"{each.sheet}: {each.column or '-'}" for each in troubles))
        self.troubles = tuple(troubles)


class Room(NamedTuple):
    """補欄之前要插進來的空欄：從第幾欄起（從 0 起算）、插幾欄"""
    at: int
    count: int


def recorded_columns(record_rows: Sequence[Sequence[str]]) -> Dict[str, Tuple[str, ...]]:
    """譜庫目錄自己記著的：每張工作表上次寫好時有哪些欄（鍵）

    Args:
        record_rows: 頁面紀錄工作表的列
    """
    rows = ([*row, "", "", "", ""][:4] for row in record_rows)
    found = {title: read_keys(content) for title, page, _piece_id, content in rows if page == LAYOUTS_PAGE}
    return {title: keys for title, keys in found.items() if keys is not None}


def lacking_columns(
    tables: Mapping[str, Sequence[Sequence[str]]], recorded: Mapping[str, Collection[str]], filled: Mapping[str, Collection[str]],
    locale: str,
) -> List[SheetTrouble]:
    """少了的工作表與欄，每張工作表最多說一欄；都在時是空的

    Args:
        tables: 讀到的工作表的全部的列（含標題列）；沒有那張工作表的不在裡面
        recorded: 譜庫目錄自己記著有哪些欄（recorded_columns）
        filled: 這台電腦上次讀到有內容的欄；還沒讀過時是空的
        locale: 譜庫目錄的欄位語言
    """
    troubles = []
    for sheet in (*NUMBERED_SHEETS, SHEET_PAGE_RECORD, SHEET_MENU):
        expected = {*recorded.get(sheet, ()), *filled.get(sheet, ())} & set(SHEET_HEADERS[sheet])
        if sheet not in tables:
            if expected or sheet in CORE_SOURCES:
                troubles.append(SheetTrouble(SheetTroubleKind.LACKS_SHEET, sheet))
            continue
        index = _first_lacking(sheet, tables[sheet], expected, filled.get(sheet, ()))
        if index is not None:
            troubles.append(SheetTrouble(SheetTroubleKind.LACKS_COLUMN, sheet, header_row(sheet, locale)[index]))
    return troubles


def _first_lacking(
    sheet: str, rows: Sequence[Sequence[str]], expected: Set[str], filled: Collection[str],
) -> Optional[int]:
    """第一個不在自己位置上的欄；都在，或只是還沒補上這一版才加的欄時為 None"""
    keys = SHEET_HEADERS[sheet]
    renamed = _renamed(sheet, _header(rows))
    if renamed is not None and keys[renamed] in filled and _has_content(rows[1:], 0):
        if not any(row[renamed].strip() for row in rows[1:] if len(row) > renamed):
            return renamed  # 上次有內容，現在整欄是空的：不只是改了欄名
    count = _matched(sheet, rows)
    if count == len(keys):
        return None
    if not _has_content(rows, 0):
        return 0 if expected else None  # 剛建好、還沒有標題列的
    before = COLUMNS_BEFORE_LAYOUTS.get(sheet, 0)
    had = {*keys[count:before], *(key for key in keys[count:] if key in expected)}
    names = {name for key in had for name in _names(sheet, key)}
    if count == 0 or keys[count] in expected or names & set(_header(rows)[count:]):
        return count
    # 舊的譜庫本來就可能沒有後面幾欄；那裡卻有別的東西時，分不出是改了欄名還是人自己加的
    return count if count < before and _has_content(rows, count) else None


def room_for_columns(sheet: str, rows: Sequence[Sequence[str]]) -> Optional[Room]:
    """補上這一版才加的欄之前，要不要先插進空欄：那裡有人自己加的東西時才要，寫進去會蓋掉它

    Args:
        sheet: 工作表名稱
        rows: 讀到的列（含標題列）
    """
    if sheet not in SHEET_HEADERS:
        return None
    count, wanted = _matched(sheet, rows), len(SHEET_HEADERS[sheet])
    if count == 0 or count == wanted or count < COLUMNS_BEFORE_LAYOUTS.get(sheet, 0) or not _has_content(rows, count):
        return None
    return Room(count, wanted - count)


def with_room(rows: Sequence[Sequence[str]], room: Optional[Room]) -> List[List[str]]:
    """插進空欄之後的列；人加的往右移"""
    if room is None:
        return [list(row) for row in rows]
    return [[*row[:room.at], *[""] * room.count, *row[room.at:]] if len(row) > room.at else list(row) for row in rows]


def _header(rows: Sequence[Sequence[str]]) -> List[str]:
    """標題列的欄名"""
    return [name.strip() for name in rows[0]] if rows else []


def _matched(sheet: str, rows: Sequence[Sequence[str]]) -> int:
    """從第一欄起，連續幾欄在自己的位置上；只改了欄名的那一欄也算"""
    header, count = _header(rows), 0
    renamed = _renamed(sheet, header)
    for index, (key, name) in enumerate(zip(SHEET_HEADERS[sheet], header)):
        if name not in _names(sheet, key) and index != renamed:
            break
        count += 1
    return count


def _renamed(sheet: str, header: Sequence[str]) -> Optional[int]:
    """第一個對不上的欄是不是只改了欄名：寫著不認得的字，下一欄還在原位，它原本的欄名也沒有出現在別處。不是時為 None"""
    keys = SHEET_HEADERS[sheet]
    fits = [name in _names(sheet, key) for key, name in zip(keys, header)]
    if all(fits):
        return None
    index = fits.index(False)
    known = {name for key in keys for name in _names(sheet, key)}
    is_renamed = header[index] != "" and header[index] not in known and fits[index + 1:index + 2] == [True]
    return index if is_renamed and _names(sheet, keys[index]).isdisjoint(header) else None


def _names(sheet: str, key: str) -> Set[str]:
    """一欄的欄名，中文與英文"""
    return {key, SHEET_HEADER_NAMES_ZH.get(sheet, {}).get(key, key)}


def _has_content(rows: Sequence[Sequence[str]], start: int) -> bool:
    """第 start 欄（從 0 起算）起有沒有東西，連同標題列"""
    return any(cell.strip() for row in rows for cell in row[start:])
