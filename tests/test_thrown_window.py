# -*- coding: utf-8 -*-
"""
主視窗：換譜、對調、刪除，看以前的譜與在設定裡找回來
"""
import errno
import os
import sys
import unittest
from datetime import timedelta
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PySide6.QtCore import QMimeData, QPoint, QPointF, Qt, QUrl
from PySide6.QtGui import QContextMenuEvent, QDragEnterEvent, QDragLeaveEvent, QDragMoveEvent, QDropEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QAbstractButton, QApplication, QFrame, QLabel, QScrollArea

from core.catalog_constants import SHEET_EDITIONS, SHEET_PARTS, SHEET_PERFORMANCES
from core.locale import get_locale
from ui.app.compare_bar import CompareBar
from ui.app.score_pane import ScorePane
from ui.app.score_view import ScoreView
from ui.app.thrown_card import ThrownCard
from ui.app.voice_list import VoiceList
from ui.app.window import Place
from tests.app_window_case import AppWindowTestCase
from tests.catalog_core_case import add_places, read_as_one, score_folder
from tests.page_layout import layout_problems, out_of_keyboard_reach
from tests.synthetic_pdfs import file_digest, numbered_pdf

VOICES = ("梆笛", "高音笙", "琵琶", "二胡")


class ThrownTestCase(AppWindowTestCase):
    """換譜、刪除、看以前的譜：怎麼做、怎麼看；window、core、pane、voices 與 piece_id 由子類別的 setUp 準備"""

    # --- 做 ---

    def look_at(self, voice: str):
        """點樂器表的一個聲部"""
        self.click_words(self.window, "樂器表", voice)
        self.wait_until_drawn()

    def wait_until_drawn(self):
        """看得到譜時等它畫好"""
        view = self.pane.findChild(ScoreView)
        if view.isVisible():
            self.wait_for(view.is_drawn, "譜畫好")

    def open_menu(self, *path: str, button: str = "更多") -> list:
        """按看譜上方的一顆按鈕，一層一層打開到 path 那裡，交出那一層寫了什麼（分隔線是空字串）"""
        self.click(self.pane, button)
        menu = QApplication.activePopupWidget()
        for words in path:
            action = next(action for action in menu.actions() if action.text() == words)
            menu.setActiveAction(action)
            menu = action.menu()
            menu.popup(QPoint(10, 10))
            self.app.processEvents()
        return [action.text() for action in menu.actions()]

    def close_menus(self):
        """收起打開的選單"""
        while QApplication.activePopupWidget():
            QApplication.activePopupWidget().close()
            self.app.processEvents()

    def pick(self, words: str, *path: str, button: str = "更多"):
        """按看譜上方的一顆按鈕，選裡面的一項"""
        self.open_menu(*path, button=button)
        self.pick_from_menu(words)
        self.close_menus()
        self.finish()

    def finish(self):
        """背景的事做完，畫面也重寫好"""
        page = self.window._catalog
        self.wait_for(page.can_import, "放好譜")
        self.app.processEvents()
        self.wait_until_drawn()

    def new_score(self, name: str = "new") -> str:
        """使用者電腦上的另一份譜，兩頁"""
        return numbered_pdf(os.path.join(self.outside, f"{name}.pdf"), name, pages=2)

    def replace(self, voice: str, path: str = ""):
        """把一個聲部換成另一份"""
        self.look_at(voice)
        self.picker.chosen_score = path or self.new_score()
        self.pick("選另一個檔案…", "換成別的譜")

    # --- 看 ---

    def part_id(self, voice: str) -> str:
        """一個聲部的分譜編號"""
        return next(each.part_id for each in self.core.view.piece(self.piece_id).voices if each.name == voice)

    def said(self) -> str:
        """下方那句話"""
        return next((label.text() for label in self.window._toast.findChildren(QLabel) if label.isVisible()), "")

    def shown_buttons(self) -> list:
        """看譜那一欄看得到的按鈕，由左到右，不含右下角的縮放"""
        found = [
            each for each in self.pane.findChildren(QAbstractButton)
            if each.isVisible() and each.text() and not self.pane.findChild(ScoreView).isAncestorOf(each)
        ]
        return [each.text() for each in sorted(found, key=lambda each: each.mapTo(self.pane, QPoint(0, 0)).x())]

    def missing(self) -> list:
        """缺譜的聲部"""
        piece = self.core.view.piece(self.piece_id)
        return [voice.name for voice in piece.voices if voice.missing]

    def score_of(self, voice: str) -> str:
        """一個聲部的譜的內容"""
        piece = self.core.view.piece(self.piece_id)
        return next(each.md5 for each in piece.voices if each.name == voice)

    def on_pane(self) -> list:
        """看譜那一欄寫的字"""
        return self.words_on(self.pane)

    def showing(self) -> str:
        """看譜那一欄看的是哪一份的內容"""
        return os.path.splitext(os.path.basename(self.pane.findChild(ScoreView)._path))[0]


class ThrownWindowTestCase(ThrownTestCase):
    """打開「將進酒」：總譜與四個聲部，每份三頁"""

    def setUp(self):
        super().setUp()
        names = ["00-將進酒-總譜.pdf", *(f"0{number}-將進酒-{voice}.pdf" for number, voice in enumerate(VOICES, start=1))]
        folder = score_folder(self.outside, "將進酒", *names)
        for number, name in enumerate(names):
            numbered_pdf(os.path.join(folder, name), f"score {number}", pages=3)
        core = self.open_core()
        self.piece_id = core.import_piece(read_as_one(core, [folder]).chosen())
        core.stop()
        self.window = self.open_window()
        self.core = self.catalogs.core
        self.pane, self.voices = self.window.findChild(ScorePane), self.window.findChild(VoiceList)


