# -*- coding: utf-8 -*-
"""
這台電腦放了、還沒傳到 Drive 的譜：是哪幾份、登記過的檔要怎麼放，與傳到哪裡了要記下什麼

記在 CatalogState 的三欄：uploads（要傳的分譜 → 哪個 Drive 檔）、folders（要建的資料夾 → 預先要到的 ID）與 known_on_drive
（登記的檔裡可能是哪些內容）。人放了新的內容就記下（with_changes），內容到了 Drive、登記好了才拿掉（with_uploaded）。別台電腦還沒傳
上來的看起來也是「有內容、沒有 Drive 檔」，沒有這份紀錄就分不出來，會各傳一份。

一個檔歸分譜的哪一列、檔裡現在可能是什麼在 core/file_owners.py 判斷；收到的 rows 都已經經過它，這裡只照著記要傳哪幾份。

這裡的函式都不改東西：吃一份 CatalogState，交出另一份，由譜庫核心一次寫下。

使用範例：
    state = with_changes(state, rows, base, is_here)
    for upload in wanted_uploads(state, base):
        upload.file_id, upload.name, upload.folder_id
    state = with_uploaded(state, upload, file)
"""
from dataclasses import dataclass, replace
from enum import Enum, auto
from types import MappingProxyType
from typing import AbstractSet, Callable, Collection, Dict, List, Mapping, Optional, Sequence, Set, Tuple

from core.catalog_conflicts import Conflict, undecided_rows
from core.catalog_constants import REGISTER, SHEET_EDITIONS, SHEET_MOVEMENTS, SHEET_PARTS, STAMPS
from core.catalog_drive_names import drive_names
from core.catalog_models import DriveFile
from core.catalog_renames import ours
from core.catalog_rows import Row, Rows
from core.catalog_scores import (
    FILE_OWNER, KNOWN_FILE, KNOWN_THERE, REPLACED, SEEN_FILE, UNTOLD, ScorePlace, SeenContent, known_by_file, score_place, there_key,
    there_of,
)
from core.catalog_state import CatalogState
from core.catalog_steps import Spot
from core.drive_name_keys import file_key, piece_key
from core.file_owners import Registered, by_file, contents_by_file, file_of, holders, undecided_scores
from core.movement_folders import movement_folders, without_drive_folder


@dataclass(frozen=True)
class ScoreUpload:
    """還沒傳的一份

    Attributes:
        file_id: 要放在哪個 Drive 檔：預先要到的 ID，或已經登記的那個檔（換內容）；還沒要到時是空字串
        md5: 內容
        name: 檔名
        edition_id: 哪個版本
        folder_id: 版本的 Drive 資料夾；還沒建時是空字串
        movement_id: 放進哪個樂章的子資料夾；整首的是空字串
        subfolder_id: 那個子資料夾（core/movement_folders.py）；還沒建時是空字串
        place: 在譜庫的哪裡
        is_registered: 換的是已經登記在分譜的檔，不是新的
        replaces: Drive 上原本該是哪個內容：上次同步時的，與這台電腦放過的；都不是時不是這台電腦放的
        is_known: 試算表上這個分譜登記的就是這個檔
        is_shared: 別的分譜也登記這個檔（舊的泠靈、或人貼的連結）：換內容會連那一份一起換掉
        is_theirs: 照 Google 上的那一列換回去的（_wanted_there），不是這台的那一列：傳好了不登記
    """
    file_id: str
    md5: str
    name: str
    edition_id: str
    folder_id: str
    movement_id: str
    subfolder_id: str
    place: ScorePlace
    is_registered: bool = False
    replaces: Tuple[str, ...] = ()
    is_known: bool = False
    is_shared: bool = False
    is_theirs: bool = False

    @property
    def key(self) -> Tuple[str, str]:
        """哪一份的哪個內容：換了內容就是另一份要傳的"""
        return self.place.part_id, self.md5


class Putting(Enum):
    """登記過的檔在 Drive 上是這個樣子，要怎麼放"""
    DONE = auto()      # 已經是這個內容
    REPLACE = auto()   # 換內容，成為新的版本，連結不變
    TAKE_OUT = auto()  # 在垃圾桶裡：先拿回來，再看怎麼放
    NEW_FILE = auto()  # 這個檔不能用了：另外傳一個
    CHANGED = auto()   # 別處也換過這份譜：不蓋掉，讀過之後由人選


def putting(upload: ScoreUpload, file: Optional[DriveFile]) -> Putting:
    """登記過的檔要怎麼放

    Args:
        upload: 要傳的
        file: 那個檔在 Drive 上現在的樣子；已經刪掉的是 None
    """
    if file is None:
        return Putting.NEW_FILE
    if file.trashed:
        return Putting.TAKE_OUT
    if file.md5 == upload.md5:
        return Putting.DONE
    if file.md5 in upload.replaces:
        return Putting.NEW_FILE if upload.is_shared else Putting.REPLACE
    # 試算表上沒有這個分譜時不會有人選：不知道是誰的就不動它
    return Putting.CHANGED if upload.is_known else Putting.NEW_FILE


