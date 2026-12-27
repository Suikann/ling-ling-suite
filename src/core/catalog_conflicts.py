# -*- coding: utf-8 -*-
"""
兩台電腦（或人在試算表上）改到同一格、要人選的

這台電腦的先留著、不寫到 Google；Google 上的是什麼、什麼時候在哪裡改的一起記著，離線時也說得出來。跟著譜庫的內容一起存
（core/catalog_state.py 的 CatalogState.conflicts），下次合在一起時重新比出來，已經一樣的就不在了。

選好之後（還沒有畫面）：「用這台電腦的」是把 base 的那幾格換成 theirs，之後就會送出去；「用 Google 上的」是 base 與內容都換成 theirs。

使用範例：
    conflict = Conflict(SHEET_PIECES, ("p1",), ("title",), theirs={SHEET_PIECES: {"p1": {...}}})
    conflict.theirs[SHEET_PIECES]["p1"]["changed_by"]
    (SHEET_PIECES, "p1", "title") in undecided([conflict])
"""
from dataclasses import dataclass, field
from typing import Iterable, Set, Tuple

from core.catalog_rows import Rows

# 哪張工作表的哪一列
Place = Tuple[str, str]


@dataclass(frozen=True)
class Conflict:
    """兩邊改成不同的一處

    Attributes:
        sheet: 哪張工作表
        row_ids: 哪一列；順序整份算一格時是那一處的每一列
        keys: 哪幾欄；一邊刪了整列、另一邊改過時是空的
        along: 一邊刪掉一整首、一整個版本，另一邊改過或加了裡面的東西時，跟著一起留的其他列；選的時候要一起
        theirs: Google 上的那幾列（連同 changed_at、changed_by）；Google 上已經刪掉的不在裡面
    """
    sheet: str
    row_ids: Tuple[str, ...]
    keys: Tuple[str, ...] = ()
    along: Tuple[Place, ...] = ()
    theirs: Rows = field(default_factory=dict, hash=False)

    @property
    def places(self) -> Tuple[Place, ...]:
        """有關的每一列"""
        return (*((self.sheet, row_id) for row_id in self.row_ids), *self.along)

    def seen_in(self, remote: Rows) -> "Conflict":
        """同一處，theirs 換成 remote 上的"""
        theirs: dict = {}
        for sheet, row_id in self.places:
            if row_id in remote[sheet]:
                theirs.setdefault(sheet, {})[row_id] = remote[sheet][row_id]
        return Conflict(self.sheet, self.row_ids, self.keys, self.along, theirs)


def still_open(conflicts: Iterable[Conflict], rows: Rows) -> Tuple[Conflict, ...]:
    """這台電腦又改了之後，還要人選的：已經改成跟 Google 上的一樣，或整列刪掉、放回去的不算，要重新比一次

    Args:
        conflicts: 記著的
        rows: 這台電腦現在的內容
    """
    def is_open(conflict: Conflict) -> bool:
        """兩邊還是不同"""
        pairs = [(rows[sheet].get(row_id), conflict.theirs.get(sheet, {}).get(row_id)) for sheet, row_id in conflict.places]
        if not conflict.keys:
            return any((mine is None) != (theirs is None) for mine, theirs in pairs)
        return all(mine is not None for mine, _theirs in pairs) and any(
            theirs is None or mine[key] != theirs[key] for mine, theirs in pairs for key in conflict.keys
        )
    return tuple(conflict for conflict in conflicts if is_open(conflict))


def undecided(conflicts: Iterable[Conflict]) -> Set[Tuple[str, str, str]]:
    """要人選的每一格：（工作表，編號，欄）；整列的欄是空字串"""
    return {
        (sheet, row_id, key) for conflict in conflicts for sheet, row_id in conflict.places for key in conflict.keys or ("",)
    }


def undecided_rows(conflicts: Iterable[Conflict], sheet: str, key: str) -> Set[str]:
    """sheet 裡 key 這一欄、或整列要人選的有哪幾列"""
    return {row_id for name, row_id, column in undecided(conflicts) if name == sheet and column in ("", key)}
