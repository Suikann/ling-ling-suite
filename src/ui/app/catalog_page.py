# -*- coding: utf-8 -*-
"""
譜庫那一頁：左邊曲目清單一直在；右邊是打開的那一首（樂器表與看譜），或匯入頁

三欄各在自己的檔：ui/app/piece_list.py、voice_list.py、score_pane.py。這裡只管哪一首打開了、每一欄多寬，與把人選的檔
交給譜庫核心。讀寫都經 CatalogCore；會久一點的（讀檔、抄檔）在背景做，做完回到主執行緒。
"""
from typing import Any, Callable, List, Optional, TYPE_CHECKING
from PySide6.QtCore import Signal
from PySide6.QtWidgets import QHBoxLayout, QStackedWidget, QWidget
from core.catalog_import import PieceImport
from core.constants import CLOSE_WAIT_SECONDS
from core.import_draft import ImportDraft
from core.locale import Phrase, phrase
from services.catalog_core import CatalogCore
from services.local_catalog import TroubleKind
from ui.app import look
from ui.app.file_picker import FilePicker
from ui.app.import_page import ImportPage
from ui.app.messages import Notice
from ui.app.parts import Page, Text
from ui.app.piece_list import PieceList
from ui.app.score_pane import ScorePane
from ui.app.voice_list import VoiceList
from ui.background_task import BackgroundTask

if TYPE_CHECKING:
    from ui.app.window import AppWindow


