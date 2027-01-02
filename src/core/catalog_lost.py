# -*- coding: utf-8 -*-
"""
Google 上的工作表整張換過、或一次少掉很多列：不像是人一列一列刪的，整份先不合併，改成問人

有人刪掉整張程式用的工作表之後，舊版泠靈打開時會補一張空白的，新的泠靈照常合併就會把這台電腦的也清空。符合任一條就問：

    - 工作表的 ID 跟上次不同（刪掉重建的），而且上次有的列少了
    - 一次少掉 MANY 列以上，而且超過三分之一；上層的曲目或版本也一起不見的不算，那是刪了整首。看得出是別台的泠靈刪的也不問（_is_deleted_there）

要先問人、或正要把不見的放回去的那一次（leaves_pages），給人看的頁一格都不寫也不收：那時照程式用的工作表寫會把頁清空，
人打在頁上的字也沒有地方收。

讀進整份與送出之前都經 core/catalog_reconcile.py 的 reconciled，由它呼叫。選「照 Google 的」是這台電腦的也拿掉，
「放回去」是再送一次（core/catalog_answers.py）。

使用範例：
    lost = wiped_sheets(base, local, remote, Tabs(state.tabs, batch.sheet_ids, listed))
    [(each.sheet, len(each.row_ids)) for each in lost]
"""
from datetime import datetime
from typing import Collection, FrozenSet, Mapping, NamedTuple, Optional, Sequence, Set, Tuple

from core.catalog_conflicts import Conflict
from core.catalog_constants import SHEET_EDITIONS, SHEET_LOANS, SHEET_PARTS, SHEET_PERFORMANCES, SHEET_PIECES, STAMPS
from core.catalog_owners import OWNED_SHEETS, RECORDS, owners_of, uses_of
from core.catalog_rows import Rows
from core.catalog_trees import loose_rows

# 一次少掉幾列以上算很多
MANY = 20
# 在給人看的頁上有自己一列的工作表：頁面紀錄（SHEET_PAGE_RECORD）列著它的編號
_ON_PAGES = (SHEET_PIECES, SHEET_EDITIONS, SHEET_PARTS, SHEET_PERFORMANCES, SHEET_LOANS)


class Tabs(NamedTuple):
    """工作表的 ID 與頁上列著誰，看得出是不是整張換過

    Attributes:
        before: 上次每張工作表的 ID；不知道的不在裡面
        now: 現在的
        listed: 頁面紀錄現在列著的編號（listed_on_pages）；不知道的為 None
    """
    before: Mapping[str, str] = {}
    now: Mapping[str, str] = {}
    listed: Optional[FrozenSet[str]] = None

    def is_remade(self, sheet: str) -> bool:
        """這張工作表刪掉重建過"""
        before, now = self.before.get(sheet, ""), self.now.get(sheet, "")
        return bool(before and now) and before != now


def listed_on_pages(records: Sequence[Sequence[str]]) -> FrozenSet[str]:
    """頁面紀錄工作表（含標題列）列著的：頁上每一列的編號，與它是哪一首的"""
    return frozenset(row[index] for row in records[1:] for index in (0, 2) if len(row) > index and row[index])


def wiped_sheets(base: Rows, local: Rows, remote: Rows, tabs: Tabs) -> Tuple[Conflict, ...]:
    """不像是人一列一列刪的每一張工作表；都正常時是空的

    Args:
        base: 上次同步時的樣子，這台電腦送出去刪掉的已經不在裡面
        local: 這台電腦的；兩邊都刪掉了的不算少
        remote: Google 上現在的
        tabs: 工作表的 ID 與頁上列著誰
    """
    found = []
    for sheet, rows in base.items():
        missing = [row_id for row_id in rows if row_id not in remote[sheet] and row_id in local[sheet]]
        if not missing:
            continue
        alone = sum(all(owner in remote[name] for name, owner in owners_of(sheet, rows[row_id])) for row_id in missing)
        is_many = alone >= MANY and alone * 3 > len(rows)
        if tabs.is_remade(sheet) or is_many and not _is_deleted_there(sheet, missing, base, remote, tabs.listed):
            found.append(Conflict(sheet, tuple(missing), is_wiped=True))
    return tuple(found)


def _is_deleted_there(sheet: str, missing: Collection[str], base: Rows, remote: Rows, listed: Optional[FrozenSet[str]]) -> bool:
    """少掉的這幾列看得出是別台的泠靈刪的，不是人動了隱藏的工作表、也不是整份還原成舊版

    泠靈刪的時候頁上的那幾列一起拿掉（人只動隱藏的工作表時頁上還列著）、屬於它們的也一起刪，其他列的改動時間不會倒退。

    Args:
        sheet: 哪張工作表
        missing: 少了哪幾列
        base: 上次同步時的樣子
        remote: Google 上現在的
        listed: 頁面紀錄現在列著的編號
    """
    if sheet not in _ON_PAGES or not listed or listed & set(missing) or not listed & remote[sheet].keys():
        return False
    gone = {(sheet, row_id) for row_id in missing}
    if any(
        row_id in remote[name] and gone & set(owners_of(name, row)) for name, rows in base.items() for row_id, row in rows.items()
    ):
        return False
    return not any(
        _is_earlier(now.get(STAMPS[0], ""), rows[row_id].get(STAMPS[0], "")) for name, rows in base.items()
        for row_id, now in remote[name].items() if row_id in rows
    )