class TestReplacing(ThrownWindowTestCase):
    """「更多」與「放入譜」"""

    def test_the_menu_lists_only_what_can_be_done(self):
        self.look_at("二胡")
        self.assertEqual(self.open_menu(), ["旋轉", "換成別的譜", "", "刪除這份譜", "刪除聲部和它的譜"])
        self.close_menus()
        self.click_words(self.window, "樂器表", "總譜")
        self.assertEqual(self.open_menu(), ["旋轉", "換成別的譜", "", "刪除這份譜"])
        self.close_menus()
        self.replace("二胡")
        self.assertEqual(self.open_menu(), ["旋轉", "換成別的譜", "以前的譜", "", "刪除這份譜", "刪除聲部和它的譜"])
        self.close_menus()
        old, = self.open_menu("以前的譜")
        self.assertRegex(old, r"^今天 \d\d:\d\d 換掉的　3 頁$")
        self.close_menus()
        self.core.add_voice(self.piece_id, "", "中胡")
        self.app.processEvents()
        self.look_at("中胡")
        self.assertEqual((self.shown_buttons(), self.open_menu()), (["放入譜", "更多", "收起譜"], ["刪除聲部"]))

    def test_a_score_is_replaced_and_the_original_file_is_left_alone(self):
        path = self.new_score()
        os.utime(path, (1_600_000_000, 1_600_000_000))
        before, was = (file_digest(path), os.stat(path).st_mtime_ns), self.score_of("二胡")
        self.replace("二胡", path)
        self.assertNotEqual(self.score_of("二胡"), was)
        self.assertEqual(self.said(), "換了「二胡」的譜")
        self.assertIn("2 頁", self.on_pane())
        self.click(self.window._toast, "復原")
        self.assertEqual(self.score_of("二胡"), was)
        self.assertEqual((file_digest(path), os.stat(path).st_mtime_ns), before)

    def test_choosing_nothing_changes_nothing(self):
        turns = self.core.turns
        self.look_at("二胡")
        self.pick("選另一個檔案…", "換成別的譜")
        self.assertEqual(self.core.turns, turns)

    def test_a_file_that_cannot_be_opened_is_not_put_in(self):
        path, was = os.path.join(self.outside, "壞的.pdf"), self.score_of("二胡")
        with open(path, "wb") as f:
            f.write(b"not a pdf")
        self.replace("二胡", path)
        self.assertEqual(self.score_of("二胡"), was)
        self.assertIn("壞的.pdf打不開，沒有換", self.words_on(self.window))

    def test_two_scores_change_places(self):
        first, second = self.score_of("梆笛"), self.score_of("二胡")
        self.look_at("二胡")
        self.assertEqual(self.open_menu("換成別的譜", "跟別的聲部對調"), ["總譜", "梆笛", "高音笙", "琵琶"])
        self.close_menus()
        self.pick("梆笛", "換成別的譜", "跟別的聲部對調")
        self.assertEqual((self.score_of("梆笛"), self.score_of("二胡")), (second, first))
        self.assertEqual(self.said(), "「二胡」和「梆笛」的譜對調了")

    def test_deleting_the_score_and_deleting_the_voice_are_two_things(self):
        self.look_at("琵琶")
        self.pick("刪除這份譜")
        self.assertEqual((self.missing(), self.said()), (["琵琶"], "刪除了「琵琶」的譜"))
        self.assertIn("缺琵琶的譜", self.on_pane())
        self.assertIn("把 PDF 拖到這裡就補上", self.on_pane())
        self.assertEqual(self.open_menu("跟別的聲部對調", button="放入譜"), ["總譜", "梆笛", "高音笙", "二胡"])
        self.close_menus()
        self.look_at("高音笙")
        self.pick("刪除聲部和它的譜")
        self.assertEqual(self.said(), "刪除了聲部「高音笙」和它的譜")
        self.assertNotIn("高音笙", [voice.name for voice in self.core.view.piece(self.piece_id).voices])

    def test_a_missing_score_is_put_in_from_the_menu(self):
        self.look_at("琵琶")
        self.pick("刪除這份譜")
        self.picker.chosen_score = self.new_score()
        self.pick("選另一個檔案…", button="放入譜")
        self.assertEqual((self.missing(), self.said()), ([], "補上了「琵琶」"))


