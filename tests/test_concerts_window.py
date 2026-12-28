# -*- coding: utf-8 -*-
"""
演出那一頁：從主視窗以滑鼠、鍵盤與打字操作
"""
import os
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from PySide6.QtCore import QEvent, QPoint, QPointF, QRectF, Qt
from PySide6.QtGui import QKeyEvent, QMouseEvent, QShowEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLineEdit

from core.catalog_constants import SHEET_EDITIONS, SHEET_PERFORMANCES
from core.catalog_rows import numbered_records
from core.catalog_steps import Area, Spot
from core.constants import LOCALE_EN
from core.instrument_edits import InstrumentField
from core.locale import get_locale, t
from core.models import Headcount
from tests.app_window_case import AppWindowTestCase
from tests.page_layout import layout_problems, out_of_keyboard_reach
from tests.saving_fields import SavingFieldCase
from tests.test_elsewhere_window import ElsewhereWindowTestCase
from tests.stocked_catalog import Stocked, StockedMovement, stock
from ui.app.month_panel import MonthPanel
from ui.app.parts import PushButton
from ui.app.stage_rows import StageRows
from ui.app.window import Place


class SpontaneousShow(QShowEvent):
    """視窗系統讓視窗又看得到：縮到最小再還原"""

    def spontaneous(self) -> bool:
        """不是程式自己打開的"""
        return True


LIBRARY = (
    Stocked("春天", "顧冠仁", movements=(
        StockedMovement("1", "杜鵑花開", ("梆笛", "高胡")), StockedMovement("3", "苗嶺春早", ("梆笛", "高胡")),
        StockedMovement("4", "水鄉綠野", ("高胡",)),
    ), form="組曲"),
    Stocked("望春風", "鄧雨賢", ("梆笛", "二胡 I", "二胡 II", "大鑼"), lacking=("大鑼",)),
    Stocked("神遊浯州醉金城", "", ("高笛", "中笛")),
)


class ConcertsWindowCase(AppWindowTestCase):
    """譜庫有三首，停在演出那一頁；今天是 2026-12-11"""

    def setUp(self):
        super().setUp()
        stock(self.catalog, *LIBRARY)

    def open_page(self, *concerts, width: int = 1400):
        """打開主視窗的演出那一頁

        Args:
            concerts: 先開好的每一場：（名稱、日期、場地、排哪幾首的曲名）；分樂章的排全部的樂章
            width: 視窗多寬
        """
        window = self.open_window()
        window.resize(width, 880)
        core = self.catalogs.core
        pieces = {piece.title: piece for piece in core.view.pieces}
        for voice in core.view.piece(pieces["望春風"].id).voices:
            core.set_headcount(voice.part_id, Headcount(6 if "二胡" in voice.name else 2))
        for name, date, venue, titles in concerts:
            concert_id = core.add_concert(name, date, venue)
            picks = [
                pick for title in titles
                for pick in [(pieces[title].id, each.id) for each in pieces[title].movements] or [(pieces[title].id, "")]
            ]
            if picks:
                core.add_to_program(concert_id, picks)
        window.go(Place.PERFORMANCES)
        self.app.processEvents()
        return window

    def field(self, window, key: str) -> QLineEdit:
        """看得到的一個欄位（字串的鍵）"""
        return next(each for each in window.findChildren(QLineEdit) if each.accessibleName() == t(key) and each.isVisible())

    def fill(self, window, key: str, words: str):
        """在欄位裡換成這幾個字，按 Enter"""
        field = self.field(window, key)
        field.setFocus()
        field.selectAll()
        for letter in words:
            self.type_words(field, letter)
        QTest.keyClick(field, Qt.Key_Return)
        self.app.processEvents()

    def concerts(self, window) -> list:
        """場次清單每一列的字，日期方塊的在前"""
        return [[words for words in row if words] for row in self.rows_of(window, t("concerts.list"))]

    def program(self, window) -> list:
        """曲目單每一列寫什麼，不含編號與發了沒有"""
        rows = self.rows_of(window, t("concerts.program"))
        return [next(words for words in row if not words.isdecimal()) for row in rows]

    def people(self, window) -> list:
        """這場人數每一列的（聲部、譜上、這場）"""
        return [tuple(words for words in row[1:] if words != t("library.lacking")) for row in self.rows_of(window, t("concerts.column.stage"))]

    def told(self, window) -> str:
        """下方那句話"""
        return " ".join(self.words_on(window))


