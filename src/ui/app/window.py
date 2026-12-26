# -*- coding: utf-8 -*-
"""
新的主視窗：最左邊固定一欄，右邊是譜庫、演出或設定其中一頁

其他都是主視窗裡的一頁，不另開對話框（系統的選檔視窗除外）。每一頁經這裡跟人說話：需要人決定、沒做成的事放在上方
（set_notice），做完的事在下方說一句（say）。取代 ui/main_window.py 之前，以啟動參數 --new-window 打開。

使用範例：
    from ui.app.window import AppWindow
    window = AppWindow(preferences, core)
    window.open_centered(QGuiApplication.primaryScreen().availableGeometry())
    window.say(phrase("window.upload.only_here"))
"""
from enum import Enum
from functools import partial
from typing import Any, Callable, Dict, List, Optional
from PySide6.QtCore import QCoreApplication, QEvent, QRect, QSize
from PySide6.QtWidgets import QHBoxLayout, QMainWindow, QStackedWidget, QWidget
from core.constants import (
    APPEARANCE_MODE_KEY, DEFAULT_PREFERENCES, LANGUAGE_KEY, PIECE_LIST_FOLDED_KEY, WINDOW_MAXIMIZED_KEY, WINDOW_SIZE_KEY,
    AppearanceMode,
)
from core.locale import phrase, set_locale, t
from services.catalog_core import CatalogCore
from services.page_drawer import PageDrawer
from services.preferences_service import PreferencesService
from ui.app import look
from ui.app.catalog_page import CatalogPage
from ui.app.file_picker import FilePicker
from ui.app.focus_outline import FocusOutline
from ui.app.landing import Landing
from ui.app.messages import Notice, NoticeBar, Toast
from ui.app.parts import Page, RailButton, Text, Words, column, panel
from ui.app.settings_page import SettingsPage
from ui.app.system_appearance import SystemAppearance

# 視窗最小縮到這麼小；螢幕更小時跟著螢幕
_MINIMUM_SIZE = QSize(900, 600)


class Place(Enum):
    """最左欄可以去的地方；值是圖示的名稱（ui/app/icons.py）"""
    CATALOG = "catalog"
    PERFORMANCES = "performances"
    SETTINGS = "settings"


