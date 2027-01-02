# -*- coding: utf-8 -*-
"""
復原與重做：兩份內容差在哪裡（step_between）、兩步併成一步（joined）、把一步改回去（reverted）

改回去是三份的比對，跟收進別台電腦的改動同一套規則（core/catalog_merge.py）：以這一步改完的樣子當上次的，
這一步改之前的當這台電腦的，現在的當別台的。所以之後被別台電腦改過的那一格、重排過的順序不動，別台加的列也留著。

譜換到別列的（移到別首、給缺譜的聲部、對調）兩列當成一件事改回去，每一份譜改完至少有一處看得到（core/score_rows.py）：原本那一列
不在了、放上別的了，那一份就留在現在的那一列，算沒有動；放得回去、現在的那一列又留著的（別台改過它的名稱），譜照樣回去，聲部變成缺譜。

重做跟復原是同一件事：復原時真的改掉了什麼，再比成一步，重做就是把那一步改回去。譜庫自己填的欄（Drive 檔的 ID、檔名）
在那時候也一起記著，重做時譜不必再傳一次。

使用範例：
    step = step_between(before, after, Spot(piece_id="p1"))
    done = reverted(step, after)
    done.rows == before
"""
from dataclasses import replace
from typing import Collection, Dict, Iterable, List, Mapping, NamedTuple, Optional, Sequence, Set, Tuple

from core.catalog_conflicts import Place
from core.catalog_conflicts import typed_keys
from core.catalog_constants import (
    REGISTER, SHEET_COMPOSERS, SHEET_INSTRUMENTS, SHEET_PARTS, SHEET_PERFORMANCES, SHEET_PIECES, STAMPS,
)
from core.catalog_merge import Followed, merged, ordering
from core.catalog_owners import OWNED_SHEETS, RECORDS, USING_SHEETS, owner_of, owners_of, uses_of
from core.catalog_rows import Row, Rows
from core.catalog_steps import RowChange, Spot, Step
from core.score_rows import ShiftedScore, content_of, shifted_scores, without_scores


class Reverted(NamedTuple):
    """改回去的結果

    Attributes:
        rows: 改回去之後的內容
        skipped: 有幾處之後被別台電腦改過，沒有動；stayed 的不算在裡面
        stayed: 換過去的譜，原本那一列放不回去，留在現在的那一列的
    """
    rows: Rows
    skipped: int
    stayed: Tuple[ShiftedScore, ...] = ()


# --- 比出一步 ---

def step_between(before: Rows, after: Rows, spot: Spot, back: Collection[Place] = ()) -> Step:
    """before 到 after 改了什麼

    Args:
        before: 改之前的內容
        after: 改之後的內容
        spot: 改在哪裡
        back: 哪幾列可能換了位置；其他兩邊都有的列只比內容，不比先後
    """
    changes: List[RowChange] = []
    for sheet, now in after.items():
        old, found = before[sheet], []
        placed = [row_id for name, row_id in back if name == sheet and row_id in old and row_id in now]
        moved = _rows_above(old) if _is_reordered(old, now, placed) else {}
        above: Dict[bool, Dict[str, str]] = {}  # 刪掉的看原本的先後，新增的看現在的；用到才算
        for row_id in dict.fromkeys((*old, *now)):
            was, row = old.get(row_id), now.get(row_id)
            is_moved = row_id in moved and row_id in placed
            if (row is was or row == was) and not is_moved:
                continue
            if was is None or row is None:
                is_gone = row is None
                if is_gone not in above:
                    above[is_gone] = _rows_above(old if is_gone else now)
                found.append(RowChange(sheet, row_id, was, row, above[is_gone][row_id]))
                continue
            keys = [key for key in row if row[key] != was.get(key, "") and key not in STAMPS]
            if keys or is_moved:
                sides = ({key: side.get(key, "") for key in keys} for side in (was, row))
                found.append(RowChange(sheet, row_id, *sides, moved[row_id] if is_moved else "", is_moved))
        changes += [*found, *_neighbours(sheet, found, old, now)]
    return Step(spot, tuple(changes), loose=_loose(changes, before, after))


