# -*- coding: utf-8 -*-
"""
譜庫的檢視：某一刻的內容，畫面照它畫

交出來的都不會變；譜庫改了之後，譜庫核心交出另一份。一首缺幾份的算法跟譜庫目錄的曲目總覽相同（core/catalog_pages.py 的
missing_text）：每個版本、每個樂章，沒有譜的聲部與總譜各算一份，還沒有樂器表的不算。

使用範例：
    view = CatalogView(state)
    [(entry.title, entry.missing) for entry in view.pieces]
    piece = view.piece(view.pieces[0].id)
    [voice.name for voice in piece.voices if voice.missing]
    view.piece(entry.id, entry.movements[1].id)    # 打開第二個樂章
"""
from collections import Counter
from dataclasses import dataclass, replace
from enum import Enum
from functools import cached_property
from typing import Dict, List, Mapping, NamedTuple, Optional, Sequence, Tuple

from core.catalog_constants import (
    SHEET_COMPOSERS, SHEET_DURATIONS, SHEET_EDITIONS, SHEET_MOVEMENTS, SHEET_PARTS, SHEET_PIECES,
)
from core.catalog_cuts import combined_labels
from core.catalog_display import composer_name
from core.catalog_drive_names import drive_names, file_names_in
from core.catalog_durations import PieceDurations
from core.catalog_import import is_taken
from core.catalog_models import Composer, Duration, Edition, Movement, Part, Piece, is_true, sort_order_key
from core.catalog_namesakes import Alike, Choice, Question, Titles, Wanted, alike_pieces, in_rows, question
from core.catalog_register import active_edition
from core.catalog_rows import Row, Rows, as_model, models_of
from core.catalog_state import CatalogState
from core.catalog_voices import EditionVoices, PlaceParts, has_file, part_headcount
from core.club_settings import LANGUAGES, file_format
from core.concert_view import ConcertsView
from core.constants import LOCALE_ZH_TW, SCORE_NUMBER
from core.drive_name_keys import file_key
from core.file_name_format import FileNaming, format_in
from core.instrument_book import VoiceWords, book_of
from core.instrument_groups import InstrumentGroup, instrument_groups
from core.loan_view import LoansView
from core.locale import t_in
from core.models import Headcount
from core.movement_names import movement_numeral, movement_title
from core.naming import number_text
from core.piece_info import InfoField, PieceInfo, minutes_text, suggested_genres, title_in_file
from core.preset_sheets import PRESET_SHEETS
from core.score_order import listed_instruments, section_names
from core.voice_names import duplicate_rows, voice_key
from core.voice_suggestions import ranked_by_usage


class SheetPlace(NamedTuple):
    """一處的樂器表在哪裡

    Attributes:
        piece_id: 曲目的編號
        movement_id: 哪個樂章；整首的為空字串
        edition_id: 哪個版本；一個版本都沒有的曲目是空字串
    """
    piece_id: str
    movement_id: str = ""
    edition_id: str = ""


@dataclass(frozen=True)
class MovementEntry:
    """一個樂章

    Attributes:
        id: 樂章的編號（樂章工作表的）
        number: 第幾樂章，寫成「Ⅳ」；沒寫時為空字串
        name: 樂章名稱；沒寫時為空字串
        missing: 這個樂章缺幾份譜：全部版本加起來
    """
    id: str
    number: str
    name: str
    missing: int = 0


class Lendable(Enum):
    """一首能不能外借：看它的每個版本"""
    ALL = "all"      # 沒有標不可外借的
    SOME = "some"    # 有版本不可外借
    NONE = "none"    # 都不可外借


@dataclass(frozen=True)
class PlaceEntry:
    """一首的一處：一個樂章（沒有分樂章時是整首）在一個版本裡的樂器表

    Attributes:
        place: 在哪裡
        movement: 哪個樂章；整首的為 None
        edition: 那個版本叫什麼：版本名稱，沒有就出版社；都沒有時是空字串
        voices: 樂器表有幾個聲部；還沒有樂器表時是 0
    """
    place: SheetPlace
    movement: Optional[MovementEntry]
    edition: str
    voices: int