class AppWindow(QMainWindow):
    """新的主視窗"""

    def __init__(
        self, preferences: PreferencesService, core: CatalogCore, system: Optional[SystemAppearance] = None,
        picker: Optional[FilePicker] = None,
    ):
        """
        Args:
            preferences: 已載入的使用者偏好
            core: 譜庫核心
            system: 系統的深淺色
            picker: 系統的選檔視窗
        """
        super().__init__()
        self._preferences = preferences
        self._system = system or SystemAppearance()
        self._undo: Optional[Callable[[], Any]] = None
        self._mode = self._saved_mode()
        self._system.follow(self._mode)
        self._dress()
        names = {
            Place.CATALOG: phrase("window.catalog"), Place.PERFORMANCES: phrase("window.performances"),
            Place.SETTINGS: phrase("window.settings"),
        }
        self._place_buttons = {
            place: RailButton(place.value, name, partial(self.go, place), checkable=True) for place, name in names.items()
        }
        self._upload = RailButton(
            "cloud_off", phrase("window.upload.signed_out"), lambda: self.say(phrase("window.upload.only_here")),
        )
        self._undo_button = RailButton("undo", phrase("window.undo"), lambda: self._undo())
        self._undo_button.setEnabled(False)
        self._notices = NoticeBar()
        self._drawer = PageDrawer()
        list_folded = preferences.get(PIECE_LIST_FOLDED_KEY) is True
        self._catalog = CatalogPage(core, self, picker or FilePicker(), self._drawer, list_folded)
        self._catalog.folded.connect(lambda folded: self._remember({PIECE_LIST_FOLDED_KEY: folded}))
        performances = Page(names[Place.PERFORMANCES])
        performances.add(Text(phrase("window.performances.empty"), "muted"))
        settings = SettingsPage(self._mode)
        settings.language_chosen.connect(self._choose_language)
        settings.appearance_chosen.connect(self._choose_mode)
        self._pages = {Place.CATALOG: self._catalog, Place.PERFORMANCES: performances, Place.SETTINGS: settings}
        self._stack = QStackedWidget()
        for page in self._pages.values():
            self._stack.addWidget(page)
        self._arrange()
        Landing(self, self._right, self._catalog.can_import, self._take)
        self._toast = Toast(self)
        self._outline = FocusOutline(self)
        self._system.changed.connect(self._dress)
        self.setWindowTitle(t("app.title"))
        self.go(Place.CATALOG)

    # --- 給每一頁用的 ---

    def go(self, place: Place):
        """換到一個地方，最左欄跟著亮"""
        self._stack.setCurrentWidget(self._pages[place])
        for each, button in self._place_buttons.items():
            button.setChecked(each is place)

    def say(self, words: Words, undo: Optional[Callable[[], Any]] = None):
        """在下方說一句做完了什麼，過一下自己消失

        Args:
            words: 做了什麼
            undo: 按「復原」時做什麼；改不回來的事不給，就不附按鈕
        """
        self._toast.say(words, undo)

    def set_notice(self, key: str, notice: Optional[Notice]):
        """在上方放一件需要人決定、或沒做成的事；同一個 key 只有一條

        Args:
            key: 哪一件事，例如 "google.expired"
            notice: 要放的；None 是解決了，收走
        """
        self._notices.set_notice(key, notice)

    def set_undo(self, undo: Optional[Callable[[], Any]]):
        """最左欄的「復原」按了做什麼

        Args:
            undo: 改回上一個改動；沒有東西可復原時是 None，按鈕按不下去
        """
        self._undo = undo
        self._undo_button.setEnabled(undo is not None)

    def _take(self, paths: List[str]):
        """檔案拖進視窗：到譜庫那一頁匯入"""
        self.go(Place.CATALOG)
        self._catalog.take(paths)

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

    def closeEvent(self, event):
        """匯入到一半時先留著讓人選；關的時候記住視窗大小，最大化時記放大前的，還原時才回得去。記不住不擋關閉"""
        if not self._catalog.may_close():
            event.ignore()
            return
        self._catalog.stop()
        self._drawer.close()
        maximized = self.isMaximized()
        size = self.normalGeometry().size() if maximized else self.size()
        self._remember({WINDOW_SIZE_KEY: [size.width(), size.height()], WINDOW_MAXIMIZED_KEY: maximized})
        self._outline.stop()
        super().closeEvent(event)

    def _saved_size(self) -> QSize:
        """上次關閉時的大小；存的不是兩個合理的數字時用預設的"""
        saved = self._preferences.get(WINDOW_SIZE_KEY)
        if not (isinstance(saved, list) and len(saved) == 2 and all(type(side) is int and 0 < side <= self.maximumWidth() for side in saved)):
            saved = DEFAULT_PREFERENCES[WINDOW_SIZE_KEY]
        return QSize(*saved).expandedTo(self.minimumSize())

    # --- 外觀與語言 ---

    def changeEvent(self, event):
        """換語言時重寫標題（其他每段文字由元件自己換）"""
        super().changeEvent(event)
        if event.type() == QEvent.LanguageChange:
            self.setWindowTitle(t("app.title"))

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
            self.set_notice("settings.not_saved", Notice(phrase("settings.not_saved", error=str(error)), urgent=True))
        else:
            self.set_notice("settings.not_saved", None)

    # --- 版面 ---

    def _arrange(self):
        """最左欄在左；右邊上面是提示，下面是現在這一頁"""
        rail = column(look.GAP, (look.RAIL_PAD, look.RAIL_TOP, look.RAIL_PAD, look.RAIL_TOP))
        rail.addStrut(look.RAIL_WIDTH - 2 * look.RAIL_PAD)  # 至少這麼寬，英文的字長時照字撐開
        rail.addWidget(self._place_buttons[Place.CATALOG])
        rail.addWidget(self._place_buttons[Place.PERFORMANCES])
        rail.addStretch(1)
        rail.addWidget(self._upload)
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
