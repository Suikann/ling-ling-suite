# -*- coding: utf-8 -*-
"""
外借在畫面上：曲目資訊的「外借」、清單與曲名下面的「不可外借」（ui/app/loan_card.py），匯出時借給誰在 tests/test_export_loans_window.py
"""
import os
import sys
import unittest
from datetime import datetime

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest

from core.catalog_constants import SHEET_EDITIONS, SHEET_LOANS
from core.constants import LOCALE_EN
from core.locale import set_locale
from tests.app_window_case import AppWindowTestCase
from tests.catalog_core_case import add_places
from tests.failing_writes import FailingWrites
from tests.page_layout import layout_problems, out_of_keyboard_reach
from tests.stocked_catalog import Stocked, stock
from ui.app.loan_card import LoanCard
from ui.app.parts import Field, Switch
from ui.app.rows import DrawnList

SPRING, WIND = Stocked("春天", "顧冠仁", ("梆笛", "二胡")), Stocked("望春風", "鄧雨賢", ("梆笛", "二胡"))


class LoanWindowCase(AppWindowTestCase):
    """「春天」有兩個版本、兩個樂章，「望春風」只有一個版本；打開「望春風」的曲目資訊"""

    def setUp(self):
        super().setUp()
        stock(self.catalog, SPRING, WIND)
        self.files = FailingWrites()
        self.window = self.open_window()
        self.core = self.catalogs.core
        self.spring, self.breeze = (
            next(entry.id for entry in self.core.view.pieces if entry.title == title) for title in ("春天", "望春風")
        )
        self.core._change(lambda edits: add_places(edits, self.spring))
        self.core._now = lambda: datetime(2026, 12, 28, 20, 0).astimezone()
        QTest.qWait(1)
        self.open("望春風")

    def open(self, title: str):
        """點一首，打開它的曲目資訊"""
        self.click_words(self.window, "曲目", title)
        if not self.card.isVisible():
            self.click(self.window, "曲目資訊")

    @property
    def card(self) -> LoanCard:
        """外借那張卡片"""
        return self.window.findChild(LoanCard)

    @property
    def switch(self) -> Switch:
        """不可外借的開關"""
        return self.card.findChild(Switch)

    def field(self, name: str) -> Field:
        """卡片上的欄位"""
        return next(field for field in self.card.findChildren(Field) if field.accessibleName() == name)

    def editions(self, piece_id: str) -> list:
        """一首的版本（編號）"""
        return [row_id for row_id, row in self.core.view.rows[SHEET_EDITIONS].items() if row["piece_id"] == piece_id]

    def loans(self) -> list:
        """譜庫裡的每一筆：日期、借給誰、給了什麼"""
        return [(row["date"], row["borrower"], row["items"]) for row in self.core.view.rows[SHEET_LOANS].values()]

    def shown(self) -> list:
        """卡片上寫的每一筆，一筆一行"""
        listed = next(drawn for drawn in self.card.findChildren(DrawnList)).isVisible()
        return [" ".join(row) for row in self.rows_of(self.window, "外借")] if listed else []

    def record(self, borrower: str, given: str = ""):
        """打借給誰、給了什麼，按「記一筆」"""
        self.type_words(self.field("借給哪一團"), borrower)
        if given:
            self.type_words(self.field("給了什麼"), given)
        self.click(self.card, "記一筆")
        QTest.qWait(1)


