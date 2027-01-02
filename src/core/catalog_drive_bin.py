# -*- coding: utf-8 -*-
"""
哪幾個 Drive 檔該在垃圾桶裡、哪幾個要拿回來

記在 CatalogState 的 drive_bin：檔（資料夾前面加 FOLDER）→ 什麼時候丟的，還沒看過的是空字串。同一個檔該丟還是該拿回來不必另外記，
看它現在有沒有人登記：人刪掉又馬上復原、丟到一半又拿回來，最後都照譜庫的樣子。

誰丟：在哪一台電腦刪的由那一台丟，等試算表上也刪掉了才丟。寫進試算表時蓋掉別台剛登記、這台還沒看過的檔也算（with_overwritten）。
別台刪掉的，只有這台電腦傳上去、試算表還不知道的那個檔，與這台還不知道就放了一份進去、從垃圾桶拿回來的檔與資料夾，才由這台丟。
丟過的檔後來又登記了（別台電腦拿回來的，這台剛好晚一步才丟），也由這裡拿回來。要丟的檔裡原本可能是哪些內容也在這時記下，
丟的時候裡面是別的，就是人剛換過，不丟（core/catalog_strange_files.py）。

這裡的函式都不改東西：吃一份 CatalogState，交出另一份，由譜庫核心一次寫下。

使用範例：
    state = with_own_change(before, state)
    for task in bin_tasks(state, base):
        task.file_id, task.is_wanted
    state = with_thrown_away(state, task.key, "2026-12-27T01:56:00+08:00")
"""
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Collection, Iterable, List, NamedTuple, Optional, Set, Tuple

from core.catalog_constants import SHEET_EDITIONS, SHEET_MOVEMENTS, SHEET_PARTS
from core.catalog_models import DriveFile, LeftFile
from core.catalog_rows import Rows
from core.catalog_scores import ScorePlace, known_by_file, same_scores, score_place
from core.catalog_state import CatalogState
from core.catalog_strange_files import waiting_for_answer, with_known_contents, with_question
from core.drive_name_keys import Kind, NameKey
from core.file_owners import by_file
from core.movement_folders import COLUMN, live_folders, movement_folders, without_drive_folder
from core.score_rows import without_scores

# 版本的資料夾、樂章的子資料夾在 drive_bin 的鍵前面加這個，後面是它的 Drive ID
FOLDER = "folder/"


class Binned(NamedTuple):
    """drive_bin 記著的一筆；鍵的寫法與「還沒看過是空字串」只有這裡知道

    Attributes:
        key: 存在 drive_bin 的鍵
        thrown_at: 什麼時候丟的；還沒看過、要去看一下的是 None
    """
    key: str
    thrown_at: Optional[datetime]

    @property
    def is_folder(self) -> bool:
        """是版本的資料夾或樂章的子資料夾，不是一份譜"""
        return self.key.startswith(FOLDER)

    @property
    def file_id(self) -> str:
        """Drive 上的 ID"""
        return self.key.removeprefix(FOLDER)


def binned(state: CatalogState) -> List[Binned]:
    """drive_bin 記著的每一筆"""
    return [Binned(key, datetime.fromisoformat(at) if at else None) for key, at in state.drive_bin.items()]


@dataclass(frozen=True)
class BinTask:
    """要看一下的一個檔或資料夾

    Attributes:
        item: 是哪一個
        is_wanted: 譜庫還要它：在垃圾桶裡的拿回來；不要的丟進垃圾桶
        place: 是哪一份譜；丟掉的與資料夾是 None
    """
    item: Binned
    is_wanted: bool
    place: Optional[ScorePlace] = None

    @property
    def key(self) -> str:
        """它在 drive_bin 的鍵"""
        return self.item.key

    @property
    def is_folder(self) -> bool:
        """是版本的資料夾"""
        return self.item.is_folder

    @property
    def file_id(self) -> str:
        """Drive 上的 ID"""
        return self.item.file_id


# --- 記下要丟、要拿回來的 ---

