# -*- coding: utf-8 -*-
"""
每個樂章的子資料夾是 Drive 上的哪一個（ADR 0006）

以 ID 認，不以名稱：編號往後挪、兩個樂章對調時，名稱都還在，卻是別的樂章的。記在版本工作表的「樂章資料夾 ID」，跟版本的資料夾一樣是泠靈填的；
寫在試算表上，別台電腦、關掉再開都認得。一格是 JSON：樂章的編號 → 資料夾的 ID。

ID 後面接「?」的還沒整理好：整首剛改成一個樂章，譜可能還在版本的資料夾裡；只有「?」的是資料夾還沒有，或還不知道是哪一個。跟樂章同一次寫進試算表，
做到一半關掉，哪一台電腦看到都接著搬。兩台各建了一個時，「?」後面寫沒有算數的那一個，哪一台都知道裡面的要搬過來。樂章已經不在了、這裡還記著的，是搬空了要丟的。

以前的版本沒有記：第一次用到時照裡面的譜與名稱認一次（told_apart），之後就照 ID。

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
from core.movement_names import is_written_by_us, movement_words

COLUMN = "movement_folders"
_UNSETTLED = "?"
# told_apart 的 owners 裡，泠靈放過、已經從譜庫刪掉，不知道是哪個樂章的檔
DROPPED = "?"


class MovementFolder(NamedTuple):
    """一個樂章的子資料夾

    Attributes:
        folder_id: Drive 上的 ID；還沒有、還不知道時是空字串
        is_unsettled: 還沒整理好：譜可能還在別處，要看一下
        others: 另一台也建了、沒有算數的：裡面的要搬過來，搬空了丟掉。只有還沒整理好的才有
    """
    folder_id: str
    is_unsettled: bool = False
    others: Tuple[str, ...] = ()


def movement_folders(edition: Row) -> Dict[str, MovementFolder]:
    """一個版本裡，樂章 → 它的子資料夾；連同樂章已經不在、還沒丟的。看不懂的當成沒有記，之後再認一次"""
    text = edition.get(COLUMN, "")
    if not text:
        return {}
    try:
        read = json.loads(text)
    except ValueError:
        return {}
    if not isinstance(read, dict):
        return {}
    return {movement_id: _read(value) for movement_id, value in read.items() if isinstance(value, str) and value}


def _read(value: str) -> MovementFolder:
    """一個樂章寫著的：「ID」「ID?」「ID?另一個」"""
    folder_id, mark, others = value.partition(_UNSETTLED)
    return MovementFolder(folder_id, mark != "", tuple(each for each in others.split(",") if each))


def as_cell(folders: Mapping[str, MovementFolder]) -> str:
    """寫進那一格的樣子；先後固定，兩台寫的才一樣"""
    written = {
        movement_id: each.folder_id + (_UNSETTLED + ",".join(sorted(each.others)) if each.is_unsettled else "")
        for movement_id, each in sorted(folders.items())
    }
    return json.dumps({key: value for key, value in written.items() if value}, ensure_ascii=False) if any(written.values()) else ""


def merged_cell(old: str, mine: str, theirs: str) -> str:
    """兩邊都改過這一格時，一個樂章一個樂章合；同一個樂章兩台各建了一個時照 Google 的，記成還沒整理好，放進另一個的才會搬過來。
    兩台把同一個資料夾認成不同樂章的（以前的版本沒有記、兩個樂章剛對調）也照 Google 的，另一個樂章的之後另外找地方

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
            folder_id = other.folder_id or ours.folder_id
            others = tuple({ours.folder_id, *ours.others, *other.others} - {"", folder_id})
            kept = MovementFolder(folder_id, ours.is_unsettled or other.is_unsettled or bool(others), others)
        if kept is not None:
            found[movement_id] = kept
    owners: Dict[str, str] = {}
    for movement_id in sorted(found, key=lambda each: (each not in there or there[each].folder_id != found[each].folder_id, each)):
        folder_id = found[movement_id].folder_id
        if folder_id and owners.setdefault(folder_id, movement_id) != movement_id:
            found[movement_id] = MovementFolder("", True, found[movement_id].others)
    return as_cell(found)