class TestOpeningOne(ConcertsWindowCase):
    """開一場"""

    def test_a_new_one_starts_with_its_name(self):
        window = self.open_page()
        self.assertIn("還沒有演出", self.words_on(window))
        QTest.mouseClick([each for each in window.findChildren(PushButton) if each.isVisible() and each.text() == "新演出"][0], Qt.LeftButton)
        self.app.processEvents()
        self.assertEqual(self.concerts(window), [["1月", "10", "還沒取名", "2027"]])
        self.assertIs(self.app.focusWidget(), self.field(window, "concerts.name"))
        self.type_words(self.app.focusWidget(), "夏季公演 臺北場")
        QTest.keyClick(self.app.focusWidget(), Qt.Key_Return)
        self.fill(window, "concerts.venue", "中山堂")
        self.assertEqual(self.concerts(window), [["1月", "10", "夏季公演 臺北場", "2027　中山堂"]])
        self.assertIn("這場還沒有曲目", self.words_on(window))

    def test_a_cancelled_one_says_so_in_the_list(self):
        """原本的演出紀錄標了已取消的，寫在場次的備註"""
        window = self.open_page(("夏季公演", "2020-07-17", "中山堂", ()))
        self.catalogs.core.set_concert(self.catalogs.core.view.concerts.entries[0].id, notes="已取消\n颱風")
        self.assertEqual(self.concerts(window), [["7月", "17", "夏季公演", "2020　中山堂　已取消 颱風"]])

    def test_the_date_can_be_typed_every_way(self):
        window = self.open_page(("夏季公演", "2027-07-17", "中山堂", ()))
        for typed, shown in (("20270729", "2027/07/29"), ("116/7/30", "2027/07/30"), ("7/29", "2027/07/29"), ("2026 5 20", "2026/05/20")):
            with self.subTest(typed=typed):
                self.fill(window, "concerts.date", typed)
                self.assertEqual(self.field(window, "concerts.date").text(), shown)
                entry = self.catalogs.core.view.concerts.entries[0]
                self.assertEqual(entry.date, shown.replace("/", "-"))
        self.assertIn("週三", self.words_on(window))

    def test_a_date_that_cannot_be_read_is_said_and_the_old_one_stays(self):
        window = self.open_page(("夏季公演", "2027-07-17", "中山堂", ()))
        self.fill(window, "concerts.date", "六月初")
        self.assertIn("日期看不懂：六月初", self.told(window))
        self.assertEqual(self.field(window, "concerts.date").text(), "2027/07/17")
        self.assertEqual(self.catalogs.core.view.concerts.entries[0].date, "2027-07-17")

    def test_the_date_can_be_picked_from_a_calendar(self):
        window = self.open_page(("夏季公演", "2027-07-17", "中山堂", ()))
        QTest.keyClick(self.field(window, "concerts.date"), Qt.Key_Down)
        panel = QApplication.activePopupWidget()
        self.assertIsInstance(panel, MonthPanel)
        self.assertEqual(panel.title(), "2027 年 7月")
        day = next(day for day in panel.days() if (day.month, day.day) == (7, 24))
        QTest.mouseClick(panel, Qt.LeftButton, pos=panel.box_of(day).center().toPoint())
        self.app.processEvents()
        self.assertEqual(self.field(window, "concerts.date").text(), "2027/07/24")
        QTest.keyClick(self.field(window, "concerts.date"), Qt.Key_Down)
        panel = QApplication.activePopupWidget()
        for key in (Qt.Key_PageDown, Qt.Key_Right, Qt.Key_Down, Qt.Key_Return):
            QTest.keyClick(panel, key)
        self.app.processEvents()
        self.assertEqual(self.catalogs.core.view.concerts.entries[0].date, "2027-09-01")

    def test_half_a_date_is_not_complained_about_while_a_day_is_picked(self):
        """先打過看不懂的，再打到一半開日曆：不說看不懂，挑好之後剛才那句話也收走"""
        window = self.open_page(("夏季公演", "2027-07-17", "中山堂", ()))
        self.activate(window)
        self.fill(window, "concerts.date", "六月初")
        self.assertIn("日期看不懂：六月初", self.told(window))
        date = self.field(window, "concerts.date")
        date.setFocus()
        date.selectAll()
        self.type_words(date, "2027/8")
        QTest.mouseClick(date, Qt.LeftButton, pos=date.icon_box().center())
        panel = QApplication.activePopupWidget()
        self.assertNotIn("日期看不懂：2027/8", self.told(window))
        day = next(day for day in panel.days() if (day.month, day.day) == (7, 24))
        QTest.mouseClick(panel, Qt.LeftButton, pos=panel.box_of(day).center().toPoint())
        QTest.qWait(1)
        self.assertEqual(date.text(), "2027/07/24")
        self.field(window, "concerts.venue").setFocus()
        QTest.qWait(1)
        self.assertEqual((date.text(), self.catalogs.core.view.concerts.entries[0].date), ("2027/07/24", "2027-07-24"))
        self.assertNotIn("看不懂", self.told(window))

    def test_half_a_date_stays_when_no_day_is_picked(self):
        window = self.open_page(("夏季公演", "2027-07-17", "中山堂", ()))
        self.activate(window)
        date = self.field(window, "concerts.date")
        date.setFocus()
        date.selectAll()
        self.type_words(date, "2027/8")
        QTest.keyClick(date, Qt.Key_Down)
        self.catalogs.core.set_concert(self.catalogs.core.view.concerts.entries[0].id, venue="音樂廳")  # 別處改了，字還在
        QTest.keyClick(QApplication.activePopupWidget(), Qt.Key_Escape)
        QTest.qWait(1)
        self.assertEqual(date.text(), "2027/08/")
        self.type_words(date, "1")
        QTest.keyClick(date, Qt.Key_Return)
        self.assertEqual(self.catalogs.core.view.concerts.entries[0].date, "2027-08-01")

    def test_a_concert_whose_date_changed_stays_in_sight(self):
        concerts = [(f"第 {number} 場", f"2027-{number:02d}-01", "", ()) for number in range(1, 13)]
        window = self.open_page(*concerts, ("最後一場", "2028-01-01", "", ()))
        window.resize(1400, 500)
        self.app.processEvents()
        self.click_words(window, "場次清單", "最後一場")
        self.fill(window, "concerts.date", "2026/1/1")
        drawn = self.drawn_list(window, "場次清單")
        row = next(row for row in range(drawn.count()) if any(text.words == "最後一場" for text in drawn.texts_in(row)))
        self.assertEqual(row, 12)
        self.assertTrue(drawn.viewport().rect().contains(drawn.visualItemRect(drawn.item(row))))

    def test_shown_again_after_being_minimized_the_field_keeps_the_focus(self):
        window = self.open_page(("夏季公演", "2027-07-17", "中山堂", ("望春風",)))
        self.activate(window)
        name = self.field(window, "concerts.name")
        name.setFocus()
        self.app.sendEvent(window._concerts, SpontaneousShow())
        QTest.qWait(1)
        self.assertIs(self.app.focusWidget(), name)

    def test_what_is_half_typed_belongs_to_the_concert_it_was_typed_in(self):
        window = self.open_page(("臺北場", "2027-07-17", "中山堂", ()), ("高雄場", "2027-07-24", "音樂廳", ()))
        self.click_words(window, "場次清單", "臺北場")
        field = self.field(window, "concerts.venue")
        field.setFocus()
        field.selectAll()
        self.type_words(field, "大安森林公園")
        self.click_words(window, "場次清單", "高雄場")
        self.assertEqual({entry.name: entry.venue for entry in self.catalogs.core.view.concerts.entries},
                         {"臺北場": "大安森林公園", "高雄場": "音樂廳"})
        self.assertEqual(self.field(window, "concerts.venue").text(), "音樂廳")

    def test_what_another_computer_changes_does_not_wipe_what_is_being_typed(self):
        window = self.open_page(("臺北場", "2027-07-17", "中山堂", ()))
        concert_id, field = self.catalogs.core.view.concerts.entries[0].id, self.field(window, "concerts.name")
        field.setFocus()
        field.end(False)
        self.type_words(field, "（加演）")
        self.catalogs.core.set_concert(concert_id, venue="音樂廳")
        self.app.processEvents()
        self.assertEqual((field.text(), self.field(window, "concerts.venue").text()), ("臺北場（加演）", "音樂廳"))

    def test_deleting_one_can_be_undone_and_taken_back_from_settings(self):
        window = self.open_page(("臺北場", "2027-07-17", "中山堂", ("望春風",)), ("高雄場", "2027-07-24", "音樂廳", ()))
        self.click_words(window, "場次清單", "臺北場")
        self.click(window, "更多")
        self.pick_from_menu("刪除這場")
        self.assertIn("刪除了「臺北場」", self.told(window))
        self.assertEqual([row[2] for row in self.concerts(window)], ["高雄場"])
        window.undo()
        self.assertEqual((self.field(window, "concerts.name").text(), self.program(window)), ("臺北場", ["《望春風》"]))
        self.click(window, "更多")
        self.pick_from_menu("刪除這場")
        window.go(Place.SETTINGS)
        self.app.processEvents()
        row = self.rows_of(window, t("thrown.title", days=30))[0]
        self.assertEqual(row[1:], ["臺北場", "2027/07/17 的演出", "拿回來"])
        self.click_words(window, t("thrown.title", days=30), "臺北場", "拿回來")
        window.go(Place.PERFORMANCES)
        self.assertEqual([row[2] for row in self.concerts(window)], ["高雄場", "臺北場"])

    def test_one_with_scores_on_huaxia_says_to_recall_first(self):
        window = self.open_page(("臺北場", "2027-07-17", "中山堂", ("望春風",)))
        core = self.catalogs.core

        def sent(edits):
            """發譜會寫的那一欄"""
            row, _record = numbered_records(edits.tables[SHEET_PERFORMANCES], SHEET_PERFORMANCES)[0]
            edits.set(SHEET_PERFORMANCES, row, "huaxia_piece_id", "77")
        core._change(sent)
        self.app.processEvents()
        self.assertIn("已發", self.rows_of(window, "曲目單")[0])
        self.click(window, "更多")
        self.pick_from_menu("刪除這場（先收回才能刪）")
        self.assertIn("還有譜在華夏上，先收回", self.told(window))
        self.click_words(window, "曲目單", "《望春風》", "從這場拿掉")
        self.assertEqual(self.program(window), ["《望春風》"])


    def test_coming_here_never_puts_typing_into_a_field(self):
        window = self.open_page(("臺北場", "2027-07-17", "中山堂", ("望春風",)))
        self.field(window, "concerts.name").setFocus()
        window.go(Place.CATALOG)
        self.drawn_list(window, t("library.pieces")).setFocus()
        window.go(Place.PERFORMANCES)
        self.app.processEvents()
        self.assertIs(self.app.focusWidget(), self.drawn_list(window, "曲目單"))

    def test_a_folded_list_stays_folded_next_time(self):
        window = self.open_page(("臺北場", "2027-07-17", "中山堂", ()), width=1000)
        self.click(window, "收起清單")
        window.close()
        window = self.open_window()
        window.resize(1000, 880)
        window.go(Place.PERFORMANCES)
        self.app.processEvents()
        self.assertTrue(self.button(window, "場次清單").isVisible())


