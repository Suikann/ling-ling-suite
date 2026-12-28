# -*- coding: utf-8 -*-
"""
設定的「樂器」與聲部名稱寫中文或英文：從主視窗操作（ui/app/instrument_card.py、naming_card.py）
"""
import itertools
import os
import sys
import unittest
from unittest.mock import PropertyMock, patch

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from PySide6.QtCore import QPoint, QRect, Qt
from PySide6.QtGui import QFont
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel, QScrollArea, QStylePainter, QWidget

from core.catalog_constants import KEPT_DAYS, SHEET_PARTS, SHEET_SECTIONS
from core.catalog_import import PieceImport, VoiceImport
from core.catalog_steps import Area, Spot
from core.catalog_view import CatalogView
from core.constants import LOCALE_EN, LOCALE_ZH_TW, OrchestraType
from core.instrument_edits import InstrumentField, set_words
from core.instrument_table import KNOWN_INSTRUMENTS
from core.locale import set_locale, t
from ui.app import look
from ui.app.instrument_card import InstrumentCard
from ui.app.messages import Toast
from ui.app.parts import Choice, Field, PushButton
from ui.app.settings_page import SettingsPage
from ui.app.window import Place
from tests.page_layout import layout_problems, out_of_keyboard_reach
from tests.saving_fields import SavingFieldCase


class InstrumentWindowTestCase(SavingFieldCase):
    """國樂與西樂各有的譜庫，打開設定"""

    PIECES = {
        "望春風": ("梆笛", "高音嗩吶 I", "加鍵高音嗩吶", "揚琴", "擊樂", "二胡 I", "二胡 II", "大提琴", "口白"),
        "月夜": ("新笛 I、II", "二胡", "低音提琴"), "四季": ("長笛", "法國號", "定音鼓", "小提琴 I", "大提琴"),
    }

    # 卡片上不是聲部組的標題
    NOT_SECTIONS = ("樂器", "國樂團", "西樂團", "Instruments", "Chinese orchestra", "Western orchestra")

    def opened(self):
        """打開設定頁"""
        self.core = self.open_core()
        for title, voices in self.PIECES.items():
            self.core.import_piece(PieceImport(title, "", "", tuple(VoiceImport(voice, "") for voice in voices)))
        self.core.stop()
        window = self.open_window()
        self.core = self.catalogs.core
        window.go(Place.SETTINGS)
        QTest.qWait(1)
        return window

    def wait_until(self, is_done, told: str):
        """等到做完；電腦忙的時候多等一下"""
        for _time in range(500):
            if is_done():
                return
            QTest.qWait(10)
        self.fail(told)

    def card(self, window) -> InstrumentCard:
        """「樂器」那張卡片"""
        return window.findChild(InstrumentCard)

    def box(self, window, name: str):
        """叫這個名稱的欄位或選單"""
        found = [
            each for kind in (Field, Choice) for each in self.card(window).findChildren(kind)
            if each.accessibleName() == name and not each.isHidden()
        ]
        self.assertTrue(found, f"沒有「{name}」")
        return found[0]

    def type_in(self, window, name: str, words: str, key=Qt.Key_Return):
        """整段換成別的字，按 Enter"""
        box = self.box(window, name)
        box.setFocus()
        box.selectAll()
        self.type_words(box, words) if words else QTest.keyClick(box, Qt.Key_Delete)
        if key:
            QTest.keyClick(box, key)
        QTest.qWait(1)
        return box

    def pick(self, window, name: str, value: str):
        """在選單選一項"""
        box = self.box(window, name)
        box.showPopup()
        QTest.qWait(1)
        box.view().setCurrentIndex(box.model().index(box.findText(value), 0))
        QTest.keyClick(box.view(), Qt.Key_Return)
        QTest.qWait(1)

    def told(self, window) -> str:
        """下方那句話"""
        toast = window.findChild(Toast)
        return " ".join(label.text() for label in toast.findChildren(QLabel)).strip() if toast.isVisible() else ""

    def listed(self, window) -> list:
        """由上到下：一段的名稱，與每一列的全名"""
        found = []
        for each in self.card(window).findChildren(QLabel) + self.card(window).findChildren(Field):
            is_title = isinstance(each, QLabel) and each.property("role") in ("strong", "") and each.text() not in self.NOT_SECTIONS
            if each.isVisible() and (is_title or each.accessibleName().endswith("的全名")):
                found.append((each.mapTo(self.card(window), each.rect().topLeft()).y(), each.text(), is_title))
        return [f"[{words}]" if is_title else words for _y, words, is_title in sorted(found)]

    def names(self, title: str) -> list:
        """一首的聲部名稱"""
        piece = next(entry for entry in self.core.view.pieces if entry.title == title)
        return [voice.name for voice in self.core.view.piece(piece.id).voices]