class CatalogPage(QWidget):
    """譜庫"""

    _changed = Signal()  # 譜庫改了；譜庫核心在做這件事的執行緒通知，經它回到主執行緒

    def __init__(self, core: CatalogCore, window: "AppWindow", picker: FilePicker):
        """
        Args:
            core: 譜庫核心
            window: 主視窗；要跟人說的話經它的 say 與 set_notice
            picker: 系統的選檔視窗
        """
        super().__init__()
        self._core, self._window, self._picker = core, window, picker
        self._piece_id: Optional[str] = None
        self._task: Optional[BackgroundTask] = None
        self._pieces = PieceList(self._choose_files, self._choose_folder)
        self._pieces.opened.connect(self.open_piece)
        self._voices, self._score = VoiceList(), ScorePane()
        self._voices.picked.connect(self._score.show_voice)
        self._import = ImportPage(lambda title, composer: core.view.has(title, composer))
        self._import.accepted.connect(self._import_piece)
        self._import.cancelled.connect(self._leave_import)
        self._empty = Page(phrase("window.catalog"))
        self._empty.add(Text(self._trouble() if self._read_only() else phrase("window.catalog.empty"), "muted"))
        self._arrange()
        self._changed.connect(self.refresh)
        self._stop_listening = core.subscribe(self._changed.emit)
        if core.trouble is not None:
            window.set_notice("library.trouble", Notice(self._trouble(), urgent=True))
        self.refresh()

    # --- 打開哪一首 ---

    def refresh(self):
        """照現在的譜庫重寫每一欄；打開的那一首不在了就打開第一首"""
        view = self._core.view
        if self._piece_id is None or view.piece(self._piece_id) is None:
            self._piece_id = view.pieces[0].id if view.pieces else None
        self._pieces.show_pieces(view, self._piece_id)
        self._show_busy()
        self._write_piece()
        if self._right.currentWidget() is not self._import:
            self._show_piece()

    def open_piece(self, piece_id: str):
        """打開一首；正在匯入頁時離開它"""
        self._piece_id = piece_id
        self._pieces.show_open(piece_id)
        self._write_piece()
        self._show_piece()

    def _write_piece(self):
        """把打開的那一首寫上樂器表與看譜"""
        piece = self._core.view.piece(self._piece_id) if self._piece_id else None
        if piece is not None:
            self._voices.show_piece(piece)
            self._score.show_voice(self._voices.voice())

    def _show_piece(self):
        """右邊換成打開的那一首；譜庫是空的時候說一聲"""
        self._right.setCurrentWidget(self._opened if self._piece_id else self._empty)

    # --- 匯入 ---

    def _leave_import(self):
        """離開匯入頁，回到打開的那一首；焦點放到樂器表，鍵盤才接得下去"""
        self._show_piece()
        self._voices.setFocus()

    def can_import(self) -> bool:
        """現在能不能放檔案進來：譜庫改得了，也沒有正在讀或正在匯入的"""
        return not self._read_only() and self._task is None

    def take(self, paths: List[str]):
        """讀進選好或拖進來的檔案與資料夾，猜好之後打開匯入頁

        Args:
            paths: 檔案與資料夾
        """
        if paths and self.can_import():
            self._work(lambda: self._core.read_scores(paths), self._show_draft)

    def _choose_files(self):
        """「選檔案…」"""
        self.take(self._picker.scores(self._window))

    def _choose_folder(self):
        """「選資料夾…」"""
        folder = self._picker.folder(self._window)
        self.take([folder] if folder else [])

    def _show_draft(self, draft: ImportDraft):
        """讀好了：打開匯入頁，說出略過幾個；一份 PDF 都沒有時只說一聲"""
        if not draft.files:
            self._window.say(phrase("import.nothing"))
            return
        self._import.show_draft(draft)
        self._right.setCurrentWidget(self._import)
        if draft.skipped:
            self._window.say(phrase("import.skipped", count=draft.skipped))

    def _import_piece(self, chosen: PieceImport):
        """按了「匯入譜庫」：抄進譜庫，做完打開那一首"""
        def done(piece_id: str):
            """放好了"""
            self.open_piece(piece_id)
            self._voices.setFocus()
            self._window.say(phrase("import.done", title=chosen.title))
        self._import.set_busy(True)
        self._work(lambda: self._core.import_piece(chosen), done, lambda: self._right.setCurrentWidget(self._import))

    # --- 背景的事 ---

    def stop(self):
        """視窗要關了：等正在做的做完，等不到就放著；沒寫完的下次打開不會留下一半"""
        self._stop_listening()
        if self._task is not None:
            self._task.wait(CLOSE_WAIT_SECONDS)
            self._task.abandon()

    def _work(self, work: Callable[[], Any], done: Callable[[Any], Any], failed: Callable[[], Any] = lambda: None):
        """在背景做一件事；沒做成時在上方說原因，做成了就收走

        Args:
            work: 要做的事
            done: 做成之後以它的回傳值呼叫
            failed: 沒做成之後呼叫
        """
        task = self._task = BackgroundTask(lambda _should_cancel, _report: work(), self)

        def settle(notice: Optional[Notice]):
            """做完了，可以做下一件"""
            self._task = None
            task.deleteLater()
            self._import.set_busy(False)
            self._show_busy()
            self._window.set_notice("import.failed", notice)
        task.finished.connect(lambda result: (settle(None), done(result)))
        task.failed.connect(lambda error: (settle(Notice(phrase("import.failed", error=error), urgent=True)), failed()))
        task.start()
        self._show_busy()

    def _show_busy(self):
        """「匯入」按不按得下去"""
        reading = self._task is not None and self._right.currentWidget() is not self._import
        self._pieces.set_import(self.can_import(), reading)

    # --- 譜庫打不開 ---

    def _read_only(self) -> bool:
        """這次不能改譜庫"""
        return self._core.trouble is not None and self._core.trouble.read_only

    def _trouble(self) -> Phrase:
        """打開譜庫時出了什麼事；有事時才呼叫"""
        trouble = self._core.trouble
        return {
            TroubleKind.SET_ASIDE: phrase("library.trouble.set_aside", path=trouble.path),
            TroubleKind.NEWER: phrase("library.trouble.newer"),
            TroubleKind.UNREADABLE: phrase("library.trouble.unreadable", error=trouble.error),
        }[trouble.kind]

    # --- 版面 ---

    def _arrange(self):
        """曲目清單在左；右邊是樂器表與看譜、匯入頁，或還沒有曲目"""
        self._opened, sides = QWidget(), QHBoxLayout()
        sides.setContentsMargins(0, 0, 0, 0)
        sides.setSpacing(0)
        sides.addWidget(self._voices)
        sides.addWidget(self._score, 1)
        self._opened.setLayout(sides)
        self._right = QStackedWidget()
        for page in (self._empty, self._opened, self._import):
            self._right.addWidget(page)
        whole = QHBoxLayout()
        whole.setContentsMargins(0, 0, 0, 0)
        whole.setSpacing(0)
        whole.addWidget(self._pieces)
        whole.addWidget(self._right, 1)
        self.setLayout(whole)

    def resizeEvent(self, event):
        """看譜分不到 VIEW_ROOM 時，前兩欄變窄"""
        super().resizeEvent(event)
        narrow = self.width() - look.LIST_WIDTH - look.SHEET_WIDTH < look.VIEW_ROOM
        self._pieces.setFixedWidth(look.LIST_NARROW if narrow else look.LIST_WIDTH)
        self._voices.setFixedWidth(look.SHEET_NARROW if narrow else look.SHEET_WIDTH)