class TestChangedMeanwhile(ThrownWindowTestCase):
    """人看著、按著的時候背後換了內容：換了就不做，不會動到沒有看到的那一份"""

    def elsewhere(self, voice: str = "二胡") -> str:
        """背後把一個聲部的譜換成另一份，回傳新的內容"""
        part_id = next(each.part_id for each in self.core.view.piece(self.piece_id).voices if each.name == voice)
        self.core.put_score(self.piece_id, "", part_id, self.new_score(f"elsewhere{self.core.turns}"))
        QTest.qWait(50)
        return self.score_of(voice)

    def test_a_menu_opened_before_the_change_does_nothing(self):
        for name, path in (("刪除這份譜", ()), ("刪除聲部和它的譜", ()), ("梆笛", ("換成別的譜", "跟別的聲部對調"))):
            with self.subTest(name=name):
                self.look_at("二胡")
                first = self.score_of("梆笛")
                self.open_menu(*path)
                now = self.elsewhere()
                self.pick_from_menu(name)
                self.close_menus()
                self.assertEqual((self.score_of("二胡"), self.score_of("梆笛")), (now, first))
                self.assertEqual(self.said(), "這份剛剛換過了，沒有動它")

    def test_the_voice_that_was_open_when_choosing_a_file_is_the_one_replaced(self):
        """選檔的視窗開著時，背後換了那一份就不換；人看著的換成別的聲部也不會換錯"""
        self.look_at("二胡")
        others = {voice: self.score_of(voice) for voice in ("梆笛", "高音笙", "琵琶")}
        now = []

        def choose(_parent):
            """選檔的時候背後換了"""
            now.append(self.elsewhere())
            self.click_words(self.window, "樂器表", "梆笛")
            return self.new_score()
        self.picker.score = choose
        self.pick("選另一個檔案…", "換成別的譜")
        self.assertEqual(self.score_of("二胡"), now[0])
        self.assertEqual({voice: self.score_of(voice) for voice in others}, others)

    def test_a_menu_opened_before_the_voice_was_removed_says_so(self):
        self.replace("二胡")
        olds = self.open_menu("以前的譜")
        for name, path in ((olds[0], ("以前的譜",)), ("刪除這份譜", ()), ("梆笛", ("換成別的譜", "跟別的聲部對調"))):
            with self.subTest(name=name):
                self.close_menus()
                self.look_at("二胡")
                self.open_menu(*path)
                self.remove("二胡")
                QTest.qWait(50)
                self.pick_from_menu(name)
                self.close_menus()
                self.assertEqual((self.said(), self.missing()), ("這個聲部已經被別台電腦刪掉了", []))
                self.assertEqual(self.shown_buttons(), ["切譜", "匯出", "更多", "收起譜"], "不停在以前的譜")
                self.window.undo()
                QTest.qWait(50)

    def test_a_voice_that_got_its_score_is_not_removed_as_a_missing_one(self):
        """開選單、按下垃圾桶時還缺譜，寫的是「刪除聲部」；背後補上了，不能連新的譜一起刪"""
        drawn = self.drawn_list(self.window, "樂器表")

        def from_the_menu():
            """右鍵開選單，選之前補上了"""
            place = self.place_in(drawn, "琵琶")
            QTest.mouseClick(drawn.viewport(), Qt.RightButton, pos=place)
            self.app.sendEvent(drawn.viewport(), QContextMenuEvent(
                QContextMenuEvent.Mouse, place, drawn.viewport().mapToGlobal(place),
            ))
            self.app.processEvents()
            self.elsewhere("琵琶")
            self.pick_from_menu("刪除聲部")
            self.assertEqual(self.said(), "這份剛剛換過了，沒有動它")

        def from_the_trash():
            """按下垃圾桶，放開之前補上了"""
            row = next(row for row in range(drawn.count()) if any(text.words == "琵琶" for text in drawn.texts_in(row)))
            trash = next(text.box.center().toPoint() for text in drawn.texts_in(row) if text.icon == "trash")
            self.hold(drawn, trash, lambda: self.elsewhere("琵琶"))
        for each in (from_the_menu, from_the_trash):
            with self.subTest(each=each.__name__):
                self.core.drop_score(self.part_id("琵琶"))
                self.look_at("琵琶")
                each()
                self.assertEqual((self.names(), self.missing()), (["梆笛", "高音笙", "琵琶", "二胡"], []))

    def test_holding_a_button_while_the_voice_changes_does_nothing(self):
        for words, voice in (("更多", "二胡"), ("切譜", "二胡"), ("放入譜", "琵琶")):
            with self.subTest(words=words):
                if voice == "琵琶":
                    self.core.drop_score(self.part_id("琵琶"))
                self.look_at(voice)
                self.hold_button(self.button(self.pane, words), lambda: self.remove(voice))
                self.assertIsNone(QApplication.activePopupWidget())
                self.assertFalse(self.window._catalog.is_cutting)
                self.assertEqual(self.said(), "這個聲部已經被別台電腦刪掉了")
                self.window.undo()
                QTest.qWait(50)

    def test_putting_back_the_one_that_was_there_when_pressed(self):
        """按住「換回以前的」時，看的換成另一份以前的：不換"""
        for number in range(2):
            self.replace("二胡", self.new_score(f"n{number}"))
        now, olds = self.score_of("二胡"), self.open_menu("以前的譜")
        self.pick_from_menu(olds[0])
        self.close_menus()
        self.wait_until_drawn()
        older = self.core.old_scores(self.part_id("二胡"))[1]
        self.hold_button(self.button(self.pane, "換回以前的"), lambda: self.window._catalog._tools.look_at(older))
        self.finish()
        self.assertEqual((self.score_of("二胡"), self.said()), (now, "這份剛剛換過了，沒有動它"))

    def test_a_piece_that_changed_while_its_menu_was_open_is_not_deleted(self):
        """按的是「刪除這首」或「用預設的」：背後加了樂章、整首刪掉換成別首、有了樂器表，都不做"""
        self.do_something("薰風")
        empty = next(piece.id for piece in self.core.view.pieces if piece.title == "薰風")

        def titles() -> list:
            """譜庫有哪幾首"""
            return sorted(piece.title for piece in self.core.view.pieces)
        for name, button, words, change, said in (
            ("有了樂器表", "用預設的", "", lambda: self.core.add_voice(empty, "", "柳琴"), "這首剛剛在別處改過，沒有動它"),
            ("加了樂章", "刪除這首", "刪除整首", lambda: self.core._change(lambda edits: add_places(edits, empty)), "這首剛剛在別處改過，沒有動它"),
            ("刪掉了", "刪除這首", "刪除整首", lambda: self.core.remove_piece(empty), "已經不在這裡了"),
        ):
            with self.subTest(name=name):
                self.window._catalog.open_piece(empty)
                if button == "刪除這首":
                    self.window._catalog.open_info()
                    if name == "加了樂章":  # 只有一份時按了就刪，沒有選單
                        self.core._change(lambda edits: add_places(edits, empty))
                QTest.qWait(50)
                self.click(self.window, button)
                chosen = words or QApplication.activePopupWidget().actions()[0].text()
                change()
                QTest.qWait(50)
                before = titles(), len(self.core.view.piece(self.piece_id).voices)
                self.pick_from_menu(chosen)
                QTest.qWait(50)
                self.assertEqual((titles(), len(self.core.view.piece(self.piece_id).voices)), before)
                self.assertEqual(self.said(), said)

    def button_of(self, name: str) -> QPoint:
        """設定的清單上，一列的「拿回來」在哪裡"""
        drawn = self.drawn_list(self.window, TestSettings.TITLE)
        row = next(row for row in range(drawn.count()) if any(text.words == name for text in drawn.texts_in(row)))
        return next(text.box.center().toPoint() for text in drawn.texts_in(row) if text.words == "拿回來")

    def remove(self, *voices: str):
        """刪掉幾個聲部"""
        for name in voices:
            self.core.remove_voice(next(each.part_id for each in self.core.view.piece(self.piece_id).voices if each.name == name))

    def names(self) -> list:
        """樂器表現在有哪幾個"""
        return [voice.name for voice in self.core.view.piece(self.piece_id).voices]

    def test_a_list_that_moved_between_press_and_release_takes_nothing_back(self):
        self.remove("梆笛", "高音笙")
        self.window.go(Place.SETTINGS)
        QTest.qWait(50)
        drawn, place = self.drawn_list(self.window, TestSettings.TITLE), self.button_of("高音笙")
        QTest.mousePress(drawn.viewport(), Qt.LeftButton, pos=place)
        self.remove("琵琶")  # 新的在最上面，按著的那一列往下移
        QTest.qWait(50)
        QTest.mouseRelease(drawn.viewport(), Qt.LeftButton, pos=place)
        QTest.qWait(50)
        self.assertEqual(self.names(), ["二胡"])

    def test_pressing_twice_takes_back_only_the_one_that_was_there(self):
        self.remove("梆笛", "高音笙", "琵琶")
        self.window.go(Place.SETTINGS)
        QTest.qWait(50)
        drawn, place = self.drawn_list(self.window, TestSettings.TITLE), self.button_of("琵琶")
        QTest.mousePress(drawn.viewport(), Qt.LeftButton, pos=place)
        QTest.mouseRelease(drawn.viewport(), Qt.LeftButton, pos=place)
        QTest.qWait(20)
        QTest.mouseDClick(drawn.viewport(), Qt.LeftButton, pos=place)
        QTest.mouseRelease(drawn.viewport(), Qt.LeftButton, pos=place)
        QTest.qWait(50)
        self.assertEqual(self.names(), ["琵琶", "二胡"])

    def test_what_is_on_the_settings_page_stays_put_when_something_new_arrives(self):
        self.remove("梆笛", "高音笙")
        self.window.go(Place.SETTINGS)
        QTest.qWait(50)
        drawn = self.drawn_list(self.window, TestSettings.TITLE)
        self.activate(self.window)
        drawn.setFocus(Qt.TabFocusReason)
        QTest.keyClick(drawn, Qt.Key_Down)
        before = drawn.current_key()
        self.remove("琵琶")
        QTest.qWait(50)
        self.assertEqual((drawn.current_key(), drawn.hasFocus()), (before, True))
        QTest.keyClick(drawn, Qt.Key_Return)
        QTest.qWait(50)
        self.assertEqual(self.names(), ["梆笛", "二胡"])


