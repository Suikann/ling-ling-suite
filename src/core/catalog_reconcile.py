# -*- coding: utf-8 -*-
"""
讀到 Google 上的內容之後，跟這台電腦的合在一起的唯一一處：認出自己上次送的、併掉兩台都加了的作曲家、三方比對

讀進整份與送出之前都走這裡，所以「能不能合」的判斷也在這裡：整張工作表被刪掉、又補了空白的（core/catalog_lost.py）整份都不合併，
先問人。

使用範例：
    found = reconciled(state.rows, state.sent, base, remote, state.conflicts, Tabs(state.tabs, batch.sheet_ids, listed))
    found.both.rows, found.both.base, found.both.conflicts
    found.is_held                             # 沒有合併，要先問人
"""
from dataclasses import dataclass, replace
from types import MappingProxyType
from typing import Collection, Dict, Mapping, Optional, Sequence, Tuple

from core.catalog_conflicts import Conflict, as_first_seen, asked_again, their_parts
from core.catalog_constants import (
    CHANGED_ON_SHEET, FILLED_COLUMNS, SHEET_COMPOSERS, SHEET_EDITIONS, SHEET_MOVEMENTS, SHEET_PARTS, SHEET_PIECES, STAMPS,
)
from core.catalog_display import composer_named
from core.catalog_gone_titles import with_gone_titles
from core.catalog_item_credits import asked_by_item, with_newcomers
from core.catalog_lost import Tabs, wiped_sheets, with_put_back
from core.catalog_merge import Merged, merged
from core.catalog_models import Composer
from core.catalog_rows import Row, Rows
from core.catalog_steps import Step
from core.catalog_trees import loose_rows, with_a_place
from core.catalog_unsent import acknowledged, taken_back
from core.concert_older_dates import with_older_dates
from core.movement_folders import COLUMN as MOVEMENT_FOLDERS
from core.score_rows import with_scores_of_both


@dataclass(frozen=True)
class Reconciled:
    """合好的

    Attributes:
        both: 合好的內容、下次的 base 與要人選的
        rows: 比對的時候這台電腦的：併掉重複的作曲家、記著兩邊各建的資料夾之後；送的時候人又改了什麼，以它來比
        base: 比對的時候的 base：上次送出去的已經算進去
        remote: 比對的時候 Google 上的：先當成沒看到的（without_loose）不在裡面，要寫哪幾格照它
        is_held: 有工作表整張換過或少掉很多列，沒有合併：both 是原本的，連同要人選的
    """
    both: Merged
    rows: Rows
    base: Rows
    remote: Rows
    is_held: bool = False


def reconciled(
    rows: Rows, sent: Rows, base: Rows, remote: Rows, conflicts: Sequence[Conflict] = (), tabs: Tabs = Tabs(), device: str = "",
    replaced: Mapping[str, Collection[str]] = MappingProxyType({}), locale: str = "", steps: Sequence[Step] = (),
) -> Reconciled:
    """把 Google 上的跟這台電腦的合起來

    Args:
        rows: 這台電腦現在的內容
        sent: 上次送出去、不知道有沒有寫進去的（CatalogState.sent）
        base: 上次同步時的樣子
        remote: 剛讀到的 Google 上的內容
        conflicts: 記著要人選的；選過又復原的這次比不出來，照樣留著
        tabs: 每張工作表的 ID 與頁上列著誰
        device: 這台電腦的代號
        replaced: 這台電腦看過、接著換掉的內容（core/catalog_unsent_scores.py 的 replaced_contents）
        locale: 譜庫目錄的語言；省略時照介面語言
        steps: 做過與復原掉的每一步（with_scores_of_both）
    """
    base, rows = acknowledged(base, sent, remote), taken_back(rows, base, sent, remote)
    wiped = wiped_sheets(base, rows, remote, tabs)
    if wiped:
        kept = tuple(conflict for conflict in conflicts if not conflict.holds)
        return Reconciled(Merged(rows, base, (*wiped, *kept)), rows, base, remote, is_held=True)
    base = with_put_back(base, rows, remote, tabs, conflicts)
    base = with_older_seen(base, rows, remote, replaced)
    base = with_left_movements(base, rows, remote)
    base, remote = without_loose(base, rows, remote, device)
    rows = with_shared_composers(base, rows, remote)
    both = _with_used_composers(merged(base, rows, remote, loose_rows(remote, rows)), base, rows, remote)
    both = replace(both, rows=with_gone_titles(both.rows, (base, rows, remote), locale))  # 一台刪掉、另一台同時排進演出的
    both = replace(both, rows=with_older_dates(base, remote, both.rows))
    both = asked_by_item(with_newcomers(both, base, rows, remote), base, rows, remote)
    found = as_first_seen(both.conflicts, conflicts)
    again = with_a_place(asked_again(conflicts, rows, both.rows, found), both.rows)
    both = replace(both, conflicts=(*found, *again))
    both = replace(both, rows=with_scores_of_both(both.rows, rows, remote, their_parts(both.conflicts), steps))
    return Reconciled(both, _with_merged_folders(rows, base, both.rows), base, remote)


