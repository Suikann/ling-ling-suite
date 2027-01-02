# -*- coding: utf-8 -*-
"""
背景工作的生命週期測試（offscreen）

放棄（abandon）之後，背景執行緒不再碰這個物件：父物件（主視窗）先被刪掉，工作之後才結束也不會出錯。
"""
import os
import sys
import threading
import time
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'src'))

import shiboken6
from PySide6.QtCore import QObject
from PySide6.QtWidgets import QApplication

from ui.background_task import BackgroundTask
from ui.catalog_tasks import CatalogTasks


class TestAbandonedTask(unittest.TestCase):
    """關閉程式時等不到工作停下：放棄它、刪掉父物件，工作之後才結束"""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.errors = []
        hook = threading.excepthook
        threading.excepthook = lambda args: self.errors.append(args.exc_value)
        self.addCleanup(setattr, threading, "excepthook", hook)

    def test_work_that_ends_after_its_parent_is_deleted_reports_nothing(self):
        release = threading.Event()
        workers = []

        def work(should_cancel, report):
            """等測試放行才結束的工作"""
            workers.append(threading.current_thread())
            release.wait(5)
            report("late progress")
            return "late result"
        parent = QObject()
        task = BackgroundTask(work, parent)
        task.start()
        task.cancel()
        self.assertFalse(task.wait(0.05))
        task.abandon()
        shiboken6.delete(parent)
        release.set()
        workers[0].join(5)
        QApplication.processEvents()
        self.assertFalse(workers[0].is_alive())
        self.assertEqual(self.errors, [])

    def test_work_that_raises_after_its_parent_is_deleted_reports_nothing(self):
        release = threading.Event()
        workers = []

        def work(should_cancel, report):
            """等測試放行才結束的工作"""
            workers.append(threading.current_thread())
            release.wait(5)
            raise OSError("disk gone")
        parent = QObject()
        task = BackgroundTask(work, parent)
        task.start()
        task.abandon()
        shiboken6.delete(parent)
        release.set()
        workers[0].join(5)
        QApplication.processEvents()
        self.assertEqual(self.errors, [])

    def test_an_object_deleted_without_abandoning_is_not_an_error(self):
        """沒有先放棄就刪掉了：沒有人要聽結果，背景執行緒安靜地結束"""
        for ends in ("做完", "丟例外"):
            with self.subTest(ends=ends):
                release, workers = threading.Event(), []

                def work(_should_cancel, report):
                    """等測試放行才結束的工作"""
                    workers.append(threading.current_thread())
                    release.wait(5)
                    report("晚到的進度")
                    if ends == "丟例外":
                        raise OSError("晚到的錯誤")
                    return "晚到的結果"
                parent = QObject()
                BackgroundTask(work, parent).start()
                while not workers:
                    time.sleep(0.001)
                shiboken6.delete(parent)
                release.set()
                workers[0].join(5)
                self.assertEqual(self.errors, [])


class TestAbandonedCatalogTasks(unittest.TestCase):
    """譜庫的背景工作被放棄時，已經排進事件佇列的結果也不再交給呼叫端"""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_what_was_raised_can_be_told_apart(self):
        error, told = FileNotFoundError("沒有這份"), []

        def work(_should_cancel, _report):
            """丟出例外的工作"""
            raise error
        task = BackgroundTask(work)
        task.failed.connect(lambda message: told.append((message, task.error)))
        task.start()
        self.assertTrue(task.wait(5))
        QApplication.processEvents()
        self.assertEqual(told, [("沒有這份", error)])

    def test_a_result_already_on_its_way_is_dropped_after_abandoning(self):
        parent = QObject()
        self.addCleanup(parent.deleteLater)
        tasks = CatalogTasks(parent)
        finished = threading.Event()
        delivered = []
        raised = []
        hook = sys.excepthook
        sys.excepthook = lambda kind, value, traceback: raised.append(value)
        self.addCleanup(setattr, sys, "excepthook", hook)

        def work():
            """立刻做完"""
            finished.set()
            return "結果"
        tasks.run(work, delivered.append, delivered.append)
        finished.wait(5)
        time.sleep(0.2)
        tasks.abandon_all()
        for _ in range(20):
            QApplication.processEvents()
        self.assertEqual((delivered, raised), ([], []))
        self.assertFalse(tasks.busy)


if __name__ == "__main__":
    unittest.main()