class TestDropping(ThrownWindowTestCase):
    """拖一份 PDF 到缺譜的看譜區"""

    def setUp(self):
        super().setUp()
        self.core.drop_score(next(voice.part_id for voice in self.core.view.piece(self.piece_id).voices if voice.name == "琵琶"))
        self.app.processEvents()

    def drag(self, *paths: str, over=None) -> QMimeData:
        """拖著檔案進視窗，停在一個元件的正中間；省略時是看譜那一欄"""
        data = QMimeData()
        data.setUrls([QUrl.fromLocalFile(path) for path in paths])
        over = over or self.pane
        self.place = over.mapTo(self.window, over.rect().center())
        for kind in (QDragEnterEvent, QDragMoveEvent):
            QApplication.sendEvent(self.window, kind(self.place, Qt.CopyAction, data, Qt.LeftButton, Qt.NoModifier))
        self.app.processEvents()
        return data

    def drop(self, data: QMimeData):
        """放下"""
        QApplication.sendEvent(self.window, QDropEvent(QPointF(self.place), Qt.CopyAction, data, Qt.LeftButton, Qt.NoModifier))
        self.finish()

    def grounds(self) -> set:
        """看得到的幾塊是什麼底"""
        return {each.property("ground") for each in self.window.findChildren(QFrame) if each.isVisible()} & {"landing", "missing", "missing_lit", "lit"}

    def test_it_fills_in_the_missing_one(self):
        self.look_at("琵琶")
        self.assertEqual(self.grounds(), {"missing"})
        data = self.drag(self.new_score())
        self.assertEqual(self.grounds(), {"missing_lit", "lit"}, "那一整欄變色")
        self.drop(data)
        self.assertEqual((self.missing(), self.said(), self.grounds()), ([], "補上了「琵琶」", set()))

    def move(self, data: QMimeData, over=None):
        """拖著移動一點，或移到別的元件上"""
        if over is not None:
            self.place = over.mapTo(self.window, over.rect().center())
        self.place += QPoint(1, 1)
        QApplication.sendEvent(self.window, QDragMoveEvent(self.place, Qt.CopyAction, data, Qt.LeftButton, Qt.NoModifier))
        self.app.processEvents()

    def test_the_one_it_was_dragged_onto_is_the_one_filled(self):
        """拖著時背後換了：那個聲部刪掉、看的換成也缺譜的「二胡」，或別台補上了。都不補，也不當成匯入"""
        self.core.drop_score(self.part_id("二胡"))
        for moves in (False, True):
            for name, change, said in (
                ("刪掉", lambda: self.core.remove_voice(self.part_id("琵琶")), "這個聲部已經被別台電腦刪掉了"),
                ("補上", lambda: self.core.put_score(self.piece_id, "", self.part_id("琵琶"), self.new_score("theirs")),
                 "這份剛剛換過了，沒有動它"),
            ):
                with self.subTest(name=name, moves=moves):
                    self.look_at("琵琶")
                    data = self.drag(self.new_score())
                    change()
                    QTest.qWait(50)
                    if moves:
                        self.move(data)
                    before = self.missing()
                    self.drop(data)
                    self.assertEqual((self.missing(), self.said(), self.window._catalog._on_import_page()), (before, said, False))
                    self.window.undo()
                    QTest.qWait(50)

    def test_everywhere_that_is_lit_takes_it(self):
        """變色的是一整欄：虛線框外面、最上面那一排也收"""
        for over in (self.pane._name, self.button(self.pane, "收起譜"), self.pane._reason):
            with self.subTest(over=type(over).__name__):
                self.look_at("琵琶")
                data = self.drag(self.new_score(), over=over)
                self.assertEqual(self.grounds(), {"missing_lit", "lit"})
                self.drop(data)
                self.assertEqual((self.missing(), self.grounds()), ([], set()))
                self.core.undo()
                QTest.qWait(30)

    def test_dragging_out_and_back_in_is_seeing_the_new_one(self):
        self.core.drop_score(self.part_id("二胡"))
        self.look_at("琵琶")
        data = self.drag(self.new_score())
        self.core.remove_voice(self.part_id("琵琶"))
        QTest.qWait(50)
        self.move(data, over=self.voices)
        self.move(data, over=self.pane)
        self.drop(data)
        self.assertEqual((self.missing(), self.said()), ([], "補上了「二胡」"))

    def test_an_import_stays_an_import(self):
        """停在有譜的那一份上面、看到的是匯入，放下之前它變成缺譜：還是匯入"""
        self.look_at("二胡")
        data = self.drag(self.new_score())
        self.core.drop_score(self.part_id("二胡"))
        QTest.qWait(50)
        self.drop(data)
        self.assertEqual((self.missing(), self.window._catalog._on_import_page()), (["琵琶", "二胡"], True))

    def test_leaving_puts_the_colour_back(self):
        self.look_at("琵琶")
        self.drag(self.new_score())
        QApplication.sendEvent(self.window, QDragLeaveEvent())
        self.assertEqual(self.grounds(), {"missing"})

    def test_everything_else_is_an_import(self):
        text = os.path.join(self.outside, "說明.txt")
        with open(text, "w", encoding="utf-8") as f:
            f.write("不是譜")
        for name, voice, paths, over in (
            ("兩份", "琵琶", [self.new_score("a"), self.new_score("b")], None), ("那份有譜", "二胡", [self.new_score("c")], None),
            ("放在樂器表上", "琵琶", [self.new_score("d")], self.voices), ("不是 PDF", "琵琶", [text], None),
        ):
            with self.subTest(name=name):
                self.window._catalog.open_piece(self.piece_id)
                self.look_at(voice)
                data = self.drag(*paths, over=over)
                self.assertIn("landing", self.grounds())
                self.drop(data)
                self.assertEqual(self.missing(), ["琵琶"])