def _loose(changes: Sequence[RowChange], before: Rows, after: Rows) -> Tuple[Place, ...]:
    """這一步的時候就指著一列不在的東西的列：刪掉的曲目，演出紀錄照樣指著它。之後復原、重做時不必為它們留著或空著"""
    found = []
    for has, lacks, whole in (
        (after, before, {(change.sheet, change.row_id) for change in changes if change.before is None}),
        (before, after, {(change.sheet, change.row_id) for change in changes if change.after is None}),
    ):
        if not whole:
            continue
        found += (
            (sheet, row_id) for sheet in USING_SHEETS for row_id, row in lacks[sheet].items()
            if any(key in whole for _column, key in uses_of(sheet, row))
        )
        found += (
            (sheet, row_id) for sheet, row_id in whole
            if any(used not in has[parent] for _column, (parent, used) in uses_of(sheet, has[sheet][row_id]))
        )
    return tuple(sorted(set(found)))


def _rows_above(rows: Mapping[str, Row]) -> Dict[str, str]:
    """工作表上每一列的上一列；最前面那一列的是空字串"""
    return dict(zip(rows, ("", *rows)))


def _neighbours(sheet: str, found: Sequence[RowChange], old: Mapping[str, Row], now: Mapping[str, Row]) -> List[RowChange]:
    """動到順序的那幾處，沒有改到的列當時排在哪裡：別台電腦又重排過時，才合得出順序"""
    order = ordering(sheet)
    if order is None:
        return []
    touched = {change.row_id for change in found}
    places = {
        tuple((now.get(change.row_id) or old[change.row_id])[key] for key in order.owner) for change in found
        if change.is_whole or order.key in change.after
    }
    return [
        RowChange(sheet, row_id, {order.key: row[order.key]}, {order.key: row[order.key]}) for row_id, row in now.items()
        if row_id not in touched and tuple(row[key] for key in order.owner) in places
    ] if places else []


def steps_removing(rows: Rows, groups: Iterable[Collection[Place]]) -> List[Step]:
    """每一組各是只刪掉那幾列的一步，跟一組一組以 step_between 比出來的一樣；整份內容只看一遍，一次刪掉一百首才不會頓

    Args:
        rows: 刪掉之前的內容
        groups: 每一組刪掉哪幾列，都在 rows 裡
    """
    listed = [sorted(group) for group in groups]
    touched = {sheet for group in listed for sheet, _row_id in group}
    above = {sheet: _rows_above(rows[sheet]) for sheet in touched}
    places = {sheet: {row_id: place for place, row_id in enumerate(rows[sheet])} for sheet in touched}
    spots: Dict[str, Dict[Tuple[str, ...], List[str]]] = {}  # 有順序的工作表 → 哪一處 → 那一處的每一列
    for sheet in touched:
        order = ordering(sheet)
        for row_id, row in rows[sheet].items() if order is not None else ():
            spots.setdefault(sheet, {}).setdefault(tuple(row[key] for key in order.owner), []).append(row_id)
    everything = {place for group in listed for place in group}
    users: Dict[Place, List[Place]] = {}  # 要刪掉的列 → 哪幾列指著它
    for sheet in USING_SHEETS:
        for row_id, row in rows[sheet].items():
            for _column, key in uses_of(sheet, row):
                if key in everything:
                    users.setdefault(key, []).append((sheet, row_id))
    steps = []
    for group in listed:
        changes: List[RowChange] = []
        for sheet in (each for each in rows if each in touched):
            gone = sorted((row_id for name, row_id in group if name == sheet), key=places[sheet].__getitem__)
            changes += (RowChange(sheet, row_id, rows[sheet][row_id], None, above[sheet][row_id]) for row_id in gone)
            order = ordering(sheet)
            if order is None or not gone:
                continue
            here = {tuple(rows[sheet][row_id][key] for key in order.owner) for row_id in gone}
            beside = {row_id for spot in here for row_id in spots[sheet][spot]}.difference(gone)  # 跟 _neighbours 記的一樣
            for row_id in sorted(beside, key=places[sheet].__getitem__):
                side = {order.key: rows[sheet][row_id][order.key]}
                changes.append(RowChange(sheet, row_id, side, side))
        loose = {user for place in group for user in users.get(place, ())}.difference(group) | {  # 跟 _loose 記的一樣
            (sheet, row_id) for sheet, row_id in group
            if any(used not in rows[parent] for _column, (parent, used) in uses_of(sheet, rows[sheet][row_id]))
        }
        steps.append(Step(Spot(), tuple(changes), loose=tuple(sorted(loose))))
    return steps