def folder_keys(edition_id: str) -> Tuple[str, str]:
    """建一個版本的資料夾要用的兩個 ID 在 CatalogState.folders 的鍵：它自己的，與有好幾個版本時的曲目資料夾"""
    return edition_id, piece_key(edition_id)


def with_changes(
    state: CatalogState, rows: Rows, base: Optional[Rows], is_here: Callable[[str], bool],
) -> CatalogState:
    """人把內容改成 rows 之後的樣子，連同要傳哪幾份

    新放的與換了內容的分譜加進 uploads，已經登記或要過 ID 的沿用那個 Drive 檔，連結才不會變；登記的檔換之前是什麼內容記進
    known_on_drive，傳的時候才認得出 Drive 上的是不是別處換的。

    Args:
        state: 改之前的
        rows: 改之後的內容
        base: 上次同步時的樣子；還沒讀過時為 None
        is_here: 這份內容（MD5）在不在這台電腦上。不在的是別台放的、還沒傳上去的，由那一台傳
    """
    registered = Registered(rows, *(() if base is None else (base,)))
    uploads, known = _remembered(state, rows, registered), dict(state.known_on_drive)
    for part_id, old in state.rows[SHEET_PARTS].items():
        part = rows[SHEET_PARTS].get(part_id)
        if part is old:
            continue
        in_file = known.get(part_id, ())
        if part is not None and old["md5"] and not part["md5"] and uploads.get(part_id):
            # 聲部留著、只拿掉譜：放回來、放上別的內容時，認得出檔裡的是這台電腦看過的。沒登記的說不準傳到哪一個內容
            is_told = bool(old["drive_file_id"] and in_file)
            known[part_id] = list(dict.fromkeys(in_file if is_told else (*in_file, old["md5"])))
        elif old["drive_file_id"] not in ("", part["drive_file_id"] if part is not None else ""):
            # 不登記那個檔了：試算表還登記著時讀得到它，之後也可能拿回來，都要認得出裡面是不是別處換過的
            known[KNOWN_FILE + old["drive_file_id"]] = in_file or [old["md5"]]
            if part is not None and not part["drive_file_id"]:
                known.pop(part_id, None)  # 讓出去了，另外傳的那一個是新的
    for part_id, part in rows[SHEET_PARTS].items():
        old = state.rows[SHEET_PARTS].get(part_id)
        if part is old or not part["md5"]:
            continue
        if old is not None and part["md5"] == old["md5"]:
            if old["drive_file_id"] and not part["drive_file_id"] and part_id not in uploads:
                # 重做成還沒登記的樣子，內容一樣：接回原本那個檔；它歸別的聲部了的，另外傳一份
                uploads[part_id] = "" if registered.is_taken(part_id, old["drive_file_id"]) else old["drive_file_id"]
            continue
        if not part["drive_file_id"] and not is_here(part["md5"]):
            continue
        uploads[part_id] = part["drive_file_id"] or uploads.get(part_id, "")
        # 登記的檔已經在等著傳的，前一個內容沒有放進去過；剛放回來的還沒記過，檔裡就是放回來時的內容。還沒登記的說不準：可能傳上去了、
        # 只是沒收到回應
        is_waiting = bool(old and old["drive_file_id"]) and part_id in state.uploads and part_id in known
        if old is not None and uploads[part_id] and not is_waiting:
            known[part_id] = list(dict.fromkeys(content for content in (*known.get(part_id, ()), old["md5"]) if content))
        contents = known.pop(KNOWN_FILE + uploads[part_id], None)  # 放回來的那一列不知道是哪個檔時，記得的那一個
        if contents and (old is None or old["drive_file_id"] != uploads[part_id]):
            known[part_id] = list(dict.fromkeys((*known.get(part_id, ()), *contents)))  # 換過、還沒傳就刪掉的，檔裡是前一個內容
    _put_right(state, rows, uploads, known)
    return replace(state, rows=rows, uploads=still_wanted(uploads, rows, base, known), known_on_drive=known)


def with_kept_scores(state: CatalogState, conflict: Conflict, is_here: Callable[[str], bool]) -> CatalogState:
    """兩邊的譜不同，人選了留著這台電腦的：Drive 上那個檔裡是別處放的，這台的要傳上去。這台沒有換過、只是跟別處放回去的不同時，
    還沒記下要傳

    Args:
        state: 選好之後的
        conflict: 選的那一處
        is_here: 同 with_changes
    """
    if not conflict.keys:
        return state  # 整列的裡面，兩邊都還在的分譜只是一起問在哪個樂章，譜照平常合
    uploads, known = dict(state.uploads), dict(state.known_on_drive)
    for sheet, part_id in conflict.places:
        part, theirs = state.rows[sheet].get(part_id), conflict.their_row((sheet, part_id))
        if sheet != SHEET_PARTS or part is None or theirs is None or part_id in uploads:
            continue
        if part["md5"] and part["md5"] != theirs["md5"] and is_here(part["md5"]):
            uploads[part_id] = part["drive_file_id"]
            known[part_id] = list(dict.fromkeys((*known.get(part_id, ()), theirs["md5"])))
    return replace(state, uploads=uploads, known_on_drive=known)


