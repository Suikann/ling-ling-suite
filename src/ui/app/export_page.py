# -*- coding: utf-8 -*-
"""
匯出：勾要哪幾份、選資料夾，寫出去；整頁，從看譜上方或演出的「更多」進來，做完回到來的地方

看資料夾、寫檔都在背景（CatalogCore.exporter）。換到別頁照樣寫，上方說寫到第幾份；全部寫好在下方說一聲，附「打開資料夾」。有沒寫好的留在
這一頁：清單寫出哪幾份好了、哪幾份沒有，按鈕接著匯出剩下的。人按下去之後譜庫怎麼改，寫出來的都是那時看到的。

第二排的右邊是借給誰（ui/app/borrower_bar.py）：填了的，寫好的那幾份在寫檔的那一條記成外借（services/handover.py），停下來、寫到一半沒有
空間、關視窗都只記真的寫出去的。整場的填了之後，不可外借的那幾首就勾不了。

使用範例：
    page = ExportPage(catalogs, window, picker, opener)
    page.open_piece(piece_id, edition_id, part_id)     # 先勾正在看的那一份
    page.open_concert(concert_id)                      # 先全勾
"""
import os
from enum import Enum
from types import MappingProxyType
from typing import TYPE_CHECKING, Callable, Collection, Dict, List, Mapping, Optional, Set, Tuple

from PySide6.QtCore import QTimer, Qt, Signal
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QWidget

from core.catalog_view import CatalogView
from core.constants import CLOSE_WAIT_SECONDS
from core.disk_words import why_not_stored
from core.loans import given_from
from core.locale import Phrase, phrase
from core.score_export import (
    ExportItem, ExportList, ExportScore, Folders, all_gone, concert_export, free_names, piece_export, still_there, still_to_write,
)
from services.catalogs import Catalogs
from services.exporter import ExportReport, FolderProblem, NamesChanged, NotWritten, Written
from services.external_opener import ExternalOpener
from services.handover import Handover
from ui.app import look
from ui.app.borrower_bar import BorrowerBar
from ui.app.export_list import ExportRows, Outcome, failure_words, is_able
from ui.app.file_picker import FilePicker
from ui.app.messages import Notice
from ui.app.place_menus import edition_words
from ui.app.parts import PushButton, ShortText, Text, Words, band, beside, column, panel, row
from ui.app.seen import Seen
from ui.background_task import BackgroundTask

if TYPE_CHECKING:
    from ui.app.window import AppWindow

# 上方提示的鍵：在別頁時說寫到第幾份，沒有寫好的，匯出到一半要關視窗，沒有記下借給誰
_ASIDE, _FAILED, _CLOSING, _OWED = "export.aside", "export.failed", "export.closing", "export.owed"
_CLOSED = "export.closed"  # 資料夾裡有不可外借的
# 寫的時候最多多久重寫一次清單（毫秒）
_REWRITE_EVERY = 100


class _Closing(Enum):
    """匯出到一半，人要關視窗沒有"""
    NO = "no"
    ASKED = "asked"          # 按了關閉，問過要不要等
    WHEN_DONE = "when_done"  # 選了做完再關


