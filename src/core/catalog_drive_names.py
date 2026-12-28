# -*- coding: utf-8 -*-
"""
譜庫的譜在 Drive 上放在哪裡、叫什麼（ADR 0006）

一首曲目一個資料夾；有兩個以上版本時裡面一個版本一個子資料夾，有樂章的再一個樂章一個。裡面的檔名照社團設定的檔名格式
（core/file_name_format.py）：序號是樂器表上的位置，缺譜的照佔；總譜是 00。有樂章時曲名用樂章名稱。資料夾照譜庫目錄的語言，檔名上的
聲部連同「總譜」「合併譜」照社團設定的「聲部名稱」，都不看介面語言，每台電腦取的才一樣。

這裡只說「現在該叫什麼」；跟 Drive 上的不同時怎麼改是 core/catalog_renames.py。

使用範例：
    drive_names(state, [part_id])[part_id]                         # "01-望春風-梆笛.pdf"
    DriveNames().of(state.rows, state.locale)["p1"]                # 曲目資料夾、版本、樂章與每一份的
"""
from typing import Collection, Dict, Iterable, List, Mapping, NamedTuple, Optional, Sequence, Set, Tuple

from core.catalog_constants import SHEET_COMPOSERS, SHEET_EDITIONS, SHEET_MOVEMENTS, SHEET_PARTS, SHEET_PIECES
from core.catalog_cuts import combined_labels
from core.catalog_display import composer_label, edition_folder_name, piece_folder_name
from core.catalog_models import Composer, Edition, Part, Piece, is_true
from core.catalog_rows import Row, Rows, as_model
from core.catalog_state import CatalogState
from core.catalog_voices import named_parts
from core.club_settings import file_format, is_language_unread
from core.constants import SCORE_NUMBER
from core.drive_name_keys import NameKey, edition_key, file_key, movement_key, piece_key
from core.file_name_format import DEFAULT_FORMAT, FileNaming, format_problem, name_file
from core.instrument_book import InstrumentBook, VoiceWords, book_of
from core.locale import t_in
from core.movement_names import movement_numeral, movement_title
from core.naming import number_text
from core.piece_info import title_in_file


class _PieceRows(NamedTuple):
    """一首的名稱用到的每一列與設定；都沒有變時名稱也不會變"""
    piece: Row
    composer: Optional[Row]
    editions: Tuple[Row, ...]
    movements: Tuple[Row, ...]
    parts: Tuple[Row, ...]
    template: str
    locale: str
    wording: Tuple  # 聲部名稱怎麼寫（core/instrument_book.py）
    is_named: bool  # 知道檔名該叫什麼：檔名格式、聲部名稱的語言都看得懂


# --- 現在該叫什麼 ---

class DriveNames:
    """每一首在 Drive 上該叫什麼；內容沒有變的曲目沿用算過的，不重算"""

    def __init__(self):
        """還沒算過任何一首"""
        # 曲目 → 算過的（用到的，名稱），留最近兩份：這台電腦的與上次同步時的輪流問
        self._known: Dict[str, List[Tuple[_PieceRows, Mapping[NameKey, str]]]] = {}

    def of(self, rows: Rows, locale: str) -> Dict[str, Mapping[NameKey, str]]:
        """曲目的編號 → 它的資料夾與每一份譜的名稱：以 piece_key、edition_key、movement_key、file_key 認

        只有一個版本時版本的資料夾就是曲目資料夾，不另外列。檔名格式不能用、聲部名稱的語言看不懂時不列譜：不知道要叫什麼就不動。

        Args:
            rows: 譜庫的內容
            locale: 譜庫目錄的語言
        """
        found = {}
        for piece_id, used in _grouped(rows, locale, file_format(rows)).items():
            known = self._known.setdefault(piece_id, [])
            names = next((names for before, names in known if before == used), None)
            if names is None:
                names = _names(used, book_of(rows, locale))
                known[:] = [(used, names), *known[:1]]
            found[piece_id] = names
        return found