class TestProgram(ConcertsWindowCase):
    """曲目單"""

    CONCERT = ("夏季公演", "2027-07-17", "中山堂", ("神遊浯州醉金城", "春天", "望春風"))

    def drag(self, window, words: str, onto: str):
        """把寫著 words 的那一列拖到 onto 那一列的下緣"""
        drawn = self.drawn_list(window, "曲目單")
        there = next(row for row in range(drawn.count()) if any(text.words == onto for text in drawn.texts_in(row)))
        box = drawn.visualItemRect(drawn.item(there))
        self.hold(drawn, self.place_in(drawn, words), let_go=QPoint(box.center().x(), box.bottom()))

    def test_movements_played_together_are_one_item(self):
        window = self.open_page(self.CONCERT)
        self.assertEqual(self.program(window), [
            "《神遊浯州醉金城》", "《春天》組曲 Ⅰ、Ⅲ、Ⅳ", "Ⅰ 杜鵑花開", "Ⅲ 苗嶺春早", "Ⅳ 水鄉綠野", "《望春風》",
        ])

    def test_dragging_an_item_takes_its_movements_and_a_movement_goes_alone(self):
        window = self.open_page(self.CONCERT)
        self.drag(window, "《春天》組曲 Ⅰ、Ⅲ、Ⅳ", "《望春風》")
        self.assertEqual(self.program(window), [
            "《神遊浯州醉金城》", "《望春風》", "《春天》組曲 Ⅰ、Ⅲ、Ⅳ", "Ⅰ 杜鵑花開", "Ⅲ 苗嶺春早", "Ⅳ 水鄉綠野",
        ])
        self.drag(window, "Ⅳ 水鄉綠野", "《神遊浯州醉金城》")
        self.assertEqual(self.program(window), [
            "《神遊浯州醉金城》", "春天 Ⅳ 水鄉綠野", "《望春風》", "《春天》組曲 Ⅰ、Ⅲ", "Ⅰ 杜鵑花開", "Ⅲ 苗嶺春早",
        ])
        window.undo()
        window.undo()
        self.assertEqual(self.program(window)[1:3], ["《春天》組曲 Ⅰ、Ⅲ、Ⅳ", "Ⅰ 杜鵑花開"])

    def test_the_keyboard_moves_and_removes_too(self):
        window = self.open_page(self.CONCERT)
        drawn = self.drawn_list(window, "曲目單")
        drawn.setFocus()
        QTest.keyClick(drawn, Qt.Key_Down)
        for _time in range(2):
            QTest.keyClick(drawn, Qt.Key_Down, Qt.AltModifier)
        self.app.sendEvent(drawn, QKeyEvent(QEvent.KeyRelease, Qt.Key_Alt, Qt.NoModifier))
        self.app.processEvents()
        self.assertEqual(self.program(window)[:3], ["《神遊浯州醉金城》", "《望春風》", "《春天》組曲 Ⅰ、Ⅲ、Ⅳ"])
        QTest.keyClick(drawn, Qt.Key_Delete)
        self.app.processEvents()
        self.assertEqual(self.program(window), ["《神遊浯州醉金城》", "《望春風》"])
        self.assertIn("這場拿掉了「《春天》組曲 Ⅰ、Ⅲ、Ⅳ」", self.told(window))
        window.undo()
        self.assertEqual(len(self.program(window)), 6)

    def test_conductor_and_soloist_belong_to_the_item(self):
        window = self.open_page(self.CONCERT)
        self.click_words(window, "曲目單", "Ⅲ 苗嶺春早")
        self.assertIn("春天 Ⅲ 苗嶺春早", self.words_on(window))
        self.fill(window, "concerts.conductor", "客席指揮")
        self.fill(window, "concerts.soloist", "高胡獨奏")
        self.assertIn("客席指揮　高胡獨奏", self.rows_of(window, "曲目單")[1])
        self.click_words(window, "曲目單", "Ⅰ 杜鵑花開")
        self.assertEqual(self.field(window, "concerts.conductor").text(), "客席指揮")
        self.click_words(window, "曲目單", "《望春風》")
        self.assertEqual(self.field(window, "concerts.conductor").text(), "")
        self.assertIn("指揮未填", self.rows_of(window, "曲目單")[5])

    def test_pieces_are_picked_from_the_library_and_may_be_some_movements(self):
        window = self.open_page(("夏季公演", "2027-07-17", "中山堂", ("望春風",)))
        self.click(window, "加曲目")
        field = self.field(window, "library.find")
        self.assertIs(self.app.focusWidget(), field)
        rows = self.rows_of(window, "譜庫的曲目")
        self.assertEqual(rows[-1][-2:] if rows[-1][-1] != "已在這場" else rows[-1][-1:], ["已在這場"])
        self.type_words(field, "顧 春天")
        self.click_words(window, "譜庫的曲目", "Ⅰ 杜鵑花開")
        self.click_words(window, "譜庫的曲目", "Ⅳ 水鄉綠野")
        field.clear()
        self.type_words(field, "金城")
        QTest.keyClick(field, Qt.Key_Return)
        self.click(window, "加入 3 首")
        self.assertEqual(self.program(window)[0], "《望春風》")
        self.assertEqual(set(self.program(window)[1:]), {"《神遊浯州醉金城》", "《春天》組曲 Ⅰ、Ⅳ", "Ⅰ 杜鵑花開", "Ⅳ 水鄉綠野"})
        self.click(window, "加曲目")
        self.click_words(window, "譜庫的曲目", "春天")
        self.click(window, "加入 1 首")
        self.assertIn("春天 Ⅲ 苗嶺春早", self.program(window))

    def test_enter_after_the_name_of_a_movement_picks_that_movement(self):
        window = self.open_page(("夏季公演", "2027-07-17", "中山堂", ()))
        self.click(window, "加曲目")
        self.type_words(self.field(window, "library.find"), "苗嶺")
        QTest.keyClick(self.field(window, "library.find"), Qt.Key_Return)
        self.click(window, "加入 1 首")
        self.assertEqual(self.program(window), ["春天 Ⅲ 苗嶺春早"])

    def test_what_was_ticked_stays_and_the_chosen_piece_leads_back(self):
        """挑到一半「加曲目」按不下去；點曲目單上本來就選著的那一首，也回到那一首"""
        window = self.open_page(("夏季公演", "2027-07-17", "中山堂", ("望春風",)))
        self.click(window, "加曲目")
        self.click_words(window, "譜庫的曲目", "神遊浯州醉金城")
        self.assertFalse(self.button(window, "加曲目").isEnabled())
        self.assertTrue(self.button(window, "加入 1 首").isEnabled())
        self.click_words(window, "曲目單", "《望春風》")
        self.assertIn("還沒排人，要 16 人", self.words_on(window))
        self.assertTrue(self.button(window, "加曲目").isEnabled())

    def test_typing_goes_on_when_the_window_gets_narrower(self):
        """找曲目的欄位放不下時換到下一排，打字的焦點還在"""
        window = self.open_page(("夏季公演", "2027-07-17", "", ()))
        self.activate(window)
        self.click(window, "加曲目")
        words, places = window._concerts._pick.words, set()
        self.type_words(words, "望")
        for width in (900, 1400, 900):
            window.resize(width, 880)
            self.assertTrue(words.isVisible() and words.hasFocus(), width)
            places.add(words.mapTo(window, QPoint()).y())
        self.assertEqual(len(places), 2)

    def test_a_box_not_ticked_has_an_outline(self):
        window = self.open_page(("夏季公演", "2027-07-17", "中山堂", ()))
        self.click(window, "加曲目")
        drawn = self.drawn_list(window, "譜庫的曲目")
        self.click_words(window, "譜庫的曲目", "Ⅰ 杜鵑花開")
        boxes = [next(text for text in drawn.texts_in(row) if text.icon) for row in range(drawn.count())]
        self.assertEqual({(box.icon, box.ground, box.words) for box in boxes},
                         {("box", "", "沒有勾"), ("tick", "accent", "勾著"), ("minus", "accent", "勾了一部分")})

    def test_the_program_is_copied_as_text(self):
        window = self.open_page(self.CONCERT)
        self.click(window, "複製曲目單")
        self.assertEqual(QApplication.clipboard().text(), "《神遊浯州醉金城》\n顧冠仁：《春天》組曲 Ⅰ、Ⅲ、Ⅳ\n鄧雨賢：《望春風》")
        self.assertIn("複製了 3 項", self.told(window))

    def test_the_piece_opens_in_the_library_at_that_movement(self):
        window = self.open_page(self.CONCERT)
        self.click_words(window, "曲目單", "Ⅲ 苗嶺春早")
        self.click(window, "開這首的譜")
        self.assertIn("春天", self.words_on(window))
        self.assertIn("Ⅲ 苗嶺春早", self.words_on(window))
        self.assertTrue(window._catalog.isVisible())

    def test_what_changes_behind_while_the_mouse_is_down_is_never_the_wrong_row(self):
        window = self.open_page(self.CONCERT)
        core, drawn = self.catalogs.core, self.drawn_list(window, "曲目單")
        first = core.view.concerts.concert(core.view.concerts.entries[0].id).rows[0].id

        def take_first_off():
            """另一台電腦拿掉第一首，底下的往上移"""
            core.remove_from_program([first])
        place = self.place_in(drawn, "《神遊浯州醉金城》")
        self.click_words(window, "曲目單", "《神遊浯州醉金城》")
        trash = self.place_in(drawn, "從這場拿掉")
        self.hold(drawn, trash, meanwhile=take_first_off)
        self.assertEqual(self.program(window), ["《春天》組曲 Ⅰ、Ⅲ、Ⅳ", "Ⅰ 杜鵑花開", "Ⅲ 苗嶺春早", "Ⅳ 水鄉綠野", "《望春風》"])
        trash = self.place_in(drawn, "從這場拿掉")
        self.hold(drawn, trash)
        self.click_again(drawn, trash)
        self.assertEqual(self.program(window), ["《望春風》"])
        self.assertGreater(place.y(), 0)

    def test_a_row_being_carried_waits_for_what_changed_behind(self):
        window = self.open_page(self.CONCERT)
        core, drawn = self.catalogs.core, self.drawn_list(window, "曲目單")
        rows = core.view.concerts.concert(core.view.concerts.entries[0].id).rows
        target = drawn.visualItemRect(drawn.item(0)).topLeft() + QPoint(60, 0)
        viewport = drawn.viewport()
        QTest.mousePress(viewport, Qt.LeftButton, pos=self.place_in(drawn, "《望春風》"))
        self.move_held(drawn, target)
        core.remove_from_program([rows[0].id])
        self.app.processEvents()
        self.assertEqual(drawn.count(), 6)
        QTest.mouseRelease(viewport, Qt.LeftButton, pos=target)
        QTest.qWait(1)
        self.assertEqual(self.program(window), ["《望春風》", "《春天》組曲 Ⅰ、Ⅲ、Ⅳ", "Ⅰ 杜鵑花開", "Ⅲ 苗嶺春早", "Ⅳ 水鄉綠野"])

    def move_held(self, drawn, place: QPoint):
        """按著左鍵移到這裡"""
        there = QPointF(drawn.viewport().mapToGlobal(place))
        self.app.sendEvent(drawn.viewport(), QMouseEvent(QEvent.MouseMove, QPointF(place), there, Qt.NoButton, Qt.LeftButton, Qt.NoModifier))
        self.app.processEvents()