def with_older_seen(base: Rows, local: Rows, remote: Rows, replaced: Mapping[str, Collection[str]]) -> Rows:
    """Google 上寫的比這台電腦的還舊的，當成已經看過：這台電腦的是後來的，接著寫上去，不會無聲變回去

    - 分譜的內容：別台換了譜、試算表還沒寫，這台從 Drive 上看到之後又換掉，那一台才寫進去
    - 版本的資料夾：別台刪掉整首又放回來的，是還沒登記資料夾時的那一列。什麼時候改的也換了才是放回來的：泠靈拿掉不能用的資料夾時不動
      那一欄，那種照 Google 的

    Args:
        base: 上次同步時的樣子
        local: 這台電腦的
        remote: Google 上現在的
        replaced: 同 reconciled

    Returns:
        接下來比對用的 base；沒有這種時就是 base
    """
    parts, editions = {}, {}
    for part_id, contents in replaced.items():
        old, mine, theirs = (side[SHEET_PARTS].get(part_id) for side in (base, local, remote))
        if old and mine and theirs and mine["drive_file_id"] == theirs["drive_file_id"] and theirs["md5"] != mine["md5"] \
                and theirs["md5"] in contents:
            parts[part_id] = {**old, "md5": theirs["md5"]}
    for edition_id, theirs in remote[SHEET_EDITIONS].items():
        old, mine = (side[SHEET_EDITIONS].get(edition_id) for side in (base, local))
        if old is None or mine is None or theirs is old or theirs["drive_folder_id"] or not mine["drive_folder_id"]:
            continue
        if any(theirs[key] != old[key] for key in STAMPS):
            editions[edition_id] = {**old, "drive_folder_id": "", MOVEMENT_FOLDERS: theirs[MOVEMENT_FOLDERS]}
    if not parts and not editions:
        return base
    return {**base, SHEET_PARTS: {**base[SHEET_PARTS], **parts}, SHEET_EDITIONS: {**base[SHEET_EDITIONS], **editions}}


def with_left_movements(base: Rows, local: Rows, remote: Rows) -> Rows:
    """刪掉又放回來的一首，一邊把唯一的樂章改回了整首：上次同步時的樣子裡少了那個樂章，補上才比得出來

    - 那邊放回來的是整首，這台電腦放回來的還有樂章：當成那邊刪掉的，留不留由人選。兩邊都剛放回來時空白的欄當成沒有填，分譜的樂章空白
      卻是整首的意思，不問的話整首會無聲變回樂章
    - 這台電腦改回了整首、還沒選刪掉的那一首要不要留，那邊就放回來了：樂章是這台拿掉的，照樣拿掉。當成那邊新加的話，會多一個空的樂章

    Args:
        base: 上次同步時的樣子
        local: 這台電腦的
        remote: Google 上現在的

    Returns:
        接下來比對用的 base；沒有這種時就是 base
    """
    known, here, there = (side[SHEET_PARTS] for side in (base, local, remote))
    left = {
        row["movement_id"]: local for row_id, row in here.items()
        if row["movement_id"] and row_id not in known and row_id in there and not there[row_id]["movement_id"]
    }
    left.update({
        row["movement_id"]: remote for row_id, row in there.items()
        if row["movement_id"] and row_id in known and known[row_id]["movement_id"] == row["movement_id"]
        and row_id in here and not here[row_id]["movement_id"]
    })
    sheets = [side[SHEET_MOVEMENTS] for side in (base, local, remote)]
    found = {
        movement_id: side[SHEET_MOVEMENTS][movement_id] for movement_id, side in left.items()
        if [movement_id in movements for movements in sheets] == [False, side is local, side is remote]
    }
    return {**base, SHEET_MOVEMENTS: {**base[SHEET_MOVEMENTS], **found}} if found else base


def without_loose(base: Rows, local: Rows, remote: Rows, device: str = "") -> Tuple[Rows, Rows]:
    """Google 上有、這台電腦沒有，而它屬於的那一列兩邊都已經沒有的：不收，收進來沒有地方放

    最後是別台改的先當成沒看到，不問，也不刪：這台選了照 Google 的、版本都拿掉了，還沒選的那一台又改了其中一個聲部就是這樣，刪掉的話
    那一台把版本放回去時就少了它。版本回來了再收，那一台也不要的話由它刪。其他的沒有人會來收拾，從 Google 上刪掉。
    沒有人改過的照樣跟著刪，只有泠靈填的（檔名、資料夾）不同的也算沒有人改過；第一次讀到的（base 是空的）照原樣收。

    Args:
        base: 上次同步時的樣子
        local: 這台電腦的
        remote: Google 上現在的
        device: 這台電腦的代號

    Returns:
        （接下來比對用的 base，接下來比對用的 remote）；沒有這種列時原樣交回
    """
    loose = {
        (sheet, row_id) for sheet, row_id in loose_rows(remote, local) if remote[sheet][row_id] != base[sheet].get(row_id)
    } if any(base.values()) else ()
    if not loose:
        return base, remote
    known, there = ({sheet: dict(rows) for sheet, rows in side.items()} for side in (base, remote))
    for sheet, row_id in loose:
        is_seen = not _is_changed_by_people(sheet, base[sheet].get(row_id), remote[sheet][row_id])
        if is_seen or remote[sheet][row_id].get(STAMPS[1], "") in ("", CHANGED_ON_SHEET, device):
            known[sheet][row_id] = remote[sheet][row_id]  # 看過了、這台電腦沒有：就是要刪的
        else:
            known[sheet].pop(row_id, None)
            del there[sheet][row_id]
    return known, there