class TestNotForLoan(LoanWindowCase):
    """不可外借的開關，與看得到它的地方"""

    def test_it_is_seen_in_the_list_and_under_the_title(self):
        self.assertIn("沒有借出過", self.words_on(self.card))
        self.switch.click()
        QTest.qWait(1)
        self.assertTrue(self.core.view.piece(self.breeze).not_for_loan)
        self.assertIn(["望春風", "鄧雨賢　不可外借"], self.rows_of(self.window, "曲目"))
        self.assertIn("「望春風」不可外借了", self.words_on(self.window))
        self.assertFalse(self.field("借給哪一團").isVisible())
        self.click(self.window, "完成")
        self.assertTrue(any("不可外借" in words for words in self.words_on(self.window)))
        self.window.undo()
        QTest.qWait(1)
        self.assertTrue(self.card.isVisible())  # 回到改的地方
        self.assertFalse(self.switch.isChecked())
        self.assertNotIn("不可外借", str(self.rows_of(self.window, "曲目")))

    def test_the_composer_is_still_seen_in_a_narrow_window(self):
        """英文的字長、還有缺譜：不可外借不能把作曲家整個擠掉，同名的曲目才分得開"""
        self.core.set_not_for_loan(self.spring, self.editions(self.spring)[0], True)
        self.addCleanup(set_locale, "zh_TW")
        self.window._choose_language(LOCALE_EN)
        self.window.resize(900, 700)
        QTest.qWait(1)
        row = next(row for row in self.rows_of(self.window, "Pieces") if row[0] == "春天")
        self.assertEqual(row[1:], ["顧冠仁", "Partly Not for Loan", "Missing 4"])

    def test_only_one_of_two_editions(self):
        first, second = self.editions(self.spring)
        self.core.set_not_for_loan(self.spring, second, True)
        QTest.qWait(1)
        self.open("春天")
        self.assertIn("有版本不可外借", str(self.rows_of(self.window, "曲目")))
        self.assertEqual((self.switch.isChecked(), self.field("借給哪一團").isVisible()), (False, True))
        self.window._catalog.open_piece(self.spring, "", second)
        QTest.qWait(1)
        self.assertEqual((self.switch.isChecked(), self.field("借給哪一團").isVisible()), (True, False))
        self.switch.click()
        self.assertIn("「春天」的「手抄譜」可以外借了", self.words_on(self.window))

    def test_changed_elsewhere_while_the_switch_is_held(self):
        """按著的時候別處標了：看到的是「可以」，放開不會變成又拿掉"""
        self.hold_button(self.switch, lambda: self.core.set_not_for_loan(self.breeze, self.editions(self.breeze)[0], True))
        self.assertTrue(self.core.view.piece(self.breeze).not_for_loan)
        self.assertTrue(self.switch.isChecked())

    def test_another_piece_opened_while_the_switch_is_held(self):
        self.hold_button(self.switch, lambda: self.window._catalog.open_piece(self.spring, "", ""))
        self.assertFalse(any(row["not_for_loan"] for row in self.core.view.rows[SHEET_EDITIONS].values()))

    def test_it_goes_back_when_it_cannot_be_stored(self):
        self.files.block(os.path.join(self.catalog, "catalog.json"))
        self.switch.click()
        QTest.qWait(1)
        self.assertEqual((self.switch.isChecked(), self.core.view.piece(self.breeze).not_for_loan), (False, False))