class TestList(InstrumentWindowTestCase):
    """列出哪些"""

    def test_a_section_at_a_time_from_the_top_of_the_score(self):
        window = self.opened()
        self.assertEqual(self.listed(window), [
            "[吹管]", "梆笛", "新笛", "高音嗩吶", "加鍵高音嗩吶", "[彈撥]", "揚琴", "[打擊]", "擊樂", "[拉弦]", "二胡", "[低音]", "大提琴", "低音提琴",
            "[未設定]", "口白", "[木管]", "長笛", "[銅管]", "法國號", "[打擊]", "定音鼓", "[弦樂]", "小提琴", "大提琴",
        ])
        words = self.words_on(window)
        self.assertLess(words.index("國樂團"), words.index("西樂團"))
        self.assertEqual([self.box(window, f"高音嗩吶{what}").text() for what in ("的英文", "在譜上也會寫成")], [
            "Soprano Suona", "高嗩、s.suona",
        ])

    def test_sections_are_named_in_the_language_of_the_interface(self):
        window = self.opened()
        self.choose(window, "介面語言", LOCALE_EN)
        self.addCleanup(set_locale, LOCALE_ZH_TW)
        QTest.qWait(1)
        words = self.words_on(window)
        self.assertEqual([word for word in words if word in ("吹管", "弦樂", "未設定", "Winds", "Strings", "Western orchestra")], [
            word for word in words if word in ("Winds", "Strings", "Western orchestra")
        ])
        self.assertIn("Western orchestra", words)
        self.assertEqual(self.box(window, "Section of 梆笛").currentText(), "Winds")

    def test_an_empty_library_says_so(self):
        window = self.open_window()
        window.go(Place.SETTINGS)
        QTest.qWait(1)
        self.assertIn("譜庫裡有了樂器表，就列在這裡", self.words_on(window))