class TestOldScores(ThrownWindowTestCase):
    """看以前的譜"""

    def setUp(self):
        super().setUp()
        self.was = self.score_of("二胡")
        self.replace("二胡")

    def look_at_old(self):
        """從「更多」打開以前的那一份"""
        old, = self.open_menu("以前的譜")
        self.pick_from_menu(old)
        self.close_menus()
        self.wait_until_drawn()

    def showing(self) -> str:
        """現在看的是哪個內容"""
        return os.path.splitext(os.path.basename(self.pane.findChild(ScoreView)._path))[0]

    def test_nothing_above_can_touch_the_present_one(self):
        self.assertEqual(self.shown_buttons(), ["切譜", "匯出", "更多", "收起譜"])
        self.look_at_old()
        self.assertEqual(self.shown_buttons(), ["看以前的", "取消", "換回以前的"])
        self.assertTrue(any("換掉的　3 頁" in words for words in self.on_pane()))

    def test_switching_keeps_the_place(self):
        view, now = self.pane.findChild(ScoreView), self.score_of("二胡")
        self.look_at_old()
        view.verticalScrollBar().setValue(300)
        seen = []
        for _time in range(4):
            seen.append((self.showing(), view.verticalScrollBar().value()))
            self.click(self.pane, "看以前的")
            self.wait_until_drawn()
        self.assertEqual(seen, [(self.was, 300), (now, 300)] * 2)

    def test_switching_with_a_shorter_one_comes_back_to_the_same_place(self):
        """現在三頁、以前一頁：看到第三頁時切過去，再切回來還是第三頁；切過去之後自己捲過的，照捲到的地方"""
        self.replace("二胡", numbered_pdf(os.path.join(self.outside, "short.pdf"), "short", pages=1))
        self.replace("二胡", numbered_pdf(os.path.join(self.outside, "long.pdf"), "long", pages=3))
        old, *_older = self.open_menu("以前的譜")
        self.pick_from_menu(old)
        self.close_menus()
        self.wait_until_drawn()
        self.click(self.pane, "看以前的")
        self.wait_until_drawn()
        bar = self.pane.findChild(ScoreView).verticalScrollBar()
        bar.setValue(bar.maximum())
        QTest.qWait(30)
        last, seen = bar.value(), []
        for _time in range(4):
            self.click(self.pane, "看以前的")
            self.wait_until_drawn()
            QTest.qWait(30)
            seen.append(bar.value())
        self.assertLess(seen[0], last)
        self.assertEqual(seen, [seen[0], last] * 2)
        self.click(self.pane, "看以前的")
        bar.setValue(0)
        self.click(self.pane, "看以前的")
        self.assertEqual(bar.value(), 0)

    def test_cancelling_goes_back_to_the_present_one(self):
        now = self.score_of("二胡")
        self.look_at_old()
        self.click(self.pane, "取消")
        self.assertEqual((self.showing(), self.shown_buttons()), (now, ["切譜", "匯出", "更多", "收起譜"]))
        self.assertEqual(self.score_of("二胡"), now)

    def test_picking_another_voice_leaves_it(self):
        self.look_at_old()
        self.look_at("梆笛")
        self.assertEqual((self.showing(), self.shown_buttons()), (self.score_of("梆笛"), ["切譜", "匯出", "更多", "收起譜"]))

    def test_putting_it_back(self):
        self.look_at_old()
        self.click(self.pane, "換回以前的")
        self.finish()
        self.assertEqual((self.score_of("二胡"), self.showing()), (self.was, self.was))
        self.assertEqual(self.said(), "換回「二胡」以前的譜")
        self.assertEqual(len(self.open_menu("以前的譜")), 1, "換下來的那份也找得到")
        self.close_menus()
        self.click(self.window._toast, "復原")
        self.assertNotEqual(self.score_of("二胡"), self.was)

    def test_the_old_one_of_a_missing_score_has_nothing_to_compare_with(self):
        self.pick("刪除這份譜")
        olds = self.open_menu("以前的譜")
        self.assertEqual(len(olds), 2)
        self.pick_from_menu(olds[0])
        self.close_menus()
        self.wait_until_drawn()
        self.assertEqual(self.shown_buttons(), ["取消", "換回以前的"])
        self.click(self.pane, "取消")
        self.assertIn("缺二胡的譜", self.on_pane())

    def test_it_says_when_nobody_has_it(self):
        os.remove(self.core.score_path(self.was))
        self.look_at_old()
        self.assertEqual(self.said(), "Google 上也沒有這份譜了")
        self.assertEqual(self.shown_buttons(), ["切譜", "匯出", "更多", "收起譜"])

    def test_undoing_while_looking_shows_the_present_one(self):
        self.look_at_old()
        self.window.undo()
        self.app.processEvents()
        self.assertEqual((self.showing(), self.shown_buttons()), (self.was, ["切譜", "匯出", "更多", "收起譜"]))