def joined(first: Step, second: Step) -> Step:
    """兩步當成一步；改在哪裡、認它用的編號都照前面那一步。刪掉的列原本接在哪一列後面是大概的，要準的再經 with_places"""
    changes = {(change.sheet, change.row_id): change for change in first.changes}
    # 前面那一步刪掉的列原本接在誰後面 → 刪掉的那一列；後面那一步的「接在誰後面」是刪掉它之後看的，要換回原本的
    gone = {(change.sheet, change.follows): change.row_id for change in first.changes if change.after is None}
    for change in second.changes:
        passed: Set[str] = set()  # 刪了又放回來過的，一列接一列可能繞回原地：走過的不再走
        while change.after is None and (above := gone.get((change.sheet, change.follows))) is not None and above not in passed:
            passed.add(above)
            change = change._replace(follows=above)
        key = change.sheet, change.row_id
        early = changes.get(key)
        if early is None:
            changes[key] = change
            continue
        before = None if early.before is None else {**(change.before or {}), **early.before}
        after = None if change.after is None else {**(early.after or {}), **change.after}
        if before is None and after is None:
            del changes[key]
            continue
        is_back = early.after is None and change.before is None
        changes[key] = RowChange(
            *key, before, after, early.follows if early.is_whole or early.moved else change.follows,
            before is not None and after is not None and (is_back or early.moved),
        )
    return replace(
        first, changes=tuple(changes.values()), answers=(*first.answers, *second.answers),
        loose=tuple(sorted({*first.loose, *second.loose})), brought=(*first.brought, *second.brought),
    )


def with_places(step: Step, start: Rows, now: Rows) -> Step:
    """一次做好幾件併成的一步：刪掉的、刪了又放回來的列原本接在哪一列後面，照這一步開始時的先後查

    一段一段推回去的話，中間先加又刪掉的列不在記錄裡，就接不上了。放回來的還在原本的地方時不算換了位置。

    Args:
        step: 併好的（joined）
        start: 這一步開始時的內容
        now: 做完之後的內容；start 有、現在沒有、這一步也沒有刪的，是這段時間別處刪掉的，接在它上面那一列後面
    """
    changes: List[RowChange] = []
    for sheet in dict.fromkeys(change.sheet for change in step.changes):
        listed = [change for change in step.changes if change.sheet == sheet]
        gone = {change.row_id for change in listed if change.after is None}
        back = [change.row_id for change in listed if change.moved]
        above = _nearest_above(start[sheet], {*now[sheet], *gone}) if gone or back else {}
        is_moved = _is_reordered(start[sheet], now[sheet], back)
        for change in listed:
            if change.after is None or change.moved and is_moved:
                change = change._replace(follows=above.get(change.row_id, change.follows))
            elif change.moved and change.before == change.after:
                # 放回原本的地方，跟沒動過一樣；同一處別的列動過順序時，照樣要記得它排在哪裡（_neighbours）
                order = ordering(sheet)
                if order is None:
                    continue
                side = {order.key: (change.after or {}).get(order.key, "")}
                change = RowChange(sheet, change.row_id, side, side)
            elif change.moved:
                change = change._replace(follows="", moved=False)
            changes.append(change)
    return replace(step, changes=tuple(changes))


def _nearest_above(rows: Iterable[str], among: Collection[str]) -> Dict[str, str]:
    """每一列上面最近的、在 among 裡的那一列；沒有時為空字串"""
    found, above = {}, ""
    for row_id in rows:
        found[row_id] = above
        above = row_id if row_id in among else above
    return found


def _is_reordered(before: Mapping[str, Row], after: Mapping[str, Row], back: Collection[str]) -> bool:
    """放回來的這幾列（back）有沒有換了位置的：只看兩邊都有的列，接在後面的那一列不同"""
    if not back:
        return False
    early, late = _nearest_above(before, after), _nearest_above(after, before)
    return any(early[row_id] != late[row_id] for row_id in back if row_id in early and row_id in late)


