# -*- coding: utf-8 -*-
"""
Google 上的譜庫跟這台電腦的這一份合在一起：兩邊各改了什麼，以上次讀到的比出來（ADR 0009）

三份一格一格比：上次讀到的（base）、這台電腦的（local）、Google 上現在的（remote）。

    - 這台電腦沒改過：照 Google 的，別台新增的進來，別台刪掉的拿掉
    - 只有這台電腦改過：留著，還沒送到 Google 的改動就是它跟 base 的差
    - 兩邊改成不同的：先留這台電腦的，base 那一格不往前，下次照樣比得出來；是哪幾格在 conflicts

一格通常是一欄，切法不同的：

    - 人數的三欄一起算
    - 登記的檔的三欄一起算，比的是內容（md5）；檔案 ID 與檔名是泠靈填的，兩邊都填了照 Google 的
    - 版本的資料夾是泠靈填的，也是兩邊都填了照 Google 的
    - 一處樂器表的順序整份算一格，樂章、曲目單與樂器對照也是：兩邊各加一列時兩列都在，兩邊都重排過才算改到同一格
    - 什麼時候、在哪裡改的（changed_at、changed_by）不比：這台電腦改了那一列而還沒送到的用自己的，其他照 Google

列的先後照 Google，這台電腦新增的接在後面。

使用範例：
    both = merged(base, local, remote)
    both.rows          # 這台電腦接下來的內容
    both.base          # 下次比的時候用
    both.conflicts     # 兩邊改到同一格、要人選的
"""
from dataclasses import dataclass
from typing import Dict, List, Mapping, NamedTuple, Optional, Sequence, Set, Tuple

from core.catalog_constants import (
    SHEET_COMPOSERS, SHEET_CONCERT_HEADCOUNTS, SHEET_EDITIONS, SHEET_HEADERS, SHEET_INSTRUMENTS, SHEET_MOVEMENTS, SHEET_PARTS,
    SHEET_PERFORMANCES, SHEET_PIECES,
)
from core.catalog_display import composer_named
from core.catalog_models import Composer, sort_order_key
from core.catalog_state import Rows

# 這一列什麼時候、在哪裡改的
STAMPS = ("changed_at", "changed_by")
# 登記的檔：Drive 檔案 ID、檔名與內容
REGISTER = ("drive_file_id", "file_name", "md5")
_HEADCOUNT = ("headcount_min", "headcount_max", "headcount_open_ended")
# 要一起換的欄；沒列的一欄一格
_TOGETHER: Mapping[str, Sequence[Tuple[str, ...]]] = {SHEET_PARTS: (_HEADCOUNT,), SHEET_CONCERT_HEADCOUNTS: (_HEADCOUNT,)}
# 泠靈自己填的欄；登記的檔另外比
_FILLED: Mapping[str, Tuple[str, ...]] = {SHEET_EDITIONS: ("drive_folder_id",)}

Row = Mapping[str, str]


class _Order(NamedTuple):
    """順序整份算一格的工作表：哪幾欄一樣的排在一起，順序寫在哪一欄"""
    owner: Tuple[str, ...]
    key: str


_ORDERED: Mapping[str, _Order] = {
    SHEET_PARTS: _Order(("edition_id", "movement_id"), "sort_order"), SHEET_MOVEMENTS: _Order(("piece_id",), "sort_order"),
    SHEET_PERFORMANCES: _Order(("concert_id",), "program_order"), SHEET_INSTRUMENTS: _Order((), "sort_order"),
}


@dataclass(frozen=True)
class Conflict:
    """兩邊改成不同的一格

    Attributes:
        sheet: 哪張工作表
        row_ids: 哪一列；順序整份算一格時是那一處的每一列
        keys: 哪幾欄；一邊刪了整列、另一邊改過時是空的
    """
    sheet: str
    row_ids: Tuple[str, ...]
    keys: Tuple[str, ...] = ()


