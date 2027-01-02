# -*- coding: utf-8 -*-
"""
一處只有一份總譜，看得到的只有一列：多了一列的話，其中一份在畫面上看不到，也沒有人說

兩件事都在這裡：

    - 跟 Google 上的合之前：兩邊在同一處放了、換了不同列的總譜，是同一份，不是兩份（shared_scores）。這台電腦的那一列換成 Google 上那一列的
      編號（renumbered），接著照平常合：內容不同就是兩邊改到同一份，由人選（core/catalog_merge.py）
    - 換過內容之後：不管哪一條路又放回、搬來一列（重做、選了照 Google 的、拿回來、樂章改回整首、兩台都寫好了才讀到），只留一列
      （with_one_score）。沒有留下的那份記成它換掉的（with_left_scores），在「以前的譜」換得回來。別台拿掉那一列、這台從
      Google 收進來才知道的，跟別台刪掉的聲部一樣：在「刪掉和換掉的」拿得回來，「以前的譜」沒有

使用範例：
    names = shared_scores(base, state.rows, remote)      # {"這台那一列": "Google 上那一列"}
    if names:
        state = renumbered(state, names)
    one = with_one_score(before, rows, base, prefers_new=True)
    thrown = with_left_scores(state.thrown, one.names, one.left, now, new_mark)
"""
import json
from dataclasses import replace
from datetime import datetime
from types import MappingProxyType
from typing import Callable, Dict, List, Mapping, NamedTuple, Sequence, Tuple

from core.catalog_constants import REGISTER, SHEET_PARTS
from core.catalog_models import is_true
from core.catalog_rows import Row, Rows
from core.catalog_state import CatalogState, as_json, packed, unpacked
from core.catalog_steps import RowChange, Spot, Step
from core.catalog_thrown import Thrown


def _spot(row: Row) -> Tuple[str, str]:
    """一列分譜在哪一處：版本，樂章"""
    return row["edition_id"], row["movement_id"]


def _scores(rows: Rows) -> Dict[Tuple[str, str], List[str]]:
    """哪一處 → 那裡的每一列總譜，依先後；看得到的是第一列"""
    found: Dict[Tuple[str, str], List[str]] = {}
    for row_id, row in rows[SHEET_PARTS].items():
        if is_true(row["is_score"]):
            found.setdefault(_spot(row), []).append(row_id)
    return found


def other_score(rows: Rows, row: Row) -> str:
    """row 是總譜時，同一處看得到的那一列總譜的編號；沒有時、row 不是總譜時是空字串"""
    return next(iter(_scores(rows).get(_spot(row), ())), "") if is_true(row["is_score"]) else ""


# --- 合之前 ---

def shared_scores(base: Rows, local: Rows, remote: Rows) -> Dict[str, str]:
    """這台電腦放上、換過，Google 上沒有的總譜那一列 → Google 上同一處、別台放上、換過，這台沒有的那一列；沒有這種時是空的

    兩台各放了第一份，或一台刪掉又放了新的、另一台換了舊的那一份，都是這樣。只有一邊動過的不算：照平常合就只剩一列。

    Args:
        base: 上次同步時的樣子
        local: 這台電腦的
        remote: Google 上現在的
    """
    known, mine, theirs = (side[SHEET_PARTS] for side in (base, local, remote))

    def is_changed(row_id: str, row: Row) -> bool:
        """上次同步之後才放上的，或換過內容"""
        return row_id not in known or known[row_id]["md5"] != row["md5"]
    there = {spot: row_ids for spot, row_ids in _scores(remote).items() if row_ids[0] not in mine}
    if not there:
        return {}
    return {
        row_ids[0]: there[spot][0] for spot, row_ids in _scores(local).items()
        if spot in there and row_ids[0] not in theirs and is_changed(row_ids[0], mine[row_ids[0]])
        and is_changed(there[spot][0], theirs[there[spot][0]])
    }


def renumbered(state: CatalogState, names: Mapping[str, str]) -> CatalogState:
    """這幾列換一個編號，記著它們的每一處都跟著換：要傳的、復原、換掉的…。編號是隨機抽的 16 碼，整份文字換掉不會換到別的

    Args:
        state: 這台電腦的譜庫
        names: 原本的編號 → 換成的
    """
    text = as_json(packed(state))
    for old, new in names.items():
        text = text.replace(old, new)
    found = unpacked(json.loads(text))
    steps, undone = (  # 還在做的那一步以它認，不存下來
        tuple(replace(step, mark=old.mark) for step, old in zip(now, was))
        for now, was in ((found.steps, state.steps), (found.undone, state.undone))
    )
    return replace(found, taken=state.taken, steps=steps, undone=undone)