def with_merged_composers(steps: Sequence[Step], before: Rows, after: Rows) -> Tuple[Step, ...]:
    """兩台電腦各加的同一位作曲家併成一位之後（core/catalog_merge.py 的 with_shared_composers），記的每一步跟著換成那一位；
    那不是人改的，不換的話復原會以為是別台電腦改過曲目

    Args:
        steps: 記的每一步
        before: 併之前的內容
        after: 併之後的內容
    """
    same = {
        old["composer_id"]: after[SHEET_PIECES][row_id]["composer_id"] for row_id, old in before[SHEET_PIECES].items()
        if after[SHEET_PIECES][row_id]["composer_id"] != old["composer_id"]
    }

    def replaced(side: Optional[Row]) -> Optional[Row]:
        """曲目的一邊換成併好的那一位"""
        return {**side, "composer_id": same[side["composer_id"]]} if side and side.get("composer_id") in same else side
    return tuple(replace(step, changes=tuple(
        change._replace(before=replaced(change.before), after=replaced(change.after)) if change.sheet == SHEET_PIECES else change
        for change in step.changes
    )) for step in steps) if same else tuple(steps)


def with_followed(steps: Sequence[Step], followed: Sequence[Followed]) -> Tuple[Step, ...]:
    """加進一項的樂章，指揮（獨奏）跟著那一項（core/catalog_item_credits.py），記的每一步也跟著：復原加它的那一步時不會以為是別台電腦改過，
    復原換指揮的那一步時它也一起換回去，還是一項

    Args:
        steps: 記的每一步，舊的在前
        followed: 加的那幾列
    """
    if not followed:
        return tuple(steps)
    found = list(steps)
    for each in followed:
        _with_it_added(found, each) or _with_it_along(found, each)
    return tuple(found)


def _with_it_added(steps: List[Step], followed: Followed) -> bool:
    """最近寫了那一列這一欄的一步，寫的換成跟著的；沒有這一步時回傳 False"""
    for place in reversed(range(len(steps))):
        changes = steps[place].changes
        own = next((change for change in changes if _writes(change, followed.row_id, followed.key)), None)
        if own is None:
            continue
        if own.after is not None and own.after[followed.key] == followed.before:
            told = own._replace(after={**own.after, followed.key: followed.after})
            steps[place] = replace(steps[place], changes=tuple(told if change is own else change for change in changes))
        return True
    return False


def _with_it_along(steps: List[Step], followed: Followed) -> None:
    """它跟著的那一列在哪幾步換過，它也一起：從最近的一步往回，到不是這台電腦換的為止"""
    value = followed.after
    for place in reversed(range(len(steps))):
        beside = next((change for change in steps[place].changes if _writes(change, followed.beside, followed.key)), None)
        if beside is None:
            continue
        if beside.is_whole or beside.after[followed.key] != value:
            return
        value = beside.before[followed.key]
        along = RowChange(SHEET_PERFORMANCES, followed.row_id, {followed.key: value}, {followed.key: beside.after[followed.key]})
        steps[place] = replace(steps[place], changes=(*steps[place].changes, along))


def _writes(change: RowChange, row_id: str, key: str) -> bool:
    """這一處改的是演出紀錄的這一列、這一欄；整列新增、刪掉的也是"""
    return (change.sheet, change.row_id) == (SHEET_PERFORMANCES, row_id) and (change.is_whole or key in change.after)


# --- 改回去 ---