def with_merged(
    state: CatalogState, rows: Rows, base: Rows, is_here: Callable[[str], bool], device: str = "", sheet: Optional[Rows] = None,
    in_files: Mapping[str, str] = MappingProxyType({}),
) -> CatalogState:
    """跟 Google 上的合成 rows 之後的樣子，連同還要傳哪幾份

    登記的檔換成別台另外傳的那一個時，這台電腦放進舊的那個檔的內容不在那裡面，要再傳一次；登記不見了的，接回原本那個檔。內容
    換成別台的、那一台還沒傳上來的，這台電腦沒有，不傳。這台電腦放的、還沒傳就換掉了，別台又放回來、復原成那一份的，由這台傳。

    Args:
        state: 合之前的
        rows: 合好的內容
        base: 下次的 base
        is_here: 同 with_changes
        device: 這台電腦的代號（改動的「在哪裡改的」）
        sheet: 剛讀到的試算表；base 在要人選的那幾列停在選之前。省略時就是 base
        in_files: Drive 檔的 ID → 剛看到裡面真的是哪個內容；看過之後這台又放過的不在裡面
    """
    registered = Registered(rows, base if sheet is None else sheet)
    uploads, known = _remembered(state, rows, registered), dict(state.known_on_drive)
    for part_id, part in rows[SHEET_PARTS].items():
        old, there = state.rows[SHEET_PARTS].get(part_id), base[SHEET_PARTS].get(part_id)
        if old is None or part["md5"] != old["md5"]:
            if part["md5"] and in_files.get(part["drive_file_id"]) == part["md5"] and uploads.pop(part_id, None) is not None:
                known.pop(part_id, None)  # 換成別台已經放進檔裡的了：再放一次的話，別台之後又換的會被蓋掉
            # 刪掉、拿掉譜又放回來的，記得原本的檔就接得上，不必有內容；剛被拿掉的也記著
            is_left = old is None or not old["md5"] or not part["md5"]
            is_found = is_here(part["md5"]) or is_left and uploads.get(part_id)
            if part_id in uploads and not part["drive_file_id"] and not is_found:
                del uploads[part_id]
            thrown = _thrown_file(state, part_id, part["md5"]) if part["md5"] and not part["drive_file_id"] else None
            if thrown and part_id not in uploads and not registered.is_taken(part_id, thrown):
                uploads[part_id] = thrown  # 別台放回來的那一份，這台知道原本是哪個檔：看一下，登記回去
            is_ours = bool(part["md5"]) and device != "" and part[STAMPS[1]] == device
            # 換掉、刪掉的那一份內容還在這台，別台又要它、卻沒有拿到過（別台還沒抄到就換掉，再復原）：也由這台傳
            if (is_ours or thrown is not None) and part_id not in uploads and not part["drive_file_id"] and is_here(part["md5"]):
                uploads[part_id] = ""
            continue
        if not part["md5"] or old["drive_file_id"] in ("", part["drive_file_id"]):
            continue
        if not part["drive_file_id"]:
            # 別台放回來的是舊的那一列，不知道是哪個檔：看一下，登記回去。它歸別的聲部了的，另外傳一份
            is_given_up = registered.is_taken(part_id, old["drive_file_id"])
            uploads[part_id] = "" if is_given_up else old["drive_file_id"]
            if is_given_up:
                known = known_by_file(known, part_id, old["drive_file_id"])
        elif part_id in known or part_id in uploads or there is None or there["md5"] != part["md5"]:
            uploads[part_id] = part["drive_file_id"]
            known.pop(part_id, None)
    _put_right(state, rows, uploads, known, in_files)
    _put_right_there(state, rows, base if sheet is None else sheet, known, in_files)
    uploads = still_wanted(uploads, rows, base, known)
    return replace(state, rows=rows, uploads=uploads, known_on_drive=still_known(known, rows, base, uploads, state.drive_bin))


def _put_right(
    state: CatalogState, rows: Rows, uploads: Dict[str, str], known: Dict[str, Sequence[str]],
    in_files: Mapping[str, str] = MappingProxyType({}),
) -> None:
    """檔剛換到這一列，這台卻往裡面放過別的內容（那時候它還在原本那一列）：換回這一列的，記進 uploads 與 known

    Args:
        state: 換之前的
        rows: 換好的內容
        uploads: 要傳哪幾份
        known: 檔裡可能是哪些內容
        in_files: 同 with_merged；裡面已經是這一列的不必換
    """
    put, old_parts = contents_by_file(state), state.rows[SHEET_PARTS]
    for part_id, part in rows[SHEET_PARTS].items() if put else ():
        file_id = part["drive_file_id"]
        contents = put.get(file_id, ()) if file_id and file_of(old_parts, part_id) != file_id else ()
        if part["md5"] and set(contents) - {part["md5"]} and in_files.get(file_id) != part["md5"]:
            uploads[part_id], known[part_id] = file_id, list(dict.fromkeys((*known.get(part_id, ()), *contents)))


