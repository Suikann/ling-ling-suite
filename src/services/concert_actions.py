# -*- coding: utf-8 -*-
"""
譜庫核心的演出：開一場、排曲目單、指揮與獨奏、這場人數；CatalogCore 的一部分，分開放才看得完

規則在 core/concerts.py，看的在 core/concert_view.py（CatalogView.concerts）。每一種都復原得回來，回到那一場的那一首。

使用範例：
    concert_id = core.add_concert(date="2027-07-17")
    core.set_concert(concert_id, name="夏季公演 臺北場", venue="中山堂")
    rows = core.add_to_program(concert_id, [(piece.id, "")])
    core.set_stage_headcount(rows[0], voice.part_id, Headcount(0))    # 這場不用
"""
from dataclasses import replace
from datetime import date
from typing import TYPE_CHECKING, Callable, Optional, Sequence, Tuple

from core.catalog_constants import CORE_SHEETS, SHEET_PERFORMANCES
from core.catalog_state import CatalogState
from core.catalog_steps import Area, Spot
from core.concerts import (
    Pick, add_concert, add_to_program, move_in_program, place_in_concerts, remove_concert, remove_from_program, set_concert,
    set_credits, set_stage_headcount,
)
from core.models import Headcount
from services.catalog_writer import CatalogBatch

if TYPE_CHECKING:
    from services.catalog_core import CatalogCore


def with_concerts(state: CatalogState, new_id: Callable[[], str]) -> CatalogState:
    """還沒有場次的演出紀錄併成場次之後的內容；都有場次時是原本那一份

    讀 Google 上的譜庫時會先併好（services/catalog_opening.py）；這裡是還連不上時，這台電腦上還沒有場次的那一份。
    """
    if all(row["concert_id"].strip() for row in state.rows[SHEET_PERFORMANCES].values()):
        return state
    batch = CatalogBatch(state.tables(), set(), state.locale, new_id)
    place_in_concerts(batch)
    return state.with_tables({sheet: batch.result(sheet) for sheet in CORE_SHEETS})


class ConcertActions:
    """譜庫核心的演出；丟得出 NotThere（已經不在）、CatalogReadOnly 與 OSError（寫不進這台電腦）"""

    @property
    def today(self: "CatalogCore") -> date:
        """今天"""
        return self._now().date()

    def add_concert(self: "CatalogCore", name: str = "", date: str = "", venue: str = "") -> str:
        """開一場演出，回傳場次的編號；名稱可以先空著，date 是「年-月-日」"""
        return self._change(lambda edits: add_concert(edits, name, date, venue), _concert)

    def set_concert(self: "CatalogCore", concert_id: str, **values: str) -> None:
        """改一場的名稱（name）、日期（date，「年-月-日」）或場地（venue）"""
        self._change(lambda edits: set_concert(edits, concert_id, **values), lambda _done: _concert(concert_id))

    def remove_concert(self: "CatalogCore", concert_id: str) -> None:
        """刪掉一場，30 天內拿得回來；譜還在華夏上時丟出 OnHuaXia"""
        self._change(lambda edits: remove_concert(edits, concert_id), lambda _done: _concert(concert_id))

    def add_to_program(self: "CatalogCore", concert_id: str, picks: Sequence[Pick]) -> Tuple[str, ...]:
        """把從譜庫挑的（曲目與樂章的編號，整首的樂章是空字串）加在曲目單最後，回傳新增的每一列"""
        return self._change(
            lambda edits: add_to_program(edits, concert_id, picks),
            lambda added: replace(_concert(concert_id), performance_id=next(iter(added), "")),
        )

    def move_in_program(self: "CatalogCore", performance_ids: Sequence[str], follows: str) -> None:
        """把一整項（它的每一列）或單一樂章移到 follows 那一列後面；最前面為空字串"""
        self._change(
            lambda edits: move_in_program(edits, performance_ids, follows), lambda _done: self._at_performance(performance_ids[0]),
        )

    def remove_from_program(self: "CatalogCore", performance_ids: Sequence[str]) -> None:
        """從這場拿掉幾列，譜庫的曲目不動；譜還在華夏上時丟出 OnHuaXia"""
        self._change(
            lambda edits: remove_from_program(edits, performance_ids), lambda _done: self._at_performance(performance_ids[0]),
        )

    def set_credits(self: "CatalogCore", performance_id: str, **values: str) -> None:
        """改指揮（conductor）或獨奏（soloist）；同一套連著演的樂章一起改"""
        self._change(lambda edits: set_credits(edits, performance_id, **values), lambda _done: self._at_performance(performance_id))

    def set_stage_headcount(
        self: "CatalogCore", performance_id: str, part_id: str, headcount: Optional[Headcount],
    ) -> None:
        """改一個聲部這場幾個人，不影響別場與譜庫：Headcount(0) 是不用，None 或跟樂譜一樣時回到沿用樂譜的"""
        self._change(
            lambda edits: set_stage_headcount(edits, performance_id, part_id, headcount),
            lambda _done: replace(self._at_performance(performance_id), part_id=part_id),
        )

    def _at_performance(self: "CatalogCore", performance_id: str) -> Spot:
        """曲目單的一列在哪裡；看改之前的內容，拿掉的也說得出來"""
        found = self._state.rows[SHEET_PERFORMANCES][performance_id]
        return Spot(
            Area.PERFORMANCES, found["piece_id"], found["movement_id"], concert_id=found["concert_id"], performance_id=performance_id,
        )


def _concert(concert_id: str) -> Spot:
    """一場在哪裡"""
    return Spot(Area.PERFORMANCES, concert_id=concert_id)