def with_own_change(before: CatalogState, after: CatalogState) -> CatalogState:
    """人在這台電腦改了（連同復原與重做）：不再登記的檔要丟，又登記的要看它是不是在垃圾桶裡"""
    lost, back = _differences(before, after)
    return _with_bin(after, {*lost, *back}, before)


def with_others_change(before: CatalogState, after: CatalogState, base: Rows) -> CatalogState:
    """跟 Google 上的合好了：這台電腦傳上去、試算表從來不知道的檔，沒有人要了就由這台電腦丟；丟過的又有人登記了就拿回來。
    別台收掉的樂章的子資料夾，這台剛好又放了一份進去、照舊的把譜搬了進去，那台沒看到的，也由這台收；這台丟過檔的（記著的這 30 天），
    別台刪掉的那一首的資料夾也再看一次：那台看的時候，裡面可能還有這台的那一份。別台刪掉的一份譜，這台還不知道、剛換過它的內容的，
    也由這台再看一次；這台從垃圾桶拿回來的檔與資料夾（with_taken_out）也是

    Args:
        before: 合之前的
        after: 合好的
        base: 合之前上次同步時的樣子
    """
    lost, back = _differences(before, after)
    taken_out = {key for key in lost & before.drive_bin.keys() if not key.startswith(FOLDER)}
    known = _registered(base) - _put_in(before) - taken_out
    folders = {key for key in lost if key.startswith(FOLDER)}
    if folders & known:
        has_thrown = any(not key.startswith(FOLDER) for key in (*(lost - known), *before.drive_bin))  # 那台看的時候，裡面可能還有它
        is_ours = has_thrown or folders & before.drive_bin.keys()
        known -= folders if is_ours else _filled_unseen(before, base) | _moved_out(before.rows, after.rows)
    return _with_bin(after, {*(key for key in lost if key not in known), *(key for key in back if key in after.drive_bin)}, before)


def _put_in(state: CatalogState) -> Set[str]:
    """這台電腦換過內容、試算表還沒寫好的檔；換過又改回原樣的也算"""
    parts = state.rows[SHEET_PARTS]
    return {state.uploads.get(part_id) or parts.get(part_id, {}).get("drive_file_id", "") for part_id in state.known_on_drive} - {""}


def _filled_unseen(state: CatalogState, base: Rows) -> Set[str]:
    """這台電腦放了譜進去、試算表還不知道的，是哪幾個樂章的子資料夾"""
    editions, there = state.rows[SHEET_EDITIONS], base[SHEET_PARTS]
    spots = {
        (part["edition_id"], part["movement_id"]) for part_id, part in state.rows[SHEET_PARTS].items()
        if part["drive_file_id"] and part["movement_id"] and there.get(part_id, {}).get("drive_file_id") != part["drive_file_id"]
    }
    folders = (movement_folders(editions.get(edition_id, {})).get(movement_id) for edition_id, movement_id in spots)
    return {FOLDER + each.folder_id for each in folders if each is not None and each.folder_id}


def _moved_out(before: Rows, after: Rows) -> Set[str]:
    """別台把譜移出去的，是哪幾個樂章的子資料夾：唯一的樂章改回整首。這台還不知道的時候，可能又照舊的把譜搬了進去"""
    editions, parts = before[SHEET_EDITIONS], after[SHEET_PARTS]
    spots = {
        (old["edition_id"], old["movement_id"]) for part_id, old in before[SHEET_PARTS].items()
        if old["movement_id"] and old["drive_file_id"] and (now := parts.get(part_id)) is not old and now is not None
        and now["movement_id"] != old["movement_id"]
    }
    folders = (movement_folders(editions.get(edition_id, {})).get(movement_id) for edition_id, movement_id in spots)
    return {FOLDER + each.folder_id for each in folders if each is not None and each.folder_id}