class TestLoans(LoanWindowCase):
    """記一筆、刪掉一筆"""

    def test_recording_one_today_and_undoing_it(self):
        self.record("某某高中國樂社", "18 份")
        self.assertEqual(self.loans(), [("2026-12-28", "某某高中國樂社", "18 份")])
        self.assertEqual(self.shown(), ["2026/12/28 某某高中國樂社 18 份 刪除"])
        self.assertIn("記下了借給某某高中國樂社", self.words_on(self.window))
        self.assertEqual((self.field("借給哪一團").text(), self.field("給了什麼").text()), ("", ""))
        self.click(self.window._toast, "復原")
        QTest.qWait(1)
        self.assertEqual((self.loans(), self.shown()), ([], []))
        self.assertIn("沒有借出過", self.words_on(self.card))

    def test_the_page_was_open_past_midnight(self):
        """記的一定是畫面上寫的那一天：開始打字時換成今天；打好才過半夜的照寫著的記，記好再換"""
        when = self.field("借出的日期")
        self.core._now = lambda: datetime(2026, 12, 29, 0, 5).astimezone()
        self.type_words(self.field("借給哪一團"), "甲團")
        self.assertEqual(when.text(), "2026/12/29")
        self.core._now = lambda: datetime(2026, 12, 30, 0, 5).astimezone()
        self.click(self.card, "記一筆")
        self.assertEqual((self.loans(), when.text()), ([("2026-12-29", "甲團", "")], "2026/12/30"))

    def test_enter_records_it_with_the_date_typed(self):
        date, who = self.field("借出的日期"), self.field("借給哪一團")
        self.assertEqual(date.text(), "2026/12/28")
        date.setFocus()
        date.selectAll()
        self.type_words(date, "2025/9/3")
        who.setFocus()
        self.type_words(who, "甲團")
        QTest.keyClick(who, Qt.Key_Return)
        QTest.qWait(1)
        self.assertEqual(self.loans(), [("2025-09-03", "甲團", "")])
        self.assertEqual(date.text(), "2026/12/28")  # 下一筆又從今天起

    def test_a_date_without_a_year_is_the_last_one_that_passed(self):
        date = self.field("借出的日期")
        date.setFocus()
        date.selectAll()
        self.type_words(date, "9/3")
        QTest.keyClick(date, Qt.Key_Return)
        self.assertEqual(date.text(), "2026/09/03")

    def test_a_date_nobody_can_read_goes_back(self):
        date = self.field("借出的日期")
        date.setFocus()
        date.selectAll()
        self.type_words(date, "九月初")
        QTest.keyClick(date, Qt.Key_Return)
        self.assertEqual(date.text(), "2026/12/28")
        self.assertIn("日期看不懂：九月初", self.words_on(self.window))

    def test_nothing_is_recorded_with_a_date_that_was_just_turned_back(self):
        """打了看不懂的日期就按「記一筆」：不會照今天記下來"""
        self.type_words(self.field("借給哪一團"), "甲團")
        date = self.field("借出的日期")
        date.setFocus()
        date.selectAll()
        self.type_words(date, "九月初")
        self.click(self.card, "記一筆")
        self.assertFalse(self.loans())
        self.assertIn("日期看不懂：九月初", self.words_on(self.window))
        self.click(self.card, "記一筆")  # 看過了，就是今天
        self.assertEqual(self.loans(), [("2026-12-28", "甲團", "")])

    def test_a_date_half_typed_does_not_go_to_the_next_piece(self):
        date = self.field("借出的日期")
        date.setFocus()
        date.selectAll()
        self.type_words(date, "2025/9/3")
        self.window._catalog.open_piece(self.spring, "", "")
        QTest.qWait(1)
        self.assertEqual(date.text(), "2026/12/28")

    def test_somebody_has_to_be_named(self):
        self.click(self.card, "記一筆")
        self.assertIn("先寫借給誰", self.words_on(self.window))
        self.assertFalse(self.loans())
        self.assertTrue(self.field("借給哪一團").hasFocus())

    def test_deleting_the_one_that_was_pressed(self):
        for who, day in (("甲團", "2024-03-08"), ("乙團", "2025-09-03")):
            self.core.lend(self.breeze, self.editions(self.breeze)[0], who, day)
        QTest.qWait(1)
        self.assertEqual([row.split()[1] for row in self.shown()], ["乙團", "甲團"])
        self.click_words(self.window, "外借", "甲團", "刪除")
        QTest.qWait(1)
        self.assertEqual([each[1] for each in self.loans()], ["乙團"])
        self.assertIn("刪除了借給甲團的紀錄", self.words_on(self.window))
        self.click(self.window._toast, "復原")
        self.assertEqual(sorted(each[1] for each in self.loans()), ["乙團", "甲團"])

    def test_the_row_under_the_mouse_changed_while_it_was_held(self):
        edition = self.editions(self.breeze)[0]
        self.core.lend(self.breeze, edition, "甲團", "2024-03-08")
        QTest.qWait(1)
        drawn = self.drawn_list(self.window, "外借")
        self.hold(drawn, self.place_in(drawn, "刪除"), lambda: self.core.lend(self.breeze, edition, "乙團", "2025-09-03"))
        self.assertEqual(len(self.loans()), 2)

    def test_deleting_with_the_keyboard(self):
        self.core.lend(self.breeze, self.editions(self.breeze)[0], "甲團", "2024-03-08")
        QTest.qWait(1)
        drawn = self.drawn_list(self.window, "外借")
        drawn.setFocus()
        QTest.keyClick(drawn, Qt.Key_Return)
        self.assertFalse(self.loans())

    def test_what_was_typed_stays_when_something_comes_in_and_goes_with_the_piece(self):
        who = self.field("借給哪一團")
        self.type_words(who, "某某高")
        self.core.lend(self.breeze, self.editions(self.breeze)[0], "甲團", "2024-03-08")
        QTest.qWait(1)
        self.assertEqual((who.text(), len(self.shown())), ("某某高", 1))
        self.open("春天")
        self.assertEqual((who.text(), self.shown()), ("", []))

    def test_who_borrowed_before_is_offered(self):
        self.core.lend(self.spring, self.editions(self.spring)[0], "某某高中國樂社", "2024-03-08")
        self.core.lend(self.spring, self.editions(self.spring)[0], "校友團", "2024-03-09")
        QTest.qWait(1)
        who = self.field("借給哪一團")
        who.setFocus()
        self.type_words(who, "高中")
        popup = who.completer().popup()
        self.assertTrue(popup.isVisible())
        self.assertEqual([popup.model().index(row, 0).data() for row in range(popup.model().rowCount())], ["某某高中國樂社"])
        popup.hide()

    def press_in(self, popup, *keys):
        """清單開著時按鍵：系統交給開著的那個清單，再由它轉給欄位"""
        for key in keys:
            QTest.keyClick(popup if popup.isVisible() else self.field("借給哪一團"), key)
            QTest.qWait(1)

    def test_enter_picks_the_name_and_does_not_record_yet(self):
        """清單開著時按 Enter 只是挑名字：還要填給了什麼、改日期；再按一次才是記一筆"""
        edition = self.editions(self.breeze)[0]
        self.core.lend(self.breeze, edition, "某某高中國樂社", "2025-09-03")
        before, who = self.loans(), self.field("借給哪一團")
        popup = who.completer().popup()
        who.setFocus()
        self.type_words(who, "某某")
        self.press_in(popup, Qt.Key_Down, Qt.Key_Return)
        self.assertEqual((self.loans(), who.text(), popup.isVisible()), (before, "某某高中國樂社", False))
        self.type_words(self.field("給了什麼"), "18 份")
        who.setFocus()
        self.press_in(popup, Qt.Key_Return)
        self.assertEqual(self.loans()[-1], ("2026-12-28", "某某高中國樂社", "18 份"))

    def test_enter_with_nothing_picked_records_what_was_typed(self):
        """清單開著、沒有挑：記打的那個名字，清單跟著收起來"""
        self.core.lend(self.breeze, self.editions(self.breeze)[0], "某某高中國樂社", "2025-09-03")
        who = self.field("借給哪一團")
        popup = who.completer().popup()
        who.setFocus()
        self.type_words(who, "某某")
        self.assertTrue(popup.isVisible())
        self.press_in(popup, Qt.Key_Return)
        self.assertEqual((self.loans()[-1][1], who.text(), popup.isVisible()), ("某某", "", False))

    def test_an_edition_closed_elsewhere_at_the_last_moment(self):
        self.type_words(self.field("借給哪一團"), "甲團")
        add = self.button(self.card, "記一筆")
        self.hold_button(add, lambda: self.core.set_not_for_loan(self.breeze, self.editions(self.breeze)[0], True))
        self.assertFalse(self.loans())

    def test_a_deleted_edition_still_says_it_was_lent(self):
        """版本刪掉了，那一首的曲目資訊照樣看得到它借出過，說是哪個版本"""
        first, second = self.editions(self.spring)
        self.core.lend(self.spring, second, "甲團", "2025-09-03", "18 份")
        self.core.remove_edition(second)
        QTest.qWait(1)
        self.open("春天")
        self.assertEqual(self.shown(), ["2025/09/03 甲團 刪掉的「手抄譜」　18 份 刪除"])
        self.core.lend(self.spring, first, "乙團", "2024-03-08")
        QTest.qWait(1)
        self.assertEqual([row.split()[1] for row in self.shown()], ["乙團", "甲團"])

    def test_the_deleted_one_is_listed_in_the_settings(self):
        self.core.remove_loan(self.core.lend(self.breeze, self.editions(self.breeze)[0], "甲團", "2024-03-08"))
        self.click(self.window, "設定")
        QTest.qWait(1)
        listed = [" ".join(row) for row in self.rows_of(self.window, "刪掉和換掉的，留 30 天")]
        self.assertTrue(any("借給甲團的紀錄 望春風 拿回來" in row for row in listed), listed)
        self.click_words(self.window, "刪掉和換掉的，留 30 天", "借給甲團的紀錄", "拿回來")
        QTest.qWait(1)
        self.assertEqual(self.loans(), [("2024-03-08", "甲團", "")])
        self.assertIn("「借給甲團的紀錄」拿回來了", self.words_on(self.window))


class TestLayout(LoanWindowCase):
    """放得下、對得齊、鍵盤走得到"""

    def test_every_width_in_both_languages(self):
        edition = self.editions(self.breeze)[0]
        self.core.lend(self.breeze, edition, "某某高中國樂社與校友聯合演出團", "2025-09-03", "Ⅰ 杜鵑花開　25 份、Ⅳ 水鄉綠野　18 份")
        self.core.lend(self.breeze, edition, "甲團", "2024-03-08")
        self.core.set_not_for_loan(self.spring, self.editions(self.spring)[0], True)
        self.addCleanup(set_locale, "zh_TW")
        for locale in ("zh_TW", LOCALE_EN):
            self.window._choose_language(locale)
            QTest.qWait(1)
            with self.subTest(locale=locale):
                self.assertEqual(layout_problems(self.window), [])
                self.assertEqual(out_of_keyboard_reach(self.window), [])


if __name__ == "__main__":
    unittest.main()
