# -*- coding: utf-8 -*-
"""
搬舊的譜庫進來：選一個資料夾，讀到一首列一首，認得出來的先勾好一次匯入，要看一下的一首一首看

讀檔在背景，離開這一頁照樣讀，上方說讀到第幾首；停下來、資料夾不見了，讀好的都還在。「看這首」與匯入由譜庫那一頁做（ui/app/catalog_page.py），
放好或按「回到清單」都回到這裡。打開的是同一個資料夾，直到按「關閉」；放過的看檔案內容就認得，下次選同一個資料夾接著做。

使用範例：
    page = OldLibraryPage(catalogs, window)
    page.read("/media/usb/舊譜庫")
"""
from typing import Any, Callable, List, Optional, Sequence, Set, TYPE_CHECKING, Tuple, Union
from PySide6.QtCore import QTimer, Signal
from PySide6.QtWidgets import QWidget
from core.constants import CLOSE_WAIT_SECONDS
from core.catalog_import import Placed
from core.disk_words import why_not_stored
from core.locale import phrase
from core.old_library import OldLibrary, OldPiece, Reason, Verdict
from services.catalogs import Catalogs
from services.old_library import FolderGone, Found, OldReading, Unread
from services.watch import Progress, Stopped, Watch
from ui.app import look
from ui.app.messages import Notice
from ui.app.old_library_list import OldList, reason_words
from ui.app.parts import PushButton, ShortText, Text, Words, band, column, panel
from ui.app.seen import Seen
from ui.background_task import BackgroundTask

if TYPE_CHECKING:
    from ui.app.catalog_page import CatalogPage
    from ui.app.window import AppWindow

# 上方提示的鍵：在別頁時說讀到哪裡，沒有讀完、沒有放進去的
_ASIDE, _FAILED = "old.aside", "old.failed"
_ASIDE_READING, _ASIDE_READ = "reading", "read"
# 讀的時候最多多久重寫一次清單（毫秒）：一首一首重寫會頓
_REWRITE_EVERY = 150
# 匯入頁自己寫得出來的原因；None 是不必看
_TOLD_ON_IMPORT_PAGE = (
    None, Reason.SAME_TITLE, Reason.SEVERAL, Reason.GONE, Reason.BROKEN, Reason.SAME_MOVEMENT, Reason.NO_TITLE, Reason.NOT_PLACED,
)
# 沒有放進去的最多寫幾首的名稱
_MOST_NAMES = 3


