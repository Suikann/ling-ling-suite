# -*- coding: utf-8 -*-
"""
新的主視窗測試（offscreen）

真的打開新的主視窗，用滑鼠與鍵盤操作，只看畫面上的字、能不能按與存下來的偏好；系統的深淺色換成替身，偏好寫到臨時資料夾。
"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'src'))

from PySide6.QtCore import QEvent, QObject, QPoint, QPointF, QRect, Qt, Signal
from PySide6.QtGui import QColor, QKeyEvent, QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QAbstractButton, QApplication, QLabel, QWidget

from core.constants import AppearanceMode
from core.locale import get_locale, phrase, set_locale, t
from services.preferences_service import PreferencesService
from tests.page_layout import layout_problems, out_of_keyboard_reach
from ui.app import look
from ui.app.messages import Notice
from ui.app.parts import Choice
from ui.app.system_appearance import SystemAppearance
from ui.app.window import AppWindow, Place

DESKTOP = QRect(0, 0, 1920, 1080)


class FakeSystem(QObject):
    """替身的系統深淺色：測試直接切換"""

    changed = Signal()

    def __init__(self, dark: bool = False):
        """
        Args:
            dark: 系統一開始是不是暗色
        """
        super().__init__()
        self.dark = dark

    def is_dark(self) -> bool:
        """系統現在是不是暗色"""
        return self.dark

    def follow(self, mode):
        """標題列跟著選的外觀；替身沒有標題列"""

    def switch(self, dark: bool):
        """使用者在系統設定切換深淺色"""
        self.dark = dark
        self.changed.emit()


class AppWindowTestCase(unittest.TestCase):
    """打開新的主視窗；偏好放在臨時資料夾，語言測完還原"""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.addCleanup(set_locale, get_locale())
        set_locale("zh_TW")
        folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, folder, True)
        self.preferences_path = os.path.join(folder, "preferences.json")
        self.system = FakeSystem()

    def open_window(self, area: QRect = DESKTOP) -> AppWindow:
        """像啟動程式那樣讀偏好、開主視窗

        Args:
            area: 螢幕上放得下視窗的範圍
        """
        preferences = PreferencesService(self.preferences_path)
        preferences.load()
        window = AppWindow(preferences, self.system)
        self.addCleanup(window.deleteLater)
        self.addCleanup(window.close)
        window.open_centered(area)
        self.app.processEvents()
        return window

    def activate(self, window: AppWindow):
        """切到這個視窗，等到它真的是作用中的（qWaitForWindowActive 在離螢幕時會提早回報）"""
        window.activateWindow()
        for _step in range(100):
            self.app.processEvents()
            if window.isActiveWindow():
                return
            QTest.qWait(20)
        self.fail("視窗沒有變成作用中")

    def button(self, window: QWidget, words: str) -> QAbstractButton:
        """畫面上寫著這幾個字的按鈕"""
        found = [b for b in window.findChildren(QAbstractButton) if b.text() == words and b.isVisible()]
        self.assertEqual(len(found), 1, f"「{words}」應該剛好一顆")
        return found[0]

    def click(self, window: QWidget, words: str):
        """用滑鼠按寫著這幾個字的按鈕"""
        QTest.mouseClick(self.button(window, words), Qt.LeftButton)
        self.app.processEvents()

    def choose(self, window: QWidget, name: str, value):
        """在設定頁用鍵盤把一項換成某個值

        Args:
            window: 主視窗，停在設定頁
            name: 那一項的名稱
            value: 要換成的值
        """
        choice = next(c for c in window.findChildren(Choice) if c.accessibleName() == name)
        for key in (Qt.Key_Up, Qt.Key_Down):
            for _step in range(choice.count()):
                if choice.value() == value:
                    break
                QTest.keyClick(choice, key)
        self.assertEqual(choice.value(), value)
        self.app.processEvents()

    def words_on(self, window: QWidget) -> list:
        """畫面上看得到的每一段文字"""
        self.app.processEvents()
        return [label.text() for label in window.findChildren(QLabel) if label.isVisible()]


class TestLaunch(unittest.TestCase):
    """平常打開的是舊視窗，加啟動參數才是新的"""

    # 跑真的 main()，只把事件迴圈換成「說出打開了哪個視窗就結束」
    SCRIPT = """