def _put_right_there(
    state: CatalogState, rows: Rows, sheet: Rows, known: Dict[str, Sequence[str]], in_files: Mapping[str, str],
) -> None:
    """同 _put_right，檔換到的那一列還在等人選：那一首在這台刪掉了，或這台也往那一列放了別的。記下是哪一列（there_key），由
    wanted_uploads 照 Google 上的那一列換回去，不然別台會把這台放的當成那一列的

    只有檔從別列移過去的才算。那一列本來就登記著它、只是這台刪掉了的，檔裡是什麼等人選好再說。

    Args:
        state: 換之前的
        rows: 換好的內容
        sheet: 剛讀到的試算表
        known: 檔裡可能是哪些內容
        in_files: 同 _put_right
    """
    put, there, parts = contents_by_file(state), sheet[SHEET_PARTS], rows[SHEET_PARTS]
    for part_id, file_id in filter(any, map(there_of, tuple(known))):
        if file_of(parts, part_id) == file_id or file_of(there, part_id) != file_id or in_files.get(file_id) == there[part_id]["md5"]:
            del known[there_key(part_id, file_id)]  # 選好了，或換回去了
    owners = holders(state, put)
    for part_id, part in there.items() if owners else ():
        file_id = part["drive_file_id"]
        if file_of(parts, part_id) == file_id or file_id not in owners or part_id in owners[file_id]:
            continue
        if part["md5"] and set(put[file_id]) - {part["md5"]} and in_files.get(file_id) != part["md5"]:
            known[there_key(part_id, file_id)] = put[file_id]


def _thrown_file(state: CatalogState, part_id: str, md5: str) -> Optional[str]:
    """一個聲部換掉、刪掉過的這份內容原本在哪個 Drive 檔；不知道是哪個檔時是空字串，沒有換掉過這份內容時為 None"""
    scores = (each.score for each in state.thrown if each.row_id == part_id and each.score is not None)
    return next((score["drive_file_id"] for score in scores if score["md5"] == md5), None)


def _remembered(state: CatalogState, after: Rows, registered: Registered) -> Dict[str, str]:
    """CatalogState.uploads 連同這次沒有譜了的分譜原本登記的檔：刪掉的，或聲部留著、只拿掉譜的，不管是這台還是別台做的。放回來的
    那一列可能還不知道是哪一個檔，要接得上，不另外傳一份

    已經歸別的聲部的檔不記：譜給了別人的那一列之後放上別的，才不會蓋掉它。

    Args:
        state: 改之前的
        after: 改之後的內容
        registered: 檔登記在哪幾列，連同試算表上的
    """
    parts = after[SHEET_PARTS]
    left = {
        part_id: part["drive_file_id"] for part_id, part in state.rows[SHEET_PARTS].items()
        if part["drive_file_id"] and parts.get(part_id) is not part and not _has_any(parts.get(part_id))
    }
    uploads = {**state.uploads, **left}
    return {
        part_id: "" if file_id != file_of(parts, part_id) and registered.is_taken(part_id, file_id) else file_id
        for part_id, file_id in uploads.items()
    }


def _has_any(part: Optional[Row]) -> bool:
    """分譜的一列還在，而且有譜，或登記著檔"""
    return part is not None and bool(part["drive_file_id"] or part["md5"])


def still_wanted(
    uploads: Mapping[str, str], rows: Rows, base: Optional[Rows], known: Mapping[str, Sequence[str]],
) -> Dict[str, str]:
    """拿掉不必傳的：它的版本不在、沒有譜也不知道是哪個檔，或登記的檔跟 Google 上的一樣

    換了又改回來的，內容跟試算表上的一樣也要傳：這台電腦放過別的內容，Drive 上可能是那一份。刪掉的分譜也留著：放回來時照樣是
    這台電腦要傳的，也接得上可能已經傳上去、只是沒收到回應的那個檔。

    Args:
        uploads: 記著要傳的
        rows: 這台電腦現在的內容
        base: 上次同步時的樣子；還沒讀過時為 None
        known: CatalogState.known_on_drive
    """
    def is_wanted(part_id: str) -> bool:
        """這一份還要傳"""
        part = rows[SHEET_PARTS].get(part_id)
        if part is None:
            return True
        if part["edition_id"] not in rows[SHEET_EDITIONS]:
            return False
        if not part["md5"]:
            return bool(uploads[part_id])  # 拿掉了譜、可能已經在 Drive 上的那個檔，只有這裡記得
        if any(content != part["md5"] for content in known.get(part_id, ())):
            return True
        there = base[SHEET_PARTS].get(part_id) if base is not None else None
        return not (part["drive_file_id"] and there is not None and all(part[key] == there[key] for key in REGISTER))
    return {part_id: file_id for part_id, file_id in uploads.items() if is_wanted(part_id)}