@dataclass(frozen=True)
class Merged:
    """合好的結果

    Attributes:
        rows: 這台電腦接下來的內容
        base: 下次比的時候，當成上次讀到的
        conflicts: 兩邊改到同一格的；rows 裡先留這台電腦的
    """
    rows: Rows
    base: Rows
    conflicts: Tuple[Conflict, ...] = ()


def merged(base: Rows, local: Rows, remote: Rows) -> Merged:
    """把三份合起來；每一份都要有同樣的工作表

    Args:
        base: 上次讀到的 Google 上的內容
        local: 這台電腦現在的內容
        remote: 剛讀到的 Google 上的內容
    """
    rows: Dict[str, Dict[str, Row]] = {}
    next_base: Dict[str, Dict[str, Row]] = {}
    conflicts: List[Conflict] = []
    for sheet in local:
        rows[sheet], next_base[sheet] = {}, {}
        rules = _Rules(sheet)
        for row_id in dict.fromkeys((*remote[sheet], *local[sheet])):
            old, mine, theirs = (each[sheet].get(row_id) for each in (base, local, remote))
            kept, seen, unsettled = rules.merged(old, mine, theirs)
            if kept is not None:
                rows[sheet][row_id] = kept
            if seen is not None:
                next_base[sheet][row_id] = seen
            conflicts += (Conflict(sheet, (row_id,), keys) for keys in unsettled)
        if sheet in _ORDERED:
            conflicts += _settle_order(
                sheet, *(each[sheet] for each in (base, local, remote)), rows[sheet], next_base[sheet],
            )
    return Merged(rows, next_base, tuple(conflicts))


def without_base(local: Rows, remote: Rows) -> Rows:
    """不知道上次讀到什麼時（紀錄壞了）當成 base 的：兩邊都有的列照 Google 的，只有這台電腦有的當成還沒送出去的"""
    return {
        sheet: {row_id: row for row_id, row in rows.items() if row_id in remote[sheet]} for sheet, rows in local.items()
    }


def with_shared_composers(base: Rows, local: Rows, remote: Rows) -> Rows:
    """這台電腦新增、還沒送出去的作曲家，Google 上已經有同名的就換成那一位：兩台都離線時會各加一個

    Args:
        base: 上次讀到的 Google 上的內容
        local: 這台電腦現在的內容
        remote: 剛讀到的 Google 上的內容

    Returns:
        換好的這台電腦的內容；沒有要換的時就是 local
    """
    sent = {*base[SHEET_COMPOSERS], *remote[SHEET_COMPOSERS]}
    new = [row for row_id, row in local[SHEET_COMPOSERS].items() if row_id not in sent]
    if not new:
        return local
    known = [Composer(row_id, row["name"], row["name_short"]) for row_id, row in remote[SHEET_COMPOSERS].items()]
    same: Dict[str, str] = {}
    for row in new:
        found = composer_named(row["name"], known)
        # 還填了別的（簡稱、年代）的留著，不默默丟掉
        if found and not any(value for key, value in row.items() if key not in ("id", "name", *STAMPS)):
            same[row["id"]] = found.id
    if not same:
        return local
    return {
        **local,
        SHEET_COMPOSERS: {
            **{row_id: row for row_id, row in local[SHEET_COMPOSERS].items() if row_id not in same},
            **{row_id: remote[SHEET_COMPOSERS][row_id] for row_id in same.values()},
        },
        SHEET_PIECES: {
            row_id: {**row, "composer_id": same[row["composer_id"]]} if row["composer_id"] in same else row
            for row_id, row in local[SHEET_PIECES].items()
        },
    }


