# -*- coding: utf-8 -*-
"""
譜庫各列的編號：哪些列有自己的編號

人直接在工作表上加的列可能沒填編號，複製一列來改的編號跟原本那列重複；兩種都沒有自己的編號，打開譜庫時由
services/catalog_opening.py 補上新的。編號重複時前面那一列是原本的；複製的列沒改到、只屬於原本那筆的欄
（資料夾、登記的檔）不跟著複製（copied_references），兩筆才不會寫進同一個資料夾或蓋掉同一份檔。

補不進去時照樣讀得到：那些列以工作表與列號當暫時的編號（row_ids），每一列都不同，不會跟別的列混在一起；
暫時的編號不寫進譜庫，拿它來改、刪或讓別的列指向它都會丟出「這一列還沒有編號」（require_numbered）。

使用範例：
    from core.catalog_numbering import own_ids, require_numbered, row_ids
    own_ids([["編號"], ["p1", "花好月圓"], ["p1", "將軍令"], ["", "二泉映月"]])   # ["", "p1", "", ""]
    require_numbered(piece_id)                 # 是暫時的編號時丟出 CatalogErrorKind.UNNUMBERED
"""
import re
from typing import Dict, List, Mapping, Sequence

from core.catalog_constants import (
    NUMBERED_SHEETS, SHEET_CONCERTS, SHEET_DURATIONS, SHEET_EDITIONS, SHEET_PARTS, SHEET_PERFORMANCES,
)
from core.catalog_errors import CatalogError, CatalogErrorKind

# 只屬於一筆的欄：複製的列跟原本那列相同時清空
_OWN_REFERENCES: Dict[str, Sequence[str]] = {
    SHEET_EDITIONS: ("drive_folder_id", "source_folder_id", "movement_folders"),
    SHEET_PARTS: ("drive_file_id", "file_name", "md5"),
    SHEET_PERFORMANCES: ("huaxia_piece_id", "huaxia_parts", "published"),
    SHEET_CONCERTS: ("huaxia_folder_id", "huaxia_event_ids"),
}

# 泠靈抽的編號：譜庫核心抽的是 16 碼十六進位（services/catalog_core.py；離線時沒有別台的可以對照，要長到不會撞），
# 直接寫試算表的舊流程抽 8 碼（services/catalog_service.py 的 _random_id）
_GENERATED_ID = re.compile(r"[0-9a-f]{8}|[0-9a-f]{16}")

# 暫時的編號的開頭
_UNNUMBERED = "unnumbered:"


def looks_generated(value: str) -> bool:
    """value 是不是泠靈抽的編號的樣子（編號欄的值找不到對應的那筆時，用來跟人填的名稱分開）"""
    return _GENERATED_ID.fullmatch(value) is not None


def has_content(row: Sequence[str]) -> bool:
    """這一列有沒有內容（只有空白字元的不算）"""
    return any(cell.strip() for cell in row)


def own_ids(rows: Sequence[Sequence[str]]) -> List[str]:
    """各列自己的編號（第一欄）；標題列、編號留空的與跟前面的列重複的是空字串

    Args:
        rows: 工作表讀到的列，含標題列
    """
    ids: List[str] = []
    seen = set()
    for index, row in enumerate(rows):
        own = row[0] if index > 0 and row and row[0].strip() and row[0] not in seen else ""
        seen.add(own)
        ids.append(own)
    return ids


def row_ids(rows: Sequence[Sequence[str]], sheet: str) -> List[str]:
    """讀取時各列的編號：沒有自己編號的列是暫時的編號，每一列都不同；不是 NUMBERED_SHEETS 的工作表照原樣"""
    if sheet not in NUMBERED_SHEETS:
        return [row[0] if row else "" for row in rows]
    return [own or f"{_UNNUMBERED}{sheet}:{index + 1}" for index, own in enumerate(own_ids(rows))]


def is_numbered(record_id: str) -> bool:
    """record_id 是不是列自己的編號（不是暫時的編號）"""
    return not record_id.startswith(_UNNUMBERED)


def require_numbered(*ids: str) -> None:
    """確認都不是暫時的編號：要改、刪或讓別的列指向的那筆要先有自己的編號

    Raises:
        CatalogError: 有一個是暫時的編號（CatalogErrorKind.UNNUMBERED）
    """
    for record_id in ids:
        if not is_numbered(record_id):
            raise CatalogError(CatalogErrorKind.UNNUMBERED, f"row {record_id[len(_UNNUMBERED):]} has no id of its own")


def copied_references(sheet: str, copy: Mapping[str, str], original: Mapping[str, str]) -> List[str]:
    """複製一列來改的那列裡，還指著原本那筆的東西、要清空的欄

    時長的列改了版本、沒改曲目編號時，曲目編號還是原本那首的；清空後以版本找到曲目。

    Args:
        sheet: 工作表名稱
        copy: 複製的那列（欄位名稱對值）
        original: 原本的那列
    """
    if sheet == SHEET_DURATIONS:
        columns = ("piece_id",) if copy["edition_id"].strip() not in ("", original["edition_id"].strip()) else ()
    else:
        columns = _OWN_REFERENCES.get(sheet, ())
    return [column for column in columns if copy[column] and copy[column] == original[column]]