class TestExpired(ThrownWindowTestCase):
    """開著的時候剛好滿 30 天"""

    def pass_thirty_days(self):
        """過了 31 天，這段時間切回來過幾次"""
        real, passed = self.core._now, [0]
        self.core._now = lambda: real() + timedelta(days=passed[0])
        for passed[0] in (0, 11, 22, 33):
            self.core.look_if_due()

    def test_putting_back_one_that_is_gone_says_why(self):
        self.replace("二胡")
        now = self.score_of("二胡")
        old, = self.open_menu("以前的譜")
        self.pick_from_menu(old)
        self.close_menus()
        self.wait_until_drawn()
        self.pass_thirty_days()
        self.click(self.pane, "換回以前的")
        self.assertEqual((self.said(), self.score_of("二胡")), ("滿 30 天，已經清掉了", now))
        self.assertEqual(self.shown_buttons(), ["切譜", "匯出", "更多", "收起譜"])

    def test_more_with_nothing_left_in_it(self):
        """總譜刪掉之後「更多」只有以前的譜，剛好滿了：說一聲，按鈕收起來"""
        self.click_words(self.window, "樂器表", "總譜")
        self.pick("刪除這份譜")
        self.assertEqual(self.shown_buttons(), ["放入譜", "更多", "收起譜"])
        self.pass_thirty_days()
        self.click(self.pane, "更多")
        self.assertIsNone(QApplication.activePopupWidget())
        self.assertEqual((self.said(), self.shown_buttons()), ("滿 30 天，已經清掉了", ["放入譜", "收起譜"]))

    def test_one_that_expired_in_the_settings_list(self):
        self.look_at("琵琶")
        self.pick("刪除這份譜")
        self.window.go(Place.SETTINGS)
        self.app.processEvents()
        self.pass_thirty_days()
        self.click_words(self.window, TestSettings.TITLE, "琵琶的譜", "拿回來")
        self.assertEqual((self.said(), self.missing()), ("滿 30 天，已經清掉了", ["琵琶"]))
        self.assertIn("沒有刪過東西", self.words_on(self.window))


class TestNotStored(ThrownWindowTestCase):
    """這台電腦的磁碟滿了"""

    def told(self) -> list:
        """上方說了什麼"""
        return [words for words in self.words_on(self.window) if "磁碟滿了" in words]

    def fail_to_replace(self):
        """換「二胡」的譜，抄不進來"""
        self.look_at("二胡")
        self.picker.chosen_score = self.new_score()
        with mock.patch.object(type(self.core._store), "keep", side_effect=OSError(errno.ENOSPC, "No space left on device")):
            self.pick("選另一個檔案…", "換成別的譜")

    def test_it_says_which_one_and_why(self):
        now = self.score_of("二胡")
        self.fail_to_replace()
        self.assertEqual((self.told(), self.score_of("二胡")), (["沒有放上「二胡」的譜：磁碟滿了"], now))

    def test_it_goes_away_when_it_is_over(self):
        """再放一次放成了；那一份刪掉了；別台換過了"""
        for name, act in (
            ("放成了", lambda: self.pick("選另一個檔案…", "換成別的譜")), ("刪掉了", lambda: self.pick("刪除這份譜")),
            ("別台換過", lambda: self.core.put_score(self.piece_id, "", self.part_id("二胡"), self.new_score("theirs"))),
        ):
            with self.subTest(name=name):
                self.fail_to_replace()
                self.look_at("高音笙")
                self.assertEqual(len(self.told()), 1, "去看別的還留著")
                self.look_at("二胡")
                act()
                QTest.qWait(30)
                self.assertEqual(self.told(), [])
                self.core.undo()
                QTest.qWait(30)

    def test_other_changes_say_it_too(self):
        with mock.patch.object(type(self.core._store), "save", side_effect=OSError(errno.ENOSPC, "No space left on device")):
            self.look_at("二胡")
            self.pick("刪除這份譜")
        self.assertEqual((self.told(), self.missing()), (["沒有存到這台電腦：磁碟滿了"], []))
        self.pick("刪除這份譜")
        self.assertEqual(self.told(), [])


