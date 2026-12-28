# -*- coding: utf-8 -*-
"""
沒有人接住的例外算測試失敗

Qt 的 slot、事件處理、背景執行緒與 __del__ 裡丟的例外傳不到測試，Python 只印出來。tests/conftest.py 收集它們
（tests/stray_errors.py），這裡以子行程跑一份故意丟例外的測試，釘住每一種都讓丟的那個測試失敗，並說得出是哪裡丟的。
"""
import os
import subprocess
import sys
import tempfile
import unittest
from xml.etree import ElementTree

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
THROWING = '''
import ctypes, os, sys, threading, unittest
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QEvent
from PySide6.QtWidgets import QApplication, QPushButton, QWidget


def go_wrong(*_given):
    """丟例外"""
    raise LookupError("掉了")


class Closing:
    """收走時丟例外"""

    def __del__(self):
        go_wrong()


class Page(QWidget):
    """處理事件時丟例外"""

    def customEvent(self, event):
        go_wrong()


class Shown(QWidget):
    """出現時丟例外"""

    def showEvent(self, event):
        go_wrong()


# PySide6 會多扣它的參照（src/ui/kept_overrides.py），這裡要的是那個例外
ctypes.pythonapi.Py_IncRef(ctypes.py_object(vars(Shown)["showEvent"]))


class TestThrowing(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_slot(self):
        button = QPushButton()
        button.clicked.connect(go_wrong)
        button.click()

    def test_event(self):
        page = Page()
        self.app.postEvent(page, QEvent(QEvent.User))
        for _round in range(2):  # 程式剛開始的第一次不一定送得到
            self.app.processEvents()

    def test_override(self):
        """我們自己呼叫 Qt 時叫到的，接著又叫到另一個元件的：PySide6 不印也不丟出來"""
        window = QWidget()
        pages = Shown(window), Shown(window)
        window.show()

    def test_thread(self):
        thread = threading.Thread(target=go_wrong)
        thread.start()
        thread.join()

    def test_del(self):
        Closing()

    def test_left_in_a_cycle(self):
        left = Closing()
        left.itself = left

    def test_while_cleaning_up(self):
        self.addCleanup(self.test_slot)

    def test_that_fails_by_itself(self):
        self.test_slot()
        self.fail("自己的原因")

    def test_quiet(self):
        """前面的都不算在它頭上"""


class TestLeavingAThread(unittest.TestCase):

    go_on = threading.Event()

    def test_1_leaves_it(self):
        def later():
            self.go_on.wait(30)
            go_wrong()
        type(self).thread = threading.Thread(target=later)
        self.thread.start()

    def test_2_is_running_when_it_throws(self):
        self.go_on.set()
        self.thread.join()

    def test_3_a_thread_that_stops_itself(self):
        thread = threading.Thread(target=sys.exit)
        thread.start()
        thread.join()
'''


class TestStrayErrors(unittest.TestCase):
    """跑一次故意丟例外的那一份，看每一個測試的結果"""

    @classmethod
    def setUpClass(cls):
        with tempfile.TemporaryDirectory() as folder:
            tests, report = os.path.join(folder, "test_throwing.py"), os.path.join(folder, "report.xml")
            with open(tests, "w", encoding="utf-8") as file:
                file.write(THROWING)
            inherited = {name: value for name, value in os.environ.items() if not name.startswith("PYTEST_")}
            ran = subprocess.run(
                [sys.executable, "-m", "pytest", tests, "-p", "tests.conftest", "-p", "no:cacheprovider", f"--rootdir={folder}", f"--junitxml={report}"],
                cwd=ROOT, env={**inherited, "PYTHONIOENCODING": "utf-8"}, capture_output=True, encoding="utf-8", timeout=120,
            )
            if not os.path.exists(report):
                raise AssertionError(ran.stdout + ran.stderr)
            cls.said = {
                case.get("name"): "".join(told.text or "" for told in case if told.tag in ("failure", "error"))
                for case in ElementTree.parse(report).iter("testcase")
            }

    def test_whoever_throws_fails_and_says_where(self):
        for name in ("test_slot", "test_event", "test_override", "test_thread", "test_del", "test_left_in_a_cycle", "test_while_cleaning_up"):
            with self.subTest(name):
                self.assertIn("LookupError: 掉了", self.said[name])
                self.assertIn("in go_wrong", self.said[name])

    def test_a_test_that_fails_by_itself_still_says_why(self):
        self.assertIn("自己的原因", self.said["test_that_fails_by_itself"])

    def test_the_ones_that_threw_nothing_pass(self):
        """別的測試丟的不算在它頭上；執行緒自己停下來的（SystemExit）不算"""
        for name in ("test_quiet", "test_1_leaves_it", "test_3_a_thread_that_stops_itself"):
            self.assertEqual(self.said[name], "", name)

    def test_a_thread_left_behind_says_who_left_it(self):
        self.assertIn("test_throwing.py::TestLeavingAThread::test_1_leaves_it 留下的背景執行緒", self.said["test_2_is_running_when_it_throws"])


if __name__ == "__main__":
    unittest.main()