@dataclass(frozen=True)
class PieceEntry:
    """曲目清單的一首

    Attributes:
        id: 曲目的編號
        title: 曲名
        composer: 作曲家；沒填時為空字串
        missing: 缺幾份譜：全部版本、全部樂章加起來
        composer_full: 作曲家的全名；composer 寫的是簡稱時，找得到全名才對得上
        movements: 樂章，依順序；沒有分樂章時是空的
        form: 體裁（組曲、套曲）；沒填時為空字串
        lendable: 能不能外借
        places: 每個樂章、每個版本各一處，樂章依順序；整首也有自己的樂器表時在最前面
    """
    id: str
    title: str
    composer: str
    missing: int
    composer_full: str = ""
    movements: Tuple[MovementEntry, ...] = ()
    form: str = ""
    lendable: Lendable = Lendable.ALL
    places: Tuple[PlaceEntry, ...] = ()


@dataclass(frozen=True)
class VoiceEntry:
    """樂器表的一列

    Attributes:
        part_id: 分譜的編號；還沒有總譜那一列時為空字串
        number: 序號，從 1 起算；總譜與合併譜是 0
        name: 聲部名稱；總譜是空字串，合併譜有好幾份時是分得出哪一份的字，只有一份時是空字串
        section: 聲部組；認不得的樂器（未設定）與總譜是空字串
        md5: 譜的內容，以 CatalogCore.score_path 找到這台電腦上的檔
        missing: 缺譜
        headcount: 樂譜要求幾個人
        repeated: 跟另一列重名
        is_combined: 是還沒切的合併譜
        has_score: 有譜；還沒有樂器表的曲目沒有總譜時不算缺，也沒有譜
        instrument_id: 哪種樂器（樂器對照的編號）；總譜與合併譜是空字串
    """
    part_id: str
    number: int
    name: str
    section: str
    md5: str
    missing: bool
    headcount: Headcount = Headcount()
    repeated: bool = False
    is_combined: bool = False
    has_score: bool = True
    instrument_id: str = ""


@dataclass(frozen=True)
class EditionEntry:
    """一個版本

    Attributes:
        id: 版本的編號
        name: 叫什麼：版本名稱，沒有就出版社；都沒有時是空字串
        missing: 這個版本缺幾份譜：全部樂章加起來
        not_for_loan: 不可外借
    """
    id: str
    name: str
    missing: int = 0
    not_for_loan: bool = False


@dataclass(frozen=True)
class PieceView:
    """打開來看的一首，或它的一個樂章

    Attributes:
        id: 曲目的編號
        title: 曲名
        composer: 作曲家；沒填時為空字串
        score: 總譜那一列；沒有樂器表也沒有總譜時不算缺
        voices: 樂器表，依總譜的順序；重名的也在
        movement: 打開的是哪個樂章；整首時為 None
        sections: 這種樂團有哪幾個聲部組，依總譜的順序
        combined: 還沒切的合併譜
        edition_id: 打開的是哪個版本；一個版本都沒有時是空字串
        edition: 那個版本叫什麼；沒有名稱時是空字串
        editions: 有幾個版本
        all_editions: 每個版本，依試算表的先後
        places: 這個版本打得開的每一處：樂章依順序，缺幾份只算這個版本的；整首也有自己的樂器表時最前面多一個編號空白的
        not_for_loan: 打開的那個版本不可外借
    """
    id: str
    title: str
    composer: str
    score: VoiceEntry
    voices: Tuple[VoiceEntry, ...]
    movement: Optional[MovementEntry] = None
    sections: Tuple[str, ...] = ()
    combined: Tuple[VoiceEntry, ...] = ()
    edition_id: str = ""
    edition: str = ""
    editions: int = 1
    all_editions: Tuple[EditionEntry, ...] = ()
    places: Tuple[MovementEntry, ...] = ()
    not_for_loan: bool = False

    @property
    def full_title(self) -> str:
        """曲名；打開的是樂章時寫到那個樂章：「春天 Ⅳ 水鄉綠野」"""
        return movement_title(self.title, self.movement.number, self.movement.name) if self.movement else self.title

    @property
    def missing(self) -> int:
        """缺幾份譜"""
        return sum(row.missing for row in (self.score, *self.voices))

    @property
    def edition_entry(self) -> Optional[EditionEntry]:
        """打開的是哪個版本；只有一個版本，不必說是哪一個時為 None"""
        return next((each for each in self.all_editions if each.id == self.edition_id), None) if len(self.all_editions) > 1 else None

    @property
    def place(self) -> SheetPlace:
        """打開的是哪一處的樂器表"""
        return SheetPlace(self.id, self.movement.id if self.movement else "", self.edition_id)