class TestSettings(ThrownWindowTestCase):
    """設定的「刪掉和換掉的，留 30 天」"""

    TITLE = "刪掉和換掉的，留 30 天"

    def listed(self) -> list:
        """每一列：是什麼、在哪裡、按鈕"""
        self.window.go(Place.SETTINGS)
        self.app.processEvents()
        return [row[1:] for row in self.rows_of(self.window, self.TITLE)]

    def test_nothing_yet(self):
        self.window.go(Place.SETTINGS)
        self.assertIn("沒有刪過東西", self.words_on(self.window))

    def test_deleted_ones_come_back_and_replaced_ones_are_looked_at_first(self):
        self.replace("二胡")
        self.look_at("琵琶")
        self.pick("刪除這份譜")
        self.look_at("高音笙")
        self.pick("刪除聲部和它的譜")
        self.assertCountEqual(self.listed(), [
            ["高音笙", "將進酒", "拿回來"], ["琵琶的譜", "將進酒", "拿回來"], ["二胡的譜", "將進酒", "換回…"],
        ])
        self.click_words(self.window, self.TITLE, "琵琶的譜", "拿回來")
        self.assertEqual((self.missing(), self.said()), ([], "「將進酒」的琵琶的譜拿回來了"))
        self.click_words(self.window, self.TITLE, "高音笙", "拿回來")
        self.assertEqual([voice.name for voice in self.core.view.piece(self.piece_id).voices], [*VOICES])
        now = self.score_of("二胡")
        self.click_words(self.window, self.TITLE, "二胡的譜", "換回…")
        self.wait_until_drawn()
        self.assertEqual((self.score_of("二胡"), self.shown_buttons()), (now, ["看以前的", "取消", "換回以前的"]))
        self.click(self.pane, "換回以前的")
        self.assertNotEqual(self.score_of("二胡"), now)

    def look_at_row(self, number: int):
        """按第幾列的「換回…」"""
        self.window.go(Place.SETTINGS)
        QTest.qWait(30)
        drawn = self.drawn_list(self.window, self.TITLE)
        place = next(text.box.center().toPoint() for text in drawn.texts_in(number) if text.words == "換回…")
        QTest.mouseClick(drawn.viewport(), Qt.LeftButton, pos=place)
        self.app.processEvents()
        self.wait_until_drawn()

    def test_looking_at_one_opens_the_score_that_was_put_away(self):
        self.replace("二胡")
        self.click(self.pane, "收起譜")
        self.look_at_row(0)
        self.assertTrue(self.pane.isVisible())
        self.assertEqual(self.shown_buttons(), ["看以前的", "取消", "換回以前的"])

    def test_one_of_another_edition_never_puts_back_the_wrong_one(self):
        """兩個版本的「梆笛」都換過：按哪一個就打開那個版本，換回的是那一份"""
        self.core._change(lambda edits: add_places(edits, self.piece_id))
        rows = self.core._state.rows
        opened = self.core.view.piece(self.piece_id).edition_id
        here, there = (next(
            row_id for row_id, part in rows[SHEET_PARTS].items() if part["movement_id"] and (part["edition_id"] == opened) is is_here
        ) for is_here in (True, False))
        for number, part_id in enumerate((there, here)):
            self.core.put_score(self.piece_id, rows[SHEET_PARTS][part_id]["movement_id"], part_id, self.new_score(f"e{number}"))
        self.assertCountEqual([row[1] for row in self.listed()], ["將進酒 Ⅰ 水鄉綠野", "將進酒 Ⅰ 水鄉綠野　手抄譜"])
        entries = self.core.thrown
        for part_id, other in ((here, there), (there, here)):
            number = [entry.part_id for entry in entries].index(part_id)
            self.look_at_row(number)
            self.assertEqual(self.shown_buttons(), ["看以前的", "取消", "換回以前的"])
            self.assertEqual((self.voices.voice().part_id, self.showing()), (part_id, entries[number].scores[0].md5))
        untouched = self.core._state.rows[SHEET_PARTS][here]["md5"]
        self.click(self.pane, "換回以前的")
        self.finish()
        self.assertEqual(self.core._state.rows[SHEET_PARTS][there]["md5"], entries[number].scores[0].md5)
        self.assertEqual(self.core._state.rows[SHEET_PARTS][here]["md5"], untouched)

    def test_walking_down_a_long_list_keeps_the_row_in_sight(self):
        for number in range(30):
            self.core.remove_voice(self.core.add_voice(self.piece_id, "", f"聲部{number}"))
        self.window.resize(900, 600)
        self.activate(self.window)
        self.listed()
        self.click(self.window, "再看 24 個")
        drawn = self.drawn_list(self.window, self.TITLE)
        page = next(each for each in self.window.findChildren(QScrollArea) if each.isVisible() and each.isAncestorOf(drawn))
        drawn.setFocus(Qt.TabFocusReason)
        for _step in range(29):
            QTest.keyClick(drawn, Qt.Key_Down)
            QTest.qWait(1)
            row = drawn.visualItemRect(drawn.currentItem())
            top = drawn.viewport().mapTo(page.viewport(), row.topLeft()).y()
            self.assertTrue(0 <= top and top + row.height() <= page.viewport().height(), (drawn.currentRow(), top))
        self.assertEqual(drawn.currentRow(), 29)

    def test_six_at_first(self):
        for _time in range(2):
            for voice in VOICES:
                self.core.remove_voice(self.core.add_voice(self.piece_id, "", voice))
        self.assertEqual(len(self.listed()), 6)
        self.click(self.window, "再看 2 個")
        self.assertEqual(len(self.listed()), 8)

    def test_the_keyboard_takes_it_back(self):
        self.look_at("琵琶")
        self.pick("刪除這份譜")
        self.listed()
        drawn = self.drawn_list(self.window, self.TITLE)
        self.activate(self.window)
        drawn.setFocus(Qt.TabFocusReason)
        QTest.keyClick(drawn, Qt.Key_Return)
        self.app.processEvents()
        self.assertEqual(self.missing(), [])