class TestEditing(InstrumentWindowTestCase):
    """改每一欄"""

    def test_a_new_full_name(self):
        window = self.opened()
        self.type_in(window, "二胡的全名", "南胡")
        self.assertIn("「二胡」改成「南胡」了，2 首曲目一起換", self.told(window))
        self.assertEqual(self.names("望春風")[5:7], ["南胡 I", "南胡 II"])
        self.assertEqual(self.box(window, "南胡在譜上也會寫成").text(), "二胡")
        self.click(window.findChild(Toast), "復原")
        QTest.qWait(1)
        self.assertEqual((self.names("月夜")[1], self.box(window, "二胡的全名").text()), ("二胡", "二胡"))

    def test_leaving_the_field_saves_it(self):
        window = self.opened()
        self.type_in(window, "二胡的英文", "Er-hu", key=None)
        self.box(window, "大提琴的英文").setFocus()
        QTest.qWait(1)
        self.assertIn("「二胡」的英文改好了", self.told(window))
        self.core.set_voice_language(LOCALE_EN)
        self.assertEqual(self.names("月夜"), ["Xindi I, II", "Er-hu", "Double Bass"])

    def test_another_way_of_writing_it(self):
        window = self.opened()
        self.type_in(window, "大提琴在譜上也會寫成", "Violoncello、口白")
        self.assertIn("「大提琴」在譜上的寫法改好了，1 首曲目一起換", self.told(window))
        self.assertEqual(self.names("望春風")[-1], "大提琴")
        self.assertNotIn("口白", self.listed(window))

    def test_a_section_chosen_moves_it_there_at_once(self):
        window = self.opened()
        self.pick(window, "二胡的聲部組", "低音")
        self.assertIn("「二胡」換到低音了，2 首曲目一起換", self.told(window))
        listed = self.listed(window)
        self.assertNotIn("[拉弦]", listed)
        self.assertEqual(listed[listed.index("[低音]") + 1:][:3], ["大提琴", "低音提琴", "二胡"])
        self.click(window.findChild(Toast), "復原")
        QTest.qWait(1)
        self.assertIn("[拉弦]", self.listed(window))

    def test_the_two_orchestras_have_their_own_sections(self):
        window = self.opened()
        self.pick(window, "大提琴的聲部組", "拉弦")
        self.assertIn("「大提琴」換到拉弦了，1 首曲目一起換", self.told(window))
        self.assertEqual(self.listed(window)[-3:], ["[弦樂]", "小提琴", "大提琴"])

    def test_a_name_that_cannot_be_used_goes_back(self):
        window = self.opened()
        for words, told in (("大提琴", "已經有大提琴了"), ("", "要有中文全名"), ("二胡 I", "「二胡 I」不能用")):
            with self.subTest(words=words):
                box = self.type_in(window, "二胡的全名", words)
                self.assertTrue(self.told(window).startswith(told), self.told(window))
                self.assertEqual(box.text(), "二胡")
        self.assertFalse(self.core.can_undo and self.core._state.rows["樂器對照"])

    def test_clearing_the_english_name_goes_back_to_the_built_in_one(self):
        window = self.opened()
        self.type_in(window, "二胡的英文", "Er-hu")
        self.assertEqual(self.type_in(window, "二胡的英文", "").text(), "Erhu")


    def test_what_cannot_be_used_does_not_take_the_others_with_it(self):
        """譜上也會寫成打了好幾個：能用的留著，說哪一個不行"""
        window = self.opened()
        box = self.type_in(window, "二胡在譜上也會寫成", "南胡、大提琴、奚琴 1、奚琴")
        self.assertEqual(box.text(), "南胡、奚琴")
        for words in ("「二胡」在譜上的寫法改好了", "已經有大提琴了", "「奚琴 1」不能用"):
            self.assertIn(words, self.told(window))
        turns = self.core.turns
        box = self.type_in(window, "二胡在譜上也會寫成", "南胡、奚琴、梆笛")  # 只有不能用的那一個是新的
        self.assertEqual((box.text(), self.core.turns), ("南胡、奚琴", turns))
        self.assertIn("已經有梆笛了", self.told(window))

    def test_every_field_saves_like_the_others(self):
        window = self.opened()
        erhu = self.core.view.book.instrument_of("二胡")
        for name, words, stored in (
            ("二胡的全名", "南胡", lambda entry: entry.name), ("二胡的英文", "Er-hu", lambda entry: entry.english),
            ("二胡在譜上也會寫成", "奚琴、胡琴", lambda entry: "、".join(entry.aliases)),
        ):
            self.check_saving_field(
                window, name, words, lambda stored=stored: stored(self.core.view.book.entry(erhu)), Spot(Area.SETTINGS),
                lambda: window.go(Place.SETTINGS),
            )

    def test_what_cannot_be_stored_keeps_the_settings_open(self):
        """寫不進這台電腦：換頁、關視窗都留在這裡，字還在那一欄；寫得進去了就存好、換得了頁"""
        window = self.opened()
        self.activate(window)
        with patch.object(self.core._store, "save", side_effect=OSError("disk full")):
            box = self.type_in(window, "二胡的英文", "Er-hu", key=None)
            self.click(window, "譜庫")
            self.assertEqual((box.isVisible(), box.text(), box.hasFocus()), (True, "Er-hu", True))
            self.assertFalse(window.close())
        self.click(window, "譜庫")
        self.assertEqual((self.core.view.book.entry_of("二胡").english, box.isVisible()), ("Er-hu", False))

    def test_what_changed_behind_shows_once_nothing_is_typed(self):
        """打到一半時別處改了同一欄：按 Esc、或打的不能用，換上現在的"""
        window = self.opened()
        erhu, box = self.core.view.book.instrument_of("二胡"), self.box(window, "二胡的全名")
        for words, key, now in (("南", Qt.Key_Escape, "南胡"), ("大提琴", Qt.Key_Return, "胡琴")):
            with self.subTest(words=words):
                box.setFocus()
                box.selectAll()
                self.type_words(box, words)
                self.core._change(lambda edits, now=now: set_words(edits, erhu, InstrumentField.NAME, now))
                QTest.qWait(1)
                self.assertEqual(box.text(), words)
                QTest.keyClick(box, key)
                QTest.qWait(1)
                self.assertEqual(box.text(), now)

    def test_undoing_it_comes_back_to_that_row(self):
        """復原之後捲到那一種樂器；焦點不會掉進別的欄位"""
        window = self.opened()
        window.resize(1000, 600)
        self.pick(window, "二胡的聲部組", "低音")
        self.assertTrue(self.is_seen(window, "二胡的聲部組"))
        area = window.findChild(SettingsPage).findChild(QScrollArea)
        area.verticalScrollBar().setValue(0)
        self.activate(window)
        button = next(each for each in window._toast.findChildren(PushButton) if each.text() == "復原")
        button.setFocus()
        QTest.keyClick(button, Qt.Key_Space)
        QTest.qWait(20)
        self.assertEqual(self.core.view.book.section_of("二胡", OrchestraType.CHINESE), "拉弦")
        self.assertTrue(self.is_seen(window, "二胡的聲部組"))
        self.assertNotIsInstance(QApplication.focusWidget(), (Field, Choice))
        QTest.keyClick(QApplication.focusWidget(), Qt.Key_Tab)
        self.assertEqual(QApplication.focusWidget().accessibleName(), "二胡的全名")

    def is_seen(self, window, name: str) -> bool:
        """整個欄位都在看得到的範圍裡"""
        QTest.qWait(20)
        box, area = self.box(window, name), window.findChild(SettingsPage).findChild(QScrollArea)
        return area.viewport().rect().contains(QRect(box.mapTo(area.viewport(), QPoint(0, 0)), box.size()))


