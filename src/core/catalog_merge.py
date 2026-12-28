# -*- coding: utf-8 -*-
"""
Google 上的譜庫跟這台電腦的這一份合在一起：兩邊各改了什麼，以上次同步時的樣子比出來（ADR 0009）

三份一格一格比：上次同步時的樣子（base）、這台電腦的（local）、Google 上現在的（remote）。

    - 這台電腦沒改過：照 Google 的，別台新增的進來，別台刪掉的拿掉
    - 只有這台電腦改過：留著，還沒送到 Google 的改動就是它跟 base 的差
    - 兩邊改成不同的：先留這台電腦的，base 那一格不往前，下次照樣比得出來；是哪幾格在 conflicts（core/catalog_conflicts.py）
    - 一邊刪了整列、另一邊改過它或底下的：上下都被刪掉的一起留，算一處（core/catalog_trees.py）

一格通常是一欄，切法不同的：

    - 人數的三欄一起算
    - 登記的檔的三欄一起算，比的是內容（md5）；檔案 ID 與檔名是泠靈填的，兩邊都填了照 Google 的
    - 版本的資料夾是泠靈填的，也是兩邊都填了照 Google 的；樂章的子資料夾記在同一格，一個樂章一個樂章合（core/movement_folders.py），
      這台電腦換了版本的資料夾時，Google 上記的那幾個跟著原本的資料夾不算數；版本的資料夾照 Google 的時，這台在自己那個裡面建的也不算數
    - 一處樂器表的順序整份算一格，樂章、曲目單與樂器對照也是：兩邊各加一列時兩列都在，兩邊都重排過才算改到同一格
    - 兩邊把兩種樂器改成同一個名稱，也算改到同一格：這台電腦的那一種叫它，或 Google 上的那一種叫它
    - 什麼時候、在哪裡改的（changed_at、changed_by）不比：這台電腦改了那一列而還沒送到的用自己的，其他照 Google

列的先後照 Google，這台電腦新增的接在後面。

使用範例：
    both = merged(base, local, remote)
    both.rows          # 這台電腦接下來的內容
    both.base          # 下次比的時候用
    both.conflicts     # 兩邊改到同一格、要人選的
"""
from dataclasses import dataclass
from typing import Collection, Dict, List, Mapping, NamedTuple, Optional, Sequence, Set, Tuple

from core.catalog_conflicts import Conflict, Place, undecided
from core.catalog_constants import (
    CORE_SHEETS, FILLED_COLUMNS, REGISTER, SHEET_CONCERT_HEADCOUNTS, SHEET_HEADERS, SHEET_INSTRUMENTS, SHEET_MOVEMENTS, SHEET_PARTS,
    SHEET_PERFORMANCES, STAMPS,
)
from core.catalog_models import sort_order_key
from core.catalog_owners import owner_columns
from core.catalog_rows import Row, Rows
from core.catalog_trees import drop_left_behind, kept_trees
from core.voice_names import words_key
from core.movement_folders import COLUMN as MOVEMENT_FOLDERS, in_another_home, merged_cell
from core.publish_contents import later

# 上次發的內容：兩台都發過時留後發的那一份，華夏上現在的是它
_PUBLISHED = "published"
_HEADCOUNT = ("headcount_min", "headcount_max", "headcount_open_ended")
# 要一起換的欄；沒列的一欄一格
_TOGETHER: Mapping[str, Sequence[Tuple[str, ...]]] = {SHEET_PARTS: (_HEADCOUNT,), SHEET_CONCERT_HEADCOUNTS: (_HEADCOUNT,)}

class _Order(NamedTuple):
    """順序整份算一格的工作表：哪幾欄一樣的排在一起，順序寫在哪一欄"""
    owner: Tuple[str, ...]
    key: str