class TestHeadcounts(ConcertsWindowCase):
    """這場人數"""

    TWO = (("臺北場", "2027-07-17", "中山堂", ("望春風",)), ("高雄場", "2027-07-24", "音樂廳", ("望春風",)))

    def test_each_concert_has_its_own_and_the_library_keeps_its_own(self):
        window = self.open_page(*self.TWO)
        self.click_words(window, "場次清單", "臺北場")
        self.assertIn("還沒排人，要 16 人", self.words_on(window))
        self.click_words(window, "這場人數", "梆笛")
        editor = self.app.focusWidget()
        self.assertIsInstance(editor, QLineEdit)
        for keys in ("0", "8", "6-8"):
            QTest.keyClicks(self.app.focusWidget(), keys)
            QTest.keyClick(self.app.focusWidget(), Qt.Key_Return)
            QTest.qWait(1)
        QTest.keyClick(self.app.focusWidget(), Qt.Key_Escape)
        QTest.qWait(1)
        self.assertEqual(self.people(window), [("梆笛", "2", "不用"), ("二胡 I", "6", "8"), ("二胡 II", "6", "6-8"), ("大鑼", "2", "2")])
        self.assertIn("還沒排人，要 16–18 人", self.words_on(window))
        self.click_words(window, "場次清單", "高雄場")
        self.assertEqual(self.people(window)[0], ("梆笛", "2", "2"))
        piece = next(piece for piece in self.catalogs.core.view.pieces if piece.title == "望春風")
        self.assertEqual([voice.headcount.text() for voice in self.catalogs.core.view.piece(piece.id).voices], ["2", "6", "6", "2"])

    def test_emptied_it_follows_the_score_again_and_nonsense_is_not_taken(self):
        window = self.open_page(self.TWO[0])
        self.click_words(window, "這場人數", "二胡 I")
        QTest.keyClicks(self.app.focusWidget(), "8")
        QTest.keyClick(self.app.focusWidget(), Qt.Key_Up)
        QTest.qWait(1)
        self.assertEqual(self.people(window)[1], ("二胡 I", "6", "8"))
        QTest.keyClicks(self.app.focusWidget(), "8-6")
        QTest.keyClick(self.app.focusWidget(), Qt.Key_Return)
        self.app.processEvents()
        self.assertIn("8-6", self.told(window))
        QTest.keyClick(self.app.focusWidget(), Qt.Key_Escape)
        QTest.qWait(1)
        self.assertEqual(self.people(window)[0], ("梆笛", "2", "2"))
        self.click_words(window, "這場人數", "二胡 I")
        self.app.focusWidget().selectAll()
        QTest.keyClick(self.app.focusWidget(), Qt.Key_Delete)
        QTest.keyClick(self.app.focusWidget(), Qt.Key_Return)
        QTest.qWait(1)
        self.assertEqual(self.people(window)[1], ("二胡 I", "6", "6"))

    def test_undo_comes_back_to_that_piece_in_that_concert(self):
        window = self.open_page(*self.TWO)
        self.click_words(window, "場次清單", "臺北場")
        self.click_words(window, "這場人數", "梆笛")
        QTest.keyClicks(self.app.focusWidget(), "0")
        QTest.keyClick(self.app.focusWidget(), Qt.Key_Return)
        QTest.qWait(1)
        QTest.keyClick(self.app.focusWidget(), Qt.Key_Escape)
        QTest.qWait(1)
        window.go(Place.CATALOG)
        window.undo()
        self.assertEqual((self.field(window, "concerts.name").text(), self.people(window)[0]), ("臺北場", ("梆笛", "2", "2")))
        window.redo()
        self.assertEqual(self.people(window)[0], ("梆笛", "2", "不用"))

    def test_typing_goes_on_while_something_else_changes_behind(self):
        window = self.open_page(self.TWO[0])
        core = self.catalogs.core
        row = core.view.concerts.concert(core.view.concerts.entries[0].id).rows[0]
        voices = core.view.piece(row.piece_id).voices
        self.click_words(window, "這場人數", "二胡 II")
        editor = self.app.focusWidget()
        QTest.keyClicks(editor, "9")
        core.set_stage_headcount(row.id, voices[0].part_id, Headcount(0))
        core.remove_voice(voices[1].part_id)
        self.app.processEvents()
        self.assertIs(self.app.focusWidget(), editor)
        self.assertEqual(editor.text(), "9")
        QTest.keyClick(editor, Qt.Key_Return)
        QTest.qWait(1)
        QTest.keyClick(self.app.focusWidget(), Qt.Key_Escape)
        QTest.qWait(1)
        self.assertEqual(self.people(window), [("梆笛", "2", "不用"), ("二胡 II", "6", "9"), ("大鑼", "2", "2")])

    def test_a_voice_gone_the_moment_it_is_opened_is_not_opened(self):
        """點下去時別的欄位先收好，清單跟著重寫，那個聲部剛好不在了"""
        window = self.open_page(self.TWO[0])
        core, rows = self.catalogs.core, window._concerts._stage.rows
        key = rows.cell_keys()[1]
        with patch.object(rows, "setFocus", side_effect=lambda *_reason: core.remove_voice(key.part_id)):
            rows.edit_cell(key)
        self.assertFalse(rows.is_editing())
        self.assertEqual([row[0] for row in self.people(window)], ["梆笛", "二胡 II", "大鑼"])

    def test_an_item_needs_the_most_of_each_voice(self):
        """同一批人演各樂章：每個聲部取各樂章最多的"""
        window = self.open_page(("夏季公演", "2027-07-17", "中山堂", ("春天",)))
        core = self.catalogs.core
        rows = core.view.concerts.concert(core.view.concerts.entries[0].id).rows
        for row, count in zip(rows, (3, 5, 4)):
            for voice in core.view.concerts.stage(row.id).voices:
                core.set_stage_headcount(row.id, voice.part_id, Headcount(count if voice.name == "高胡" else 1))
        self.app.processEvents()
        self.assertIn("還沒排人，要 6 人", self.words_on(window))

    def test_a_voice_that_is_gone_is_said_to_be_a_voice(self):
        window = self.open_page(self.TWO[0])
        core = self.catalogs.core
        row = core.view.concerts.concert(core.view.concerts.entries[0].id).rows[0]
        self.click_words(window, "這場人數", "二胡 I")
        QTest.keyClicks(self.app.focusWidget(), "9")
        core.remove_voice(core.view.piece(row.piece_id).voices[1].part_id)
        QTest.keyClick(self.app.focusWidget(), Qt.Key_Return)
        QTest.qWait(1)
        self.assertIn("這個聲部已經被別台電腦刪掉了", self.told(window))

    def test_an_item_shows_the_voices_of_every_movement(self):
        window = self.open_page(("夏季公演", "2027-07-17", "中山堂", ("春天",)))
        self.assertIn("《春天》組曲 Ⅰ、Ⅲ、Ⅳ", self.words_on(window))
        rows = [row[0] if len(row) == 1 else row[1] for row in self.rows_of(window, "這場人數")]
        self.assertEqual(rows, ["Ⅰ 杜鵑花開", "梆笛", "高胡", "Ⅲ 苗嶺春早", "梆笛", "高胡", "Ⅳ 水鄉綠野", "高胡"])


