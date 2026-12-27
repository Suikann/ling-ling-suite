# -*- coding: utf-8 -*-
"""
設定的「樂器」與聲部名稱寫中文或英文：從主視窗操作（ui/app/instrument_card.py、naming_card.py）
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel

from core.catalog_import import PieceImport, VoiceImport
from core.constants import LOCALE_EN, LOCALE_ZH_TW, OrchestraType
from core.instrument_edits import InstrumentField
from core.locale import set_locale, t
from ui.app.instrument_card import InstrumentCard
from ui.app.messages import Toast
from ui.app.parts import Choice, Field
from ui.app.window import Place
from tests.app_window_case import AppWindowTestCase
from tests.page_layout import layout_problems, out_of_keyboard_reach


class InstrumentWindowTestCase(AppWindowTestCase):
    """國樂與西樂各有的譜庫，打開設定"""

    PIECES = {
        "望春風": ("梆笛", "高音嗩吶 I", "加鍵高音嗩吶", "揚琴", "擊樂", "二胡 I", "二胡 II", "大提琴", "口白"),
        "月夜": ("新笛 I、II", "二胡", "低音提琴"), "四季": ("長笛", "法國號", "定音鼓", "小提琴 I", "大提琴"),
    }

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
            is_title = isinstance(each, QLabel) and each.property("role") == "strong" and each.text() != t("instruments.title")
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
            "[未設定]", "口白", "[木管]", "長笛", "[銅管]", "法國號", "[打擊（西樂團）]", "定音鼓", "[弦樂]", "小提琴", "大提琴",
        ])
        self.assertEqual([self.box(window, f"高音嗩吶{what}").text() for what in ("的英文", "在譜上也會寫成")], [
            "Soprano Suona", "高嗩、s.suona",
        ])

    def test_sections_are_named_in_the_language_of_the_interface(self):
        window = self.opened()
        self.choose(window, "介面語言", LOCALE_EN)
        self.addCleanup(set_locale, LOCALE_ZH_TW)
        QTest.qWait(1)
        words = self.words_on(window)
        self.assertEqual([word for word in words if word in ("吹管", "弦樂", "未設定", "Winds", "Strings", "Percussion (Western)")], [
            word for word in words if word in ("Winds", "Strings", "Percussion (Western)")
        ])
        self.assertIn("Percussion (Western)", words)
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
        for words, told in (("大提琴", "「大提琴」已經是大提琴的寫法"), ("", "要有中文全名"), ("二胡 I", "「二胡 I」不能用")):
            with self.subTest(words=words):
                box = self.type_in(window, "二胡的全名", words)
                self.assertTrue(self.told(window).startswith(told), self.told(window))
                self.assertEqual(box.text(), "二胡")
        self.assertFalse(self.core.can_undo and self.core._state.rows["樂器對照"])

    def test_clearing_the_english_name_goes_back_to_the_built_in_one(self):
        window = self.opened()
        self.type_in(window, "二胡的英文", "Er-hu")
        self.assertEqual(self.type_in(window, "二胡的英文", "").text(), "Erhu")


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
        self.core.set_instrument("梆笛", InstrumentField.ENGLISH, "Bang-di")
        self.core.set_instrument_section("二胡", OrchestraType.CHINESE, "低音")
        QTest.qWait(1)
        self.assertEqual((box.text(), QApplication.focusWidget() is box, self.box(window, "梆笛的英文").text()), ("Er-h", True, "Bang-di"))
        QTest.keyClicks(box, "u")
        QTest.keyClick(box, Qt.Key_Return)
        QTest.qWait(1)
        self.assertEqual((self.box(window, "二胡的英文").text(), self.core.view.book.entry_of("二胡").english), ("Er-hu", "Er-hu"))

    def test_choosing_goes_to_the_one_that_was_opened(self):
        """選單開著時別台把上面的樂器拿掉、換了組，選了還是那一種"""
        window = self.opened()
        box = self.box(window, "二胡的聲部組")
        box.showPopup()
        QTest.qWait(1)
        self.core.set_instrument_section("梆笛", OrchestraType.CHINESE, "低音")
        self.core.set_instrument("二胡", InstrumentField.NAME, "南胡")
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


class TestLayout(InstrumentWindowTestCase):
    """對齊、放得下、鍵盤走得到"""

    def test_every_width_in_both_languages(self):
        window = self.opened()
        for locale in (LOCALE_ZH_TW, LOCALE_EN):
            with self.subTest(locale=locale):
                self.choose(window, t("settings.language"), locale)
                QTest.qWait(1)
                self.assertEqual(layout_problems(window.centralWidget()), [])
                self.assertEqual(out_of_keyboard_reach(window), [])
        set_locale(LOCALE_ZH_TW)

    def test_the_keyboard_goes_across_then_down(self):
        window = self.opened()
        self.pick(window, "二胡的聲部組", "吹管")  # 重新排過
        box, order = self.box(window, "加鍵高音嗩吶的全名"), []
        box.setFocus()
        for _press in range(5):
            order.append(QApplication.focusWidget().accessibleName())
            QTest.keyClick(QApplication.focusWidget(), Qt.Key_Tab)
        self.assertEqual(order, ["加鍵高音嗩吶的全名", "加鍵高音嗩吶的英文", "加鍵高音嗩吶在譜上也會寫成", "加鍵高音嗩吶的聲部組", "二胡的全名"])


if __name__ == "__main__":
    unittest.main()
