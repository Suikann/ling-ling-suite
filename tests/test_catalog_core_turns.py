# -*- coding: utf-8 -*-
"""
譜庫核心在背後做事時，人換了譜庫、重新登入、登出，或兩份譜同時抄好：以指定的先後交錯，舊的不能蓋掉新的

請求一次一個，所以「正在等 Google 回答時」就是假 Google 收到那一次請求的時候（FakeGoogle.before_request）。真的要兩個執行緒
同時做的，以替身停在要緊的那一步，讓另一個執行緒做完，或等到它確實卡住。
"""
import os
import sys
import threading
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from core.catalog_errors import CatalogErrorKind
from core.catalog_scores import wanted_scores
from core.catalog_status import StatusKind
from services.google_link import Turn
from services.jobs import Lane
from tests.catalog_core_case import GoogleCoreTestCase

# 等另一個執行緒最多幾秒；它卡在鎖上時會等滿
_WAIT = 0.5


class TurnsTestCase(GoogleCoreTestCase):
    """接著假 Google 的譜庫，與別人改了 Drive 上的檔"""

    def change_every_file(self) -> int:
        """別人把 Drive 上每一份譜都換了內容，交出有幾份"""
        files = [file for file in self.google.drive.everything() if file.name.endswith(".pdf")]
        for file in files:
            self.google.drive.set_content(file.id, b"%PDF-1.4 changed " + file.id.encode())
        return len(files)


class TestSwitchingWhileReading(TurnsTestCase):
    """讀到一半換成別的譜庫，馬上又換回來：同一個資料夾由另一個譜庫核心打開"""

    def reading_requests(self) -> int:
        """讀一次譜庫目錄有幾個請求"""
        core = self.computer("數請求的")
        core.start()
        self.jobs.step()
        core.stop()
        self.jobs.finish()
        return self.google.requests

    def test_what_was_imported_after_switching_back_is_still_there(self):
        for number in range(1, self.reading_requests() + 1):
            with self.subTest(number=number):
                self.setUp()
                scores = self.folder("望鄉", "01-望鄉-二胡.pdf")
                left = self.computer()
                left.start()
                back = []

                def switch_away_and_back():
                    """離開這個譜庫又回來，匯入一首"""
                    left.stop()
                    back.append(self.computer())
                    self.import_into(back[0], scores)
                self.google.before_request(self.google.requests + number, switch_away_and_back)
                self.jobs.finish()
                self.assertIn("望鄉", [entry.title for entry in self.computer().view.pieces])

    def test_a_replaced_file_that_arrives_late_does_not_bring_back_the_old_content(self):
        left = self.computer()
        left.start()
        self.jobs.step()
        self.change_every_file()
        scores = self.folder("望鄉", "01-望鄉-二胡.pdf")

        def switch_away_and_back():
            """離開這個譜庫又回來，匯入一首"""
            left.stop()
            self.import_into(self.computer(), scores)
        self.google.before_request(self.google.requests + 2, switch_away_and_back)
        self.jobs.finish()
        self.assertIn("望鄉", [entry.title for entry in self.computer().view.pieces])

    def test_nothing_that_was_waiting_reaches_google_after_stopping(self):
        core = self.computer()
        core.start()
        core.stop()
        self.jobs.finish()
        self.assertEqual(self.google.requests, 0)
        core.start()
        self.jobs.step()
        requests = self.google.requests
        core.stop()
        self.jobs.advance(120)
        self.assertEqual(self.google.requests, requests)


class TestSigningInAgain(TurnsTestCase):
    """重新登入之後，拿著舊憑證的那幾件才失敗"""

    def test_a_failure_of_the_old_sign_in_does_not_say_expired(self):
        core = self.computer("數請求的")
        core.start()
        self.jobs.finish()
        for number in range(1, self.google.requests + 1):
            with self.subTest(number=number):
                self.setUp()
                core = self.computer()
                core.start()
                self.google.before_request(number, core.start)
                self.google.fail_at(number, CatalogErrorKind.SIGN_IN)
                self.jobs.finish()
                self.assertEqual((core.status.kind, core.status.remaining), (StatusKind.COMPLETE, 0))


class TestTwoAtOnce(TurnsTestCase):
    """兩個執行緒同時做"""

    def test_a_download_whose_turn_ends_just_as_it_begins_leaves_the_new_turn_alone(self):
        """看過這一輪還算數、還沒動手時，人重新登入了：它不能把新的一輪排了幾份算錯"""
        core = self.computer()
        core.start()
        self.jobs.step()
        still, begun = Turn.is_current.fget, []

        def signs_in_right_after(turn: Turn) -> bool:
            """看的時候還算數，看完就不算了"""
            current = still(turn)
            if not begun:
                begun.append(True)
                core.start()
            return current
        with mock.patch.object(Turn, "is_current", property(signs_in_right_after)):  # 這一刻只有從裡面才排得出來
            self.jobs.step()
        while self.jobs.step() is not Lane.CATALOG:
            pass
        waiting = 0
        while self.jobs.busy:
            waiting = max(waiting, self.jobs.queued)
            self.jobs.step()
        self.assertLessEqual(waiting, Lane.SCORES.width)
        self.assertEqual((core.status.kind, core.status.remaining), (StatusKind.COMPLETE, 0))
        self.assertEqual(len(self.google.drive.downloaded), len(set(self.google.drive.downloaded)))

    def test_two_files_that_changed_are_each_fetched_once_more(self):
        core = self.computer()
        core.start()
        self.jobs.step()
        files = self.change_every_file()
        others = []

        def let_the_other_finish(state, before=()):
            """第一份換好內容、還沒算好要抄哪些時，另一個執行緒把第二份從頭做到尾，或做到卡住"""
            if not others:
                others.append(threading.Thread(target=self.jobs.step, daemon=True))
                others[0].start()
                others[0].join(_WAIT)
            return wanted_scores(state, before)
        with mock.patch("services.catalog_core.wanted_scores", let_the_other_finish):
            self.jobs.step()
            others[0].join()
        self.jobs.finish()
        self.assertEqual((core.status.kind, core.status.remaining), (StatusKind.COMPLETE, 0))
        self.assertEqual(len(self.google.drive.downloaded), files)


if __name__ == "__main__":
    unittest.main()