class TestManyInstruments(InstrumentWindowTestCase):
    """一百多種樂器"""

    PIECES = {f"第 {number} 首": tuple(known.name for known in KNOWN_INSTRUMENTS[start::3]) for number, start in enumerate(range(3), start=1)}

    def opened(self):
        """打開設定頁，等每一種都擺好"""
        window = super().opened()
        self.wait_until(lambda: len(self.fields(window)) == len(KNOWN_INSTRUMENTS) + self.shared, "還沒擺完")
        return window

    @property
    def shared(self) -> int:
        """兩種樂團各列一次的"""
        listed = [entry.id for group in self.core.view.instruments for entry in group.entries]
        return len(listed) - len(set(listed))

    def fields(self, window) -> list:
        """每一列的全名"""
        return [name for name in self.listed(window) if not name.startswith("[")]

    def test_finding_one(self):
        window = self.opened()
        find = self.box(window, "找樂器")
        for words, found in (("笙", ["笙", "高音笙", "中音笙", "低音笙"]), ("B.SH", ["低音笙"]), ("cell", ["大提琴"]), ("沒有的", [])):
            with self.subTest(words=words):
                find.setFocus()
                find.selectAll()
                self.type_words(find, words)
                QTest.qWait(1)
                self.assertEqual(sorted(set(self.fields(window))), sorted(found))
                self.assertEqual("找不到這種樂器" in self.words_on(window), not found)
                if not found:
                    shown = [each.text() for each in self.card(window).findChildren(QLabel) if each.isVisible()]
                    self.assertEqual(shown, ["樂器", "找不到這種樂器"], "段名與欄名也不留")
        find.setFocus()
        find.selectAll()
        QTest.keyClick(find, Qt.Key_Delete)
        self.wait_until(lambda: len(self.fields(window)) == len(KNOWN_INSTRUMENTS) + self.shared, "沒有全部回來")

    def test_the_one_being_changed_stays_until_something_else_is_looked_for(self):
        """正在找的時候改了名稱，跟找的字對不上了：那一列還在，換了找的字才照新的找"""
        window = self.opened()
        self.look_for(window, "erhu")
        box = self.type_in(window, "二胡的英文", "Nanhu")
        self.assertEqual((self.fields(window), QApplication.focusWidget() is box), (["二胡"], True))
        self.assertNotIn("找不到這種樂器", self.words_on(window))
        self.core.set_instrument_section(self.core.view.book.instrument_of("梆笛"), OrchestraType.CHINESE, "低音")
        QTest.qWait(1)
        self.assertEqual(self.fields(window), ["二胡"])
        for words, found in (("笙", ["笙", "高音笙", "中音笙", "低音笙"]), ("nanhu", ["二胡"]), ("erhu", [])):
            with self.subTest(words=words):
                self.look_for(window, words)
                self.assertEqual(sorted(set(self.fields(window))), sorted(found))

    def test_changed_elsewhere_while_it_is_looked_for(self):
        """正在找的那一種，打到一半時別處改了它的英文：還在，字也在，不說它不見了"""
        window = self.opened()
        self.look_for(window, "erhu")
        box = self.type_in(window, "二胡在譜上也會寫成", "奚", key=None)
        self.core.set_instrument(self.core.view.book.instrument_of("二胡"), InstrumentField.ENGLISH, "Nanhu")
        QTest.qWait(1)
        self.assertEqual((box.isVisible(), box.text(), box.hasFocus(), self.told(window)), (True, "奚", True, ""))

    def test_what_is_not_stored_yet_stays_while_looking_for_another(self):
        """寫不進這台電腦的字，再找別的時那一列還留著；存好了，下次找別的才收起來"""
        window = self.opened()
        with patch.object(self.core._store, "save", side_effect=OSError("disk full")):
            box = self.type_in(window, "二胡的英文", "Er-hu", key=None)
            self.look_for(window, "低音笙")
        self.assertEqual((sorted(self.fields(window)), box.isVisible(), box.text()), (["二胡", "低音笙"], True, "Er-hu"))
        self.look_for(window, "沒有的")
        self.assertEqual(self.fields(window), ["二胡"])
        self.assertIn("找不到這種樂器", self.words_on(window))
        box.setFocus()
        QTest.keyClick(box, Qt.Key_Return)
        self.assertEqual(self.core.view.book.entry_of("二胡").english, "Er-hu")
        self.look_for(window, "低音笙")
        self.assertEqual(self.fields(window), ["低音笙"])

    def look_for(self, window, words: str):
        """在「找樂器」打字"""
        find = self.box(window, "找樂器")
        find.setFocus()
        find.selectAll()
        self.type_words(find, words)
        QTest.qWait(1)

    def test_down_goes_to_the_first_one_found(self):
        window = self.opened()
        self.activate(window)
        find = self.box(window, "找樂器")
        find.setFocus()
        self.type_words(find, "二胡")
        QTest.keyClick(find, Qt.Key_Down)
        self.assertEqual(QApplication.focusWidget().accessibleName(), "二胡的全名")

    def test_undoing_one_that_is_not_found_now(self):
        """正在找別的時復原：看得到復原的那一種"""
        window = self.opened()
        self.pick(window, "二胡的聲部組", "低音")
        self.type_words(self.box(window, "找樂器"), "笙")
        QTest.qWait(1)
        window.undo()
        QTest.qWait(20)
        self.assertEqual(self.box(window, "找樂器").text(), "")
        self.assertIn("二胡", self.fields(window))

    def test_the_first_ones_are_there_at_once(self):
        """打開設定不等全部擺好：先有看得到的"""
        window = InstrumentWindowTestCase.opened(self)
        self.assertTrue(20 <= len(self.fields(window)) < len(KNOWN_INSTRUMENTS))


