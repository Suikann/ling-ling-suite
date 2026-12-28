# -*- coding: utf-8 -*-
"""
收進之後要讓人看到的（TakeInReport）：收進的修改、新增的列、看不懂與沒有地方收的值、放回的列、判斷不了的改動，
與整頁不收的頁

每一種都只寫頁、哪一筆與欄（core/catalog_decisions.py 的 PageSpot），不管是哪一頁；提示列與「查看」（ui/take_in_bar.py）照它寫。
由收進（core/catalog_take_in.py）填，譜庫服務把資料夾有沒有建好、改名補上之後通知畫面。

使用範例：
    from core.catalog_take_in_report import TakeInReport
    if report.taken or report.added: ...
    shown = shown.followed_by(report)      # 還沒關掉又收進的，接在一起
"""
import os
import traceback
from dataclasses import dataclass, fields, replace
from enum import Enum
from typing import Tuple

from core.catalog_decisions import PageSpot, UndecidedChange
from core.catalog_errors import exception_message
from core.locale import Phrase


class TakenNote(Enum):
    """收進一處修改或一列時連帶做的事"""
    FOLDER_RENAMED = "folder_renamed"    # Drive 資料夾一起改名
    COMPOSER_ADDED = "composer_added"    # 新增作曲家
    FOLDER_LINKED = "folder_linked"      # 沿用貼上的資料夾
    FOLDER_CREATED = "folder_created"    # 資料夾由泠靈建立
    FOLDER_PENDING = "folder_pending"    # 資料夾還沒建好，下次接著建


@dataclass(frozen=True)
class TakenCell:
    """收進的一處修改

    Attributes:
        spot: 哪一處
        old: 原值
        new: 新值（譜庫的寫法）
        notes: 連帶做的事
        folder_of: 資料夾名稱可能因此改變的曲目或版本的編號；不會時為空字串
        moved_to: 那一筆改屬於的另一首曲目的編號（演出改了曲名）；沒有換時為空字串
    """
    spot: PageSpot
    old: str
    new: str
    notes: Tuple[TakenNote, ...] = ()
    folder_of: str = ""
    moved_to: str = ""


class AddedKind(Enum):
    """收進的一列是什麼"""
    PIECE = "piece"        # 新曲目
    EDITION = "edition"    # 既有曲目的新版本
    VOICE = "voice"        # 新聲部
    SCORE = "score"        # 還沒有聲部的一處的總譜
    PERFORMANCE = "performance"    # 一場演出
    INSTRUMENT = "instrument"      # 一種樂器
    LOAN = "loan"          # 一筆外借紀錄


@dataclass(frozen=True)
class AddedRow:
    """收進的一列

    Attributes:
        spot: 哪一列；編號是登記好的那一筆的
        kind: 哪一種（新曲目、新版本、聲部、總譜、演出或外借）
        fields: 填了哪些欄：（欄名，譜庫的寫法），曲名與樂譜除外；新版本只列版本的欄，新聲部只列人數、分譜（檔名）與備註
        notes: 連帶做的事，包含資料夾怎麼來的
        read_as: 登記之前暫時的編號（之前列過這一列看不懂的格子時，用來認出是同一列）
    """
    spot: PageSpot
    kind: AddedKind
    fields: Tuple[Tuple[str, str], ...] = ()
    notes: Tuple[TakenNote, ...] = ()
    read_as: str = ""


@dataclass(frozen=True)
class UnreadCell:
    """看不懂、沒有收的一格

    Attributes:
        spot: 哪一處
        typed: 人打的字
        kept: 譜庫沿用的值
        hint: 該怎麼寫（欄名的說明或固定的選項，照譜庫目錄的欄位語言）；都沒有時為空字串
        formula: 這一格是公式
        new: 這次才看到（還沒標過紅底）；整列不收的不標紅底，一律當成看過了，打開譜庫時才列出
    """
    spot: PageSpot
    typed: str
    kept: str
    hint: str = ""
    formula: bool = False
    new: bool = True


