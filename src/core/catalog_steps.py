# -*- coding: utf-8 -*-
"""
復原與重做記的一步：改在哪裡，每一列改之前與改之後

一步由譜庫核心自己比出來（core/catalog_undo.py 的 step_between），操作不必寫反過來怎麼做。跟著譜庫一起存在
這台電腦（core/catalog_state.py 的 steps 與 undone），關掉再開還在。

使用範例：
    change = RowChange(SHEET_PARTS, "t2", {"instrument_name": "二胡"}, {"instrument_name": "高胡"})
    step = Step(Spot(piece_id="p1", part_id="t2"), (change,))
    unpacked_step(packed_step(step)) == step
"""
from dataclasses import asdict, dataclass, field, fields
from enum import Enum
from typing import Any, Dict, NamedTuple, Optional, Tuple

from core.catalog_conflicts import Conflict, NewerConflict, Place, packed_conflict, unpacked_conflict
from core.catalog_constants import CORE_SHEETS, SHEET_HEADERS
from core.catalog_rows import Row

# 留最近幾步
STEPS_KEPT = 200


class Area(str, Enum):
    """改在哪一頁；存的是值"""
    CATALOG = "catalog"
    INFO = "info"
    PERFORMANCES = "performances"
    SETTINGS = "settings"
    ELSEWHERE = "elsewhere"


@dataclass(frozen=True)
class Spot:
    """改在哪裡，復原時帶人回去；不知道、用不到的是空字串

    Attributes:
        area: 哪一頁
        piece_id: 哪一首
        movement_id: 哪個樂章
        part_id: 樂器表的哪一列
        edition_id: 哪個版本；只有一個版本時是空字串
        concert_id: 哪一場
        performance_id: 那一場曲目單的哪一列
        instrument_id: 設定的「樂器」的哪一種
        orchestra: 它在哪種樂團的那一段（OrchestraType 的值）；不是改聲部組時是空字串
    """
    area: Area = Area.CATALOG
    piece_id: str = ""
    movement_id: str = ""
    part_id: str = ""
    edition_id: str = ""
    concert_id: str = ""
    performance_id: str = ""
    instrument_id: str = ""
    orchestra: str = ""


class RowChange(NamedTuple):
    """一列改了什麼

    Attributes:
        sheet: 哪張工作表
        row_id: 哪一列
        before: 改之前：改到的那幾欄；原本沒有這一列時為 None，刪掉的是整列
        after: 改之後：同上；新增的是整列，刪掉的為 None。跟 before 一樣的沒有改，只是記下當時排在哪裡
        follows: 新增、刪掉與換了位置的列原本接在哪一列後面；在最前面時為空字串
        moved: 刪掉又放回來、放到別的地方去了：改回去時要放回 follows 後面
    """
    sheet: str
    row_id: str
    before: Optional[Row]
    after: Optional[Row]
    follows: str = ""
    moved: bool = False

    @property
    def is_whole(self) -> bool:
        """新增或刪掉的整列"""
        return self.before is None or self.after is None


class Answer(NamedTuple):
    """這一步選好的一處；復原時再問一次，除非那之後又改過了

    Attributes:
        conflict: 要人選的那一處
        mine: 同一處，記的是選之前這台電腦的那幾列
    """
    conflict: Conflict
    mine: Conflict


@dataclass(frozen=True)
class Step:
    """復原一次改回去的全部

    Attributes:
        spot: 改在哪裡
        changes: 改到的每一列
        mark: 一次做好幾件的，做完之前以它認出要併進哪一步；不存下來，其他的是空字串
        answers: 選好的那幾處（core/catalog_answers.py）；留著這台電腦的那種沒有改到列
        loose: 這一步的時候就指著一列不在的東西的列（刪掉的曲目排進過的演出）：復原與重做時照樣指著
        brought: 沒登入時整理的，這一步放進來的（CatalogState.brought）；復原時拿出去
    """
    spot: Spot
    changes: Tuple[RowChange, ...]
    mark: str = field(default="", compare=False)
    answers: Tuple[Answer, ...] = ()
    loose: Tuple[Place, ...] = ()
    brought: Tuple[Tuple[str, str], ...] = ()

    @property
    def is_empty(self) -> bool:
        """沒有改到東西，也沒有選、沒有放進來什麼"""
        return not self.answers and not self.brought and all(
            change.before == change.after and not change.moved for change in self.changes
        )


class NewerStep(Exception):
    """更新版的泠靈記的一步：有這一版不認得的頁、工作表或欄"""


def packed_step(step: Step) -> Dict[str, Any]:
    """換成可以存成 JSON 的樣子；整列的不寫空白的欄"""
    return {
        "spot": {key: value for key, value in asdict(step.spot).items() if value},
        "changes": [[
            change.sheet, change.row_id, *(
                side if side is None or not change.is_whole else {key: value for key, value in side.items() if value}
                for side in (change.before, change.after)
            ), change.follows, *((True,) if change.moved else ()),
        ] for change in step.changes],
        **({"answers": [[packed_conflict(each) for each in answer] for answer in step.answers]} if step.answers else {}),
        **({"loose": [list(place) for place in step.loose]} if step.loose else {}),
        **({"brought": step.brought} if step.brought else {}),
    }


def unpacked_step(data: Any) -> Step:
    """packed_step 的反方向；整列的補回空白的欄

    Raises:
        NewerStep: 更新版的泠靈記的
        ValueError: 內容壞了
    """
    try:
        spot, changes = data["spot"], tuple(_unpacked_change(RowChange(*change)) for change in data["changes"])
        area = spot.get("area", Area.CATALOG.value)
        if set(spot) - {each.name for each in fields(Spot)} or area not in {each.value for each in Area}:
            raise NewerStep(f"unknown spot: {spot}")
        if not all(isinstance(text, str) for text in spot.values()):
            raise ValueError("unreadable spot")
        answers = tuple(Answer(*(unpacked_conflict(each) for each in answer)) for answer in data.get("answers", ()))
        loose = tuple((sheet, row_id) for sheet, row_id in data.get("loose", ()))
        if not all(sheet in CORE_SHEETS and isinstance(row_id, str) for sheet, row_id in loose):
            raise ValueError("unreadable loose rows")
        brought = tuple((unit, into) for unit, into in data.get("brought", ()))
        if not all(isinstance(text, str) for each in brought for text in each):
            raise ValueError("unreadable brought")
        return Step(Spot(**{**spot, "area": Area(area)}), changes, answers=answers, loose=loose, brought=brought)
    except NewerConflict as error:
        raise NewerStep(str(error)) from error
    except (KeyError, TypeError, AttributeError) as error:
        raise ValueError(f"unreadable step: {error}") from error


def _unpacked_change(change: RowChange) -> RowChange:
    """核對一列的形狀，整列的補回空白的欄"""
    sides = [side for side in (change.before, change.after) if side is not None]
    texts = [change.sheet, change.row_id, change.follows, *(text for side in sides for text in (*side.keys(), *side.values()))]
    if not all(isinstance(text, str) for text in texts) or not isinstance(change.moved, bool):
        raise ValueError("unreadable change")
    if change.sheet not in CORE_SHEETS or any(set(side) - set(SHEET_HEADERS[change.sheet]) for side in sides):
        raise NewerStep(f"unknown column in {change.sheet}")
    if not change.is_whole:
        return change
    blank = dict.fromkeys(SHEET_HEADERS[change.sheet], "")
    return change._replace(**{
        name: {**blank, **side} for name, side in (("before", change.before), ("after", change.after)) if side is not None
    })
