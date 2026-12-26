# -*- coding: utf-8 -*-
"""
跟 Google 之間的連線（services/google_link.py）：抄譜與送出共用的規矩，以自己做的一邊直接測
"""
import os
import sys
import threading
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from core.catalog_errors import CatalogError, CatalogErrorKind
from services.google_link import RETRY_SECONDS, GoogleLink, Halt, Remote
from services.jobs import Lane
from tests.manual_jobs import ManualJobs


class Counting:
    """替身的一邊：記下叫了它什麼"""

    def __init__(self):
        """還沒有人叫"""
        self.called = []

    def begin(self):
        """新的一輪"""
        self.called.append("begin")

    def resume(self):
        """可以再試了"""
        self.called.append("resume")

    def go_on(self):
        """看有沒有要做的"""
        self.called.append("go on")


class RunsTheOtherWhenLooked(list):
    """看裡面有沒有東西時，讓另一個執行緒先做完或做到卡住：看與拿之間別人插得進來的話，就一定會插進來"""

    def __init__(self, items, other):
        """
        Args:
            items: 裡面的東西
            other: 另一個執行緒
        """
        super().__init__(items)
        self.other = other

    def __len__(self):
        """看有幾個"""
        count = super().__len__()
        if self.other.ident is None:
            self.other.start()
            self.other.join(0.5)
        return count


class TestLink(unittest.TestCase):
    """開始、停下、再試與接好的服務"""

    def setUp(self):
        self.jobs, self.connected = ManualJobs(), []
        self.link = GoogleLink(Remote(self.connect, self.jobs), lambda: None)
        self.turns = []

    def connect(self):
        """接上一個新的服務"""
        self.connected.append(object())
        return self.connected[-1]

    def turn(self) -> int:
        """現在是哪一輪"""
        self.link.run(Lane.CATALOG, self.turns.append)
        self.jobs.finish()
        return self.turns[-1]

    def test_both_sides_stop_and_go_on_together(self):
        sides = Counting(), Counting()
        for side in sides:
            self.link.join(side)
        self.link.start()
        self.assertTrue(self.link.halts(self.turn(), CatalogError(CatalogErrorKind.OFFLINE)))
        self.assertEqual((self.link.halted, self.link.can_work), (Halt.OFFLINE, False))
        self.jobs.advance(RETRY_SECONDS[0])
        self.assertTrue(self.link.can_work)
        for side in sides:
            self.assertEqual(side.called, ["begin", "go on", "resume", "go on"])

    def test_several_that_fail_together_wait_as_long_as_one(self):
        self.link.start()
        turn = self.turn()
        for _score in range(3):
            self.link.halts(turn, CatalogError(CatalogErrorKind.OFFLINE))
        self.jobs.advance(RETRY_SECONDS[0])
        self.assertTrue(self.link.can_work)
        self.link.halts(turn, CatalogError(CatalogErrorKind.OFFLINE))
        self.jobs.advance(RETRY_SECONDS[0])
        self.assertFalse(self.link.can_work)
        self.jobs.advance(RETRY_SECONDS[1] - RETRY_SECONDS[0])
        self.assertTrue(self.link.can_work)

    def test_only_what_stops_everything_halts(self):
        self.link.start()
        turn = self.turn()
        for kind in CatalogErrorKind:
            with self.subTest(kind=kind):
                halts = kind in (CatalogErrorKind.OFFLINE, CatalogErrorKind.SIGN_IN, CatalogErrorKind.RATE_LIMITED)
                self.assertEqual(self.link.halts(turn, CatalogError(kind)), halts)
        self.link.start()
        self.assertTrue(self.link.halts(self.turn(), OSError("disk full")))
        self.assertIs(self.link.halted, Halt.FULL)

    def test_a_service_is_used_again_but_never_by_two_at_once(self):
        self.link.start()
        turn = self.turn()
        with self.link.service(turn) as first, self.link.service(turn) as second:
            self.assertIsNot(first, second)
        with self.link.service(turn) as again:
            self.assertIn(again, (first, second))
        self.assertEqual(len(self.connected), 2)

    def test_two_that_look_at_the_same_moment_do_not_take_the_same_service(self):
        self.link.start()
        turn = self.turn()
        with self.link.service(turn):
            pass
        taken = []

        def borrow():
            """借一個，不還"""
            taken.append(self.link.service(turn).__enter__())
        other = threading.Thread(target=borrow, daemon=True)
        self.link._idle = RunsTheOtherWhenLooked(self.link._idle, other)  # 兩個都看到只剩一個的那一刻，只有從裡面才排得出來
        borrow()
        other.join()
        self.assertEqual((len(set(map(id, taken))), len(self.connected)), (2, 2))

    def test_a_service_from_before_signing_in_again_is_not_used(self):
        self.link.start()
        old = self.turn()
        with self.link.service(old) as before:
            self.link.start()
        with self.link.service(self.turn()) as after:
            self.assertIsNot(after, before)

    def test_a_turn_that_is_over_changes_nothing(self):
        self.link.start()
        old = self.turn()
        self.link.start()
        self.assertTrue(self.link.halts(old, CatalogError(CatalogErrorKind.SIGN_IN)))
        self.link.retry_later(old)
        self.assertEqual((self.link.halted, self.link.is_current(old), self.link.can_work), (None, False, True))
        self.link.stop()
        self.assertFalse(self.link.can_work)
        self.jobs.advance(120)


if __name__ == "__main__":
    unittest.main()