def still_known(
    known: Mapping[str, Sequence[str]], rows: Rows, base: Optional[Rows], uploads: Mapping[str, str], thrown: Collection[str] = (),
) -> Dict[str, Sequence[str]]:
    """CatalogState.known_on_drive 拿掉不必再記的：沒有要傳的，試算表上登記的檔與內容也跟這台電腦的一樣了

    這台電腦刪掉的留著：試算表還沒刪的，Drive 上的內容跟試算表的不同不是別處換的，才刪得掉；放回來時也才知道檔裡是什麼。
    thrown 是丟進垃圾桶的檔（CatalogState.drive_bin），也留著。
    """
    there, now = (
        {part["drive_file_id"] for part in each[SHEET_PARTS].values()} if each is not None else set() for each in (base, rows)
    )

    def is_settled(part_id: str) -> bool:
        """試算表上的已經是這台電腦要的"""
        if part_id.startswith((KNOWN_FILE, SEEN_FILE, FILE_OWNER)):
            file_id = part_id.partition("/")[2]
            return file_id in now or file_id not in there and file_id not in thrown
        if part_id.startswith(UNTOLD):
            return part_id.removeprefix(UNTOLD) not in rows[SHEET_PARTS]  # 寫過了才拿掉（with_told）
        part_id = part_id.removeprefix(REPLACED)
        here, old = rows[SHEET_PARTS].get(part_id), base[SHEET_PARTS].get(part_id) if base is not None else None
        return here is not None and old is not None and all(here[key] == old[key] for key in ("drive_file_id", "md5"))
    return {part_id: contents for part_id, contents in known.items() if part_id in uploads or not is_settled(part_id)}


def replaced_contents(state: CatalogState) -> Dict[str, Set[str]]:
    """每一份分譜，這台電腦看過、接著換掉了的內容：試算表上又寫著它們的，是別台換上去的時候還沒寫、現在才寫的，比這台電腦的舊"""
    found: Dict[str, Set[str]] = {}
    for key, contents in state.known_on_drive.items():
        if not key.startswith((KNOWN_FILE, KNOWN_THERE, SEEN_FILE, FILE_OWNER, UNTOLD)):
            found.setdefault(key.removeprefix(REPLACED), set()).update(contents)
    return found


def held_parts(state: CatalogState, sheet: Rows, conflicts: Sequence[Conflict]) -> Set[str]:
    """登記的檔先不寫進試算表的分譜：檔已經在 Drive 上，內容還沒換好

    那一份是從別列移過來的（移到別首換掉那裡的）時，原本那一列也等它，移去的那一列還在等人選、不寫的也是：先寫成缺譜的話，別台哪裡都看不到
    那一份，還會以為那個檔空著。多出來的那一列復原時整列拿掉的也等，版本或樂章一起刪掉的不等：那一列會先沒有地方放。原本那個檔裡已經換成
    別的的（對調）、試算表上本來就沒有登記檔的也不等，等了別台也看不到它。

    Args:
        state: 這台電腦的譜庫
        sheet: 試算表上的，或上次同步時的樣子
        conflicts: 要人選的
    """
    parts, owners = state.rows[SHEET_PARTS], {"", *state.rows[SHEET_EDITIONS], *state.rows[SHEET_MOVEMENTS]}
    held = {part_id for part_id in state.uploads if part_id in parts and parts[part_id]["drive_file_id"]}
    coming = {parts[part_id]["md5"] for part_id in held | undecided_scores(conflicts) & parts.keys()} - {""}
    if not coming:
        return held
    return held | {
        part_id for part_id, there in sheet[SHEET_PARTS].items()
        if there["md5"] in coming and there["drive_file_id"] and (
            all(parts[part_id][key] != there[key] for key in ("md5", "drive_file_id")) if part_id in parts
            else owners >= {there["edition_id"], there["movement_id"]}
        )
    }


def unmarked_parts(state: CatalogState, base: Optional[Rows], is_here: Callable[[str], bool]) -> Dict[str, str]:
    """這台電腦放的、卻沒有記下要傳的：以前的版本存的譜庫沒有這份紀錄。沒送到 Google 過的列是這台電腦加的，內容也在（is_here）；
    不在的是別台還沒傳上來、這台電腦刪掉又放回來的"""
    known = base[SHEET_PARTS] if base is not None else {}
    return {
        part_id: "" for part_id, part in state.rows[SHEET_PARTS].items()
        if part["md5"] and not part["drive_file_id"] and part_id not in known and part_id not in state.uploads
        and is_here(part["md5"])
    }


