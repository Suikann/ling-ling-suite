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
from dataclasses import dataclass, fields, replace
from functools import cached_property
from typing import Dict, Iterable, List, Mapping, NamedTuple, Optional, Tuple, Type, TypeVar

from core.catalog_constants import (
    SHEET_COMPOSERS, SHEET_EDITIONS, SHEET_HEADERS, SHEET_INSTRUMENTS, SHEET_MOVEMENTS, SHEET_PARTS, SHEET_PIECES, SHEET_SECTIONS,
)
from core.catalog_cuts import combined_labels
from core.catalog_display import composer_name
from core.catalog_import import namesake
from core.catalog_models import Composer, Edition, Movement, Part, Piece, sort_order_key
from core.catalog_register import active_edition
from core.catalog_rows import Row
from core.catalog_state import CatalogState
from core.catalog_voices import EditionVoices, PlaceParts, has_file, part_headcount
from core.club_settings import file_format
from core.models import Headcount
from core.movement_names import movement_numeral, movement_title
from core.preset_sheets import PRESET_SHEETS
from core.score_order import listed_instruments, orchestra_of, section_names
from core.shared_sections import SharedSections
from core.voice_names import duplicate_rows, voice_key
from core.voice_suggestions import ranked_by_usage

T = TypeVar("T")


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
    """
    id: str
    title: str
    composer: str
    missing: int
    composer_full: str = ""
    movements: Tuple[MovementEntry, ...] = ()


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

    @property
    def full_title(self) -> str:
        """曲名；打開的是樂章時寫到那個樂章：「春天 Ⅳ 水鄉綠野」"""
        return movement_title(self.title, self.movement.number, self.movement.name) if self.movement else self.title

    @property
    def missing(self) -> int:
        """缺幾份譜"""
        return sum(row.missing for row in (self.score, *self.voices))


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
        self.file_format = file_format(state.rows)  # 檔名格式（core/file_name_format.py）；人在試算表上打的不一定能用
        rows = self._rows = state.rows
        grouped = {
            sheet: _grouped(rows[sheet], key) for sheet, key in
            ((SHEET_EDITIONS, "piece_id"), (SHEET_MOVEMENTS, "piece_id"), (SHEET_PARTS, "edition_id"))
        }
        self._composers = _models(rows[SHEET_COMPOSERS].values(), Composer)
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

    def piece(self, piece_id: str, movement_id: str = "") -> Optional[PieceView]:
        """打開一首使用中的版本；已經不在譜庫時為 None

        Args:
            piece_id: 曲目的編號
            movement_id: 打開哪個樂章；省略或已經沒有這個樂章時，整首有樂器表就是整首，否則是第一個有的樂章
        """
        found = self._found.get(piece_id)
        if found is None:
            return None
        piece, voices = _model(found.piece, Piece), _voices(found)
        edition = active_edition(piece, _models(found.editions, Edition)) or Edition()
        places, movements = voices.places(edition.id), {each.id: each for each in self._entries[piece_id].movements}
        if movement_id in movements:
            places = [place for place in places if place.movement_id == movement_id]
        place = next(iter(places), PlaceParts(movement_id, None, (), None, ()))
        names = [part.instrument_name for part in place.named]
        orchestra, repeated = orchestra_of(names), set(duplicate_rows(names))
        return PieceView(
            piece.id, piece.title.strip(), composer_name(piece, self._composers),
            _voice(place.score or Part(), 0, "", missing=place.lacks_score),
            tuple(
                replace(
                    _voice(part, number, self._sections.section_of(part.instrument_name, orchestra), missing=not has_file(part)),
                    repeated=number - 1 in repeated,
                ) for number, part in enumerate(place.named, start=1)
            ),
            movements.get(place.movement_id), section_names(orchestra),
            tuple(
                replace(_voice(part, 0, "", missing=False), name=label, is_combined=True)
                for part, label in zip(place.combined, combined_labels(piece.title.strip(), [part.notes for part in place.combined]))
            ),
            edition.id, edition.edition_label.strip(), len(found.editions),
        )

    def suggested_voices(self, piece: PieceView) -> List[str]:
        """在這一首打聲部名稱時的建議：同 voice_names，這一首已經有的往後排"""
        here = {voice_key(voice.name) for voice in piece.voices}
        return sorted(self.voice_names, key=lambda name: voice_key(name) in here)

    @cached_property
    def voice_names(self) -> Tuple[str, ...]:
        """認得的聲部名稱：這個譜庫用過的，用得多的在前；再接上預設的樂器表與認得的樂器"""
        used = ranked_by_usage(
            part.instrument_name for found in self._found.values() for places in _voices(found).all_places()
            for part in places.named
        )
        known = (*(voice for preset in PRESET_SHEETS for voice in preset.voices), *listed_instruments())
        return tuple(dict.fromkeys((*used, *known)))

    def has(self, title: str, composer: str) -> bool:
        """譜庫已經有同名、可能就是這一首的（core/catalog_import.py 的 namesake）"""
        return namesake(title, composer, _models(self._rows[SHEET_PIECES].values(), Piece), self._composers) is not None

    @cached_property
    def _sections(self) -> SharedSections:
        """聲部組對照"""
        return SharedSections({
            sheet: [SHEET_HEADERS[sheet], *([row[key] for key in SHEET_HEADERS[sheet]] for row in self._rows[sheet].values())]
            for sheet in (SHEET_INSTRUMENTS, SHEET_SECTIONS)
        })

    def _entry(self, found: _PieceRows) -> PieceEntry:
        """一首在清單上的樣子；缺幾份是全部版本加起來"""
        missing: Counter = Counter()  # 樂章的編號（整首為空字串）→ 缺幾份
        voices = _voices(found)
        for edition in found.editions:
            for place in voices.places(edition["id"]):
                missing[place.movement_id] += place.lacks_score + len(place.lacking)
        piece, composer = _model(found.piece, Piece), found.composer
        movements = sorted(_models(found.movements, Movement), key=lambda movement: sort_order_key(movement.sort_order))
        return PieceEntry(
            piece.id, piece.title.strip(), composer_name(piece, self._composers), missing.total(),
            composer["name"].strip() if composer else "", tuple(
                MovementEntry(each.id, movement_numeral(each.movement_number), each.name.strip(), missing[each.id])
                for each in movements
            ),
        )


def _grouped(rows: Mapping[str, Row], key: str) -> Dict[str, List[Row]]:
    """依一欄分開，各自照原本的先後"""
    found: Dict[str, List[Row]] = {}
    for row in rows.values():
        found.setdefault(row[key], []).append(row)
    return found


def _model(row: Row, model_class: Type[T]) -> T:
    """一列換成資料模型（只取模型有的欄）"""
    return model_class(**{each.name: row[each.name] for each in fields(model_class) if each.name in row})


def _models(rows: Iterable[Row], model_class: Type[T]) -> List[T]:
    """每一列換成資料模型"""
    return [_model(row, model_class) for row in rows]


def _voices(found: _PieceRows) -> EditionVoices:
    """一首每個版本的樂器表"""
    return EditionVoices(list(enumerate(_models(found.parts, Part), start=1)), _models(found.movements, Movement))


def _voice(part: Part, number: int, section: str, missing: bool) -> VoiceEntry:
    """分譜的一列換成樂器表的一列"""
    return VoiceEntry(
        part.id, number, part.instrument_name.strip(), section, part.md5.strip(), missing, part_headcount(part),
        has_score=has_file(part),
    )
