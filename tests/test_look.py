# -*- coding: utf-8 -*-
"""
新視窗的外觀測試

兩組顏色的文字都看得清楚；新視窗的程式不寫死色碼，顏色只從 ui/app/look.py 取。
"""
import ast
import dataclasses
import os
import re
import sys
import unittest

SRC_DIR = os.path.join(os.path.dirname(__file__), '..', 'src')
sys.path.insert(0, SRC_DIR)

from ui.app.look import DARK, LIGHT, TEXT_ON, stylesheet

APP_DIR = os.path.join(SRC_DIR, "ui", "app")
LOOK_FILE = "look.py"
READABLE_CONTRAST = 4.5
# 字串裡的色碼：#rrggbb 之類、rgb()、hsl()，以及樣式表裡的顏色名稱
COLOR_IN_STRING = re.compile(
    r"#[0-9a-fA-F]{3,8}\b|\b(?:rgb|hsl|hsv)a?\(|\b(?:color|background)\s*:\s*(?!transparent|none|inherit)[a-z]+"
)
# 程式裡的顏色：QColor 直接給數字或名稱、Qt 的內建顏色
COLOR_IN_CODE = re.compile(
    r"QColor\(\s*[\d\"']|QColor\.from|"
    r"Qt\.(?:GlobalColor\.)?(?:(?:dark|light)?(?:[Rr]ed|[Gg]reen|[Bb]lue|[Cc]yan|[Mm]agenta|[Yy]ellow|[Gg]ray)|black|white)\b"
)



def _luminance(color: str) -> float:
    """WCAG 的相對亮度；color 為 #rrggbb"""
    parts = [int(color[start:start + 2], 16) / 255 for start in (1, 3, 5)]
    red, green, blue = (part / 12.92 if part <= 0.03928 else ((part + 0.055) / 1.055) ** 2.4 for part in parts)
    return 0.2126 * red + 0.7152 * green + 0.0722 * blue


def contrast(first: str, second: str) -> float:
    """WCAG 的對比，1 到 21"""
    dark, light = sorted((_luminance(first), _luminance(second)))
    return (light + 0.05) / (dark + 0.05)


class TestColors(unittest.TestCase):
    """亮暗兩組顏色"""

    def test_contrast_is_measured_like_wcag(self):
        self.assertAlmostEqual(contrast("#000000", "#ffffff"), 21, places=2)
        self.assertAlmostEqual(contrast("#777777", "#ffffff"), 4.48, places=2)

    def test_every_text_is_readable_on_every_ground_it_is_used_on(self):
        for name, colors in (("亮", LIGHT), ("暗", DARK)):
            for text, grounds in TEXT_ON.items():
                for ground in grounds:
                    with self.subTest(colors=name, text=text, ground=ground):
                        self.assertGreaterEqual(
                            contrast(getattr(colors, text), getattr(colors, ground)), READABLE_CONTRAST,
                        )

    def test_every_pair_in_the_stylesheet_is_listed(self):
        """樣式表同時寫了文字與底色的每一條，都在 TEXT_ON 裡，不會漏量"""
        names = {field.name: f"<{field.name}>" for field in dataclasses.fields(LIGHT)}
        sheet = stylesheet(dataclasses.replace(LIGHT, **names))
        found = 0
        for selector, body in re.findall(r"([^{}]+)\{([^{}]*)\}", sheet):
            text = re.search(r"(?<![-\w])color:\s*<(\w+)>", body)
            ground = re.search(r"(?<![-\w])background:\s*<(\w+)>", body)
            if text and ground:
                found += 1
                with self.subTest(selector=selector.strip()):
                    self.assertIn(ground[1], TEXT_ON.get(text[1], ()))
        self.assertGreater(found, 0)


def color_codes(source: str) -> list:
    """一份程式裡寫死的顏色；說明文字（docstring）與註解不算，裡面的議題編號（#155）看起來像色碼

    Args:
        source: 程式碼

    Returns:
        （行號，找到的那段）的清單
    """
    tree = ast.parse(source)
    explained = {
        id(node.body[0].value) for node in ast.walk(tree)
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef)) and ast.get_docstring(node) is not None
    }
    strings = [
        node for node in ast.walk(tree)
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in explained
    ]
    found = [(node.lineno, code) for node in strings for code in COLOR_IN_STRING.findall(node.value)]
    for node in ast.walk(tree):
        if isinstance(node, (ast.Call, ast.Attribute)):
            code = COLOR_IN_CODE.match(ast.get_source_segment(source, node) or "")
            if code:
                found.append((node.lineno, code[0]))
    return found


class TestNoColorCodes(unittest.TestCase):
    """新視窗的程式不寫死色碼"""

    def test_finds_colors_however_they_are_written(self):
        for code in (
            '"#333"', '"#5561e6"', 'f"color: #5561e6; width: {w}px"', '"rgba(1, 2, 3, 0.5)"', "QColor(1, 2, 3)", 'QColor("red")',
            '"color: white"', '"QLabel { background:red; }"', "QColor.fromRgb(1, 2, 3)",
            "Qt.white", "Qt.darkGray", "Qt.GlobalColor.red",
        ):
            with self.subTest(code=code):
                self.assertNotEqual(color_codes(f"x = {code}"), [])

    def test_issue_numbers_in_docstrings_and_comments_are_not_colors(self):
        self.assertEqual(color_codes('"""新視窗（#155）"""\nx = Qt.transparent  # 見 #207'), [])
        self.assertEqual(color_codes('x = f"color: {c.text}; background: transparent"'), [])

    def test_only_the_look_module_has_color_codes(self):
        checked = 0
        for folder, _folders, names in os.walk(APP_DIR):
            for name in names:
                if not name.endswith(".py") or name == LOOK_FILE:
                    continue
                checked += 1
                with open(os.path.join(folder, name), encoding="utf-8") as f, self.subTest(name=name):
                    self.assertEqual(color_codes(f.read()), [])
        self.assertGreater(checked, 0)


if __name__ == "__main__":
    unittest.main()
