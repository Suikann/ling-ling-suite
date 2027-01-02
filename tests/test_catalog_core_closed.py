# -*- coding: utf-8 -*-
"""
換成別的譜庫之後，上一個譜庫核心還被人拿著（匯出、切譜、背後的工作）：什麼都寫不進去，說得出為什麼

不擋的話，同一個譜庫重新打開之後，舊的那一個會用它記得的整份內容蓋掉新的：之間改的、新增的都不見。每一種改動都擋得下在
tests/test_catalog_undo.py 的 test_a_closed_catalog_writes_none_of_them。
"""
import os
import sys
import unittest
from typing import Any, Callable, Dict

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core.catalog_trouble import CatalogClosed
from core.disk_words import why_not_stored
from core.loans import given_from
from core.piece_info import InfoField
from core.score_turns import TURN_LEFT
from services.catalog_arrivals import Arriving
from services.handover import Handover
from services.local_only import Home, LocalOnly
from tests.catalog_core_case import CoreTestCase, files_in
from tests.test_arrivals import RELEASED, ArrivalsTestCase
from tests.test_catalog_core_elsewhere import said


class TestClosed(CoreTestCase):
    """同一個譜庫換掉之後又打開"""

    def setUp(self):
        super().setUp()
        self.old = self.open()
        folder = self.folder("望春風", "00-望春風-總譜.pdf", "01-望春風-梆笛.pdf", "02-望春風-高胡.pdf")
        self.piece = self.imported(self.old, folder)
        self.flute = self.piece.voices[0]
        self.old.lend(self.piece.id, self.piece.edition_id, "乙團")
        self.concert = self.old.add_concert("夏季公演")
        self.handover = Handover(self.old)
        self.given = list(given_from(self.old.view, [self.flute.part_id]).values())
        self.draft = self.old.cuts.open(self.piece.score.part_id, 1)

    def everything(self) -> Dict[str, bytes]:
        """譜庫的資料夾裡每一個檔的內容"""
        return files_in(self.catalog)

    def test_nothing_is_written_any_more(self):
        """不是一種改動的（復原、發譜記的）也擋下；新打開的那一個改過的都還在"""
        ways = {
            "外借": lambda core: core.lend(self.piece.id, self.piece.edition_id, "甲團"),
            "復原": lambda core: core.undo(),
            "發譜": lambda core: core.note_folder(self.concert, huaxia_folder_id="f1"),
        }
        self.old.close()
        new = self.open()
        new.set_info(self.piece.id, "", self.piece.edition_id, InfoField.TITLE, "望春風新編")
        before = self.everything()
        for name, write in ways.items():
            with self.subTest(way=name):
                with self.assertRaises(CatalogClosed):
                    write(self.old)
                self.assertEqual(self.everything(), before)
        self.assertEqual([entry.title for entry in self.open().view.pieces], ["望春風新編"])

    def test_what_says_nothing_leaves_the_files_alone(self):
        """切到一半的、轉到一半的與清譜檔寫不進去時不丟例外，也一樣不動"""
        self.old.close()
        before = self.everything()
        self.old.cuts.keep(self.draft)
        self.old.rotating.turn(self.flute.part_id, self.flute.md5, [0], TURN_LEFT)
        self.old.send_now()
        self.old.look_if_due()
        self.assertEqual(self.everything(), before)
        self.assertIsInstance(self.old.rotating.not_kept, CatalogClosed)

    def test_a_handover_says_it_was_not_recorded(self):
        self.old.close()
        before = self.everything()
        self.assertFalse(self.handover.give("甲團", self.given))
        self.assertEqual((self.handover.owed, self.everything()), (("甲團",), before))
        self.assertEqual(said(why_not_stored(self.handover.error)), "已經換成別的譜庫")

    def test_signing_out_does_not_close_it(self):
        self.old.stop()
        self.old.lend(self.piece.id, self.piece.edition_id, "甲團")
        self.assertEqual([each.borrower for each in self.open().view.loans.of(self.piece.edition_id)], ["甲團", "乙團"])


class TestClosedWithArrivals(ArrivalsTestCase):
    """放進過沒登入時整理的那一個換掉了：它不會再放，也不會改記著放在哪個譜庫"""

    def setUp(self):
        super().setUp()
        for title in ("將進酒", "夜來香"):
            self.import_piece(title)
        self.use_released()
        self.released_catalog, self.second = self.found()[0], self.catalogs.create("第二個譜庫")

    def assert_writes_nothing(self, **ways: Callable[[], Any]) -> None:
        """每一種都丟出 CatalogClosed，兩個譜庫與來源的檔都沒有動"""
        folder = os.path.join(self.folder, "catalogs")
        before = self.everything_in(folder)
        for name, write in ways.items():
            with self.subTest(way=name):
                with self.assertRaises(CatalogClosed):
                    write()
                self.assertEqual(self.everything_in(folder), before)

    def test_taken_back_ones_are_not_put_back_into_the_old_one(self):
        """拿回去、換到另一個：舊的那一個重做、再放一次都不算數，回去打開時也沒有"""
        self.core.undo()
        self.jobs.advance(60)
        old = self.core
        self.catalogs.use(self.second)
        self.jobs.advance(60)
        self.assert_writes_nothing(redo=old.redo, bring_waiting=old.bring_waiting)
        self.assertEqual(self.titles(), ["將進酒", "夜來香"])
        self.catalogs.use(self.released_catalog)
        self.jobs.advance(60)
        self.assertEqual((self.titles(), self.catalogs.kept_in), (RELEASED, "第二個譜庫"))

    def test_the_old_one_does_not_take_them_either(self):
        """說「也放進這裡」之前就換掉了：舊的那一個接上來源也什麼都不放"""
        home = Home(self.catalogs.spreadsheet_id, "")
        self.catalogs.use(self.second)
        self.jobs.advance(60)
        old = self.core
        self.catalogs.use(self.released_catalog)
        self.jobs.advance(60)
        before = self.everything_in(os.path.join(self.folder, "catalogs"))
        old.take_arriving(Arriving(LocalOnly(self.local, self.files), home))
        self.jobs.advance(60)
        self.assertEqual(self.everything_in(os.path.join(self.folder, "catalogs")), before)
        self.assertEqual(old.view.pieces, ())


if __name__ == "__main__":
    unittest.main()
