# -*- coding: utf-8 -*-
"""
字串字典一致性測試

防止字串鍵名直接出現在畫面上：程式碼引用的鍵都要在字典裡，各語言的鍵集合要相同。
"""
import ast
import os
import re
import sys
import unittest
from unittest import mock

SRC_DIR = os.path.join(os.path.dirname(__file__), '..', 'src')
sys.path.insert(0, SRC_DIR)

from core.locale import get_available_locales, get_keys, get_locale, language_names, set_locale, t, trash_name

REFERENCE_LOCALE = "zh_TW"


def _literal_keys_in_source():
    """掃描 src/ 下所有以字面值呼叫的 t("…") 與 phrase("…")

    Returns:
        （鍵，「相對路徑:行號」）的清單
    """
    found = []
    for root, _dirs, files in os.walk(SRC_DIR):
        for name in files:
            if not name.endswith(".py"):
                continue
            path = os.path.join(root, name)
            with open(path, encoding="utf-8") as f:
                tree = ast.parse(f.read(), filename=path)
            where = os.path.relpath(path, SRC_DIR)
            for node in ast.walk(tree):
                if (
                    isinstance(node, ast.Call)
                    and isinstance(node.func, ast.Name)
                    and node.func.id in ("t", "phrase")
                    and node.args
                    and isinstance(node.args[0], ast.Constant)
                    and isinstance(node.args[0].value, str)
                ):
                    found.append((node.args[0].value, f"{where}:{node.lineno}"))
    return found


class TestStringKeys(unittest.TestCase):
    """字串鍵一致性"""

    def test_scan_finds_literal_calls(self):
        keys = {key for key, _ in _literal_keys_in_source()}
        self.assertIn("menu.file", keys)

    def test_every_literal_key_exists_in_every_locale(self):
        """程式碼以字面值引用的鍵，每種語言的字典都要有

        限制：只認得第一個引數是字串字面值的 t("…") 與 phrase("…")。以 f-string 組出的鍵
        （例如 t(f"workspace.status.{…}")），以及先存進變數再傳入的鍵都掃描不到，
        這類鍵漏加時本測試不會失敗。
        """
        for locale_code in get_available_locales():
            keys = get_keys(locale_code)
            missing = sorted(
                f"{where} {key}" for key, where in _literal_keys_in_source() if key not in keys
            )
            with self.subTest(locale=locale_code):
                self.assertEqual([], missing)

    def test_locales_share_the_same_keys(self):
        reference = get_keys(REFERENCE_LOCALE)
        for locale_code in get_available_locales():
            keys = get_keys(locale_code)
            with self.subTest(locale=locale_code):
                self.assertEqual([], sorted(reference - keys), f"{locale_code} 缺少的鍵")
                self.assertEqual([], sorted(keys - reference), f"{locale_code} 多出的鍵")


class TestOneName(unittest.TestCase):
    """同一件事只有一種叫法"""

    # 新視窗用的字串；舊視窗的（publish、retract 這些）換掉時一起刪
    NEW_WINDOW = ("concerts.", "elsewhere.", "import.", "instruments.", "library.", "old.", "score.", "settings.", "window.")

    def tearDown(self):
        set_locale(REFERENCE_LOCALE)

    def test_a_voice_is_never_called_a_part_in_english(self):
        """聲部是 voice、它的那份譜是 part（GLOSSARY.md）：設定、樂器表、演出都一樣"""
        set_locale(REFERENCE_LOCALE)
        about_voices = [key for key in get_keys(REFERENCE_LOCALE) if key.startswith(self.NEW_WINDOW) and "聲部" in t(key)]
        self.assertIn("settings.naming.voices", about_voices)
        set_locale("en")
        self.assertEqual([t(key) for key in about_voices if re.search(r"\bparts?\b", t(key), re.IGNORECASE)], [])


class TestLanguageNames(unittest.TestCase):
    """可選的介面語言與它們顯示的名稱"""

    def test_lists_traditional_chinese_then_english_by_their_own_names(self):
        self.addCleanup(set_locale, get_locale())
        for locale_code in get_available_locales():
            with self.subTest(locale=locale_code):
                set_locale(locale_code)
                self.assertEqual(language_names(), [("zh_TW", "繁體中文"), ("en", "English")])


class TestTrashName(unittest.TestCase):
    """系統回收處的稱呼：Windows 是資源回收桶，Linux 是垃圾桶"""

    def setUp(self):
        self._locale = get_locale()
        self.addCleanup(set_locale, self._locale)

    def test_windows_calls_it_the_recycle_bin(self):
        set_locale("zh_TW")
        self.assertEqual(trash_name("nt"), "資源回收桶")
        set_locale("en")
        self.assertEqual(trash_name("nt"), "recycle bin")

    def test_linux_calls_it_the_trash(self):
        set_locale("zh_TW")
        self.assertEqual(trash_name("posix"), "垃圾桶")
        set_locale("en")
        self.assertEqual(trash_name("posix"), "trash")

    def test_interface_strings_use_the_name_of_this_platform(self):
        set_locale("zh_TW")
        self.assertEqual(t("file.deleted"), f"已移至{trash_name()}")
        set_locale("en")
        self.assertEqual(t("file.deleted"), f"Moved to the {trash_name()}")

    def test_no_interface_string_shows_a_placeholder_or_the_other_platform_name(self):
        """系統回收處只用這個平台的稱呼；Google Drive 自己的垃圾桶（「Drive 垃圾桶」）在每個平台都叫垃圾桶，不算

        兩個平台在哪一台電腦上都查：只有另一個平台會錯的，也看得到。
        """
        for platform, elsewhere in (("nt", "posix"), ("posix", "nt")):
            for locale_code in get_available_locales():
                set_locale(locale_code)
                here, other = trash_name(platform), trash_name(elsewhere)
                drive_trash = f"drive {trash_name('posix')}".lower()
                with mock.patch("core.locale.trash_name", lambda here=here: here):
                    for key in get_keys(locale_code):
                        with self.subTest(platform=platform, locale=locale_code, key=key):
                            text = t(key).lower()
                            self.assertNotIn("{trash}", text)
                            self.assertNotIn(other.lower(), text.replace(drive_trash, ""))


if __name__ == "__main__":
    unittest.main()