def _is_earlier(one: str, other: str) -> bool:
    """一個時間（ISO 8601）比另一個早；有一個不知道的不算"""
    try:
        return datetime.fromisoformat(one) < datetime.fromisoformat(other)
    except (ValueError, TypeError):
        return False


def leaves_pages(base: Rows, local: Rows, remote: Rows, tabs: Tabs) -> bool:
    """這一次給人看的頁先不寫也不收：有工作表整張換過要先問人，或這台電腦正要把不見的放回去

    正要放回去的：這台電腦有、Google 上沒有，而頁上還列著它，或 Google 上還有別的列指著它。紀錄（演出、外借）指著已經刪掉的不算：
    刪掉一首再復原時就是這樣，頁上那一列也已經拿掉了。

    Args:
        base: 上次同步時的樣子
        local: 這台電腦的
        remote: Google 上現在的
        tabs: 工作表的 ID 與頁上列著誰
    """
    if wiped_sheets(base, local, remote, tabs):
        return True
    lacking = {
        (sheet, row_id) for sheet, rows in local.items() for row_id in rows if row_id not in remote[sheet] and row_id not in base[sheet]
    }
    if not lacking:
        return False
    if any(row_id in (tabs.listed or ()) for _sheet, row_id in lacking):
        return True
    return any(
        place in lacking for sheet, rows in remote.items() for row in rows.values()
        for place in (*owners_of(sheet, row), *(used for _column, used in (() if sheet in RECORDS else uses_of(sheet, row))))
    )


def with_put_back(base: Rows, local: Rows, remote: Rows, tabs: Tabs, conflicts: Sequence[Conflict]) -> Rows:
    """工作表刪掉之後，別台電腦先放回去了的那幾列：放回去的是那一台的，不一定看過這台電腦已經送出去的

    跟上次看到的不同時分不出哪一邊比較新（改動時間是整列一個），當成不知道上次的樣子：只有一邊填了的留著，填得不同的由人選。

    有一邊正把它放回去的，底下的跟著回來：另一邊選了照 Google 的，底下的就都刪了，不是人一個一個刪的。底下的另外屬於的那一列
    （樂章）是另一邊刪掉的，兩邊要的不一樣：這一份也當成不知道上次的樣子，那個樂章才會由人選，不會無聲少一個聲部。中間的一列（版本）
    另一邊剛好還留著的，例如這台電腦改過、那一台沒看到，它底下的一樣跟著回來。自己都沒有地方放的一列（曲目兩邊都沒有了的樂章）不是放回去的，
    底下的照刪。

    Args:
        base: 上次同步時的樣子
        local: 這台電腦的
        remote: Google 上現在的
        tabs: 工作表的 ID
        conflicts: 記著要人選的；整張換過、這台電腦還沒選，別台就放回去了的

    Returns:
        接下來比對用的 base
    """
    waiting = {(conflict.sheet, row_id) for conflict in conflicts if conflict.holds for row_id in conflict.row_ids}
    result = dict(base)
    for sheet, rows in base.items():
        unsure = {
            row_id for row_id, row in rows.items() if (tabs.is_remade(sheet) or (sheet, row_id) in waiting) and row_id in local[sheet]
            and remote[sheet].get(row_id, row) != row
        }
        if unsure:
            result[sheet] = {row_id: row for row_id, row in rows.items() if row_id not in unsure}
    for here, there in ((local, remote), (remote, local)):
        back: Set[Tuple[str, str]] = set()  # 正放回去的那幾列底下的，另一邊還留著的也算
        loose = loose_rows(here, there)
        for sheet in OWNED_SHEETS:  # 上層的在前
            along = set()
            for row_id in here[sheet].keys() & result[sheet].keys():
                owners = [
                    (name, each) for name, each in owners_of(sheet, here[sheet][row_id]) if each in here[name] and (name, each) not in loose
                ]
                was = owners_of(sheet, result[sheet][row_id])  # 剛移進新的樂章的（整首改成一個樂章）不是跟著放回去
                lacking = [owner for owner in owners if owner[1] not in there[owner[0]] and owner in was]
                if not (back.intersection(owners) or any(each not in result[name] for name, each in lacking)):
                    continue
                back.add((sheet, row_id))
                if row_id not in there[sheet] or any(each in result[name] for name, each in lacking):
                    along.add(row_id)
            if along:
                result[sheet] = {row_id: row for row_id, row in result[sheet].items() if row_id not in along}
    return result