class OldLibraryPage(QWidget):
    """搬舊的譜庫的那一頁"""

    closed = Signal()          # 不搬了
    looking = Signal(object)   # 要單獨看一首：OldPiece
    returned = Signal()        # 從別頁的上方提示要到這一頁來
    opened_changed = Signal()  # 打開或關掉了一個資料夾

    def __init__(self, catalogs: Catalogs, window: "AppWindow", catalog: Callable[[], "CatalogPage"]):
        """
        Args:
            catalogs: 這台電腦上的譜庫
            window: 主視窗：在下方說一句、在上方提示
            catalog: 現在的譜庫那一頁：匯入經它，才跟其他匯入一樣說得出做到第幾份、一次一件
        """
        super().__init__()
        self._catalog = catalog
        self._catalogs, self._window, self._core = catalogs, window, catalogs.core
        self._folder = ""                             # 正在搬哪一個；沒有時是空字串
        self._library, self._verdicts = OldLibrary(), []
        self._unread: List[Unread] = []
        self._reading: Optional[OldReading] = None    # 拿著解開的壓縮檔
        self._task: Optional[BackgroundTask] = None   # 正在讀
        self._ended: Optional[Exception] = None       # 為什麼沒有讀完：停下來、資料夾不見了；讀完了是 None
        self._progress, self._skipped = Progress(0, 0), 0
        self._aside = ""                              # 上方說著什麼：正在讀（_ASIDE_READING）、讀好了（_ASIDE_READ）
        self._placed: Set[str] = set()                # 從這一頁放進去的曲目
        self._later = QTimer(self, singleShot=True, interval=_REWRITE_EVERY)
        self._later.timeout.connect(self.refresh)
        self._count = ShortText("", "muted", look.TITLE_LEAST)
        self._stop = PushButton(phrase("old.stop"), self.stop_reading)
        self._close = PushButton(phrase("old.close"), self.close_folder)
        self._accept = PushButton(phrase("old.accept"), self._import, "main")
        self._accept.watch(lambda: Seen(self._order(), self._order, lambda _now: self._window.say(phrase("old.changed"))))
        self._list = OldList()
        self._list.checked.connect(self._check)
        self._list.all_checked.connect(self._check_all)
        self._list.looked.connect(self._look)
        body = column(0, (0, look.GAP, 0, 0))
        body.addWidget(self._list)
        whole = column()
        whole.addWidget(band(Text(phrase("old.title"), "title"), self._count, None, self._stop, self._close, self._accept))
        whole.addWidget(panel("canvas", body), 1)
        self.setLayout(whole)

    # --- 打開與關掉一個資料夾 ---

    @property
    def is_open(self) -> bool:
        """正在搬一個資料夾，還沒按「關閉」"""
        return bool(self._folder)

    def read(self, folder: str, before: Optional[OldLibrary] = None):
        """開始讀一個資料夾；上一個不搬了

        Args:
            folder: 舊的譜庫在哪裡
            before: 同一個資料夾上一次讀的：拿掉的勾、改過的都照舊；省略時從頭來
        """
        self._let_go()
        self._core, self._folder, self._library = self._catalogs.core, folder, OldLibrary(before=before)
        reading = self._reading = self._core.read_old(folder)

        def work(should_stop, report) -> None:
            """在背景讀；讀到第幾首只在變了的時候說"""
            told: List[Progress] = [Progress(0, 0)]

            def tell(progress: Progress) -> None:
                """說讀到第幾首"""
                if progress != told[0]:
                    told[0] = progress
                    report(progress)
            reading.read(Watch(should_stop, tell), report)
        task = self._task = BackgroundTask(work, self)
        task.progressed.connect(self._take)
        task.finished.connect(lambda _nothing: self._settle(None))
        task.failed.connect(lambda _message: self._settle(task.error))
        task.start()
        self.refresh()
        self.opened_changed.emit()

    def close_folder(self):
        """按了「關閉」：不搬了，已經放進譜庫的留著"""
        self._let_go()
        self._catalog().clear_unpacked()
        self.opened_changed.emit()
        self.closed.emit()

    def stop_reading(self):
        """停下來：讀好的留著。網路磁碟卡住時背後可能還在等，不等它"""
        if self._task is not None:
            self._abandon()
            self._settle(Stopped())

    def stop(self):
        """視窗關了"""
        task = self._task
        if task is not None:
            self._abandon()
            task.wait(CLOSE_WAIT_SECONDS)
        self._let_go()

    def change_catalog(self):
        """換了一個譜庫：放過了哪些不一樣了，同一個資料夾重新讀一次；改過的照舊，選過跟哪一首同名的不算了"""
        if self.is_open:
            self._library.forget_choices()
            self.read(self._folder, self._library)

    def _let_go(self):
        """放掉現在的資料夾"""
        if self._task is not None:
            self._abandon()
            self._task = None
        if self._reading is not None:
            self._reading.close()
        self._folder, self._reading, self._ended = "", None, None
        self._library, self._verdicts, self._unread, self._placed = OldLibrary(), [], [], set()
        self._progress, self._skipped = Progress(0, 0), 0
        self._later.stop()
        for key in (_ASIDE, _FAILED):
            self._window.set_notice(key, None)
        self._aside = ""

    def _abandon(self):
        """背後讀的停下，之後交出來的都不收"""
        self._task.cancel()
        self._task.abandon()

    # --- 讀 ---

    def _take(self, step: Union[Progress, Found, OldPiece, Unread]):
        """讀到一樣：第幾首、有哪幾首、一首，或沒有讀的一處"""
        if isinstance(step, Progress):
            self._progress = step
        elif isinstance(step, Found):
            self._library.plan(step.plans)
            self._skipped = step.skipped
        elif isinstance(step, OldPiece):
            self._library.add(step)
        else:
            self._unread.append(step)
        if not self._later.isActive():
            self._later.start()

    def _settle(self, error: Optional[Exception]):
        """讀完了、停下來，或讀不下去"""
        self._task, self._ended = None, error
        words = None
        if isinstance(error, FolderGone):
            words = phrase("old.gone" if self._library.pieces else "old.gone.empty", name=self._reading.name)
        elif error is not None and not isinstance(error, Stopped):
            words = phrase("old.failed", error=why_not_stored(error) if isinstance(error, OSError) else str(error))
        folder = self._folder
        self._window.set_notice(_FAILED, Notice(
            words, ((phrase("old.again"), lambda: self._read_again(folder)),), urgent=True,
        ) if words is not None else None)
        self._later.stop()
        self.refresh()

    def _read_again(self, folder: str):
        """按了「再讀一次」：拿掉的勾、改過的都照舊

        Args:
            folder: 那時候在搬哪一個；已經關掉的重新打開
        """
        self.returned.emit()
        self.read(folder, self._library if folder == self._folder else None)

    # --- 寫 ---

    def showEvent(self, event):
        """離開的時候變的，回來才寫"""
        super().showEvent(event)
        self.refresh()

    def refresh(self):
        """照現在的譜庫與讀到的重寫；不在這一頁時只在上方說讀到第幾首"""
        self._tell_aside()
        if not self.isVisible() or not self.is_open:
            return
        self._judge()
        self._list.show_rows(self._library, self._verdicts, self._unread, self._going)
        self._count.set_words(self._count_words())
        self._stop.setVisible(self._task is not None)
        chosen = self._library.chosen(self._verdicts)
        self._accept.set_words(phrase("old.accept.count", count=len(chosen)) if chosen else phrase("old.accept"))
        self._accept.setEnabled(bool(chosen) and self._task is None and self._catalog().can_import())

    @property
    def _going(self) -> Set[str]:
        """正在匯入的是哪幾首"""
        importing = set(map(id, self._catalog().importing))
        return {piece.key for piece in self._library.pieces if any(id(draft) in importing for draft in piece.drafts)} if importing else set()

    def _judge(self):
        """每一首現在在哪一段；聲部照現在的樂器對照認、照譜庫選的語言說"""
        view, known = self._core.view, self._core.known
        self._library.follow(view.book)
        for piece in self._library.pieces:
            piece.gather(known)
        self._verdicts = self._library.verdicts(view, known)

    def _count_words(self) -> Words:
        """標題旁邊：讀到第幾首，或讀完之後要說的"""
        done, total = len(self._library.pieces), len(self._library.plans)
        if self._task is not None:
            return phrase("old.reading", done=done, total=total) if total else phrase("old.finding")
        if done < total:
            return phrase("old.stopped", count=total - done)
        if self._skipped and total:
            return phrase("old.skipped", count=self._skipped)
        if total or self._unread:
            return ""
        if self._ended is not None:  # 沒有讀完，說不得沒有譜
            return phrase("old.stopped.finding" if isinstance(self._ended, Stopped) else "old.nothing_read")
        return phrase("old.empty")

    def _tell_aside(self):
        """人在別頁時在上方說讀到第幾首；讀好了、停下來了說一聲，去看過或先不理就收走。讀不下去的 _settle 說過了"""
        total = len(self._library.plans)
        if self.isVisible() or not self.is_open:
            self._window.set_notice(_ASIDE, None)
            self._aside = ""
        elif self._task is not None:
            words = phrase("old.reading.aside", done=len(self._library.pieces), total=total) if total else phrase("old.finding")
            if self._aside == _ASIDE_READING:
                self._window.retell(_ASIDE, words)
                return
            self._aside = _ASIDE_READING
            self._window.set_notice(_ASIDE, Notice(words, (
                (phrase("old.see"), self.returned.emit), (phrase("old.stop"), self.stop_reading),
            )))
        elif self._aside == _ASIDE_READING:
            self._window.set_notice(_ASIDE, None)  # 按鈕不一樣了，換一條新的
            if self._ended is not None and not isinstance(self._ended, Stopped):
                self._aside = ""
                return
            self._aside = _ASIDE_READ
            is_stopped = self._ended is not None and (len(self._library.pieces) < total or not total)
            words = self._count_words() if is_stopped else phrase("old.read", count=len(self._library.pieces))
            self._window.set_notice(_ASIDE, Notice(words, ((phrase("old.see"), self.returned.emit),)))

    # --- 人的操作 ---

    def _check(self, key: str, on: bool):
        """勾了、拿掉了一首"""
        self._library.check(key, on)
        self.refresh()

    def _check_all(self, on: bool):
        """全勾或全不勾"""
        self._library.check_all(on, self._going)
        self.refresh()

    def _look(self, key: str):
        """按了「看這首」"""
        piece = self._library.piece(key)
        if piece is not None and key not in self._going:
            self._library.name_editions(piece, self._core.known)
            self.looking.emit(piece)

    def _order(self) -> Tuple[Any, ...]:
        """按「匯入」要放什麼，看得出跟按下去的時候一不一樣"""
        return tuple(tuple(map(tuple, each.suites)) for each in self._library.chosen(self._verdicts))

    def _import(self):
        """按了「匯入」：勾著的一次放進去，算一步；放不進去的留在清單上寫出原因"""
        chosen, core, folder = self._library.chosen(self._verdicts), self._core, self._folder
        suites, turns = [suite for each in chosen for suite in each.suites], core.turns

        def done(found: Sequence[Union[Placed, Exception]]):
            """放好了；這段時間可能按了「關閉」"""
            self._note(chosen, found, core.turns != turns, folder)
        self._window.set_notice(_FAILED, None)
        self._catalog().import_old([each.piece for each in chosen], suites, done)
        self.refresh()

    def _note(self, chosen: Sequence[Verdict], found: Sequence[Union[Placed, Exception]], is_changed: bool, folder: str):
        """放好之後：說幾首放進去了，哪幾首沒有

        Args:
            chosen: 要放的
            found: 每一首放到哪裡，或為什麼沒有（CatalogCore.import_each）
            is_changed: 譜庫改了，可以復原
            folder: 是從哪個資料夾搬的
        """
        results = iter(found)
        failed: List[OldPiece] = []
        for each in chosen:
            own = [next(results) for _suite in each.suites]
            each.piece.failure = next((result for result in own if isinstance(result, Exception)), None)
            if each.piece.failure is not None:
                failed.append(each.piece)
            self.remember(result.piece_id for result in own if isinstance(result, Placed))
        count = len(chosen) - len(failed)
        if count:
            self._window.say(
                phrase("old.done.some", count=count, failed=len(failed)) if failed else phrase("import.done.several", count=count),
                undoable=is_changed,
            )
        if failed:
            titles = tuple(phrase("import.voice.named", name=piece.title) for piece in failed[:_MOST_NAMES])
            words = phrase("old.not_placed", titles=titles) if len(failed) <= _MOST_NAMES else phrase(
                "old.not_placed.many", count=len(failed), titles=titles)
            self._window.set_notice(_FAILED, Notice(words, ((phrase("old.again"), lambda: self._read_again(folder)),), urgent=True))
        self.refresh()

    def remember(self, piece_ids) -> None:
        """這幾首是從這一頁放進去的：復原時人留在這裡

        Args:
            piece_ids: 曲目的編號
        """
        self._placed.update(piece_ids)

    def is_from_here(self, piece_id: str) -> bool:
        """這一首是從這一頁放進去的，人也還在這一頁"""
        return self.isVisible() and piece_id in self._placed

    def reason_of(self, piece: OldPiece) -> Words:
        """單獨看的這一首現在還為什麼要看一下；匯入頁自己寫得出來的那幾種、已經不必看的是空字串"""
        verdicts = self._library.verdicts(self._core.view, self._core.known)
        verdict = next((each for each in verdicts if each.piece is piece), None)
        if verdict is None or verdict.reason in _TOLD_ON_IMPORT_PAGE:
            return ""
        return "" if verdict.reason is Reason.UNSURE and any(draft.unsure for draft in piece.batch.drafts) else reason_words(verdict)

    def focus_list(self):
        """到清單，鍵盤才接得下去"""
        self._list.setFocus()
