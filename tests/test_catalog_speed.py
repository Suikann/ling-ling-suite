# -*- coding: utf-8 -*-
"""
大的譜庫也不頓：三百首、每首二十五個聲部時，改一格連同寫進這台電腦不超過 50 毫秒；再一次放一百首進來，復原不超過 200 毫秒

量的是這條執行緒用掉的時間，跟同一時刻做一件固定的事要多久相比：主機在忙別的時兩邊一起變慢，比例不變。
"""
import hashlib
import os
import sys
import time
import unittest
from dataclasses import replace
from typing import Iterable

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core.catalog_constants import CORE_SHEETS, SHEET_PARTS
from core.catalog_import import PieceImport, VoiceImport, place_import
from core.catalog_state import CatalogState
from core.locale import LOCALE_ZH_TW
from core.models import Headcount
from services.catalog_core import CatalogCore
from services.catalog_writer import CatalogBatch
from services.file_service import FileService
from services.google_link import Remote
from services.local_catalog import LocalCatalog
from tests.catalog_core_case import CoreTestCase
from tests.manual_jobs import ManualJobs

PIECES, VOICES = 300, 25
# 固定的那件事在維護者的電腦閒著時約 10 毫秒，改一格平常是它的 4 倍；整份檢視都重建時是 11 倍。
# 好幾個行程平行跑時比例會浮動到 6，所以抓在中間
LIMIT = 8
# 復原一次放的一百首平常是固定的那件事的 10 倍；一首一首各比一次整份譜庫時是 60 倍
MANY, UNDO_LIMIT = 100, 20
TIMES = 10  # 一次量十遍：Windows 的這個鐘一格約 16 毫秒


def spent(do) -> float:
    """做十遍用掉這條執行緒多少時間"""
    started = time.thread_time()
    for each in range(TIMES):
        do(each)
    return time.thread_time() - started


def fixed_work(_time: int) -> None:
    """固定的一件事：一萬一千列各抄一份，比過一次"""
    rows = [{key: str(number) for key in "abcdefg"} for number in range(11000)]
    assert [dict(row) for row in rows] == rows


def place_pieces(batch: CatalogBatch, numbers: Iterable[int]) -> None:
    """第幾首各放進來，每首二十五個聲部"""
    for piece in numbers:
        paths = [f"{piece}/{voice}" for voice in range(VOICES)]
        contents = {path: hashlib.md5(path.encode()).hexdigest() for path in paths}
        voices = tuple(VoiceImport(f"聲部 {number}", path) for number, path in enumerate(paths))
        place_import(batch, [PieceImport(f"第 {piece} 首", "顧冠仁", "", voices)], contents)


class TestLargeCatalog(CoreTestCase):
    """三百首的譜庫"""

    def setUp(self):
        """先把三百首存好"""
        super().setUp()
        state, numbers = CatalogState.empty(LOCALE_ZH_TW), iter(range(10 ** 6))
        batch = CatalogBatch(state.tables(), set(), state.locale, lambda: f"{next(numbers):016x}")
        place_pieces(batch, range(PIECES))
        state = state.with_tables({sheet: batch.result(sheet) for sheet in CORE_SHEETS})
        parts = {
            part_id: {**part, "drive_file_id": f"file-{part_id}", "file_name": "譜.pdf"}
            for part_id, part in state.rows[SHEET_PARTS].items()
        }
        rows = {**state.rows, SHEET_PARTS: parts}
        LocalCatalog(self.catalog, FileService()).save_read(replace(state, rows=rows), rows)  # 都送到 Google 了的

    def open(self, files=None) -> CatalogCore:
        """接著 Google 的，沒有開始連"""
        return CatalogCore(
            self.catalog, files or FileService(), LOCALE_ZH_TW, Remote(lambda: self.fail("還沒開始就連了"), ManualJobs()),
        )

    def test_changing_one_cell_is_quick(self):
        core = self.open()
        voice = core.view.piece(core.view.pieces[PIECES // 2].id).voices[3]
        counts = iter(range(1, 10 ** 6))
        ratios = [
            spent(lambda _time: core.set_headcount(voice.part_id, Headcount(next(counts)))) / spent(fixed_work) for _turn in range(5)
        ]
        self.assertLess(min(ratios), LIMIT, ratios)

    def test_undoing_a_hundred_pieces_placed_at_once_is_quick(self):
        core, ratios = self.open(), []
        core._change(lambda edits: place_pieces(edits, range(PIECES, PIECES + MANY)))
        for _turn in range(4):
            started = time.thread_time()
            core.undo()
            took = time.thread_time() - started
            ratios.append(took * TIMES / spent(fixed_work))
            self.assertEqual(len(core.view.pieces), PIECES)
            core.redo()
        self.assertLess(min(ratios), UNDO_LIMIT, ratios)

    def test_pieces_that_did_not_change_are_the_same_as_before(self):
        core = self.open()
        before, changed = core.view.pieces, 7
        core.remove_voice(core.view.piece(before[changed].id).voices[0].part_id)
        now = core.view.pieces
        self.assertEqual([place for place, piece in enumerate(now) if piece is not before[place]], [changed])
        voice = core.view.piece(before[changed].id).voices[0]
        core.rename_voice(voice.part_id, "梆笛")
        self.assertEqual(core.view.piece(before[changed].id).voices[0].name, "梆笛")


if __name__ == "__main__":
    unittest.main()
