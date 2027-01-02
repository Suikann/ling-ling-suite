# -*- coding: utf-8 -*-
"""
這台電腦改了、還沒送到 Google 的：要寫哪幾格、送的時候人又改了怎麼辦、回應沒收到怎麼認、還有幾處

沒有另外記一份「要送什麼」：還沒送的就是內容跟 base（上次同步時的樣子）的差，合在一起（core/catalog_merge.py）之後比出來。
只另外記最後一次送出去的是什麼（sent）：回應沒收到時，之後讀到 Google 上已經是那個值，才知道是自己寫的、不是別人改的。

使用範例：
    both = merged(acknowledged(base, sent, remote), taken_back(local, base, sent, remote), remote)
    out = outgoing(both, remote)
    …以一個請求寫進去…
    done = settled(local, 現在的內容, both, out, base)     # 送的時候人又改的留著，下次再送
    len(unsent_places(done.base, done.rows, done.conflicts))
"""
from dataclasses import dataclass, field, replace
from types import MappingProxyType
from typing import AbstractSet, Dict, FrozenSet, Mapping, Sequence, Set, Tuple

from core.catalog_conflicts import Conflict, Place, their_parts, undecided
from core.catalog_constants import (
    FILLED_COLUMNS, REGISTER, SHEET_COMPOSERS, SHEET_DURATIONS, SHEET_EDITIONS, SHEET_HEADERS, SHEET_INSTRUMENTS, SHEET_MOVEMENTS,
    SHEET_PARTS, SHEET_PIECES, STAMPS,
)
from core.catalog_item_credits import one_by_item, with_newcomers, without_alike
from core.catalog_merge import Merged, merged, ordering
from core.catalog_owners import owner_of
from core.catalog_rows import Row, Rows
from core.catalog_steps import Step
from core.score_rows import with_scores_of_both


@dataclass(frozen=True)
class Outgoing:
    """要寫進 Google 的，都是工作表 → 編號

    Attributes:
        cells: 要改的列 → 要改的欄與值
        added: 要新增的列
        removed: 要刪掉的列
    """
    cells: Mapping[str, Mapping[str, Row]] = field(default_factory=dict)
    added: Mapping[str, Mapping[str, Row]] = field(default_factory=dict)
    removed: Mapping[str, FrozenSet[str]] = field(default_factory=dict)

    @property
    def is_empty(self) -> bool:
        """沒有要寫的"""
        return not any(any(rows.values()) for rows in (self.cells, self.added, self.removed))

    @property
    def sent(self) -> Rows:
        """送出去之前要記下的：每一列寫了哪幾欄、什麼值；刪掉的列是空的"""
        sheets = {
            sheet: {
                **self.cells.get(sheet, {}), **self.added.get(sheet, {}), **{row_id: {} for row_id in self.removed.get(sheet, ())},
            }
            for sheet in dict.fromkeys((*self.cells, *self.added, *self.removed))
        }
        return {sheet: rows for sheet, rows in sheets.items() if rows}


def outgoing(both: Merged, remote: Rows, held: AbstractSet[str] = frozenset()) -> Outgoing:
    """合好之後，Google 上要改哪幾格：兩邊改到同一格的不寫；新的一列裡要人選的那一格（樂器的名稱、跟著那一項的指揮）先空著

    Args:
        both: 合好的
        remote: Google 上現在的
        held: 先不寫登記的檔、也先不刪的分譜：Drive 上的內容還沒換好
    """
    cells: Dict[str, Dict[str, Row]] = {}
    added: Dict[str, Dict[str, Row]] = {}
    removed: Dict[str, FrozenSet[str]] = {}
    unsettled = undecided(both.conflicts)
    for sheet, rows in both.rows.items():
        theirs = remote[sheet]
        for row_id, row in rows.items():
            there = theirs.get(row_id)
            if row is there or row == there or (sheet, row_id, "") in unsettled:
                continue
            if there is None:
                # 登記的檔裡還是舊的內容：先寫成還沒上傳的，換好再登記
                is_held = sheet == SHEET_PARTS and row_id in held
                blank = [*(("drive_file_id", "file_name") if is_held else ()), *(key for key in row if (sheet, row_id, key) in unsettled)]
                added.setdefault(sheet, {})[row_id] = {**row, **dict.fromkeys(blank, "")} if blank else row
                continue
            skipped = REGISTER if sheet == SHEET_PARTS and row_id in held else ()
            changed = {
                key: value for key, value in row.items()
                if value != there.get(key, "") and key not in skipped and (sheet, row_id, key) not in unsettled
            }
            if sheet == SHEET_PARTS and "drive_file_id" in changed:
                # 換了檔就三欄一起寫：舊版泠靈沒有寫內容指紋，there 的是照 Drive 填的，只寫換掉的檔時別台會以為沒有內容
                changed.update({key: row[key] for key in REGISTER})
            if any(key not in STAMPS for key in changed):
                cells.setdefault(sheet, {})[row_id] = changed
        gone = frozenset(
            row_id for row_id in theirs
            if row_id not in rows and (sheet, row_id, "") not in unsettled and not (sheet == SHEET_PARTS and row_id in held)
        )
        if gone:
            removed[sheet] = gone
    return Outgoing(cells, added, removed)