class _PieceRows(NamedTuple):
    """清單的一首用到的每一列；跟上一份的一樣時，那一首就沿用上一份的"""
    piece: Row
    composer: Optional[Row]
    editions: Tuple[Row, ...]
    movements: Tuple[Row, ...]
    parts: Tuple[Row, ...]


class CatalogView:
    """某一刻的譜庫"""

    def __init__(self, state: CatalogState, before: Optional["CatalogView"] = None):
        """
        Args:
            state: 譜庫的內容
            before: 改之前的那一份；沒有改到的曲目沿用它的，不重算
        """
        self.locale = state.locale  # 譜庫目錄的欄位語言
        self.number = before.number + 1 if before is not None else 0  # 打開譜庫之後的第幾份
        self.book = book_of(state.rows, state.locale)  # 樂器對照
        self.file_format = file_format(state.rows)  # 檔名格式（core/file_name_format.py）；人在試算表上打的不一定能用
        rows = self._rows = state.rows
        grouped = {
            sheet: _grouped(rows[sheet], key) for sheet, key in
            ((SHEET_EDITIONS, "piece_id"), (SHEET_MOVEMENTS, "piece_id"), (SHEET_PARTS, "edition_id"))
        }
        self._composers = models_of(rows[SHEET_COMPOSERS].values(), Composer)
        self._found: Dict[str, _PieceRows] = {}
        entries: List[PieceEntry] = []
        for piece_id, piece in rows[SHEET_PIECES].items():
            editions = tuple(grouped[SHEET_EDITIONS].get(piece_id, ()))
            found = self._found[piece_id] = _PieceRows(
                piece, rows[SHEET_COMPOSERS].get(piece["composer_id"]), editions,
                tuple(grouped[SHEET_MOVEMENTS].get(piece_id, ())),
                tuple(part for edition in editions for part in grouped[SHEET_PARTS].get(edition["id"], ())),
            )
            is_same = before is not None and before._found.get(piece_id) == found
            entries.append(before._entries[piece_id] if is_same else self._entry(found))
        self.pieces: Tuple[PieceEntry, ...] = tuple(entries)
        self._entries = {piece.id: piece for piece in entries}

    @property
    def rows(self) -> Rows:
        """那一刻的每一列；寫出一格叫什麼、是什麼（core/catalog_words.py）時用"""
        return self._rows

    def piece(self, piece_id: str, movement_id: str = "", edition_id: str = "") -> Optional[PieceView]:
        """打開一首的一個版本；已經不在譜庫時為 None

        Args:
            piece_id: 曲目的編號
            movement_id: 打開哪個樂章；省略或已經沒有這個樂章時，整首有樂器表就是整首，否則是第一個有的樂章
            edition_id: 打開哪個版本；省略或已經沒有這個版本時是使用中的

        不在時換成別的是給畫面打開用的；要拿內容去做事的（匯出、這場的份數），先看樂章與版本還在不在（ProgramRow.gone）。
        """
        found = self._found.get(piece_id)
        if found is None:
            return None
        piece, voices = as_model(found.piece, Piece), _voices(found)
        editions = models_of(found.editions, Edition)
        edition = next((each for each in editions if each.id == edition_id), None) or active_edition(piece, editions) or Edition()
        places, movements = voices.places(edition.id), {each.id: each for each in self._entries[piece_id].movements}
        if movement_id in movements:
            places = [place for place in places if place.movement_id == movement_id]
        place = next(iter(places), PlaceParts(movement_id, None, (), None, ()))
        lacking = {each.movement_id: each.lacks_score + len(each.lacking) for each in voices.places(edition.id)}
        names = [self.book.full(part.instrument_name) for part in place.named]
        orchestra, repeated = self.book.orchestra_of(names), set(duplicate_rows(names))
        written = self.book.writer(part["instrument_name"] for part in found.parts if part["edition_id"] == edition.id)
        return PieceView(
            piece.id, piece.title.strip(), composer_name(piece, self._composers),
            _voice(place.score or Part(), 0, "", "", missing=place.lacks_score),
            tuple(
                replace(
                    replace(
                        _voice(
                            part, number, written(part.instrument_name), self.book.section_of(name, orchestra), missing=not has_file(part),
                        ),
                        instrument_id=self.book.instrument_of(name),
                    ),
                    repeated=number - 1 in repeated,
                ) for number, (part, name) in enumerate(zip(place.named, names), start=1)
            ),
            movements.get(place.movement_id), section_names(orchestra),
            tuple(
                replace(_voice(part, 0, label, "", missing=False), is_combined=True)
                for part, label in zip(place.combined, combined_labels(piece.title.strip(), [part.notes for part in place.combined]))
            ),
            edition.id, edition.edition_label.strip(), len(found.editions),
            tuple(EditionEntry(each.id, each.edition_label.strip() or each.publisher.strip(), sum(
                at.lacks_score + len(at.lacking) for at in voices.places(each.id)
            ), is_true(each.not_for_loan)) for each in editions), (
                *((MovementEntry("", "", "", lacking[""]),) if movements and "" in lacking else ()),
                *(replace(each, missing=lacking.get(each.id, 0)) for each in movements.values()),
            ), is_true(edition.not_for_loan),
        )

    def at(self, place: SheetPlace) -> Optional[PieceView]:
        """同 piece，只要這一處；樂章、版本已經不在時為 None，不打開別處"""
        piece = self.piece(*place)
        return piece if piece is not None and piece.place == place else None

    def info(self, piece_id: str, movement_id: str = "", edition_id: str = "") -> Optional[PieceInfo]:
        """一首的曲目資訊，打開的是哪個樂章、哪個版本同 piece；已經不在譜庫時為 None"""
        view, found = self.piece(piece_id, movement_id, edition_id), self._found.get(piece_id)
        if view is None or found is None:
            return None
        piece, movements = as_model(found.piece, Piece), models_of(found.movements, Movement)
        editions, movement = models_of(found.editions, Edition), view.movement
        edition = next((each for each in editions if each.id == view.edition_id), Edition())
        durations = PieceDurations(list(enumerate(self._durations.get(piece_id, ()))), [piece], editions, movements)
        seconds = durations.at(edition.id, movement.id) if movement else durations.whole(piece_id)
        summed = "" if movement else minutes_text(durations.summed(piece_id))
        first = next(iter(view.voices), None)
        return PieceInfo(
            piece_id, movement.id if movement else "", edition.id, {
                InfoField.TITLE: view.title, InfoField.FORM: piece.form.strip(),
                InfoField.NUMBER: movement.number if movement else "", InfoField.MOVEMENT: movement.name if movement else "",
                InfoField.COMPOSER: self._entries[piece_id].composer_full or view.composer, InfoField.ARRANGER: piece.arranger.strip(),
                InfoField.GENRE: piece.genre.strip(), InfoField.LEVEL: piece.difficulty_level.strip(),
                InfoField.NOTES: piece.notes.strip(),
                InfoField.DURATION: "" if summed == minutes_text(seconds) else minutes_text(seconds),
                InfoField.EDITION: edition.edition_label.strip(), InfoField.PUBLISHER: edition.publisher.strip(),
                InfoField.YEAR: edition.year.strip(),
            }, summed, tuple((each.id, each.number, each.name) for each in self._entries[piece_id].movements), self.file_format,
            first.name if first else t_in(self.locale, "library.score"),
            number_text(first.number, len(view.voices)) if first else SCORE_NUMBER, tuple(self._composers),
        )

    def home_of(self, part_id: str) -> Optional[Tuple[PieceView, VoiceEntry]]:
        """分譜的一列：打開它的那一首（哪個版本、哪個樂章），與樂器表上的那一列；已經不在時為 None"""
        part = self._rows[SHEET_PARTS].get(part_id, {})
        edition = self._rows[SHEET_EDITIONS].get(part.get("edition_id", ""), {})
        piece = self.piece(edition.get("piece_id", ""), part.get("movement_id", ""), part.get("edition_id", ""))
        rows = (piece.score, *piece.combined, *piece.voices) if piece is not None else ()
        return next(((piece, row) for row in rows if row.part_id == part_id), None)

    def file_names(self, part_ids: Sequence[str]) -> Dict[str, str]:
        """這幾份譜照譜庫的檔名格式叫什麼，跟 Drive 上的同一套（core/catalog_drive_names.py）：分譜的編號 → 檔名"""
        return drive_names(CatalogState(self.locale, self._rows), part_ids)

    def edition_of(self, part_id: str) -> str:
        """分譜的一列在哪個版本；已經不在時是空字串"""
        return self._rows[SHEET_PARTS].get(part_id, {}).get("edition_id", "")

    @cached_property
    def example_naming(self) -> FileNaming:
        """寫檔名的例子用的：第一首有樂器表的第一個聲部；譜庫還沒有時是一首大家都知道的"""
        for entry in self.pieces:
            piece = self.piece(entry.id)
            if piece.voices:
                number, name = (piece.movement.number, piece.movement.name) if piece.movement else ("", "")
                voice = piece.voices[0]
                return FileNaming(
                    number_text(voice.number, len(piece.voices)), title_in_file(piece.title, number, name), number, voice.name,
                    piece.composer,
                )
        return FileNaming("01", "望春風", "", self.book.writer(())("梆笛"), "鄧雨賢")

    @cached_property
    def instruments(self) -> Tuple[InstrumentGroup, ...]:
        """設定的「樂器」：一個聲部組一段，照總譜由上往下"""
        return instrument_groups(self._rows, self.locale)

    @cached_property
    def files_on_drive(self) -> int:
        """有幾份譜在 Google 雲端硬碟上"""
        return sum(bool(row["drive_file_id"]) for row in self._rows[SHEET_PARTS].values())

    @cached_property
    def files_in_another_language(self) -> int:
        """聲部名稱換成另一種語言時，Google 雲端硬碟上有幾份譜跟著改名：檔名已經是那樣的不算，檔名格式沒有聲部時是 0"""
        if "{聲部}" not in format_in(self.file_format, LOCALE_ZH_TW):
            return 0
        other = next(language for language in LANGUAGES if language != self.book.language)
        now, then = (VoiceWords(self._rows, self.locale, language) for language in (self.book.language, other))
        differing = [
            row for row in self._rows[SHEET_PARTS].values()
            if row["drive_file_id"] and (is_true(row["is_score"]) or is_true(row["is_combined"]) or now.of(row) != then.of(row))
        ]
        names = file_names_in(self._rows, self.locale, other) if differing else {}
        return sum(names.get(file_key(row["id"]), row["file_name"]) != row["file_name"] for row in differing)

    @cached_property
    def genres(self) -> Tuple[str, ...]:
        """曲種的選單：四個常用的，與譜庫用過的"""
        return tuple(suggested_genres(row["genre"] for row in self._rows[SHEET_PIECES].values()))

    @cached_property
    def _durations(self) -> Dict[str, List[Duration]]:
        """每一首的時長工作表的列"""
        piece_of = {row_id: row["piece_id"] for row_id, row in self._rows[SHEET_EDITIONS].items()}
        found: Dict[str, List[Duration]] = {}
        for row in self._rows[SHEET_DURATIONS].values():
            found.setdefault(row["piece_id"] or piece_of.get(row["edition_id"], ""), []).append(as_model(row, Duration))
        return found

    @cached_property
    def concerts(self) -> ConcertsView:
        """演出：每一場的曲目單與這場人數"""
        return ConcertsView(self._rows, self._composers, self.locale, self._seconds)

    def _seconds(self, piece_id: str, edition_id: str, movement_id: str) -> Optional[int]:
        """一首或一個樂章多長（秒）；整首沒有填時是各樂章加起來，沒填時為 None"""
        found = self._found[piece_id]
        durations = PieceDurations(
            list(enumerate(self._durations.get(piece_id, ()))), [as_model(found.piece, Piece)], models_of(found.editions, Edition),
            models_of(found.movements, Movement),
        )
        return durations.at(edition_id, movement_id) if movement_id else durations.whole(piece_id)

    @cached_property
    def loans(self) -> LoansView:
        """外借紀錄：每個版本借出過的，與借過的每一個名字"""
        return LoansView(self._rows)

    def suggested_voices(self, piece: PieceView) -> List[str]:
        """在這一首打聲部名稱時的建議：同 voice_names，這一首已經有的往後排"""
        here = {voice_key(voice.name) for voice in piece.voices}
        return sorted(self.voice_names, key=lambda name: voice_key(name) in here)

    @cached_property
    def voice_names(self) -> Tuple[str, ...]:
        """認得的聲部名稱，照譜庫選的語言寫：這個譜庫用過的，用得多的在前；再接上預設的樂器表與認得的樂器"""
        used = ranked_by_usage(
            self.book.full(part.instrument_name) for found in self._found.values() for places in _voices(found).all_places()
            for part in places.named
        )
        known = (*(voice for preset in PRESET_SHEETS for voice in preset.voices), *listed_instruments())
        return tuple(dict.fromkeys(map(self.book.writer(()), (*used, *known))))

    def question(self, wanted: Wanted, choice: Choice = Choice()) -> Question:
        """要匯入的這一首跟譜庫裡的同名時要問什麼、答了沒有（core/catalog_namesakes.py）"""
        return question(in_rows(self._rows), wanted, choice)

    @cached_property
    def titles(self) -> Titles:
        """每一首的曲名，一次看很多首時先問它有沒有同名的"""
        return Titles(in_rows(self._rows))

    def is_taken(self, wanted: Wanted) -> bool:
        """先建曲目時，譜庫已經有同名、分不出來的（core/catalog_import.py）"""
        return is_taken(in_rows(self._rows), wanted)

    def alike_pieces(self, wanted: Wanted) -> List[Alike]:
        """譜庫裡容易弄混、但不是同一首的，只拿來提示"""
        return alike_pieces(in_rows(self._rows), wanted)

    def _entry(self, found: _PieceRows) -> PieceEntry:
        """一首在清單上的樣子；缺幾份是全部版本加起來"""
        missing: Counter = Counter()  # 樂章的編號（整首為空字串）→ 缺幾份
        voices, listed = _voices(found), {}
        for edition in found.editions:
            for place in voices.places(edition["id"]):
                missing[place.movement_id] += place.lacks_score + len(place.lacking)
                listed[place.movement_id, edition["id"]] = len(place.named)
        piece, composer = as_model(found.piece, Piece), found.composer
        closed = [is_true(edition["not_for_loan"]) for edition in found.editions]
        movements = tuple(
            MovementEntry(each.id, movement_numeral(each.movement_number), each.name.strip(), missing[each.id])
            for each in sorted(models_of(found.movements, Movement), key=lambda movement: sort_order_key(movement.sort_order))
        )
        return PieceEntry(
            piece.id, piece.title.strip(), composer_name(piece, self._composers), missing.total(),
            composer["name"].strip() if composer else "", movements, piece.form.strip(),
            Lendable.ALL if not any(closed) else Lendable.NONE if all(closed) else Lendable.SOME,
            _places(piece.id, movements, models_of(found.editions, Edition), listed),
        )