_ORDERED: Mapping[str, _Order] = {
    SHEET_PARTS: _Order(("edition_id", "movement_id"), "sort_order"), SHEET_MOVEMENTS: _Order(("piece_id",), "sort_order"),
    SHEET_PERFORMANCES: _Order(("concert_id",), "program_order"), SHEET_INSTRUMENTS: _Order((), "sort_order"),
}


def cell_of(sheet: str, key: str) -> Tuple[str, ...]:
    """跟這一欄算同一格的每一欄：人數三欄、登記的檔三欄一起，其他一欄一格"""
    together = (*_TOGETHER.get(sheet, ()), *((REGISTER,) if sheet == SHEET_PARTS else ()))
    return next((keys for keys in together if key in keys), (key,))


def ordering(sheet: str) -> Optional[_Order]:
    """這張工作表的順序怎麼寫：哪幾欄一樣的排在一起、寫在哪一欄；沒有順序的為 None"""
    return _ORDERED.get(sheet)


@dataclass(frozen=True)
class Followed:
    """加進一項的樂章，指揮（獨奏）跟著同一項的另一列：另一邊同時換了的，加的也換（core/catalog_item_credits.py）

    Attributes:
        row_id: 加的那一列
        key: 哪一欄
        beside: 跟著哪一列
        before: 加的時候寫的
        after: 換成的；已經寫著它的跟 before 一樣
    """
    row_id: str
    key: str
    beside: str
    before: str
    after: str


@dataclass(frozen=True)
class Merged:
    """合好的結果

    Attributes:
        rows: 這台電腦接下來的內容
        base: 下次比的時候，當成上次同步時的樣子
        conflicts: 兩邊改到同一格的；rows 裡先留這台電腦的
        followed: 加進一項、指揮（獨奏）跟著那一項的樂章；記的每一步也要跟著（core/catalog_undo.py 的 with_followed）
    """
    rows: Rows
    base: Rows
    conflicts: Tuple[Conflict, ...] = ()
    followed: Tuple[Followed, ...] = ()


def merged(base: Rows, local: Rows, remote: Rows, skipped: Collection[Place] = ()) -> Merged:
    """把三份合起來；每一份都要有 CORE_SHEETS 的每一張

    Args:
        base: 上次同步時的樣子
        local: 這台電腦現在的內容
        remote: 剛讀到的 Google 上的內容
        skipped: 沒有地方放的列（core/catalog_trees.py 的 loose_rows）：曲目留著時不跟著留
    """
    rows: Dict[str, Dict[str, Row]] = {}
    next_base: Dict[str, Dict[str, Row]] = {}
    conflicts: List[Conflict] = []
    for sheet, rules in _RULES.items():
        rows[sheet], next_base[sheet] = {}, {}
        for row_id in dict.fromkeys((*remote[sheet], *local[sheet])):
            old, mine, theirs = (each[sheet].get(row_id) for each in (base, local, remote))
            kept, seen, unsettled = rules.merged(old, mine, theirs)
            if kept is not None:
                rows[sheet][row_id] = kept
            if seen is not None:
                next_base[sheet][row_id] = seen
            conflicts += (Conflict(sheet, (row_id,), keys, is_mixed=rules.is_changed_besides(old, theirs, keys)) for keys in unsettled)
    for kept, deleted in ((local, remote), (remote, local)):
        for (sheet, row_id), *along in kept_trees(base, kept, deleted, _is_changed, skipped):
            # 分譜在哪個樂章，跟著那個樂章留不留一起選
            conflicts = [
                each for each in conflicts
                if (each.sheet, each.row_ids[0]) not in along or not {*each.keys} & {*owner_columns(each.sheet)}
            ]
            conflicts.append(Conflict(sheet, (row_id,), along=tuple(along)))
            for name, each in conflicts[-1].places:
                _set_row(rows[name], each, local[name].get(each))
                _set_row(next_base[name], each, base[name].get(each))
    drop_left_behind(rows, local)
    conflicts += _settle_same_names(base, local, remote, rows[SHEET_INSTRUMENTS], next_base[SHEET_INSTRUMENTS], conflicts)
    for sheet in _ORDERED:
        conflicts += _settle_order(sheet, *(each[sheet] for each in (base, local, remote)), rows[sheet], next_base[sheet])
    return Merged(rows, next_base, tuple(conflict.seen_in(remote) for conflict in conflicts))


