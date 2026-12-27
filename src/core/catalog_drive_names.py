# -*- coding: utf-8 -*-
"""
譜庫的譜在 Drive 上放在哪裡、叫什麼（ADR 0006）

一首曲目一個資料夾，裡面的檔名是「序號-曲名-聲部」：序號是樂器表上的位置，缺譜的照佔；總譜是 00。有樂章的一個樂章一個
子資料夾，曲名用樂章名稱。名稱照譜庫目錄的語言，不看介面語言，每台電腦取的才一樣。版本的資料夾由
services/catalog_service.py 的 place_edition 建。

使用範例：
    drive_names(state, [part_id])[part_id]              # "01-望春風-梆笛.pdf"
    drive_subfolder(state.rows, state.rows[SHEET_PARTS][part_id])
"""
from typing import Dict, List, Mapping, Sequence, Tuple

from core.catalog_constants import SHEET_EDITIONS, SHEET_MOVEMENTS, SHEET_PARTS, SHEET_PIECES
from core.catalog_cuts import combined_labels
from core.catalog_models import Movement, Part, is_true
from core.catalog_rows import Row, Rows
from core.catalog_state import CatalogState
from core.catalog_voices import named_parts
from core.constants import SCORE_NUMBER
from core.deposit import movement_folder_name
from core.locale import t_in
from core.movement_names import movement_numeral, movement_title
from core.naming import file_name_of, number_text

# 檔名的格式，跟匯出檔名用同一套變數（core/naming.py）
DRIVE_NAME_FORMAT = "{序號}-{曲名}-{樂器}"


def drive_names(state: CatalogState, wanted: Sequence[str]) -> Dict[str, str]:
    """這幾份譜的檔名

    Args:
        state: 這台電腦的譜庫
        wanted: 分譜的編號
    """
    parts = state.rows[SHEET_PARTS]
    places: Dict[Tuple[str, str], List[Tuple[int, Part]]] = {
        (parts[part_id]["edition_id"], parts[part_id]["movement_id"]): [] for part_id in wanted
    }
    for row in parts.values() if places else ():
        place = places.get((row["edition_id"], row["movement_id"]))
        if place is not None:
            place.append((0, Part(
                id=row["id"], instrument_name=row["instrument_name"], sort_order=row["sort_order"], is_score=row["is_score"],
                is_combined=row["is_combined"], notes=row["notes"],
            )))
    numbers, labels = {}, {}
    for rows in places.values():
        voices = named_parts(rows)
        numbers.update({part.id: number_text(place, len(voices)) for place, (_row, part) in enumerate(voices, start=1)})
        combined = [part for _row, part in rows if is_true(part.is_combined)]
        if combined:
            title = _title(state.rows, parts[combined[0].id])
            labels.update(zip((part.id for part in combined), combined_labels(title, [part.notes for part in combined])))
    found = {}
    for part_id in wanted:
        part = parts[part_id]
        is_score = is_true(part["is_score"])
        found[part_id] = file_name_of(
            DRIVE_NAME_FORMAT, SCORE_NUMBER if is_score else numbers.get(part_id, ""), _title(state.rows, part),
            t_in(state.locale, "library.score") if is_score
            else f"{t_in(state.locale, 'library.combined')} {labels[part_id]}".strip() if is_true(part["is_combined"])
            else part["instrument_name"].strip(),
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


def drive_subfolder(rows: Rows, part: Row) -> str:
    """一份譜放在版本資料夾裡的哪個子資料夾：有樂章的一個樂章一個；整首的是空字串"""
    row = rows[SHEET_MOVEMENTS].get(part["movement_id"])
    if row is None:
        return ""
    return movement_folder_name(Movement(id=row["id"], movement_number=row["movement_number"], name=row["name"]))
