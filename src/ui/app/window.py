# -*- coding: utf-8 -*-
"""
新的主視窗：最左邊固定一欄，右邊是譜庫、演出或設定其中一頁

其他都是主視窗裡的一頁，不另開對話框（系統的選檔視窗除外）。每一頁經這裡跟人說話：需要人決定、沒做成的事放在上方
（set_notice），做完的事在下方說一句（say）。取代 ui/main_window.py 之前，以啟動參數 --new-window 打開。

使用範例：
    from ui.app.window import AppWindow
    window = AppWindow(preferences, catalogs)
    window.open_centered(QGuiApplication.primaryScreen().availableGeometry())
    window.say(phrase("google.signed_in.done"))
"""
from dataclasses import replace
from enum import Enum
from functools import partial
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple, TypeVar
from PySide6.QtCore import QCoreApplication, QEvent, QRect, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QGuiApplication, QKeySequence, QShortcut
from PySide6.QtWidgets import QApplication, QHBoxLayout, QLineEdit, QMainWindow, QStackedWidget, QWidget
from core.constants import (
    APPEARANCE_MODE_KEY, CONCERT_LIST_FOLDED_KEY, DEFAULT_PREFERENCES, LANGUAGE_KEY, PIECE_LIST_FOLDED_KEY, WINDOW_MAXIMIZED_KEY,
    WINDOW_SIZE_KEY,
    AppearanceMode,
)
from core.catalog_import import Placed
from core.catalog_models import FoundCatalog
from core.catalog_scores import ScorePlace
from core.catalog_status import StatusKind, Why
from core.catalog_steps import Area, Spot
from core.catalog_take_back import ThrownEntry
from core.disk_words import why_not_stored
from core.import_draft import ImportBatch
from core.locale import Phrase, phrase, set_locale, t
from core.old_library import OldPiece
from core.piece_info import InfoField
from services.catalog_core import Travelled
from services.catalogs import Catalogs
from services.external_opener import ExternalOpener
from services.page_drawer import PageDrawer
from services.squeezer import Squeezer
from services.preferences_service import PreferencesService
from ui.app import look
from ui.app.account_card import AccountCard
from ui.app.arrival_desk import kept_words
from ui.app.catalog_page import CatalogPage
from ui.app.concerts_page import ConcertsPage
from ui.app.elsewhere_page import ElsewherePage
from ui.app.elsewhere_page import notice as elsewhere_notice
from ui.app.export_page import ExportPage
from ui.app.file_picker import FilePicker
from ui.app.focus_outline import FocusOutline
from ui.app.huaxia_sign_in import HuaXiaSignIn
from ui.app.instrument_card import InstrumentCard
from ui.app.just_turned import JustTurned
from ui.app.landing import Landing
from ui.app.leaving import Leaving
from ui.app.libraries_page import LibrariesPage
from ui.app.library_card import LibraryCard
from ui.app.messages import Notice, NoticeBar, Toast, left_words
from ui.app.naming_card import NamingCard
from ui.app.old_library_page import OldLibraryPage
from ui.app.parts import Field, RailButton, Words, beside, column, panel
from ui.app.publish_watch import PublishWatch
from ui.app.settings_page import SettingsPage
from ui.app.sign_in import SignIn
from ui.app.status_panel import StatusButton, StatusPanel
from ui.app.switching import Switching
from ui.app.system_appearance import SystemAppearance
from ui.app.thrown_card import ThrownCard

# 視窗最小縮到這麼小；螢幕更小時跟著螢幕
_MINIMUM_SIZE = QSize(900, 600)
# 關閉時，正在抄的那幾份最多等幾秒；抄到一半的下次重抄，不必等很久
_LAST_JOBS_SECONDS = 3
# 上方提示的鍵：登入過期、等人在瀏覽器登入、別處改了什麼
_EXPIRED, _WAITING, _ELSEWHERE, _TYPED = "google.expired", "google.waiting", "elsewhere", "typed"
# 登入過期排在別處改了什麼的前面
_EXPIRED_RANK = 10

# 上方提示的鍵：改的沒有寫進這台電腦，沒登入時整理的放在別的譜庫
_NOT_STORED, _KEPT = "library.not_stored", "arrivals.kept"
T = TypeVar("T")


class Place(Enum):
    """最左欄可以去的地方；值是圖示的名稱（ui/app/icons.py）"""
    CATALOG = "catalog"
    PERFORMANCES = "performances"
    SETTINGS = "settings"


