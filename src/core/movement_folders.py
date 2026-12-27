# -*- coding: utf-8 -*-
"""
每個樂章的子資料夾是 Drive 上的哪一個（ADR 0006）

以 ID 認，不以名稱：編號往後挪、兩個樂章對調時，名稱都還在，卻是別的樂章的。記在版本工作表的「樂章資料夾 ID」，跟版本的資料夾一樣是泠靈填的；
寫在試算表上，別台電腦、關掉再開都認得。一格是 JSON：樂章的編號 → 資料夾的 ID。

ID 後面接「?」的還沒整理好：整首剛改成一個樂章，譜可能還在版本的資料夾裡；只有「?」的是資料夾還沒有，或還不知道是哪一個。跟樂章同一次寫進試算表，
做到一半關掉，哪一台電腦看到都接著搬。樂章已經不在了、這裡還記著的，是搬空了要丟的。

以前的版本沒有記：第一次用到時照名稱認一次（told_apart），之後就照 ID。

這裡只看工作表的列；記下、整理到哪裡在 core/movement_folder_steps.py。

使用範例：
    movement_folders(edition)["m1"].folder_id
    merged_cell(old, mine, theirs)
"""
import json
from typing import Collection, Dict, List, Mapping, NamedTuple, Sequence, Set, Tuple

from core.catalog_constants import SHEET_EDITIONS, SHEET_MOVEMENTS, SHEET_PARTS
from core.catalog_models import DriveFile
from core.catalog_rows import Row, Rows

COLUMN = "movement_folders"
_UNSETTLED = "?"


class MovementFolder(NamedTuple):
    """一個樂章的子資料夾

    Attributes:
        folder_id: Drive 上的 ID；還沒有、還不知道時是空字串
        is_unsettled: 還沒整理好：譜可能還在別處，要看一下
    """
    folder_id: str
    is_unsettled: bool = False


def movement_folders(edition: Row) -> Dict[str, MovementFolder]:
    """一個版本裡，樂章 → 它的子資料夾；連同樂章已經不在、還沒丟的。看不懂的當成沒有記，之後照名稱再認一次"""
    text = edition.get(COLUMN, "")
    if not text:
        return {}
    try:
        read = json.loads(text)
    except ValueError:
        return {}
    if not isinstance(read, dict):
        return {}
    return {
        movement_id: MovementFolder(value.removesuffix(_UNSETTLED), value.endswith(_UNSETTLED))
        for movement_id, value in read.items() if isinstance(value, str) and value
    }


def as_cell(folders: Mapping[str, MovementFolder]) -> str:
    """寫進那一格的樣子；先後固定，兩台寫的才一樣"""
    written = {
        movement_id: each.folder_id + (_UNSETTLED if each.is_unsettled else "") for movement_id, each in sorted(folders.items())
    }
    return json.dumps({key: value for key, value in written.items() if value}, ensure_ascii=False) if any(written.values()) else ""


def merged_cell(old: str, mine: str, theirs: str) -> str:
    """兩邊都改過這一格時，一個樂章一個樂章合；同一個樂章兩台各建了一個時照 Google 的，記成還沒整理好，放進另一個的才會搬過來

    Args:
        old: 上次同步時的
        mine: 這台電腦的
        theirs: Google 上的
    """
    if mine in (old, theirs):
        return theirs
    if theirs == old:
        return mine
    before, here, there = (movement_folders({COLUMN: text}) for text in (old, mine, theirs))
    found: Dict[str, MovementFolder] = {}
    for movement_id in {**there, **here}:
        was, ours, other = (side.get(movement_id) for side in (before, here, there))
        if ours in (was, other):
            kept = other
        elif other == was or other is None:
            kept = ours
        elif ours is None:
            kept = other
        else:
            differ = bool(ours.folder_id and other.folder_id and ours.folder_id != other.folder_id)
            kept = MovementFolder(other.folder_id or ours.folder_id, ours.is_unsettled or other.is_unsettled or differ)
        if kept is not None:
            found[movement_id] = kept
    return as_cell(found)


