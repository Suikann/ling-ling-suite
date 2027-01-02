# -*- coding: utf-8 -*-
"""
譜庫不要了、正要丟進 Drive 垃圾桶的檔，裡面卻是泠靈沒看過的內容：人剛直接在 Drive 換掉的，先問人，不無聲丟掉

送出去之前已經看過一次（services/catalog_core.py 的 _look_at_files），試算表登記過的都在那裡問。這裡擋住那之後才換的，與試算表還不知道的：
檔剛傳好、還沒登記，人就換掉它，這台接著復原、又換一份。

看得出來是因為每一個檔裡可能是哪些內容都記著（CatalogState.known_on_drive 的 KNOWN_FILE，與換掉、刪掉的那一串）。問的是跟「別處改的」
一樣的一處（core/catalog_conflicts.py），兩邊比不出來，所以記成選過又復原的那一種，留到人選。問不了的（它的版本也不在了、找不到是哪一步刪掉
的）當成人自己放的，留在原處。

這裡的函式都不改東西：吃一份 CatalogState，交出另一份，由譜庫核心一次寫下。

使用範例：
    if is_strange(state, file):
        asked = with_question(state, file)                  # 問不了時為 None
    state = with_contents_told(state, conflict, base)       # 人選好了：那份內容算看過了
"""
from dataclasses import replace
from typing import Collection, Dict, Iterable, List, Optional, Sequence, Set, Tuple

from core.catalog_conflicts import Conflict, Place
from core.catalog_constants import REGISTER, SHEET_PARTS, STAMPS
from core.catalog_models import DriveFile
from core.catalog_owners import owners_of
from core.catalog_rows import Row, Rows
from core.catalog_scores import FILE_OWNER, KNOWN_FILE
from core.catalog_shared_scores import other_score
from core.catalog_state import CatalogState
from core.catalog_trees import with_a_place


def known_contents(state: CatalogState, file_id: str) -> Set[str]:
    """一個 Drive 檔裡可能是哪些內容，這台電腦知道的；都不知道時是空的"""
    parts, known = state.rows[SHEET_PARTS], state.known_on_drive
    found = {*known.get(KNOWN_FILE + file_id, ())}
    for part_id in _holders(state, file_id):
        found |= {parts.get(part_id, {}).get("md5", ""), *known.get(part_id, ())}
    for each in state.thrown:
        found |= {
            change.before.get("md5", "") for change in each.step.changes
            if change.sheet == SHEET_PARTS and (change.before or {}).get("drive_file_id") == file_id
        }
    return found - {""}


def files_with(state: CatalogState, md5: str) -> List[str]:
    """不再登記的檔裡，可能有這份內容的是哪幾個（現在的或舊版本）"""
    return [key[len(KNOWN_FILE):] for key, contents in state.known_on_drive.items() if key.startswith(KNOWN_FILE) and md5 in contents]


def _holders(state: CatalogState, file_id: str) -> List[str]:
    """登記這個檔、或記得它是自己原本那個檔的分譜"""
    parts = state.rows[SHEET_PARTS]
    return list(dict.fromkeys((
        *(part_id for part_id, part in parts.items() if part["drive_file_id"] == file_id),
        *(part_id for part_id, known_id in state.uploads.items() if known_id == file_id),
    )))


def with_known_contents(before: CatalogState, after: CatalogState, file_ids: Iterable[str]) -> CatalogState:
    """不再登記的檔裡可能是哪些內容、原本是哪一份分譜的與叫什麼，先記下：登記不見之後就不知道了

    Args:
        before: 改之前的，還登記著
        after: 改之後的
        file_ids: 要丟的是哪幾個 Drive 檔
    """
    known = dict(after.known_on_drive)
    for file_id in sorted(file_ids):
        contents = known_contents(before, file_id) | known_contents(after, file_id)
        if contents:
            known[KNOWN_FILE + file_id] = sorted(contents)
        part_id = next(iter(_holders(before, file_id)), "")
        if part_id:
            known[FILE_OWNER + file_id] = [part_id, before.rows[SHEET_PARTS].get(part_id, {}).get("file_name", "")]
    return replace(after, known_on_drive=known) if known != after.known_on_drive else after


def is_strange(state: CatalogState, file: DriveFile) -> bool:
    """檔裡是泠靈沒看過的內容；同一份內容譜庫裡還有的不算，不知道原本該是什麼的看不出來，也不算"""
    known = known_contents(state, file.id)
    return bool(known and file.md5) and file.md5 not in known and all(
        part["md5"] != file.md5 for part in state.rows[SHEET_PARTS].values()
    )


def _place_of(state: CatalogState, part_id: str) -> Tuple[Dict[Place, Row], Tuple[str, ...]]:
    """問一份分譜的時候是哪幾列、哪幾欄：還在的是它的譜；這台電腦已經沒有它的，連同跟它一起刪掉的整個算，欄是空的。找不到時沒有列。
    總譜刪掉之後又放了一份的，是現在的那一列：一處只有一份總譜"""
    parts = state.rows[SHEET_PARTS]
    if part_id not in parts:
        gone = _gone_with(state, part_id)
        part_id = other_score(state.rows, gone[(SHEET_PARTS, part_id)]) if gone else ""
        if not part_id:
            return gone, ()
    return {(SHEET_PARTS, part_id): parts[part_id]}, REGISTER


