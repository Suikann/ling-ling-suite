# -*- coding: utf-8 -*-
"""
一個 Drive 檔歸分譜的哪一列、檔裡現在可能是哪些內容：只在這裡判斷

檔跟著譜走（core/score_moves.py、對調給缺譜的聲部），所以同一個檔可能一會兒登記在這列、一會兒在那列；兩台各動一次，或復原、重做、
選哪一邊、改回去之後，兩列就會登記同一個檔，換掉其中一份會換到另一份。內容每次換掉（人改的、合好的）都經過 one_owner_each。

    - 試算表上登記著它的那一列留著它。試算表是別台看得到的，不跟別台搶
    - 試算表上是別列、那一列在這裡已經讓出來，內容也沒有換過的：檔跟著譜過來
    - 其他的不登記它，內容另外傳一份。先保住內容，再保連結
    - 早就共用的（人在試算表上貼了同一個連結，舊的泠靈放的）照舊

使用範例：
    rows = one_owner_each(rows, before, sheet, is_here, device, undecided_scores(conflicts))
    contents_by_file(state)["Drive 檔的 ID"]        # ["m1", "m2"]：這台電腦放過、可能還在裡面的
"""
from functools import cached_property
from typing import Callable, Collection, Dict, Iterable, List, Mapping, Sequence, Set

from core.catalog_conflicts import Conflict, undecided_rows
from core.catalog_constants import CHANGED_ON_SHEET, REGISTER, SHEET_PARTS, STAMPS
from core.catalog_rows import Row, Rows
from core.catalog_scores import KNOWN_FILE, there_of
from core.catalog_state import CatalogState


def file_of(parts: Mapping[str, Row], part_id: str) -> str:
    """一列登記的檔；沒有這一列、沒有登記時是空字串"""
    return parts[part_id]["drive_file_id"] if part_id in parts else ""


def by_file(parts: Mapping[str, Row]) -> Dict[str, List[str]]:
    """Drive 檔的 ID → 登記著它的分譜，依先後"""
    found: Dict[str, List[str]] = {}
    for part_id, part in parts.items():
        if part["drive_file_id"]:
            found.setdefault(part["drive_file_id"], []).append(part_id)
    return found


def holders(state: CatalogState, file_ids: Collection[str]) -> Dict[str, List[str]]:
    """登記這幾個檔、或記得它是自己原本那個檔的（uploads）各是哪幾份分譜，登記的在前；沒有的不列"""
    found: Dict[str, List[str]] = {}
    registered = ((part_id, part["drive_file_id"]) for part_id, part in state.rows[SHEET_PARTS].items())
    for part_id, file_id in (*registered, *state.uploads.items()):
        if file_id in file_ids and part_id not in found.get(file_id, ()):
            found.setdefault(file_id, []).append(part_id)
    return found


def same_files(before: Rows, after: Rows) -> bool:
    """每一列放的譜與登記的檔都沒有變，檔歸哪一列也就不必再看：人改的多半是別的"""
    old, now = before[SHEET_PARTS], after[SHEET_PARTS]
    return old is now or all(
        part is was or was is not None and part["drive_file_id"] == was["drive_file_id"] and part["md5"] == was["md5"]
        for was, part in ((old.get(part_id), part) for part_id, part in now.items())
    )


def undecided_scores(conflicts: Iterable[Conflict]) -> Set[str]:
    """登記的檔或內容要人選的分譜：選之前不知道檔歸誰，上次同步的樣子也停在選之前，不是試算表現在的"""
    conflicts = tuple(conflicts)
    return {row_id for key in ("drive_file_id", "md5") for row_id in undecided_rows(conflicts, SHEET_PARTS, key)}


# --- 歸哪一列 ---

def one_owner_each(
    rows: Rows, before: Rows, sheet: Rows, is_here: Callable[[str], bool], device: str = "", undecided: Collection[str] = (),
) -> Rows:
    """每個檔只留在一列，其他列不再登記它、內容另外傳一份

    Args:
        rows: 換好的內容
        before: 換之前這台電腦的
        sheet: 試算表上的；人改的時候還沒有讀，是上次同步的樣子
        is_here: 這份內容（MD5）在不在這台電腦上；不在的傳不了
        device: 這台電腦的代號
        undecided: 登記的檔還沒選好的分譜（undecided_scores）

    Returns:
        換過的內容；都不必動時是原本的 rows
    """
    parts, old_parts, there = (each[SHEET_PARTS] for each in (rows, before, sheet))
    written, claimed = by_file(there), by_file(parts)
    left: Dict[str, Row] = {}
    for file_id, claims in claimed.items():
        if len(claims) == 1 and (written.get(file_id) in (None, claims)):
            continue
        kept = _owners(file_id, claims, written.get(file_id, ()), parts, old_parts, there, device, undecided)
        for part_id in claims:
            if part_id not in kept:
                left[part_id] = _without_file(parts[part_id], old_parts.get(part_id), [parts[each] for each in kept], is_here)
    left = {part_id: part for part_id, part in left.items() if part is not parts[part_id]}
    return {**rows, SHEET_PARTS: {**parts, **left}} if left else rows