def typed_over(
    before: Rows, after: Rows, base: Rows, taken_in: Sequence[Tuple[Rows, Rows]],
) -> Tuple[Rows, Tuple[Conflict, ...]]:
    """人打字的時候別處把同一格改掉了，打好的還沒存就收進來了：跟平常兩邊改到同一格一樣，兩邊的都留著讓人選，不默默蓋掉

    只看別處改的：這段時間人自己復原、重做、改過同一格的，不算別處改的。

    Args:
        before: 存之前的內容，別處改的已經在裡面
        after: 存了打好的之後
        base: 上次同步時的樣子
        taken_in: 人開始打字之後，每一次從 Google 收進來的：（收進來之前的內容，之後的），依先後

    Returns:
        （下次的 base：那幾格換成別處改掉之前的，改到同一格的）；沒有這種時 base 照原樣
    """
    result, conflicts = dict(base), []
    for sheet, rows in after.items() if taken_in else ():
        order = ordering(sheet)
        skipped = {*FILLED_COLUMNS[sheet], *((order.key,) if order else ()), SHEET_HEADERS[sheet][0]}
        for row_id, row in rows.items() if rows is not before[sheet] else ():
            old, there = before[sheet].get(row_id), base[sheet].get(row_id)
            if old is None or there is None or row == old:
                continue
            for keys in dict.fromkeys(cell_of(sheet, key) for key in row if row[key] != old[key] and key not in skipped):
                start = _before_elsewhere(taken_in, sheet, row_id, keys, [old[key] for key in keys])
                if start is None or start == [row[key] for key in keys] or any(old[key] != there[key] for key in keys):
                    continue
                known = result[sheet] = {**result[sheet]}
                if not any(start) and all(side[sheet].get(row_id) is None for side, _now in taken_in[:1]):
                    known.pop(row_id, None)  # 那一列也是別處加的
                else:
                    known[row_id] = {**known[row_id], **dict(zip(keys, start))}
                conflicts.append(Conflict(sheet, (row_id,), keys).seen_in(base))
    return result if conflicts else base, tuple(conflicts)


def _before_elsewhere(
    taken_in: Sequence[Tuple[Rows, Rows]], sheet: str, row_id: str, keys: Sequence[str], now: List[str],
) -> Optional[List[str]]:
    """現在的值是從 Google 收進來的時，收進來之前是什麼；是人自己改成這樣的為 None

    Args:
        taken_in: 同 typed_over
        sheet: 哪張工作表
        row_id: 哪一列
        keys: 哪幾欄
        now: 現在的值
    """
    start = now
    for was, came in reversed(taken_in):
        old, new = ([row[key] for key in keys] if (row := side[sheet].get(row_id)) is not None else [""] * len(keys) for side in (was, came))
        if old != new:
            if new != start:
                break  # 收進來之後，人又自己改過
            start = old
    return start if start != now else None


def _set_row(rows: Dict[str, Row], row_id: str, row: Optional[Row]) -> None:
    """換成 row；None 是沒有這一列"""
    rows.pop(row_id, None)
    if row is not None:
        rows[row_id] = row


def _is_changed(sheet: str, old: Row, row: Row) -> bool:
    """人改過這一列沒有"""
    return _RULES[sheet].is_changed(old, row)


def without_base(local: Rows, remote: Rows) -> Rows:
    """不知道上次同步時的樣子（紀錄壞了）時當成 base 的：兩邊都有的列照 Google 的，只有這台電腦有的當成還沒送出去的"""
    return {
        sheet: {row_id: row for row_id, row in rows.items() if row_id in remote[sheet]} for sheet, rows in local.items()
    }


