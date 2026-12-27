# -*- coding: utf-8 -*-
"""
改曲目資訊的規則：一次改一欄（core/piece_info.py 的 InfoField）

曲名、體裁、作曲、編曲、曲種、難度與備註在曲目那一列，改一次每個樂章都改。第幾樂章、樂章名稱與時長跟著樂章，各版本共用；沒有分樂章的
一首填了第幾樂章或樂章名稱，就成為一個樂章，樂器表與譜跟著過去，都清空時改回來。版本名稱、出版社與年份只改那個版本。

使用範例：
    movement_id = set_info(edits, "p1", "", "e1", InfoField.NUMBER, "第四樂章")
"""
from dataclasses import replace
from enum import Enum
from typing import Callable, Dict, List, Mapping, Sequence, Tuple

from core.catalog_constants import (
    SHEET_COMPOSERS, SHEET_DURATIONS, SHEET_EDITIONS, SHEET_MOVEMENTS, SHEET_PARTS, SHEET_PERFORMANCES, SHEET_PIECES,
)
from core.catalog_display import composer_name, composer_named, edition_names, indistinct_piece
from core.catalog_durations import PieceDurations, write_duration
from core.catalog_edits import SheetEdits
from core.catalog_models import Composer, Duration, Edition, Movement, Piece, sort_order_key
from core.catalog_register import active_edition
from core.catalog_rows import numbered_models, numbered_records, read_models
from core.movement_names import in_number_order, movement_numeral, movement_place
from core.piece_info import InfoField, typed_duration, typed_year
from core.voice_edits import NotThere, edition_to_edit


class InfoProblem(Enum):
    """這樣改不行的原因；值是字串鍵 info.problem.<它>"""
    NO_TITLE = "no_title"                  # 曲名空著
    SAME_PIECE = "same_piece"              # 改完跟另一首分不出來
    NUMBER = "number"                      # 看不懂第幾樂章
    NO_MOVEMENT_NAME = "no_movement_name"  # 有好幾個樂章，編號與名稱都空著就分不出來
    SAME_MOVEMENT = "same_movement"        # 有別的樂章編號與名稱都一樣
    DURATION = "duration"                  # 看不懂時長
    YEAR = "year"                          # 看不懂年份
    NO_EDITION_NAME = "no_edition_name"    # 有好幾個版本，要取名才分得開
    SAME_EDITION_NAME = "same_edition_name"  # 有別的版本叫這個名字


class BadInfo(Exception):
    """這樣改不行，什麼都沒改"""

    def __init__(self, problem: InfoProblem):
        """
        Args:
            problem: 為什麼
        """
        super().__init__(problem.value)
        self.problem = problem


_PIECE_COLUMNS = {
    InfoField.TITLE: "title", InfoField.FORM: "form", InfoField.ARRANGER: "arranger", InfoField.GENRE: "genre",
    InfoField.LEVEL: "difficulty_level", InfoField.NOTES: "notes",
}
# 哪幾首是同一首看這些
_TELLS_APART = (InfoField.TITLE, InfoField.COMPOSER, InfoField.ARRANGER)
_EDITION_COLUMNS = {InfoField.EDITION: "edition_label", InfoField.PUBLISHER: "publisher", InfoField.YEAR: "year"}
_MOVEMENT_COLUMNS = {InfoField.NUMBER: "movement_number", InfoField.MOVEMENT: "name"}


def set_info(edits: SheetEdits, piece_id: str, movement_id: str, edition_id: str, field: InfoField, text: str) -> str:
    """改一欄；跟原本一樣時不寫

    Args:
        edits: 這次改動
        piece_id: 哪一首
        movement_id: 打開的是哪個樂章；沒有分樂章的是空字串
        edition_id: 打開的是哪個版本
        field: 哪一欄
        text: 人打的字

    Returns:
        改完之後是哪個樂章：填了第幾樂章才成為樂章的是新的編號

    Raises:
        NotThere: 曲目、樂章或版本已經不在
        BadInfo: 這樣改不行
    """
    text = text.strip()
    if field in _EDITION_COLUMNS:
        _set_edition(edits, piece_id, edition_id, field, text)
    elif field in _MOVEMENT_COLUMNS:
        return _set_movement(edits, piece_id, movement_id, field, text)
    elif field is InfoField.DURATION:
        _set_duration(edits, piece_id, movement_id, text)
    else:
        _set_piece(edits, piece_id, field, text)
    return movement_id