class TestPieces(ThrownWindowTestCase):
    """曲目資訊最下面的「刪除這首」"""

    def delete(self) -> list:
        """到曲目資訊按「刪除這首」，回傳打開的選單有哪些；只有一份時沒有選單"""
        self.window._catalog.open_info()
        self.click(self.window, "刪除這首")
        menu = QApplication.activePopupWidget()
        return [action.text() for action in menu.actions()] if menu is not None else []

    def titles(self) -> list:
        """譜庫有哪幾首"""
        return [piece.title for piece in self.core.view.pieces]

    def test_a_piece_is_deleted_and_taken_back(self):
        self.do_something("薰風")
        self.assertEqual(self.delete(), [])
        self.assertEqual((self.titles(), self.said()), (["薰風"], "刪除了「將進酒」"))
        self.window.go(Place.SETTINGS)
        self.click_words(self.window, TestSettings.TITLE, "將進酒", "拿回來")
        self.assertEqual((self.titles(), self.said()), (["將進酒", "薰風"], "「將進酒」拿回來了"))

    def test_with_several_movements_or_editions_it_says_which(self):
        self.core._change(lambda edits: add_places(edits, self.piece_id))
        self.app.processEvents()
        self.assertEqual(self.delete(), ["只刪除這個版本", "刪除整首"])
        self.close_menus()
        movement = self.core.view.pieces[0].movements[0]
        self.window._catalog.open_piece(self.piece_id, movement.id)
        self.assertEqual(self.delete(), ["刪除每個版本的 Ⅰ 水鄉綠野", "只刪除這個版本", "刪除整首"])
        self.pick_from_menu("刪除每個版本的 Ⅰ 水鄉綠野")
        self.assertEqual((self.titles(), self.said()), (["將進酒"], "每個版本的「將進酒 Ⅰ 水鄉綠野」都刪除了"))
        self.assertEqual([each.name for each in self.core.view.pieces[0].movements], ["春雨"])

    def test_the_last_edition_is_not_deleted_as_one_of_several(self):
        """選單開著時別台刪掉另一個版本：「只刪除這個版本」就是整首了，說一聲、不刪"""
        self.core._change(lambda edits: add_places(edits, self.piece_id))
        self.window._catalog.open_piece(self.piece_id)
        opened = self.core.view.piece(self.piece_id).edition_id
        self.delete()
        self.core.remove_edition(next(each for each in self.core._state.rows[SHEET_EDITIONS] if each != opened))
        QTest.qWait(30)
        self.pick_from_menu("只刪除這個版本")
        self.assertEqual((self.said(), list(self.core._state.rows[SHEET_EDITIONS])), ("這首剛剛在別處改過，沒有動它", [opened]))

    def test_one_still_on_huaxia_is_not_deleted(self):
        edition = next(iter(self.core._state.rows[SHEET_EDITIONS]))
        self.core._change(lambda edits: edits.add(SHEET_PERFORMANCES, {
            "piece_id": self.piece_id, "edition_id": edition, "performance_date": "2026/12/20", "huaxia_piece_id": "9f2c",
        }))
        self.app.processEvents()
        self.assertEqual(self.delete(), [])
        self.assertEqual((self.titles(), self.said()), (["將進酒"], "「2026/12/20」用到這首，先從那場拿掉"))


class TestLayout(ThrownWindowTestCase):
    """對齊、不截字、不重疊；鍵盤碰得到"""

    def each_place(self):
        """每種語言：有譜的、缺譜的、看以前的、設定裡有很多件"""
        self.replace("二胡")
        self.core.drop_score(next(voice.part_id for voice in self.core.view.piece(self.piece_id).voices if voice.name == "琵琶"))
        for voice in VOICES * 2:
            self.core.remove_voice(self.core.add_voice(self.piece_id, "", voice))
        self.app.processEvents()
        page, second = self.window._catalog, next(
            voice.part_id for voice in self.core.view.piece(self.piece_id).voices if voice.name == "二胡"
        )
        for language in ("zh_TW", "en"):
            self.window.go(Place.SETTINGS)
            self.choose(self.window, "介面語言" if get_locale() == "zh_TW" else "Language", language)
            yield language, "設定"
            self.window.go(Place.CATALOG)
            for voice, name in (("琵琶", "缺譜的"), ("二胡", "有譜的")):
                page._voices.pick(next(each.part_id for each in self.core.view.piece(self.piece_id).voices if each.name == voice))
                self.wait_until_drawn()
                yield language, name
            page._tools.look_at(self.core.old_scores(second)[0])
            self.wait_until_drawn()
            yield language, "看以前的"
            self.pane.leave_old()

    def test_every_width_is_tidy(self):
        for language, name in self.each_place():
            with self.subTest(language=language, name=name):
                self.assertEqual(layout_problems(self.window.centralWidget()), [])

    def test_the_keyboard_reaches_everything(self):
        for language, name in self.each_place():
            with self.subTest(language=language, name=name):
                self.assertEqual(out_of_keyboard_reach(self.window), [])

    def test_the_name_stays_and_the_buttons_give_way(self):
        """很窄時先收起「更多」裡也有的按鈕，聲部名稱寫得完整"""
        for language in ("zh_TW", "en"):
            self.window.go(Place.SETTINGS)
            self.choose(self.window, "介面語言" if get_locale() == "zh_TW" else "Language", language)
            self.window.go(Place.CATALOG)
            self.window.resize(900, 700)
            for voice in ("二胡", "琵琶"):
                with self.subTest(language=language, voice=voice):
                    if voice == "琵琶" and self.score_of("琵琶"):
                        self.core.drop_score(self.part_id("琵琶"))
                    self.window._catalog._voices.pick(self.part_id(voice))
                    QTest.qWait(30)
                    self.assertGreaterEqual(self.pane._name.width(), self.pane._name.sizeHint().width())

    def test_long_names_are_cut_short_in_the_settings_list(self):
        """清單是自己畫的，版面量測看不到裡面：窄的時候按鈕與日期都完整，名稱與曲名不互相蓋到"""
        self.core.rename_voice(self.core.view.piece(self.piece_id).voices[0].part_id, "新笛 I、II 兼口笛與大笛（簡譜，手抄）")
        self.core.remove_voice(self.core.view.piece(self.piece_id).voices[0].part_id)
        self.window.resize(900, 700)
        self.window.go(Place.SETTINGS)
        self.app.processEvents()
        drawn = self.drawn_list(self.window, TestSettings.TITLE)
        texts = sorted((text.box.left(), text.box.right()) for text in drawn.texts_in(0) if not text.icon)
        self.assertTrue(all(right <= left + 1 for (_l, right), (left, _r) in zip(texts, texts[1:])), texts)
        self.assertLessEqual(texts[-1][1], drawn.viewport().width())
        self.assertIsNotNone(self.window.findChild(ThrownCard))
        self.assertIsNotNone(self.window.findChild(CompareBar))


if __name__ == "__main__":
    unittest.main()