class TestDeletedFromTheLibrary(ConcertsWindowCase):
    """演的樂章、版本從譜庫刪掉了：這場人數不拿別的頂上，寫得出是哪一種"""

    def test_a_movement_and_an_edition(self):
        window = self.open_page(("夏季公演", "2026-12-18", "", ()))
        core = self.catalogs.core
        spring, breeze = (next(piece for piece in core.view.pieces if piece.title == title) for title in ("春天", "望春風"))
        edition = core.view.piece(breeze.id).edition_id
        core._change(lambda edits: edits.add(SHEET_EDITIONS, {"piece_id": breeze.id, "edition_label": "手抄譜"}))
        concert_id = core.view.concerts.entries[0].id
        core.add_to_program(concert_id, [(spring.id, spring.movements[2].id), (breeze.id, "")])
        self.app.processEvents()
        for title, remove, words in (
            ("春天 Ⅳ 水鄉綠野", lambda: core.remove_movement(spring.movements[2].id), "這個樂章已經從譜庫刪掉了"),
            ("《望春風》", lambda: core.remove_edition(edition), "這個版本已經從譜庫刪掉了"),
        ):
            with self.subTest(title):
                self.click_words(window, t("concerts.program"), title)
                self.assertTrue(self.people(window))
                self.assertNotIn(words, self.words_on(window))
                remove()
                self.app.processEvents()
                self.assertIn(words, self.words_on(window))
                self.assertNotIn("這首還沒有樂器表", self.words_on(window))
                self.assertEqual(window.findChild(StageRows).count(), 0)


class TestGoingThere(ConcertsWindowCase):
    """從別處到一場的那一首"""

    def test_a_piece_leads_to_the_concert_it_was_in(self):
        window = self.open_page(("臺北場", "2027-07-17", "中山堂", ("神遊浯州醉金城", "望春風")), ("高雄場", "2027-07-24", "音樂廳", ()))
        window.go(Place.CATALOG)
        piece = next(piece for piece in self.catalogs.core.view.pieces if piece.title == "望春風")
        played, = self.catalogs.core.view.concerts.played(piece.id)
        window.open_performance(played.performance_id)
        self.app.processEvents()
        self.assertEqual(self.field(window, "concerts.name").text(), "臺北場")
        self.assertIn("望春風", self.words_on(window))
        self.catalogs.core.remove_from_program([played.performance_id])
        window.open_performance(played.performance_id)
        self.assertIn("這首已經不在這場了", self.told(window))