def _owners(
    file_id: str, claims: Sequence[str], written: Collection[str], parts: Mapping[str, Row], old_parts: Mapping[str, Row],
    there: Mapping[str, Row], device: str, undecided: Collection[str],
) -> List[str]:
    """登記著同一個檔的幾列裡，哪一列留著它；早就共用的都留著

    Args:
        file_id: 哪個檔
        claims: 換好之後登記著它的
        written: 試算表上登記著它的
        parts: 換好的分譜
        old_parts: 換之前的分譜
        there: 試算表上的分譜
        device: 同 one_owner_each
        undecided: 同 one_owner_each
    """
    settled = [part_id for part_id in claims if part_id in written]
    if settled:
        is_old = all(file_of(old_parts, part_id) == file_id for part_id in settled) or any(
            there[part_id][STAMPS[1]] in ("", CHANGED_ON_SHEET) for part_id in settled
        )
        others = [part_id for part_id in settled if parts[part_id][STAMPS[1]] != device]
        kept = settled if is_old else others or settled[:1]  # 這台後來放的那一列讓出來，別台的由別台自己讓
        return [*kept, *(part_id for part_id in claims if part_id not in settled and _is_shared(file_id, part_id, kept, parts, old_parts))]
    fitting = [part_id for part_id in claims if not written or set(undecided).isdisjoint(written) and any(
        _is_same(there[each]["md5"], parts[part_id]["md5"]) for each in written
    )]
    return sorted(fitting, key=lambda part_id: file_of(old_parts, part_id) != file_id)[:1]


def _is_shared(
    file_id: str, part_id: str, kept: Sequence[str], parts: Mapping[str, Row], old_parts: Mapping[str, Row],
) -> bool:
    """同一處的兩個聲部、內容也一樣，共用的那個檔早就在另一個聲部上（刪掉又放回來的）：照舊共用。別台剛登記的不算，那是兩台各移了一次"""
    part = parts[part_id]
    return any(
        file_of(old_parts, each) == file_id and all(part[key] == parts[each][key] for key in ("edition_id", "movement_id", "md5"))
        for each in kept
    )


def _is_same(md5: str, other: str) -> bool:
    """內容一樣；舊的泠靈沒有寫內容指紋的看不出來，當成一樣"""
    return not md5 or not other or md5 == other


def _without_file(part: Row, old: Row, kept: Sequence[Row], is_here: Callable[[str], bool]) -> Row:
    """不留著那個檔的一列改成什麼樣子：內容在這台的另外傳；不在的，檔裡是同一份就先共用，不是的話放不回來，維持換之前的

    Args:
        part: 換好的這一列
        old: 換之前的；那時沒有這一列時為 None
        kept: 留著那個檔的列
        is_here: 同 one_owner_each
    """
    if part["md5"] and is_here(part["md5"]):
        return {**part, "drive_file_id": "", "file_name": ""}
    if any(_is_same(each["md5"], part["md5"]) for each in kept):
        return part
    was = old if old is not None and old["drive_file_id"] != part["drive_file_id"] else dict.fromkeys(REGISTER, "")
    return {**part, **{key: was[key] for key in REGISTER}}


class Registered:
    """幾份內容（這台電腦的、試算表的）裡，每個檔登記在哪幾列；問到才算，改一格時多半不必"""

    def __init__(self, *sides: Rows):
        """
        Args:
            sides: 看哪幾份內容
        """
        self._sides = sides

    @cached_property
    def _owners(self) -> Dict[str, Set[str]]:
        """Drive 檔的 ID → 登記著它的分譜"""
        found: Dict[str, Set[str]] = {}
        for side in self._sides:
            for file_id, part_ids in by_file(side[SHEET_PARTS]).items():
                found.setdefault(file_id, set()).update(part_ids)
        return found

    def is_taken(self, part_id: str, file_id: str) -> bool:
        """這個檔登記在別的分譜：不能接回這一列，也不能往裡面放這一列的內容"""
        return bool(self._owners.get(file_id, set()) - {part_id})


# --- 檔裡是什麼 ---

def contents_by_file(state: CatalogState) -> Dict[str, List[str]]:
    """這台電腦看過、放過，檔裡現在可能是哪些內容（known_on_drive），以檔認：登記它的那一列換了、刪掉了、只拿掉譜，都認得出是這台放的"""
    parts, found = state.rows[SHEET_PARTS], {}
    for key, contents in state.known_on_drive.items():
        file_id = there_of(key)[1] or (
            key[len(KNOWN_FILE):] if key.startswith(KNOWN_FILE) else file_of(parts, key) or state.uploads.get(key, "")
        )
        if file_id and contents:
            found[file_id] = list(dict.fromkeys((*found.get(file_id, ()), *contents)))
    return found