def wanted_uploads(state: CatalogState, base: Optional[Rows]) -> List[ScoreUpload]:
    """還沒傳的每一份，依樂器表的先後；兩台電腦都換過內容、還沒選的不傳

    Args:
        state: 這台電腦的譜庫
        base: 上次同步時的樣子
    """
    unsettled = undecided_rows(state.conflicts, SHEET_PARTS, "md5")
    parts = state.rows[SHEET_PARTS]
    wanted = [part_id for part_id in state.uploads if part_id not in unsettled and parts.get(part_id, {}).get("md5")]
    names = drive_names(state, wanted)
    owners = by_file(parts) if wanted else {}
    found = []
    for part_id in sorted(wanted, key=lambda part_id: names[part_id]):
        part = state.rows[SHEET_PARTS][part_id]
        there = base[SHEET_PARTS].get(part_id) if base is not None else None
        edition = state.rows[SHEET_EDITIONS][part["edition_id"]]
        movement_id = part["movement_id"] if part["movement_id"] in state.rows[SHEET_MOVEMENTS] else ""
        subfolder = movement_folders(edition).get(movement_id)
        is_registered = bool(part["drive_file_id"])
        is_known = is_registered and there is not None and there["drive_file_id"] == part["drive_file_id"]
        found.append(ScoreUpload(
            part["drive_file_id"] or state.uploads[part_id], part["md5"], names[part_id], part["edition_id"],
            edition["drive_folder_id"], movement_id, subfolder.folder_id if subfolder is not None else "",
            score_place(state.rows, state.locale, part_id), is_registered,
            (*((there["md5"],) if is_known else ()), *state.known_on_drive.get(part_id, ())), is_known,
            is_registered and len(owners[part["drive_file_id"]]) > 1,
        ))
    return found + _wanted_there(state)


def _wanted_there(state: CatalogState) -> List[ScoreUpload]:
    """別台把檔移到還在等人選的一列，這台往那個檔裡放過別的內容（_put_right_there）：換回 Google 上那一列的"""
    found = []
    for conflict in state.conflicts:
        for part_id, part in conflict.theirs.get(SHEET_PARTS, {}).items():
            contents = tuple(state.known_on_drive.get(there_key(part_id, part["drive_file_id"]), ()))
            if contents and part["md5"]:
                rows = {sheet: {**each, **conflict.theirs.get(sheet, {})} for sheet, each in state.rows.items()}
                found.append(ScoreUpload(
                    part["drive_file_id"], part["md5"], part["file_name"], part["edition_id"], "", part["movement_id"], "",
                    score_place(rows, state.locale, part_id), is_registered=True, replaces=contents, is_theirs=True,
                ))
    return found


def without_ours(
    seen: Mapping[str, SeenContent], state: CatalogState, base: Rows, just_put: AbstractSet[str],
) -> Dict[str, SeenContent]:
    """這台電腦換過、內容已經到了 Drive、還沒寫進試算表的檔，照試算表的：照樣要寫，別台電腦才看得出換過

    試算表上已經是別台寫的內容時也照試算表的，才看得出兩台都換過。

    Args:
        seen: 讀到的每一份登記的譜（core/catalog_scores.py 的 seen_contents）
        state: 這台電腦的譜庫
        base: 上次同步時的樣子
        just_put: 開始讀之後，這台電腦換過內容的分譜：讀到的是換之前或之後說不準，一樣算這台電腦的
    """
    put = contents_by_file(state)

    def as_written(part_id: str, content: SeenContent) -> SeenContent:
        """一份；舊的泠靈沒有寫內容指紋的，是上次同步時的。檔剛被別台移到這一列的，這台放的時候它還在原本那一列"""
        ours = (*state.known_on_drive.get(part_id, ()), *put.get(content.file_id, ()))
        # 剛放回去、還不知道寫進去了沒有的，base 裡還沒有這一列
        before = base[SHEET_PARTS].get(part_id, {}).get("md5", "")
        # 上次就看到檔裡是它的，是別台換好、還沒寫進試算表：這台接著換掉它，要送的是換掉它，不是試算表上更早的那一份
        known = part_id in just_put or content.drive in ours and content.drive != before
        written = content.sheet or before
        return content._replace(drive=written) if known and written else content
    return {part_id: as_written(part_id, content) for part_id, content in seen.items()}


def put_over(seen: Mapping[str, SeenContent], state: CatalogState, just_put: AbstractSet[str]) -> Set[str]:
    """這台電腦換好了、試算表還沒寫，Drive 上現在卻是別的內容的分譜：別處在那之後又換過

    又換回來的是這台換掉過的那一份也一樣：那是最後換的，不是試算表寫得慢（replaced_contents）。

    Args:
        seen: Drive 上真的內容（core/catalog_scores.py 的 seen_contents），還沒經 without_ours
        state: 這台電腦的譜庫
        just_put: 看的時候這台可能正在換的分譜，說不準
    """
    parts, known = state.rows[SHEET_PARTS], state.known_on_drive
    return {
        part_id for part_id, content in seen.items()
        if part_id in parts and part_id not in state.uploads and part_id not in just_put and known.get(REPLACED + part_id)
        and parts[part_id]["drive_file_id"] == content.file_id and content.drive not in ("", *known.get(part_id, ()))
    }