import sys
sys.path.insert(0, sys.argv.pop(1))
from PySide6.QtWidgets import QApplication
import main
def tell(app):
    app.processEvents()
    print("opened", *(type(window).__name__ for window in app.topLevelWidgets() if window.isVisible()))
    return 0
QApplication.exec = tell
main.main()
"""

    def opened_by(self, *arguments: str) -> str:
        """以這些參數啟動，打開的視窗是哪一種

        Args:
            arguments: 啟動參數
        """
        folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, folder, True)
        environment = dict(
            os.environ, QT_QPA_PLATFORM="offscreen",
            **dict.fromkeys(("XDG_CONFIG_HOME", "APPDATA", "XDG_DATA_HOME", "LOCALAPPDATA"), folder),
        )
        source = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src")
        done = subprocess.run(
            [sys.executable, "-c", self.SCRIPT, source, *arguments], env=environment, capture_output=True, text=True, timeout=120,
        )
        self.assertEqual(done.returncode, 0, done.stderr)
        return next(line for line in done.stdout.splitlines() if line.startswith("opened"))

    def test_the_old_window_opens_without_the_flag(self):
        self.assertEqual(self.opened_by(), "opened MainWindow")

    def test_the_new_window_opens_with_the_flag(self):
        self.assertEqual(self.opened_by("--new-window"), "opened AppWindow")


class TestPlaces(AppWindowTestCase):
    """最左邊那一欄：點了就換一頁"""

    def test_clicking_a_place_shows_its_page(self):
        window = self.open_window()
        self.assertIn("譜庫還沒有曲目", self.words_on(window))
        self.click(window, "演出")
        self.assertIn("還沒有演出", self.words_on(window))
        self.assertNotIn("譜庫還沒有曲目", self.words_on(window))
        self.click(window, "設定")
        self.assertIn("介面語言", self.words_on(window))
        self.click(window, "譜庫")
        self.assertIn("譜庫還沒有曲目", self.words_on(window))

    def test_the_place_you_are_in_stays_lit(self):
        window = self.open_window()
        lit = lambda: [words for words in ("譜庫", "演出", "設定") if self.button(window, words).isChecked()]
        self.assertEqual(lit(), ["譜庫"])
        self.click(window, "演出")
        self.assertEqual(lit(), ["演出"])
        self.click(window, "演出")
        self.assertEqual(lit(), ["演出"])

    def test_the_leftmost_column_is_as_wide_as_it_was_drawn(self):
        """72；字放不下時（英文，或這台電腦沒有中文字型）才照字撐寬"""
        window = self.open_window()
        self.app.processEvents()
        buttons = [self.button(window, words) for words in ("譜庫", "演出", "沒登入", "復原", "設定")]
        needed = max(button.sizeHint().width() for button in buttons) + 2 * 8
        self.assertEqual(buttons[0].parentWidget().width(), max(72, needed))

    def test_undo_cannot_be_pressed_when_there_is_nothing_to_undo(self):
        window = self.open_window()
        self.assertFalse(self.button(window, "復原").isEnabled())
        undone = []
        window.set_undo(lambda: undone.append("改名"))
        self.click(window, "復原")
        self.assertEqual(undone, ["改名"])
        window.set_undo(None)
        self.assertFalse(self.button(window, "復原").isEnabled())

    def test_the_upload_state_says_the_catalog_is_only_on_this_computer(self):
        window = self.open_window()
        self.click(window, "沒登入")
        self.assertIn("譜庫只在這台電腦", self.words_on(window))


class TestAppearance(AppWindowTestCase):
    """外觀：跟隨系統、亮色、暗色，選了立即生效"""

    def assert_dressed(self, window: AppWindow, colors: look.Colors):
        """最左欄與這一頁的底都是這組顏色

        Args:
            window: 主視窗
            colors: 應該是哪一組
        """
        self.app.processEvents()
        shown = window.grab().toImage()
        self.assertEqual(shown.pixelColor(1, 300).name(), colors.rail)
        self.assertEqual(shown.pixelColor(window.width() - 40, 500).name(), colors.canvas)
        button = self.button(window, "演出")
        drawn = button.grab(QRect(0, 0, button.width(), look.RAIL_ICON + 8)).toImage()
        lines = [drawn.pixelColor(x, y).lightness() for x in range(drawn.width()) for y in range(drawn.height())]
        ground, text = QColor(colors.rail).lightness(), QColor(colors.text).lightness()
        farthest = max(lines, key=lambda lightness: abs(lightness - ground))
        self.assertLess(abs(farthest - text), abs(farthest - ground), "圖示的顏色沒有跟著換")

    def saved(self) -> dict:
        """現在存在偏好檔裡的"""
        with open(self.preferences_path, encoding="utf-8") as f:
            return json.load(f)

    def save(self, **preferences):
        """先存好一份偏好檔"""
        with open(self.preferences_path, "w", encoding="utf-8") as f:
            json.dump(preferences, f)

    def test_a_new_installation_follows_the_system(self):
        self.system.dark = True
        window = self.open_window()
        self.assert_dressed(window, look.DARK)
        self.system.switch(dark=False)
        self.assert_dressed(window, look.LIGHT)
        self.system.switch(dark=True)
        self.assert_dressed(window, look.DARK)

    def test_an_appearance_saved_by_an_older_version_is_kept(self):
        self.save(appearance_mode="Dark")
        self.assert_dressed(self.open_window(), look.DARK)

    def test_an_appearance_that_makes_no_sense_follows_the_system(self):
        for unreadable in ("Sepia", None, 3, []):
            with self.subTest(saved=unreadable):
                self.save(appearance_mode=unreadable)
                self.assert_dressed(self.open_window(), look.LIGHT)

    def test_choosing_an_appearance_takes_effect_at_once_and_is_remembered(self):
        window = self.open_window()
        window.go(Place.SETTINGS)
        self.choose(window, "外觀", AppearanceMode.DARK)
        self.assert_dressed(window, look.DARK)
        self.assertEqual(self.saved()["appearance_mode"], "Dark")
        self.assert_dressed(self.open_window(), look.DARK)
        self.choose(window, "外觀", AppearanceMode.LIGHT)
        self.assert_dressed(window, look.LIGHT)

    def test_a_chosen_appearance_does_not_change_with_the_system(self):
        window = self.open_window()
        window.go(Place.SETTINGS)
        self.choose(window, "外觀", AppearanceMode.LIGHT)
        self.system.switch(dark=True)
        self.assert_dressed(window, look.LIGHT)
        self.choose(window, "外觀", AppearanceMode.SYSTEM)
        self.assert_dressed(window, look.DARK)

    def test_choosing_with_an_unwritable_preference_file_still_takes_effect_and_says_so(self):
        os.mkdir(self.preferences_path)
        window = self.open_window()
        window.go(Place.SETTINGS)
        self.choose(window, "外觀", AppearanceMode.DARK)
        self.assert_dressed(window, look.DARK)
        failed = lambda: [words for words in self.words_on(window) if words.startswith("設定存不下來")]
        self.assertEqual(len(failed()), 1)
        os.rmdir(self.preferences_path)
        self.choose(window, "外觀", AppearanceMode.LIGHT)
        self.assertEqual(failed(), [])

    def test_the_wheel_over_a_choice_does_not_change_it(self):
        window = self.open_window()
        window.go(Place.SETTINGS)
        self.app.processEvents()
        choice = next(c for c in window.findChildren(Choice) if c.accessibleName() == "外觀")
        middle = QPointF(choice.rect().center())
        self.app.sendEvent(choice, QWheelEvent(
            middle, choice.mapToGlobal(middle), QPoint(), QPoint(0, -120), Qt.NoButton, Qt.NoModifier, Qt.NoScrollPhase, False,
        ))
        self.assertEqual(choice.value(), AppearanceMode.SYSTEM)


class TestSystemAppearance(unittest.TestCase):
    """真的系統深淺色（這個平台的 Qt 能指定時才測）"""

    def test_reports_the_scheme_and_when_it_changes(self):
        QApplication.instance() or QApplication([])
        system = SystemAppearance()
        self.addCleanup(system.follow, AppearanceMode.SYSTEM)
        changes = []
        system.changed.connect(lambda: changes.append(system.is_dark()))
        system.follow(AppearanceMode.LIGHT)
        system.follow(AppearanceMode.DARK)
        if QApplication.styleHints().colorScheme() != Qt.ColorScheme.Dark:
            self.skipTest("這個平台不能指定深淺色")
        self.assertTrue(system.is_dark())
        self.assertEqual(changes[-1:], [True])
        system.follow(AppearanceMode.LIGHT)
        self.assertFalse(system.is_dark())
        self.assertEqual(changes[-1:], [False])


class TestLanguage(AppWindowTestCase):
    """介面語言：選了立即換，人留在原本那一頁"""

    def test_switching_language_rewrites_everything_and_stays_on_the_page(self):
        window = self.open_window()
        window.set_notice("expired", Notice(phrase("window.upload.signed_out")))
        window.say(phrase("window.upload.only_here"), undo=print)
        self.click(window, "設定")
        self.choose(window, "介面語言", "en")
        for words in ("Settings", "Interface", "Language", "Appearance", "Not signed in", "The catalog is only on this computer"):
            with self.subTest(words=words):
                self.assertIn(words, self.words_on(window))
        self.assertTrue(self.button(window, "Settings").isChecked())
        self.assertEqual(window.windowTitle(), t("app.title"))
        told = next(label for label in window.findChildren(QLabel) if label.text() == "The catalog is only on this computer")
        self.assertGreaterEqual(told.width(), told.sizeHint().width())
        choice = next(c for c in window.findChildren(Choice) if c.accessibleName() == "Appearance")
        self.assertEqual([choice.itemText(i) for i in range(choice.count())], ["Match system", "Light", "Dark"])
        self.click(window, "Catalog")
        self.assertIn("No pieces in the catalog yet", self.words_on(window))
        leftover = [words for words in self.words_on(window) if re.search(r"[\u4e00-\u9fff]", words)]
        self.assertEqual(leftover, [])

    def test_the_language_is_remembered(self):
        window = self.open_window()
        self.click(window, "設定")
        self.choose(window, "介面語言", "en")
        preferences = PreferencesService(self.preferences_path)
        preferences.load()
        self.assertEqual(preferences.get("language"), "en")


class TestWindowSize(AppWindowTestCase):
    """視窗大小記住，每次置中；螢幕放不下時縮到放得下"""

    def assert_centered(self, window: AppWindow, area: QRect):
        """連同標題列整個在範圍正中間

        Args:
            window: 主視窗
            area: 螢幕上放得下視窗的範圍
        """
        frame = window.frameGeometry()
        self.assertTrue(area.contains(frame), f"{frame} 超出 {area}")
        self.assertAlmostEqual(frame.center().x(), area.center().x(), delta=1)
        self.assertAlmostEqual(frame.center().y(), area.center().y(), delta=1)

    def test_opens_centered_the_first_time(self):
        window = self.open_window()
        self.assertEqual((window.width(), window.height()), (1400, 880))
        self.assert_centered(window, DESKTOP)

    def test_opens_with_the_size_it_was_closed_with_centered_again(self):
        window = self.open_window()
        window.resize(1010, 720)
        window.move(5, 5)
        window.close()
        window = self.open_window()
        self.assertEqual((window.width(), window.height()), (1010, 720))
        self.assert_centered(window, DESKTOP)

    def test_shrinks_to_a_screen_that_is_too_small(self):
        for area in (QRect(0, 0, 1366, 728), QRect(0, 24, 820, 500), QRect(1920, 0, 1280, 672)):
            with self.subTest(area=area):
                self.assert_centered(self.open_window(area), area)

    def test_a_size_that_makes_no_sense_opens_with_the_default_one(self):
        for unreadable in (None, [], [1000], ["寬", "高"], {"寬": 1000}, [10 ** 12, 700]):
            with self.subTest(saved=unreadable):
                with open(self.preferences_path, "w", encoding="utf-8") as f:
                    json.dump({"window_size": unreadable}, f)
                window = self.open_window()
                self.assertEqual((window.width(), window.height()), (1400, 880))

    def test_a_maximized_window_opens_maximized_and_keeps_its_own_size(self):
        window = self.open_window()
        window.resize(1010, 720)
        window.showMaximized()
        self.app.processEvents()
        window.close()
        window = self.open_window()
        self.assertTrue(window.isMaximized())
        window.showNormal()
        self.app.processEvents()
        self.assertEqual((window.width(), window.height()), (1010, 720))
        window.close()
        self.assertFalse(self.open_window().isMaximized())

    def test_closing_with_an_unwritable_preference_file_still_closes(self):
        window = self.open_window()
        os.mkdir(self.preferences_path)
        self.assertTrue(window.close())


class TestKeyboard(AppWindowTestCase):
    """只用鍵盤也能用；外框只在用鍵盤移動時出現"""

    def outlined(self, window: AppWindow) -> list:
        """畫著外框的按鈕"""
        self.app.processEvents()
        found = []
        for button in window.findChildren(QAbstractButton):
            if button.isVisible() and self.edge(button) in (look.LIGHT.accent_text, look.LIGHT.text, look.LIGHT.on_toast):
                found.append(button.text())
        return found

    def edge(self, widget: QWidget) -> str:
        """元件上緣正中間的顏色：有外框時是外框的"""
        self.app.processEvents()
        return widget.grab().toImage().pixelColor(widget.width() // 2, 0).name()

    def test_the_outline_follows_the_keyboard_and_leaves_with_the_mouse(self):
        window = self.open_window()
        self.activate(window)
        self.assertEqual(self.outlined(window), [])
        self.click(window, "演出")
        self.assertEqual(self.outlined(window), [])
        QTest.keyClick(QApplication.focusWidget(), Qt.Key_Tab)
        self.assertEqual(self.outlined(window), ["沒登入"])
        QTest.keyClick(QApplication.focusWidget(), Qt.Key_Backtab)
        self.assertEqual(self.outlined(window), ["演出"])
        self.click(window, "演出")
        self.assertEqual(self.outlined(window), [])
        self.button(window, "設定").setFocus()  # 換頁時程式自己移的
        self.assertEqual(self.outlined(window), [])

    def test_no_outline_when_what_the_mouse_pressed_goes_away(self):
        """按了之後那顆按鈕消失或按不下去，Qt 會把焦點推給下一個；沒有用鍵盤就不畫"""
        window = self.open_window()
        self.activate(window)
        window.set_undo(lambda: window.set_undo(None))
        self.click(window, "復原")
        self.assertEqual(self.outlined(window), [])
        window.set_notice("sheet", Notice("改了 1 處"))
        self.click(window, "先不理")
        self.assertEqual(self.outlined(window), [])
        window.say("改名了", undo=print)
        self.app.processEvents()
        undo = next(b for b in window.findChildren(QAbstractButton) if b.text() == "復原" and b.isEnabled())
        QTest.mouseClick(undo, Qt.LeftButton)
        self.assertEqual(self.outlined(window), [])

    def test_the_outline_moves_on_when_what_the_keyboard_pressed_goes_away(self):
        window = self.open_window()
        self.activate(window)
        window.set_undo(lambda: window.set_undo(None))
        for _step in range(4):
            QTest.keyClick(QApplication.focusWidget() or window, Qt.Key_Tab)
            if self.outlined(window) == ["復原"]:
                break
        QTest.keyClick(QApplication.focusWidget(), Qt.Key_Return)
        self.assertEqual(self.outlined(window), ["設定"])

    def test_the_outline_is_still_there_after_a_choice_was_opened_and_closed(self):
        window = self.open_window()
        self.activate(window)
        self.click(window, "設定")
        QTest.keyClick(QApplication.focusWidget(), Qt.Key_Tab)
        choice = QApplication.focusWidget()
        self.assertIsInstance(choice, Choice)
        self.assertEqual(self.edge(choice), look.LIGHT.accent_text)
        for closing in (Qt.Key_Escape, Qt.Key_Return):
            with self.subTest(closing=closing):
                QTest.keyClick(choice, Qt.Key_Return)
                self.assertTrue(choice.view().isVisible())
                QTest.keyClick(choice.view(), closing)
                self.assertFalse(choice.view().isVisible())
                self.app.processEvents()
                self.activate(window)  # 離螢幕時選單關掉後，視窗要自己切回來
                self.assertTrue(choice.hasFocus())
                self.assertEqual(self.edge(choice), look.LIGHT.accent_text)

    def test_the_only_outline_is_ours(self):
        """Qt 自己的焦點框（字外面的淡藍框）不出現：除了外圈，畫面跟沒有焦點時一樣"""
        window = self.open_window()
        self.activate(window)
        window.set_notice("sheet", Notice("改了 1 處"))
        self.app.processEvents()
        button = self.button(window, "先不理")
        inside = button.rect().adjusted(4, 4, -4, -4)
        before = button.grab(inside).toImage()
        for _step in range(12):
            QTest.keyClick(QApplication.focusWidget() or window, Qt.Key_Tab)
            if button.hasFocus():
                break
        self.assertEqual(self.outlined(window), ["先不理"])
        self.assertEqual(button.grab(inside).toImage(), before)

    def test_holding_enter_presses_once(self):
        window, undone = self.open_window(), []
        window.set_undo(lambda: undone.append(True))
        button = self.button(window, "復原")
        for repeated in (False, True, True):
            self.app.sendEvent(button, QKeyEvent(QEvent.KeyPress, Qt.Key_Return, Qt.NoModifier, "\r", repeated))
        self.assertEqual(undone, [True])

    def test_space_and_enter_press_what_the_keyboard_is_on(self):
        for key in (Qt.Key_Space, Qt.Key_Return, Qt.Key_Enter):
            with self.subTest(key=key):
                window = self.open_window()
                button = self.button(window, "設定")
                button.setFocus(Qt.TabFocusReason)
                QTest.keyClick(button, key)
                self.assertIn("介面語言", self.words_on(window))

    def test_enter_opens_a_choice(self):
        window = self.open_window()
        self.click(window, "設定")
        choice = window.findChildren(Choice)[0]
        QTest.keyClick(choice, Qt.Key_Return)
        self.assertTrue(choice.view().isVisible())
        choice.hidePopup()


class TestMessages(AppWindowTestCase):
    """上方的提示與下方的一句話"""

    def test_a_notice_stays_until_it_is_settled(self):
        window = self.open_window()
        pressed = []
        window.set_notice("expired", Notice("Google 登入過期了", (("重新登入", lambda: pressed.append(True)),), urgent=True))
        self.assertIn("Google 登入過期了", self.words_on(window))
        self.click(window, "重新登入")
        self.assertEqual(pressed, [True])
        self.click(window, "演出")
        self.assertIn("Google 登入過期了", self.words_on(window))
        window.set_notice("expired", None)
        self.assertNotIn("Google 登入過期了", self.words_on(window))

    def test_the_same_matter_is_only_listed_once(self):
        window = self.open_window()
        window.set_notice("sheet", Notice("改了 1 處"))
        window.set_notice("overdue", Notice("演完了"))
        window.set_notice("sheet", Notice("改了 2 處"))
        shown = [words for words in self.words_on(window) if words.startswith(("改了", "演完"))]
        self.assertCountEqual(shown, ["改了 2 處", "演完了"])
        self.assertLess(self.top_of(window, "改了 2 處"), self.top_of(window, "演完了"))

    def top_of(self, window: AppWindow, words: str) -> int:
        """這段文字在視窗裡多高的位置"""
        self.app.processEvents()
        label = next(label for label in window.findChildren(QLabel) if label.text() == words and label.isVisible())
        return label.mapTo(window, QPoint(0, 0)).y()

    def test_a_dismissed_notice_comes_back_only_when_it_happens_again(self):
        window = self.open_window()
        window.set_notice("sheet", Notice("改了 1 處"))
        self.click(window, "先不理")
        self.assertNotIn("改了 1 處", self.words_on(window))
        window.set_notice("sheet", Notice("改了 2 處"))
        self.assertNotIn("改了 2 處", self.words_on(window))
        window.set_notice("sheet", None)
        window.set_notice("sheet", Notice("改了 3 處"))
        self.assertIn("改了 3 處", self.words_on(window))

    def test_a_notice_too_long_for_the_window_can_be_read_in_full(self):
        window = self.open_window()
        window.resize(900, 600)
        words = "「神遊浯州醉金城與薰風的聯合公演」" * 12 + "演完了"
        window.set_notice("overdue", Notice(words, (("去收回", print), ("這場不收回", print))))
        self.app.processEvents()
        label = next(label for label in window.findChildren(QLabel) if label.text() == words)
        self.assertLess(label.width(), label.sizeHint().width())
        self.assertEqual(label.toolTip(), words)

    def test_something_done_can_be_undone_from_the_words_below(self):
        window = self.open_window()
        undone = []
        window.say("「二胡」改成「高胡」", undo=lambda: undone.append(True))
        self.assertIn("「二胡」改成「高胡」", self.words_on(window))
        undo = [b for b in window.findChildren(QAbstractButton) if b.text() == "復原" and b.isVisible() and b.isEnabled()]
        self.assertEqual(len(undo), 1)
        QTest.mouseClick(undo[0], Qt.LeftButton)
        self.assertEqual(undone, [True])
        self.assertNotIn("「二胡」改成「高胡」", self.words_on(window))

    def test_undoing_can_say_what_happened_in_the_same_place(self):
        window = self.open_window()
        window.say("改名了", undo=lambda: window.say("改回來了"))
        next(b for b in window.findChildren(QAbstractButton) if b.text() == "復原" and b.isEnabled()).click()
        self.assertIn("改回來了", self.words_on(window))

    def test_the_words_below_leave_by_themselves(self):
        window = self.open_window()
        window.say("匯出了 3 份")
        self.assertIn("匯出了 3 份", self.words_on(window))
        for _step in range(80):
            QTest.qWait(50)
            if "匯出了 3 份" not in self.words_on(window):
                return
        self.fail("過了 4 秒還在")

    def test_long_words_below_stay_inside_the_window(self):
        window = self.open_window()
        window.resize(900, 600)
        window.say("神遊浯州醉金城" * 20, undo=print)
        self.app.processEvents()
        toast = next(b for b in window.findChildren(QAbstractButton) if b.text() == "復原" and b.isEnabled()).parentWidget()
        self.assertTrue(window.rect().contains(toast.geometry()))


class TestLayout(AppWindowTestCase):
    """各種寬度下對齊、不截字、不重疊；鍵盤碰得到每一個能按的"""

    def each_page(self):
        """每種語言的每一頁，上方有兩件事、下方正說著一句話"""
        window = self.open_window()
        window.set_notice("broken", Notice("「薰風」發到一半斷線，還有 3 首未發", (("接著發", print),), urgent=True))
        window.set_notice("overdue", Notice("「薰風」演完了，譜還在華夏上", (("去收回", print), ("這場不收回", print))))
        window.set_undo(print)
        for language in ("zh_TW", "en"):
            window.go(Place.SETTINGS)
            self.choose(window, "介面語言" if get_locale() == "zh_TW" else "Language", language)
            for place in Place:
                window.go(place)
                yield window, language, place

    def test_every_page_is_tidy_at_every_width(self):
        for window, language, place in self.each_page():
            with self.subTest(language=language, place=place):
                self.assertEqual(layout_problems(window.centralWidget()), [])

    def test_the_keyboard_reaches_everything_that_can_be_pressed(self):
        for window, language, place in self.each_page():
            window.say("改名了", undo=print)
            with self.subTest(language=language, place=place):
                self.assertEqual(out_of_keyboard_reach(window), [])


if __name__ == "__main__":
    unittest.main()
