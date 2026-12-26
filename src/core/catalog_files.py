# -*- coding: utf-8 -*-
"""
這台電腦的譜要放到 Drive 的哪裡、叫什麼（ADR 0006），還有哪幾份沒傳

一首曲目一個資料夾，裡面的檔名是「序號-曲名-聲部」：序號是樂器表上的位置，缺譜的照佔；總譜是 00。有樂章的一個樂章一個
子資料夾，曲名用樂章名稱。名稱照譜庫目錄的語言，不看介面語言，每台電腦取的才一樣。

要傳的記在 CatalogState.uploads：這台電腦的人放了新的內容就記下（marked），內容到了 Drive、登記好了才拿掉。別台電腦還沒傳上來的
看起來也是「有內容、沒有 Drive 檔」，沒有這份紀錄就分不出來，會各傳一份。

使用範例：
    uploads = marked(state.uploads, before.rows, state.rows)
    for upload in wanted_uploads(state, base):
        upload.file_id, upload.name, upload.folder_id
"""
from dataclasses import dataclass
from typing import Dict, List, Mapping, Optional, Sequence, Tuple

from core.catalog_constants import SHEET_EDITIONS, SHEET_MOVEMENTS, SHEET_PARTS, SHEET_PIECES
from core.catalog_merge import REGISTER, Conflict
from core.catalog_models import Movement, Part, is_true
from core.catalog_scores import ScorePlace, score_place
from core.catalog_state import CatalogState, Rows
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
        replaces: Drive 上原本該是哪個內容：上次同步時的，與這台電腦放過的；都不是時就是別處也換過了。新的，或還沒送到試算表的是空的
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

    @property
    def key(self) -> Tuple[str, str]:
        """哪一份的哪個內容：換了內容就是另一份要傳的"""
        return self.place.part_id, self.md5


def folder_keys(edition_id: str) -> Tuple[str, str]:
    """建一個版本的資料夾要用的兩個 ID 在 CatalogState.folders 的鍵：它自己的，與有好幾個版本時的曲目資料夾"""
    return edition_id, f"piece/{edition_id}"


def marked(uploads: Mapping[str, str], before: Rows, after: Rows) -> Dict[str, str]:
    """人改了之後要傳的：新放的與換了內容的分譜加進來，已經登記或要過 ID 的沿用那個 Drive 檔，連結才不會變

    Args:
        uploads: 改之前要傳的
        before: 改之前的內容
        after: 改之後的內容
    """
    found = dict(uploads)
    for part_id, part in after[SHEET_PARTS].items():
        old = before[SHEET_PARTS].get(part_id)
        if part is not old and part["md5"] and (old is None or part["md5"] != old["md5"]):
            found[part_id] = part["drive_file_id"] or uploads.get(part_id, "")
    return found


def still_wanted(
    uploads: Mapping[str, str], rows: Rows, base: Optional[Rows], put: Mapping[str, Sequence[str]],
) -> Dict[str, str]:
    """拿掉不必傳的：分譜或它的版本已經不在、沒有譜了，或登記的檔跟 Google 上的一樣

    換了又改回來的，內容跟試算表上的一樣也要傳：這台電腦放過別的內容，Drive 上可能是那一份。

    Args:
        uploads: 記著要傳的
        rows: 這台電腦現在的內容
        base: 上次同步時的樣子；還沒讀過時為 None
        put: CatalogState.put_on_drive
    """
    def is_wanted(part_id: str) -> bool:
        """這一份還要傳"""
        part = rows[SHEET_PARTS].get(part_id)
        if part is None or not part["md5"] or part["edition_id"] not in rows[SHEET_EDITIONS]:
            return False
        if any(content != part["md5"] for content in put.get(part_id, ())):
            return True
        there = base[SHEET_PARTS].get(part_id) if base is not None else None
        return not (part["drive_file_id"] and there is not None and all(part[key] == there[key] for key in REGISTER))
    return {part_id: file_id for part_id, file_id in uploads.items() if is_wanted(part_id)}


def still_put(
    put: Mapping[str, Sequence[str]], rows: Rows, base: Optional[Rows], uploads: Mapping[str, str],
) -> Dict[str, Sequence[str]]:
    """CatalogState.put_on_drive 拿掉不必再記的：沒有要傳的，試算表也跟這台電腦的一樣了，或試算表上已經沒有那個分譜

    這台電腦刪掉了、試算表還沒刪的留著：Drive 上的內容跟試算表的不同，不是別處換的，才刪得掉。
    """
    known = base[SHEET_PARTS] if base is not None else {}

    def is_settled(part_id: str) -> bool:
        """試算表上的已經是這台電腦要的"""
        part = rows[SHEET_PARTS].get(part_id)
        return part is not None and part["md5"] == known[part_id]["md5"]
    return {
        part_id: contents for part_id, contents in put.items()
        if part_id in known and (part_id in uploads or not is_settled(part_id))
    }


def unmarked_parts(state: CatalogState, base: Optional[Rows]) -> Dict[str, str]:
    """這台電腦放的、卻沒有記下要傳的：以前的版本存的譜庫沒有這份紀錄。沒送到 Google 過的列一定是這台電腦加的"""
    known = base[SHEET_PARTS] if base is not None else {}
    return {
        part_id: "" for part_id, part in state.rows[SHEET_PARTS].items()
        if part["md5"] and not part["drive_file_id"] and part_id not in known and part_id not in state.uploads
    }


def wanted_uploads(state: CatalogState, base: Optional[Rows], conflicts: Sequence[Conflict] = ()) -> List[ScoreUpload]:
    """還沒傳的每一份，依樂器表的先後；兩台電腦都換過內容、還沒選的不傳

    Args:
        state: 這台電腦的譜庫
        base: 上次同步時的樣子
        conflicts: 兩邊改到同一格的
    """
    unsettled = {
        row_id for conflict in conflicts if conflict.sheet == SHEET_PARTS and "md5" in conflict.keys
        for row_id in conflict.row_ids
    }
    wanted = [part_id for part_id in state.uploads if part_id not in unsettled and part_id in state.rows[SHEET_PARTS]]
    names = _names(state, wanted)
    found = []
    for part_id in sorted(wanted, key=lambda part_id: names[part_id]):
        part = state.rows[SHEET_PARTS][part_id]
        there = base[SHEET_PARTS].get(part_id) if base is not None else None
        movement = state.rows[SHEET_MOVEMENTS].get(part["movement_id"])
        is_registered = bool(part["drive_file_id"])
        is_same_file = is_registered and there is not None and there["drive_file_id"] == part["drive_file_id"]
        found.append(ScoreUpload(
            state.uploads[part_id], part["md5"], names[part_id], part["edition_id"],
            state.rows[SHEET_EDITIONS][part["edition_id"]]["drive_folder_id"],
            movement_folder_name(_movement(movement)) if movement else "", score_place(state.rows, part_id), is_registered,
            (there["md5"], *state.put_on_drive.get(part_id, ())) if is_same_file else (),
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