def outdated_fingerprints(seen: Mapping[str, SeenContent], state: CatalogState) -> Dict[str, str]:
    """試算表寫的內容指紋是舊的、要由這台電腦改正的：分譜的編號 → Drive 上真的內容

    這台電腦把試算表寫的那份換成了 Drive 上現在的這一份，之後分譜整張不見、別台放回去的是舊的。別台換的由那一台改：兩台同時換的，
    試算表寫的是另一台放的那一份，改掉就說不出兩邊各是什麼了；剛傳好的也正要自己寫。

    Args:
        seen: 登記的每一份，兩邊不同的（seen_contents、without_ours）
        state: 這台電腦的譜庫
    """
    replaced = {
        (each.row_id, each.score["md5"], each.change.after.get("md5", "")) for each in state.thrown
        if each.score is not None and each.step.spot != Spot()  # 從別台收進來的沒有寫是在哪裡改的
    } if seen else ()
    parts = state.rows[SHEET_PARTS]
    return {
        part_id: content.drive for part_id, content in seen.items()
        if part_id in parts and parts[part_id]["md5"] == content.drive
        and (part_id, content.sheet, content.drive) in replaced
    }


def with_untold(before: CatalogState, after: CatalogState, base: Rows, at: str) -> CatalogState:
    """剛換到 Drive 的，試算表登記的跟這台電腦的已經一樣，不會再寫：記著，下一次送的時候再寫一次（untold_parts）

    換上去、試算表還沒寫就又換回來的（復原、選了照 Google 的）就是這樣。中間那一份別台可能讀到了；看別處有沒有改只問試算表，一格都沒有
    寫的話，它會一直停在沒有人要的那一份。選了照 Google 的、把別台換過的放回去時，試算表寫的內容指紋也可能還是更早的。

    Args:
        before: 傳好之前的
        after: 傳好之後的
        base: 上次同步時的樣子
        at: 現在幾點（ISO 8601，帶時區）
    """
    parts, there = after.rows[SHEET_PARTS], base[SHEET_PARTS]
    found = {
        UNTOLD + part_id: [at] for part_id in before.uploads.keys() - after.uploads.keys()
        if part_id in parts and part_id in there and after.known_on_drive.get(REPLACED + part_id)
        and parts[part_id]["md5"] and all(parts[part_id][key] == there[part_id][key] for key in ("drive_file_id", "md5"))
    }
    return replace(after, known_on_drive={**after.known_on_drive, **found}) if found else after


def untold_parts(state: CatalogState) -> Dict[str, str]:
    """要再寫一次的分譜 → 什麼時候換好的（with_untold）；又在傳的、還沒選好的先不寫"""
    unsettled, parts = undecided_rows(state.conflicts, SHEET_PARTS, "md5"), state.rows[SHEET_PARTS]
    return {
        part_id: at[0] for key, at in state.known_on_drive.items()
        if key.startswith(UNTOLD) and (part_id := key.removeprefix(UNTOLD)) in parts and parts[part_id]["md5"]
        and part_id not in state.uploads and part_id not in unsettled
    }


def with_told(state: CatalogState, told: Mapping[str, str]) -> CatalogState:
    """這幾份寫過了（untold_parts 交出來的）；寫的時候又換了一次的留著"""
    gone = {UNTOLD + part_id for part_id, at in told.items() if state.known_on_drive.get(UNTOLD + part_id) in ([at], (at,))}
    return replace(state, known_on_drive={key: each for key, each in state.known_on_drive.items() if key not in gone}) if gone else state


# --- 傳到哪裡了 ---

def with_ids(state: CatalogState, files: Mapping[str, str], folders: Mapping[str, str]) -> CatalogState:
    """跟 Drive 要好了 ID：分譜 → 檔，與要建的資料夾 → ID；已經有的不換"""
    uploads = {part_id: file_id or files.get(part_id, "") for part_id, file_id in state.uploads.items()}
    return replace(state, uploads=uploads, folders={**folders, **state.folders})


def with_folder(state: CatalogState, edition_id: str, folder_id: str) -> CatalogState:
    """版本的資料夾建好了，登記在版本上；已經有了、版本不在了的不改"""
    edition = state.rows[SHEET_EDITIONS].get(edition_id)
    if edition is None or edition["drive_folder_id"]:
        return state
    folders = {key: value for key, value in state.folders.items() if key not in folder_keys(edition_id)}
    return replace(_with_row(state, SHEET_EDITIONS, edition_id, drive_folder_id=folder_id), folders=folders)


def without_folder(state: CatalogState, edition_id: str, folder_id: str) -> CatalogState:
    """版本登記的資料夾不能用了（刪掉了，或人搬走了），拿掉登記，連同裡面的子資料夾；已經換成另一個的不動"""
    edition = state.rows[SHEET_EDITIONS].get(edition_id)
    if edition is None or edition["drive_folder_id"] != folder_id:
        return state
    return _with_row(state, SHEET_EDITIONS, edition_id, **without_drive_folder(edition, folder_id))


def with_attempt(state: CatalogState, upload: ScoreUpload) -> CatalogState:
    """要換掉登記過的檔的內容了：先記下，回應沒收到、又換了一次時，才認得出 Drive 上的是自己放的"""
    if upload.is_theirs:
        return state
    part_id = upload.place.part_id
    contents = dict.fromkeys((*state.known_on_drive.get(part_id, ()), upload.md5))
    return replace(state, known_on_drive={**state.known_on_drive, part_id: list(contents)})


