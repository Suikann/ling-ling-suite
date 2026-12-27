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
from functools import cached_property
from typing import Dict, List, Optional, Sequence, Tuple

from core.catalog_cuts import combined_labels
from core.catalog_display import composer_name
from core.catalog_import import namesake
from core.catalog_models import Edition, Movement, Part, Piece, sort_order_key
from core.catalog_numbering import is_numbered
from core.catalog_pages import CatalogContent
from core.catalog_register import active_edition
from core.catalog_state import CatalogState
from core.catalog_voices import PlaceParts, has_file, part_headcount
from core.models import Headcount
from core.movement_names import movement_numeral, movement_title
from core.preset_sheets import PRESET_SHEETS
from core.score_order import listed_instruments, orchestra_of, section_names
from core.shared_sections import SharedSections
from core.voice_names import duplicate_rows, voice_key
from core.voice_suggestions import ranked_by_usage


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
    """
    id: str
    title: str
    composer: str
    score: VoiceEntry
    voices: Tuple[VoiceEntry, ...]
    movement: Optional[MovementEntry] = None
    sections: Tuple[str, ...] = ()
    combined: Tuple[VoiceEntry, ...] = ()

    @property
    def full_title(self) -> str:
        """曲名；打開的是樂章時寫到那個樂章：「春天 Ⅳ 水鄉綠野」"""
        return movement_title(self.title, self.movement.number, self.movement.name) if self.movement else self.title

    @property
    def missing(self) -> int:
        """缺幾份譜"""
        return sum(row.missing for row in (self.score, *self.voices))


class CatalogView:
    """某一刻的譜庫"""

    def __init__(self, state: CatalogState):
        """
        Args:
            state: 譜庫的內容
        """
        tables = state.tables()
        self._content, self._sections = CatalogContent(tables, state.locale), SharedSections(tables)
        self._composers = list(self._content.composers.values())
        self._pieces: Dict[str, Piece] = {piece.id: piece for piece in self._content.pieces}
        movements: Dict[str, List[Movement]] = {}
        for each in sorted(self._content.movements, key=lambda movement: sort_order_key(movement.sort_order)):
            if is_numbered(each.id):
                movements.setdefault(each.piece_id, []).append(each)
        self.pieces: Tuple[PieceEntry, ...] = tuple(
            self._entry(piece, movements.get(piece.id, ())) for piece in self._content.pieces
        )
        self._movements = {piece.id: {each.id: each for each in piece.movements} for piece in self.pieces}

    def piece(self, piece_id: str, movement_id: str = "") -> Optional[PieceView]:
        """打開一首使用中的版本；已經不在譜庫時為 None

        Args:
            piece_id: 曲目的編號
            movement_id: 打開哪個樂章；省略或已經沒有這個樂章時，整首有樂器表就是整首，否則是第一個有的樂章
        """
        piece = self._pieces.get(piece_id)
        if piece is None:
            return None
        editions = self._content.editions_of.get(piece_id, [])
        edition = active_edition(piece, editions) or Edition()
        places, movements = self._content.voices.places(edition.id), self._movements[piece_id]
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
        )

    def suggested_voices(self, piece: PieceView) -> List[str]:
        """在這一首打聲部名稱時的建議：同 voice_names，這一首已經有的往後排"""
        here = {voice_key(voice.name) for voice in piece.voices}
        return sorted(self.voice_names, key=lambda name: voice_key(name) in here)

    @cached_property
    def voice_names(self) -> Tuple[str, ...]:
        """認得的聲部名稱：這個譜庫用過的，用得多的在前；再接上預設的樂器表與認得的樂器"""
        used = ranked_by_usage(
            part.instrument_name for places in self._content.voices.all_places() for part in places.named
        )
        known = (*(voice for preset in PRESET_SHEETS for voice in preset.voices), *listed_instruments())
        return tuple(dict.fromkeys((*used, *known)))

    def has(self, title: str, composer: str) -> bool:
        """譜庫已經有同名、可能就是這一首的（core/catalog_import.py 的 namesake）"""
        return namesake(title, composer, self._content.pieces, self._composers) is not None

    def _entry(self, piece: Piece, movements: Sequence[Movement]) -> PieceEntry:
        """一首在清單上的樣子；缺幾份是全部版本加起來

        Args:
            piece: 曲目
            movements: 它的樂章，依順序
        """
        missing: Counter = Counter()  # 樂章的編號（整首為空字串）→ 缺幾份
        for edition in self._content.editions_of.get(piece.id, ()):
            for place in self._content.voices.places(edition.id):
                missing[place.movement_id] += place.lacks_score + len(place.lacking)
        composer = self._content.composers.get(piece.composer_id)
        return PieceEntry(
            piece.id, piece.title.strip(), composer_name(piece, self._composers), missing.total(),
            composer.name.strip() if composer else "", tuple(
                MovementEntry(each.id, movement_numeral(each.movement_number), each.name.strip(), missing[each.id])
                for each in movements
            ),
        )


def _voice(part: Part, number: int, section: str, missing: bool) -> VoiceEntry:
    """分譜的一列換成樂器表的一列"""
    return VoiceEntry(part.id, number, part.instrument_name.strip(), section, part.md5.strip(), missing, part_headcount(part))