def with_fingerprints(out: Outgoing, rows: Rows, contents: Mapping[str, str]) -> Outgoing:
    """連同要改正的內容指紋（core/catalog_unsent_scores.py 的 outdated_fingerprints）

    Args:
        out: 原本要寫的
        rows: 合好的內容；這時又換成別的內容的不寫
        contents: 分譜的編號 → Drive 上真的內容
    """
    parts, cells = rows[SHEET_PARTS], dict(out.cells.get(SHEET_PARTS, {}))
    for part_id, md5 in contents.items():
        if part_id in parts and parts[part_id]["md5"] == md5:
            cells[part_id] = {**cells.get(part_id, {}), "md5": md5}
    return replace(out, cells={**out.cells, SHEET_PARTS: cells}) if cells else out


def written_again(out: Outgoing, both: Merged, remote: Rows, untold: Mapping[str, str], device: str) -> Tuple[Outgoing, Merged]:
    """連同要再寫一次的那幾份譜（core/catalog_unsent_scores.py 的 untold_parts）：內容指紋與什麼時候、在哪裡改的。時間一定不一樣，
    別台才看得出試算表改過、重新讀

    Args:
        out: 原本要寫的
        both: 合好的
        remote: Google 上現在的
        untold: 分譜 → 什麼時候換好的；Google 上這時已經是別的內容的不寫
        device: 這台電腦的代號
    """
    parts, there = dict(both.rows[SHEET_PARTS]), remote[SHEET_PARTS]
    cells = dict(out.cells.get(SHEET_PARTS, {}))
    for part_id, at in untold.items():
        part = parts.get(part_id)
        if part is None or part_id not in there or any(part[key] != there[part_id][key] for key in ("drive_file_id", "md5")):
            continue
        parts[part_id] = {**part, **dict(zip(STAMPS, (at, device)))}
        cells[part_id] = {**cells.get(part_id, {}), **{key: parts[part_id][key] for key in ("md5", *STAMPS)}}
    if not untold:
        return out, both
    return replace(out, cells={**out.cells, SHEET_PARTS: cells}), replace(both, rows={**both.rows, SHEET_PARTS: parts})


def without_unseen(out: Outgoing, remote: Rows, seen: AbstractSet[str]) -> Outgoing:
    """要放回去的分譜裡，登記的檔這一次還沒問過 Drive 的先不寫：送的時候才看到它們不見了，放回去的可能是更早的一列。下一次送之前就會問

    問過之後才把譜移到別列的也是：原本登記著那個檔的那一列一起等，不然這時關掉，別台哪裡都看不到那一份。

    Args:
        out: 原本要寫的
        remote: Google 上現在的
        seen: 問過的、不必問的 Drive 檔
    """
    added = out.added.get(SHEET_PARTS, {})
    left = {row_id: row for row_id, row in added.items() if not (row["md5"] and row["drive_file_id"]) or row["drive_file_id"] in seen}
    if len(left) == len(added):
        return out
    files = {row["drive_file_id"] for row_id, row in added.items() if row_id not in left}
    givers = {row_id for row_id, row in remote[SHEET_PARTS].items() if row["drive_file_id"] in files}
    cells = {
        row_id: {key: value for key, value in row.items() if row_id not in givers or key not in (*REGISTER, *STAMPS)}
        for row_id, row in out.cells.get(SHEET_PARTS, {}).items()
    }
    return Outgoing(
        {**out.cells, SHEET_PARTS: {row_id: row for row_id, row in cells.items() if row}}, {**out.added, SHEET_PARTS: left},
        {**out.removed, SHEET_PARTS: out.removed.get(SHEET_PARTS, frozenset()) - givers},
    )