def live_folders(rows: Rows) -> Set[str]:
    """還在的樂章的每一個子資料夾"""
    return {
        each.folder_id for edition in rows[SHEET_EDITIONS].values() if edition[COLUMN]
        for movement_id, each in movement_folders(edition).items() if each.folder_id and movement_id in rows[SHEET_MOVEMENTS]
    }


def without_drive_folder(edition: Row, folder_id: str) -> Row:
    """版本的一列，登記的這個資料夾已經沒有了：是版本自己的時，裡面的子資料夾也都沒有了；是一個樂章的時只拿掉那一個"""
    if edition["drive_folder_id"] == folder_id:
        return {**edition, "drive_folder_id": "", COLUMN: ""}
    known = movement_folders(edition)
    if all(each.folder_id != folder_id for each in known.values()):
        return edition
    return {**edition, COLUMN: as_cell({movement_id: each for movement_id, each in known.items() if each.folder_id != folder_id})}


# --- 哪一份在哪個樂章 ---

def moved_parts(before: Rows, rows: Rows) -> List[Tuple[Row, Row]]:
    """有譜、換了樂章的分譜：（現在的，之前的）"""
    old_parts = before[SHEET_PARTS]
    return [
        (part, old) for part_id, part in rows[SHEET_PARTS].items()
        if part["md5"] and (old := old_parts.get(part_id)) is not part and old is not None and old["movement_id"] != part["movement_id"]
    ]


def movements_of(rows: Rows, edition_id: str) -> Dict[str, str]:
    """一個版本登記的 Drive 檔 → 在哪個樂章；整首的是空字串"""
    return {
        part["drive_file_id"]: part["movement_id"] for part in rows[SHEET_PARTS].values()
        if part["edition_id"] == edition_id and part["drive_file_id"]
    }


# --- 照名稱認 ---

def told_apart(
    movements: Mapping[str, Sequence[str]], known: Collection[str], owners: Mapping[str, str], folders: Sequence[DriveFile],
    inside: Mapping[str, Sequence[DriveFile]], new: Collection[str] = (),
) -> Dict[str, str]:
    """以前的版本沒有記的樂章，各是哪一個子資料夾；樂章 → 資料夾的 ID。分不清的不在裡面，不會動到別的樂章的、人建的

    名稱要是泠靈取過的；同一個名稱可能是改名之前的別的樂章，所以裡面放著這個樂章的譜的先認，再依名稱（上次對好時的在前），裡面有別的樂章的譜的
    不認。

    Args:
        movements: 還沒記是哪個資料夾的樂章 → 泠靈替它取過的名稱，上次對好時的在最前面
        known: 已經記著的資料夾
        owners: 登記的 Drive 檔 → 在哪個樂章（movements_of）
        folders: 版本的資料夾裡的子資料夾；名稱照 movements 的寫法
        inside: 每個子資料夾裡有什麼
        new: 剛成為樂章的：同名而裡面有東西的是人建的，不用；空的可能是別台剛建好、還沒記下就關了
    """
    left = {each.id: each.name for each in folders if each.id not in known}
    holds = {folder_id: [owners[file.id] for file in inside.get(folder_id, ()) if file.id in owners] for folder_id in left}
    found: Dict[str, str] = {}
    for movement_id, names in movements.items():
        mine = [folder_id for folder_id, name in left.items() if name in names and movement_id in holds[folder_id]]
        if mine:
            found[movement_id] = max(mine, key=lambda folder_id: holds[folder_id].count(movement_id))
            del left[found[movement_id]]
    for only_settled in (True, False):
        for movement_id, names in movements.items():
            wanted = names[:1] if only_settled else names
            free = [
                folder_id for folder_id, name in left.items()
                if name in wanted and not holds[folder_id] and not (movement_id in new and inside.get(folder_id))
            ]
            if movement_id not in found and len(free) == 1:
                found[movement_id] = free[0]
                del left[free[0]]
    return found