def _is_asking(state: CatalogState, places: Collection[Place], keys: Sequence[str]) -> bool:
    """同一處已經在問別的"""
    return any(
        not {*each.places}.isdisjoint(places) and not (each.keys and keys and {*each.keys}.isdisjoint(keys)) for each in state.conflicts
    )


def waits_for_answer(state: CatalogState, file_id: str) -> bool:
    """要丟的這個檔原本的那一份分譜還在問別的：先不看它，裡面要是沒看過的內容，這時問不了"""
    if not state.conflicts:
        return False
    owner, _name = _owner_of(state, file_id)
    return bool(owner) and _is_asking(state, *_place_of(state, owner))


def _owner_of(state: CatalogState, file_id: str) -> Tuple[str, str]:
    """不再登記的檔原本是哪一份分譜的、登記著什麼檔名；不知道的是空字串"""
    owner, name = state.known_on_drive.get(FILE_OWNER + file_id, ("", ""))
    return next(iter(_holders(state, file_id)), owner), name


def with_question(state: CatalogState, file: DriveFile, part_id: str = "") -> Optional[CatalogState]:
    """多一處要人選的：留著這台電腦的，還是改用 Drive 上那個檔裡的

    聲部還在的，選的是它的譜；這台電腦連聲部一起刪掉了的，選的是它，整首一起刪掉的是那一首。

    Args:
        state: 這台電腦的譜庫
        file: 那個檔在 Drive 上現在的樣子
        part_id: 是哪一份分譜的；省略時照記著的

    Returns:
        連同那一處的；那一處已經在問別的、或沒有地方放的是 None
    """
    owner, name = _owner_of(state, file.id)
    part_id = part_id or owner
    if any(other_id != part_id and part["drive_file_id"] == file.id for other_id, part in state.rows[SHEET_PARTS].items()):
        return None  # 跟著譜給了別的聲部
    rows, keys = _place_of(state, part_id)
    if not rows or _is_asking(state, rows, keys):
        return None
    first, *along = rows
    place = first if keys else (SHEET_PARTS, part_id)
    part = rows[place]
    rows = {each: {**row, **dict.fromkeys(STAMPS, "")} if STAMPS[0] in row else row for each, row in rows.items()}  # 不知道是誰、什麼時候換的
    rows[place] = {
        **rows[place], "drive_file_id": file.id, "md5": file.md5,
        "file_name": part["file_name"] if part["drive_file_id"] == file.id else name,
    }
    theirs: Dict[str, Dict[str, Row]] = {}
    for (sheet, row_id), row in rows.items():
        theirs.setdefault(sheet, {})[row_id] = row
    question = Conflict(first[0], (first[1],), keys, tuple(along), theirs, is_asked_again=True)
    return replace(state, conflicts=(*state.conflicts, question)) if with_a_place((question,), state.rows) else None


def _gone_with(state: CatalogState, part_id: str) -> Dict[Place, Row]:
    """這台電腦已經沒有的一份分譜，連同跟它一起刪掉的整個聲部、樂章、版本或整首，最上面的那一列在前；找不到是哪一步時是空的"""
    for step in (*(each.step for each in reversed(state.thrown)), *reversed(state.undone), *reversed(state.steps)):
        gone = {
            (change.sheet, change.row_id): change.before for change in step.changes
            if change.before is not None and change.after is None and change.row_id not in state.rows[change.sheet]
        }
        if (SHEET_PARTS, part_id) not in gone:
            continue

        def top(place: Place, rows: Dict[Place, Row] = gone) -> Place:
            """跟著哪一列一起刪掉的"""
            owner = next((owner for owner in owners_of(place[0], rows[place]) if owner in rows), None)
            return top(owner) if owner else place
        first = top((SHEET_PARTS, part_id))
        return {first: gone[first], **{place: row for place, row in gone.items() if top(place) == first}}
    return {}


def with_contents_told(state: CatalogState, conflict: Conflict, base: Rows) -> CatalogState:
    """兩邊的譜不同的一處選好了：Drive 上的那一份人看過了，算那個檔裡可能有的內容，之後換掉、丟掉它都不必再問

    試算表登記著那個檔的不記：那裡是什麼內容以 base 來比，要丟時才照試算表的記（with_overwritten）。

    Args:
        state: 選好之後的
        conflict: 選的那一處
        base: 上次同步時的樣子
    """
    known, parts = dict(state.known_on_drive), state.rows[SHEET_PARTS]
    for sheet, part_id in conflict.places:
        theirs = conflict.their_row((sheet, part_id)) if sheet == SHEET_PARTS else None
        if theirs is None or not (theirs["md5"] and theirs["drive_file_id"]) or conflict.keys not in ((), REGISTER):
            continue
        file_id, now = theirs["drive_file_id"], parts.get(part_id, {}).get("drive_file_id", "")
        if base[SHEET_PARTS].get(part_id, {}).get("drive_file_id") == file_id:
            continue
        if now == file_id and parts[part_id]["md5"] == theirs["md5"]:
            continue  # 用的就是它
        key = part_id if file_id in (now, state.uploads.get(part_id)) else KNOWN_FILE + file_id
        known[key] = list(dict.fromkeys((*known.get(key, ()), theirs["md5"])))
    return replace(state, known_on_drive=known) if known != state.known_on_drive else state