def written(rows: Rows, out: Outgoing) -> Rows:
    """rows 寫進 out 之後的樣子；rows 裡沒有的列不改"""
    result: Dict[str, Mapping[str, Row]] = {}
    for sheet, there in rows.items():
        cells, added, removed = out.cells.get(sheet, {}), out.added.get(sheet, {}), out.removed.get(sheet, frozenset())
        result[sheet] = there if not (cells or added or removed) else {
            **{row_id: {**row, **cells.get(row_id, {})} for row_id, row in there.items() if row_id not in removed}, **added,
        }
    return result


def acknowledged(base: Rows, sent: Rows, remote: Rows) -> Rows:
    """上次送出去、不知道有沒有寫進去的：Google 上已經是那個值的算寫進去了，base 跟著往前

    Args:
        base: 上次同步時的樣子
        sent: 上次送出去的（Outgoing.sent）
        remote: Google 上現在的
    """
    result = dict(base)
    for sheet, rows in sent.items():
        known = dict(base[sheet])
        for row_id, row in rows.items():
            old, there = base[sheet].get(row_id), remote[sheet].get(row_id)
            if there is None or not row:
                if there is None and not row:
                    known.pop(row_id, None)  # 刪好了：這台電腦又放回去的，才看得出要再送
                continue
            if old is None:
                # 最後是這台寫的：寫進去了，跟送的時候不一樣的是人之後改的。最後是別台寫的說不準，可能兩台都把同一首拿回來、這台的
                # 沒有寫進去：一樣的那幾格算看過，填得不同的才問，不會無聲不見。
                # 送的不是整列的是別台剛加、這台補了幾欄或只重排過順序的：補的那幾欄算看過，其他的當成還沒看過
                is_ours = row.get("id") and row.get("changed_by", "") == there.get("changed_by", "")
                ours = row if is_ours else _own_cells(sheet, row, there)
                if ours:
                    known[row_id] = {**dict.fromkeys(there, ""), SHEET_HEADERS[sheet][0]: row_id, **ours}
            else:
                known[row_id] = {**old, **{key: value for key, value in row.items() if there.get(key, "") == value}}
        result[sheet] = known
    return result


def taken_back(rows: Rows, base: Rows, sent: Rows, remote: Rows) -> Rows:
    """別台剛加的那一列，這台上次補了幾欄、正在送或沒收到回應時就復原了：寫進去了的，那幾欄清掉，別台填的留著

    兩台同時替同一種樂器選聲部組就是這樣：樂器對照加的是同一列。不清掉的話，復原會無聲失效。

    Args:
        rows: 這台電腦現在的
        base: 上次同步時的樣子
        sent: 上次送出去的（Outgoing.sent）
        remote: Google 上現在的

    Returns:
        這台電腦接下來要拿去合的；沒有這種列時就是 rows
    """
    result = dict(rows)
    for sheet, listed in sent.items():
        back = {
            row_id: {**remote[sheet][row_id], **dict.fromkeys(ours, "")} for row_id, row in listed.items()
            if not row.get(SHEET_HEADERS[sheet][0]) and row_id not in rows[sheet] and row_id not in base[sheet] and row_id in remote[sheet]
            and (ours := _own_cells(sheet, row, remote[sheet][row_id]))
        }
        if back:
            result[sheet] = {**rows[sheet], **back}
    return result if any(result[sheet] is not rows[sheet] for sheet in rows) else rows


def _own_cells(sheet: str, row: Row, there: Row) -> Row:
    """送出去的幾欄裡，人填的、Google 上已經是那個值的；順序與泠靈填的不算"""
    order = ordering(sheet)
    return {
        key: value for key, value in row.items()
        if value and key not in FILLED_COLUMNS[sheet] and not (order and key == order.key) and there.get(key, "") == value
    }