def _places(
    piece_id: str, movements: Sequence[MovementEntry], editions: Sequence[Edition], listed: Mapping[Tuple[str, str], int],
) -> Tuple[PlaceEntry, ...]:
    """一首的每一處：一個樂章一個樂章，各自每個版本一處

    Args:
        piece_id: 哪一首
        movements: 樂章，依順序
        editions: 每個版本；還沒有時當成有一個，編號是空字串
        listed: 有分譜列的每一處（樂章、版本）→ 有幾個聲部
    """
    return tuple(
        PlaceEntry(
            SheetPlace(piece_id, movement.id if movement else "", edition.id), movement,
            edition.edition_label.strip() or edition.publisher.strip(), listed.get((movement.id if movement else "", edition.id), 0),
        )
        for movement in (None, *movements) for edition in editions or (Edition(),)
        if movement or not movements or ("", edition.id) in listed
    )


def _grouped(rows: Mapping[str, Row], key: str) -> Dict[str, List[Row]]:
    """依一欄分開，各自照原本的先後"""
    found: Dict[str, List[Row]] = {}
    for row in rows.values():
        found.setdefault(row[key], []).append(row)
    return found


def _voices(found: _PieceRows) -> EditionVoices:
    """一首每個版本的樂器表"""
    return EditionVoices(list(enumerate(models_of(found.parts, Part), start=1)), models_of(found.movements, Movement))


def _voice(part: Part, number: int, name: str, section: str, missing: bool) -> VoiceEntry:
    """分譜的一列換成樂器表的一列"""
    return VoiceEntry(
        part.id, number, name, section, part.md5.strip(), missing, part_headcount(part),
        has_score=has_file(part),
    )
