# -*- coding: utf-8 -*-
"""
「關於」視窗（offscreen）
"""
import os
import sys
import unittest
from unittest.mock import Mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'src'))

from PySide6.QtWidgets import QApplication, QLabel

from core.locale import get_locale, set_locale
from ui.about_dialog import AboutDialog


class TestAboutDialog(unittest.TestCase):
    """關於泠靈"""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_the_source_of_the_stroke_data_is_named(self):
        """全字庫的授權要求：提供機關、年份、名稱與版本、授權條款的連結都要寫"""
        self.addCleanup(set_locale, get_locale())
        for language, agency in (("zh_TW", "數位發展部"), ("en", "Ministry of Digital Affairs")):
            with self.subTest(language=language):
                set_locale(language)
                dialog = AboutDialog("1.0.0", Mock())
                self.addCleanup(dialog.deleteLater)
                words = "\n".join(label.text() for label in dialog.findChildren(QLabel))
                for part in (agency, "2026", "CNS11643", "2026-08-05", "https://data.gov.tw/license"):
                    self.assertIn(part, words)


if __name__ == "__main__":
    unittest.main()
