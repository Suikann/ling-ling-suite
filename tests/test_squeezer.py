# -*- coding: utf-8 -*-
"""
在另一個行程壓縮的測試：說得出進度與結果、停得下來、排隊、不留下東西
"""
import os
import queue
import sys
import tempfile
import threading
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from core.constants import COMPRESS_SIZE_LIMIT, CompressionProblem, CompressionStatus
from services.compression_service import CompressionProgress, CompressionResult
from services.squeezer import Squeezer
from tests.synthetic_pdfs import file_digest, scanned_pdf

# 等一件事最多幾秒；開一個行程平常不到一秒
WAIT = 60


class TestSqueezer(unittest.TestCase):
    """一份兩頁、600 dpi 的掃描譜，上限訂在它的一半"""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.temporary = os.path.join(folder.name, "temp")
        self.source = scanned_pdf(os.path.join(folder.name, "總譜.pdf"), 600, pages=2, jpeg=True)
        self.squeezer = self.open(os.path.getsize(self.source) // 2)
        self.news = queue.Queue()

    def open(self, size_limit: int) -> Squeezer:
        """上限是多少的"""
        squeezer = Squeezer(temp_dir=self.temporary, size_limit=size_limit)
        self.addCleanup(squeezer.close)
        return squeezer

    def result(self) -> CompressionResult:
        """等到結果，中間的進度記在 progress"""
        self.progress = []
        while True:
            news = self.news.get(timeout=WAIT)
            if isinstance(news, CompressionResult):
                return news
            self.progress.append(news)

    def left(self) -> list:
        """暫存資料夾裡留著什麼"""
        return sorted(os.listdir(self.temporary)) if os.path.isdir(self.temporary) else []

    def test_the_limit_is_what_huaxia_takes(self):
        self.assertEqual(Squeezer(temp_dir=self.temporary).size_limit, COMPRESS_SIZE_LIMIT)

    def test_it_tells_how_far_it_is_and_what_came_out(self):
        before = file_digest(self.source)
        squeeze = self.squeezer.start(self.source, self.news.put)
        result = self.result()
        self.assertEqual(result.status, CompressionStatus.COMPRESSED)
        self.assertEqual(result.compressed_size, os.path.getsize(result.output_path))
        self.assertLessEqual(result.compressed_size, self.squeezer.size_limit)
        self.assertIsInstance(self.progress[0], CompressionProgress)
        self.assertEqual({each.checking for each in self.progress}, {False, True})
        self.assertEqual(file_digest(self.source), before)
        squeeze.discard()
        self.assertEqual(self.left(), [])

    def test_stopped_half_way_nothing_more_is_said_and_nothing_is_left(self):
        squeeze = self.squeezer.start(self.source, self.news.put)
        self.news.get(timeout=WAIT)
        squeeze.cancel()
        heard = self.news.qsize()
        squeeze.join()
        self.assertEqual((self.news.qsize(), self.left()), (heard, []))
        squeeze.cancel()  # 再按一次也沒事

    def test_changing_the_mind_after_it_is_done_throws_it_away(self):
        squeeze = self.squeezer.start(self.source, self.news.put)
        self.assertTrue(os.path.exists(self.result().output_path))
        squeeze.join()
        squeeze.cancel()
        self.assertEqual(self.left(), [])

    def test_one_at_a_time_and_a_waiting_one_can_be_taken_out(self):
        gate, seen = threading.Event(), queue.Queue()

        def first(news):
            """第一份停在一開始"""
            seen.put(news)
            gate.wait(WAIT)
        one = self.squeezer.start(self.source, first)
        seen.get(timeout=WAIT)
        two = self.squeezer.start(self.source, self.news.put)
        three = self.squeezer.start(self.source, self.news.put)
        time.sleep(0.2)
        self.assertTrue(self.news.empty())
        two.cancel()
        gate.set()
        one.cancel()
        self.assertEqual(self.result().status, CompressionStatus.COMPRESSED)  # 第三份輪到了
        two.join()
        three.discard()
        self.assertEqual((self.news.qsize(), self.left()), (0, []))

    def test_a_process_that_dies_is_a_failure(self):
        gone = threading.Event()

        def told(news):
            """一有進度就把行程弄掉"""
            if not gone.is_set():
                gone.set()
                squeeze._process.kill()
            self.news.put(news)
        squeeze = self.squeezer.start(self.source, told)
        result = self.result()
        self.assertEqual((result.status, result.problem), (CompressionStatus.FAILED, CompressionProblem.WRITE_FAILED))

    def test_what_cannot_be_opened_says_so(self):
        broken = os.path.join(os.path.dirname(self.source), "broken.pdf")
        with open(broken, "wb") as f:
            f.write(b"%PDF-1.4 " + b"x" * 5000)
        squeezer = self.open(1000)
        for path, status in (
            (broken, CompressionStatus.UNCOMPRESSIBLE), (os.path.join(self.temporary, "none.pdf"), CompressionStatus.FAILED),
        ):
            with self.subTest(path=path):
                squeezer.start(path, self.news.put)
                self.assertEqual(self.result().status, status)

    def test_closing_stops_everything(self):
        self.squeezer.start(self.source, self.news.put)
        self.squeezer.start(self.source, self.news.put)
        self.news.get(timeout=WAIT)
        self.squeezer.close()
        self.assertEqual(self.left(), [])


if __name__ == "__main__":
    unittest.main()