def _is_changed_by_people(sheet: str, old: Optional[Row], row: Row) -> bool:
    """一列跟上次同步時的不同，不只是泠靈填的；上次還沒有的也算"""
    filled = {*FILLED_COLUMNS[sheet]} - {*STAMPS}
    return old is None or any(value != old.get(key, "") for key, value in row.items() if key not in filled)


def with_shared_composers(base: Rows, local: Rows, remote: Rows) -> Rows:
    """這台電腦新增、還沒送出去的作曲家，Google 上已經有同名的就換成那一位：兩台都離線時會各加一個

    這台電腦把那一位改成別的名稱、還沒送出去的不算同名：新增的是另一位。

    Args:
        base: 上次同步時的樣子
        local: 這台電腦現在的內容
        remote: 剛讀到的 Google 上的內容

    Returns:
        換好的這台電腦的內容；沒有要換的時就是 local
    """
    old, here, there = (each[SHEET_COMPOSERS] for each in (base, local, remote))
    new = [row for row_id, row in here.items() if row_id not in old and row_id not in there]
    if not new:
        return local

    def name(row_id: str, key: str) -> str:
        """合好之後會叫什麼"""
        mine, before = here.get(row_id), old.get(row_id)
        return mine[key] if mine and before and mine[key] != before[key] else there[row_id][key]
    known = [  # 這台電腦刪掉的不算
        Composer(row_id, name(row_id, "name"), name(row_id, "name_short")) for row_id in there if row_id in here or row_id not in old
    ]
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
            **{row_id: row for row_id, row in here.items() if row_id not in same},
            **{row_id: there[row_id] for row_id in same.values() if row_id not in here},
        },
        SHEET_PIECES: {
            row_id: {**row, "composer_id": same[row["composer_id"]]} if row["composer_id"] in same else row
            for row_id, row in local[SHEET_PIECES].items()
        },
    }


def _with_merged_folders(rows: Rows, base: Rows, both: Rows) -> Rows:
    """兩邊都記了樂章的子資料夾、合成一格的，這台電腦的也先換成合好的那一格，連同它們在哪個版本的資料夾裡：回應沒收到時，下次讀到的就是它，
    這台電腦還是合之前的話，會當成這台後來又改掉，沒有算數的那一個資料夾就沒有人收

    Args:
        rows: 這台電腦的
        base: 上次同步時的樣子
        both: 合好的
    """
    editions, known, there = (side[SHEET_EDITIONS] for side in (rows, base, both))
    changed = {
        row_id: {**row, **{key: there[row_id][key] for key in ("drive_folder_id", MOVEMENT_FOLDERS)}} for row_id, row in editions.items()
        if row_id in there and row[MOVEMENT_FOLDERS] not in (known.get(row_id, row)[MOVEMENT_FOLDERS], there[row_id][MOVEMENT_FOLDERS])
    }
    return {**rows, SHEET_EDITIONS: {**editions, **changed}} if changed else rows


def _with_used_composers(both: Merged, base: Rows, local: Rows, remote: Rows) -> Merged:
    """一邊刪掉了作曲家、另一邊剛有曲目用他的，把那一位放回去：刪的時候沒有這首，不必問人

    Args:
        both: 合好的
        base: 上次同步時的樣子
        local: 這台電腦的
        remote: Google 上的
    """
    composers, known = both.rows[SHEET_COMPOSERS], base[SHEET_PIECES]
    # 刪掉的在 both.base 裡也已經沒有了：這台電腦刪的不送出去，別處刪的再送一次
    back = {
        composer: remote[SHEET_COMPOSERS].get(composer) or local[SHEET_COMPOSERS][composer]
        for composer in (
            row["composer_id"] for row_id, row in both.rows[SHEET_PIECES].items()
            if row_id not in known or known[row_id]["composer_id"] != row["composer_id"]
        ) if composer not in composers and (composer in remote[SHEET_COMPOSERS] or composer in local[SHEET_COMPOSERS])
    }
    return replace(both, rows={**both.rows, SHEET_COMPOSERS: {**composers, **back}}) if back else both
