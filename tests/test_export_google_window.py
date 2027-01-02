# -*- coding: utf-8 -*-
"""
主視窗：匯出還沒抄到這台電腦的譜，要先向 Google 要；看得到寫到第幾份，斷線、停下來都說得清楚
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PySide6.QtTest import QTest
from PySide6.QtWidgets import QAbstractButton

from core.catalog_constants import SHEET_LOANS
from core.catalog_errors import CatalogErrorKind
from core.catalog_models import FoundCatalog
from core.constants import LOCALE_ZH_TW
from core.piece_info import InfoField
from services.catalog_core import CatalogCore
from services.file_service import FileService
from tests.failing_writes import FailingWrites
from tests.test_export_window import ROWS, ExportWindowCase
from tests.test_google_window import GoogleWindowTestCase
from ui.app.parts import Field
from ui.app.window import Place


class ExportFromGoogle(GoogleWindowTestCase, ExportWindowCase):
    """接著 Google 的譜庫，「望春風」只有總譜在這台電腦上，正在匯出它的每一份"""

    def setUp(self):
        super().setUp()
        self.window = self.signed_in_window()
        self.core, self.page = self.catalogs.core, self.window._export
        self.picker.export_to = self.target
        piece = self.core.view.piece(next(entry.id for entry in self.core.view.pieces if entry.title == "望春風"))
        for voice in piece.voices:
            os.remove(self.core.score_path(voice.md5))
        self.names = ["00-望春風-總譜.pdf", *(f"{voice.number:02}-望春風-{voice.name}.pdf" for voice in piece.voices)]
        self.window._export_piece(piece.id, "", piece.score.part_id)
        self.click_words(self.window, ROWS, "全部")
        self.click(self.window, f"選資料夾，匯出 {len(self.names)} 份")

    def button_words(self) -> str:
        """右上強調的那一顆寫什麼"""
        self.app.processEvents()
        return self.accept().text()

    def wait_for_google(self):
        """在這台電腦上的寫好了，開始等 Google"""
        self.wait_for(lambda: self.there() == self.names[:1] and self.jobs.busy, "開始等 Google")

    def test_waits_for_each_one_and_counts(self):
        self.wait_for_google()
        total = len(self.names)
        self.wait_for(lambda: self.button_words() == f"匯出中 1／{total}", "寫好一份")
        self.jobs.step()
        self.wait_for(lambda: self.button_words() == f"匯出中 2／{total}", "寫好兩份")
        self.jobs.finish()
        self.finish()
        self.assertEqual((self.there(), self.said()), (self.names, f"匯出了 {total} 份"))

    def test_the_network_goes_away(self):
        self.wait_for_google()
        self.google.fail_next(CatalogErrorKind.OFFLINE, times=50)
        self.jobs.step()
        self.finish()
        left = len(self.names) - 1
        self.assertIn(f"「望春風」匯出了 1 份，{left} 份沒有：連不上 Google，譜還沒抄到這台電腦", self.warned())
        self.assertEqual(self.rows()[1], ["－", self.names[0], "已匯出"])
        self.assertEqual(self.rows()[2], ["＋", self.names[1], "連不上 Google，譜還沒抄到這台電腦", "沒有匯出"])
        self.google.stop_failing()
        self.jobs.advance(60)
        self.app.processEvents()
        self.click(self.window, f"匯出 {left} 份")
        self.wait_for(lambda: self.jobs.finish() or not self.page.is_busy, "匯出剩下的")
        self.finish()
        self.assertEqual(self.there(), self.names)

    def test_stopping_does_not_wait_for_google(self):
        self.wait_for_google()
        self.window.go(Place.SETTINGS)
        self.click(self.window._notices, "停下來")
        self.finish()
        self.assertEqual((self.there(), self.said()), (self.names[:1], "停下來了，匯出了 1 份"))


class TestOwedWhileChangingTheCatalog(GoogleWindowTestCase, ExportWindowCase):
    """借給誰沒有記成，這時換譜庫：記在原本的那一個，不然就不換；絕不會用舊的內容蓋掉重新打開的那一個"""

    def setUp(self):
        super().setUp()
        self.files = FailingWrites()
        self.window = self.signed_in_window()
        self.core, self.page = self.catalogs.core, self.window._export
        self.home = FoundCatalog(*self.released[:2], "華夏國樂社譜庫")
        self.another = FoundCatalog("other-sheet", "other-root", "另一個")
        self.picker.export_to = self.target
        self.breeze = self.core.view.piece(next(entry.id for entry in self.core.view.pieces if entry.title == "望春風"))
        self.window._export_piece(self.breeze.id, "", self.breeze.score.part_id)
        field = next(field for field in self.page.findChildren(Field) if field.accessibleName() == "借給")
        field.setFocus()
        self.type_words(field, "甲團")
        QTest.qWait(1)
        self.files.block(os.path.join(os.path.dirname(self.catalog), self.home.spreadsheet_id, "catalog.json"))
        self.accept().click()
        self.finish()
        self.assertTrue(self.is_warned())

    def is_warned(self) -> bool:
        """上方說著沒有記下"""
        return any(words.startswith("沒有記下借給甲團：") for words in self.warned())

    def borrowers(self) -> list:
        """現在打開的譜庫記著借給誰"""
        return [row["borrower"] for row in self.catalogs.core.view.rows[SHEET_LOANS].values()]

    def change_to(self, found: FoundCatalog):
        """換成另一個譜庫"""
        self.window._use_library(found, False)
        self.finish_jobs()

    def test_it_is_recorded_before_changing_when_it_can_be(self):
        self.files.unblock()
        self.change_to(self.another)
        self.assertEqual((self.catalogs.spreadsheet_id, self.is_warned(), self.borrowers()), ("other-sheet", False, []))
        self.change_to(self.home)
        self.assertEqual(self.borrowers(), ["甲團"])

    def test_the_catalog_stays_until_it_is_recorded(self):
        for button in self.window._notices.findChildren(QAbstractButton):
            if button.isVisible() and button.text() == "先不理":
                button.click()
        QTest.qWait(1)
        self.assertFalse(self.is_warned())
        self.change_to(self.another)
        self.assertEqual((self.catalogs.spreadsheet_id, self.is_warned()), (self.home.spreadsheet_id, True))
        self.assertEqual(self.said(), "還沒記下借給甲團，記好再換譜庫")
        self.files.unblock()
        self.click(self.window._notices, "再記一次")
        self.assertEqual((self.borrowers(), self.is_warned()), (["甲團"], False))
        self.change_to(self.another)
        self.assertEqual(self.catalogs.spreadsheet_id, "other-sheet")

    def test_it_can_be_given_up(self):
        self.change_to(self.another)
        self.click(self.window._notices, "不記了")
        self.assertFalse(self.is_warned())
        self.change_to(self.another)
        self.files.unblock()
        self.change_to(self.home)
        self.assertEqual(self.borrowers(), [])

    def test_what_changed_after_opening_it_again_survives_closing(self):
        self.files.unblock()
        self.change_to(self.another)
        self.change_to(self.home)
        core = self.catalogs.core
        core.set_info(self.breeze.id, "", self.breeze.edition_id, InfoField.TITLE, "望春風改過的")
        core.create_piece("換回來之後新增的")
        self.window.close()
        kept = CatalogCore(os.path.join(os.path.dirname(self.catalog), self.home.spreadsheet_id), FileService(), LOCALE_ZH_TW)
        titles = [entry.title for entry in kept.view.pieces]
        self.assertTrue({"望春風改過的", "換回來之後新增的"} <= set(titles), titles)


if __name__ == "__main__":
    unittest.main()
