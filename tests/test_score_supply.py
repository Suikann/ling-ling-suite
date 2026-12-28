# -*- coding: utf-8 -*-
"""
匯出、發譜要讀的譜還沒抄到這台電腦：向 Google 要，斷線、登入過期、人停下來、背後換了都說得清楚（CatalogCore.supplied）
"""
import hashlib
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from core.catalog_errors import CatalogErrorKind
from core.catalog_status import StatusKind
from core.catalog_take_back import OldScore
from core.score_export import piece_export
from services.score_supply import NoScore
from tests.catalog_core_case import CoreTestCase, GoogleCoreTestCase
from tests.failing_writes import FullDisk
from tests.stocked_catalog import Stocked, stock


class SupplyTestCase(GoogleCoreTestCase):
    """接著 Google 的譜庫：目錄讀好了，譜一份都還沒抄下來"""

    def setUp(self):
        super().setUp()
        self.target = os.path.join(self.temporary, "匯出")
        os.makedirs(self.target)
        self.core = self.computer()
        self.core.start()
        self.jobs.step()
        self.piece = next(entry for entry in self.core.view.pieces if entry.title == "望春風")
        self.scores = [score for item in piece_export(self.core.view, self.piece.id).items for score in item.scores]

    def export(self, scores=None, meanwhile=None):
        """匯出；等 Google 的時候背景工作一件一件做

        Args:
            scores: 哪幾份；省略時是「望春風」的每一份
            meanwhile: 每次看人要不要停的時候做什麼，回傳要不要停；省略時做一件背景工作，不停
        """
        def step() -> bool:
            """做一件"""
            if self.jobs.busy:
                self.jobs.step()
            return False
        scores = scores or self.scores
        exporter = self.core.exporter
        return exporter.write(self.target, scores, exporter.look(self.target, scores), meanwhile or step)

    def there(self) -> dict:
        """資料夾裡有什麼：檔名 → 內容"""
        found = {}
        for name in os.listdir(self.target):
            with open(os.path.join(self.target, name), "rb") as f:
                found[name] = f.read()
        return found

    def on_drive(self) -> dict:
        """「望春風」的每一份在 Drive 上的內容"""
        return {score.name: self.google.drive.content(score.file_id) for score in self.scores}

    def whys(self, report) -> dict:
        """沒有寫出去的為什麼：檔名 → 原因"""
        return {score.name: failure.why for score, failure in report.failed.items()}


class TestNotHereYet(SupplyTestCase):
    """還沒抄到這台電腦"""

    def test_asks_google_and_keeps_a_copy(self):
        self.assertEqual([self.core.score_path(score.md5) for score in self.scores], [""] * len(self.scores))
        report = self.export()
        self.assertEqual((self.there(), report.failed), (self.on_drive(), {}))
        self.assertTrue(all(self.core.score_path(score.md5) for score in self.scores))
        self.jobs.finish()
        self.assertEqual(self.core.status.kind, StatusKind.COMPLETE)
        self.assertEqual(len(self.google.drive.downloaded), len(set(self.google.drive.downloaded)), "沒有一份抄兩次")

    def test_what_is_here_goes_out_first(self):
        last = self.scores[-1]
        self.core._store.put(last.md5, self.google.drive.content(last.file_id))
        written, exporter = [], self.core.exporter
        exporter.write(
            self.target, self.scores, exporter.look(self.target, self.scores), lambda: bool(self.jobs.busy and self.jobs.step()) and False,
            written.append,
        )
        self.assertEqual(written[0].score, last)
        self.assertEqual(len(written), len(self.scores))

    def test_replaced_on_another_computer_while_waiting(self):
        """寫出來的是人按下去時看到的那一份：在 Drive 檔的舊版本裡"""
        score, before = self.scores[1], self.on_drive()

        def step() -> bool:
            """Drive 上先換成別的內容，才開始做背景工作"""
            if self.google.drive.content(score.file_id) == before[score.name]:
                self.google.drive.set_content(score.file_id, b"%PDF-1.4 new")
            elif self.jobs.busy:
                self.jobs.step()
            return False
        self.export([score], step)
        self.assertEqual(self.there(), {score.name: before[score.name]})


    def test_nothing_is_cleaned_up_until_it_is_over(self):
        """已經沒有任何地方提到的，讀完之前也還在"""
        self.jobs.finish()
        self.core = self.computer()
        content = b"%PDF-1.4 no longer mentioned"
        score = OldScore(hashlib.md5(content).hexdigest(), "")
        self.core._store.put(score.md5, content)
        supplies = self.core.supplied([score], lambda: False)
        _score, path = next(supplies)
        for is_there in (True, False):
            self.jobs.sleep(2 * 24 * 3600)
            self.core.look_if_due()
            self.assertEqual(os.path.exists(path), is_there)
            supplies.close()