class ExportPage(QWidget):
    """匯出的那一頁"""

    left = Signal()      # 不匯出了，或都寫好了：回到來的地方
    returned = Signal()  # 從別頁的上方提示要到這一頁來

    def __init__(self, catalogs: Catalogs, window: "AppWindow", picker: FilePicker, opener: ExternalOpener):
        """
        Args:
            catalogs: 這台電腦上的譜庫
            window: 主視窗：在下方說一句、在上方提示
            picker: 系統的選檔視窗
            opener: 打開資料夾
        """
        super().__init__()
        self._catalogs, self._window, self._picker, self._opener = catalogs, window, picker, opener
        self._what: Callable[[CatalogView], Optional[ExportList]] = lambda _view: None  # 在匯出什麼
        self._view: Optional[CatalogView] = None       # 清單是照哪一份檢視寫的
        self._list: Optional[ExportList] = None        # 清單現在寫的；沒有打開時為 None
        self._ticked: Set[str] = set()                 # 勾了哪幾列（ExportItem 的 key）
        self._put_aside: Set[str] = set()              # 填了借給誰才拿掉的；不借了就勾回來
        self._handover: Optional[Handover] = None      # 這一次匯出給出去的
        self._owing: List[Handover] = []               # 沒有記成的
        self._folder = ""                              # 匯出到哪裡；還沒選時是空字串，下次匯出沿用
        self._there: Dict[Folders, List[str]] = {}     # 看過的資料夾：每一層裡有什麼
        self._names: Mapping[ExportScore, str] = {}    # 畫面寫的：每一份會存成什麼名稱；正在寫的時候不動
        self._written: Dict[ExportScore, str] = {}     # 打開之後寫在這個資料夾裡的，實際叫什麼
        self._report: Optional[ExportReport] = None    # 上一次沒有全部寫好的結果；都寫好了、還沒寫過時為 None
        self._problem: Optional[Exception] = None      # 選的資料夾為什麼用不了
        self._wanted: List[ExportScore] = []           # 正在寫，或上一次要寫的
        self._count = 0                                # 正在寫的寫好幾份了
        self._looking: Optional[BackgroundTask] = None
        self._writing: Optional[BackgroundTask] = None
        self._closed: Dict[str, Dict[ExportScore, str]] = {}  # 上方說著的，資料夾裡不可外借的：曲名 → 每一份實際叫什麼
        self._closed_in = "", ""                       # 在選的哪個資料夾，「打開資料夾」打開哪裡；離開這一頁之後還說著
        # 都寫好了、還沒跟人說的：說什麼，打開哪個資料夾，那一次給出去的
        self._untold: Optional[Tuple[Words, str, Handover]] = None
        self._closing = _Closing.NO
        self._later = QTimer(self, singleShot=True, interval=_REWRITE_EVERY)
        self._later.timeout.connect(self._write)
        self._title = ShortText("", "title", look.TITLE_LEAST)
        self._cancel = PushButton(phrase("export.cancel"), self._leave)
        self._accept = PushButton(phrase("export.accept"), self._export, "main")
        self._accept.watch(self._seen)
        self._where = ShortText("", "muted", elide=Qt.ElideMiddle)
        self._where.setMaximumWidth(look.PATH_WIDTH)
        self._choose_button = PushButton(phrase("export.choose"), self._change_folder)
        self._rows = ExportRows()
        self._rows.checked.connect(self._check)
        self._borrower = BorrowerBar(lambda: catalogs.core.view.loans.borrowers)
        self._borrower.changed.connect(self._lend)
        line = row(Text(phrase("export.to"), "muted"), self._where, self._choose_button, self._borrower, margin=look.PAD)
        line.setStretch(3, 1)
        target = panel("base", line)
        target.setFixedHeight(look.TARGET_ROW)
        body = column(0, (0, look.GAP, 0, 0))
        body.addWidget(self._rows)
        whole = column()
        whole.addWidget(band(self._title, None, self._cancel, self._accept))
        whole.addWidget(target)
        whole.addWidget(panel("canvas", body), 1)
        self.setLayout(whole)

    # --- 打開 ---

    @property
    def is_busy(self) -> bool:
        """正在寫"""
        return self._writing is not None

    def open_piece(self, piece_id: str, edition_id: str, part_id: str) -> bool:
        """匯出一首：先勾正在看的那一份

        Args:
            piece_id: 哪一首
            edition_id: 哪個版本
            part_id: 正在看樂器表的哪一列；缺譜的一份都不勾

        Returns:
            打開了；上一次的還沒寫完時留在那一個，已經說了，也是 True。那一首已經不在時是 False
        """
        return self._open(lambda view: piece_export(view, piece_id, edition_id), part_id)

    def open_concert(self, concert_id: str) -> bool:
        """匯出整場：先全勾；回傳同 open_piece"""
        return self._open(lambda view: concert_export(view, concert_id))

    def _open(self, what: Callable[[CatalogView], Optional[ExportList]], part_id: Optional[str] = None) -> bool:
        """開始匯出另一件

        Args:
            what: 有哪些
            part_id: 只先勾哪一列；省略時全勾
        """
        if self.is_busy:
            self._window.say(phrase("export.busy", title=self._name))
            return True
        view = self._catalogs.core.view
        found = what(view)
        if found is None:
            return False
        self.reset()
        self._tell_closed({})
        self._what, self._view, self._list, self._handover = what, view, found, Handover(self._catalogs.core)
        able = self._able()
        self._ticked = able if part_id is None else able & {part_id}
        self._write()
        self._look(is_opening=True)
        self._rows.scrollToTop()
        self._rows.go_to(next(iter(self._ticked), None) if part_id is not None else None)
        return True

    def reset(self):
        """在匯出的那一件不留了；選過的資料夾下次還是它。已經給了人的，資料夾裡有不可外借的還說著，到拿掉、人先不理或下一次匯出"""
        if self._handover is not None and not self._handover.is_given:
            self._tell_closed({})
        self._list, self._view, self._ticked, self._put_aside, self._handover = None, None, set(), set(), None
        self._there, self._names, self._written, self._report, self._problem = {}, {}, {}, None, None
        self._borrower.clear()
        for key in (_ASIDE, _FAILED):
            self._window.set_notice(key, None)

    def focus_list(self):
        """到清單，鍵盤才接得下去"""
        self._rows.setFocus()

    # --- 現在的樣子 ---

    def refresh(self):
        """譜庫改了：照現在的重寫；正在寫的時候不動，寫的是按下去時看到的。那一首、那一場不在了就回去，說一聲"""
        view = self._catalogs.core.view
        if self._list is None or self.is_busy or view is self._view:
            return
        self._view, found = view, self._what(view)
        if found is None:
            name, is_here = self._name, self.isVisible()
            self.reset()
            if is_here:
                self._window.say(phrase("export.gone", title=name))
                self.left.emit()
        elif found != self._list:
            self._list = found
            self._drop_unable()
            self._write()
            self._look()

    @property
    def _name(self) -> Words:
        """在匯出什麼：曲名，或演出名稱"""
        return self._list.title or phrase("concerts.unnamed") if self._list else ""

    def _shown(self) -> Dict[ExportScore, str]:
        """清單上的每一份，依先後，與畫面寫的會存成什麼名稱"""
        scores = (score for item in self._list.items for score in item.scores) if self._list else ()
        return {score: self._names.get(score, score.name) for score in scores}

    def _chosen(self) -> List[ExportScore]:
        """按下去要寫哪幾份"""
        ticked = (item for item in self._list.items if item.key in self._ticked) if self._list else ()
        return list(dict.fromkeys(score for item in ticked for score in still_to_write(item, self._written)))

    def _write(self):
        """重寫標題、按鈕與清單；勾選、資料夾變了，會存成什麼名稱也在這裡重算"""
        if self._list is None:
            return
        chosen, report = self._chosen(), self._report
        count = len(chosen)
        if not self.is_busy:
            self._names = free_names(chosen, self._there, [score for item in self._list.items for score in item.scores])
        edition = self._list.edition
        self._title.set_words(beside(phrase("export.title", title=self._name), edition_words(edition) if edition else ""))
        self._cancel.set_words(phrase("export.stop" if self.is_busy else "export.cancel"))
        if self.is_busy:
            self._accept.set_words(phrase("export.writing", done=self._count, total=len(self._wanted)))
        elif count:
            self._accept.set_words(phrase("export.accept.count" if self._folder else "export.accept.choose", count=count))
        else:
            self._accept.set_words(phrase("export.accept"))
        self._accept.setEnabled(bool(count) and not self.is_busy)
        self._where.set_words(self._folder or phrase("export.no_folder"))
        self._choose_button.set_words(phrase("export.change" if self._folder else "export.choose"))
        self._choose_button.setEnabled(not self.is_busy)
        outcome = Outcome(self._written, self._left(), report.failed if report else {})
        self._borrower.show_note(self._list.loan, self.is_busy)
        self._rows.show_list(self._list, self._ticked, self._names, outcome, self._is_lending)
        self._tell_closed(self._closed_written(), self._there)

    def _left(self) -> List[ExportScore]:
        """上一次沒有寫好的；人自己停下來的只算寫不出去的"""
        report = self._report
        if report is None:
            return []
        return list(report.failed) if report.is_stopped else [score for score in self._wanted if score not in report.written]

    def _seen(self) -> Seen:
        """人看到的：有哪些、勾了什麼、會存成什麼名稱、匯出到哪裡、借給誰"""
        def now():
            """現在的；譜庫可能剛改、畫面還沒重寫"""
            return self._what(self._catalogs.core.view), frozenset(self._ticked), self._shown(), self._folder, self._borrower.borrower

        def changed(_now):
            """換過了：寫上現在的，看過再按"""
            self._window.say(phrase("export.changed"))
            self.refresh()
        return Seen((self._list, frozenset(self._ticked), self._shown(), self._folder, self._borrower.borrower), now, changed)

    # --- 借給誰 ---

    @property
    def _is_lending(self) -> bool:
        """填了借給誰"""
        return bool(self._borrower.borrower)

    def _able(self) -> Set[str]:
        """現在勾得了的每一列（key）"""
        return {item.key for item in self._list.items if is_able(item, self._is_lending)}

    def _lend(self):
        """改了借給誰"""
        if self._list is not None and not self.is_busy:
            self._drop_unable()
            self._write()

    def _drop_unable(self):
        """勾不了的拿掉；只因為要借給別團才勾不了的先記著，不借了就勾回來"""
        able = self._able()
        if self._is_lending:
            self._put_aside |= {item.key for item in self._list.items if item.scores} & self._ticked - able
        else:
            self._ticked |= self._put_aside
            self._put_aside = set()
        self._ticked &= able

    def _closed_items(self) -> List[ExportItem]:
        """要借給別團時，不可外借的那幾列：填名字之前可能已經寫進資料夾"""
        return [item for item in self._list.items if item.scores and not is_able(item, True)] if self._is_lending else []

    def _closed_written(self) -> Dict[str, Dict[ExportScore, str]]:
        """不可外借、已經寫好的：曲名 → 每一份實際叫什麼；同名的（同一首的兩個版本）合在一起"""
        found: Dict[str, Dict[ExportScore, str]] = {}
        for item in self._closed_items():
            found.setdefault(item.title, {}).update({score: self._written[score] for score in item.scores if score in self._written})
        return found

    def _tell_closed(
        self, written: Mapping[str, Dict[ExportScore, str]], there: Mapping[Folders, Collection[str]] = MappingProxyType({}),
    ):
        """在上方說資料夾裡有不可外借的，附「打開資料夾」；說的還是同樣那幾首時不動它，人先不理的不再提

        Args:
            written: 不可外借、寫好的；沒有了、不必說了的是空的
            there: 那個資料夾裡現在有什麼；已經拿掉的不說
        """
        found = {title: scores for title, scores in written.items() if still_there(scores, there)}
        is_same, self._closed = found.keys() == self._closed.keys(), found
        if is_same:
            return
        if self._list is not None:
            self._closed_in = self._folder, self._to_open
        _folder, shown = self._closed_in
        self._window.set_notice(_CLOSED, Notice(
            phrase("export.closed_there", names=tuple(phrase("export.closed_there.name", title=title) for title in found)),
            ((phrase("export.open_folder"), lambda: self._open_folder(shown)),), urgent=True,
        ) if found else None)

    def _look_at_closed(self):
        """這一頁已經離開了、還說著資料夾裡有不可外借的：在背景再看一次，拿掉了的不再說；看不到那個資料夾時照樣說著"""
        (folder, _shown), closed, exporter = self._closed_in, self._closed, self._catalogs.core.exporter
        scores = [score for written in closed.values() for score in written]
        self._stop_looking()
        task = self._looking = BackgroundTask(lambda _should_stop, _report: exporter.there(folder, scores), self)

        def finished(there: Dict[Folders, List[str]]):
            """知道還在不在了"""
            self._stop_looking()
            self._tell_closed(closed, there)
        task.finished.connect(finished)
        task.failed.connect(lambda _message: self._stop_looking())
        task.start()

    def _tell_owed(self):
        """寫好了、卻沒有記下借給誰的：在上方說原因，再記一次"""
        self._owing = [each for each in self._owing if each.owed]
        if not self._owing:
            self._window.set_notice(_OWED, None)
            return
        error = self._owing[-1].error
        self._window.set_notice(_OWED, Notice(
            phrase("loans.not_recorded", names=self._owed_names(), why=why_not_stored(error) if isinstance(error, OSError) else str(error)),
            ((phrase("loans.record_again"), self._record_again), (phrase("loans.forget"), self._forget)), urgent=True,
        ))

    def _owed_names(self) -> Tuple[Phrase, ...]:
        """沒有記下的是借給誰的"""
        return tuple(phrase("elsewhere.text", text=name) for name in dict.fromkeys(name for each in self._owing for name in each.owed))

    def _record_again(self):
        """按了「再記一次」"""
        core, names = self._catalogs.core, self._owed_names()
        with core.one_step():  # 說的是一句，復原也是一次
            is_done = all([each.give() for each in self._owing])
        if is_done:
            self._window.say(phrase("loans.added", name=names), undoable=self._owing[-1].is_last_of(core))
        self._tell_owed()

    def _forget(self):
        """按了「不記了」"""
        for each in self._owing:
            each.forget()
        self._tell_owed()

    def may_switch(self) -> bool:
        """現在能不能換另一個譜庫：正在寫時先不換；借給誰沒有記成的再試一次，還是不行就不換，換了就記不進原本的那一個。在下方說"""
        if self.is_busy:
            self._window.say(phrase("export.switch"))
            return False
        for each in self._owing:
            each.give()
        self._window.set_notice(_OWED, None)  # 人先不理的，這時再提一次
        self._tell_owed()
        if self._owing:
            self._window.say(phrase("loans.switch", names=self._owed_names()))
        return not self._owing

    # --- 勾選與資料夾 ---

    def _check(self, keys: Tuple[str, ...], on: bool):
        """勾了、拿掉了幾列；正在寫的時候不動"""
        if not self.is_busy:
            self._ticked = self._ticked | set(keys) if on else self._ticked - set(keys)
            self._write()

    def _change_folder(self):
        """按了「選資料夾」「換資料夾」"""
        if self._choose():
            self._look(is_chosen=True)

    def _choose(self) -> bool:
        """打開系統的選資料夾視窗；按了取消時照舊，回傳 False。換了一個資料夾就從頭算：寫在原本那個的不在這裡"""
        folder = self._picker.export_folder(self._window, self._folder)
        if folder:
            folder = os.path.abspath(folder)
            if folder != self._folder:
                self._start_over()
            self._folder, self._there, self._problem = folder, {}, None
            self._write()
            self._tell()
        return bool(folder)

    def _start_over(self):
        """已經寫好的都不算，連同勾回來"""
        self._ticked |= {item.key for item in self._done_items()}
        self._written, self._report = {}, None
        self._drop_unable()

    def _done_items(self) -> List[ExportItem]:
        """每一份都寫好了的那幾列"""
        return [item for item in self._list.items if item.scores and self._written.keys() >= set(item.scores)]

    @property
    def _folder_name(self) -> str:
        """選的資料夾叫什麼；整個磁碟的是它的路徑"""
        return os.path.basename(self._folder) or self._folder

    def look_again(self):
        """切回視窗了：人可能在檔案總管動過那個資料夾；離開這一頁之後，上方還說著裡面有不可外借的也要看"""
        if self.is_busy:
            return
        if self._list is None and self._closed:
            self._look_at_closed()
        elif self.isVisible() or self._closed:
            self._look()

    def _look(self, is_chosen: bool = False, is_opening: bool = False):
        """在背景看資料夾裡有什麼，寫出會存成什麼名稱；又看一次時，上一次的不算。看不到時資料夾照樣寫著，隨身碟接回去再按一次就好

        Args:
            is_chosen: 人剛選的：用不了時說原因
            is_opening: 剛打開這一頁：上次選的不見了就是還沒選，不說什麼
        """
        self._stop_looking()
        if not self._folder or self._list is None:
            return
        folder, scores, exporter = self._folder, [*self._shown(), *self._written], self._catalogs.core.exporter
        task = self._looking = BackgroundTask(lambda _should_stop, _report: exporter.there(folder, scores), self)

        def finished(there: Dict[Folders, List[str]]):
            """知道會存成什麼名稱了"""
            self._stop_looking()
            self._take_there(there)
            self._problem = None
            self._write()
            self._tell()

        def failed(_message: str):
            """看不到裡面"""
            self._stop_looking()
            if is_chosen:
                self._problem = task.error
            if is_opening:
                self._folder = ""
            self._write()
            self._tell()
        task.finished.connect(finished)
        task.failed.connect(failed)
        task.start()

    def _stop_looking(self):
        """看好了，或不必看了"""
        if self._looking is not None:
            self._looking.abandon()
            self._looking.deleteLater()
            self._looking = None

    def _take_there(self, there: Dict[Folders, List[str]]) -> bool:
        """記下資料夾裡現在有什麼；之前寫好的一份都不在了就從頭算，回傳 True：同一個路徑換了一支隨身碟"""
        self._there, is_other = there, all_gone(self._written, there)
        if is_other:
            self._start_over()
        return is_other

    # --- 寫 ---

    def _export(self):
        """按了「匯出」；還沒選資料夾的先選，選的時候背後可能換了內容"""
        if not self._folder:
            seen = Seen(self._list, lambda: self._what(self._catalogs.core.view), lambda _now: self._window.say(phrase("export.changed")))
            if self._choose():
                seen.only(self._start)()
        else:
            self._start()

    def _start(self):
        """在背景寫；會存成的名稱跟畫面寫的不一樣時一份都不寫，給人看過再按"""
        folder, wanted, shown, exporter = self._folder, self._chosen(), self._shown(), self._catalogs.core.exporter
        before, earlier = (self._wanted, self._report), dict(self._written)
        self._stop_looking()
        self._wanted, self._count, self._report, self._problem = wanted, 0, None, None
        borrower, handover = self._borrower.borrower, self._handover
        given = given_from(self._view, [score.part_id for score in (*earlier, *wanted)])
        closed = {score for item in self._closed_items() for score in item.scores}  # 填名字之前寫好的，要拿掉，不算給出去的
        before_named = [score for score in earlier if score not in closed]

        def write(should_stop: Callable[[], bool], tell: Callable[[Written], None]) -> ExportReport:
            """寫檔；寫好的不管怎麼停下來都記成外借，連同視窗關了的"""
            written: List[ExportScore] = []

            def told(one: Written):
                """寫好了一份"""
                written.append(one.score)
                tell(one)
            try:
                return exporter.write(folder, wanted, shown, should_stop, told, earlier)
            finally:
                handover.give(borrower, *(
                    [given[score.part_id] for score in scores if score.part_id in given] for scores in (written, before_named)
                ))
        task = self._writing = BackgroundTask(write, self)
        task.progressed.connect(self._take)
        task.finished.connect(lambda report: self._settle(report, shown))
        task.failed.connect(lambda _message: self._give_up(task.error, before))
        task.start()
        self._write()
        self._tell()
        self.focus_list()

    def _take(self, one: Written):
        """寫好了一份"""
        self._written[one.score] = one.name
        self._there.setdefault(one.score.folders, []).append(one.name)
        self._count += 1
        if not self._later.isActive():
            self._later.start()
        self._tell()

    def _end(self) -> bool:
        """寫完了，或沒有寫成；回傳人選了「做完再關」"""
        self._writing.deleteLater()
        closing, self._writing, self._closing = self._closing, None, _Closing.NO
        if self._handover.owed and self._handover not in self._owing:
            self._owing.append(self._handover)
        self._tell_owed()
        self._later.stop()
        for key in (_CLOSING, _ASIDE):
            self._window.set_notice(key, None)
        return closing is _Closing.WHEN_DONE

    def _settle(self, report: ExportReport, shown: Mapping[ExportScore, str]):
        """寫完了：都寫好的回到來的地方；有沒寫好的留在這一頁，寫出是哪幾份、為什麼

        Args:
            report: 結果
            shown: 按下去時畫面寫的名稱
        """
        closes = self._end()
        if len(report.written) == len(self._wanted):
            self._finish(report, shown)
            if closes:
                self._window.close_when_sent()
            return
        self._report = report
        self._ticked -= {item.key for item in self._done_items()}
        if report.is_stopped:
            count = len(self._written)
            self._window.say(beside(
                phrase("export.stopped", count=count) if count else phrase("export.stopped.none"), self._recorded_words(report),
            ), undoable=self._handover.is_last_of(self._catalogs.core))
        elif self._recorded_words(report):
            self._window.say(self._recorded_words(report), undoable=self._handover.is_last_of(self._catalogs.core))
        self._write()
        self._tell()
        self.refresh()
        if report.halted is None or report.halted.why is not NotWritten.GONE:  # 拔掉的隨身碟，路徑可能還在、裡面是空的
            self._look()

    def _give_up(self, error: Exception, before: Tuple[List[ExportScore], Optional[ExportReport]]):
        """一份都沒有寫：會存成的名稱變了，或資料夾用不了

        Args:
            error: 為什麼
            before: 按下去之前，上一次要寫的與它的結果：那幾份還是沒有寫
        """
        self._end()
        self._wanted, self._report = before
        if isinstance(error, NamesChanged):
            self._window.say(phrase("export.other_folder" if self._take_there(error.there) else "export.look_first"))
            self._look()  # 沒有勾的那幾列的資料夾還沒看
        else:
            self._problem = error
        self._write()
        self._tell()
        self.refresh()

    def _finish(self, report: ExportReport, shown: Mapping[ExportScore, str]):
        """都寫好了：說資料夾裡一共幾份，連同之前寫好、這次接著寫的；寫的那一刻又有同名的，說實際存成什麼"""
        others = [name for score, name in report.written.items() if name != shown[score]]
        words = beside(
            phrase("export.done", count=len(self._written)), self._recorded_words(report),
            phrase("export.done.other", name=others[0]) if others else "",
        )
        self._untold = words, self._to_open, self._handover
        is_here = self.isVisible()
        self.reset()
        if is_here:
            self.left.emit()
        self.tell_done()

    def _recorded_words(self, report: ExportReport) -> Words:
        """順便記了借給誰；自己用的、這次一份都沒寫、沒記成的不說"""
        is_told = self._is_lending and report.written and not self._handover.owed
        return phrase("loans.added", name=self._borrower.borrower) if is_told else ""

    def tell_done(self):
        """在下方說寫好了，附「打開資料夾」，記了借給誰的還有「復原」；正說著的那句附著「復原」時等它說完，由主視窗再叫一次"""
        if self._untold is not None and not self._window.is_offering:
            (words, folder, handover), self._untold = self._untold, None
            self._window.say(
                words, undoable=handover.is_last_of(self._catalogs.core),
                action=(phrase("export.open_folder"), lambda: self._open_folder(folder)),
            )

    @property
    def _to_open(self) -> str:
        """「打開資料夾」打開哪裡：整場的是它自己那一層"""
        return os.path.join(self._folder, self._list.folder) if self._list is not None and self._list.folder else self._folder

    def _open_folder(self, folder: str):
        """打開寫好的資料夾"""
        if not self._opener.open(folder):
            self._window.say(phrase("export.cannot_open", folder=folder))

    # --- 上方說的 ---

    def showEvent(self, event):
        """人來了：看得到寫到哪裡，上方不重複"""
        super().showEvent(event)
        self._tell()

    def hideEvent(self, event):
        """人去別頁了：還在寫、有沒寫好的由上方接著說，其他的不留；視窗縮到工作列不算"""
        super().hideEvent(event)
        if event.spontaneous():
            return
        if self.is_busy or self._left():
            self._tell()
        else:
            self.reset()

    def _tell(self):
        """人在別頁時說寫到第幾份；資料夾用不了、有沒寫好的，人在哪一頁都說為什麼，解決了就收走"""
        see = () if self.isVisible() else ((phrase("export.see"), self.returned.emit),)
        self._window.set_notice(_ASIDE, Notice(
            phrase("export.writing.aside", title=self._name, done=self._count, total=len(self._wanted)),
            (*see, (phrase("export.stop"), self._stop_writing)),
        ) if see and self.is_busy else None)
        words = self._no_way_words() if self._problem else self._left_words() if self._left() else None
        self._window.set_notice(_FAILED, Notice(words, see, urgent=True) if words else None)

    def _no_way_words(self) -> Phrase:
        """選的資料夾為什麼用不了"""
        error = self._problem
        return phrase("export.no_way", why=failure_words(error.failure, self._folder_name) if isinstance(error, FolderProblem) else str(error))

    def _left_words(self) -> Phrase:
        """幾份寫好了、幾份沒有，為什麼；原因不只一種時寫在清單上"""
        report, left = self._report, len(self._left())
        failures = {failure.why: failure for failure in (*report.failed.values(), *filter(None, [report.halted]))}
        why = failure_words(next(iter(failures.values())), self._folder_name) if len(failures) == 1 else phrase("export.why.several")
        if not self._written:
            return phrase("export.none", title=self._name, why=why)
        return phrase("export.partly", title=self._name, done=len(self._written), left=left, why=why)

    # --- 停下來、離開、關視窗 ---

    def _leave(self):
        """按了「取消」，或寫到一半的「停下來」"""
        if self.is_busy:
            self._stop_writing()
        else:
            self.reset()
            self.left.emit()

    def _stop_writing(self):
        """寫好的留著，正在寫的那一份寫完就停"""
        if self._writing is not None:
            self._writing.cancel()

    def may_close(self) -> bool:
        """視窗現在能不能關：正在寫時先留著，寫出來讓人選；再按一次關閉就直接關。系統要關機時不擋"""
        if not self.is_busy or self._closing is not _Closing.NO or QGuiApplication.instance().isSavingSession():
            return True
        self._closing = _Closing.ASKED
        self._window.set_notice(_CLOSING, Notice(phrase("export.closing", title=self._name), (
            (phrase("import.closing.wait"), self._close_when_done), (phrase("import.closing.now"), self._window.close),
        ), urgent=True, dismissed=self._stay))
        return False

    def _close_when_done(self):
        """選了「做完再關」"""
        self._closing = _Closing.WHEN_DONE
        self._window.set_notice(_CLOSING, Notice(
            phrase("export.closing.waiting", title=self._name), ((phrase("import.closing.now"), self._window.close),),
            dismissed=self._stay,
        ))

    def _stay(self):
        """按了「先不理」：不關了，下次要關再說一次"""
        self._closing = _Closing.NO

    def stop(self):
        """視窗關了：正在寫的那一份寫完就停，不留寫到一半的"""
        self._stop_looking()
        task = self._writing
        if task is not None:
            task.cancel()
            task.abandon()
            task.wait(CLOSE_WAIT_SECONDS)
        for each in dict.fromkeys(filter(None, (*self._owing, self._handover))):  # 沒有記成的最後再試一次
            each.give()