class TestAnotherComputer(ElsewhereWindowTestCase):
    """另一台電腦同時在改同一場：按到的一定是人看到的那一個"""

    def setUp(self):
        super().setUp()
        self.window = self.start()
        self.window.resize(1400, 880)
        self.window.go(Place.PERFORMANCES)
        pieces = [piece for piece in self.core.view.pieces if not piece.movements][:3]
        self.titles = [f"《{piece.title}》" for piece in pieces]
        self.concert = self.core.add_concert("夏季公演", "2028-07-17", "中山堂")
        self.rows = self.core.add_to_program(self.concert, [(piece.id, "") for piece in pieces])
        self.pass_time(60)  # 送到 Google，那台才讀得到
        self.there = self.other_computer()
        self.app.processEvents()
        self.click_words(self.window, "場次清單", "夏季公演")
        self.drawn = self.drawn_list(self.window, "曲目單")

    def program(self) -> list:
        """曲目單每一列寫什麼"""
        return [next(words for words in row if not words.isdecimal()) for row in self.rows_of(self.window, "曲目單")]

    def meanwhile(self, change) -> None:
        """那台改了一次，這台收到"""
        change(self.there)
        self.pass_time(120)

    def test_a_key_after_the_chosen_one_vanished_does_nothing_to_the_next(self):
        self.drawn.setFocus()
        self.meanwhile(lambda there: there.remove_from_program([self.rows[0]]))
        self.assertEqual(self.program(), self.titles[1:])
        QTest.keyClick(self.drawn, Qt.Key_Delete)
        self.assertEqual(self.program(), self.titles[1:])
        self.assertIn("這首已經不在這場了", " ".join(self.words_on(self.window)))
        QTest.keyClick(self.drawn, Qt.Key_Delete)
        self.assertEqual(self.program(), self.titles[2:])

    def test_taking_one_off_here_the_next_key_is_meant_for_the_next(self):
        self.drawn.setFocus()
        QTest.keyClick(self.drawn, Qt.Key_Delete)
        QTest.keyClick(self.drawn, Qt.Key_Delete)
        self.assertEqual(self.program(), self.titles[2:])

    def test_a_button_held_down_while_the_concert_vanishes_does_nothing(self):
        button = self.button(self.window, "加曲目")
        QTest.mousePress(button, Qt.LeftButton)
        self.meanwhile(lambda there: there.remove_concert(self.concert))
        QTest.mouseRelease(button, Qt.LeftButton)
        self.app.processEvents()
        self.assertNotIn("加曲目", self.words_on(self.window))
        self.assertIn("「夏季公演」已經被別台電腦刪掉了", " ".join(self.words_on(self.window)))

    def test_a_key_after_the_concert_vanished_does_nothing_to_the_one_that_came_up(self):
        """打開的那一場被別台刪掉，換成另一場：手已經按下去的 Delete 不刪另一場的"""
        self.drawn.setFocus()
        self.meanwhile(lambda there: there.remove_concert(self.concert))
        before = self.program()
        self.assertTrue(before)
        QTest.keyClick(self.drawn, Qt.Key_Delete)
        self.assertEqual(self.program(), before)
        QTest.keyClick(self.drawn, Qt.Key_Delete)
        self.assertNotEqual(self.program(), before)

    def test_a_button_held_down_while_the_chosen_piece_vanishes_opens_no_other(self):
        self.hold_button(
            self.button(self.window, "開這首的譜"), lambda: self.meanwhile(lambda there: there.remove_from_program([self.rows[0]])),
        )
        self.assertTrue(self.window._concerts.isVisible())
        self.assertIn("這首已經不在這場了", " ".join(self.words_on(self.window)))

    def test_adding_held_down_while_one_vanishes_adds_nothing(self):
        """按著「加入」時勾好的少了一首：加的跟按鈕上寫的不一樣了"""
        self.core.remove_from_program([self.rows[2]])
        self.click(self.window, "加曲目")
        suite = next(piece for piece in self.core.view.pieces if piece.movements)
        for title in (self.titles[2].strip("《》"), suite.title):
            self.click_words(self.window, "譜庫的曲目", title)
        before = self.program()
        button = next(each for each in self.window.findChildren(PushButton) if each.isVisible() and each.text().startswith("加入 "))
        self.hold_button(button, lambda: self.meanwhile(lambda there: there.remove_piece(suite.id)))
        self.assertEqual(self.program(), before)
        self.assertIn("挑的曲目已經不在譜庫了", " ".join(self.words_on(self.window)))

    def test_a_concert_gone_while_elsewhere_says_nothing(self):
        self.window.go(Place.CATALOG)
        self.meanwhile(lambda there: there.remove_concert(self.concert))
        self.assertNotIn("已經被別台電腦刪掉了", " ".join(self.words_on(self.window)))

    def test_a_concert_gone_never_covers_what_can_be_undone(self):
        self.click_words(self.window, "曲目單", self.titles[0])
        QTest.keyClick(self.drawn, Qt.Key_Delete)
        self.there.remove_concert(self.concert)
        self.pass_time(5)
        self.core.look()
        self.pass_time(5)
        self.assertIsNone(self.core.view.concerts.concert(self.concert))
        self.assertIn(f"這場拿掉了「{self.titles[0].strip('《》')}」", " ".join(self.words_on(self.window)))
        self.window._toast.hide()  # 時間到了
        self.app.processEvents()
        self.assertIn("「夏季公演」已經被別台電腦刪掉了", self.words_on(self.window))
        self.window._toast.hide()
        self.app.processEvents()
        self.assertNotIn("「夏季公演」已經被別台電腦刪掉了", self.words_on(self.window))

    def test_a_concert_gone_is_not_told_once_it_is_back_or_the_person_has_left(self):
        for leaves in (True, False):
            with self.subTest(leaves=leaves):
                concert = self.core.add_concert("秋季公演", "2028-10-17", "中山堂")
                self.core.add_to_program(concert, [(self.core.view.pieces[0].id, "")])
                self.pass_time(120)
                self.there.look()
                self.pass_time(120)
                self.click_words(self.window, "場次清單", "秋季公演")
                self.core.set_concert(self.concert, venue=f"第 {leaves:d} 個場地")
                self.window.say("改了場地", undoable=True)
                self.there.remove_concert(concert)
                self.pass_time(5)
                self.core.look()
                self.pass_time(5)
                self.assertIn("改了場地", self.words_on(self.window))
                self.assertIsNone(self.core.view.concerts.concert(concert))
                if leaves:
                    self.window.go(Place.CATALOG)
                else:
                    self.there.undo()
                    self.pass_time(5)
                    self.core.look()
                    self.pass_time(5)
                    self.assertIsNotNone(self.core.view.concerts.concert(concert))
                self.window._toast.hide()
                self.app.processEvents()
                self.assertNotIn("已經被別台電腦刪掉了", " ".join(self.words_on(self.window)))
                self.window.go(Place.PERFORMANCES)
                self.app.processEvents()
                self.assertNotIn("已經被別台電腦刪掉了", " ".join(self.words_on(self.window)))

    def test_the_first_movement_vanishing_keeps_what_is_half_typed_for_the_item(self):
        piece = next(piece for piece in self.core.view.pieces if len(piece.movements) > 1)
        rows = self.core.add_to_program(self.concert, [(piece.id, each.id) for each in piece.movements])
        self.pass_time(60)
        self.there.look()
        self.pass_time(60)
        self.core.move_in_program(rows, "")
        self.app.processEvents()
        self.click_words(self.window, "曲目單", self.program()[0])
        self.activate(self.window)
        field = next(each for each in self.window.findChildren(QLineEdit) if each.accessibleName() == "指揮" and each.isVisible())
        field.setFocus()
        self.type_words(field, "客席指揮")
        self.pass_time(60)
        self.meanwhile(lambda there: (there.look(), self.pass_time(60), there.remove_from_program([rows[0]])))
        self.assertEqual(field.text(), "客席指揮")
        QTest.keyClick(field, Qt.Key_Return)
        self.app.processEvents()
        self.assertEqual([self.core.view.concerts.stage(row).row.conductor for row in rows[1:]], ["客席指揮"] * len(rows[1:]))

    def test_the_menu_deletes_the_concert_it_was_opened_for(self):
        self.click(self.window, "更多")
        self.meanwhile(lambda there: there.remove_concert(self.concert))
        left = [entry.id for entry in self.core.view.concerts.entries]
        self.pick_from_menu("刪除這場")
        self.assertEqual([entry.id for entry in self.core.view.concerts.entries], left)

    def test_what_is_half_typed_for_a_piece_that_vanished_goes_nowhere(self):
        field = next(each for each in self.window.findChildren(QLineEdit) if each.accessibleName() == "指揮" and each.isVisible())
        field.setFocus()
        self.type_words(field, "客席指揮")
        self.meanwhile(lambda there: there.remove_from_program([self.rows[0]]))
        QTest.keyClick(field, Qt.Key_Return)
        self.app.processEvents()
        self.assertEqual([row.conductor for row in self.core.view.concerts.concert(self.concert).rows], ["", ""])

    def test_what_both_typed_in_the_same_cell_is_chosen_by_a_person(self):
        """打字的時候那台改了同一格：打好的不默默蓋掉它；沒有要改（Esc）就換上現在的"""
        for key, column, theirs, ours in (("concerts.venue", "venue", "音樂廳", "實驗劇場"), ("concerts.conductor", "conductor", "那台指揮", "這台指揮")):
            change = {
                "venue": lambda there, words: there.set_concert(self.concert, venue=words),
                "conductor": lambda there, words: there.set_credits(self.rows[0], conductor=words),
            }[column]
            field = next(each for each in self.window.findChildren(QLineEdit) if each.accessibleName() == t(key) and each.isVisible())
            for leave, shown, left in ((Qt.Key_Escape, theirs, 0), (Qt.Key_Return, ours, 1)):
                with self.subTest(field=key, leave=leave):
                    field.setFocus()
                    field.selectAll()
                    self.type_words(field, ours)
                    self.meanwhile(lambda there: (there.look(), self.pass_time(60), change(there, theirs + "一" * left)))
                    self.assertEqual(field.text(), ours)
                    QTest.keyClick(field, leave)
                    QTest.qWait(1)
                    self.assertEqual(field.text(), shown)
                    self.assertEqual(len(self.core.elsewhere.to_choose), left)
            self.core.choose(self.core.elsewhere.to_choose[0], 0)

    def test_a_piece_deleted_while_picking_is_no_longer_picked(self):
        self.click(self.window, "加曲目")
        piece = next(piece for piece in self.core.view.pieces if piece.movements)
        self.click_words(self.window, "譜庫的曲目", piece.title)
        self.assertTrue(self.button(self.window, f"加入 {len(piece.movements)} 首").isEnabled())
        self.meanwhile(lambda there: there.remove_piece(piece.id))
        self.assertFalse(self.button(self.window, "加入").isEnabled())


