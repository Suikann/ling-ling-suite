# -*- coding: utf-8 -*-
"""
這台電腦的譜要放到 Drive 的哪裡、叫什麼（ADR 0006），還有哪幾份沒傳

一首曲目一個資料夾，裡面的檔名是「序號-曲名-聲部」：序號是樂器表上的位置，缺譜的照佔；總譜是 00。有樂章的一個樂章一個
子資料夾，曲名用樂章名稱。名稱照譜庫目錄的語言，不看介面語言，每台電腦取的才一樣。

要傳的記在 CatalogState.uploads：這台電腦的人放了新的內容就記下（with_changes），內容到了 Drive、登記好了才拿掉。別台電腦還沒傳上來的
看起來也是「有內容、沒有 Drive 檔」，沒有這份紀錄就分不出來，會各傳一份。

使用範例：
    state = with_changes(state, rows, base, is_here)
    for upload in wanted_uploads(state, base):
        upload.file_id, upload.name, upload.folder_id
"""
from dataclasses import dataclass, replace
from enum import Enum, auto
from typing import Callable, Dict, List, Mapping, Optional, Sequence, Set, Tuple

from core.catalog_conflicts import undecided_rows
from core.catalog_constants import REGISTER, SHEET_EDITIONS, SHEET_MOVEMENTS, SHEET_PARTS, SHEET_PIECES
from core.catalog_models import DriveFile, Movement, Part, is_true
from core.catalog_scores import ScorePlace, score_place
from core.catalog_rows import Rows
from core.catalog_state import CatalogState
from core.catalog_voices import named_parts
from core.constants import DRIVE_NAME_FORMAT, SCORE_NUMBER
from core.deposit import movement_folder_name
from core.locale import t_in
from core.movement_names import movement_numeral, movement_title
from core.naming import file_name_of, number_text


@dataclass(frozen=True)
class ScoreUpload:
    """還沒傳的一份

    Attributes:
        file_id: 要放在哪個 Drive 檔：預先要到的 ID，或已經登記的那個檔（換內容）；還沒要到時是空字串
        md5: 內容
        name: 檔名
        edition_id: 哪個版本
        folder_id: 版本的 Drive 資料夾；還沒建時是空字串
        movement_folder: 樂章的子資料夾叫什麼；整首的是空字串
        place: 在譜庫的哪裡
        is_registered: 換的是已經登記在分譜的檔，不是新的
        replaces: Drive 上原本該是哪個內容：上次同步時的，與這台電腦放過的；都不是時不是這台電腦放的
        is_known: 試算表上這個分譜登記的就是這個檔
    """
    file_id: str
    md5: str
    name: str
    edition_id: str
    folder_id: str
    movement_folder: str
    place: ScorePlace
    is_registered: bool = False
    replaces: Tuple[str, ...] = ()
    is_known: bool = False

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
        return Putting.REPLACE
    # 試算表上沒有這個分譜時不會有人選：不知道是誰的就不動它
    return Putting.CHANGED if upload.is_known else Putting.NEW_FILE


def folder_keys(edition_id: str) -> Tuple[str, str]:
    """建一個版本的資料夾要用的兩個 ID 在 CatalogState.folders 的鍵：它自己的，與有好幾個版本時的曲目資料夾"""
    return edition_id, f"piece/{edition_id}"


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
    uploads, known = dict(state.uploads), dict(state.known_on_drive)
    for part_id, part in rows[SHEET_PARTS].items():
        old = state.rows[SHEET_PARTS].get(part_id)
        if part is old or not part["md5"] or old is not None and part["md5"] == old["md5"]:
            continue
        if not part["drive_file_id"] and not is_here(part["md5"]):
            continue
        uploads[part_id] = part["drive_file_id"] or uploads.get(part_id, "")
        # 已經在等著傳的，前一個內容沒有放進去過；剛放回來的還沒記過，檔裡就是放回來時的內容
        if old is not None and old["drive_file_id"] and not (part_id in state.uploads and part_id in known):
            known[part_id] = list(dict.fromkeys((*known.get(part_id, ()), old["md5"])))
    return replace(state, rows=rows, uploads=still_wanted(uploads, rows, base, known), known_on_drive=known)


def with_merged(state: CatalogState, rows: Rows, base: Rows) -> CatalogState:
    """跟 Google 上的合成 rows 之後的樣子，連同還要傳哪幾份

    登記的檔換成別台另外傳的那一個時，這台電腦換上去、試算表還沒寫的內容不在那裡面，要再傳一次。

    Args:
        state: 合之前的
        rows: 合好的內容
        base: 下次的 base
    """
    uploads, known = dict(state.uploads), dict(state.known_on_drive)
    for part_id, part in rows[SHEET_PARTS].items():
        old, there = state.rows[SHEET_PARTS].get(part_id), base[SHEET_PARTS].get(part_id)
        if old is None or old["drive_file_id"] in ("", part["drive_file_id"]) or not part["md5"]:
            continue
        if there is None or there["md5"] != part["md5"]:
            uploads[part_id] = part["drive_file_id"]
            known.pop(part_id, None)
    uploads = still_wanted(uploads, rows, base, known)
    return replace(state, rows=rows, uploads=uploads, known_on_drive=still_known(known, rows, base, uploads))