def reverted(
    step: Step, rows: Rows, moves: Optional[Sequence[ShiftedScore]] = None, taken: Collection[str] = (),
) -> Reverted:
    """把一步改回去；之後被別台電腦改過的不動，換到別列的譜不會因此哪裡都沒有

    Args:
        step: 要改回去的一步
        rows: 現在的內容
        moves: 換了一列的譜；只改回其中一部分時由呼叫端給全部的，省略時從 step 看
        taken: 別台已經放上別的、還在等人選的那幾列（分譜的編號）：換走的譜也放不回去
    """
    moves, parts = shifted_scores(step.changes) if moves is None else moves, rows[SHEET_PARTS]
    gone_on = _gone_on(moves, parts)
    full = {each.source for each in moves if each.source in taken and content_of(parts.get(each.source)) != each.content}
    full |= {each.source for each in gone_on}
    held = {each.target for each in moves if each.source in full and content_of(parts.get(each.target)) == each.content}
    while True:
        found, skipped = _reverted(_holding(step, held | full), rows)
        now = found[SHEET_PARTS]
        # 會從現在的那一列拿掉，原本的那一列又放不回去的：留在現在的那一列，再改一次
        stuck = {
            each.target for each in moves if content_of(parts.get(each.target)) == each.content
            and each.content not in (content_of(now.get(each.target)), content_of(now.get(each.source)))
        } - held
        if not stuck:
            break
        held |= stuck
    twice = [
        each.target for each in moves if content_of(now.get(each.target)) == each.content == content_of(now.get(each.source))
        and content_of(parts.get(each.source)) != each.content
    ]
    stayed = tuple(dict.fromkeys((*(each for each in moves if each.target in held), *gone_on)))
    return Reverted(without_scores(found, twice), len(skipped - {(SHEET_PARTS, each.source) for each in stayed}), stayed)


def _gone_on(moves: Sequence[ShiftedScore], parts: Mapping[str, Row]) -> List[ShiftedScore]:
    """之後又被接著移到第三處的：放回原本那一列的話會兩處各有一份。target 換成現在在哪一列

    本來就有一份一樣的不算：原本那一列空出來之後才換上它的才是。
    """
    found, places = [], {}
    for each in moves:
        places.setdefault(each.content, set()).update((each.source, each.target))
    for each in moves:
        if any(content_of(parts.get(row_id)) == each.content for row_id in places[each.content]):
            continue  # 還在動過的這幾列裡
        since = next((parts[row_id][STAMPS[0]] for row_id in (each.source, each.target) if row_id in parts), "")
        now = next((row_id for row_id, row in parts.items() if content_of(row) == each.content and row[STAMPS[0]] >= since), None)
        found += [each._replace(target=now)] if since and now is not None else []
    return found


def _holding(step: Step, held: Collection[str]) -> Step:
    """去掉這幾列（分譜的編號）譜的改動；這一步才新增的整列留著"""
    if not held:
        return step
    changes = []
    for change in step.changes:
        if change.sheet == SHEET_PARTS and change.row_id in held:
            if change.is_whole:
                continue
            change = change._replace(**{
                name: {key: value for key, value in side.items() if key not in REGISTER}
                for name, side in (("before", change.before), ("after", change.after))
            })
        changes.append(change)
    return replace(step, changes=tuple(changes))


def _reverted(step: Step, rows: Rows) -> Tuple[Rows, Set[Place]]:
    """把一步的每一列各自改回去：改回去之後的內容，與沒有動的是哪幾處；參數同 reverted"""
    skipped: Set[Place] = set()
    changes: Dict[str, List[RowChange]] = {}
    for change in step.changes:
        changes.setdefault(change.sheet, []).append(_only_own(change, rows))
    then, wanted, now = ({sheet: {} for sheet in rows} for _side_of in range(3))  # 這一步改完的、要改回去的、現在的
    for sheet, listed in changes.items():
        skipped |= {(sheet, change.row_id) for change in listed if _is_gone(change, rows[sheet]) and change.before != change.after}
        listed = [change for change in listed if not _is_gone(change, rows[sheet])]
        now[sheet] = {change.row_id: row for change in listed if (row := rows[sheet].get(change.row_id)) is not None}
        now[sheet].update(_newcomers(sheet, listed, rows[sheet]))
        then[sheet] = {change.row_id: _side(change, change.after, rows[sheet]) for change in listed if change.after is not None}
        wanted[sheet] = {change.row_id: _side(change, change.before, rows[sheet]) for change in listed if change.before is not None}
    both = merged(then, wanted, now)
    sides = {sheet: dict(both.rows[sheet]) for sheet in changes}
    for conflict in both.conflicts:
        for sheet, row_id in conflict.places:
            _keep_now(sides[sheet], row_id, now[sheet].get(row_id), conflict.keys)
        skipped.add((conflict.sheet, conflict.row_ids[0]))
    found = {**rows, **{sheet: _placed(listed, rows[sheet], now[sheet], sides[sheet]) for sheet, listed in changes.items()}}
    kept = _still_used(step, rows, found, skipped)
    for sheet in {sheet for sheet, _row_id in kept}:
        found[sheet] = {
            row_id: found[sheet].get(row_id, row) for row_id, row in rows[sheet].items()
            if row_id in found[sheet] or (sheet, row_id) in kept
        }
    _without_lost(step, rows, found, skipped)
    return found, skipped