def with_overwritten(state: CatalogState, there: Rows, written: Rows) -> CatalogState:
    """要寫進試算表了：寫下去之後就沒有登記的檔，寫好了要丟。丟過的也再看一次：別台登記它的時候可能從垃圾桶拿回來了

    Args:
        state: 這台電腦的譜庫
        there: 寫之前 Google 上的
        written: 寫之後的
    """
    lost = _registered(there) - _registered(written) - _used(state)
    return _with_bin(state, lost, replace(state, rows=there))


def with_taken_out(state: CatalogState, files: Iterable[DriveFile], at: str) -> CatalogState:
    """從垃圾桶拿回來的：可能是別台刪掉了那一首、那一份譜，這台還不知道就放了譜進去、照舊的拿回來。記著，合好之後沒有人要了就由這台再丟

    Args:
        state: 這台電腦的譜庫
        files: 拿回來的譜與它經過的每一層資料夾，拿回來之前的樣子。沒有登記的資料夾，原本在垃圾桶裡的（trashed）才記：這台還不知道的
            樂章的子資料夾就是這樣，空了照樣丟回去
        at: 什麼時候拿回來的（ISO 8601，帶時區）
    """
    used = _used(state)
    keys = ((FOLDER + file.id, file.trashed) if file.is_folder else (file.id, False) for file in files)
    ours = {key for key, was_thrown in keys if was_thrown or key in used} - state.drive_bin.keys()
    return replace(state, drive_bin={**state.drive_bin, **dict.fromkeys(sorted(ours), at)}) if ours else state


def with_emptied(state: CatalogState, folder_ids: Iterable[str]) -> CatalogState:
    """譜從這幾個資料夾搬走了：已經沒有人用的泠靈的資料夾再看一次，空的丟掉；還在用的、人建的不動"""
    unused = own_folders(state) & set(folder_ids)
    return _with_bin(state, {FOLDER + folder_id for folder_id in sorted(unused)} - _registered(state.rows), state)


def _with_bin(state: CatalogState, keys: Iterable[str], before: CatalogState) -> CatalogState:
    """這幾個要看一下；檔裡可能是哪些內容照 before（還登記著的時候）記下"""
    found = dict.fromkeys(keys, "")
    if not found:
        return state
    state = with_known_contents(before, state, [key for key in found if not key.startswith(FOLDER)])
    return replace(state, drive_bin={**state.drive_bin, **found})


def _differences(before: CatalogState, after: CatalogState) -> Tuple[Set[str], Set[str]]:
    """不再有人要的，與新登記的"""
    if before.uploads == after.uploads and same_scores(before.rows, after.rows):
        return set(), set()  # 改人數這種的很常見，不必整份看
    return _used(before) - _used(after), _registered(after.rows) - _registered(before.rows)


def _registered(rows: Rows) -> Set[str]:
    """登記在分譜與版本上的，連同還在的樂章的子資料夾"""
    return {
        *(part["drive_file_id"] for part in rows[SHEET_PARTS].values() if part["drive_file_id"]),
        *(FOLDER + edition["drive_folder_id"] for edition in rows[SHEET_EDITIONS].values() if edition["drive_folder_id"]),
        *(FOLDER + folder_id for folder_id in live_folders(rows)),
    }


def own_folders(state: CatalogState) -> Set[str]:
    """泠靈放譜的資料夾：每個版本的、每個樂章的子資料夾（連同樂章已經不在、還沒丟的），與這台丟過、還記著的；人在裡面另外建的不算"""
    editions = state.rows[SHEET_EDITIONS].values()
    return {
        *(edition["drive_folder_id"] for edition in editions if edition["drive_folder_id"]),
        *(folder_id for edition in editions if edition[COLUMN] for each in movement_folders(edition).values()
          for folder_id in (each.folder_id, *each.others) if folder_id),
        *(key.removeprefix(FOLDER) for key in state.drive_bin if key.startswith(FOLDER)),
    }


def _used(state: CatalogState) -> Set[str]:
    """登記的，與正要傳上去的：回應沒收到時，檔可能已經在 Drive 上了"""
    return _registered(state.rows) | {
        file_id for part_id, file_id in state.uploads.items() if file_id and _has_content(state.rows, part_id)
    }