class TestLanguage(InstrumentWindowTestCase):
    """聲部名稱寫中文或英文"""

    def test_the_library_changes_and_the_interface_does_not(self):
        window = self.opened()
        self.choose(window, "聲部名稱寫", LOCALE_EN)
        self.assertIn("聲部名稱改成英文了", self.told(window))
        self.assertIn("例：01-望春風-Bangdi.pdf", self.words_on(window))
        self.assertIn("設定", self.words_on(window))
        window.go(Place.CATALOG)
        self.click_words(window, "曲目", "月夜")
        self.assertIn("Xindi I, II", [row[1] for row in self.rows_of(window, "樂器表") if len(row) > 1])
        window.go(Place.SETTINGS)
        self.choose(window, "聲部名稱寫", LOCALE_ZH_TW)
        self.assertEqual(self.names("月夜"), ["新笛 I、II", "二胡", "低音提琴"])
        self.choose(window, "介面語言", LOCALE_EN)
        self.assertEqual(self.names("月夜"), ["新笛 I、II", "二胡", "低音提琴"])

    def test_how_many_files_are_renamed_is_said_before(self):
        """換語言之前就看得到 Drive 上有幾份譜會改名；沒有英文名稱的不算"""
        window = self.opened()

        def on_drive(edits):
            """望春風的每一份都在 Drive 上"""
            for number in range(2, 11):
                edits.set(SHEET_PARTS, number, "drive_file_id", f"f{number}")
        self.core._change(on_drive)
        QTest.qWait(1)
        self.assertIn("換了之後，Google 雲端硬碟上的 8 份譜會一起改名", self.words_on(window))
        self.type_in_naming(window, "{序號}-{曲名}")
        self.assertFalse([words for words in self.words_on(window) if "換了之後" in words])

    def test_files_are_counted_only_while_the_settings_are_open(self):
        """數會改名的要把整個譜庫的檔名取一遍：在別頁改東西時不數"""
        window = self.opened()
        window.go(Place.CATALOG)
        with patch.object(CatalogView, "files_in_another_language", new_callable=PropertyMock, return_value=3) as counted:
            self.core.set_instrument(self.core.view.book.instrument_of("二胡"), InstrumentField.ENGLISH, "Er-hu")
            QTest.qWait(1)
            self.assertFalse(counted.called)
            window.go(Place.SETTINGS)
            self.assertIn("換了之後，Google 雲端硬碟上的 3 份譜會一起改名", self.words_on(window))

    def type_in_naming(self, window, words: str):
        """改檔名格式"""
        field = next(each for each in window.findChildren(Field) if each.accessibleName() == "檔名")
        field.setFocus()
        field.selectAll()
        self.type_words(field, words)
        QTest.keyClick(field, Qt.Key_Return)
        QTest.qWait(1)

    def test_undoing_it_shows_the_language_from_before(self):
        window = self.opened()
        self.choose(window, "聲部名稱寫", LOCALE_EN)
        self.click(window.findChild(Toast), "復原")
        QTest.qWait(1)
        self.assertIn("例：01-望春風-梆笛.pdf", self.words_on(window))


