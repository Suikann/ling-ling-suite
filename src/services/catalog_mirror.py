# -*- coding: utf-8 -*-
"""
把 Google 上的譜庫抄到這台電腦：先讀譜庫目錄，再把譜一份一份抄下來（ADR 0009）

目錄讀一次就全部拿到，交給譜庫核心合進這台電腦的內容；讀的時候也看得出登不登入著，所以讀完才開始抄，不會好幾份一起
跳出要登入。譜在背後抄，一次幾份，點到的那首排在最前面。每一份以內容的 MD5 放好，核對過才算數：中途斷線、關掉或當掉，
已經抄好的不重抄，剩下的下次接著抄。

每一件都會碰到的（連不上、要登入、達到用量上限、寫不進這台電腦）由 services/google_link.py 全部停下來，過一會兒再試；
一份抄不下來的由 services/score_queue.py 排到最後再試，還是不行就列出來，其他的不受影響。寫不進這台電腦時，手上那一份留著，
寫得進去了才抄下一份。

只有 services/catalog_core.py 使用。

使用範例：
    mirror = CatalogMirror(store, link, Remote(connect, BackgroundJobs()), core, changed)
    link.join(mirror)
    mirror.want(scores)
    link.start()
    mirror.fetch_first(piece_id)
    mirror.look()             # 之後看別處有沒有改
"""
import hashlib
from datetime import datetime
from typing import Callable, Dict, List, Mapping, NamedTuple, Optional, Protocol, Sequence, Set

from core.catalog_errors import CatalogError, CatalogErrorKind, as_catalog_error
from core.catalog_models import DriveFile, WholeCatalog
from core.catalog_scores import ScorePlace, WantedScore
from core.catalog_status import CatalogStatus, LackingScore, SheetTrouble, StatusKind, Why
from core.locale import phrase
from services.catalog_service import CatalogService
from services.catalog_writer import ByCore
from services.google_link import ATTEMPTS, GoogleLink, Halt, Remote, Turn
from services.jobs import Action, Lane
from services.local_catalog import LocalCatalog
from services.score_queue import Refused, ScoreQueue

_WHY = {
    CatalogErrorKind.NOT_FOUND: Why.GONE, CatalogErrorKind.NO_PERMISSION: Why.NO_PERMISSION, CatalogErrorKind.NEWER: Why.NEWER,
    CatalogErrorKind.LACKING: Why.LACKING,
}
_HALTED = {Halt.SIGN_IN: StatusKind.EXPIRED, Halt.OFFLINE: StatusKind.OFFLINE, Halt.FULL: StatusKind.FULL}


# 閒置時多久看一次別處有沒有改；切回視窗時，剛看過這麼久以內的不再看
LOOK_SECONDS = 60
LOOK_GAP_SECONDS = 10
# 自己送完之後，讀與寫之間人在網頁上打的看不出來：停下來這麼久之後整份再讀一次
SURE_SECONDS = 600


class Keeper(Protocol):
    """收下抄來的內容的：譜庫核心。turn 是哪一輪讀到的，不算數的不寫"""

    def filled_columns(self) -> Mapping[str, Set[str]]:
        """上次讀到的譜庫目錄裡，每張工作表有內容的欄；不見了就是被人刪掉的"""

    def before_read(self) -> None:
        """要讀譜庫目錄了；讀的時候這台電腦也可能在換 Drive 上的檔"""

    def by_core(self) -> ByCore:
        """從頁上收進時另外要的：什麼時候、在試算表上改的，與送出之前先記下的"""

    def take_in(self, whole: WholeCatalog, turn: Turn) -> None:
        """讀到了全部的內容；寫不進這台電腦時丟出 OSError"""

    def take_content(self, file_id: str, md5: str, turn: Turn) -> None:
        """Drive 上的檔讀目錄之後又換了內容，新的已經抄下來；寫不進這台電腦時丟出 OSError"""


class _Unstored(NamedTuple):
    """抄下來了、寫不進這台電腦的一份：原本要的，與它的內容"""
    score: WantedScore
    md5: str
    content: bytes


