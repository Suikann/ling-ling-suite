# -*- coding: utf-8 -*-
"""
這台電腦的代號：抽一次就記著，記不下來也照用
"""
import os
import platform
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from services.file_service import FileService
from services.this_computer import this_computer
from tests.failing_writes import FailingWrites


class TestThisComputer(unittest.TestCase):
    """每台電腦一個"""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = os.path.join(folder.name, "LingLingSuite", "device.json")

    def test_it_stays_the_same_and_does_not_tell_whose_computer_it_is(self):
        code = this_computer(self.path, FileService())
        self.assertRegex(code, "^[0-9a-f]{8}$")
        self.assertEqual(this_computer(self.path, FileService()), code)
        self.assertNotIn(platform.node().lower() or "?", code)

    def test_an_unreadable_record_is_replaced(self):
        for content in ("", "[]", '{"device": "王小明的電腦"}', '{"device": 3}'):
            with self.subTest(content=content):
                os.makedirs(os.path.dirname(self.path), exist_ok=True)
                with open(self.path, "w", encoding="utf-8") as f:
                    f.write(content)
                self.assertEqual(this_computer(self.path, FileService()), this_computer(self.path, FileService()))

    def test_when_it_cannot_be_kept_it_is_still_given(self):
        self.assertRegex(this_computer(self.path, FailingWrites(self.path)), "^[0-9a-f]{8}$")


if __name__ == "__main__":
    unittest.main()