class TestCannotGet(SupplyTestCase):
    """要不到的時候：寫得出來的照寫，其他的說為什麼"""

    def put_one_here(self):
        """只有第一份在這台電腦上"""
        first = self.scores[0]
        self.core._store.put(first.md5, self.google.drive.content(first.file_id))

    def test_the_network_goes_away(self):
        self.put_one_here()
        for kind, why in ((CatalogErrorKind.OFFLINE, NoScore.OFFLINE), (CatalogErrorKind.SIGN_IN, NoScore.SIGN_IN)):
            with self.subTest(kind=kind):
                self.google.fail_next(kind, times=20)
                report = self.export()
                self.assertEqual(list(report.written), self.scores[:1])
                self.assertEqual(self.whys(report), {score.name: why for score in self.scores[1:]})
                self.google.stop_failing()
                for name in os.listdir(self.target):
                    os.remove(os.path.join(self.target, name))
                self.core.start()
                self.jobs.step()

    def test_goes_on_after_it_comes_back(self):
        self.google.fail_next(CatalogErrorKind.OFFLINE, times=20)
        self.export()
        self.google.stop_failing()
        self.jobs.advance(60)
        self.assertEqual(self.export().failed, {})
        self.assertEqual(self.there(), self.on_drive())

    def test_over_the_limit_waits_and_goes_on(self):
        """達到用量上限：等一下再要，不算要不到"""
        before = self.jobs.queued

        def step() -> bool:
            """最先做的是匯出要的那一份，碰到上限；之後沒有排著的就讓時間過去"""
            if self.jobs.queued > before and not self.google.drive.downloaded and not refused:
                refused.append(1)
                self.google.fail_next(CatalogErrorKind.RATE_LIMITED, times=50)
                self.jobs.step_newest()
                self.google.stop_failing()
            elif refused:
                self.jobs.one_more()
            return False
        refused = []
        self.assertEqual(self.export(self.scores[:1], step).failed, {})
        self.assertEqual(list(self.there()), [self.scores[0].name])

    def test_one_that_is_nowhere_does_not_stop_the_others(self):
        gone = self.scores[1]
        self.google.drive.delete_forever(gone.file_id)
        report = self.export()
        self.assertEqual(self.whys(report), {gone.name: NoScore.NOWHERE})
        self.assertEqual(len(report.written), len(self.scores) - 1)

    def test_google_answers_oddly(self):
        self.google.fail_next(CatalogErrorKind.OTHER, times=50)
        self.assertEqual(set(self.whys(self.export()).values()), {NoScore.NO_ANSWER})

    def test_one_that_arrives_damaged_is_still_there_and_comes_the_next_time(self):
        """抄到一半的、舊版本抄壞的：Drive 上好好的，不說成哪裡都沒有；壞的不寫出去"""
        half, old = self.scores[:2]
        before = self.on_drive()
        self.google.drive.set_content(old.file_id, b"%PDF-1.4 new")
        self.google.drive.corrupt_downloads(half.file_id)
        self.google.drive.corrupt_downloads(old.file_id, revisions=True)
        self.assertEqual(self.whys(self.export([half, old])), {half.name: NoScore.NO_ANSWER, old.name: NoScore.NO_ANSWER})
        self.assertEqual(self.there(), {})
        self.google.drive.mend_downloads()
        self.assertEqual(self.export([half, old]).failed, {})
        self.assertEqual(self.there(), {each.name: before[each.name] for each in (half, old)})

    def test_stopping_while_waiting(self):
        self.put_one_here()
        asked, before = [], self.jobs.queued

        def stop_later() -> bool:
            """寫好第一份、開始等 Google 之後停下來；背景工作還沒做"""
            asked.append(1)
            return len(asked) > 6
        report = self.export(meanwhile=stop_later)
        self.assertEqual((report.is_stopped, list(report.written), report.failed), (True, self.scores[:1], {}))
        self.assertGreater(self.jobs.queued, before)
        while self.jobs.queued > before:
            self.jobs.step_newest()
        self.assertEqual(self.google.drive.downloaded, [], "停下來之後，排著的不再要")

    def test_starting_over_in_the_middle_asks_again(self):
        """重新登入、按了「再試一次」：排著的不算數，要重新排"""
        restarted = []

        def step() -> bool:
            """排好了、還沒做的時候重來一次"""
            restarted.append(1)
            if len(restarted) == 5:
                self.core.start()
            elif len(restarted) > 5 and self.jobs.busy:
                self.jobs.step()
            return False
        self.assertEqual(self.export(meanwhile=step).failed, {})
        self.assertEqual(self.there(), self.on_drive())

    def test_signed_out(self):
        self.core.stop()
        self.assertEqual(set(self.whys(self.export()).values()), {NoScore.SIGN_IN})


class TestThisComputerIsFull(SupplyTestCase):
    """要得到、放不進這台電腦"""

    def test_says_so(self):
        folder = tempfile.mkdtemp(dir=self.temporary)
        disk = FullDisk(os.path.join(self.temporary, "滿的"), 10 ** 9)
        self.core = self.computer("滿的", disk)
        self.core.start()
        self.jobs.step()
        disk.capacity, self.target = 0, folder
        self.assertEqual(set(self.whys(self.export()).values()), {NoScore.NOT_STORED})


class TestOnlyThisComputer(CoreTestCase):
    """沒有接 Google 的譜庫，記著有、檔案卻不見了"""

    def test_is_nowhere(self):
        stock(self.catalog, Stocked("望春風", "", ("梆笛",)))
        core, target = self.open(), tempfile.mkdtemp(dir=self.temporary)
        scores = [score for item in piece_export(core.view, core.view.pieces[0].id).items for score in item.scores]
        report = core.exporter.write(target, scores, core.exporter.look(target, scores))
        self.assertEqual({failure.why for failure in report.failed.values()}, {NoScore.NOWHERE})


if __name__ == "__main__":
    unittest.main()