class TestChangedMeanwhile(InstrumentWindowTestCase):
    """背後同時換了內容"""

    def test_what_is_being_typed_stays(self):
        window = self.opened()
        box = self.type_in(window, "二胡的英文", "Er-h", key=None)
        self.core.set_instrument(self.core.view.book.instrument_of("梆笛"), InstrumentField.ENGLISH, "Bang-di")
        self.core.set_instrument_section(self.core.view.book.instrument_of("二胡"), OrchestraType.CHINESE, "低音")
        QTest.qWait(1)
        self.assertEqual((box.text(), QApplication.focusWidget() is box, self.box(window, "梆笛的英文").text()), ("Er-h", True, "Bang-di"))
        QTest.keyClicks(box, "u")
        QTest.keyClick(box, Qt.Key_Return)
        QTest.qWait(1)
        self.assertEqual((self.box(window, "二胡的英文").text(), self.core.view.book.entry_of("二胡").english), ("Er-hu", "Er-hu"))

    def test_what_is_being_typed_stays_in_sight(self):
        """打到一半，別處多了十幾種排在上面的樂器：那一欄還在畫面上原本的地方，接著打"""
        window = self.opened()
        window.resize(1000, 600)
        box = self.type_in(window, "大提琴的英文", "Violon", key=None)
        QTest.qWait(20)
        area = window.findChild(SettingsPage).findChild(QScrollArea)
        area.ensureWidgetVisible(box)
        QTest.qWait(1)
        place = box.mapTo(area.viewport(), QPoint(0, 0)).y()
        names = ("曲笛", "高音笙", "中音笙", "低音笙", "中音嗩吶", "次中音嗩吶", "低音嗩吶", "柳琴", "琵琶", "中阮", "大阮", "古箏", "高胡", "中胡")
        self.core.import_piece(PieceImport("一大團", "", "", tuple(VoiceImport(name, "") for name in names)))
        self.wait_until(lambda: set(names) <= set(self.listed(window)), "還沒擺完")
        QTest.qWait(20)
        self.assertEqual((box.mapTo(area.viewport(), QPoint(0, 0)).y(), box.text(), box.hasFocus()), (place, "Violon", True))
        other = QWidget()  # 換到別的程式看一下，回來還在原地
        other.show()
        self.activate(other)
        self.assertFalse(box.hasFocus())
        self.core.remove_piece(next(entry.id for entry in self.core.view.pieces if entry.title == "一大團"))
        self.wait_until(lambda: "曲笛" not in self.listed(window), "還沒收掉")
        QTest.qWait(20)
        self.assertEqual((box.mapTo(area.viewport(), QPoint(0, 0)).y(), box.text()), (place, "Violon"))
        other.close()

    def test_other_fields_keep_what_is_being_typed(self):
        """別頁的欄位打到一半，別處換了樂器的聲部組、全名與語言：字與焦點都留著"""
        window = self.opened()
        self.activate(window)
        window.go(Place.CATALOG)
        self.click_words(window, "曲目", "望春風")
        number = itertools.count()

        def still_there(name: str, field: Field):
            """打到一半，背後換了，再接著打"""
            with self.subTest(name=name):
                field.setFocus()
                field.selectAll()
                self.type_words(field, "打到")
                sections, turn = ("低音", "拉弦"), next(number)
                erhu = self.core.view.book.instrument_of("二胡")
                self.core.set_instrument_section(erhu, OrchestraType.CHINESE, sections[turn % 2])
                self.core.set_instrument(erhu, InstrumentField.NAME, f"南胡{'甲乙丙丁戊'[turn]}")
                self.core.set_voice_language((LOCALE_EN, LOCALE_ZH_TW)[turn % 2])
                QTest.qWait(1)
                self.assertIs(QApplication.focusWidget(), field)
                self.type_words(field, "一半")
                self.assertEqual(field.text(), "打到一半")
                QTest.keyClick(field, Qt.Key_Escape)
                QTest.qWait(1)

        def named(name: str) -> Field:
            """看得到的、叫這個名稱的欄位"""
            return next(each for each in window.findChildren(Field) if each.accessibleName() == name and each.isVisible())
        still_there("新增聲部", named("新增聲部"))
        self.click_words(window, "樂器表", "口白", "口白")
        QTest.keyClick(self.drawn_list(window, "樂器表"), Qt.Key_F2)
        still_there("樂器表的一列", named("聲部名稱"))
        self.click(window, "曲目資訊")
        still_there("曲目資訊", named("備註"))
        window.go(Place.SETTINGS)
        still_there("檔名格式", named("檔名"))

    def test_choosing_goes_to_the_one_that_was_opened(self):
        """選單開著時別台把上面的樂器拿掉、換了組，選了還是那一種"""
        window = self.opened()
        box = self.box(window, "二胡的聲部組")
        box.showPopup()
        QTest.qWait(1)
        self.core.set_instrument_section(self.core.view.book.instrument_of("梆笛"), OrchestraType.CHINESE, "低音")
        self.core.set_instrument(self.core.view.book.instrument_of("二胡"), InstrumentField.NAME, "南胡")
        QTest.qWait(1)
        box.view().setCurrentIndex(box.model().index(box.findText("打擊"), 0))
        QTest.keyClick(box.view(), Qt.Key_Return)
        QTest.qWait(1)
        self.assertEqual(self.core.view.book.section_of("南胡", OrchestraType.CHINESE), "打擊")
        self.assertIn("「南胡」換到打擊了，2 首曲目一起換", self.told(window))

    def test_one_that_is_gone_is_told(self):
        """打到一半，用到它的那一首被刪掉了：不會無聲不見"""
        window = self.opened()
        self.type_in(window, "口白的英文", "Narrator", key=None)
        self.core.remove_piece(next(entry.id for entry in self.core.view.pieces if entry.title == "望春風"))
        QTest.qWait(1)
        self.assertIn("「口白」已經不在譜庫裡了", self.told(window))
        self.assertNotIn("口白", self.listed(window))


    def test_the_menu_of_one_that_is_gone(self):
        """聲部組的選單開著時別台拿掉那種樂器：說一聲，焦點留在旁邊那一種的聲部組"""
        window = self.opened()
        self.activate(window)
        box = self.box(window, "口白的聲部組")
        box.setFocus()
        box.showPopup()
        QTest.qWait(1)
        piece = next(entry.id for entry in self.core.view.pieces if entry.title == "望春風")
        voice = next(voice for voice in self.core.view.piece(piece).voices if voice.name == "口白")
        self.core.remove_voice(voice.part_id)
        QTest.qWait(1)
        self.assertIn("「口白」已經不在譜庫裡了", self.told(window))
        self.assertEqual(QApplication.focusWidget().accessibleName(), "長笛的聲部組")

    def test_typing_in_one_that_is_gone_does_not_go_on_in_another(self):
        window = self.opened()
        self.activate(window)
        self.type_in(window, "口白的英文", "Narr", key=None)
        self.core.remove_piece(next(entry.id for entry in self.core.view.pieces if entry.title == "望春風"))
        QTest.qWait(1)
        self.assertNotIsInstance(QApplication.focusWidget(), (Field, Choice))
        QTest.keyClick(QApplication.focusWidget(), Qt.Key_Tab)
        self.assertIn("的全名", QApplication.focusWidget().accessibleName())

    def test_two_rows_in_the_old_table(self):
        """舊的聲部組對照同一種樂器寫了兩列、寫得不同：說哪一列沒有照；選過聲部組就不再說"""
        window = self.opened()

        def plan(edits):
            """舊視窗寫的"""
            for instrument, section in (("Erhu", "彈撥"), ("二胡", "低音")):
                edits.add(SHEET_SECTIONS, {"orchestra_type": "chinese", "instrument": instrument, "section": section})
        self.core._change(plan)
        QTest.qWait(1)
        words = "舊的聲部組對照裡，「Erhu」寫的是彈撥，沒有照它"
        self.assertIn(words, self.words_on(window))
        self.pick(window, "二胡的聲部組", "拉弦")
        self.assertNotIn(words, self.words_on(window))