class AppWindow(QMainWindow):
    """新的主視窗"""

    _catalogs_changed = Signal()  # 譜庫的狀態變了；在哪個執行緒通知不一定，經它回到主執行緒

    def __init__(
        self, preferences: PreferencesService, catalogs: Catalogs, system: Optional[SystemAppearance] = None,
        picker: Optional[FilePicker] = None, squeezer: Optional[Squeezer] = None, opener: Optional[ExternalOpener] = None,
    ):
        """
        Args:
            preferences: 已載入的使用者偏好
            catalogs: 這台電腦上的譜庫；打開之後由這裡 start，關閉時由這裡 close
            system: 系統的深淺色
            picker: 系統的選檔視窗
            squeezer: 在背後壓縮譜的；省略時照華夏的上限
            opener: 打開匯出的資料夾
        """
        super().__init__()
        self._preferences = preferences
        self._system = system or SystemAppearance()
        self._mode = self._saved_mode()
        self._system.follow(self._mode)
        self._dress()
        names = {
            Place.CATALOG: phrase("window.catalog"), Place.PERFORMANCES: phrase("window.performances"),
            Place.SETTINGS: phrase("window.settings"),
        }
        self._place_buttons = {
            place: RailButton(place.value, name, partial(self._press_place, place), checkable=True) for place, name in names.items()
        }
        self._catalogs, self._picker = catalogs, picker or FilePicker()
        self._sign_in, self._huaxia = SignIn(catalogs, self.set_notice, self), HuaXiaSignIn(catalogs.huaxia, self)
        self._status = StatusButton(catalogs, self._open_status)
        self._panel = StatusPanel(
            self, catalogs, self._sign_in.start, self._choose_library, self._look_at, self._send_again, self._open_elsewhere,
            lambda: self._catalog.open_twin(), lambda: self._catalog.arrivals.bring(), self._bring_here_too,
        )
        self._leaving, self._sending_again = Leaving(catalogs, self.set_notice, self.close), False
        self._switching = Switching(catalogs, self.set_notice, self.retell, lambda: self._busy_with() is None, self._use_library)
        self._undo_button = RailButton("undo", phrase("window.undo"), self._press_undo)
        self._notices = NoticeBar()
        self.publish_watch = PublishWatch(self, self._huaxia, self._open_publishing)  # 正在發的譜，在哪一頁都看得到
        self.publish_watch.use(catalogs.publishing)
        for each in (self._status, self._panel):
            self.publish_watch.changed.connect(each.refresh)
        self._drawer, self._squeezer = PageDrawer(), squeezer or Squeezer()
        self._catalog, self._concerts = self._catalog_page(), self._concerts_page()
        self._libraries = LibrariesPage(catalogs, self._sign_in)
        self._libraries.card.opened.connect(self._use_library)
        self._libraries.cancelled.connect(partial(self.go, Place.SETTINGS))
        self._elsewhere = ElsewherePage(catalogs, self)
        self._elsewhere.left.connect(partial(self.go, Place.CATALOG))
        self._old = OldLibraryPage(catalogs, self, lambda: self._catalog)
        self._old.closed.connect(partial(self.go, Place.CATALOG))
        self._old.returned.connect(self._open_old)
        self._old.looking.connect(self._look_into)
        self._export = ExportPage(catalogs, self, self._picker, opener or ExternalOpener())
        self._export_from = Place.CATALOG  # 從哪裡來匯出的，做完回去
        self._turned = JustTurned(self)
        self._export.left.connect(self._leave_export)
        self._export.returned.connect(self._show_export)
        self._told_elsewhere: Tuple = ()  # 上方提示的是哪幾處，或人先不理的是哪幾處
        self._account = AccountCard(catalogs, self._sign_in, self._choose_library, self._huaxia)
        self._thrown = ThrownCard(lambda: catalogs.core, self, lambda entry, done: self._catalog.bring(entry, done))
        self._thrown.looking.connect(self._look_at_old)
        self._naming = NamingCard(lambda: catalogs.core, self)
        self._instruments = InstrumentCard(lambda: catalogs.core, self)
        settings = SettingsPage(self._mode, self._account, self._naming, self._instruments, self._thrown)
        settings.language_chosen.connect(self._choose_language)
        settings.appearance_chosen.connect(self._choose_mode)
        settings.moving_in.connect(self._move_in)
        self._old.opened_changed.connect(self._show_moving)
        self._settings = settings
        self._pages = {Place.CATALOG: self._catalog, Place.PERFORMANCES: self._concerts, Place.SETTINGS: settings}
        self._stack = QStackedWidget()
        for page in (*self._pages.values(), self._libraries, self._elsewhere, self._old, self._export):
            self._stack.addWidget(page)
        self._arrange()
        Landing(
            self, self._right, lambda: self._catalog.can_import(), self._take,
            lambda place, paths: self._catalog.spot_at(place, paths),
        )
        self._toast, self._told_at = Toast(self), 0
        self._toast.gone.connect(self._tell_aside, Qt.QueuedConnection)  # 收起來的當下可能正要說下一句
        # 人做的那一下改了譜庫，接著才說自己的話：等它說了再看，不然先說的馬上被蓋掉
        self._aside = QTimer(self, singleShot=True, interval=0)
        self._aside.timeout.connect(self._tell_aside)
        self._pressed_at = 0                  # 按下「復原」時改過幾次
        self._undo_button.pressed.connect(self._note_pressed)
        self._final_at: Optional[int] = None  # 剛做了不能復原的事時，那時改過幾次（CatalogCore.turns）
        self._place, self._is_dropping = Place.CATALOG, False  # 在哪一個地方；打的字存不成，還是要關
        for keys, travel in (("Ctrl+Z", self.undo), ("Ctrl+Shift+Z", self.redo), ("Ctrl+Y", self.redo)):
            QShortcut(QKeySequence(keys), self, partial(self._press_keys, travel))
        self._outline = FocusOutline(self)
        self._system.changed.connect(self._dress)
        self.setWindowTitle(t("app.title"))
        self.go(Place.CATALOG)
        self._sign_in.changed.connect(self._show_status)
        self._sign_in.done.connect(self._go_on_signed_in)
        self._catalogs_changed.connect(self._show_status)
        self._stop_listening = catalogs.subscribe(self._catalogs_changed.emit)
        self._refresh_undo()
        catalogs.start()
        if not catalogs.core.view.pieces or catalogs.is_unsure:
            self._tell_kept()

    # --- 給每一頁用的 ---

    def go(self, place: Place):
        """換到一個地方，最左欄跟著亮"""
        self._show_page(self._pages[place], place)
        self._refresh_undo()

    def _press_place(self, place: Place):
        """按了最左欄的一個地方；已經在譜庫、正在切譜、挑另一首時是離開那一頁，切到一半的留著"""
        if place is Place.CATALOG and self._stack.currentWidget() is self._catalog:
            self._catalog.leave_cut()
            self._catalog.leave_other_piece()
        self.go(place)

    def _show_page(self, page: QWidget, place: Place) -> bool:
        """換到一頁；打到一半的字寫不進這台電腦時留在原本那一頁，回傳 False

        Args:
            page: 哪一頁
            place: 它算在哪一個地方，最左欄亮它
        """
        may_leave = page is self._stack.currentWidget() or self._may_leave_fields()
        if not may_leave:
            page, place = self._stack.currentWidget(), self._place
        self._place = place
        self._stack.setCurrentWidget(page)
        for each, button in self._place_buttons.items():
            button.setChecked(each is place)
        self._show_waiting()
        self._show_elsewhere()
        self._old.refresh()
        return may_leave

    def say(
        self, words: Words, undoable: bool = False, undo: Optional[Callable[[], Any]] = None, final: bool = False,
        action: Optional[Tuple[Words, Callable[[], Any]]] = None,
    ):
        """在下方說一句做完了什麼，過一下自己消失

        Args:
            words: 做了什麼
            undoable: 剛做的這件事改得回來（經 CatalogCore 改的），附「復原」；又改了別的就收起來。在背後做、人這時在轉譜的不附：
                最近做的是轉
            undo: 不在譜庫那一串裡、那一頁自己改得回來的，按「復原」做什麼；例如取消掉的切法
            final: 剛做的這件事不能復原：接著按「復原」時先說清楚，不直接復原更早的
            action: 另外附一顆跟譜庫改到哪裡無關的按鈕：（叫什麼，按了做什麼），例如打開匯出的資料夾
        """
        self._told_at = self._catalogs.core.turns
        self._final_at = self._told_at if final else None
        is_last = undoable and not self._catalogs.core.rotating.can_undo
        undoing = undo or (partial(self._undo_told, self._undo_catalog, self._told_at) if is_last else None)
        self._toast.say(words, phrase("window.undo") if undoing else "", undoing, action)

    def unsay(self, words: Words):
        """下方說的還是這一句的話收走：說的那件事已經解決了"""
        self._toast.unsay(words)

    @property
    def is_offering(self) -> bool:
        """下方那句話附著「復原」這種按鈕；別人做的事不蓋掉它"""
        return self._toast.is_offering

    def set_notice(self, key: str, notice: Optional[Notice]):
        """在上方放一件需要人決定、或沒做成的事；同一個 key 只有一條

        Args:
            key: 哪一件事，例如 "google.expired"
            notice: 要放的；None 是解決了，收走
        """
        self._notices.set_notice(key, notice)
        if key == _NOT_STORED and notice is None:  # 又寫得進去了：打的字存好了，關視窗不必再問
            self._is_dropping = False
            self._notices.set_notice(_TYPED, None)

    def retell(self, key: str, words: Words):
        """只換上方一條提示的字，例如做到第幾份了"""
        self._notices.retell(key, words)

    def store(self, action: Callable[[], T]) -> Tuple[bool, Optional[T]]:
        """做一件會寫進這台電腦的事；寫不進去時在上方說，可以再試，下一次寫得進去就收走。其他的例外照丟

        Returns:
            （寫進去了沒有，action 的回傳值）；沒有寫進去時後面是 None
        """
        try:
            result = action()
        except OSError as error:
            self.set_notice(_NOT_STORED, Notice(phrase("library.not_stored", error=why_not_stored(error)), urgent=True))
            return False, None
        self.set_notice(_NOT_STORED, None)
        return True, result

    # --- 復原與重做 ---

    def undo(self):
        """改回上一個改動，到改的那個地方；每一頁共用一串。正在切譜時是切法的上一下，還沒收下的不在那一串裡"""
        if not self._is_cutting():
            self._undo_catalog()
        elif not self._catalog.cut.undo():
            self.say(phrase("window.undo.none"))

    def _press_undo(self):
        """按了最左欄的「復原」；按著的時候背後放進來了，最近的一步已經不是按下時的那一步：說一聲、不動"""
        if self._pressed_at == self._catalogs.core.turns or self._is_cutting():
            self.undo()
        else:
            self.say(phrase("window.undo.passed"))

    def _note_pressed(self):
        """按下「復原」了：記下那時改到第幾次"""
        self._pressed_at = self._catalogs.core.turns

    def redo(self):
        """把剛剛復原的再做一次；正在切譜時同上"""
        if not self._is_cutting():
            self._redo_catalog()
        elif not self._catalog.cut.redo():
            self.say(phrase("window.redo.none"))

    def _is_cutting(self) -> bool:
        """現在這一頁是切譜"""
        return self._stack.currentWidget() is self._catalog and self._catalog.is_cutting

    def _undo_catalog(self, is_told: bool = False):
        """改回譜庫的上一個改動；剛做的那件事不能復原時先說，再按一次才復原更早的。背後剛放進來、還沒說的也先說。is_told 見 _travel"""
        core = self._catalogs.core
        if not is_told and core.is_arrival_untold and not core.rotating.can_undo:
            self._tell_arrived()
            return
        if self._final_at == core.turns and core.can_undo:
            self._final_at = None
            self._toast.say(
                phrase("window.undo.not_this"), phrase("window.undo.earlier"), partial(self._undo_told, self._undo_catalog, core.turns),
            )
            return
        self._travel(core.undo, ("window.undone", "window.redo", self._redo_catalog), "window.undo.none", is_told)

    def _redo_catalog(self, is_told: bool = False):
        """把譜庫剛剛復原的再做一次；is_told 見 _travel"""
        self._travel(self._catalogs.core.redo, ("window.redone", "window.undo", self._undo_catalog), "window.redo.none", is_told)

    def _travel(
        self, go: Callable[[], Optional[Travelled]], told: Tuple[str, str, Callable[..., Any]], none: str, is_told: bool = False,
    ):
        """復原或重做一步，帶人到改的那個地方，在下方說一句

        Args:
            go: CatalogCore 的 undo 或 redo
            told: 做好了說什麼、附的按鈕叫什麼、按了做什麼
            none: 沒有可以做的時說什麼
            is_told: 按的是下方那句話附的按鈕：只做它說的那一步，欄位裡打到一半的不先存，字留著接著打
        """
        if not is_told and not self._save_typed():
            return
        core = self._catalogs.core
        is_stored, done = self.store(lambda: go() if core.can_undo or core.can_redo else None)
        if not is_stored:
            return
        if done is None:
            self.say(phrase("window.undo.wait" if core.is_in_step and go == core.undo else none))
            return
        turns, editor = core.turns, QApplication.focusWidget()
        if isinstance(editor, QLineEdit) and editor.property("inline"):
            editor.clearFocus()  # 正在清單的一列上改名稱：先收好、算下一步，清單才寫得出復原了什麼
        self._show_place(done.spot)
        self._told_at = core.turns
        words, button, other = told
        if done.is_changed:
            left = left_words(done)
            if core.turns == turns:
                self._toast.say(beside(phrase(words), left), phrase(button), partial(self._undo_told, other, turns))
            else:  # 打到一半的存成了新的一步：已經不能重做
                self._toast.say(beside(phrase(words), left))
        else:
            self._toast.say(beside(phrase("window.undo.overtaken"), left_words(replace(done, skipped=0))))

    def _may_leave_fields(self) -> bool:
        """要換頁、關視窗了：正在看的這一頁打到一半的先存好；寫不進這台電腦的還在欄位裡，回傳 False，原因已經在上方說了"""
        page = self._stack.currentWidget()
        if page is self._pages[Place.CATALOG]:
            return self._catalog.may_leave_info()
        if page is self._concerts:
            return self._concerts.may_leave()
        return page is not self._pages[Place.SETTINGS] or self._naming.may_leave() and self._instruments.may_leave()

    def _save_typed(self) -> bool:
        """欄位裡打到一半的先存好，自己算一步：不然換到別首時才存，下方那句話說的就不是最後一步了。沒存成的已經說了，回傳 False"""
        return self._catalog.save_typed() and self._concerts.save_typed() and self._naming.save() and self._instruments.save()

    def _undo_told(self, travel: Callable[..., Any], turns: int):
        """按了下方那句話附的按鈕：只動它說的那件事。之後又改了別的，那一步已經不在最上面，說一聲、不動

        Args:
            travel: _undo_catalog 或 _redo_catalog
            turns: 說那句話的時候，譜庫改到第幾次（CatalogCore.turns）
        """
        if self._catalogs.core.turns == turns:
            travel(is_told=True)
        else:
            self.say(phrase("window.undo.passed"))

    def _show_place(self, spot: Spot):
        """到改的那個地方"""
        if spot.area is Area.ELSEWHERE:
            self._open_elsewhere()
            return
        if spot.area is Area.CATALOG and self._old.is_from_here(spot.piece_id):
            self._old.refresh()
            return
        self.go({Area.PERFORMANCES: Place.PERFORMANCES, Area.SETTINGS: Place.SETTINGS}.get(spot.area, Place.CATALOG))
        if spot.area in (Area.CATALOG, Area.INFO):
            self._catalog.come_back(spot)
        elif spot.area is Area.PERFORMANCES:
            self._concerts.come_back(spot)
        if spot.instrument_id:
            self._instruments.bring(spot.instrument_id, spot.orchestra)

    def _press_keys(self, travel: Callable[[], Any]):
        """按了快捷鍵；正在欄位裡打字時是那個欄位自己的事，改了就存的欄位（Field 的 saves）沒有自己可以復原的才讓出來"""
        field = QApplication.focusWidget()
        gives_way = isinstance(field, Field) and field.saves is not None
        if gives_way or not isinstance(field, QLineEdit) or not (field.text() or field.property("inline")):
            travel()

    def _refresh_undo(self):
        """最左欄的「復原」按不按得下去；下方那句話附著的按鈕過時了就收起來"""
        core = self._catalogs.core
        self._undo_button.setEnabled(self._catalog.cut.can_undo if self._is_cutting() else core.can_undo)
        if core.turns != self._told_at:
            self._toast.outdate()

    def _take(self, paths: List[str]):
        """檔案拖進視窗：到譜庫那一頁匯入"""
        self.go(Place.CATALOG)
        self._catalog.take(paths)

    # --- 用哪一個譜庫 ---

    def _show_status(self):
        """譜庫的狀態變了：每一處照現在的重寫"""
        for each in (
            self._status, self._panel, self._account, self._libraries.card, self._catalog.library, self._naming, self._instruments, self._thrown,
        ):
            each.refresh()
        self._refresh_undo()
        self._catalog.show_status(self._catalogs.status)
        expired = self._catalogs.status.kind is StatusKind.EXPIRED and not self._sign_in.waiting
        self.set_notice(_EXPIRED, Notice(
            phrase("status.expired.about"), ((phrase("google.sign_in_again"), self._sign_in.start),), urgent=True,
            rank=_EXPIRED_RANK,
        ) if expired else None)
        self._show_waiting()
        self._show_elsewhere()
        self._aside.start()
        self._elsewhere.refresh()
        self._old.refresh()
        self._export.refresh()
        self._tell_sent_again()
        self._leaving.refresh()
        self._switching.refresh()

    def close_when_sent(self):
        """關視窗；剛改的還沒傳到 Google 的話，傳完再關"""
        if not self.close():
            self._leaving.wait()

    def _send_again(self):
        """沒傳上去的再傳一次；結果由 _tell_sent_again 說"""
        self._sending_again = True
        self._catalogs.core.start()

    def _tell_sent_again(self):
        """按過「再傳一次」的，傳完時說一句"""
        status = self._catalogs.status
        if not self._sending_again or status.kind in (StatusKind.READING, StatusKind.UPLOADING):
            return
        self._sending_again = False
        if not (status.unsent or status.not_sent or status.to_choose):
            self.say(phrase("status.sent"))
        elif status.not_sent and all(each.why is Why.BROKEN for each in status.not_sent):
            self.say(phrase("status.only_broken"))

    def _show_waiting(self):
        """等人在瀏覽器登入時，看不到登入那一塊的（設定、換譜庫、譜庫還是空的）在上方說，才取消得了"""
        elsewhere = self._stack.currentWidget() not in (self._pages[Place.SETTINGS], self._libraries) and not self._is_welcoming
        self.set_notice(_WAITING, Notice(
            phrase("google.waiting"), ((phrase("google.cancel"), self._sign_in.cancel),),
        ) if self._sign_in.waiting and elsewhere else None)

    def _show_elsewhere(self):
        """別處改了、人還沒看過的在上方說；人已經在那一頁時不重複。先不理的，又有別的才再說"""
        elsewhere = self._catalogs.core.elsewhere
        news = elsewhere.news if self._stack.currentWidget() is not self._elsewhere else ()
        if news == self._told_elsewhere:
            return
        self._told_elsewhere = news
        self.set_notice(_ELSEWHERE, None)
        if news:
            self.set_notice(_ELSEWHERE, elsewhere_notice(elsewhere, self._open_elsewhere))

    def open_info(self, piece_id: str, field: InfoField, movement_id: str = "", edition_id: str = ""):
        """到一首的曲目資訊，焦點放在要改的那一欄

        Args:
            piece_id: 哪一首
            field: 哪一欄
            movement_id: 哪個樂章；省略時照 CatalogView.piece
            edition_id: 哪個版本；省略時是使用中的
        """
        self.go(Place.CATALOG)
        self._catalog.open_piece(piece_id, movement_id, edition_id)
        self._catalog.open_info(field)

    def _tell_aside(self):
        """背後做了、要說一聲的：打開的那一場被別台刪掉了，匯出寫好了，沒登入時整理的放進來了，不必問就併成一首的，換了譜而
        連結換了的（登記的檔不能動，另外傳了一個）

        下方正說著別的時等它說完，免得蓋掉「復原」。
        """
        for tell in (self._concerts.tell_lost, self._export.tell_done):
            if not self._toast.isVisible():
                tell()
        if self._toast.isVisible():
            return
        core = self._catalogs.core
        if self._tell_arrived():
            return
        joined = [piece.title for piece in map(core.view.piece, core.take_joined()) if piece is not None]
        if joined:
            self.say(phrase("twin.joined", title=joined[0]) if len(joined) == 1 else phrase("twin.joined.several", count=len(joined)))
            return
        places = core.take_relinked()
        if len(places) == 1:
            title, voice = places[0].title, places[0].voice or phrase("library.combined" if places[0].is_combined else "library.score")
            self.say(phrase("score.relinked", title=title, name=voice))
        elif places:
            self.say(phrase("score.relinked.several", count=len(places)))

    def _tell_arrived(self) -> bool:
        """沒登入時整理的剛自己放進來了多少，在下方說；沒有時回傳 False"""
        arrived = self._catalog.arrivals.words_of_arrived()
        if arrived is not None:
            self.say(arrived[0], undoable=arrived[1])
        return arrived is not None

    # --- 匯出 ---

    def _export_piece(self, piece_id: str, edition_id: str, part_id: str):
        """看譜上方的「匯出」：這一首的每一份，先勾正在看的那份"""
        self._start_export(lambda: self._export.open_piece(piece_id, edition_id, part_id), Place.CATALOG, "thrown.gone")

    def _export_concert(self, concert_id: str):
        """演出的「匯出這場的譜」"""
        self._start_export(lambda: self._export.open_concert(concert_id), Place.PERFORMANCES, "concerts.gone")

    def _start_export(self, opened: Callable[[], bool], place: Place, gone: str):
        """到匯出那一頁，最左欄亮著來的地方；上一次的還在寫時到那一次的

        Args:
            opened: ExportPage 的 open_piece 或 open_concert；要匯出的已經不在時回傳 False
            place: 從哪裡來，做完回去
            gone: 已經不在時說什麼（字串鍵）
        """
        if not self._catalog.save_turned():
            return
        if not opened():
            self.say(phrase(gone))
            return
        if not self._export.is_busy:
            self._export_from = place
        self._show_export()

    def _show_export(self):
        """到匯出那一頁"""
        if self._show_page(self._export, self._export_from):
            self._export.focus_list()

    def _leave_export(self):
        """匯出好了，或不匯出了：回到來的地方；在「匯出」連按兩下的第二下不會按到那一頁"""
        self.go(self._export_from)
        if self._export_from is Place.CATALOG:
            self._catalog.focus_voices()
        self._turned.start()

    # --- 搬舊的譜庫 ---

    def _move_in(self):
        """按了設定的「搬舊的譜庫進來」：選資料夾；搬到一半時回到那張清單"""
        folder = "" if self._old.is_open else self._picker.old_library(self)
        if folder:
            self._old.read(folder)
        if folder or self._old.is_open:
            self._open_old()

    def _show_moving(self):
        """打開或關掉了舊的譜庫：按「搬舊的譜庫進來」是選資料夾，還是回到那張清單"""
        self._settings.set_moving(self._old.is_open)
        self._catalog.welcome.set_moving(self._old.is_open)

    def _open_old(self):
        """到搬舊的譜庫的那張清單"""
        if self._show_page(self._old, Place.CATALOG):
            self._catalog.give_back()
            self._old.focus_list()

    def _look_into(self, piece: OldPiece):
        """到匯入頁單獨看一首"""
        self.go(Place.CATALOG)
        self._catalog.look_into(piece, partial(self._old.reason_of, piece))

    def _come_back_to_old(self, piece: OldPiece, placed: Sequence[Placed]):
        """單獨看的那一首放好了，或回去清單"""
        self._old.remember(each.piece_id for each in placed)
        if placed:
            piece.failure = None
        self._open_old()

    def _open_elsewhere(self):
        """到「別處改的」"""
        if self._show_page(self._elsewhere, Place.CATALOG):
            self._elsewhere.open()

    def _open_status(self):
        """按了最左欄的狀態"""
        self._panel.open_beside(self._status)

    def _choose_library(self):
        """到「換一個譜庫」"""
        if self._show_page(self._libraries, Place.CATALOG):
            self._libraries.card.open()

    @property
    def _is_welcoming(self) -> bool:
        """正在看譜庫還是空的那一頁：在那裡就選得了用哪一個譜庫"""
        return self._stack.currentWidget() is self._catalog and self._catalog.welcome.isVisible()

    def _go_on_signed_in(self):
        """登入好了：還沒選譜庫的接著選"""
        if not self._catalogs.spreadsheet_id and self._is_welcoming:
            self._catalog.library.find()
            self.say(phrase("google.signed_in.choose"))
        elif not self._catalogs.spreadsheet_id or self._stack.currentWidget() is self._libraries:
            self._choose_library()
            self.say(phrase("google.signed_in.choose"))
        else:
            self.say(phrase("google.signed_in.sending" if self._catalogs.status.unsent else "google.signed_in.done"))

    def _busy_with(self) -> Optional[Phrase]:
        """正在做、做完才能換譜庫的事，怎麼跟人說；沒有時為 None"""
        if not self._catalog.may_switch():
            return phrase("google.busy")
        if self._catalogs.publishing.run is not None:
            return phrase("distribute.busy")
        return phrase("export.switch") if self._export.is_busy else None

    def _use_library(self, found: FoundCatalog, is_new: bool) -> bool:
        """換成選好的譜庫，到譜庫那一頁看它的曲目；剛從原本的拿回去、還沒送到 Google 的，拿掉之後才換（ui/app/switching.py）

        Args:
            found: 選了哪一個
            is_new: 剛開的

        Returns:
            換過去了；False 是說了為什麼不能換，或還在等原本的譜庫拿乾淨
        """
        busy = self._busy_with()
        if busy is not None:
            self.say(busy)
            return False
        if not self._catalog.is_turned_safe() or not self._may_leave_fields() or not self._export.may_switch():
            return False
        if self._switching.waits(found, is_new):
            return False
        tell_left = self._switching.leave()
        self._export.reset()
        old, batches, old_concerts = self._catalog, self._catalog.leave(), self._concerts
        old_concerts.leave()
        error = self._catalogs.use(found)
        self.publish_watch.use(self._catalogs.publishing)
        self._catalog = self._pages[Place.CATALOG] = self._catalog_page(batches)
        self._concerts = self._pages[Place.PERFORMANCES] = self._concerts_page()
        for page, before in ((self._concerts, old_concerts), (self._catalog, old)):
            self._stack.insertWidget(0, page)
            self._stack.removeWidget(before)
            before.deleteLater()
        self._old.change_catalog()
        self.go(Place.CATALOG)
        self._show_status()
        self._tell_saved(error)
        tell_left()
        self._tell_kept()
        self.say(phrase("google.created" if is_new else "google.opened", name=found.name))
        return True

    def _tell_kept(self):
        """沒登入時整理的放在別的譜庫了（剛換過來、打開時這裡還是空的）、看不出放過沒有：在上方說。平常在狀態那一塊"""
        kept = kept_words(self._catalogs)
        self.set_notice(_KEPT, None)
        if kept is not None:
            self.set_notice(_KEPT, Notice(kept[0], ((kept[1], self._bring_here_too),), urgent=self._catalogs.is_unsure))

    def _bring_here_too(self):
        """沒登入時整理的也放進現在這個譜庫；在背後放"""
        if self.store(self._catalogs.bring_here_too)[0]:
            self.set_notice(_KEPT, None)

    def _catalog_page(self, batches: Sequence[ImportBatch] = ()) -> CatalogPage:
        """現在用的譜庫的那一頁

        Args:
            batches: 換譜庫之前改到一半、還沒匯入的
        """
        folded = self._preferences.get(PIECE_LIST_FOLDED_KEY) is True
        library = LibraryCard(self._catalogs, self._sign_in)
        library.opened.connect(self._use_library)
        page = CatalogPage(
            self._catalogs.core, self, self._picker, self._drawer, self._squeezer, folded, library, self._move_in,
            batches, self._catalogs.unreadable_source,
        )
        page.wanted.connect(partial(self.go, Place.CATALOG))
        page.cut_changed.connect(self._refresh_undo)
        page.moved_back.connect(self._come_back_to_old)
        page.can_import_changed.connect(lambda: self._old.refresh())
        page.folded.connect(lambda folded: self._remember({PIECE_LIST_FOLDED_KEY: folded}))
        page.exporting.connect(self._export_piece)
        return page

    def _concerts_page(self) -> ConcertsPage:
        """現在用的譜庫的演出那一頁"""
        page = ConcertsPage(
            self._catalogs.core, self, self._preferences.get(CONCERT_LIST_FOLDED_KEY) is True, self._catalogs.publishing, self._huaxia,
        )
        page.folded.connect(lambda folded: self._remember({CONCERT_LIST_FOLDED_KEY: folded}))
        page.piece_wanted.connect(self._open_piece)
        page.exporting.connect(self._export_concert)
        page.score_wanted.connect(self._look_at)
        page.publishing.connect(self.publish_watch.stay_on)
        self.publish_watch.changed.connect(page.show_publishing)
        return page

    def _open_publishing(self, concert_id: str):
        """到一場的發譜頁"""
        self.go(Place.PERFORMANCES)
        self._concerts.open_publishing(concert_id)

    def _open_piece(self, piece_id: str, movement_id: str, edition_id: str):
        """到譜庫看這一首"""
        self.go(Place.CATALOG)
        self._catalog.open_piece(piece_id, movement_id, edition_id)

    def open_performance(self, performance_id: str):
        """到一場演出的那一首；已經不在那一場時說一聲

        Args:
            performance_id: 演出紀錄的編號（CatalogView.concerts 的 played 交出來的）
        """
        if self._concerts.open_performance(performance_id):
            self.go(Place.PERFORMANCES)
        else:
            self.say(phrase("concerts.row.gone"))

    def _look_at(self, place: ScorePlace):
        """到譜庫看這一份"""
        self.go(Place.CATALOG)
        self._catalog.open_score(place)

    def _look_at_old(self, entry: ThrownEntry):
        """到譜庫看換掉的這一份，看過才換回去"""
        self.go(Place.CATALOG)
        self._catalog.look_at_old(entry)

    # --- 視窗大小與位置 ---

    def open_centered(self, area: QRect):
        """以上次的大小打開，放在正中間；放不下時縮到放得下，上次是最大化的照樣最大化

        Args:
            area: 螢幕上放得下視窗的範圍（扣掉工作列）
        """
        self.winId()  # 先建好系統的視窗，才問得到標題列與外框多大
        frame = self.windowHandle().frameMargins()
        room = QSize(area.width() - frame.left() - frame.right(), area.height() - frame.top() - frame.bottom())
        self.setMinimumSize(_MINIMUM_SIZE.boundedTo(room))
        self.resize(self._saved_size().boundedTo(room))
        self.move(
            area.x() + (room.width() - self.width()) // 2,
            area.y() + (room.height() - self.height()) // 2,
        )
        if self._preferences.get(WINDOW_MAXIMIZED_KEY) is True:
            self.windowHandle().setGeometry(self.geometry())  # 先告訴系統放大前多大，之後才還原得回去
            self.showMaximized()
        else:
            self.show()

    def resizeEvent(self, event):
        """下方那句話留在正中間"""
        super().resizeEvent(event)
        self._toast.center()

    def _may_drop_typed(self) -> bool:
        """關視窗時打到一半的先存好；寫不進這台電腦的先留著，寫出來讓人選，再按一次關閉就直接關。系統要關機時不擋"""
        if self._may_leave_fields():
            self.set_notice(_TYPED, None)
            self._is_dropping = False
            return True
        if self._is_dropping or QGuiApplication.instance().isSavingSession():
            return True

        def stay():
            """按了「先不理」：不關了，下次要關再說一次"""
            self._is_dropping = False
        self._is_dropping = True
        self.set_notice(_TYPED, Notice(
            phrase("window.typed.closing"), ((phrase("window.leaving.now"), self.close),), urgent=True, dismissed=stay,
        ))
        return False

    def closeEvent(self, event):
        """匯入到一半、還沒傳完時先留著讓人選；關的時候記住視窗大小，最大化時記放大前的，還原時才回得去。記不住不擋關閉

        要等背後的事停下來，先藏起來才等，不讓人看著一個不動的視窗。
        """
        busy = [self._catalog, self._export, self.publish_watch]
        if not self._may_drop_typed() or not all([each.may_close() for each in busy]) or not self._leaving.may_close():
            event.ignore()
            return
        maximized = self.isMaximized()
        size = self.normalGeometry().size() if maximized else self.size()
        self.hide()
        self._stop_listening()
        self._aside.stop()
        self._switching.stop()
        self._sign_in.stop()
        self._huaxia.stop()
        self.publish_watch.leave()
        self._libraries.card.stop()
        self._old.stop()
        self._export.stop()
        self._concerts.leave()
        self._catalog.stop()
        self._drawer.close()
        self._squeezer.close()
        self._remember({WINDOW_SIZE_KEY: [size.width(), size.height()], WINDOW_MAXIMIZED_KEY: maximized})
        self._outline.stop()
        super().closeEvent(event)
        self._catalogs.close(_LAST_JOBS_SECONDS)

    def _saved_size(self) -> QSize:
        """上次關閉時的大小；存的不是兩個合理的數字時用預設的"""
        saved = self._preferences.get(WINDOW_SIZE_KEY)
        if not (isinstance(saved, list) and len(saved) == 2 and all(type(side) is int and 0 < side <= self.maximumWidth() for side in saved)):
            saved = DEFAULT_PREFERENCES[WINDOW_SIZE_KEY]
        return QSize(*saved).expandedTo(self.minimumSize())

    # --- 外觀與語言 ---

    def changeEvent(self, event):
        """換語言時重寫標題（其他每段文字由元件自己換）；切回視窗時看別處有沒有改"""
        super().changeEvent(event)
        if event.type() == QEvent.LanguageChange:
            self.setWindowTitle(t("app.title"))
        elif event.type() == QEvent.ActivationChange and self.isActiveWindow():
            self._catalogs.core.look_if_due()
            self._export.look_again()

    def _saved_mode(self) -> AppearanceMode:
        """偏好裡的外觀；看不懂的值當成跟隨系統"""
        try:
            return AppearanceMode(self._preferences.get(APPEARANCE_MODE_KEY))
        except ValueError:
            return AppearanceMode.SYSTEM

    def _dress(self):
        """照選的外觀換上顏色；跟隨系統時看系統現在是哪一種"""
        dark = self._system.is_dark() if self._mode is AppearanceMode.SYSTEM else self._mode is AppearanceMode.DARK
        look.dress(self, look.DARK if dark else look.LIGHT)

    def _choose_mode(self, mode: AppearanceMode):
        """換外觀，立即生效並記住"""
        self._mode = mode
        self._system.follow(mode)
        self._dress()
        self._remember({APPEARANCE_MODE_KEY: mode.value})

    def _choose_language(self, code: str):
        """換介面語言，立即生效並記住；人留在原本那一頁"""
        set_locale(code)
        QCoreApplication.sendEvent(self, QEvent(QEvent.LanguageChange))
        self._remember({LANGUAGE_KEY: code})

    def _remember(self, chosen: Dict[str, Any]):
        """把選的記進偏好；存不下來時這次仍照選的，在上方提示到存得下來為止

        Args:
            chosen: 偏好的鍵與值
        """
        for key, value in chosen.items():
            self._preferences.set(key, value)
        try:
            self._preferences.save()
        except OSError as error:
            self._tell_saved(error)
        else:
            self._tell_saved(None)

    def _tell_saved(self, error: Optional[OSError]):
        """偏好存不下來時在上方說；存下來了（None）就收走"""
        self.set_notice("settings.not_saved", None if error is None else Notice(
            phrase("settings.not_saved", error=str(error)), urgent=True,
        ))

    # --- 版面 ---

    def _arrange(self):
        """最左欄在左；右邊上面是提示，下面是現在這一頁"""
        rail = column(look.GAP, (look.RAIL_PAD, look.RAIL_TOP, look.RAIL_PAD, look.RAIL_TOP))
        rail.addStrut(look.RAIL_WIDTH - 2 * look.RAIL_PAD)  # 至少這麼寬，英文的字長時照字撐開
        rail.addWidget(self._place_buttons[Place.CATALOG])
        rail.addWidget(self._place_buttons[Place.PERFORMANCES])
        rail.addStretch(1)
        rail.addWidget(self._status)
        rail.addWidget(self._undo_button)
        rail.addWidget(self._place_buttons[Place.SETTINGS])
        right = column()
        right.addWidget(self._notices)
        right.addWidget(self._stack, 1)
        self._right = QWidget()
        self._right.setLayout(right)
        whole = QHBoxLayout()
        whole.setContentsMargins(0, 0, 0, 0)
        whole.setSpacing(0)
        whole.addWidget(panel("rail", rail))
        whole.addWidget(self._right, 1)
        center = QWidget()
        center.setLayout(whole)
        self.setCentralWidget(center)
