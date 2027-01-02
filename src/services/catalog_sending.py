# -*- coding: utf-8 -*-
"""
把這台電腦改的寫進 Google 上的譜庫目錄：停手一下才送，全部的改動合成一個請求（ADR 0009）

停手 QUIET_SECONDS 秒送一次，一直改的話從第一個還沒送的算起最多等 LONGEST_SECONDS 秒。一次讀兩次、寫一次：讀出現在的、收進人在頁上
改的，由譜庫核心一格一格比，只寫這台電腦改了而 Google 上沒有人改過的。回應沒收到時不必特別處理，下次讀到就知道寫進去了沒有。

目錄讀過了才送；連不上、要登入時由 services/google_link.py 停下來，接得上了就送。只有 services/catalog_core.py 使用。

使用範例：
    sending = CatalogSending(link, jobs, core, mirror.read_again, mirror.note_sent, changed)
    link.join(sending)
    sending.expect(True, touched=True)     # 這台電腦又改了，還有沒送的
    sending.hurry()                        # 不等停手，馬上送（要關閉時）
"""
from typing import Callable, List, Mapping, Optional, Protocol, Sequence, Set

from core.catalog_columns import SheetTrouble, SheetTroubleKind
from core.catalog_constants import CORE_SHEETS
from core.catalog_decisions import Decision
from core.catalog_errors import CatalogErrorKind, as_catalog_error
from core.catalog_rows import Row, Rows, core_records
from core.catalog_take_in_report import TakeInReport
from core.catalog_unsent import Outgoing
from core.locale import phrase
from services.catalog_service import CatalogService
from services.catalog_writer import ByCore, CatalogBatch
from services.google_link import ATTEMPTS, GoogleLink, Turn
from services.jobs import Action, Jobs, Lane

# 停手幾秒送一次；一直改的話最多等幾秒
QUIET_SECONDS = 3
LONGEST_SECONDS = 10


class SendingStep(Protocol):
    """一次送出：譜庫核心比出來的"""

    @property
    def out(self) -> Outgoing:
        """要寫哪幾格"""


class SendingKeeper(Protocol):
    """比出要送什麼、收下結果的：譜庫核心"""

    def filled_columns(self) -> Mapping[str, Set[str]]:
        """上次讀到的譜庫目錄裡，每張工作表有內容的欄"""

    def look_at_files(self, service: CatalogService, turn: Turn) -> None:
        """要送了：先看這次要拿掉登記的、要寫上新內容指紋的檔現在是什麼內容，別處剛換過、還沒看到的才不會跟著丟掉、寫錯"""

    def next_step(self, remote: Rows, tables: Mapping[str, List[List[str]]], tabs: Mapping[str, str], turn: Turn) -> SendingStep:
        """照 Google 上現在的內容比出要寫哪幾格，先記在這台電腦；達到用量上限時會再呼叫一次。tables 是讀到的各工作表，
        tabs 是它們的 ID。寫不進這台電腦時丟出 OSError"""

    def sent(
        self, step: SendingStep, report: Optional[TakeInReport], decisions: Sequence[Decision], log: Sequence[Row], turn: Turn,
    ) -> None:
        """寫進去了，連同讀到的別處改的、從頁上收進了什麼收下（這次沒有動頁時為 None）；decisions、log 是一起送去的。
        寫不進這台電腦時丟出 OSError"""

    def by_core(self) -> ByCore:
        """從頁上收進時另外要的：什麼時候、在試算表上改的，與送出之前先記下的"""

    def decisions(self) -> Sequence[Decision]:
        """人選好、重打了的，跟著這一次送"""

    def log(self) -> Sequence[Row]:
        """還沒送的發譜紀錄，跟著這一次送"""


