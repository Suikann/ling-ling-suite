# -*- coding: utf-8 -*-
"""
譜庫目錄裡一列屬於哪一列、用到哪一列

屬於的那一列不在了，它也看不到：分譜屬於版本與樂章，版本屬於曲目。用到的不在了，它還在，只是少了一塊：曲目用到作曲家，
演出與外借是紀錄，曲目刪掉了照樣留著。加一張工作表、加一個指著別張的欄，都在這裡登記（tests/test_catalog_owners.py 會查）。

使用範例：
    owner_of(SHEET_PARTS, row)     # (SHEET_EDITIONS, "e1")
"""
from typing import List, Mapping, Optional, Set, Tuple

from core.catalog_conflicts import Place
from core.catalog_constants import (
    SHEET_COMPOSERS, SHEET_CONCERT_HEADCOUNTS, SHEET_CONCERTS, SHEET_DURATIONS, SHEET_EDITIONS, SHEET_LOANS,
    SHEET_MOVEMENTS, SHEET_PARTS, SHEET_PERFORMANCES, SHEET_PIECES,
)

_Columns = Tuple[Tuple[str, str], ...]  # 欄，它指著哪張工作表

# 屬於誰；上層的工作表在前
_OWNERS: Mapping[str, _Columns] = {
    SHEET_EDITIONS: (("piece_id", SHEET_PIECES),),
    SHEET_MOVEMENTS: (("piece_id", SHEET_PIECES),),
    SHEET_PARTS: (("edition_id", SHEET_EDITIONS), ("movement_id", SHEET_MOVEMENTS)),
    SHEET_DURATIONS: (("piece_id", SHEET_PIECES), ("edition_id", SHEET_EDITIONS), ("movement_id", SHEET_MOVEMENTS)),
    SHEET_PERFORMANCES: (("concert_id", SHEET_CONCERTS),),
    SHEET_CONCERT_HEADCOUNTS: (("performance_id", SHEET_PERFORMANCES),),
}
# 只是用到
_USES: Mapping[str, _Columns] = {
    SHEET_PIECES: (("composer_id", SHEET_COMPOSERS),),
    SHEET_PERFORMANCES: (("piece_id", SHEET_PIECES), ("edition_id", SHEET_EDITIONS), ("movement_id", SHEET_MOVEMENTS)),
    SHEET_CONCERT_HEADCOUNTS: (("part_id", SHEET_PARTS),),
    SHEET_LOANS: (("edition_id", SHEET_EDITIONS), ("piece_id", SHEET_PIECES)),
}
# 紀錄：用到的刪掉了照樣留著，指著已經沒有的是平常的事
RECORDS = frozenset({SHEET_PERFORMANCES, SHEET_CONCERT_HEADCOUNTS, SHEET_LOANS})
# 有主人的工作表，上層的在前
OWNED_SHEETS: Tuple[str, ...] = tuple(_OWNERS)
# 用到別張工作表的
USING_SHEETS: Tuple[str, ...] = tuple(_USES)


def owners_of(sheet: str, row: Mapping[str, str]) -> List[Place]:
    """一列屬於哪幾列，主要的在前；沒有的是空的。時長寫了曲目時版本不算：那是從哪個版本寫的，舊的列沒寫曲目才以它找"""
    skipped = "edition_id" if sheet == SHEET_DURATIONS and row["piece_id"] else ""
    return [(parent, row[column]) for column, parent in _OWNERS.get(sheet, ()) if row[column] and column != skipped]


def owner_of(sheet: str, row: Mapping[str, str]) -> Optional[Place]:
    """一列主要屬於哪一列；沒有時為 None"""
    return next(iter(owners_of(sheet, row)), None)


def require_owner(sheet: str, row: Mapping[str, str]) -> None:
    """要新增的一列說得出屬於誰；主人空著的人看不到也刪不掉，一直留在譜庫裡。紀錄不算：演出紀錄的場次可以之後再補。
    只看新增的：已經在譜庫裡的照收、照送，不幫人刪

    Raises:
        ValueError: 有主人的工作表，主人卻空著
    """
    if sheet in OWNED_SHEETS and sheet not in RECORDS and owner_of(sheet, row) is None:
        raise ValueError(f"row without an owner: {sheet}")


def owner_columns(sheet: str) -> Tuple[str, ...]:
    """這張工作表的一列屬於誰，寫在哪幾欄；沒有主人的是空的"""
    return tuple(column for column, _parent in _OWNERS.get(sheet, ()))


def uses_of(sheet: str, row: Mapping[str, str]) -> List[Tuple[str, Place]]:
    """一列只是用到的（欄，哪一列）；空白的不算"""
    return [(column, (parent, row[column])) for column, parent in _USES.get(sheet, ()) if row[column]]


def registered_columns(sheet: str) -> Set[str]:
    """這張工作表登記過指著別列的欄"""
    return {column for columns in (_OWNERS, _USES) for column, _parent in columns.get(sheet, ())}