def drive_names(state: CatalogState, wanted: Sequence[str]) -> Dict[str, str]:
    """這幾份譜的檔名；檔名格式不能用時照預設的

    Args:
        state: 這台電腦的譜庫
        wanted: 分譜的編號
    """
    if not wanted:
        return {}
    parts, editions = state.rows[SHEET_PARTS], state.rows[SHEET_EDITIONS]
    pieces = {editions.get(parts[part_id]["edition_id"], {}).get("piece_id", "") for part_id in wanted}
    template = file_format(state.rows)
    template = DEFAULT_FORMAT if format_problem(template) else template
    names: Dict[str, str] = {}
    for used in _grouped(state.rows, state.locale, template, pieces).values():
        names.update(_file_names(used, book_of(state.rows, state.locale)))
    voices = VoiceWords(state.rows, state.locale)
    # 上面的曲目已經不在的，還有版本時照樣傳：檔名沒有曲名
    return {
        part_id: names.get(file_key(part_id)) or _lone_name(parts[part_id], voices.of(parts[part_id]), template, voices.language)
        for part_id in wanted
    }


def piece_names(rows: Rows, locale: str, piece_id: str) -> Mapping[NameKey, str]:
    """一首的資料夾與每一份譜現在該叫什麼，同 DriveNames.of；已經不在的是空的"""
    used = _grouped(rows, locale, file_format(rows), (piece_id,)).get(piece_id)
    return _names(used, book_of(rows, locale)) if used is not None else {}


def file_names_in(rows: Rows, locale: str, language: str) -> Dict[NameKey, str]:
    """聲部名稱改寫這種語言（介面語言的代碼）時，每一份譜的檔名；檔名格式不能用時是空的"""
    template, book = file_format(rows), book_of(rows, locale, language)
    names: Dict[NameKey, str] = {}
    for used in _grouped(rows, locale, template).values() if format_problem(template) is None else ():
        names.update(_file_names(used, book))
    return names


def movement_folder(row: Row) -> str:
    """一個樂章的子資料夾叫什麼：「Ⅳ 水鄉綠野」；編號與名稱都沒有時是它的編號"""
    return movement_title("", movement_numeral(row["movement_number"]), row["name"].strip()) or row["id"]


def _grouped(rows: Rows, locale: str, template: str, wanted: Optional[Collection[str]] = None) -> Dict[str, _PieceRows]:
    """每一首的名稱用到的；wanted 是哪幾首，省略時全部"""
    editions: Dict[str, List[Row]] = {}
    movements: Dict[str, List[Row]] = {}
    parts: Dict[str, List[Row]] = {}
    for found, sheet, column in (
        (editions, SHEET_EDITIONS, "piece_id"), (movements, SHEET_MOVEMENTS, "piece_id"), (parts, SHEET_PARTS, "edition_id"),
    ):
        for row in rows[sheet].values():
            found.setdefault(row[column], []).append(row)
    pieces, wording = rows[SHEET_PIECES], book_of(rows, locale).wording
    is_named = format_problem(template) is None and not is_language_unread(rows)
    return {
        piece_id: _PieceRows(
            pieces[piece_id], rows[SHEET_COMPOSERS].get(pieces[piece_id]["composer_id"]), tuple(editions.get(piece_id, ())),
            tuple(movements.get(piece_id, ())),
            tuple(part for edition in editions.get(piece_id, ()) for part in parts.get(edition["id"], ())),
            template, locale, wording, is_named,
        ) for piece_id in (pieces if wanted is None else wanted) if piece_id in pieces
    }