def _find(edits: SheetEdits, sheet: str, row_id: str) -> Tuple[int, Mapping[str, str]]:
    """一列的列號與內容

    Raises:
        NotThere: 已經不在
    """
    for number, record in numbered_records(edits.tables[sheet], sheet):
        if record["id"] == row_id:
            return number, record
    raise NotThere(row_id)


# --- 整套共用的 ---

def _set_piece(edits: SheetEdits, piece_id: str, field: InfoField, text: str) -> None:
    """改曲目那一列的一欄；曲名、作曲、編曲改完要跟別首分得出來"""
    row, record = _find(edits, SHEET_PIECES, piece_id)
    if field is InfoField.TITLE and not text:
        raise BadInfo(InfoProblem.NO_TITLE)
    composers = read_models(edits.tables[SHEET_COMPOSERS], SHEET_COMPOSERS, Composer)
    known = composer_named(text, composers) if field is InfoField.COMPOSER and text else None
    if field is InfoField.COMPOSER:
        is_same = known.id == record["composer_id"] if known else not text and not record["composer_id"]
    else:
        is_same = text == record[_PIECE_COLUMNS[field]].strip()
    if is_same:
        return
    if field in _TELLS_APART:
        _check_distinct(edits, piece_id, composers, field, text)
    if field is InfoField.COMPOSER:
        edits.set(SHEET_PIECES, row, "composer_id", known.id if known else edits.add(SHEET_COMPOSERS, {"name": text}) if text else "")
    else:
        edits.set(SHEET_PIECES, row, _PIECE_COLUMNS[field], text)


def _check_distinct(edits: SheetEdits, piece_id: str, composers: Sequence[Composer], field: InfoField, text: str) -> None:
    """改完之後曲名、作曲家、編曲與區別跟另一首都一樣時不行"""
    pieces = read_models(edits.tables[SHEET_PIECES], SHEET_PIECES, Piece)
    piece = next(each for each in pieces if each.id == piece_id)
    now = {
        InfoField.TITLE: piece.title, InfoField.COMPOSER: composer_name(piece, composers), InfoField.ARRANGER: piece.arranger,
        field: text,
    }
    if indistinct_piece(*(now[each] for each in _TELLS_APART), piece.distinction, pieces, composers, exclude_id=piece_id):
        raise BadInfo(InfoProblem.SAME_PIECE)


# --- 版本的 ---

def _set_edition(edits: SheetEdits, piece_id: str, edition_id: str, field: InfoField, text: str) -> None:
    """改版本那一列的一欄；有兩個以上版本時不能沒有名稱，也不能同名。沒有填名稱的叫出版社的名字（edition_folder_name）"""
    if not edition_id:  # 只有曲目、還沒有版本的
        _find(edits, SHEET_PIECES, piece_id)
        if not text:
            return
        edition_id = edition_to_edit(edits, piece_id, "")
        edits.show_changes()
    row, record = _find(edits, SHEET_EDITIONS, edition_id)
    called = _edition_name({**record, _EDITION_COLUMNS[field]: text})
    if called != _edition_name(record):
        names = {
            each["id"]: _edition_name(each) for _row, each in numbered_records(edits.tables[SHEET_EDITIONS], SHEET_EDITIONS)
            if each["piece_id"] == piece_id
        }
        checked = edition_names({**names, edition_id: called}, (edition_id,))
        if not checked.ok:
            raise BadInfo(InfoProblem.NO_EDITION_NAME if checked.missing else InfoProblem.SAME_EDITION_NAME)
    if field is InfoField.YEAR:
        try:
            text = typed_year(text)
        except ValueError as error:
            raise BadInfo(InfoProblem.YEAR) from error
    if record[_EDITION_COLUMNS[field]].strip() != text:
        edits.set(SHEET_EDITIONS, row, _EDITION_COLUMNS[field], text)


