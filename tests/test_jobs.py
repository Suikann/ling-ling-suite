# -*- coding: utf-8 -*-
"""
真的時鐘與背景工作：依先後做、時間到了才做、關掉就停；測試用的替身在 tests/manual_jobs.py
"""
import os
import sys
import threading
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from services.jobs import BackgroundJobs, Lane

# 等不到就是壞了；平常一下就到
PATIENCE = 20


class TestBackgroundJobs(unittest.TestCase):
    """開執行緒的那一個"""

    def setUp(self):
        self.jobs = BackgroundJobs()
        self.addCleanup(self.jobs.close, PATIENCE)

    def test_one_lane_does_things_one_at_a_time_in_order(self):
        done, finished = [], threading.Event()
        for number in range(20):
            self.jobs.run(Lane.CATALOG, lambda number=number: done.append(number))
        self.jobs.run(Lane.CATALOG, finished.set)
        self.assertTrue(finished.wait(PATIENCE))
        self.assertEqual(done, list(range(20)))

    def test_a_lane_that_is_stuck_does_not_hold_up_another(self):
        release, other = threading.Event(), threading.Event()
        self.addCleanup(release.set)
        self.jobs.run(Lane.CATALOG, lambda: release.wait(PATIENCE))
        self.jobs.run(Lane.SCORES, other.set)
        self.assertTrue(other.wait(PATIENCE))

    def test_scores_go_a_few_at_a_time(self):
        together = threading.Barrier(Lane.SCORES.width + 1)
        for _number in range(Lane.SCORES.width):
            self.jobs.run(Lane.SCORES, lambda: together.wait(PATIENCE))
        together.wait(PATIENCE)

    def test_a_failure_does_not_stop_the_ones_after_it(self):
        finished = threading.Event()
        errors = sys.stderr
        self.addCleanup(setattr, sys, "stderr", errors)
        with open(os.devnull, "w", encoding="utf-8") as sys.stderr:
            self.jobs.run(Lane.CATALOG, lambda: 1 // 0)
            self.jobs.run(Lane.CATALOG, finished.set)
            self.assertTrue(finished.wait(PATIENCE))

    def test_what_is_due_first_is_done_first_and_what_is_called_off_is_not_done(self):
        now, done, finished = [0], [], threading.Event()
        jobs = BackgroundJobs(clock=lambda: now[0])
        self.addCleanup(jobs.close, PATIENCE)
        jobs.later(3, lambda: done.append("late"))
        jobs.later(1, lambda: done.append("early"))
        cancel = jobs.later(2, lambda: done.append("called off"))
        cancel()
        cancel()
        now[0] = 10
        jobs.later(0, finished.set)  # 排在 10，前面那幾件都比它先到時間
        self.assertTrue(finished.wait(PATIENCE))
        self.assertEqual(done, ["early", "late"])

    def test_nothing_is_done_before_its_time(self):
        now, done, finished = [0], [], threading.Event()
        jobs = BackgroundJobs(clock=lambda: now[0])
        self.addCleanup(jobs.close, PATIENCE)
        jobs.later(3, lambda: done.append("later"))
        jobs.later(0, finished.set)
        self.assertTrue(finished.wait(PATIENCE))
        self.assertEqual(done, [])

    def test_closing_wakes_what_is_waiting_and_starts_nothing_new(self):
        started, done = threading.Event(), []
        self.jobs.run(Lane.CATALOG, lambda: (started.set(), self.jobs.sleep(PATIENCE * 10), done.append("woken")))
        self.jobs.run(Lane.CATALOG, lambda: done.append("queued"))
        self.jobs.later(PATIENCE * 10, lambda: done.append("later"))
        self.assertTrue(started.wait(PATIENCE))
        self.assertTrue(self.jobs.close(PATIENCE))
        self.jobs.run(Lane.CATALOG, lambda: done.append("after"))
        self.assertEqual(done, ["woken"])

    def test_closing_gives_up_on_one_that_does_not_stop(self):
        started, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)
        self.jobs.run(Lane.SCORES, lambda: (started.set(), release.wait(PATIENCE)))
        self.assertTrue(started.wait(PATIENCE))
        self.assertFalse(self.jobs.close(0.05))

    def test_the_time_has_a_timezone(self):
        self.assertIsNotNone(self.jobs.now().tzinfo)


if __name__ == "__main__":
    unittest.main()
