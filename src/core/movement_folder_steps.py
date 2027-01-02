# -*- coding: utf-8 -*-
"""
樂章的子資料夾（core/movement_folders.py）記下來、整理到哪裡

整首改成一個樂章時記成還沒整理好（with_unsettled），認出來或建好時記下是哪一個（with_told_apart、with_movement_folder），譜都搬好、樂章不在了的
丟掉之後才算好（with_settled）。這裡的函式都不改東西：吃一份 CatalogState，交出另一份，由譜庫核心一次寫下。照著做的是
services/movement_folders.py 與 services/catalog_renames.py。

使用範例：
    state = with_movement_folder(state, "e1", "m1", MovementFolder("Drive 的 ID"))
    unsettled_movements(state, base, edition)
"""
from dataclasses import replace
from typing import Collection, Dict, List, Mapping

from core.catalog_conflicts import undecided_rows
from core.catalog_constants import SHEET_EDITIONS, SHEET_MOVEMENTS, SHEET_PARTS
from core.catalog_drive_bin import FOLDER
from core.catalog_rows import Row, Rows
from core.catalog_state import CatalogState
from core.drive_name_keys import Kind, NameKey
from core.movement_folders import COLUMN, MovementFolder, as_cell, moved_parts, movement_folders, movements_of

_RESERVED = f"{Kind.MOVEMENT.value}/"  # 要好的 ID 在 CatalogState.folders 的鍵的開頭（movement_key）


def with_movement_folder(state: CatalogState, edition_id: str, movement_id: str, folder: MovementFolder) -> CatalogState:
    """一個版本裡，這個樂章的子資料夾是這一個；版本不在了的不改"""
    return _with(state, edition_id, {movement_id: folder})


def with_told_apart(state: CatalogState, edition_id: str, found: Mapping[str, MovementFolder]) -> CatalogState:
    """認出來的（told_apart）；這段時間已經記了別的不改

    Args:
        state: 現在的內容
        edition_id: 哪個版本
        found: 樂章 → 認出來的
    """
    known = movement_folders(state.rows[SHEET_EDITIONS].get(edition_id, {}))
    changes = {}
    for movement_id, each in found.items():
        now = known.get(movement_id, MovementFolder(""))
        if not now.folder_id:
            others = tuple({*now.others, *each.others} - {each.folder_id})
            changes[movement_id] = MovementFolder(each.folder_id, now.is_unsettled or each.is_unsettled, others)
    return with_left_over(_with(state, edition_id, changes))


def with_old_folder(state: CatalogState, edition_id: str, movement_id: str, folder_id: str) -> CatalogState:
    """這一個也是這個樂章的（以前的版本建的）：還沒有記時就是它；已經有了的，裡面的之後搬過去"""
    known = movement_folders(state.rows[SHEET_EDITIONS].get(edition_id, {})).get(movement_id, MovementFolder(""))
    if folder_id in (known.folder_id, *known.others):
        return state
    if not known.folder_id:
        return with_movement_folder(state, edition_id, movement_id, known._replace(folder_id=folder_id))
    return with_movement_folder(state, edition_id, movement_id, MovementFolder(known.folder_id, True, (*known.others, folder_id)))


def without_movement_folders(state: CatalogState, edition_id: str, movement_ids: Collection[str]) -> CatalogState:
    """一個版本裡，這幾個樂章的不再記著"""
    return _with(state, edition_id, dict.fromkeys(movement_ids, MovementFolder("")))


def with_settled(state: CatalogState, edition_id: str, movement_ids: Collection[str], places: Mapping[str, str]) -> CatalogState:
    """整理好了：還在的樂章的不再是還沒整理好，不在的不再記著；這段時間譜又換了樂章的留著，再看一次

    Args:
        state: 現在的內容
        edition_id: 哪個版本
        movement_ids: 看過的是哪幾個樂章
        places: 開始看的時候每一份在哪個樂章（movements_of）
    """
    if movements_of(state.rows, edition_id) != places:
        return state
    known, movements = movement_folders(state.rows[SHEET_EDITIONS].get(edition_id, {})), state.rows[SHEET_MOVEMENTS]
    return _with(state, edition_id, {
        movement_id: MovementFolder(known[movement_id].folder_id if movement_id in movements else "")
        for movement_id in movement_ids if movement_id in known
    })


def with_kept_folders(before: CatalogState, state: CatalogState) -> CatalogState:
    """跟 Google 上的合好之後：樂章還在、資料夾也沒換，記著的子資料夾卻不見了的留著。那一列是別台拿更早的放回來的，不留著就會再建一個

    別台刪了那個樂章、留不留還沒選好的不算：別台會整理掉它的資料夾，留著就會放回來又拿掉，一直改試算表。

    Args:
        before: 合之前的
        state: 合好的
    """
    old_editions = before.rows[SHEET_EDITIONS]
    if old_editions is state.rows[SHEET_EDITIONS]:
        return state
    movements = state.rows[SHEET_MOVEMENTS].keys() - undecided_rows(state.conflicts, SHEET_MOVEMENTS, "")
    for edition_id, edition in state.rows[SHEET_EDITIONS].items():
        old = old_editions.get(edition_id)
        if old is None or old is edition or not old[COLUMN] or old[COLUMN] == edition[COLUMN]:
            continue
        known = movement_folders(edition)
        lost = {
            movement_id: each for movement_id, each in movement_folders(old).items()
            if movement_id in movements and movement_id not in known and each.folder_id
        }
        if lost and old["drive_folder_id"] == edition["drive_folder_id"]:
            state = _with(state, edition_id, lost)
    return state