class CatalogSending:
    """一個譜庫的送出；每個方法都可以在任何執行緒呼叫"""

    def __init__(
        self, link: GoogleLink, jobs: Jobs, keeper: SendingKeeper, read_again: Callable[[], None],
        note_sent: Callable[[Turn, CatalogService], None], changed: Callable[[], None],
    ):
        """
        Args:
            link: 跟 Google 之間的連線；另外呼叫它的 join 加進去
            jobs: 時鐘
            keeper: 比出要送什麼、收下結果的
            read_again: 譜庫目錄哪裡不對，重新讀一次讓它說
            note_sent: 送完了，下次看別處有沒有改時才不會把自己送的當成別處改的
            changed: 狀態變了
        """
        self._link, self._jobs, self._keeper = link, jobs, keeper
        self._read_again, self._note_sent, self._changed = read_again, note_sent, changed
        self._lock = link.lock
        self._has_unsent = False
        self._since = None                      # 第一個還沒送的是什麼時候改的
        self._is_due = self._is_sending = False
        self._cancel: Action = lambda: None
        self._failures = 0                      # 連續幾次 Google 沒有照平常回應
        self._is_read_only = False

    # --- 現在怎麼樣 ---

    @property
    def is_stuck(self) -> bool:
        """有要送的也送不出去"""
        with self._lock:
            return self._is_read_only or self._failures >= ATTEMPTS

    @property
    def trouble(self) -> Optional[SheetTrouble]:
        """為什麼寫不進去；沒事時為 None"""
        with self._lock:
            if not self._has_unsent or not self.is_stuck:
                return None
            return SheetTrouble(SheetTroubleKind.READ_ONLY if self._is_read_only else SheetTroubleKind.UNWRITTEN)

    # --- 開始、接著做（services/google_link.py 的 Member）---

    def begin(self) -> None:
        """新的一輪：之前沒送完的，目錄讀好就送；拿著 lock 時呼叫"""
        self._is_sending, self._is_due = False, True
        self._failures, self._is_read_only = 0, False

    def resume(self) -> None:
        """停下來的可以再試了；拿著 lock 時呼叫"""
        self._is_due = True

    def go_on(self) -> None:
        """有要送的、時間也到了，就排進背景工作"""
        with self._lock:
            can_send = self._link.can_send and not self._is_sending and not self._is_read_only
            if not (can_send and self._is_due and self._has_unsent):
                return
            self._wait_for_nothing()
            self._is_sending = True
            self._link.run(Lane.CATALOG, self._send)

    def expect(self, has_unsent: bool, touched: bool = False) -> None:
        """這台電腦的內容換了；譜庫核心拿著自己的鎖時呼叫

        Args:
            has_unsent: 還有沒送的
            touched: 這台電腦剛改的，停手的時間從現在算起
        """
        with self._lock:
            self._has_unsent = has_unsent
            if not has_unsent:
                self._wait_for_nothing()
                return
            # 正在送的時候不是人改的，由送完的那一刻決定要不要再送（_send）：在這裡排的話，寫不進去時每停手一次就又送一次
            if not touched and (self._since is not None or self._is_sending):
                return
            now = self._jobs.now()
            self._since = self._since or now
            left = LONGEST_SECONDS - (now - self._since).total_seconds()
            self._cancel()
            self._cancel = self._jobs.later(max(min(QUIET_SECONDS, left), 0), self.hurry)

    def hurry(self) -> None:
        """不必再等，現在就送"""
        with self._lock:
            self._is_due = True
        self.go_on()

    def _wait_for_nothing(self) -> None:
        """不等了：送了，或沒有要送的；拿著 lock 時呼叫"""
        self._cancel()
        self._since, self._is_due = None, False

    # --- 送一次 ---

    def _send(self, turn: Turn) -> None:
        """讀出現在的、比出要寫的、寫進去；沒做成的照原因停下來或過一會兒再送"""
        is_sent = False
        try:
            with turn.service() as service:
                self._keeper.look_at_files(service, turn)
                decisions, log = self._keeper.decisions(), self._keeper.log()
                step, report = service.send(
                    lambda batch: self._plan(batch, turn), self._keeper.filled_columns(), self._keeper.by_core(), decisions, log,
                )
                self._note_sent(turn, service)
            self._keeper.sent(step, report, decisions, log, turn)
            turn.worked()
            if report is not None and report.added:  # 收進的新版本，資料夾是寫好之後才建、才登記的：馬上讀回來，不然放上譜時會再建一個
                self._read_again()
            self._settle(turn, 0)
            is_sent = True
        except Exception as error:
            turn.note(error, phrase("catalog.action.send"))
            if not turn.halts(error):
                self._give_up(turn, as_catalog_error(error).kind)
        with self._lock:
            if turn.is_current:
                self._is_sending = False
                # 沒送成的留到再試的時候；送的時候又改的，時間到了才送
                self._is_due = self._is_due and self._link.can_work
                if is_sent and self._has_unsent:
                    self.expect(True)  # 收進別處改的之後才看得出還有要送的
        self.go_on()
        self._changed()

    def _plan(self, batch: CatalogBatch, turn: Turn) -> SendingStep:
        """看著 Google 上現在的列，把要寫的放進 batch"""
        numbers, remote = {}, {}
        for sheet in CORE_SHEETS:
            found = core_records(batch.tables.get(sheet, []), sheet)
            numbers[sheet] = {row_id: number for row_id, (number, _record) in found.items()}
            remote[sheet] = {row_id: record for row_id, (_number, record) in found.items()}
        step = self._keeper.next_step(remote, batch.tables, batch.sheet_ids, turn)
        for sheet, rows in step.out.cells.items():
            for row_id, cells in rows.items():
                for key, value in cells.items():
                    batch.set(sheet, numbers[sheet][row_id], key, value)
        for sheet, rows in step.out.added.items():
            for record in rows.values():
                batch.add_known(sheet, record)
        for sheet, row_ids in step.out.removed.items():
            for row_id in row_ids:
                # 不刪列：讀到寫之間別台也送了的話，下面的列往上移，這一次要寫的就都寫到別的列上
                batch.clear(sheet, numbers[sheet][row_id], whole=True)
        return step

    def _give_up(self, turn: Turn, kind: CatalogErrorKind) -> None:
        """不是每一件都會碰到的原因：看不懂的譜庫目錄由讀的那一邊說，不能改的停住，其他過一會兒再送"""
        if kind in (CatalogErrorKind.NEWER, CatalogErrorKind.LACKING):
            self._read_again()
            return
        is_read_only = kind is CatalogErrorKind.NO_PERMISSION
        self._settle(turn, self._failures + 1, is_read_only)
        if not is_read_only:
            turn.retry_later()

    def _settle(self, turn: Turn, failures: int, is_read_only: bool = False) -> None:
        """記下這次送得怎麼樣"""
        with self._lock:
            if turn.is_current:
                self._failures, self._is_read_only = failures, is_read_only