def still_wanted(
    uploads: Mapping[str, str], rows: Rows, base: Optional[Rows], known: Mapping[str, Sequence[str]],
) -> Dict[str, str]:
    """拿掉不必傳的：沒有譜了、它的版本不在，或登記的檔跟 Google 上的一樣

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
        if not part["md5"] or part["edition_id"] not in rows[SHEET_EDITIONS]:
            return False
        if any(content != part["md5"] for content in known.get(part_id, ())):
            return True
        there = base[SHEET_PARTS].get(part_id) if base is not None else None
        return not (part["drive_file_id"] and there is not None and all(part[key] == there[key] for key in REGISTER))
    return {part_id: file_id for part_id, file_id in uploads.items() if is_wanted(part_id)}


def still_known(
    known: Mapping[str, Sequence[str]], rows: Rows, base: Optional[Rows], uploads: Mapping[str, str],
) -> Dict[str, Sequence[str]]:
    """CatalogState.known_on_drive 拿掉不必再記的：沒有要傳的，試算表上登記的檔與內容也跟這台電腦的一樣了

    這台電腦刪掉的留著：試算表還沒刪的，Drive 上的內容跟試算表的不同不是別處換的，才刪得掉；放回來時也才知道檔裡是什麼。
    """
    def is_settled(part_id: str) -> bool:
        """試算表上的已經是這台電腦要的"""
        here, there = rows[SHEET_PARTS].get(part_id), base[SHEET_PARTS].get(part_id) if base is not None else None
        return here is not None and there is not None and all(here[key] == there[key] for key in ("drive_file_id", "md5"))
    return {part_id: contents for part_id, contents in known.items() if part_id in uploads or not is_settled(part_id)}


def held_parts(state: CatalogState) -> Set[str]:
    """登記的檔先不寫進試算表的分譜：檔已經在 Drive 上，內容還沒換好"""
    parts = state.rows[SHEET_PARTS]
    return {part_id for part_id in state.uploads if part_id in parts and parts[part_id]["drive_file_id"]}


def unmarked_parts(state: CatalogState, base: Optional[Rows]) -> Dict[str, str]:
    """這台電腦放的、卻沒有記下要傳的：以前的版本存的譜庫沒有這份紀錄。沒送到 Google 過的列一定是這台電腦加的"""
    known = base[SHEET_PARTS] if base is not None else {}
    return {
        part_id: "" for part_id, part in state.rows[SHEET_PARTS].items()
        if part["md5"] and not part["drive_file_id"] and part_id not in known and part_id not in state.uploads
    }


def wanted_uploads(state: CatalogState, base: Optional[Rows]) -> List[ScoreUpload]:
    """還沒傳的每一份，依樂器表的先後；兩台電腦都換過內容、還沒選的不傳

    Args:
        state: 這台電腦的譜庫
        base: 上次同步時的樣子
    """
    unsettled = undecided_rows(state.conflicts, SHEET_PARTS, "md5")
    wanted = [part_id for part_id in state.uploads if part_id not in unsettled and part_id in state.rows[SHEET_PARTS]]
    names = _names(state, wanted)
    found = []
    for part_id in sorted(wanted, key=lambda part_id: names[part_id]):
        part = state.rows[SHEET_PARTS][part_id]
        there = base[SHEET_PARTS].get(part_id) if base is not None else None
        movement = state.rows[SHEET_MOVEMENTS].get(part["movement_id"])
        is_registered = bool(part["drive_file_id"])
        is_known = is_registered and there is not None and there["drive_file_id"] == part["drive_file_id"]
        found.append(ScoreUpload(
            part["drive_file_id"] or state.uploads[part_id], part["md5"], names[part_id], part["edition_id"],
            state.rows[SHEET_EDITIONS][part["edition_id"]]["drive_folder_id"],
            movement_folder_name(_movement(movement)) if movement else "", score_place(state.rows, part_id), is_registered,
            (*((there["md5"],) if is_known else ()), *state.known_on_drive.get(part_id, ())), is_known,
        ))
    return found


def _names(state: CatalogState, wanted: Sequence[str]) -> Dict[str, str]:
    """這幾份譜的檔名"""
    parts = state.rows[SHEET_PARTS]
    places: Dict[Tuple[str, str], List[Tuple[int, Part]]] = {
        (parts[part_id]["edition_id"], parts[part_id]["movement_id"]): [] for part_id in wanted
    }
    for row in parts.values() if places else ():
        place = places.get((row["edition_id"], row["movement_id"]))
        if place is not None:
            place.append((0, Part(
                id=row["id"], instrument_name=row["instrument_name"], sort_order=row["sort_order"], is_score=row["is_score"],
            )))
    numbers = {}
    for rows in places.values():
        voices = named_parts(rows)
        numbers.update({part.id: number_text(place, len(voices)) for place, (_row, part) in enumerate(voices, start=1)})
    found = {}
    for part_id in wanted:
        part = parts[part_id]
        is_score = is_true(part["is_score"])
        found[part_id] = file_name_of(
            DRIVE_NAME_FORMAT, SCORE_NUMBER if is_score else numbers.get(part_id, ""), _title(state.rows, part),
            t_in(state.locale, "library.score") if is_score else part["instrument_name"].strip(),
        )
    return found


def _title(rows: Rows, part: Mapping[str, str]) -> str:
    """檔名上的曲名：有樂章時用樂章名稱，樂章沒有名稱時寫到第幾樂章"""
    piece_id = rows[SHEET_EDITIONS].get(part["edition_id"], {}).get("piece_id", "")
    title = rows[SHEET_PIECES].get(piece_id, {}).get("title", "").strip()
    movement = rows[SHEET_MOVEMENTS].get(part["movement_id"])
    if movement is None:
        return title
    return movement["name"].strip() or movement_title(title, movement_numeral(movement["movement_number"]), "")


def _movement(row: Mapping[str, str]) -> Movement:
    """樂章的一列換成資料模型"""
    return Movement(id=row["id"], movement_number=row["movement_number"], name=row["name"])