def with_uploaded(state: CatalogState, upload: ScoreUpload, file: DriveFile) -> CatalogState:
    """一份的內容到了 Drive：登記在分譜上；傳的時候人又換了內容的，之後再以同一個檔傳一次。那個檔已經跟著譜給了別的聲部的不登記，另外傳
    一個，那個聲部的內容也放回檔裡

    人在 Drive 上替它取的名稱不登記，寫泠靈取的那一個：登記了就會當成泠靈取的，之後改掉它。
    """
    part_id = upload.place.part_id
    part, uploads = state.rows[SHEET_PARTS].get(part_id), dict(state.uploads)
    if part is None or upload.is_theirs:  # 傳的時候刪掉了；照 Google 上的那一列換回去的（_wanted_there），檔裡已經是它
        return _without_mark(state, there_key(part_id, file.id), {KNOWN_FILE + file.id: [upload.md5]})
    owners = by_file(state.rows[SHEET_PARTS]).get(file.id, ())
    if owners and part_id not in owners:
        known = dict(state.known_on_drive)
        if uploads.get(part_id) == file.id:
            uploads[part_id] = ""
        for owner_id in owners:
            if state.rows[SHEET_PARTS][owner_id]["md5"] not in ("", upload.md5):
                uploads[owner_id] = file.id
                known[owner_id] = list(dict.fromkeys((*known.get(owner_id, ()), upload.md5)))
        return replace(state, uploads=uploads, known_on_drive=known)
    if not part["md5"]:  # 傳的時候譜拿掉了：不登記，只記得是哪個檔
        known = dict.fromkeys((*state.known_on_drive.get(part_id, ()), upload.md5))
        return replace(state, uploads={**uploads, part_id: file.id}, known_on_drive={**state.known_on_drive, part_id: list(known)})
    if part["md5"] == upload.md5:
        uploads.pop(part_id, None)
    elif part_id in uploads:
        uploads[part_id] = file.id
    is_ours = file.name in (upload.name, *ours(state, file_key(part_id)))
    name = file.name if is_ours else part["file_name"] or upload.name
    known = {**state.known_on_drive, part_id: [upload.md5]}
    replaced = {*state.known_on_drive.get(REPLACED + part_id, ()), *state.known_on_drive.get(part_id, ())} - {upload.md5}
    if replaced:
        known[REPLACED + part_id] = sorted(replaced)
    return replace(
        _with_row(state, SHEET_PARTS, part_id, drive_file_id=file.id, file_name=name), uploads=uploads, known_on_drive=known,
    )


def without_file(state: CatalogState, upload: ScoreUpload) -> CatalogState:
    """分譜登記的檔、或要好的 ID 不能用了：拿掉登記，之後當成新的另外傳一個；已經換成另一個的不動。登記的檔名記著，之後又用回那個檔時
    才認得出是泠靈取的"""
    part_id, key = upload.place.part_id, file_key(upload.place.part_id)
    part = state.rows[SHEET_PARTS].get(part_id, {})
    registered, name = part.get("drive_file_id"), part.get("file_name")
    if registered is None or upload.is_theirs:
        return _without_mark(state, there_key(part_id, upload.file_id), {})  # 照 Google 上的那一列換回去的，那個檔已經不能用了：不必再管
    if registered not in ("", upload.file_id):
        return state
    return replace(
        _with_row(state, SHEET_PARTS, part_id, drive_file_id="", file_name=""), uploads={**state.uploads, part_id: ""},
        known_on_drive=known_by_file(state.known_on_drive, part_id, registered),
        renaming={**state.renaming, key: list(dict.fromkeys((*state.renaming.get(key, ()), name)))} if name else state.renaming,
    )


def with_only_content(state: CatalogState, upload: ScoreUpload) -> CatalogState:
    """要的內容不在這台電腦、登記的檔裡也沒有：只留下要的是哪個內容，登記的檔裡是別的，不再登記。這段時間人又換了內容的不動"""
    part = state.rows[SHEET_PARTS].get(upload.place.part_id)
    return without_file(state, upload) if part is not None and part["md5"] == upload.md5 else state


def _without_mark(state: CatalogState, key: str, contents: Mapping[str, Sequence[str]]) -> CatalogState:
    """要替別台那一列換回去的（_put_right_there）做好了；沒有在等的不改

    Args:
        state: 這台電腦的譜庫
        key: 哪一列的哪個檔（there_key）
        contents: known_on_drive 跟著換成什麼
    """
    if key not in state.known_on_drive:
        return state
    known = {name: each for name, each in state.known_on_drive.items() if name != key}
    return replace(state, known_on_drive={**known, **contents})


def _with_row(state: CatalogState, sheet: str, row_id: str, **cells: str) -> CatalogState:
    """一列換掉幾格"""
    rows: Mapping[str, Row] = state.rows[sheet]
    return replace(state, rows={**state.rows, sheet: {**rows, row_id: {**rows[row_id], **cells}}})