def _edition_name(record: Mapping[str, str]) -> str:
    """一個版本叫什麼：版本名稱，沒有就出版社；都沒有時是空字串"""
    return record["edition_label"].strip() or record["publisher"].strip()


# --- 樂章的 ---

def _set_movement(edits: SheetEdits, piece_id: str, movement_id: str, field: InfoField, text: str) -> str:
    """改第幾樂章或樂章名稱，回傳樂章的編號；沒有分樂章的一首填了就成為樂章，唯一的樂章都清空就改回沒有分樂章"""
    _find(edits, SHEET_PIECES, piece_id)
    movements = [
        (row, movement) for row, movement in numbered_models(edits.tables[SHEET_MOVEMENTS], SHEET_MOVEMENTS, Movement)
        if movement.piece_id == piece_id
    ]
    if not movement_id and movements and not _whole_parts(edits, piece_id):  # 打字的時候別處已經改成樂章了
        if len(movements) > 1:
            raise NotThere(piece_id)
        movement_id = movements[0][1].id
    row, record = _find(edits, SHEET_MOVEMENTS, movement_id) if movement_id else (0, {"movement_number": "", "name": ""})
    number, name = movement_numeral(record["movement_number"]), record["name"].strip()
    if field is InfoField.NUMBER:
        text = movement_numeral(text)
        if text and text != number and not movement_place(text):
            raise BadInfo(InfoProblem.NUMBER)
    if text == (number if field is InfoField.NUMBER else name):
        return movement_id
    if not movement_id:
        return _made_movement(edits, piece_id, movements, _MOVEMENT_COLUMNS[field], text)
    number, name = (text, name) if field is InfoField.NUMBER else (number, text)
    if not number and not name:
        if len(movements) > 1 or _whole_parts(edits, piece_id):
            raise BadInfo(InfoProblem.NO_MOVEMENT_NAME)
        _undo_movement(edits, piece_id, movement_id, row)
        return ""
    _check_names(movements, movement_id, number, name)
    edits.set(SHEET_MOVEMENTS, row, _MOVEMENT_COLUMNS[field], text)
    if field is InfoField.NUMBER:
        _put_in_order(edits, [
            (each_row, each if each.id != movement_id else replace(each, movement_number=number)) for each_row, each in movements
        ])
    return movement_id


def _check_names(movements: List[Tuple[int, Movement]], movement_id: str, number: str, name: str) -> None:
    """編號與名稱都跟別的樂章一樣時不行：清單與 Drive 上的資料夾都分不出來"""
    if any(
        each.id != movement_id and (movement_numeral(each.movement_number), each.name.strip()) == (number, name)
        for _row, each in movements
    ):
        raise BadInfo(InfoProblem.SAME_MOVEMENT)


def _made_movement(edits: SheetEdits, piece_id: str, movements: List[Tuple[int, Movement]], column: str, text: str) -> str:
    """整首的樂器表成為一個樂章的，每個版本都是；時長跟著過去"""
    number, name = (text, "") if column == "movement_number" else ("", text)
    _check_names(movements, "", number, name)
    order = str(max((sort_order_key(each.sort_order)[1] for _row, each in movements), default=0) + 1)
    row = max(len(edits.tables[SHEET_MOVEMENTS]), 1) + 1
    movement_id = edits.add(SHEET_MOVEMENTS, {"piece_id": piece_id, column: text, "sort_order": order})
    _move_place(edits, piece_id, "", movement_id)
    edits.show_changes()
    _put_in_order(edits, [*movements, (row, Movement(movement_id, piece_id, number, name, sort_order=order))])
    return movement_id


