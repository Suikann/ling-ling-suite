# -*- coding: utf-8 -*-
"""
發譜頁：一場的每一首跟上次發的差在哪裡、能不能發，資料夾與公演行程跟不跟得上

只看這台電腦上的譜庫與最近讀到的華夏（services/publish_there.py），不連網。

使用範例：
    maker = SheetMaker(core, COMPRESS_SIZE_LIMIT)
    sheet = maker.sheet(concert_id, there)
    [row.title for row in sheet.rows if row.is_due]
"""
from dataclasses import dataclass, replace
from datetime import date
from enum import Enum
from typing import TYPE_CHECKING, List, Optional, Sequence, Tuple

from core.catalog_scores import ScorePlace
from core.concert_view import ConcertView
from core.publish_contents import Change, Difference, LastPublished, PieceContents, difference
from services.huaxia_client import HuaXiaEvent
from services.publish_plan import CountQuestion, huaxia_folder_id, huaxia_piece_id, lost_there, plan_piece
from services.publish_there import ConcertThere, is_placed

if TYPE_CHECKING:
    from services.catalog_core import CatalogCore

# 公演行程最多列幾個
EVENTS_LISTED = 4


class Problem(Enum):
    """一首發不了的原因"""
    GONE_PIECE = "gone.piece"        # 曲目、樂章或版本已經從譜庫刪掉（core/concert_view.py 的 Gone）
    GONE_MOVEMENT = "gone.movement"
    GONE_EDITION = "gone.edition"
    EMPTY = "empty"          # 沒有樂器表，也沒有譜
    REPEATED = "repeated"    # 聲部重名
    NOT_HERE = "not_here"    # 有幾份譜還沒下載到這台電腦
    TOO_LARGE = "too_large"  # 有一份超過單檔上限
    DIVIDED = "divided"      # 有譜的聲部在華夏上是分部
    ARCHIVED = "archived"    # 在華夏上封存了，團員看不到


@dataclass(frozen=True)
class SheetRow:
    """發譜頁上的一首

    Attributes:
        performance_id: 演出紀錄的編號
        title: 曲名
        difference: 跟上次發的差在哪裡
        copies: 要發幾份，連同總譜
        lacking: 缺譜的聲部；總譜是空字串
        problem: 發不了的原因；發得了時為 None
        names: 原因說的是哪幾個聲部；總譜是空字串
        place: 太大的那一份在譜庫的哪裡
        questions: 人數跟華夏上的不同、要選的
        about_there: 曲名、作曲家與時長裡別人在華夏上改過、不動的（About 的哪幾欄）
        lost: 華夏上不見了的是哪幾份（lost_there 的登記位置）；名稱在 difference
    """
    performance_id: str
    title: str
    difference: Difference
    copies: int = 0
    lacking: Tuple[str, ...] = ()
    problem: Optional[Problem] = None
    names: Tuple[str, ...] = ()
    place: Optional[ScorePlace] = None
    questions: Tuple[CountQuestion, ...] = ()
    about_there: Tuple[str, ...] = ()
    lost: Tuple[str, ...] = ()

    @property
    def is_due(self) -> bool:
        """先勾的：發得了，而且沒發過或泠靈這邊有更動"""
        return self.problem is None and self.difference.is_ours


@dataclass(frozen=True)
class PublishSheet:
    """發譜頁

    Attributes:
        concert_id: 哪一場
        name: 演出名稱，就是華夏上資料夾的名稱
        rows: 每一首，照演出順序
        events: 可以掛的公演行程，離這場近的在前
        event_id: 先選好的；沒有同一天的為空字串
        is_known: 讀過華夏了：看得出行程、資料夾與人數
        is_placed: 資料夾的名稱與先後跟現在一樣；華夏上還一首都沒有時也是
    """
    concert_id: str
    name: str
    rows: Tuple[SheetRow, ...] = ()
    events: Tuple[HuaXiaEvent, ...] = ()
    event_id: str = ""
    is_known: bool = False
    is_placed: bool = True