class CatalogMirror:
    """一個譜庫的抄寫；每個方法都可以在任何執行緒呼叫"""

    def __init__(self, store: LocalCatalog, link: GoogleLink, remote: Remote, keeper: Keeper, changed: Callable[[], None]):
        """
        Args:
            store: 這個譜庫在這台電腦上的資料夾
            link: 跟 Google 之間的連線；另外呼叫它的 join 加進去
            remote: Google 那一邊
            keeper: 收下抄來的內容的
            changed: 狀態變了
        """
        self._store, self._link, self._keeper, self._changed = store, link, keeper, changed
        self._spreadsheet_id = remote.spreadsheet_id
        self._lock = link.lock
        self._asked: Sequence[WantedScore] = ()    # 上次 want 交來的
        self._wanted: Dict[str, WantedScore] = {}  # 內容 → 哪一份，照要抄的先後
        self._unknown: List[ScorePlace] = []       # 登記了、Drive 上卻找不到的
        self._first = ""
        self._queue = ScoreQueue(link, phrase("catalog.action.fetch_score"), _WHY, self._to_fetch, self._fetch, changed)
        self._to_read = self._is_reading = False
        self._jobs = remote.jobs
        self._is_watching = False
        self._cancel_look: Action = lambda: None
        self._looked = remote.jobs.now()           # 上次讀、看或送是什麼時候
        self._sent_at: Optional[datetime] = None   # 上次整份讀過之後，自己最後一次送是什麼時候
        self._to_look = False                      # 要看別處有沒有改；看到一半停下來的，可以再試時接著看
        self._look_halted: Optional[Halt] = None   # 看到一半停下來的原因，看完才算過去
        self._untidied = 0                         # 連續幾次讀到了、打開時的整理卻沒做完
        self._read_again = False
        self._seen = ""                            # 上次讀的時候，譜庫目錄是什麼時候改過的
        self._unread: Optional[Why] = None
        self._troubles: Sequence[SheetTrouble] = ()
        self._unstored: Optional[_Unstored] = None

    # --- 現在怎麼樣 ---

    @property
    def status(self) -> CatalogStatus:
        """讀到哪裡、還有幾份、哪幾份抄不下來、譜庫目錄哪裡有問題"""
        with self._lock:
            here = self._store.here  # 在這台電腦上匯入過同樣內容的，不必再抄
            missing = [md5 for md5 in self._wanted if md5 not in here]
            failed = self._queue.failed
            remaining = sum(md5 not in failed for md5 in missing)
            lacking = (
                *(LackingScore(place, Why.GONE) for place in self._unknown),
                *(LackingScore(self._wanted[md5].place, failed[md5]) for md5 in missing if md5 in failed),
            )
            halted = self._link.turn.halted or self._look_halted
            if halted in _HALTED:
                kind = _HALTED[halted]
            elif self._to_read:
                kind = StatusKind.READING
            elif remaining:
                kind = StatusKind.DOWNLOADING
            elif self._unread is not None:
                kind = StatusKind.UNREADABLE
            elif lacking:
                kind = StatusKind.INCOMPLETE
            else:
                kind = StatusKind.NOT_UPDATED if self._troubles else StatusKind.COMPLETE
            return CatalogStatus(kind, remaining, lacking, why=self._unread, troubles=tuple(self._troubles))

    # --- 開始、接著做（services/google_link.py 的 Member）---

    def begin(self) -> None:
        """新的一輪：重新讀譜庫目錄，抄不下來的再試；拿著 lock 時呼叫"""
        self._queue.begin()
        self._to_read, self._is_reading = True, False
        self._to_look, self._look_halted = False, None
        self._untidied = 0
        self._looked = self._jobs.now()
        self._look_later()

    def resume(self) -> None:
        """停下來的可以再試了：目錄沒讀到的再讀，斷線又連上的看別處有沒有改；拿著 lock 時呼叫"""
        if self._read_again:
            self._ask_to_read()
        self._to_look = self._to_look or self._link.turn.is_reconnected and not self._to_read

    def _ask_to_read(self) -> None:
        """要重新讀：讀到之前先不送；拿著 lock 時呼叫"""
        self._to_read, self._link.turn.is_read = True, False

    def go_on(self) -> None:
        """還有沒做的而且做得了，就排進背景工作：先讀目錄，讀完了譜一次幾份"""
        with self._lock:
            only_if_changed = not self._to_read
            read = self._link.can_work and (self._to_read or self._to_look) and not self._is_reading
            self._is_reading = self._is_reading or read
            if read:
                self._link.run(Lane.CATALOG, lambda turn: self._read(turn, only_if_changed))
        self._queue.go_on()

    def want(self, scores: Sequence[WantedScore]) -> None:
        """換成這台電腦該有的全部的譜，依要抄的先後；內容改了就呼叫，先後要跟改的先後一樣。同一份內容只抄一次"""
        with self._lock:
            if scores is not self._asked:
                self._asked, self._wanted = scores, {}
                for score in scores:
                    if score.md5:
                        self._wanted.setdefault(score.md5, score)
                self._unknown = [score.place for score in scores if not score.md5]
        self.go_on()

    def fetch_first(self, piece_id: str) -> None:
        """這一首的先抄"""
        with self._lock:
            self._first = piece_id

    # --- 讀譜庫目錄 ---

    def read_again(self) -> None:
        """譜庫目錄哪裡不對，狀態要說得出來；或送完之後泠靈又另外登記了資料夾：重新讀一次"""
        with self._lock:
            self._ask_to_read()
        self.go_on()

    def look(self) -> None:
        """看別處有沒有改，改過才重讀；定時或切回視窗時呼叫

        只問 Drive 一次譜庫目錄什麼時候改過。跟 start 不同：狀態不會變成讀取中，抄不下來的不重試。停下來或正在讀時什麼都不做；
        看到一半斷線的，跟別的一樣過一會兒再看。
        """
        with self._lock:
            if not self._link.can_work or self._to_read or self._is_reading:
                return
            self._to_look = True
        self.go_on()

    def look_if_due(self) -> None:
        """切回視窗時呼叫：剛看過、剛送過的不再看，切來切去也不會一直問"""
        with self._lock:
            is_due = (self._jobs.now() - self._looked).total_seconds() >= LOOK_GAP_SECONDS
        if is_due:
            self.look()

    def watch(self) -> None:
        """從現在起，閒置時每 LOOK_SECONDS 秒看一次；停下來時不看，重新開始之後接著看"""
        with self._lock:
            self._is_watching = True
            self._look_later()

    def _look_later(self) -> None:
        """排下一次看；拿著 lock 時呼叫"""
        self._cancel_look()
        if self._is_watching and self._link.turn.is_current:
            idle = (self._jobs.now() - self._looked).total_seconds()
            self._cancel_look = self._jobs.later(max(LOOK_SECONDS - idle, 0), self._look_now)

    def _look_now(self) -> None:
        """時間到了：這段時間沒有讀過、送過才看"""
        with self._lock:
            if not self._link.turn.is_current:
                return
            is_idle = (self._jobs.now() - self._looked).total_seconds() >= LOOK_SECONDS
            if is_idle:
                self._looked = self._jobs.now()
            self._look_later()
        if is_idle:
            self.look()

    def note_sent(self, turn: Turn, service: CatalogService) -> None:
        """自己剛送完：記下譜庫目錄現在是什麼時候改的，下次看的時候才不會把自己寫的當成別處改的"""
        modified = self._modified(service)
        with self._lock:
            if turn.is_current:
                self._looked = self._sent_at = self._jobs.now()
                self._seen = modified

    def _modified(self, service: CatalogService) -> str:
        """寫過之後，譜庫目錄現在是什麼時候改的；問不到時是空字串，下次看的時候整份再讀一次就好"""
        try:
            file = service.drive_file(self._spreadsheet_id) if self._spreadsheet_id else None
        except CatalogError:
            return ""
        return file.modified if file else ""

    def _read(self, turn: Turn, only_if_changed: bool) -> None:
        """讀一次；讀不到時照原因停下來或過一會兒再讀

        Args:
            turn: 哪一輪
            only_if_changed: 上次讀過之後沒有人改過就不讀
        """
        halted = False
        with self._lock:
            self._looked = self._jobs.now()
        try:
            self._keeper.before_read()
            with turn.service() as service:
                # 讀之前先記：讀的時候又有人改的，下次才看得出來
                file = service.drive_file(self._spreadsheet_id) if self._spreadsheet_id else None
                seen = file.modified if file else ""
                unchanged = only_if_changed and seen != "" and seen == self._seen and not self._is_unsure()
                whole = None if unchanged else service.read_whole(self._keeper.filled_columns(), self._keeper.by_core())
                after = self._modified(service) if whole is not None else ""  # 讀的時候整理、收進也會寫
            if whole is not None:
                self._keeper.take_in(whole, turn)
                for error in _unwritten(whole):
                    turn.note(error, phrase("catalog.action.fill_ids"))
                self._settle(turn, None, whole, seen, after)
            else:
                turn.worked()
        except Exception as error:
            turn.note(error, phrase("catalog.action.read"))
            halted = turn.halts(error)
            if not halted:
                self._settle(turn, _WHY.get(as_catalog_error(error).kind, Why.NO_ANSWER), troubles=_troubles_of(error))
        with self._lock:
            if turn.is_current:
                self._is_reading = False
                self._to_look = self._to_look and halted
                self._look_halted = turn.halted if self._to_look else None
        self._link.go_on()  # 要送的等的是讀完；狀態變了也由它說

    def _is_unsure(self) -> bool:
        """自己送完好一陣子了，還沒有整份再讀過"""
        with self._lock:
            return self._sent_at is not None and (self._jobs.now() - self._sent_at).total_seconds() >= SURE_SECONDS

    def _settle(
        self, turn: Turn, unread: Optional[Why], whole: Optional[WholeCatalog] = None, seen: str = "", after: str = "",
        troubles: Sequence[SheetTrouble] = (),
    ) -> None:
        """這次讀完了

        Args:
            turn: 哪一輪
            unread: 讀不到的原因；讀到了時為 None
            whole: 讀到的；整理沒做完的，過一會兒再讀幾次
            seen: 讀之前，譜庫目錄是什麼時候改過的
            after: 讀完之後的；不同的是自己寫的，跟送完一樣過一陣子再整份讀一次
            troubles: 讀不到時，譜庫目錄哪裡有問題
        """
        with self._lock:
            if not turn.is_current:
                return
            self._to_read, self._unread, turn.is_read = False, unread, unread is None
            self._troubles = whole.troubles if whole else troubles
            self._untidied = 0 if whole is None or whole.tidied else self._untidied + 1
            self._read_again = unread is Why.NO_ANSWER or 0 < self._untidied < ATTEMPTS
            if whole is not None:
                self._seen, self._sent_at = after, None if after == seen else self._jobs.now()
                turn.worked()
            if self._read_again:
                turn.retry_later()

    # --- 抄譜 ---

    def _may_fetch(self) -> bool:
        """現在抄得了譜：目錄這次讀過了，不管讀到沒有"""
        return self._link.can_work and not self._to_read

    def _to_fetch(self) -> List[WantedScore]:
        """現在抄得了的：點到的那首的先。有寫不進這台電腦的先只試那一份；拿著 lock 時呼叫"""
        if not self._may_fetch():
            return []
        if self._unstored is not None:
            return [self._unstored.score]
        here = self._store.here
        waiting = [score for md5, score in self._wanted.items() if md5 not in here]
        return sorted(waiting, key=lambda score: score.place.piece_id != self._first)

    def _fetch(self, turn: Turn, score: WantedScore) -> None:
        """抄一份：抄下來、核對、放好。跟讀目錄時不一樣的，看 Drive 上是不是已經換了內容；上次寫不進這台電腦的只要放好"""
        with self._lock:
            unstored = self._unstored
        if unstored is not None:
            self._keep(turn, unstored)
            return
        with turn.service() as service:
            content = service.download_file(DriveFile(score.file_id, ""))
            md5 = hashlib.md5(content).hexdigest()
            now = service.drive_file(score.file_id) if md5 != score.md5 else None
        if md5 != score.md5 and (now is None or now.md5 != md5):
            raise Refused(Why.DAMAGED)
        self._keep(turn, _Unstored(score, md5, content))

    def _keep(self, turn: Turn, fetched: _Unstored) -> None:
        """把抄下來、核對過的放好；譜以內容取名，不是這一輪抄的也算數

        Raises:
            OSError: 寫不進這台電腦；這一份留著，下次先放它
        """
        try:
            self._store.put(fetched.md5, fetched.content)
        except OSError:
            with self._lock:
                if turn.is_current:
                    self._unstored = fetched
            raise
        with self._lock:
            self._unstored = None if self._unstored is fetched else self._unstored
        turn.worked()
        if fetched.md5 != fetched.score.md5:
            self._keeper.take_content(fetched.score.file_id, fetched.md5, turn)


def _unwritten(whole: WholeCatalog) -> List[CatalogError]:
    """讀到了、但有地方寫不進去或停了的原因，要寫進紀錄檔的"""
    failed = [CatalogError(CatalogErrorKind.OTHER, f"{each.sheet}: {each.detail}") for each in whole.troubles if each.detail]
    return [whole.unwritten, *failed] if whole.unwritten else failed


def _troubles_of(error: Exception) -> Sequence[SheetTrouble]:
    """讀不到的原因裡，譜庫目錄哪裡有問題"""
    return getattr(error, "troubles", ())
