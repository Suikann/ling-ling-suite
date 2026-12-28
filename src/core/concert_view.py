# -*- coding: utf-8 -*-
"""
演出的檢視：有哪幾場、每一場的曲目單、一首在這場的聲部與人數、一首排進過哪幾場

CatalogView.concerts 交出來的；跟其他檢視一樣不會變，譜庫改了之後是另一份。一場的樣子到有人看才算，曲目清單不受它影響。

使用範例：
    view.concerts.entries[0].name                       # "夏季公演 臺北場"
    concert = view.concerts.concert(entry.id)
    [item.text for item in concert.items]               # ["《春天》組曲 Ⅰ、Ⅲ、Ⅳ", "《望春風》"]
    view.concerts.stage(concert.items[0].rows[0].id)    # 這首在這場的聲部與人數
    view.concerts.played(piece_id)                      # 這首排進過哪幾場
    view.concerts.to_publish(concert.rows[0].id)        # 這首在這場要發的是什麼
"""
from dataclasses import dataclass, replace
from datetime import date
from enum import Enum
from functools import cached_property
from typing import TYPE_CHECKING, Callable, Dict, FrozenSet, Iterable, List, Mapping, Optional, Sequence, Tuple

from core.catalog_constants import (
    SHEET_CONCERT_HEADCOUNTS, SHEET_CONCERTS, SHEET_EDITIONS, SHEET_MOVEMENTS, SHEET_PARTS, SHEET_PERFORMANCES, SHEET_PIECES,
)
from core.catalog_display import composer_name
from core.catalog_models import (
    Composer, Concert, ConcertHeadcount, Edition, Movement, Part, Performance, Piece, edition_played, is_true, sort_order_key,
)
from core.catalog_rows import Row, Rows, as_model, models_of
from core.catalog_voices import EditionVoices, has_file
from core.concerts import Pick
from core.constants import HuaXiaEnsemble, OrchestraType
from core.instrument_book import VoiceWords, book_of
from core.models import Headcount, duration_minutes
from core.movement_names import movement_numeral, movement_title
from core.performed import Gone, gone_of
from core.program import Played, conductor_of, item_text, items_of, program_text, soloist_of
from core.publish_contents import LastPublished, OutgoingScore, OutgoingVoice, PieceContents, PublishState, difference
from core.score_order import section_names
from core.stage_headcounts import StageVoice, chosen_headcounts, place_name, stage_places, stage_voices
from core.typed_date import day_of, has_passed
from core.voice_names import duplicate_rows

if TYPE_CHECKING:
    from core.catalog_view import PieceEntry

# 曲種裡有這兩個字的在華夏算絲竹，其他的算大團
_SIZHU = "絲竹"


@dataclass(frozen=True)
class ConcertEntry:
    """場次清單的一場

    Attributes:
        id: 場次的編號
        name: 演出名稱；還沒取名時為空字串
        date: 存著的日期；舊的演出紀錄可能不是「年-月-日」
        day: 是哪一天；沒有日期或看不懂時為 None
        venue: 場地
        keep: 這場不收回
        notes: 備註；原本的演出紀錄標了已取消的寫在這裡
    """
    id: str
    name: str
    date: str
    day: Optional[date]
    venue: str
    keep: bool = False
    notes: str = ""


class Gone(Enum):
    """曲目單的一列演的是什麼已經從譜庫刪掉；沒有譜與聲部可以給，也不拿別的樂章或版本頂上"""
    PIECE = "piece"
    MOVEMENT = "movement"
    EDITION = "edition"


@dataclass(frozen=True)
class ProgramRow(Played):
    """曲目單的一列：一首曲目，或它的一個樂章

    Attributes:
        id: 演出紀錄的編號
        is_on_huaxia: 華夏上有它的曲目，要先收回才能刪；發到一半、還不知道成不成的也算
        state: 發了沒有，發過之後又改了沒有
        gone: 曲目、這個樂章或這個版本已經從譜庫刪掉，名稱是刪的時候叫什麼；都在時為 None。版本刪掉的，edition_id 是使用中的那一個，
            只用來分項與打開畫面
    """
    id: str = ""
    is_on_huaxia: bool = False
    state: PublishState = PublishState.UNSENT
    gone: Optional[Gone] = None

    @property
    def is_gone(self) -> bool:
        """演的已經從譜庫刪掉，沒有譜與聲部可以給"""
        return self.gone is not None

    @property
    def is_sent(self) -> bool:
        """譜發出去了"""
        return self.state is not PublishState.UNSENT

    @property
    def full_title(self) -> str:
        """單獨指它時的寫法：「春天 Ⅳ 水鄉綠野」"""
        return movement_title(self.title, self.number, self.movement)

    @property
    def movement_text(self) -> str:
        """在一項裡面時的寫法：「Ⅳ 水鄉綠野」；整首為空字串"""
        return movement_title("", self.number, self.movement)