class TestLayout(InstrumentWindowTestCase):
    """對齊、放得下、鍵盤走得到"""

    def click_field(self, window, name: str):
        """焦點放到這張卡片以外的欄位"""
        self.activate(window)
        next(each for each in window.findChildren(Field) if each.accessibleName() == name and each.isVisible()).setFocus()

    def test_every_width_in_both_languages(self):
        window = self.opened()
        for locale in (LOCALE_ZH_TW, LOCALE_EN):
            with self.subTest(locale=locale):
                self.choose(window, t("settings.language"), locale)
                QTest.qWait(1)
                self.assertEqual(layout_problems(window.centralWidget()), [])
                self.assertEqual(out_of_keyboard_reach(window), [])
        set_locale(LOCALE_ZH_TW)

    def test_the_columns_line_up_with_the_card_above(self):
        """第二欄跟上面那張卡片的欄位左緣對齊；「譜上也會寫成」最寬"""
        window = self.opened()
        for locale in (LOCALE_ZH_TW, LOCALE_EN):
            for width in (1000, 1400):
                with self.subTest(locale=locale, width=width):
                    self.choose(window, t("settings.language"), locale)
                    window.resize(width, 800)
                    QTest.qWait(20)
                    name, english, aliases, section = (
                        self.box(window, t(f"instruments.field.{field}", instrument="二胡"))
                        for field in ("name", "english", "aliases", "section")
                    )
                    above = next(each for each in window.findChildren(Field) if each.accessibleName() == t("settings.naming.file"))
                    self.assertEqual(self.left(english), self.left(above))
                    self.assertEqual(self.left(english) - self.left(name) - name.width(), look.ROW_GAP)
                    self.assertGreater(aliases.width(), english.width() * 1.3)
                    self.assertGreater(aliases.width(), section.width())
        set_locale(LOCALE_ZH_TW)

    @staticmethod
    def left(widget) -> int:
        """左緣在畫面的哪裡"""
        return widget.mapTo(widget.window(), QPoint(0, 0)).x()

    def test_words_that_do_not_fit_end_in_an_ellipsis(self):
        """沒有在打字時，放不下的截短、接刪節號；打字時寫全部"""
        window = self.opened()
        self.activate(window)
        ways = "奚琴、胡琴、南胡、" + "、".join(f"很長的寫法{name}" for name in "甲乙丙丁戊己庚辛")
        box = self.type_in(window, "二胡在譜上也會寫成", ways)
        drawn = []

        class Painter(QStylePainter):
            """記下畫了什麼字"""

            def drawItemText(self, room, align, palette, enabled, words, role):
                """同 QStylePainter"""
                drawn.append(words)
                super().drawItemText(room, align, palette, enabled, words, role)
        with patch("ui.app.parts.QStylePainter", Painter):
            box.grab()
            self.assertEqual(drawn, [], "正在這一欄打字")
            self.box(window, "二胡的英文").setFocus()
            box.grab()
        self.assertTrue(drawn and drawn[0].startswith("奚琴、胡琴") and drawn[0].endswith("…"), drawn)

    def test_the_kind_of_orchestra_stands_above_its_sections(self):
        """「國樂團」不能比底下的「吹管」小、淡；只有一種樂團時沒有它，聲部組是最上面的"""
        window = self.opened()
        labels = {each.text(): each for each in self.card(window).findChildren(QLabel) if each.isVisible()}
        above, section = labels["國樂團"], labels["吹管"]
        self.assertGreaterEqual(above.fontInfo().pixelSize(), section.fontInfo().pixelSize())
        self.assertGreater(above.font().weight(), section.font().weight())
        self.assertEqual(above.palette().windowText().color(), section.palette().windowText().color())
        self.core.remove_piece(next(entry.id for entry in self.core.view.pieces if entry.title == "四季"))
        QTest.qWait(1)
        labels = {each.text(): each for each in self.card(window).findChildren(QLabel) if each.isVisible()}
        self.assertNotIn("國樂團", labels)
        self.assertGreater(labels["吹管"].font().weight(), QFont.Normal)

    def test_the_keyboard_goes_on_to_the_card_below(self):
        """「寫法」之後是第一種樂器，最後一種樂器之後才是「刪掉和換掉的」；中途重新排過也一樣"""
        window = self.opened()
        self.core.remove_piece(next(entry.id for entry in self.core.view.pieces if entry.title == "四季"))
        self.pick(window, "二胡的聲部組", "吹管")
        self.click_field(window, "檔名")
        names = []
        for _press in range(80):
            QTest.keyClick(QApplication.focusWidget(), Qt.Key_Tab)
            focused = QApplication.focusWidget()
            names.append((focused.accessibleName() or getattr(focused, "text", str)(), self.card(window).isAncestorOf(focused)))
            if any(is_here for _name, is_here in names) and not names[-1][1]:
                break
        first = next(place for place, (_name, is_here) in enumerate(names) if is_here)
        self.assertEqual([name for name, _is_here in names[:first]], ["序號", "曲名", "樂章", "聲部", "作曲家"])
        self.assertEqual((names[first][0], names[-2][0], names[-1][0]), ("梆笛的全名", "口白的聲部組", t("thrown.title", days=KEPT_DAYS)))

    def test_the_keyboard_goes_across_then_down(self):
        window = self.opened()
        self.click_field(window, "檔名")
        for _press in range(20):
            QTest.keyClick(QApplication.focusWidget(), Qt.Key_Tab)
            if "樂器" not in (name := QApplication.focusWidget().accessibleName()) and "的全名" in name:
                break
        self.assertEqual(name, "梆笛的全名")  # 接在「寫法」後面
        self.pick(window, "二胡的聲部組", "吹管")  # 重新排過
        box, order = self.box(window, "加鍵高音嗩吶的全名"), []
        box.setFocus()
        for _press in range(5):
            order.append(QApplication.focusWidget().accessibleName())
            QTest.keyClick(QApplication.focusWidget(), Qt.Key_Tab)
        self.assertEqual(order, ["加鍵高音嗩吶的全名", "加鍵高音嗩吶的英文", "加鍵高音嗩吶在譜上也會寫成", "加鍵高音嗩吶的聲部組", "二胡的全名"])


if __name__ == "__main__":
    unittest.main()