def _names(used: _PieceRows, book: InstrumentBook) -> Mapping[NameKey, str]:
    """一首的資料夾與每一份譜的名稱"""
    composers = [as_model(used.composer, Composer)] if used.composer else []
    names = {piece_key(used.piece["id"]): piece_folder_name(as_model(used.piece, Piece), composers, used.locale)}
    if len(used.editions) > 1:
        names.update((edition_key(row["id"]), edition_folder_name(as_model(row, Edition), used.locale)) for row in used.editions)
    names.update(
        (movement_key(edition["id"], row["id"]), movement_folder(row)) for edition in used.editions for row in used.movements
    )
    return {**names, **_file_names(used, book)} if used.is_named else names


def _file_names(used: _PieceRows, book: InstrumentBook) -> Dict[NameKey, str]:
    """一首每一份譜的檔名"""
    title = used.piece["title"].strip()
    composer = composer_label(as_model(used.composer, Composer)) if used.composer else ""
    movements = {row["id"]: row for row in used.movements}
    places: Dict[Tuple[str, str], List[Row]] = {}
    for part in used.parts:
        places.setdefault((part["edition_id"], part["movement_id"]), []).append(part)
    names, voices = {}, _written_voices(used.parts, book)
    for (_edition_id, movement_id), rows in places.items():
        named = [part.id for _row, part in named_parts([(0, as_model(row, Part)) for row in rows])]
        numbers = {part_id: number_text(place, len(named)) for place, part_id in enumerate(named, start=1)}
        movement = movements.get(movement_id)
        numeral = movement_numeral(movement["movement_number"]) if movement else ""
        called = title_in_file(title, numeral, movement["name"].strip()) if movement else title
        combined = [part for part in rows if is_true(part["is_combined"])]
        labels = dict(zip((part["id"] for part in combined), combined_labels(called, [part["notes"] for part in combined])))
        for part in rows:
            names[file_key(part["id"])] = name_file(used.template, FileNaming(
                SCORE_NUMBER if is_true(part["is_score"]) else numbers.get(part["id"], ""), called, numeral,
                _voice(part, voices[part["id"]], book.language, labels.get(part["id"], "")), composer,
            ))
    return names


def _written_voices(parts: Iterable[Row], book: InstrumentBook) -> Dict[str, str]:
    """一首的每一份譜（編號）是哪個聲部、怎麼寫"""
    editions: Dict[str, List[Row]] = {}
    for part in parts:
        editions.setdefault(part["edition_id"], []).append(part)
    written = {}
    for rows in editions.values():
        write = book.writer([row["instrument_name"] for row in rows])
        written.update((row["id"], write(row["instrument_name"])) for row in rows)
    return written


def _voice(part: Row, name: str, language: str, label: str = "") -> str:
    """檔名上的聲部；總譜寫「總譜」，還沒切的合併譜寫「合併譜」，好幾份時接著 label 分開，跟聲部名稱寫同一種語言"""
    if is_true(part["is_combined"]):
        return f"{t_in(language, 'library.combined')} {label}".strip()
    return t_in(language, "library.score") if is_true(part["is_score"]) else name


def _lone_name(part: Row, voice: str, template: str, language: str) -> str:
    """曲目不在了的一份譜叫什麼"""
    number = SCORE_NUMBER if is_true(part["is_score"]) else ""
    return name_file(template, FileNaming(number, voice=_voice(part, voice, language)))


def given_folder_names(state: CatalogState) -> Set[str]:
    """泠靈替曲目資料夾與樂章的子資料夾取的名稱，連同刪掉、30 天內還記著的那幾首；人自己取名的不在裡面"""
    gone = [
        (change.sheet, change.before) for each in state.thrown for change in each.step.changes
        if change.before is not None and change.after is None
    ]
    rows = [(sheet, row) for sheet in (SHEET_PIECES, SHEET_MOVEMENTS) for row in state.rows[sheet].values()] + gone
    composers = [as_model(row, Composer) for row in state.rows[SHEET_COMPOSERS].values()]
    return {movement_folder(row) for sheet, row in rows if sheet == SHEET_MOVEMENTS} | {
        piece_folder_name(as_model(row, Piece), composers, state.locale) for sheet, row in rows if sheet == SHEET_PIECES
    }