@dataclass(frozen=True)
class ProgramItem:
    """曲目單的一項：一首，或同一套連著演的幾個樂章"""
    number: int
    rows: Tuple[ProgramRow, ...]

    @property
    def ids(self) -> Tuple[str, ...]:
        """它的每一列（演出紀錄的編號）"""
        return tuple(row.id for row in self.rows)

    @property
    def text(self) -> str:
        """節目單上的寫法：「《春天》組曲 Ⅰ、Ⅲ、Ⅳ」"""
        return item_text(self.rows)

    @property
    def conductor(self) -> str:
        """指揮，一項一個"""
        return conductor_of(self.rows)

    @property
    def soloist(self) -> str:
        """獨奏，一項一個"""
        return soloist_of(self.rows)


@dataclass(frozen=True)
class ConcertView:
    """打開來看的一場

    Attributes:
        entry: 名稱、日期、場地
        items: 曲目單，一項一項
    """
    entry: ConcertEntry
    items: Tuple[ProgramItem, ...]

    @property
    def rows(self) -> Tuple[ProgramRow, ...]:
        """曲目單的每一列，依先後"""
        return tuple(row for item in self.items for row in item.rows)

    @property
    def ids(self) -> Tuple[str, ...]:
        """曲目單的每一列（演出紀錄的編號），依先後"""
        return tuple(row.id for row in self.rows)

    @property
    def is_on_huaxia(self) -> bool:
        """還有譜在華夏上，要先收回才能刪"""
        return any(row.is_on_huaxia for row in self.rows)

    @property
    def program_text(self) -> str:
        """給做海報的人的文字，一項一行"""
        return program_text([item.rows for item in self.items])

    def is_past(self, today: date) -> bool:
        """已經演過了"""
        return has_passed(self.entry.day, today)

    def picked(self, pieces: Iterable["PieceEntry"]) -> FrozenSet[Pick]:
        """已經排進這場的；整首演的，它的每個樂章也算

        Args:
            pieces: 譜庫的每一首（CatalogView.pieces）
        """
        rows = {Pick(each.piece_id, each.movement_id) for each in self.rows}
        return frozenset(rows | {Pick(piece.id, each.id) for piece in pieces if Pick(piece.id) in rows for each in piece.movements})

    def item_of(self, performance_id: str) -> Optional[ProgramItem]:
        """一列在哪一項；已經不在這場時為 None"""
        return next((item for item in self.items if performance_id in item.ids), None)


@dataclass(frozen=True)
class StageView:
    """一首（或一個樂章）在這場

    Attributes:
        concert_id: 哪一場
        row: 曲目單的那一列
        item: 它在哪一項
        voices: 聲部與人數；演的已經從譜庫刪掉時是空的
    """
    concert_id: str
    row: ProgramRow
    item: ProgramItem
    voices: Tuple[StageVoice, ...]


@dataclass(frozen=True)
class PlayedAt:
    """一首排進過的一場：哪一場，與它在曲目單的第一列（按了到那裡）"""
    concert: ConcertEntry
    performance_id: str