def _has_content(rows: Rows, part_id: str) -> bool:
    """分譜還在，而且有譜；沒有的，uploads 只是記得它原本的檔，放回來時才接得上"""
    return bool(rows[SHEET_PARTS].get(part_id, {}).get("md5"))


# --- 要做什麼 ---

def bin_tasks(state: CatalogState, base: Optional[Rows]) -> List[BinTask]:
    """要丟、要拿回來的，檔在資料夾前面：資料夾要等裡面的都丟了才看得出是不是空的

    試算表上還登記著的先不丟：還沒送出去、不知道寫進去了沒有，或跟別台電腦改到同一處、還沒選。它原本的那個聲部還在問別的也是。

    Args:
        state: 這台電腦的譜庫
        base: 上次同步時的樣子
    """
    waiting = [item for item in binned(state) if item.thrown_at is None]
    if not waiting:
        return []
    used, going = _used(state), {item.key for item in left_to_throw(state)}
    held = _registered(base) if base is not None else set()
    owners = by_file(state.rows[SHEET_PARTS])
    tasks = [
        BinTask(item, item.key in used, score_place(state.rows, state.locale, owners[item.key][-1]) if item.key in owners else None)
        for item in waiting if item.key in used or item.key in going and item.key not in held and not state.sent
    ]
    files = [task for task in tasks if not task.is_folder]
    waits = any(not item.is_folder for item in waiting)
    return files + [task for task in tasks if task.is_folder and (task.is_wanted or not waits)]


def left_to_throw(state: CatalogState) -> List[Binned]:
    """還沒丟、放著就會丟的檔與資料夾，連同要等試算表先送出去的；譜庫又要用的、跟別台電腦改到同一處或原本的那個聲部還在問別的不算"""
    waiting = [item for item in binned(state) if item.thrown_at is None]
    if not waiting:
        return []
    kept = _used(state) | waiting_for_answer(state, {item.key for item in waiting if not item.is_folder})
    for conflict in state.conflicts:
        kept |= _registered({SHEET_PARTS: {}, SHEET_EDITIONS: {}, SHEET_MOVEMENTS: state.rows[SHEET_MOVEMENTS], **conflict.theirs})
    return [item for item in waiting if item.key not in kept]


def unseen_files(state: CatalogState) -> Set[str]:
    """還沒看過在不在垃圾桶裡的檔：看過之後才能把譜傳上去"""
    return {item.key for item in binned(state) if item.thrown_at is None}


def pieces_coming_back(state: CatalogState) -> Set[str]:
    """有版本的資料夾還沒看過在不在垃圾桶裡的曲目：看過、拿回來之後才能替它的另一個版本建資料夾，不然那一個不會收進曲目資料夾"""
    unseen = unseen_files(state)
    return {row["piece_id"] for row in state.rows[SHEET_EDITIONS].values() if FOLDER + row["drive_folder_id"] in unseen}


def folders_in_use(state: CatalogState) -> Set[str]:
    """還登記著的資料夾，與自己排著要看的：裡面的丟完了也不順便丟它"""
    registered = {key.removeprefix(FOLDER) for key in _registered(state.rows) if key.startswith(FOLDER)}
    return registered | {item.file_id for item in binned(state) if item.is_folder and item.thrown_at is None}


def just_removed_folders(state: CatalogState) -> Set[str]:
    """剛從譜庫刪掉的版本，它們的 Drive 資料夾：已經沒有登記，還是泠靈的"""
    return {item.file_id for item in binned(state) if item.is_folder}


# --- 做到哪裡了 ---

def with_thrown_away(state: CatalogState, task: BinTask, at: str) -> CatalogState:
    """丟進垃圾桶了，或本來就不在；丟的時候人又拿回來了的，還要再看一次"""
    if task.key not in state.drive_bin or task.key in _used(state):
        return state
    return replace(state, drive_bin={**state.drive_bin, task.key: at})