def in_another_home(cell: str, theirs: str) -> str:
    """合好的一格（merged_cell），版本的資料夾照 Google 的、不是這台建的那一個時：只有這台記的子資料夾在這台建的那個裡面，不算數。記成裡面的
    要搬過來，那個樂章之後在對的地方另外找或建一個

    Args:
        cell: 合好的
        theirs: Google 上的
    """
    known = {each.folder_id for each in movement_folders({COLUMN: theirs}).values()} | {""}
    return as_cell({
        movement_id: each if each.folder_id in known else MovementFolder("", True, (each.folder_id, *each.others))
        for movement_id, each in movement_folders({COLUMN: cell}).items()
    })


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
    return {**edition, COLUMN: as_cell({
        movement_id: each if each.folder_id != folder_id else MovementFolder("", bool(each.others), each.others)
        for movement_id, each in known.items()
    })}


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


# --- 以前的版本沒有記的 ---

def told_apart(
    movements: Mapping[str, Sequence[str]], known: Collection[str], owners: Mapping[str, str], folders: Sequence[DriveFile],
    inside: Mapping[str, Sequence[DriveFile]],
) -> Dict[str, MovementFolder]:
    """沒有記的樂章，各是哪一個子資料夾。分不清的不在裡面，不會動到別的樂章的、人建的

    看裡面放著誰的譜，不只看名稱：同一個名稱可能是改名之前的別的樂章，也可能是人自己建的。空的一律不認；唯一的一份剛刪掉、在垃圾桶裡的，不算空的。

        - 名稱是泠靈取過的，裡面有這個樂章的譜；好幾個都是時，譜多的算數，其他的記著要搬過來
        - 樂章已經改回整首的、譜都刪掉了的：名稱是泠靈取過的，裡面的譜都算整首的、或都是刪掉的
        - 別台剛改過名稱、這台還不知道的：開頭是「Ⅳ」這樣的編號，這個樂章在子資料夾裡的譜全部在這一個，裡面也沒有別的東西。其他的可能是人把
          譜搬去的

    Args:
        movements: 還沒記是哪個資料夾的樂章 → 泠靈替它取過的名稱（movement_words 的寫法）；剛成為樂章的不要給，它還沒有資料夾
        known: 已經記著的資料夾
        owners: 登記的、這台電腦記得刪掉過的 Drive 檔 → 在哪個樂章；整首的是空字串，不知道的是 DROPPED
        folders: 版本的資料夾裡的子資料夾
        inside: 每個子資料夾裡有什麼，連同垃圾桶裡的
    """
    left = {each.id: each.name for each in folders if each.id not in known}
    holds = {
        folder_id: [owners.get(file.id) for file in inside.get(folder_id, ()) if not file.trashed or file.id in owners] for folder_id in left
    }
    found: Dict[str, MovementFolder] = {}
    for movement_id, names in movements.items():
        mine = [folder_id for folder_id in left if movement_id in holds[folder_id]]
        named = [folder_id for folder_id, name in left.items() if movement_words(name) in names]
        ours = sorted(set(named) & set(mine), key=lambda folder_id: (-holds[folder_id].count(movement_id), folder_id))
        nobodys = [folder_id for folder_id in named if holds[folder_id] and set(holds[folder_id]) <= {"", DROPPED}]
        if ours:
            found[movement_id] = MovementFolder(ours[0], len(ours) > 1, tuple(ours[1:]))
        elif len(nobodys) == 1 and not mine:
            found[movement_id] = MovementFolder(nobodys[0])
        elif len(mine) == 1 and set(holds[mine[0]]) == {movement_id} and is_written_by_us(left[mine[0]]):
            found[movement_id] = MovementFolder(mine[0])
        else:
            continue
        for folder_id in (found[movement_id].folder_id, *found[movement_id].others):
            del left[folder_id]
    return found