class ConcertsView:
    """某一刻的演出"""

    def __init__(self, rows: Rows, composers: Sequence[Composer], locale: str, seconds_of: Callable[[str, str, str], Optional[int]]):
        """
        Args:
            rows: 譜庫的內容
            composers: 作曲家
            locale: 譜庫目錄的欄位語言
            seconds_of: 時長（秒）：曲目、版本、樂章的編號（整首為空字串）→ 幾秒；沒填時為 None
        """
        self._rows, self._composers, self._seconds_of = rows, composers, seconds_of
        self._words, self._book = VoiceWords(rows, locale), book_of(rows, locale)
        found = [_entry(as_model(row, Concert)) for row in rows[SHEET_CONCERTS].values()]
        dated = sorted((entry for entry in found if entry.day), key=lambda entry: entry.day, reverse=True)
        # 新的在上；沒有日期的在最後
        self.entries: Tuple[ConcertEntry, ...] = (*dated, *(entry for entry in found if not entry.day))

    @cached_property
    def days(self) -> FrozenSet[date]:
        """有演出的日子"""
        return frozenset(entry.day for entry in self.entries if entry.day)

    def concert(self, concert_id: str) -> Optional[ConcertView]:
        """打開一場；已經不在時為 None"""
        entry = self._known.get(concert_id)
        if entry is None:
            return None
        if concert_id not in self._opened:
            program = [self._row(each) for each in self._programs.get(concert_id, ())]
            self._opened[concert_id] = ConcertView(
                entry, tuple(ProgramItem(number, rows) for number, rows in enumerate(items_of(program), start=1)),
            )
        return self._opened[concert_id]

    def stage(self, performance_id: str) -> Optional[StageView]:
        """一首在這場的聲部與人數；已經不在時為 None"""
        found = self._rows[SHEET_PERFORMANCES].get(performance_id)
        concert = self.concert(found["concert_id"]) if found else None
        item = concert.item_of(performance_id) if concert else None
        if item is None:
            return None
        row = next(row for row in item.rows if row.id == performance_id)
        return StageView(concert.entry.id, row, item, () if row.is_gone else self._voices(row))

    def to_publish(self, performance_id: str) -> Optional[PieceContents]:
        """一首在這場要發的是什麼；已經不在這場，或已經從譜庫刪掉時為 None"""
        stage = self.stage(performance_id)
        if stage is None or stage.row.is_gone:
            return None
        contents, row = self._outgoing(stage.row, stage.voices), stage.row
        orchestra = self._book.orchestra_of(voice.name for voice in stage.voices)
        sections = section_names(OrchestraType.CHINESE) if orchestra is OrchestraType.CHINESE else ()  # 華夏只收國樂團的
        seconds = self._seconds_of(row.piece_id, row.edition_id, row.movement_id)
        return replace(
            contents, composer=row.composer, minutes=duration_minutes(seconds),
            ensemble=HuaXiaEnsemble.SIZHU if _SIZHU in self._rows[SHEET_PIECES][row.piece_id]["genre"] else HuaXiaEnsemble.TUTTI,
            voices=tuple(
                replace(voice, section=section if (section := self._book.section_of(voice.name, orchestra)) in sections else "")
                for voice in contents.voices
            ),
        )

    def last_published(self, performance_id: str) -> Optional[LastPublished]:
        """一首在這場上次發的；還沒發過時為 None"""
        return LastPublished.from_cell(self._rows[SHEET_PERFORMANCES].get(performance_id, {}).get("published", ""))

    def played(self, piece_id: str) -> Tuple[PlayedAt, ...]:
        """一首排進過哪幾場，新的在前；一場一筆"""
        places = {
            entry.id: next((each.id for each in self._programs.get(entry.id, ()) if each.piece_id == piece_id), "")
            for entry in self.entries
        }
        return tuple(PlayedAt(entry, places[entry.id]) for entry in self.entries if places[entry.id])

    @cached_property
    def _known(self) -> Dict[str, ConcertEntry]:
        """場次的編號 → 那一場"""
        return {entry.id: entry for entry in self.entries}

    @cached_property
    def _opened(self) -> Dict[str, ConcertView]:
        """看過的場次"""
        return {}

    @cached_property
    def _programs(self) -> Mapping[str, List[Performance]]:
        """場次的編號 → 曲目單的每一列，依先後"""
        found: Dict[str, List[Performance]] = {}
        for each in models_of(self._rows[SHEET_PERFORMANCES].values(), Performance):
            found.setdefault(each.concert_id, []).append(each)
        return {key: sorted(each, key=lambda row: sort_order_key(row.program_order)) for key, each in found.items()}

    def _row(self, performance: Performance) -> ProgramRow:
        """演出紀錄的一列在曲目單上的樣子"""
        piece_row = self._rows[SHEET_PIECES].get(performance.piece_id)
        piece = as_model(piece_row, Piece) if piece_row else Piece(title=performance.piece_title)
        movement_row = self._rows[SHEET_MOVEMENTS].get(performance.movement_id)
        movement = as_model(movement_row, Movement) if movement_row else Movement(name=performance.movement_title)
        edition = edition_played(performance.edition_id, piece, self._editions.get(piece.id, ())) if piece_row else None
        row = ProgramRow(
            performance.piece_id, edition.id if edition else performance.edition_id, performance.movement_id, piece.title.strip(),
            piece.form.strip(), composer_name(piece, self._composers), movement_numeral(movement.movement_number), movement.name.strip(),
            performance.conductor.strip(), performance.soloist.strip(), id=performance.id,
            is_on_huaxia=bool(performance.huaxia_piece_id.strip()), gone=self._gone(performance),
        )
        return replace(row, state=self._state_of(row, performance.published)) if row.is_on_huaxia and performance.published else row

    def _state_of(self, row: ProgramRow, published: str) -> PublishState:
        """發過的一首，之後又改了沒有；看不懂上次發的是什麼（人在試算表上改過）時當成改了"""
        if row.is_gone:
            return PublishState.SENT
        last = LastPublished.from_cell(published)
        is_same = last is not None and difference(self._outgoing(row, self._voices(row)), last).is_same
        return PublishState.SENT if is_same else PublishState.CHANGED

    def _outgoing(self, row: ProgramRow, voices: Sequence[StageVoice]) -> PieceContents:
        """要發的裡，比得出有沒有更動的：聲部與人數、每一份譜"""
        used, there = [voice for voice in voices if not voice.is_unused], self._edition_voices(row)
        places = stage_places(there, row.edition_id, row.movement_id) or [
            place for place in there.places(row.edition_id) if place.movement_id == row.movement_id and has_file(place.score)
        ]
        lists: Dict[str, List[str]] = {}
        for voice in used:
            lists.setdefault(voice.movement_id, []).append(voice.name)
        return PieceContents(
            row.id, row.full_title, edition_id=row.edition_id, voices=tuple(
                OutgoingVoice(voice.part_id, voice.name, voice.now, "", voice.md5, voice.movement) for voice in used
            ),
            scores=tuple(OutgoingScore(
                place.movement_id, (place.score.md5.strip() or place.score.drive_file_id.strip()) if place.score else "",
                place_name(place, places),
            ) for place in places),
            repeated=tuple(dict.fromkeys(names[index] for names in lists.values() for index in duplicate_rows(names))),
        )

    def _gone(self, performance: Performance) -> Optional[Gone]:
        """演的是什麼已經從譜庫刪掉；都在時為 None"""
        if performance.piece_id not in self._rows[SHEET_PIECES]:
            return Gone.PIECE
        if performance.movement_id and self._rows[SHEET_MOVEMENTS].get(performance.movement_id, {}).get("piece_id") != performance.piece_id:
            return Gone.MOVEMENT
        if performance.edition_id and all(each.id != performance.edition_id for each in self._editions.get(performance.piece_id, ())):
            return Gone.EDITION
        return None

    @cached_property
    def _editions(self) -> Mapping[str, List[Edition]]:
        """曲目的編號 → 它的版本"""
        found: Dict[str, List[Edition]] = {}
        for each in models_of(self._rows[SHEET_EDITIONS].values(), Edition):
            found.setdefault(each.piece_id, []).append(each)
        return found

    @cached_property
    def _chosen(self) -> Mapping[str, Mapping[str, Headcount]]:
        """每一場另外設的人數（chosen_headcounts）"""
        return chosen_headcounts(models_of(self._rows[SHEET_CONCERT_HEADCOUNTS].values(), ConcertHeadcount))

    def _voices(self, row: ProgramRow) -> Tuple[StageVoice, ...]:
        """一首在這場的聲部，名稱照譜庫選的語言寫"""
        if not row.edition_id:
            return ()
        return stage_voices(self._edition_voices(row), row.edition_id, row.movement_id, self._chosen.get(row.id, {}))

    def _edition_voices(self, row: ProgramRow) -> EditionVoices:
        """一首演的那個版本的樂器表，聲部名稱照譜庫選的語言寫"""
        movements = models_of((each for each in self._rows[SHEET_MOVEMENTS].values() if each["piece_id"] == row.piece_id), Movement)
        parts = [replace(as_model(each, Part), instrument_name=self._words.of(each)) for each in self._parts.get(row.edition_id, ())]
        return EditionVoices(list(enumerate(parts, start=1)), movements)

    @cached_property
    def _parts(self) -> Mapping[str, List[Row]]:
        """版本的編號 → 它的分譜列"""
        found: Dict[str, List[Row]] = {}
        for each in self._rows[SHEET_PARTS].values():
            found.setdefault(each["edition_id"], []).append(each)
        return found


def _entry(concert: Concert) -> ConcertEntry:
    """場次的一列在清單上的樣子"""
    return ConcertEntry(
        concert.id, concert.name.strip(), concert.date.strip(), day_of(concert.date), concert.venue.strip(), is_true(concert.keep),
        concert.notes.strip(),
    )