def _undo_movement(edits: SheetEdits, piece_id: str, movement_id: str, row: int) -> None:
    """唯一的樂章改回整首"""
    _move_place(edits, piece_id, movement_id, "")
    edits.delete(SHEET_MOVEMENTS, row)


def _move_place(edits: SheetEdits, piece_id: str, before: str, after: str) -> None:
    """一首每個版本的一處（整首或一個樂章）換到另一處：樂器表、時長，與指著那個樂章的演出"""
    editions = {each.id for each in read_models(edits.tables[SHEET_EDITIONS], SHEET_EDITIONS, Edition) if each.piece_id == piece_id}
    belongs: Dict[str, Callable[[Mapping[str, str]], bool]] = {
        SHEET_PARTS: lambda record: record["edition_id"] in editions,
        SHEET_DURATIONS: lambda record: record["piece_id"] == piece_id or not record["piece_id"] and record["edition_id"] in editions,
        SHEET_PERFORMANCES: lambda record: bool(before) and record["piece_id"] == piece_id,
    }
    for sheet, is_mine in belongs.items():
        for row, record in numbered_records(edits.tables[sheet], sheet):
            if record["movement_id"] == before and is_mine(record):
                edits.set(sheet, row, "movement_id", after)


def _whole_parts(edits: SheetEdits, piece_id: str) -> bool:
    """整首也有自己的樂器表"""
    editions = {each.id for each in read_models(edits.tables[SHEET_EDITIONS], SHEET_EDITIONS, Edition) if each.piece_id == piece_id}
    return any(
        record["edition_id"] in editions and not record["movement_id"]
        for _row, record in numbered_records(edits.tables[SHEET_PARTS], SHEET_PARTS)
    )


def _put_in_order(edits: SheetEdits, movements: List[Tuple[int, Movement]]) -> None:
    """寫下先後（in_number_order）

    Args:
        edits: 這次改動
        movements: 每個樂章的列號與改好的內容
    """
    before = sorted(movements, key=lambda pair: sort_order_key(pair[1].sort_order))
    after = in_number_order(before, lambda pair: movement_numeral(pair[1].movement_number))
    if after != before:
        for order, (row, each) in enumerate(after, start=1):
            if each.sort_order.strip() != str(order):
                edits.set(SHEET_MOVEMENTS, row, "sort_order", str(order))


def _set_duration(edits: SheetEdits, piece_id: str, movement_id: str, text: str) -> None:
    """改時長：樂章的，沒有分樂章時是整首的；清空整首的之後，每個樂章都填了就是加起來"""
    try:
        seconds = typed_duration(text)
    except ValueError as error:
        raise BadInfo(InfoProblem.DURATION) from error
    _row, piece = _find(edits, SHEET_PIECES, piece_id)
    if movement_id:
        _find(edits, SHEET_MOVEMENTS, movement_id)
    editions = read_models(edits.tables[SHEET_EDITIONS], SHEET_EDITIONS, Edition)
    durations = PieceDurations(
        numbered_models(edits.tables[SHEET_DURATIONS], SHEET_DURATIONS, Duration),
        read_models(edits.tables[SHEET_PIECES], SHEET_PIECES, Piece), editions,
        read_models(edits.tables[SHEET_MOVEMENTS], SHEET_MOVEMENTS, Movement),
    )
    key = durations.key(piece_id, movement_id)
    now = durations.stored(key) if movement_id else durations.whole(piece_id)
    if now == seconds or seconds is None and not movement_id and now == durations.summed(piece_id):
        return
    found = Piece(id=piece["id"], active_edition_id=piece["active_edition_id"])
    edition = active_edition(found, [each for each in editions if each.piece_id == piece_id])
    write_duration(edits, durations, key, piece_id, edition.id if edition else "", seconds)