class _Rules:
    """一張工作表的一列怎麼合"""

    def __init__(self, sheet: str):
        """
        Args:
            sheet: 哪張工作表
        """
        together, filled = _TOGETHER.get(sheet, ()), _FILLED.get(sheet, ())
        self._register = REGISTER if sheet == SHEET_PARTS else ()
        self._order = _ORDERED[sheet].key if sheet in _ORDERED else ""
        apart = {*(key for keys in together for key in keys), *filled, *self._register, *STAMPS, self._order}
        # 人改的，一起換的幾欄一組
        self._cells = [*together, *((key,) for key in SHEET_HEADERS[sheet] if key not in apart)]
        # 不會改到同一格的：泠靈填的與順序（順序另外整份比）
        self._filled = (*filled, *((self._order,) if self._order else ()))

    def merged(
        self, old: Optional[Row], mine: Optional[Row], theirs: Optional[Row],
    ) -> Tuple[Optional[Row], Optional[Row], List[Tuple[str, ...]]]:
        """一列合起來：（這台電腦接下來的，下次的 base，改到同一格的各是哪幾欄）；沒有那一列時為 None

        整列只有一邊有時：另一邊沒動過的跟著增減，動過的留這台電腦的，base 不往前。
        """
        if mine == old or mine == theirs:
            return theirs, theirs, []
        if theirs is None or mine is None:
            if old is None:
                return mine, None, []
            if not self._is_touched(old, theirs or mine):
                return (None, None, []) if theirs is None else (None, theirs, [])
            return mine, old, [()]
        if old is None:
            # 不知道上次的樣子而兩邊都有：填了的都留著，填得不同的當成兩邊都改了
            old = dict.fromkeys(theirs, "")
        kept, seen, unsettled = dict(theirs), dict(theirs), []
        for keys in self._cells:
            before, here, there = ([row.get(key, "") for key in keys] for row in (old, mine, theirs))
            if here in (before, there):
                continue
            kept.update(zip(keys, here))
            if there != before:
                seen.update(zip(keys, before))
                unsettled.append(keys)
        for key in self._filled:
            before, here, there = (row.get(key, "") for row in (old, mine, theirs))
            if here != before and (there == before or not there):
                kept[key] = here
        if self._register:
            unsettled += self._register_merged(old, mine, theirs, kept, seen)
        self._stamp(old, mine, theirs, kept)
        return kept, seen, unsettled

    def _is_touched(self, old: Row, row: Row) -> bool:
        """人改過這一列沒有；泠靈填的、順序與什麼時候改的不算"""
        content = ("md5",) if self._register else ()
        return any(old.get(key, "") != row.get(key, "") for keys in (*self._cells, content) for key in keys)

    @staticmethod
    def _register_merged(old: Row, mine: Row, theirs: Row, kept: Dict[str, str], seen: Dict[str, str]) -> List[Tuple[str, ...]]:
        """登記的檔：比的是內容，結果放進 kept 與 seen（原本都是 Google 的）

        Returns:
            兩邊換成不同的內容時是那三欄；沒有時是空的
        """
        before, here, there = old.get("md5", ""), mine.get("md5", ""), theirs.get("md5", "")
        if here != before and there not in (before, here):
            kept.update({key: mine.get(key, "") for key in REGISTER})
            seen.update({key: old.get(key, "") for key in REGISTER})
            return [REGISTER]
        if here == before and there != before:
            return []
        kept["md5"] = here
        if here != before and not here:
            kept.update(drive_file_id="", file_name="")  # 這台電腦拿掉了
            return []
        for key in ("drive_file_id", "file_name"):
            filled = mine.get(key, "")
            if filled != old.get(key, "") and theirs.get(key, "") in (old.get(key, ""), ""):
                kept[key] = filled
        return []

    @staticmethod
    def _stamp(old: Row, mine: Row, theirs: Row, kept: Dict[str, str]) -> None:
        """什麼時候、在哪裡改的：這台電腦的人改了、還沒送到的用自己的"""
        changed_here = any(mine.get(key, "") != old.get(key, "") for key in STAMPS)
        if changed_here and any(value != theirs.get(key, "") for key, value in kept.items() if key not in STAMPS):
            kept.update({key: mine.get(key, "") for key in STAMPS})


# --- 順序 ---