def settled(
    before: Rows, now: Rows, both: Merged, out: Outgoing, base: Rows, remote: Rows, steps: Sequence[Step] = (),
) -> Merged:
    """寫進去之後，這台電腦接下來的內容與 base

    送的時候人又改的留著：只有那一格 base 往前，下次再送；那一格 Google 上同時也改過的，算兩邊改到同一格。

    Args:
        before: 送的那一份內容
        now: 現在的內容
        both: before 跟 Google 上的合好的
        out: 寫進去的
        base: 合的時候的 base
        remote: 寫之前 Google 上的
        steps: 做過與復原掉的每一步（with_scores_of_both）
    """
    next_base = written(both.base, out)
    if now is before:
        return replace(both, base=next_base)
    there = written(remote, out)
    now = taken_back(now, base, out.sent, there)
    again = with_newcomers(merged(before, now, both.rows), before, now, both.rows)
    kept: Dict[str, Dict[str, Row]] = {}
    for conflict in again.conflicts:
        for sheet, row_id in conflict.places:
            rows, old = kept.setdefault(sheet, dict(next_base[sheet])), base[sheet].get(row_id)
            if conflict.keys and row_id in rows:
                # 上次同步時還沒有的（送到一半復原放回來、別台也放回來了的），照送之前的，沒有的是空白：下次才比得出兩邊不同
                seen = old if old is not None else again.base[sheet][row_id]
                rows[row_id] = {**rows[row_id], **{key: seen.get(key, "") for key in conflict.keys}}
            elif not conflict.keys and old is not None:
                rows[row_id] = old
            elif not conflict.keys:
                rows.pop(row_id, None)  # 送的時候才從 Google 收進來的，還沒選好之前下次照樣算新的
    conflicts = {
        (conflict.places, conflict.keys): conflict
        for conflict in (*both.conflicts, *(each.seen_in(there) for each in again.conflicts))
    }
    asked = one_by_item(tuple(conflicts.values()), again.rows, there)
    kept_rows = with_scores_of_both(again.rows, now, both.rows, their_parts(asked), steps)
    return without_alike(Merged(kept_rows, {**next_base, **kept}, asked, (*both.followed, *again.followed)))


def unsent_places(
    base: Rows, rows: Rows, conflicts: Sequence[Conflict] = (), held: AbstractSet[str] = frozenset(), sent: Rows = MappingProxyType({}),
) -> Set[Place]:
    """還沒寫進 Google 上的譜庫目錄的有哪幾處：曲目、版本、樂章與時長都算在那首曲目；要人選的不算

    Args:
        base: 上次同步時的樣子
        rows: 這台電腦現在的
        conflicts: 兩邊改到同一格的
        held: 先不寫登記的檔的分譜（outgoing）
        sent: 送出去了、還不知道有沒有寫進去的：人已經改回原樣的也算，Google 上可能是改回去之前的
    """
    unsettled = undecided(conflicts) | {
        (SHEET_PARTS, row_id, key) for row_id in held for key in (REGISTER if row_id in rows[SHEET_PARTS] else ("",))
    }
    new_composers: Set[Place] = set()
    places: Set[Place] = set()
    for sheet, now in rows.items():
        before = base[sheet]
        doubtful = sent.get(sheet, {})
        for row_id in dict.fromkeys((*now, *before, *doubtful)):
            row, old, in_doubt = now.get(row_id), before.get(row_id), row_id in doubtful
            if (row is old or row == old) and not in_doubt or (sheet, row_id, "") in unsettled:
                continue
            if row is None or old is None or in_doubt or any(
                value != old.get(key, "") and key not in STAMPS and (sheet, row_id, key) not in unsettled
                for key, value in row.items()
            ):
                if sheet == SHEET_COMPOSERS and old is None:
                    new_composers.add((sheet, row_id))
                else:
                    # 兩邊都沒有了、只剩送過幾欄的，不知道是哪一首的
                    places.add(_place(sheet, row_id, row or old or {**dict.fromkeys(SHEET_HEADERS[sheet], ""), **doubtful[row_id]}, rows))
    return places or new_composers  # 作曲家多半是跟著曲目一起加的，不另外算


def _place(sheet: str, row_id: str, row: Row, rows: Rows) -> Place:
    """一列算哪一處：曲目的事都算在那首曲目"""
    if sheet in (SHEET_EDITIONS, SHEET_MOVEMENTS, SHEET_DURATIONS):
        parent, owner_id = owner_of(sheet, row) or (SHEET_PIECES, "")
        return SHEET_PIECES, owner_id if parent == SHEET_PIECES else rows[parent].get(owner_id, {}).get("piece_id", "")
    return sheet, row_id