class _Rules:
    """一張工作表的一列怎麼合"""

    def __init__(self, sheet: str):
        """
        Args:
            sheet: 哪張工作表
        """
        self._register, self._is_program = REGISTER if sheet == SHEET_PARTS else (), sheet == SHEET_PERFORMANCES
        together = _TOGETHER.get(sheet, ())
        filled = tuple(key for key in FILLED_COLUMNS[sheet] if key not in (*self._register, *STAMPS))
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

        整列只有一邊有時：另一邊沒動過的跟著增減；動過的留不留要看它上下的列，由 kept_trees 決定。
        """
        if mine == old or mine == theirs:
            return theirs, theirs, []
        if theirs is None or mine is None:
            return (mine if old is None else None), theirs, []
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
            if key == MOVEMENT_FOLDERS:
                kept[key] = merged_cell(before, here, there)
            elif key == _PUBLISHED and here != before and there != before:
                kept[key] = later(here, there)
            elif here != before and (there == before or not there):
                kept[key] = here
        if MOVEMENT_FOLDERS in kept:
            if "" != theirs.get("drive_folder_id", "") != kept["drive_folder_id"]:
                # 這台電腦換了版本的資料夾（原本的不見了、被人搬走）：Google 上記的樂章的子資料夾都在原本那個裡面，不算數了
                kept[MOVEMENT_FOLDERS] = mine.get(MOVEMENT_FOLDERS, "")
            elif "" != mine.get("drive_folder_id", "") != kept["drive_folder_id"]:
                kept[MOVEMENT_FOLDERS] = in_another_home(kept[MOVEMENT_FOLDERS], theirs.get(MOVEMENT_FOLDERS, ""))
        if self._register:
            unsettled += self._register_merged(old, mine, theirs, kept, seen)
        self._stamp(old, mine, theirs, kept)
        return kept, seen, unsettled

    def is_changed(self, old: Row, row: Row) -> bool:
        """人改過這一列沒有；泠靈填的、順序與什麼時候改的不算，除了發到華夏上：譜在外面了，那一列不見就收不回來"""
        if self._is_program and row.get("huaxia_piece_id", "") and row["huaxia_piece_id"] != old.get("huaxia_piece_id", ""):
            return True
        content = ("md5",) if self._register else ()
        return any(old.get(key, "") != row.get(key, "") for keys in (*self._cells, content) for key in keys)

    def is_changed_besides(self, old: Optional[Row], theirs: Row, keys: Sequence[str]) -> bool:
        """Google 上這一列，除了 keys 這一格，別的格也變了；不知道上次是什麼樣子時說不準，算沒有"""
        cells = (*self._cells, *((self._register,) if self._register else ()))
        return old is not None and any(old.get(key, "") != theirs.get(key, "") for each in cells if each != tuple(keys) for key in each)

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
        if kept["drive_file_id"] == mine.get("drive_file_id", "") != theirs.get("drive_file_id", ""):
            kept["file_name"] = mine.get("file_name", "")  # 檔名是那個檔的，不是 Google 上登記的另一個的
        return []

    @staticmethod
    def _stamp(old: Row, mine: Row, theirs: Row, kept: Dict[str, str]) -> None:
        """什麼時候、在哪裡改的：這台電腦的人改了、還沒送到的用自己的"""
        changed_here = any(mine.get(key, "") != old.get(key, "") for key in STAMPS)
        if changed_here and any(value != theirs.get(key, "") for key, value in kept.items() if key not in STAMPS):
            kept.update({key: mine.get(key, "") for key in STAMPS})


_RULES = {sheet: _Rules(sheet) for sheet in CORE_SHEETS}


# --- 樂器的名稱 ---

def _settle_same_names(
    base: Rows, local: Rows, remote: Rows, rows: Dict[str, Row], seen: Dict[str, Row], conflicts: Sequence[Conflict],
) -> List[Conflict]:
    """兩邊各把一種樂器改成同一個名稱的：先照這台電腦的，另一種是 Google 上改名之前的

    一個名稱只能是一種樂器的（core/instrument_book.py），所以兩列一起選。

    Args:
        base: 上次同步時的樣子
        local: 這台電腦的
        remote: Google 上的
        rows: 合好的樂器對照，改在這裡
        seen: 下次的 base，改在這裡
        conflicts: 已經比出來的

    Returns:
        兩列改成同一個名稱的
    """
    old, mine, theirs = (each[SHEET_INSTRUMENTS] for each in (base, local, remote))
    unsettled = undecided(conflicts)
    found = []
    for key in ("name_zh", "name_en"):
        def renamed(side: Mapping[str, Row], other: Mapping[str, Row], key: str = key) -> Dict[str, str]:
            """只有 side 這一邊改過這一欄的：名稱的比對鍵 → 哪一列"""
            names = {}
            for row_id, row in side.items():
                before, there = (each.get(row_id, {}).get(key, "") for each in (old, other))
                if row_id in rows and row[key] and row[key] != before == there and not unsettled & {
                    (SHEET_INSTRUMENTS, row_id, column) for column in ("", key)
                }:
                    names.setdefault(words_key(row[key]), row_id)
            return names
        here, there = renamed(mine, theirs), renamed(theirs, mine)
        for name in here:
            if name not in there or here[name] == there[name]:
                continue
            row_id = there[name]
            before = old.get(row_id, {}).get(key, "")
            rows[row_id], seen[row_id] = {**rows[row_id], key: before}, {**seen[row_id], key: before}
            found.append(Conflict(SHEET_INSTRUMENTS, (here[name], row_id), (key,)))
    return found


# --- 順序 ---

def _settle_order(
    sheet: str, base: Mapping[str, Row], local: Mapping[str, Row], remote: Mapping[str, Row], rows: Dict[str, Row],
    seen: Dict[str, Row],
) -> List[Conflict]:
    """兩邊都動過順序（重排，或加了新的列）的每一處：合成一個順序，改 rows 的那一欄；合不起來的留這台電腦的、seen 不往前

    只有一邊動過的，一列一列合的時候就對了。

    Args:
        sheet: 哪張工作表
        base: 上次同步時的樣子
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
    for place in places:  # 照列的先後，每次跑都一樣
        if place not in here or place not in there:
            continue
        members = places[place]
        before, mine, theirs = (_ordered(members, side, key) for side in (base, local, remote))
        numbers = {row_id: sort_order_key((local.get(row_id) or remote[row_id])[key]) for row_id in members}
        order = _joined(before, mine, theirs, numbers)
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


def _joined(
    before: Sequence[str], mine: Sequence[str], theirs: Sequence[str], numbers: Mapping[str, Tuple],
) -> Optional[List[str]]:
    """兩邊的順序合成一個：照重排過的那一邊，另一邊新增的插在它原本前一列的後面；兩邊重排得不一樣時為 None

    同一個地方兩邊都加了的，數字小的在前：一台刪掉「曲笛」、另一台刪掉它旁邊的「琵琶」，各自復原之後，兩個還是原本的先後。

    Args:
        before: 上次同步時的先後
        mine: 這台電腦的
        theirs: Google 上的
        numbers: 每一列排序欄的數字（sort_order_key）
    """
    common = set(before) & set(mine) & set(theirs)
    was, here, there = ([row_id for row_id in order if row_id in common] for order in (before, mine, theirs))
    if here != was and there != was and here != there:
        return None
    order, other = (list(mine), theirs) if here != was else (list(theirs), mine)
    place, known = 0, set(other)
    for row_id in other:
        if row_id in order:
            place = order.index(row_id) + 1
        else:
            while place < len(order) and order[place] not in known and numbers[order[place]] < numbers[row_id]:
                place += 1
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