def with_left_over(state: CatalogState) -> CatalogState:
    """正要建子資料夾的時候樂章不在了，或已經有了（別台建的、認出來的）：可能已經建好、只是沒收到回應，記著那一個，之後丟掉。連版本也
    不在了的沒有地方記，直接排進要丟的"""
    movements, left = state.rows[SHEET_MOVEMENTS], {}
    for key, folder_id in state.folders.items():
        if not key.startswith(_RESERVED):
            continue
        name = NameKey(key)
        known = movement_folders(state.rows[SHEET_EDITIONS].get(name.row_id, {})).get(name.movement_id, MovementFolder(""))
        if known.folder_id or name.movement_id not in movements:
            left[name] = folder_id, known
    for key, (folder_id, known) in left.items():
        if key.row_id not in state.rows[SHEET_EDITIONS]:
            state = replace(state, drive_bin={**state.drive_bin, FOLDER + folder_id: ""})
        elif not known.folder_id:
            state = with_movement_folder(state, key.row_id, key.movement_id, known._replace(folder_id=folder_id))
        elif known.folder_id != folder_id:
            others = tuple({*known.others, folder_id})
            state = with_movement_folder(state, key.row_id, key.movement_id, MovementFolder(known.folder_id, True, others))
    return replace(state, folders={key: folder_id for key, folder_id in state.folders.items() if key not in left}) if left else state


def _with(state: CatalogState, edition_id: str, changes: Mapping[str, MovementFolder]) -> CatalogState:
    """一個版本裡，換掉這幾個樂章的；什麼都沒有的拿掉"""
    edition = state.rows[SHEET_EDITIONS].get(edition_id)
    if edition is None or not changes:
        return state
    text = as_cell({**movement_folders(edition), **changes})
    if text == edition[COLUMN]:
        return state
    editions = {**state.rows[SHEET_EDITIONS], edition_id: {**edition, COLUMN: text}}
    return replace(state, rows={**state.rows, SHEET_EDITIONS: editions})


# --- 整首改成樂章、改回來 ---

def with_unsettled(before: Rows, state: CatalogState) -> CatalogState:
    """人改了之後換了樂章的分譜：放進哪個樂章的，那個樂章記成還沒整理好；從哪個樂章拿走、樂章不在了的，也要記著才搬得乾淨。
    還沒有 Drive 資料夾的版本不必：傳的時候就放對了

    Args:
        before: 改之前的內容
        state: 改之後的
    """
    editions, movements = state.rows[SHEET_EDITIONS], state.rows[SHEET_MOVEMENTS]
    changes: Dict[str, Dict[str, MovementFolder]] = {}
    for part, old in moved_parts(before, state.rows):
        edition = editions.get(part["edition_id"])
        if edition is None or not edition["drive_folder_id"]:
            continue
        known = movement_folders(edition)
        found = changes.setdefault(edition["id"], {})
        if part["movement_id"] in movements:
            now = known.get(part["movement_id"], MovementFolder(""))
            found[part["movement_id"]] = MovementFolder(now.folder_id, True, now.others)
        if old["movement_id"] and old["movement_id"] not in movements and old["movement_id"] not in known:
            found[old["movement_id"]] = MovementFolder("", True)
    for edition_id, found in changes.items():
        state = _with(state, edition_id, found)
    return state


# --- 還沒整理好的 ---

def unsettled_movements(state: CatalogState, base: Rows, edition: Row) -> List[str]:
    """一個版本裡，要看一下的樂章：還沒整理好的，與樂章不在了、資料夾還記著的。試算表還沒寫好時先等

    Args:
        state: 這台電腦的譜庫
        base: 上次同步時的樣子
        edition: 版本的那一列
    """
    if not edition[COLUMN] or not edition["drive_folder_id"]:
        return []
    movements, written = state.rows[SHEET_MOVEMENTS], base[SHEET_MOVEMENTS]
    found = [
        movement_id for movement_id, each in movement_folders(edition).items()
        if (each.is_unsettled or movement_id not in movements) and (movement_id in movements) == (movement_id in written)
    ]
    return found if found and _is_written(state, base, edition["id"]) else []


def _is_written(state: CatalogState, base: Rows, edition_id: str) -> bool:
    """這個版本登記的每一份譜在哪個樂章，試算表上也是這樣"""
    there = base[SHEET_PARTS]
    return all(
        (old := there.get(part_id)) is part or old is not None and old["movement_id"] == part["movement_id"]
        for part_id, part in state.rows[SHEET_PARTS].items() if part["edition_id"] == edition_id and part["drive_file_id"]
    )
