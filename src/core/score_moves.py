# -*- coding: utf-8 -*-
"""
把一首的譜移到別首、抄別首的樂器表：每一份會怎樣，與怎麼改

移過去的譜找那首同一個聲部的位置（照樂器對照認，寫法不同的也是同一個：CELLO 與大提琴）：那首缺的補上，有的換掉，沒有這個聲部的多一個，連人數
一起帶。還沒切的合併譜放進那首，不換掉什麼。原本的聲部留著，變成缺譜。

登記的 Drive 檔：補上的、多的與合併譜，檔跟著譜走，連結不變；換掉的只換內容，那首的檔與連結不變，原本這首的檔不再有人登記。

每一份會怎樣（planned_moves）是人按下去之前看到的；動手的時候再算一次，跟看到的不一樣就不做（services/score_actions.py）。

使用範例：
    plan = planned_moves(view.at(here), view.at(there), ["t3", "t4"], view.book)
    plan.replaced                                    # 會換掉那首的幾份
    move_scores(edits, plan, there)
"""
from collections import Counter
from dataclasses import dataclass
from enum import Enum
from typing import Collection, Dict, List, NamedTuple, Optional, Tuple

from core.catalog_constants import CATALOG_TRUE, REGISTER, SHEET_PARTS
from core.catalog_edits import SheetEdits
from core.catalog_models import Part
from core.catalog_register import add_score
from core.catalog_view import PieceView, SheetPlace, VoiceEntry
from core.catalog_voices import headcount_cells, named_parts, part_headcount
from core.instrument_book import InstrumentBook
from core.models import Headcount
from core.voice_edits import brought_name, edition_to_edit, part_rows, parts_where, place_voice
from core.voice_names import VoiceKey, voice_key


class Fate(Enum):
    """一份譜移過去之後"""
    REPLACES = "replaces"  # 換掉那首現在的
    FILLS = "fills"        # 補上那首缺的
    ADDS = "adds"          # 那首多這個聲部
    JOINS = "joins"        # 還沒切的合併譜，放進那首


class MovedScore(NamedTuple):
    """要移的一份

    Attributes:
        part_id: 現在在哪一列（分譜的編號）
        name: 聲部名稱；總譜是空字串
        md5: 內容
        fate: 移過去之後會怎樣
        target_id: 放到那首的哪一列；那首還沒有那一列時是空字串
        old: 換掉的內容；沒有換掉什麼時是空字串
    """
    part_id: str
    name: str
    md5: str
    fate: Fate
    target_id: str = ""
    old: str = ""


class PlaceName(NamedTuple):
    """一處在畫面上叫什麼

    Attributes:
        title: 曲名，連同樂章
        edition: 哪個版本；只有一個版本時為 None，沒有名稱的版本是空字串
    """
    title: str
    edition: Optional[str]


def name_of(piece: PieceView) -> PlaceName:
    """打開的這一處叫什麼"""
    edition = piece.edition_entry
    return PlaceName(piece.full_title, edition.name if edition is not None else None)


@dataclass(frozen=True)
class MovePlan:
    """人按下去之前看到的：移到哪一首，每一份會怎樣

    Attributes:
        source: 移走的那首叫什麼（PlaceName）
        target: 移去的那首叫什麼
        moves: 每一份，依原本樂器表的順序
    """
    source: PlaceName
    target: PlaceName
    moves: Tuple[MovedScore, ...]

    @property
    def replaced(self) -> int:
        """會換掉那首的幾份"""
        return sum(move.fate is Fate.REPLACES for move in self.moves)


@dataclass(frozen=True)
class CopiedSheet:
    """人按下去之前看到的：抄哪一首的樂器表

    Attributes:
        source: 抄的那首叫什麼
        voices: 每個聲部與人數，依順序
    """
    source: PlaceName
    voices: Tuple[Tuple[str, Headcount], ...]


def copied_sheet(piece: PieceView) -> CopiedSheet:
    """抄這一處的樂器表會放上什麼；譜不在裡面"""
    return CopiedSheet(name_of(piece), tuple((voice.name, voice.headcount) for voice in piece.voices))


def movable(piece: PieceView) -> List[VoiceEntry]:
    """可以移走的每一份：總譜、還沒切的合併譜、有譜的聲部"""
    return [row for row in (piece.score, *piece.combined, *piece.voices) if row.has_score]


