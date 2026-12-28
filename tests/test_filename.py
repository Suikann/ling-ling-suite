# -*- coding: utf-8 -*-
"""
檔名清理單元測試
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'src'))

from core.filename import ensure_pdf_extension, portable_name, sanitize_filename


class TestSanitizeFilename(unittest.TestCase):
    """sanitize_filename：非法字元換底線、去頭尾空白、空名回退"""

    def test_replaces_each_illegal_char_with_underscore(self):
        self.assertEqual(
            sanitize_filename('a<b>c:d"e/f\\g|h?i*j'),
            "a_b_c_d_e_f_g_h_i_j",
        )

    def test_strips_surrounding_whitespace(self):
        self.assertEqual(sanitize_filename("  Flute 1  "), "Flute 1")

    def test_empty_name_returns_empty_without_fallback(self):
        self.assertEqual(sanitize_filename("   "), "")

    def test_empty_name_returns_fallback(self):
        self.assertEqual(sanitize_filename("   ", fallback="Part"), "Part")

    def test_name_made_of_illegal_chars_only_keeps_underscores(self):
        self.assertEqual(sanitize_filename("?*", fallback="Part"), "__")


class TestPortableName(unittest.TestCase):
    """portable_name：哪一種系統都收"""

    def test_names_some_systems_refuse(self):
        for name, wanted in (
            ("夏季公演\n臺北場", "夏季公演 臺北場"), ("Op. 3 No. 1.", "Op. 3 No. 1"), ("四季: 春/夏. ", "四季_ 春_夏"), ("CON", "CON_"),
            ("aux.pdf", "aux_.pdf"), ("Lpt1 .pdf", "Lpt1_.pdf"), ("Console", "Console"), ("com10", "com10"), ("...", "_"), ("", "_"),
        ):
            with self.subTest(name=name):
                self.assertEqual(portable_name(name), wanted)


class TestEnsurePdfExtension(unittest.TestCase):
    """ensure_pdf_extension：沒有 .pdf 就補上，已有者不分大小寫保留"""

    def test_appends_pdf(self):
        self.assertEqual(ensure_pdf_extension("Flute"), "Flute.pdf")

    def test_keeps_existing_extension_case_insensitively(self):
        self.assertEqual(ensure_pdf_extension("Flute.PDF"), "Flute.PDF")
        self.assertEqual(ensure_pdf_extension("Flute.pdf"), "Flute.pdf")


if __name__ == '__main__':
    unittest.main()