def with_strange_kept(state: CatalogState, task: BinTask, file: DriveFile, folder: str) -> CatalogState:
    """要丟的檔裡是沒看過的內容，人剛在 Drive 換掉的，所以沒有丟：問人要哪一邊，選好之前不再看；問不了的當成人自己放的，留在那裡，跟人說一聲

    Args:
        state: 現在的內容
        task: 看的是哪一個
        file: 它在 Drive 上現在的樣子
        folder: 它在「樂譜」底下的哪個資料夾
    """
    if task.key not in state.drive_bin or task.key in _used(state):
        return state
    asked = with_question(state, file)
    return asked or replace(
        state, drive_bin={key: at for key, at in state.drive_bin.items() if key != task.key},
        left_on_drive=(*(each for each in state.left_on_drive if each.file_id != file.id), LeftFile(file.id, file.name, folder)),
    )


def with_seen(state: CatalogState, task: BinTask, inside: Collection[str] = ()) -> CatalogState:
    """看過了，已經不在垃圾桶裡：不必再記著；看的時候人又刪掉了的，還要丟

    Args:
        state: 現在的內容
        task: 看的是哪一個
        inside: 是資料夾時，現在在裡面的資料夾。以前算丟好了的，可能是跟著它進垃圾桶的，也跟著它回來了：沒有人登記的再看一次
    """
    used = _used(state)
    if task.key not in state.drive_bin or task.key not in used:
        return state
    again = {FOLDER + folder_id for folder_id in inside} - used
    return replace(state, drive_bin={
        key: "" if key in again else at for key, at in state.drive_bin.items() if key != task.key
    })


def with_lost_file(state: CatalogState, task: BinTask, is_here: bool) -> CatalogState:
    """登記的檔 Drive 上已經沒有了：拿掉登記，這台電腦有內容的另外傳一個；沒有的，那個聲部就是缺譜（without_scores）

    Args:
        state: 現在的內容
        task: 看的是哪一個
        is_here: 內容在這台電腦上
    """
    rows, known = state.rows, dict(state.known_on_drive)
    uploads = {part_id: "" if file_id == task.key else file_id for part_id, file_id in state.uploads.items()}
    owners = by_file(rows[SHEET_PARTS]).get(task.key, [])
    for part_id in owners:
        known = known_by_file(known, part_id, task.key)
        uploads.pop(part_id, None)
        if is_here:
            uploads[part_id] = ""
    if is_here:
        parts = {part_id: {**rows[SHEET_PARTS][part_id], "drive_file_id": "", "file_name": ""} for part_id in owners}
        rows = {**rows, SHEET_PARTS: {**rows[SHEET_PARTS], **parts}}
    else:
        rows = without_scores(rows, owners)
    if task.is_folder:
        rows = {**rows, SHEET_EDITIONS: {
            edition_id: without_drive_folder(row, task.file_id) for edition_id, row in rows[SHEET_EDITIONS].items()
        }}
    return replace(
        state, rows=rows, uploads=uploads, known_on_drive=known,
        drive_bin={key: at for key, at in state.drive_bin.items() if key != task.key},
    )


def without_old(state: CatalogState, old: Collection[str]) -> CatalogState:
    """丟了 30 天的（core/catalog_expiry.py）不再記著，沒有譜了的分譜原本是哪個檔、取過什麼名稱也是：Google 已經清掉了

    Args:
        state: 現在的內容
        old: 滿了的是 drive_bin 的哪幾個鍵
    """
    if not old:
        return state
    parts = state.rows[SHEET_PARTS]
    uploads = {part_id: file_id for part_id, file_id in state.uploads.items() if file_id not in old or _has_content(state.rows, part_id)}
    return replace(
        state, drive_bin={key: at for key, at in state.drive_bin.items() if key not in old}, uploads=uploads,
        renaming={
            key: tried for key, tried in state.renaming.items()
            if (NameKey(key).kind is not Kind.FILE or NameKey(key).row_id in uploads
                or parts.get(NameKey(key).row_id, {}).get("drive_file_id"))
            and not (NameKey(key).kind in (Kind.LEFT, Kind.CALLED) and NameKey(key).row_id in old)
        },
    )