def planned_moves(here: PieceView, there: PieceView, part_ids: Collection[str], book: InstrumentBook) -> MovePlan:
    """移這幾份過去，每一份會怎樣；已經不在、沒有譜了的不在裡面

    兩個聲部同名時第一個對第一個、第二個對第二個，那首不夠的就多一個聲部，不會兩份擠在同一個。

    Args:
        here: 移走的那一處
        there: 移去的那一處
        part_ids: 移哪幾份（分譜的編號）
        book: 樂器對照，認哪個聲部是同一個
    """
    def voice_of(row: VoiceEntry) -> VoiceKey:
        """兩首之間認同一個聲部用的"""
        return voice_key(book.full(row.name))
    places: Dict[VoiceKey, List[VoiceEntry]] = {}
    for row in there.voices:
        places.setdefault(voice_of(row), []).append(row)
    used: Counter = Counter()

    def target_of(row: VoiceEntry) -> MovedScore:
        """這一份會怎樣"""
        if row.is_combined:
            return MovedScore(row.part_id, row.name, row.md5, Fate.JOINS)
        if not row.number:
            target = there.score if there.score.part_id else None
        else:
            voice = voice_of(row)
            target = next(iter(places.get(voice, ())[used[voice]:]), None)
            used[voice] += 1
        if target is None:
            return MovedScore(row.part_id, row.name, row.md5, Fate.ADDS if row.number else Fate.FILLS)
        fate = Fate.REPLACES if target.has_score else Fate.FILLS
        return MovedScore(row.part_id, row.name, row.md5, fate, target.part_id, target.md5)
    return MovePlan(name_of(here), name_of(there), tuple(target_of(row) for row in movable(here) if row.part_id in part_ids))


def move_scores(edits: SheetEdits, plan: MovePlan, target: SheetPlace) -> Dict[str, str]:
    """照看到的移過去

    Args:
        edits: 這次改動
        plan: 每一份會怎樣，剛以現在的內容算的
        target: 移到哪一處；還沒有版本時一起新增

    Returns:
        原本的哪一列 → 到了那首的哪一列（分譜的編號）

    Raises:
        NotThere: 哪一首、哪個聲部已經不在
    """
    edition_id = edition_to_edit(edits, target.piece_id, target.movement_id, target.edition_id)
    where = {"edition_id": edition_id, "movement_id": target.movement_id}
    has_list = bool(named_parts(parts_where(edits, **where)))
    rows = part_rows(edits, [part_id for move in plan.moves for part_id in (move.part_id, move.target_id) if part_id])
    moved: Dict[str, str] = {}
    for number, move in enumerate(plan.moves, start=1):
        row, part = rows[move.part_id]
        files = {column: getattr(part, column) for column in REGISTER}
        if move.fate is Fate.JOINS:
            moved[part.id] = edits.add(SHEET_PARTS, {**where, "is_combined": CATALOG_TRUE, "notes": part.notes, **files})
            edits.delete(SHEET_PARTS, row)
            continue
        if move.target_id:
            _put(edits, rows[move.target_id][0], files, move.fate)
            moved[part.id] = move.target_id
        elif not move.name:
            moved[part.id] = add_score(edits, edition_id, target.movement_id, **files)
        else:
            moved[part.id] = _add_voice(edits, where, part, "" if has_list else str(number), files)
        for column in REGISTER:
            edits.set(SHEET_PARTS, row, column, "")
    return moved


def _put(edits: SheetEdits, row: int, files: Dict[str, str], fate: Fate) -> None:
    """放到那首本來就有的一列：換掉的只換內容，登記的檔不動；不知道內容是什麼的（舊版泠靈登記的）只能連同登記的檔"""
    is_same_file = fate is Fate.REPLACES and files["md5"]
    for column, value in ({"md5": files["md5"]} if is_same_file else files).items():
        edits.set(SHEET_PARTS, row, column, value)


def _add_voice(edits: SheetEdits, where: Dict[str, str], part: Part, number: str, files: Dict[str, str]) -> str:
    """那首多一個聲部，連人數；接在同一個聲部組的最後，那首還沒有樂器表時照原本的順序

    Args:
        edits: 這次改動
        where: 哪個版本、哪個樂章
        part: 原本的那一列
        number: 排在第幾個；那首已經有樂器表時是空字串
        files: 登記的檔
    """
    part_id = edits.add(SHEET_PARTS, {
        **where, "instrument_name": brought_name(edits, part, where["edition_id"]), "sort_order": number,
        **headcount_cells(part_headcount(part)), **files,
    })
    if not number:
        edits.show_changes()
        place_voice(edits, where["edition_id"], where["movement_id"], part_id)
    return part_id