# --- 換過內容之後 ---

class OneScore(NamedTuple):
    """一處只留一列總譜之後

    Attributes:
        rows: 只留一列的
        names: 拿掉的那一列 → 留下的那一列
        left: 沒有留下的每一份內容，寫成留下的那一列換掉了它
    """
    rows: Rows
    names: Mapping[str, str] = MappingProxyType({})
    left: Tuple[RowChange, ...] = ()


def with_one_score(before: Rows, rows: Rows, base: Rows, prefers_new: bool) -> OneScore:
    """一處有兩列以上總譜的只留一列

    留下 Google 上有的那一列，都有時是先後在前的那一列：別台電腦看到的是同一份，留下的也會是同一列。用的內容連同它登記的檔，缺譜的不算。

    Args:
        before: 換之前的內容
        rows: 換過的
        base: 上次同步時的樣子
        prefers_new: 內容用剛來到那一處的（人選了它、把它拿回來）；False 是用原本就在的（復原、重做不換掉別台後來放的）
    """
    if rows is not before and rows[SHEET_PARTS] is before[SHEET_PARTS]:
        return OneScore(rows)
    found = {spot: row_ids for spot, row_ids in _scores(rows).items() if len(row_ids) > 1}
    if not found:
        return OneScore(rows)
    parts, was, names, left = dict(rows[SHEET_PARTS]), before[SHEET_PARTS], {}, []
    for spot, row_ids in found.items():
        stays = [row_id for row_id in row_ids if row_id in was and _spot(was[row_id]) == spot]
        comes = [row_id for row_id in row_ids if row_id not in stays]
        kept = next((row_id for row_id in row_ids if row_id in base[SHEET_PARTS]), (*stays, *comes)[0])
        order = (*comes, *stays) if prefers_new else (*stays, *comes)
        used = next((row_id for row_id in order if parts[row_id]["md5"]), kept)
        scores = {row_id: {key: parts[row_id][key] for key in REGISTER} for row_id in row_ids}
        left += (
            RowChange(SHEET_PARTS, kept, score, scores[used]) for score in scores.values() if score["md5"] not in ("", scores[used]["md5"])
        )
        order_before = {"sort_order": was[kept]["sort_order"]} if kept in was else {}  # 多的那一列放回來時排過一次
        parts[kept] = {**parts[kept], **order_before, **scores[used]}
        for row_id in row_ids:
            if row_id != kept:
                names[row_id] = kept
                del parts[row_id]
    return OneScore({**rows, SHEET_PARTS: parts}, names, tuple(left))


def with_left_scores(
    thrown: Sequence[Thrown], names: Mapping[str, str], left: Sequence[RowChange], now: datetime, new_mark: Callable[[], str],
) -> Tuple[Thrown, ...]:
    """沒有留下的那幾份記成換掉的；拿掉的那一列以前、這一次刪掉的紀錄也改記成留下的那一列換掉的，不然看得到兩件，或又在譜庫裡了還列著

    Args:
        thrown: 換掉與刪掉的，這一次的改動已經記進去
        names: 拿掉的那一列 → 留下的那一列
        left: 沒有留下的（OneScore.left）
        now: 現在幾點，帶時區
        new_mark: 抽一個編號
    """
    def moved(each: Thrown) -> Thrown:
        """一件；不是刪掉那幾列總譜的照原樣"""
        if each.sheet != SHEET_PARTS or each.row_id not in names or each.score is not None or not each.change.before["md5"]:
            return each
        score, kept = {key: each.change.before[key] for key in REGISTER}, names[each.row_id]
        change = RowChange(SHEET_PARTS, kept, score, next((other.after for other in left if other.row_id == kept), dict.fromkeys(REGISTER, "")))
        return replace(each, row_id=kept, step=Step(each.step.spot, (change,)))
    if not names:
        return tuple(thrown)
    found = [moved(each) for each in thrown]
    known = {(each.row_id, each.score["md5"]) for each in found if each.sheet == SHEET_PARTS and each.score is not None}
    found += (
        Thrown(new_mark(), now.isoformat(timespec="seconds"), SHEET_PARTS, change.row_id, Step(Spot(), (change,)))
        for change in left if (change.row_id, change.before["md5"]) not in known
    )
    latest = {(each.sheet, each.row_id, each.score["md5"] if each.score is not None else each.mark): each for each in found}
    return tuple(latest.values())