class SheetMaker:
    """算出發譜頁"""

    def __init__(self, core: "CatalogCore", size_limit: int):
        """
        Args:
            core: 譜庫核心
            size_limit: 單檔上限（位元組）
        """
        self._core, self._size_limit = core, size_limit

    def sheet(self, concert_id: str, there: Optional[ConcertThere]) -> Optional[PublishSheet]:
        """一場的發譜頁；這一場已經不在時為 None。there 是最近讀到的華夏，還沒讀過時為 None"""
        concerts = self._core.view.concerts
        concert = concerts.concert(concert_id)
        if concert is None:
            return None
        rows = tuple(
            SheetRow(row.id, row.full_title, Difference(False), problem=Problem(f"gone.{row.gone.value}")) if row.gone else
            self.row(concerts.to_publish(row.id), there) for row in concert.rows
        )
        remembered, places = event_of(self._core, concert_id), places_of(self._core, concert)
        if there is not None:  # 別人在華夏上刪掉的沒有位置
            gone = {row_id for row_id, piece in there.pieces.items() if not piece.exists}
            places = ["" if row_id in gone else piece_id for row_id, piece_id in zip(concert.ids, places)]
        events = _nearest(there.events if there else (), concert.entry.day, remembered)
        same_day = next((event.id for event in events if _day(event) == concert.entry.day), "")
        return PublishSheet(
            concert_id, concert.entry.name, rows, events,
            remembered if any(event.id == remembered for event in events) else same_day, there is not None,
            there is None or not any(places) or is_placed(there.folder, concert.entry.name, places),
        )

    def row(self, contents: PieceContents, there: Optional[ConcertThere]) -> SheetRow:
        """一首跟上次發的差在哪、能不能發

        Args:
            contents: 現在要發的
            there: 剛讀到的華夏；還沒讀過時為 None，看不出人數有沒有不同
        """
        performance_id = contents.performance_id
        last, piece = last_published(self._core, performance_id), there.pieces.get(performance_id) if there else None
        if piece is not None and not piece.exists:
            last = None  # 別人在華夏上刪掉了：再發就是整首重來
        book = self._core.view.book
        write = book.writer([each.name for each in last.voices.values()]) if last else str
        row = SheetRow(
            performance_id, contents.title, difference(contents, last, lambda name: write(book.full(name))), len(contents.copies),
            tuple(contents.lacking),
        )
        if not contents.voices and not contents.copies:
            return replace(row, problem=Problem.EMPTY)
        if contents.repeated:
            return replace(row, problem=Problem.REPEATED, names=contents.repeated)
        copies = [(each.movement, "", each.md5) for each in contents.scores if each.md5] + [
            (each.full_name, each.part_id, each.md5) for each in contents.voices if each.md5
        ]
        missing = tuple(name for name, _part_id, md5 in copies if not self._core.size_of(md5))
        if missing:
            return replace(row, problem=Problem.NOT_HERE, names=missing)
        large = [(name, part_id) for name, part_id, md5 in copies if self._core.size_of(md5) > self._size_limit]
        if large:
            return replace(
                row, problem=Problem.TOO_LARGE, names=tuple(name for name, _part_id in large),
                place=self._place(performance_id, large[0][1]),
            )
        if piece is None or not piece.exists:
            return row
        if piece.is_archived:
            return replace(row, problem=Problem.ARCHIVED)
        last = last.matched(contents.voices, book.full) if last is not None else None
        plan = plan_piece(contents, "", piece, self._core.huaxia_parts(performance_id), last, {}, full=book.full)
        if plan.divided:
            return replace(row, problem=Problem.DIVIDED, names=plan.divided)
        lost = lost_there(contents, piece, last, plan) if last is not None else {}
        changes = {Change.LOST: tuple(dict.fromkeys(lost.values())), **row.difference.changes} if lost else row.difference.changes
        return replace(
            row, difference=replace(row.difference, changes=changes), questions=plan.questions, about_there=plan.about_there,
            lost=tuple(lost),
        )

    def _place(self, performance_id: str, part_id: str) -> ScorePlace:
        """一份譜在譜庫的哪裡；總譜的 part_id 是空字串"""
        stage = self._core.view.concerts.stage(performance_id)
        piece = self._core.view.piece(stage.row.piece_id, stage.row.movement_id, stage.row.edition_id)
        voice = next((each for each in piece.voices if each.part_id == part_id), piece.score)
        return ScorePlace(stage.row.piece_id, stage.row.movement_id, voice.part_id, stage.row.full_title, voice.name)


def piece_of(core: "CatalogCore", performance_id: str) -> str:
    """一首在這場的 HuaXia 曲目編號；還沒發過的是發的時候會用的"""
    return core.huaxia_piece(performance_id) or huaxia_piece_id(performance_id)


def folder_of(core: "CatalogCore", concert_id: str) -> str:
    """一場的資料夾編號；還沒有的是建的時候會用的"""
    return core.huaxia_place(concert_id, "huaxia_folder_id") or huaxia_folder_id(concert_id)


def event_of(core: "CatalogCore", concert_id: str) -> str:
    """一場掛過哪個公演行程；沒有時為空字串"""
    return core.huaxia_place(concert_id, "huaxia_event_ids").split(",")[0].strip()


def places_of(core: "CatalogCore", concert: ConcertView) -> List[str]:
    """每一首在華夏上的曲目，照演出順序；不在華夏上的是空字串"""
    return [core.huaxia_piece(row.id) for row in concert.rows]


def last_published(core: "CatalogCore", performance_id: str) -> Optional[LastPublished]:
    """上次發的；已經不在華夏上時為 None"""
    return core.view.concerts.last_published(performance_id) if core.huaxia_piece(performance_id) else None


def _nearest(events: Sequence[HuaXiaEvent], day: Optional[date], kept: str) -> Tuple[HuaXiaEvent, ...]:
    """離這場最近的幾個；掛過的一定在裡面。沒有日期時照開始時間"""
    order = sorted(events, key=lambda event: (event.id != kept, abs((_day(event) - day).days) if day else 0, event.starts_at))
    return tuple(sorted(order[:EVENTS_LISTED], key=lambda event: (abs((_day(event) - day).days) if day else 0, event.starts_at)))


def _day(event: HuaXiaEvent) -> date:
    """公演行程是哪一天，照這台電腦的時區"""
    return event.starts_at.astimezone().date()