@dataclass(frozen=True)
class RestoredRow:
    """人刪掉（或整列清空）、不能刪而直接放回的一列

    Attributes:
        spot: 哪一列
        reason: 為什麼不能刪
    """
    spot: PageSpot
    reason: Phrase


@dataclass(frozen=True)
class DiscardedCell:
    """人改過、沒有地方收的一格：那一筆已經不在譜庫（舊版泠靈刪掉了），頁上那一列也跟著刪掉

    Attributes:
        spot: 哪一處，照上次寫進頁的內容
        typed: 人打的字
        old: 上次寫的
    """
    spot: PageSpot
    typed: str
    old: str


@dataclass(frozen=True)
class BlockedPage:
    """欄位被移動過的一頁：不收也不寫

    Attributes:
        page: 頁的名稱
        column: 不在自己位置上的欄名（試算表上看到的）
        found: 它現在在哪一欄（欄位字母）；整欄不見時為空字串
        expected: 它應該在哪一欄
    """
    page: str
    column: str
    found: str
    expected: str


@dataclass(frozen=True)
class FailedPage:
    """收進時程式出錯的一頁：這次不收也不寫，其他頁與譜庫照常，下次再試

    Attributes:
        page: 頁的名稱
        message: 出了什麼錯、在程式的哪裡，寫進「查看」與紀錄檔
    """
    page: str
    message: str

    @classmethod
    def of(cls, page: str, error: Exception) -> "FailedPage":
        """以收這一頁時丟出的例外建立"""
        place = traceback.extract_tb(error.__traceback__)[-1]
        return cls(page, f"{exception_message(error)} ({os.path.basename(place.filename)}:{place.lineno})")


@dataclass(frozen=True)
class TakeInReport:
    """一次收進要讓人看到的，不分是哪一頁

    Attributes:
        taken: 收進的修改
        added: 登記了的列
        unread: 看不懂的值
        undecided: 判斷不了、等人選的
        blocked: 整頁不收的頁
        restored: 不能刪、直接放回的列
        failed: 收進時程式出錯、這次不收的頁
        discarded: 那一筆已經不在譜庫、沒有地方收的
        relisted: undecided 裡有幾處是人選好了、寫入前卻又變了，沒有照做的
    """
    taken: Tuple[TakenCell, ...] = ()
    added: Tuple[AddedRow, ...] = ()
    unread: Tuple[UnreadCell, ...] = ()
    undecided: Tuple[UndecidedChange, ...] = ()
    blocked: Tuple[BlockedPage, ...] = ()
    restored: Tuple[RestoredRow, ...] = ()
    failed: Tuple[FailedPage, ...] = ()
    discarded: Tuple[DiscardedCell, ...] = ()
    relisted: int = 0

    def __bool__(self) -> bool:
        """有沒有要讓人看到的"""
        return bool(
            self.taken or self.added or self.unread or self.undecided or self.blocked or self.restored or self.failed
            or self.discarded
        )

    def only_new(self) -> "TakeInReport":
        """拿掉之前就看過的：已經標過紅底的看不懂的值，與還沒決定的改動（打開譜庫時才再列出）"""
        return replace(self, unread=tuple(cell for cell in self.unread if cell.new), undecided=(), relisted=0)

    def followed_by(self, later: "TakeInReport") -> "TakeInReport":
        """接著又收進了 later：收進的接在後面，其餘以 later 看到的為準（同一處不列兩次）"""
        seen = {cell.spot.cell for cell in later.unread} | {cell.spot.cell for cell in later.taken}
        registered = {(row.spot.page, row.read_as) for row in later.added}
        unread = tuple(
            cell for cell in self.unread
            if cell.spot.cell not in seen and (cell.spot.page, cell.spot.row_id) not in registered
        )
        return TakeInReport(
            self.taken + later.taken, self.added + later.added, unread + later.unread, later.undecided, later.blocked,
            self.restored + later.restored, later.failed, self.discarded + later.discarded,
        )
