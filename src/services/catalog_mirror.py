# -*- coding: utf-8 -*-
"""
把 Google 上的譜庫抄到這台電腦：先讀譜庫目錄，再把譜一份一份抄下來（ADR 0009）

目錄讀一次就全部拿到，交給譜庫核心合進這台電腦的內容；讀的時候也看得出登不登入著，所以讀完才開始抄，不會好幾份一起
跳出要登入。譜在背後抄，一次幾份，點到的那首排在最前面。每一份以內容的 MD5 放好，核對過才算數：中途斷線、關掉或當掉，
已經抄好的不重抄，剩下的下次接著抄。

每一件都會碰到的（連不上、要登入、達到用量上限、寫不進這台電腦）由 services/google_link.py 全部停下來，過一會兒再試；
一份抄不下來的，先抄別的，Google 沒有照平常回應的再試幾次，還是不行就列出來，其他的不受影響。寫不進這台電腦時，手上那一份
留著，寫得進去了才抄下一份。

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
from typing import Callable, Dict, List, Mapping, NamedTuple, Optional, Protocol, Sequence, Set

from core.catalog_errors import CatalogError, CatalogErrorKind, as_catalog_error
from core.catalog_models import DriveFile, WholeCatalog
from core.catalog_scores import ScorePlace, WantedScore
from core.catalog_status import CatalogStatus, LackingScore, SheetTrouble, StatusKind, Why
from core.locale import phrase
from services.catalog_service import CatalogService
from services.google_link import GoogleLink, Halt, Remote
from services.jobs import Lane
from services.local_catalog import LocalCatalog

# 一份譜 Google 沒有照平常回應、或抄下來不一樣時，與打開時的整理沒做完時，一共試幾次
_ATTEMPTS = 3
_WHY = {
    CatalogErrorKind.NOT_FOUND: Why.GONE, CatalogErrorKind.NO_PERMISSION: Why.NO_PERMISSION, CatalogErrorKind.NEWER: Why.NEWER,
    CatalogErrorKind.LACKING: Why.LACKING,
}
_HALTED = {Halt.SIGN_IN: StatusKind.EXPIRED, Halt.OFFLINE: StatusKind.OFFLINE, Halt.FULL: StatusKind.FULL}


class Keeper(Protocol):
    """收下抄來的內容的：譜庫核心。is_current 說這一輪還算不算數，不算數的不寫"""

    def filled_columns(self) -> Mapping[str, Set[str]]:
        """上次讀到的譜庫目錄裡，每張工作表有內容的欄；不見了就是被人刪掉的"""

    def before_read(self) -> None:
        """要讀譜庫目錄了；讀的時候這台電腦也可能在換 Drive 上的檔"""

    def take_in(self, whole: WholeCatalog, is_current: Callable[[], bool]) -> None:
        """讀到了全部的內容；寫不進這台電腦時丟出 OSError"""

    def take_content(self, file_id: str, md5: str, is_current: Callable[[], bool]) -> None:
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
        self._here = store.stored_scores()
        self._wanted: Dict[str, WantedScore] = {}  # 內容 → 哪一份，照要抄的先後
        self._unknown: List[ScorePlace] = []       # 登記了、Drive 上卻找不到的
        self._failed: Dict[str, Why] = {}
        self._attempts: Dict[str, int] = {}
        self._first = ""
        self._running: Set[str] = set()            # 這一輪正在抄的
        self._workers = 0                          # 這一輪排了幾份
        self._to_read = self._is_reading = False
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
            missing = [md5 for md5 in self._wanted if md5 not in self._here]
            remaining = sum(md5 not in self._failed for md5 in missing)
            lacking = (
                *(LackingScore(place, Why.GONE) for place in self._unknown),
                *(LackingScore(self._wanted[md5].place, self._failed[md5]) for md5 in missing if md5 in self._failed),
            )
            halted = self._link.halted or self._look_halted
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

    @property
    def is_read(self) -> bool:
        """這一輪讀到譜庫目錄了：之後才知道有什麼要送"""
        with self._lock:
            return not self._to_read and self._unread is None

    # --- 開始、接著做（services/google_link.py 的 Member）---

    def begin(self) -> None:
        """新的一輪：重新讀譜庫目錄，抄不下來的再試；拿著 lock 時呼叫"""
        self._failed.clear()
        self._attempts.clear()
        self._to_read, self._is_reading = True, False
        self._to_look, self._look_halted = False, None
        self._running, self._workers = set(), 0  # 上一輪還在抄的，做完改的是它自己的那一份
        self._untidied = 0

    def resume(self) -> None:
        """停下來的可以再試了：目錄沒讀到的再讀；拿著 lock 時呼叫"""
        self._to_read = self._to_read or self._read_again

    def go_on(self) -> None:
        """還有沒做的而且做得了，就排進背景工作：先讀目錄，讀完了譜一次幾份；有寫不進這台電腦的先只試那一份"""
        with self._lock:
            only_if_changed = not self._to_read
            read = self._link.can_work and (self._to_read or self._to_look) and not self._is_reading
            self._is_reading = self._is_reading or read
            waiting = sum(self._is_waiting(md5) for md5 in self._wanted) if self._may_fetch() else 0
            width = 1 if self._unstored else Lane.SCORES.width
            more = max(min(width - self._workers, waiting), 0)
            self._workers += more
            if read:
                self._link.run(Lane.CATALOG, lambda turn: self._read(turn, only_if_changed))
            for _worker in range(more):
                self._link.run(Lane.SCORES, self._fetch_next)

    def want(self, scores: Sequence[WantedScore]) -> None:
        """換成這台電腦該有的全部的譜，依要抄的先後；內容改了就呼叫，先後要跟改的先後一樣。同一份內容只抄一次"""
        with self._lock:
            self._wanted = {}
            for score in scores:
                if score.md5:
                    self._wanted.setdefault(score.md5, score)
            # 在這台電腦上匯入過同樣內容的，不必再抄
            self._here.update(md5 for md5 in self._wanted if md5 not in self._here and self._store.score_path(md5))
            self._unknown = [score.place for score in scores if not score.md5]
        self.go_on()

    def fetch_first(self, piece_id: str) -> None:
        """這一首的先抄"""
        with self._lock:
            self._first = piece_id

    # --- 讀譜庫目錄 ---

    def read_again(self) -> None:
        """譜庫目錄哪裡不對：重新讀一次，狀態就說得出來"""
        with self._lock:
            self._to_read = True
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

    def _read(self, turn: int, only_if_changed: bool) -> None:
        """讀一次；讀不到時照原因停下來或過一會兒再讀

        Args:
            turn: 哪一輪
            only_if_changed: 上次讀過之後沒有人改過就不讀
        """
        halted = False
        try:
            self._keeper.before_read()
            with self._link.service(turn) as service:
                # 讀之前先記：讀的時候又有人改的，下次才看得出來
                file = service.drive_file(self._spreadsheet_id) if self._spreadsheet_id else None
                seen = file.modified if file else ""
                unchanged = only_if_changed and seen != "" and seen == self._seen
                whole = None if unchanged else service.read_whole(self._keeper.filled_columns())
            if whole is not None:
                self._keeper.take_in(whole, lambda: self._link.is_current(turn))
                for error in _unwritten(whole):
                    self._link.note(turn, error, phrase("catalog.action.fill_ids"))
                self._settle(turn, None, whole, seen)
            else:
                self._link.worked(turn)
        except Exception as error:
            self._link.note(turn, error, phrase("catalog.action.read"))
            halted = self._link.halts(turn, error)
            if not halted:
                self._settle(turn, _WHY.get(as_catalog_error(error).kind, Why.NO_ANSWER), troubles=_troubles_of(error))
        with self._lock:
            if self._link.is_current(turn):
                self._is_reading = False
                self._to_look = self._to_look and halted
                self._look_halted = self._link.halted if self._to_look else None
        self._link.go_on()  # 要送的等的是讀完；狀態變了也由它說

    def _settle(
        self, turn: int, unread: Optional[Why], whole: Optional[WholeCatalog] = None, seen: str = "",
        troubles: Sequence[SheetTrouble] = (),
    ) -> None:
        """這次讀完了

        Args:
            turn: 哪一輪
            unread: 讀不到的原因；讀到了時為 None
            whole: 讀到的；整理沒做完的，過一會兒再讀幾次
            seen: 讀的時候譜庫目錄是什麼時候改過的
            troubles: 讀不到時，譜庫目錄哪裡有問題
        """
        with self._lock:
            if not self._link.is_current(turn):
                return
            self._to_read, self._unread = False, unread
            self._troubles = whole.troubles if whole else troubles
            self._untidied = 0 if whole is None or whole.tidied else self._untidied + 1
            self._read_again = unread is Why.NO_ANSWER or 0 < self._untidied < _ATTEMPTS
            if whole is not None:
                self._seen = seen
                self._link.worked(turn)
            if self._read_again:
                self._link.retry_later(turn)

    # --- 抄譜 ---

    def _may_fetch(self) -> bool:
        """現在抄得了譜：目錄這次讀過了，不管讀到沒有"""
        return self._link.can_work and not self._to_read

    def _is_waiting(self, md5: str) -> bool:
        """這一份還沒有、沒有在抄，也不是抄不下來的"""
        return md5 not in self._here and md5 not in self._running and md5 not in self._failed

    def _next(self) -> Optional[WantedScore]:
        """接下來抄哪一份：點到的那首的先；試過沒成的排在最後。沒有了或抄不了時為 None"""
        if not self._may_fetch():
            return None
        waiting = [score for md5, score in self._wanted.items() if self._is_waiting(md5)]
        return min(
            waiting, key=lambda score: (self._attempts.get(score.md5, 0), score.place.piece_id != self._first), default=None,
        )

    def _fetch_next(self, turn: int) -> None:
        """抄一份，抄完再排下一份；上次寫不進這台電腦的先放好"""
        with self._lock:
            if not self._link.is_current(turn):
                return  # 等鎖的時候重新開始了：新的一輪另外算排了幾份
            unstored = self._unstored
            running = self._running
            score = unstored.score if unstored else self._next()
            if score is None or not self._may_fetch():
                self._workers -= 1
                return
            running.add(score.md5)
        try:
            if unstored is not None:
                self._keep(turn, unstored)
            else:
                self._fetch(turn, score)
        except Exception as error:
            self._link.note(turn, error, phrase("catalog.action.fetch_score"), score.place)
            if not self._link.halts(turn, error):
                self._give_up(turn, score, _WHY.get(as_catalog_error(error).kind, Why.NO_ANSWER))
        with self._lock:
            running.discard(score.md5)
            if self._link.is_current(turn):
                self._workers -= 1
        self.go_on()
        self._changed()

    def _fetch(self, turn: int, score: WantedScore) -> None:
        """抄一份：抄下來、核對、放好。跟讀目錄時不一樣的，看 Drive 上是不是已經換了內容"""
        with self._link.service(turn) as service:
            content = service.download_file(DriveFile(score.file_id, ""))
            md5 = hashlib.md5(content).hexdigest()
            now = service.drive_file(score.file_id) if md5 != score.md5 else None
        if md5 != score.md5 and (now is None or now.md5 != md5):
            self._give_up(turn, score, Why.DAMAGED)
            return
        self._keep(turn, _Unstored(score, md5, content))

    def _keep(self, turn: int, fetched: _Unstored) -> None:
        """把抄下來、核對過的放好；譜以內容取名，不是這一輪抄的也算數

        Raises:
            OSError: 寫不進這台電腦；這一份留著，下次先放它
        """
        try:
            self._store.put(fetched.md5, fetched.content)
        except OSError:
            with self._lock:
                if self._link.is_current(turn):
                    self._unstored = fetched
            raise
        with self._lock:
            self._unstored = None if self._unstored is fetched else self._unstored
            self._here.add(fetched.md5)
        self._link.worked(turn)
        if fetched.md5 != fetched.score.md5:
            self._keeper.take_content(fetched.score.file_id, fetched.md5, lambda: self._link.is_current(turn))

    def _give_up(self, turn: int, score: WantedScore, why: Why) -> None:
        """這一份沒抄成：還能再試的排到最後，試夠了或再試也沒用的列出來"""
        with self._lock:
            if not self._link.is_current(turn):
                return
            self._attempts[score.md5] = self._attempts.get(score.md5, 0) + 1
            if why not in (Why.NO_ANSWER, Why.DAMAGED) or self._attempts[score.md5] >= _ATTEMPTS:
                self._failed[score.md5] = why


def _unwritten(whole: WholeCatalog) -> List[CatalogError]:
    """讀到了、但有地方寫不進去或停了的原因，要寫進紀錄檔的"""
    failed = [CatalogError(CatalogErrorKind.OTHER, f"{each.sheet}: {each.detail}") for each in whole.troubles if each.detail]
    return [whole.unwritten, *failed] if whole.unwritten else failed


def _troubles_of(error: Exception) -> Sequence[SheetTrouble]:
    """讀不到的原因裡，譜庫目錄哪裡有問題"""
    return getattr(error, "troubles", ())