class TestSavingFields(ConcertsWindowCase, SavingFieldCase):
    """名稱、日期、場地、指揮與獨奏跟其他改了就存的欄位一樣"""

    def test_each_saves_like_the_others(self):
        window = self.open_page(("夏季公演", "2027-07-17", "中山堂", ("望春風",)))
        core = self.catalogs.core
        concert = core.view.concerts.entries[0].id
        row = core.view.concerts.concert(concert).rows[0].id
        core.set_credits(row, conductor="社團指揮", soloist="高胡獨奏")
        self.app.processEvents()

        def entry():
            """現在的那一場"""
            return core.view.concerts.concert(concert).entry
        spot = Spot(Area.PERFORMANCES, concert_id=concert, performance_id=row)
        for name, words, stored in (
            ("演出名稱", "冬季公演", lambda: entry().name), ("日期", "2027/12/01", lambda: entry().date.replace("-", "/")),
            ("場地", "音樂廳", lambda: entry().venue), ("指揮", "客席指揮", lambda: core.view.concerts.stage(row).row.conductor),
            ("獨奏", "二胡獨奏", lambda: core.view.concerts.stage(row).row.soloist),
        ):
            self.check_saving_field(window, name, words, stored, spot, lambda: window.open_performance(row))

    def test_what_cannot_be_stored_is_never_lost_by_going_elsewhere(self):
        """寫不進這台電腦：換頁、挑曲目都留在這裡；換到別場、別首的回到原本那一個，字還在欄位裡"""
        window = self.open_page(
            ("臺北場", "2027-07-17", "", ("望春風", "春天")), ("高雄場", "2027-08-02", "", ("神遊浯州醉金城",)),
            ("花蓮場", "2027-09-10", "", ()),
        )
        core = self.catalogs.core
        self.click_words(window, "場次清單", "臺北場")
        self.activate(window)
        ways = (
            ("換到別首", lambda: self.click_words(window, "曲目單", "Ⅲ 苗嶺春早")),
            ("換到別場", lambda: self.click_words(window, "場次清單", "高雄場")),
            ("換到還沒有曲目的一場", lambda: self.click_words(window, "場次清單", "花蓮場")),
            ("加曲目", lambda: self.click(window, "加曲目")), ("換頁", lambda: self.click(window, "譜庫")),
        )
        for key, words in (("concerts.name", "夏季公演"), ("concerts.date", "2027/12/01"), ("concerts.conductor", "客席指揮")):
            for name, leave in ways if key == "concerts.conductor" else ways[1:]:
                with self.subTest(field=key, name=name), patch.object(core._store, "save", side_effect=OSError("disk full")):
                    field = self.field(window, key)
                    field.setFocus()
                    field.selectAll()
                    self.type_words(field, words)
                    leave()
                    QTest.qWait(5)
                    self.assertEqual((field.isVisible(), field.text(), field.hasFocus()), (True, words, True))
                    self.assertEqual(self.field(window, "concerts.name").text(), words if key == "concerts.name" else "臺北場")
                    self.assertIn("沒有存到這台電腦", self.told(window))
                    QTest.keyClick(field, Qt.Key_Escape)
        self.type_words(field, "客席指揮")
        with patch.object(core._store, "save", side_effect=OSError("disk full")):
            self.assertFalse(window.close())
            self.assertIn(t("window.typed.closing"), self.told(window))
        QTest.keyClick(field, Qt.Key_Return)
        QTest.qWait(1)
        concert = next(entry.id for entry in core.view.concerts.entries if entry.name == "臺北場")
        self.assertEqual(core.view.concerts.concert(concert).items[0].conductor, "客席指揮")
        self.assertNotIn(t("window.typed.closing"), self.told(window))


class TestLettingGo(ConcertsWindowCase):
    """按下到放開之間清單重寫、改到一半別處也在改：做的是人看到的那一件"""

    THREE = (("臺北場", "2027-07-17", "", ("望春風",)), ("高雄場", "2027-08-02", "", ()), ("花蓮場", "2027-09-10", "", ()))

    def test_the_piece_dragged_after_typing_a_conductor_is_the_one_seen(self):
        """指揮改成跟上一項同一位，兩項會連成一項、底下的列往下移：直接去拖的還是按下時看到的那一列"""
        window = self.open_page(("夏季公演", "2027-07-17", "中山堂", ("春天", "望春風", "神遊浯州醉金城")))
        core = self.catalogs.core
        rows = [row.id for row in core.view.concerts.concert(core.view.concerts.entries[0].id).rows]
        core.move_in_program([rows[3]], rows[0])
        core.set_credits(rows[0], conductor="甲指揮")
        core.set_credits(rows[1], conductor="乙指揮")
        core.remove_from_program([rows[2], rows[3]])
        self.app.processEvents()
        self.assertEqual(self.program(window), ["春天 Ⅰ 杜鵑花開", "春天 Ⅲ 苗嶺春早", "《神遊浯州醉金城》"])
        self.click_words(window, "曲目單", "春天 Ⅲ 苗嶺春早")
        self.activate(window)
        conductor = self.field(window, "concerts.conductor")
        conductor.setFocus()
        conductor.selectAll()
        self.type_words(conductor, "甲指揮")
        program = self.drawn_list(window, "曲目單")
        self.hold(program, self.place_in(program, "《神遊浯州醉金城》"), let_go=QPoint(100, 1))
        self.assertEqual(self.program(window)[0], "《神遊浯州醉金城》")
        self.assertIn("《春天》組曲 Ⅰ、Ⅲ", self.program(window))

    def test_the_concert_clicked_after_typing_a_date_is_the_one_that_opens(self):
        """日期打好直接點另一場：那一場要等這一下按完才會移走"""
        window = self.open_page(*self.THREE)
        self.click_words(window, "場次清單", "臺北場")
        date = self.field(window, "concerts.date")
        date.setFocus()
        date.selectAll()
        self.type_words(date, "2027/12/1")
        concerts = self.drawn_list(window, "場次清單")
        self.hold(concerts, self.place_in(concerts, "花蓮場"))
        self.assertEqual(self.field(window, "concerts.name").text(), "花蓮場")
        self.assertEqual([row[2] for row in self.concerts(window)], ["臺北場", "花蓮場", "高雄場"])
        self.assertEqual({entry.name: entry.date for entry in self.catalogs.core.view.concerts.entries}["臺北場"], "2027-12-01")

    def test_a_count_opened_and_left_alone_never_takes_back_what_another_changed(self):
        window = self.open_page(self.THREE[0])
        core = self.catalogs.core
        row = core.view.concerts.concert(core.view.concerts.entries[0].id).rows[0]
        voices = core.view.piece(row.piece_id).voices
        self.click_words(window, "這場人數", "二胡 I")
        core.set_stage_headcount(row.id, voices[1].part_id, Headcount(8))
        QTest.qWait(1)
        self.click_words(window, "這場人數", "梆笛")
        QTest.keyClick(self.app.focusWidget(), Qt.Key_Escape)
        QTest.qWait(1)
        self.assertEqual(self.people(window)[1], ("二胡 I", "6", "8"))

    def test_the_program_emptied_while_one_is_carried_is_empty_once_let_go(self):
        window = self.open_page(("夏季公演", "2027-07-17", "", ("望春風", "神遊浯州醉金城")))
        core, program = self.catalogs.core, self.drawn_list(window, "曲目單")
        ids = [row.id for row in core.view.concerts.concert(core.view.concerts.entries[0].id).rows]
        place = self.place_in(program, "《望春風》")
        QTest.mousePress(program.viewport(), Qt.LeftButton, pos=place)
        self.drag_to(program, place + QPoint(0, 40))
        core.remove_from_program(ids)
        QTest.qWait(1)
        QTest.mouseRelease(program.viewport(), Qt.LeftButton, pos=place + QPoint(0, 40))
        QTest.qWait(1)
        self.assertEqual(program.count(), 0)
        self.assertIn("這場還沒有曲目", self.words_on(window))

    def test_escape_puts_back_what_the_mouse_carries(self):
        window = self.open_page(("夏季公演", "2027-07-17", "", ("望春風", "神遊浯州醉金城")))
        program = self.drawn_list(window, "曲目單")
        place = self.place_in(program, "《望春風》")
        QTest.mousePress(program.viewport(), Qt.LeftButton, pos=place)
        self.drag_to(program, place + QPoint(0, 70))
        QTest.keyClick(program, Qt.Key_Escape)
        self.drag_to(program, place + QPoint(0, 75))
        QTest.mouseRelease(program.viewport(), Qt.LeftButton, pos=place + QPoint(0, 75))
        QTest.qWait(1)
        self.assertEqual(self.program(window), ["《望春風》", "《神遊浯州醉金城》"])

    def test_the_trash_held_down_while_the_item_grows_takes_nothing_off(self):
        """按著一項的垃圾桶時，隔開的樂章連進來了：拿掉的會比看到的多"""
        window = self.open_page(("夏季公演", "2027-07-17", "", ("春天", "望春風")))
        core, program = self.catalogs.core, self.drawn_list(window, "曲目單")
        concert = core.view.concerts.entries[0].id
        rows = [row.id for row in core.view.concerts.concert(concert).rows]
        core.move_in_program([rows[3]], rows[1])
        self.click_words(window, "曲目單", "《春天》組曲 Ⅰ、Ⅲ")
        self.hold(program, self.place_in(program, "從這場拿掉"), lambda: core.move_in_program([rows[3]], rows[2]))
        self.assertEqual([row.id for row in core.view.concerts.concert(concert).rows], rows)

    def test_the_calendar_never_opens_for_a_concert_that_came_up(self):
        window = self.open_page(*self.THREE[1:])
        core, date = self.catalogs.core, self.field(window, "concerts.date")
        opened = next(entry for entry in core.view.concerts.entries if entry.name == self.field(window, "concerts.name").text())
        QTest.mousePress(date, Qt.LeftButton, pos=date.icon_box().center())
        core.remove_concert(opened.id)
        QTest.qWait(1)
        QTest.mouseRelease(date, Qt.LeftButton, pos=date.icon_box().center())
        self.assertIsNone(QApplication.activePopupWidget())