def _only_own(change: RowChange, rows: Rows) -> RowChange:
    """改回去的只有人改的：

    - 這一步替一種樂器在樂器對照加了一列，別台電腦之後在同一列改了別的欄的，只有這一步填的那幾格，不是整列拿掉
    - 還是同一個檔、只換了檔名的，檔名照現在的：Drive 上已經叫那個名稱，寫回舊的就不會再改它
    """
    if change.sheet == SHEET_PARTS and not change.is_whole:
        before, after = change.before, change.after
        if before.get("drive_file_id") == after.get("drive_file_id") and "file_name" in {*before, *after}:
            sides = ({key: value for key, value in side.items() if key != "file_name"} for side in (before, after))
            return change._replace(**dict(zip(("before", "after"), sides)))
    row = rows[change.sheet].get(change.row_id)
    is_shared = change.sheet == SHEET_INSTRUMENTS and change.before is None and row is not None and any(
        row[key] != change.after[key] for key in typed_keys(change.sheet) if key != "sort_order"
    )
    return added_cells(change) if is_shared else change


def added_cells(change: RowChange) -> RowChange:
    """樂器對照新增的一列，當成人在那幾格填了字：空著的照內建的，那一列本來就看得到"""
    filled = [key for key in typed_keys(change.sheet) if key not in ("id", "sort_order") and change.after[key]]
    return change._replace(before=dict.fromkeys(filled, ""), after={key: change.after[key] for key in filled})


def _without_lost(step: Step, rows: Rows, found: Dict[str, Mapping[str, Row]], skipped: Set[Place]) -> None:
    """改回去之後指到的那一列已經不在時：主人不在的不拿回來，只是用到的留現在的值，都算沒有動；那時就不在的照原樣

    拿回來的演出、這場人數與外借照樣指著：刪掉一首時本來就留著它們的（core/catalog_owners.py），曲目拿回來才接得上。

    Args:
        step: 改回去的這一步
        rows: 現在的內容
        found: 改回去之後的內容，改在這裡
        skipped: 沒有動的，加在這裡
    """
    def is_there(key: Place) -> bool:
        """改回去之後有沒有這一列"""
        return key[1] in found[key[0]]
    for sheet in dict.fromkeys((*OWNED_SHEETS, *found)):  # 上層的先看：版本不拿回來，它的分譜也不拿回來
        side, kept = found[sheet], {}
        for row_id, row in side.items():
            now = rows[sheet].get(row_id)
            if row is now:
                continue
            if now is None and not all(is_there(owner) for owner in owners_of(sheet, row)):
                skipped.add((sheet, row_id))
                kept[row_id] = None
                continue
            missing = {
                column: now[column] if now else "" for column, key in uses_of(sheet, row)
                if not is_there(key) and (sheet not in RECORDS if now is None else now[column] != row[column])
            }
            if missing and (sheet, row_id) not in step.loose:
                skipped.add((sheet, row_id))
                kept[row_id] = {**row, **missing}
        if kept:
            found[sheet] = {
                row_id: kept.get(row_id, row) for row_id, row in side.items() if kept.get(row_id, row) is not None
            }


def _is_gone(change: RowChange, rows: Mapping[str, Row]) -> bool:
    """這一步改過幾欄的列，現在整列都不在了"""
    return not change.is_whole and change.row_id not in rows


def _side(change: RowChange, cells: Row, rows: Mapping[str, Row]) -> Row:
    """這一列在一步的一邊是什麼樣子：沒有改到的欄照現在的；整列的是當時的整列"""
    return cells if change.is_whole else {**rows[change.row_id], **cells}