def _settle_order(
    sheet: str, base: Mapping[str, Row], local: Mapping[str, Row], remote: Mapping[str, Row], rows: Dict[str, Row],
    seen: Dict[str, Row],
) -> List[Conflict]:
    """兩邊都動過順序（重排，或加了新的列）的每一處：合成一個順序，改 rows 的那一欄；合不起來的留這台電腦的、seen 不往前

    只有一邊動過的，一列一列合的時候就對了。

    Args:
        sheet: 哪張工作表
        base: 上次讀到的
        local: 這台電腦的
        remote: Google 上的
        rows: 合好的，順序以外的欄已經對了
        seen: 下次的 base

    Returns:
        兩邊排成不同順序的
    """
    owner, key = _ORDERED[sheet]

    def moved(row_id: str, side: Mapping[str, Row]) -> bool:
        """這一邊動過這一列的順序，或是這一邊新增的"""
        row, old = side.get(row_id), base.get(row_id)
        return row is not None and (old is None or row[key] != old[key])
    places: Dict[Tuple[str, ...], List[str]] = {}
    here: Set[Tuple[str, ...]] = set()
    there: Set[Tuple[str, ...]] = set()
    for row_id, row in rows.items():
        place = tuple(row[column] for column in owner)
        if owner and not any(place):
            continue  # 不屬於哪一處的，沒有順序可以整份算
        places.setdefault(place, []).append(row_id)
        if moved(row_id, local) and (row_id not in remote or local[row_id][key] != remote[row_id][key]):
            here.add(place)
        if moved(row_id, remote) and (row_id not in local or local[row_id][key] != remote[row_id][key]):
            there.add(place)
    conflicts = []
    for place in here & there:
        members = places[place]
        before, mine, theirs = (_ordered(members, side, key) for side in (base, local, remote))
        order = _joined(before, mine, theirs)
        if order is None:
            shared = tuple(row_id for row_id in members if row_id in remote)
            for row_id in shared:
                if row_id in local:
                    rows[row_id] = {**rows[row_id], key: local[row_id][key]}
                if row_id in base:
                    seen[row_id] = {**seen[row_id], key: base[row_id][key]}
            conflicts.append(Conflict(sheet, shared, (key,)))
            continue
        for row_id, value in _numbered(order, remote, local, key).items():
            rows[row_id] = {**rows[row_id], key: value}
    return conflicts


def _ordered(members: Sequence[str], side: Mapping[str, Row], key: str) -> List[str]:
    """這一處在這一份裡有的列，依順序"""
    present = set(members) & set(side)
    return sorted((row_id for row_id in side if row_id in present), key=lambda row_id: sort_order_key(side[row_id][key]))


def _joined(before: Sequence[str], mine: Sequence[str], theirs: Sequence[str]) -> Optional[List[str]]:
    """兩邊的順序合成一個：照重排過的那一邊，另一邊新增的插在它原本前一列的後面；兩邊重排得不一樣時為 None"""
    common = set(before) & set(mine) & set(theirs)
    was, here, there = ([row_id for row_id in order if row_id in common] for order in (before, mine, theirs))
    if here != was and there != was and here != there:
        return None
    order, other = (list(mine), theirs) if here != was else (list(theirs), mine)
    place = 0
    for row_id in other:
        if row_id in order:
            place = order.index(row_id) + 1
        else:
            order.insert(place, row_id)
            place += 1
    return order


def _numbered(order: Sequence[str], remote: Mapping[str, Row], local: Mapping[str, Row], key: str) -> Dict[str, str]:
    """這個順序每一列寫什麼：原本的數字排得出來就照原本的，不然從 1 重新編"""
    values = {row_id: (remote.get(row_id) or local[row_id])[key] for row_id in order}
    keys = [sort_order_key(value) for value in values.values()]
    if all(first < second for first, second in zip(keys, keys[1:])):
        return values
    return {row_id: str(number) for number, row_id in enumerate(order, start=1)}