class TestLayout(ConcertsWindowCase):
    """各種寬度下對齊、不截字、不重疊；鍵盤碰得到每一個能按的"""

    def each_page(self):
        """每種語言：有曲目單的一場、從譜庫挑、空的一場、沒有名稱的、還沒有演出"""
        concerts = (
            ("夏季公演 臺北場", "2027-07-17", "中山堂", ("神遊浯州醉金城", "春天", "望春風")), ("", "2026-05-20", "校內", ("望春風",)),
            ("空的", "六月初", "", ()),
        )
        for language in ("zh_TW", "en"):
            stock(self.catalog, *LIBRARY)
            window = self.open_window()
            window.go(Place.SETTINGS)
            self.choose(window, "介面語言" if get_locale() == "zh_TW" else "Language", language)
            window.go(Place.PERFORMANCES)
            yield window, language, "還沒有演出"
            window.close()
            window = self.open_page(*concerts)
            core = self.catalogs.core
            first = core.view.concerts.concert(core.view.concerts.entries[0].id)
            core.set_credits(first.rows[-1].id, conductor="客席指揮", soloist="二胡獨奏")
            core.set_stage_headcount(first.rows[-1].id, core.view.concerts.stage(first.rows[-1].id).voices[0].part_id, Headcount(0))
            self.app.processEvents()
            yield window, language, "一整項"
            self.click_words(window, t("concerts.program"), "《望春風》")
            yield window, language, "一首"
            self.click(window, t("concerts.pick.open"))
            self.click_words(window, t("concerts.pick.list"), "Ⅰ 杜鵑花開")
            yield window, language, "從譜庫挑"
            self.click(window, t("concerts.pick.cancel"))
            window.resize(1000, 700)
            self.app.processEvents()
            self.click(window, t("window.list.fold"))
            yield window, language, "收著"
            window.resize(1000, 700)
            self.app.processEvents()
            self.click(window, t("concerts.list"))
            for name in (t("concerts.unnamed"), "空的"):
                self.click_words(window, t("concerts.list"), name)
                yield window, language, name

    def test_every_page_is_tidy_at_every_width(self):
        for window, language, page in self.each_page():
            with self.subTest(language=language, page=page):
                self.assertEqual(layout_problems(window.centralWidget()), [])

    def test_long_names_keep_their_numbers(self):
        """英文名稱長，放不下時截前面的字：分得出第一部與第二部"""
        window, core = self.open_page(("夏季公演", "2027-07-17", "中山堂", ("望春風",))), self.catalogs.core
        core.set_instrument(core.view.book.instrument_of("二胡"), InstrumentField.ENGLISH, "Two-Stringed Fiddle of the Whole Ensemble")
        core.set_voice_language(LOCALE_EN)
        window.resize(1000, 700)
        self.app.processEvents()
        drawn = self.drawn_list(window, t("concerts.column.stage"))
        shown = [next(text.shown(drawn.font()) for text in drawn.texts_in(row) if text.short) for row in range(drawn.count())]
        self.assertEqual([(words[:3], words.split("…")[-1]) for words in shown[1:3]], [("Two", " I"), ("Two", " II")])

    def test_a_missing_score_is_always_told(self):
        """缺譜的聲部不管名稱多長都看得到「缺」：窄的時候截短名稱，留著編號；寬的時候右邊還空著就整個寫出來"""
        names = ("加鍵高音嗩吶 I", "加鍵高音嗩吶 II", "高音笙")
        for language in ("zh_TW", "en"):
            stock(self.catalog, *LIBRARY, Stocked("將軍令", "", ("梆笛", *names), lacking=names))
            window = self.open_window()
            window.go(Place.SETTINGS)
            self.choose(window, "介面語言" if get_locale() == "zh_TW" else "Language", language)
            window.close()
            window, core = self.open_page(("夏季公演", "2027-07-17", "中山堂", ("將軍令",)), width=900), self.catalogs.core
            core.set_voice_language(LOCALE_EN)
            drawn = self.drawn_list(window, t("concerts.column.stage"))
            for width in (900, 1400, 900):
                window.resize(width, 700)
                self.app.processEvents()
                present, *missing = [drawn.texts_in(row) for row in range(drawn.count())]
                with self.subTest(language=language, width=width):
                    self.assertNotIn(t("library.lacking"), [text.words for text in present])
                    for row, texts in enumerate(missing, 1):
                        mark = next(text for text in texts if text.words == t("library.lacking"))
                        self.assertTrue(QRectF(drawn.visualItemRect(drawn.item(row))).contains(mark.box))
                    shown = [next(text for text in texts if text.short) for texts in missing]
                    self.assertEqual({text.color for text in shown}, {"muted"})
                    words = [text.shown(drawn.font()) for text in shown]
                    self.assertEqual([each[:3] for each in words], ["Key", "Key", "Sop"])
                    self.assertEqual([each.split()[-1] for each in words[:2]], ["I", "II"])
                    self.assertEqual(any(text.is_cut(drawn.font()) for text in shown), width == 900)
            window.close()

    def test_the_column_names_stay_above_their_columns(self):
        """名稱長的一首，後面兩欄往右讓；欄名跟著"""
        stock(self.catalog, *LIBRARY, Stocked("將軍令", "", ("加鍵高音嗩吶 II",), lacking=("加鍵高音嗩吶 II",)))
        window, core = self.open_page(("夏季公演", "2027-07-17", "中山堂", ("將軍令", "望春風"))), self.catalogs.core
        core.set_voice_language(LOCALE_EN)
        for title in ("《將軍令》", "《望春風》"):
            self.click_words(window, t("concerts.program"), title)
            heads = {text.words: text.box.center().x() for text in self.drawn_list(window, t("concerts.columns")).texts_in(0)}
            counts = self.drawn_list(window, t("concerts.column.stage")).texts_in(0)[-2:]
            with self.subTest(title=title):
                self.assertEqual(
                    [heads[t("concerts.column.written")], heads[t("concerts.column.stage")]], [text.box.center().x() for text in counts],
                )

    def test_the_keyboard_reaches_everything_that_can_be_pressed(self):
        for window, language, page in self.each_page():
            for width in (1000, 1400):
                window.resize(width, 700)
                with self.subTest(language=language, page=page, width=width):
                    self.assertEqual(out_of_keyboard_reach(window), [])


if __name__ == "__main__":
    unittest.main()