def _newcomers(sheet: str, changes: Sequence[RowChange], rows: Mapping[str, Row]) -> Dict[str, Row]:
    """動到順序的那幾處，這一步之後才有的列"""
    order = ordering(sheet)
    if order is None:
        return {}
    known = {change.row_id for change in changes}
    owners = [
        rows.get(change.row_id) or change.before or change.after for change in changes
        if order.key in (change.after or change.before)
    ]
    places = {tuple(row[key] for key in order.owner) for row in owners}
    return {
        row_id: row for row_id, row in rows.items()
        if places and row_id not in known and tuple(row[key] for key in order.owner) in places
    }


def _keep_now(side: Dict[str, Row], row_id: str, row: Optional[Row], keys: Sequence[str]) -> None:
    """別台電腦也改過的留著現在的樣子

    Args:
        side: 合好的一張工作表，改在這裡
        row_id: 哪一列
        row: 現在的這一列；沒有時為 None
        keys: 哪幾欄；整列的是空的
    """
    if row is None:
        side.pop(row_id, None)
    else:
        side[row_id] = {**side[row_id], **{key: row[key] for key in keys}} if keys and row_id in side else row


def _placed(
    changes: Sequence[RowChange], rows: Mapping[str, Row], now: Mapping[str, Row], side: Mapping[str, Row],
) -> Dict[str, Row]:
    """一張工作表換上改回去的列；拿回來的、換了位置的放回原本接著的那一列後面

    Args:
        changes: 這一步在這張工作表改的
        rows: 現在的全部的列
        now: 其中看過的
        side: 看過的改回去之後；沒有的是拿掉了
    """
    result = {row_id: side.get(row_id, row) for row_id, row in rows.items() if row_id not in now or row_id in side}
    back = [change for change in changes if change.row_id in side and (change.moved or change.row_id not in rows)]
    for change in back:
        result.pop(change.row_id, None)  # 換了位置的也重新放
    if not back:
        return result
    order = list(result)
    while back:
        # 接著的那一列也要拿回來的，等它先回來；那一列已經不在的放最後
        change = next((each for each in back if not each.follows or each.follows in result), back[0])
        back.remove(change)
        above = order.index(change.follows) if change.follows in result else len(order) if change.follows else -1
        order.insert(above + 1, change.row_id)
        result[change.row_id] = side[change.row_id]
    return {row_id: result[row_id] for row_id in order}


def _still_used(step: Step, rows: Rows, found: Rows, skipped: Set[Place]) -> Set[Place]:
    """新增的列改回去時不能拿掉的：別台電腦已經用到它，或改過它底下的；那時就指著它的（刪掉的曲目排進過的演出）不算

    匯入一首之後別台電腦填了它的人數，復原時整首留著，不是只剩那一個聲部，也不留下找不到曲目的列。

    Args:
        step: 改回去的這一步
        rows: 現在的內容
        found: 改回去之後的內容
        skipped: 沒有動的；因為有人在用而留著的加進來
    """
    removed = {
        (change.sheet, change.row_id) for change in step.changes
        if change.before is None and change.row_id in rows[change.sheet] and change.row_id not in found[change.sheet]
    }
    if not removed:
        return set()

    def top(key: Place) -> Place:
        """這一列屬於這一步新增的哪一列；上面沒有時是它自己"""
        owner = owner_of(key[0], rows[key[0]][key[1]])
        return top(owner) if owner in removed else key

    def used_by(sheet: str, row: Row) -> Set[Place]:
        """這一列屬於、用到的，要拿掉的列"""
        return {*owners_of(sheet, row), *(key for _column, key in uses_of(sheet, row))} & removed
    held = {
        key for sheet, side in found.items() for row_id, row in side.items()
        for key in (used_by(sheet, row) if (sheet, row_id) not in step.loose else removed.intersection(owners_of(sheet, row)))
    }
    tops = {top(key) for key in held}
    kept = {key for key in removed if top(key) in tops}
    for sheet, row_id in tuple(kept):
        kept |= used_by(sheet, rows[sheet][row_id])
    skipped |= {key for key in tops if key[0] != SHEET_COMPOSERS}
    return kept
