# -*- coding: utf-8 -*-
"""
主視窗：匯出還沒抄到這台電腦的譜，要先向 Google 要；看得到寫到第幾份，斷線、停下來都說得清楚
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core.catalog_errors import CatalogErrorKind
from tests.test_export_window import ROWS, ExportWindowCase
from tests.test_google_window import GoogleWindowTestCase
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


if __name__ == "__main__":
    unittest.main()
