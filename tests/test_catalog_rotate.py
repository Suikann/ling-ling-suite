# -*- coding: utf-8 -*-
"""
旋轉的測試：按一下就看得到、當掉不會白做，停手才存成一份；存好的換到 Drive、切譜都是轉好的
"""
import errno
import hashlib
import json
import os
import sys
import tempfile
import threading
import unittest
from dataclasses import replace
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

import pymupdf

from core.catalog_constants import SHEET_PARTS, SHEET_PIECES
from core.catalog_status import StatusKind
from core.models import Headcount
from core.score_turns import TURN_LEFT, TURN_RIGHT
from core.voice_edits import NotThere
from services.file_service import FileService
from services.pdf_service import DefectivePdf, turned_pdf
from services.rotate_desk import CannotTurn
from tests.catalog_core_case import CoreTestCase, GoogleCoreTestCase, read_as_one
from tests.failing_writes import FailingWrites
from tests.synthetic_pdfs import file_digest, numbered_pdf

A4, A5_WIDE = (595, 842), (595, 420)


def odd_pdf(path: str) -> str:
    """各種麻煩的頁：平常的、本來就轉過的、橫的小張、有裁切框的、有註記的，還有藏起來的圖層與書籤"""
    with pymupdf.open() as doc:
        for number, size in enumerate((A4, A4, A5_WIDE, A4, A4)):
            page = doc.new_page(width=size[0], height=size[1])
            page.insert_text((60, 80), f"p{number}", fontsize=30)
            page.draw_rect(pymupdf.Rect(20, 20, 60 + 20 * number, 40), fill=(1, 0, 0))
        doc[1].set_rotation(90)
        doc[3].set_cropbox(pymupdf.Rect(40, 60, 400, 500))
        doc[4].add_highlight_annot(pymupdf.Rect(50, 50, 200, 100))
        doc[4].add_freetext_annot(pymupdf.Rect(100, 300, 300, 340), "forte", fontsize=20)
        hidden = doc.add_ocg("draft", on=False)
        doc[0].insert_text((60, 400), "HIDDEN", fontsize=60, oc=hidden)
        doc.set_toc([[1, "I", 1], [1, "II", 3]])
        doc.save(path)
    return path


def pictures(content: bytes) -> list:
    """每一頁畫出來的樣子"""
    with pymupdf.open(stream=content, filetype="pdf") as doc:
        return [(pix.width, pix.height, pix.samples) for pix in (page.get_pixmap(dpi=72) for page in doc)]


def turned_by_hand(picture: tuple, angle: int) -> tuple:
    """把畫好的一頁順時針轉幾度，一個像素一個像素搬"""
    wide, tall, samples = picture
    rows = [[samples[3 * (y * wide + x):3 * (y * wide + x) + 3] for x in range(wide)] for y in range(tall)]
    for _time in range(angle // 90):
        rows = [list(row) for row in zip(*rows[::-1])]
    return len(rows[0]), len(rows), b"".join(b"".join(row) for row in rows)


class TestTurnedPdf(unittest.TestCase):
    """轉好的 PDF 看起來就是原本的轉過來"""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = folder.name

    def test_every_kind_of_page_looks_the_same_only_turned(self):
        with open(odd_pdf(os.path.join(self.folder, "a.pdf")), "rb") as f:
            content = f.read()
        before = pictures(content)
        for angle in (90, 180, 270):
            after = pictures(turned_pdf(content, {number: angle for number in range(5)}))
            for number in range(5):
                with self.subTest(angle=angle, page=number):
                    self.assert_alike(after[number], turned_by_hand(before[number], angle))

    def test_only_the_asked_pages_change_and_nothing_else_is_lost(self):
        with open(odd_pdf(os.path.join(self.folder, "a.pdf")), "rb") as f:
            content = f.read()
        turned = turned_pdf(content, {1: 90, 3: 270})
        with pymupdf.open(stream=turned, filetype="pdf") as doc:
            self.assertEqual([page.rotation for page in doc], [0, 180, 0, 270, 0])
            self.assertEqual(doc.get_toc(), [[1, "I", 1], [1, "II", 3]])
            self.assertEqual(len(list(doc[4].annots())), 2)
            self.assertEqual(doc[3].cropbox, pymupdf.Rect(40, 60, 400, 500))
        before, after = pictures(content), pictures(turned)
        self.assertEqual([after[number] for number in (0, 2, 4)], [before[number] for number in (0, 2, 4)])

    def test_a_page_listed_twice_turns_only_where_it_was_asked(self):
        """有的 PDF 同一頁列兩次（反覆的譜），裡面是同一個頁物件：各轉各的，全部轉時也只轉一次"""
        for has_groups in (False, True):
            with pymupdf.open() as doc:
                for number in range(3):
                    doc.new_page(width=A4[0], height=A4[1]).insert_text((60, 80), f"p{number}", fontsize=30)
                doc[1].add_highlight_annot(pymupdf.Rect(50, 50, 200, 100))
                doc.copy_page(1)
                doc.copy_page(0)
                if has_groups:
                    self.grouped(doc)
                content = doc.tobytes(garbage=0)
            before = pictures(content)
            for asked in ({1: 90}, {3: 270}, {0: 90, 4: 180}, dict.fromkeys(range(5), 90)):
                with self.subTest(has_groups=has_groups, asked=asked):
                    turned = turned_pdf(content, asked)
                    with pymupdf.open(stream=turned, filetype="pdf") as doc:
                        self.assertEqual([page.rotation for page in doc], [asked.get(number, 0) for number in range(5)])
                        self.assertEqual([len(list(page.annots())) for page in doc], [0, 1, 0, 1, 0])
                    self.assertEqual(turned, turned_pdf(content, asked))
                    after = pictures(turned)
                    for number in range(5):
                        self.assert_alike(after[number], turned_by_hand(before[number], asked.get(number, 0)))

    def test_a_group_of_pages_listed_twice_turns_only_where_it_was_asked(self):
        """整組頁列兩次、裡面還有一組也列兩次的：一樣各轉各的"""
        with pymupdf.open() as doc:
            for number in range(3):
                doc.new_page(width=A4[0], height=A4[1]).insert_text((60, 80), f"p{number}", fontsize=30)
            top = int(doc.xref_get_key(doc.pdf_catalog(), "Pages")[1].split()[0])
            pages = [doc.page_xref(number) for number in range(3)]
            inner, outer = doc.get_new_xref(), doc.get_new_xref()
            doc.update_object(inner, f"<</Type/Pages/Parent {outer} 0 R/Count 1/Kids[{pages[1]} 0 R]>>")
            doc.update_object(outer, f"<</Type/Pages/Parent {top} 0 R/Count 3/Kids[{pages[0]} 0 R {inner} 0 R {inner} 0 R]>>")
            doc.xref_set_key(top, "Kids", f"[{outer} 0 R {pages[2]} 0 R {outer} 0 R]")
            doc.xref_set_key(top, "Count", "7")
            content = doc.tobytes(garbage=0)
        before = pictures(content)  # 0 1 1 2 0 1 1
        self.assertEqual(len(before), 7)
        for asked in ({0: 90}, {5: 270}, {1: 90, 2: 180, 6: 270}, dict.fromkeys(range(7), 90)):
            with self.subTest(asked=asked):
                turned = turned_pdf(content, asked)
                with pymupdf.open(stream=turned, filetype="pdf") as doc:
                    self.assertEqual([page.rotation for page in doc], [asked.get(number, 0) for number in range(7)])
                after = pictures(turned)
                for number in range(7):
                    self.assert_alike(after[number], turned_by_hand(before[number], asked.get(number, 0)))

    def test_pages_that_cannot_be_told_apart_are_not_turned(self):
        """頁的排法讀不懂、分不出是哪一頁時當成轉不了，不會轉錯頁"""
        with pymupdf.open() as doc:
            for _number in range(2):
                doc.new_page()
            doc.copy_page(0)
            content = doc.tobytes(garbage=0)
        with mock.patch("services.pdf_service._kids", return_value=[]), self.assertRaises(DefectivePdf):
            turned_pdf(content, {0: 90})

    @staticmethod
    def grouped(doc) -> None:
        """頁不直接列在最上層：分成兩組，前三頁一組、後兩頁一組"""
        top = int(doc.xref_get_key(doc.pdf_catalog(), "Pages")[1].split()[0])
        pages = [doc.page_xref(number) for number in range(len(doc))]
        groups = []
        for found in (pages[:3], pages[3:]):
            group = doc.get_new_xref()
            kids = " ".join(f"{page} 0 R" for page in found)
            doc.update_object(group, f"<</Type/Pages/Parent {top} 0 R/Count {len(found)}/Kids[{kids}]>>")
            groups.append(f"{group} 0 R")
        doc.xref_set_key(top, "Kids", f"[{' '.join(groups)}]")

    def test_a_compact_file_stays_compact(self):
        """小物件收成一包的 PDF（掃描軟體與 Word 存的多半是），轉過不會變大"""
        with pymupdf.open() as doc:
            for number in range(5):
                doc.new_page().insert_text((60, 80), f"p{number}", fontsize=30)
            kept = []
            for number in range(3000):
                kept.append(doc.get_new_xref())
                doc.update_object(kept[-1], f"<</Type/StructElem/S/P/K {number}/Pg {doc.page_xref(number % 5)} 0 R>>")
            doc.xref_set_key(doc.pdf_catalog(), "Kept", f"[{' '.join(f'{each} 0 R' for each in kept)}]")
            content = doc.tobytes(deflate=True, use_objstms=1)
        turned = turned_pdf(content, {0: 90})
        self.assertLess(len(turned), len(content) * 1.05)
        self.assertEqual(turned, turned_pdf(content, {0: 90}))
        self.assertEqual(pictures(turned)[1:], pictures(content)[1:])
        with pymupdf.open(stream=turned, filetype="pdf") as doc:
            self.assertEqual(doc.xref_get_key(doc.pdf_catalog(), "Kept")[1].count("R"), 3000)

    def test_the_same_turn_gives_the_same_file(self):
        with open(odd_pdf(os.path.join(self.folder, "a.pdf")), "rb") as f:
            content = f.read()
        self.assertEqual(turned_pdf(content, {0: 90}), turned_pdf(content, {0: 90}))

    def test_a_file_that_opens_without_a_password_still_does(self):
        path = os.path.join(self.folder, "owner.pdf")
        with pymupdf.open(odd_pdf(os.path.join(self.folder, "a.pdf"))) as doc:
            doc.save(path, encryption=pymupdf.PDF_ENCRYPT_AES_256, owner_pw="owner", user_pw="")
        with open(path, "rb") as f:
            content = f.read()
        turned = turned_pdf(content, {0: 90})
        with pymupdf.open(stream=turned, filetype="pdf") as doc:
            self.assertFalse(doc.needs_pass)
        self.assertEqual(pictures(turned)[1:], pictures(content)[1:])

    def assert_alike(self, found: tuple, expected: tuple):
        """大小一樣，畫起來差不多：斜的邊緣轉過之後，反鋸齒會差一點"""
        self.assertEqual(found[:2], expected[:2])
        differing = sum(abs(one - other) > 96 for one, other in zip(found[2], expected[2]))
        self.assertLess(differing, len(found[2]) * 0.004)


def md5_of(path: str) -> str:
    """一份檔的內容，跟譜庫記的同一種寫法"""
    with open(path, "rb") as f:
        return hashlib.md5(f.read()).hexdigest()


class MeanwhileCopying(FileService):
    """抄一份檔進譜庫的時候，人在做別的"""

    meanwhile = None

    def copy_counting_md5(self, source, target) -> str:
        """抄之前先讓人做；一次就好"""
        do, self.meanwhile = self.meanwhile, None
        if do:
            do()
        return super().copy_counting_md5(source, target)


class RotatingCase(CoreTestCase):
    """一首兩個聲部的「望春風」，梆笛有三頁"""

    def setUp(self):
        super().setUp()
        folder = self.folder("望春風", "01-望春風-梆笛.pdf", "02-望春風-二胡.pdf")
        self.source = numbered_pdf(os.path.join(folder, "01-望春風-梆笛.pdf"), "DIZI", pages=3)
        self.core = self.open()
        self.piece_id = self.import_into(self.core, folder)

    def voice(self, number: int = 0, core=None):
        """樂器表的一列現在的樣子"""
        return (core or self.core).view.piece(self.piece_id).voices[number]

    def turn(self, pages, angle, number: int = 0):
        """按一下"""
        voice = self.voice(number)
        self.core.rotating.turn(voice.part_id, voice.md5, pages, angle)

    def rotations(self, number: int = 0, core=None) -> list:
        """譜庫裡那一份每一頁轉了幾度"""
        core = core or self.core
        with pymupdf.open(core.score_path(self.voice(number, core).md5)) as doc:
            return [page.rotation for page in doc]


class TestTurning(RotatingCase):
    """按了幾下，存成一份"""

    def test_many_presses_are_one_new_score_and_one_old_one(self):
        before = self.voice().md5
        self.turn([0], TURN_LEFT)
        self.turn([0, 1, 2], TURN_RIGHT)
        self.turn([2], TURN_RIGHT)
        self.assertEqual(self.voice().md5, before)  # 還沒存，人看到的由 angles 說
        self.assertEqual(self.core.rotating.angles(self.voice().part_id), {1: 90, 2: 180})
        self.core.rotating.save()
        self.assertEqual(self.rotations(), [0, 90, 180])
        self.assertEqual(self.core.rotating.angles(self.voice().part_id), {})
        self.assertEqual([entry.scores[0].md5 for entry in self.core.old_scores(self.voice().part_id)], [before])

    def test_the_users_own_file_is_untouched(self):
        before, when = file_digest(self.source), os.stat(self.source).st_mtime_ns
        self.turn([0], TURN_LEFT)
        self.core.rotating.save()
        self.assertEqual((file_digest(self.source), os.stat(self.source).st_mtime_ns), (before, when))

    def test_turned_all_the_way_round_nothing_changed(self):
        before = self.voice().md5
        self.turn([0], TURN_LEFT)
        self.turn([0], TURN_RIGHT)
        self.core.rotating.save()
        self.assertEqual((self.voice().md5, self.core.old_scores(self.voice().part_id)), (before, ()))
        self.assertEqual(self.core.undo().spot.piece_id, self.piece_id)  # 退掉的是匯入，沒有多一步
        self.assertEqual(self.core.view.pieces, ())

    def test_undo_takes_off_one_press_until_it_is_saved_then_all_of_it(self):
        before = self.voice()
        for page in range(3):
            self.turn([page], TURN_LEFT)
        turns = self.core.turns
        self.assertEqual(self.core.undo().spot.part_id, before.part_id)
        self.assertNotEqual(self.core.turns, turns)  # 下方那句話附的「復原」說的已經不是這一件
        self.assertEqual(self.core.rotating.angles(before.part_id), {0: 270, 1: 270})
        self.assertTrue(self.core.can_redo)
        self.core.redo()
        self.assertEqual(self.core.rotating.angles(before.part_id), {0: 270, 1: 270, 2: 270})
        self.core.rotating.save()
        self.assertEqual(self.rotations(), [270, 270, 270])
        self.assertFalse(self.core.can_redo)
        self.core.undo()
        self.assertEqual(self.voice().md5, before.md5)
        self.core.redo()
        self.assertEqual(self.rotations(), [270, 270, 270])

    def test_undone_further_back_the_order_of_redo_is_kept(self):
        """改名、轉一下，復原兩次：重做的是改名，不是先轉"""
        self.core.rename_voice(self.voice(1).part_id, "高胡")
        self.turn([0], TURN_LEFT)
        self.core.undo()
        self.core.undo()
        self.assertEqual(self.voice(1).name, "二胡")
        self.core.redo()
        self.assertEqual((self.voice(1).name, self.core.rotating.waiting), ("高胡", ""))

    def test_after_another_turn_the_earlier_undone_change_cannot_come_back(self):
        self.core.rename_voice(self.voice(1).part_id, "高胡")
        self.core.undo()
        self.turn([0], TURN_LEFT)
        self.assertFalse(self.core.can_redo)
        self.assertIsNone(self.core.redo())
        self.assertEqual(self.voice(1).name, "二胡")

    def test_any_other_change_comes_after_what_was_turned(self):
        """別的操作不必知道有轉到一半的：先存好，復原時一件一件回去"""
        self.turn([0], TURN_LEFT)
        self.core.rename_voice(self.voice(1).part_id, "高胡")
        self.assertEqual((self.rotations(), self.voice(1).name), ([270, 0, 0], "高胡"))
        self.core.undo()
        self.assertEqual((self.rotations(), self.voice(1).name), ([270, 0, 0], "二胡"))
        self.core.undo()
        self.assertEqual(self.rotations(), [0, 0, 0])

    def test_swapping_right_after_turning_gives_the_other_voice_the_turned_one(self):
        self.turn([0], TURN_LEFT)
        self.core.swap_scores(self.voice(0).part_id, self.voice(1).part_id)
        self.assertEqual((self.rotations(1), self.rotations(0)), ([270, 0, 0], [0]))

    def test_turning_the_next_one_saves_the_one_before(self):
        self.turn([0], TURN_LEFT)
        self.turn([0], TURN_RIGHT, number=1)
        self.assertEqual((self.rotations(0), self.core.rotating.waiting), ([270, 0, 0], self.voice(1).part_id))

    def test_a_piece_being_imported_meanwhile_is_not_undone_along_with_it(self):
        """背後正在匯入（算一步），人在畫面上轉：各是一步"""
        other = self.folder("春天", "01-春天-梆笛.pdf")
        self.turn([0], TURN_LEFT)

        def import_it():
            """在背後匯入"""
            with self.core.one_step():
                self.import_into(self.core, other)
        thread = threading.Thread(target=import_it)
        thread.start()
        thread.join()
        self.assertEqual((self.rotations(), len(self.core.view.pieces)), ([270, 0, 0], 2))
        self.core.undo()
        self.assertEqual((self.rotations(), len(self.core.view.pieces)), ([270, 0, 0], 1))
        self.core.undo()
        self.assertEqual(self.rotations(), [0, 0, 0])

    def test_pieces_put_in_behind_do_not_split_what_is_being_turned(self):
        """背後一首一首匯入時人接著轉：還是一份以前的譜；匯入是轉之前就開始的，復原時先退掉轉的"""
        others = [read_as_one(self.core, [self.folder(f"曲{number}", f"01-曲{number}-梆笛.pdf")]).chosen() for number in range(3)]

        def import_them():
            """在背後做好幾件，各做完一件人就按一下"""
            with self.core.one_step():
                for number, chosen in enumerate(others):
                    self.core.import_piece(chosen)
                    self.behind(lambda page=number: self.turn([page], TURN_LEFT))
        self.behind(import_them)
        self.assertEqual((len(self.core.view.pieces), self.core.old_scores(self.voice().part_id)), (4, ()))
        self.core.rotating.save()
        self.assertEqual((self.rotations(), len(self.core.old_scores(self.voice().part_id))), ([270, 270, 270], 1))
        self.core.undo()
        self.assertEqual((self.rotations(), len(self.core.view.pieces)), ([0, 0, 0], 4))
        self.core.undo()
        self.assertEqual(len(self.core.view.pieces), 1)

    def test_a_file_being_copied_in_behind_does_not_split_it(self):
        """抄檔的那一段時間人接著轉：匯入一首、換別份的譜、別份換成壓縮過的"""
        copies = MeanwhileCopying()
        self.core = self.open(copies)
        other, new = self.voice(1), numbered_pdf(os.path.join(self.outside, "新的.pdf"), "NEW")
        chosen = read_as_one(self.core, [self.folder("春天", "01-春天-梆笛.pdf")]).chosen()
        for name, start in (
            ("匯入", lambda: self.core.import_piece(chosen)),
            ("換譜", lambda: self.core.put_score(self.piece_id, "", other.part_id, new)),
            ("壓縮", lambda: self.core.use_compressed(other.part_id, self.voice(1).md5, self.source)),
        ):
            with self.subTest(name=name):
                olds, steps = len(self.core.old_scores(self.voice().part_id)), self.steps()
                copies.meanwhile = lambda: self.behind(lambda: self.turn([0], TURN_LEFT))
                self.behind(start)
                self.assertEqual((self.core.rotating.waiting, self.steps()), (self.voice().part_id, steps + 1))
                self.turn([1], TURN_LEFT)
                self.core.rotating.save()
                self.assertEqual(len(self.core.old_scores(self.voice().part_id)), olds + 1)

    def test_replaced_behind_while_it_is_turned_the_turned_one_can_still_be_found(self):
        copies = MeanwhileCopying()
        self.core = self.open(copies)
        copies.meanwhile = lambda: self.behind(lambda: self.turn([0], TURN_LEFT))
        new = numbered_pdf(os.path.join(self.outside, "新的.pdf"), "NEW")
        self.behind(lambda: self.core.put_score(self.piece_id, "", self.voice().part_id, new))
        self.assertEqual((self.voice().md5, self.core.rotating.waiting), (md5_of(new), ""))
        self.core.undo()
        self.assertEqual(self.rotations(), [270, 0, 0])

    def steps(self) -> int:
        """記下幾步可以復原的"""
        with open(os.path.join(self.catalog, "catalog.json"), encoding="utf-8") as f:
            return len(json.load(f)["steps"])

    def behind(self, do):
        """在另一條執行緒做，做完才回來"""
        errors = []

        def run():
            """記下出了什麼錯"""
            try:
                do()
            except Exception as error:
                errors.append(error)
        thread = threading.Thread(target=run)
        thread.start()
        thread.join()
        self.assertEqual(errors, [])

    def test_compressing_what_has_been_replaced_changes_nothing(self):
        """壓縮的是之前那一份：不蓋掉後來換上的"""
        before = self.voice()
        new = numbered_pdf(os.path.join(self.outside, "新的.pdf"), "NEW")
        self.core.put_score(self.piece_id, "", before.part_id, new)
        small = numbered_pdf(os.path.join(self.outside, "小的.pdf"), "SMALL")
        for source in (before.md5, ""):
            with self.subTest(source=source), self.assertRaises(NotThere):
                self.core.use_compressed(before.part_id, source, small)
        self.assertEqual(self.voice().md5, md5_of(new))

    def test_what_the_person_sees_is_the_same_before_and_after_it_is_saved(self):
        """剛好存好的時候按下去，不能當成被換掉了"""
        voice = self.voice()
        self.turn([0], TURN_LEFT)
        seen = self.core.rotating.look(voice.part_id, voice.md5)
        self.core.rotating.save()
        self.assertEqual(self.core.rotating.look(voice.part_id, self.voice().md5), seen)
        self.core.rotating.turn(voice.part_id, voice.md5, [1], TURN_LEFT)  # 畫面還沒換上存好的那一份
        self.core.rotating.save()
        self.assertEqual(self.rotations(), [270, 270, 0])
        self.core.put_score(self.piece_id, "", voice.part_id, os.path.join(self.folder("新的譜", "新的.pdf"), "新的.pdf"))
        self.assertNotEqual(self.core.rotating.look(voice.part_id, self.voice().md5), seen)

    def test_turning_round_and_round_never_hangs(self):
        for _time in range(6):
            self.turn([0], TURN_RIGHT)
            self.core.rotating.save()
            self.core.rotating.look(self.voice().part_id, self.voice().md5)
        self.assertEqual(self.rotations(), [180, 0, 0])

    def test_a_score_replaced_meanwhile_is_not_turned(self):
        voice = self.voice()
        self.core.put_score(self.piece_id, "", voice.part_id, os.path.join(self.folder("新的譜", "新的.pdf"), "新的.pdf"))
        with self.assertRaises(NotThere):
            self.core.rotating.turn(voice.part_id, voice.md5, [0], TURN_LEFT)
        self.assertEqual(self.rotations(), [0])


class StuckNote(FileService):
    """一時刪不掉檔（Windows 上被別的程式打開著）"""

    is_stuck = False

    def remove_file(self, path) -> None:
        """刪不掉"""
        if self.is_stuck:
            raise PermissionError(path)
        super().remove_file(path)


class TestCrashing(RotatingCase):
    """當掉、寫不進去、檔案壞掉"""

    def test_after_a_crash_everything_pressed_is_there(self):
        before = self.voice().md5
        self.turn([0], TURN_LEFT)
        self.turn([1], TURN_LEFT)
        core = self.open()  # 沒有存好就打開另一個：當掉了
        self.assertEqual(self.rotations(core=core), [270, 270, 0])
        self.assertEqual([entry.scores[0].md5 for entry in core.old_scores(self.voice(core=core).part_id)], [before])
        self.assertEqual(core.rotating.waiting, "")
        core.undo()
        self.assertEqual(self.rotations(core=self.open()), [0, 0, 0])

    def test_crashed_right_after_saving_it_is_not_turned_twice(self):
        self.turn([0], TURN_LEFT)
        with open(os.path.join(self.catalog, "rotating.json"), "rb") as f:
            kept = f.read()
        self.core.rotating.save()
        with open(os.path.join(self.catalog, "rotating.json"), "wb") as f:
            f.write(kept)  # 存好了譜，還沒來得及拿掉這個檔
        core = self.open()
        self.assertEqual(self.rotations(core=core), [270, 0, 0])
        self.assertFalse(os.path.exists(os.path.join(self.catalog, "rotating.json")))
        core.undo()  # 換回原本那一份了：剛剛沒拿掉的不能又算數
        self.assertEqual((self.rotations(core=core), core.rotating.waiting), ([0, 0, 0], ""))
        self.assertEqual(self.rotations(core=self.open()), [0, 0, 0])

    def test_a_note_that_could_not_be_removed_does_not_turn_it_again(self):
        files = StuckNote()
        self.core = core = self.open(files)
        self.turn([0], TURN_LEFT)
        files.is_stuck = True
        core.rotating.save()
        core.undo()
        files.is_stuck = False
        core.rotating.save()  # 離開那一份、關視窗時
        self.assertEqual(self.rotations(core=self.open()), [0, 0, 0])

    def test_pressed_but_not_written_down_it_says_why(self):
        """轉到一半的記不進這台電腦：畫面照樣轉，說得出來；存得成就沒有事"""
        files = FailingWrites(os.path.join(self.catalog, "rotating.json"))
        self.core = core = self.open(files)
        self.turn([0], TURN_LEFT)
        self.assertEqual(core.rotating.angles(self.voice().part_id), {0: 270})
        self.assertIsInstance(core.rotating.not_kept, OSError)
        files.unblock()
        self.turn([1], TURN_LEFT)
        self.assertIsNone(core.rotating.not_kept)
        self.assertEqual(self.rotations(core=self.open()), [270, 270, 0])

    def test_a_catalog_that_cannot_be_read_keeps_the_note(self):
        self.turn([0], TURN_LEFT)
        content = os.path.join(self.catalog, "catalog.json")
        with open(content, "rb") as f:
            kept = f.read()
        newer = dict(json.loads(kept), format=10 ** 6)
        with open(content, "w", encoding="utf-8") as f:
            json.dump(newer, f)
        self.assertTrue(self.open().trouble.read_only)
        with open(content, "wb") as f:
            f.write(kept)
        self.assertEqual(self.rotations(core=self.open()), [270, 0, 0])

    def test_an_unreadable_note_is_ignored(self):
        for text in ("{", "[]", '{"part_id": 1}', '{"part_id": "x", "md5": "y", "presses": [[[0], 45]]}', '"x"'):
            with self.subTest(text=text), open(os.path.join(self.catalog, "rotating.json"), "w", encoding="utf-8") as f:
                f.write(text)
            self.assertEqual(self.rotations(core=self.open()), [0, 0, 0])

    def test_when_it_cannot_be_written_it_waits_and_nothing_is_lost(self):
        files = FailingWrites()
        self.core = core = self.open(files)
        self.turn([0], TURN_LEFT)
        files.block(os.path.join(self.catalog, "catalog.json"))
        with self.assertRaises(OSError):
            core.rotating.save()
        self.assertEqual(core.rotating.angles(self.voice().part_id), {0: 270})
        with self.assertRaises(OSError):
            core.rename_voice(self.voice(1).part_id, "高胡")  # 後面的也寫不進去，不會先跑到前面
        files.unblock()
        core.rotating.save()
        self.assertEqual((self.rotations(), core.rotating.waiting), ([270, 0, 0], ""))
        self.assertEqual(self.rotations(core=self.open()), [270, 0, 0])

    def test_a_broken_file_stays_as_it_was_and_other_changes_go_on(self):
        self.turn([0], TURN_LEFT)
        voice = self.voice()
        with open(self.core.score_path(voice.md5), "wb") as f:
            f.write(b"broken")
        with self.assertRaises(CannotTurn):
            self.core.rotating.save()
        self.assertEqual((self.voice().md5, self.core.rotating.waiting), (voice.md5, ""))
        self.assertEqual(self.core.rotating.take_lost(), (voice.part_id,))
        self.core.rotating.turn(voice.part_id, voice.md5, [0], TURN_LEFT)
        self.core.rename_voice(self.voice(1).part_id, "高胡")
        self.assertEqual((self.voice(1).name, self.voice().md5), ("高胡", voice.md5))
        self.assertEqual((self.core.rotating.take_lost(), self.core.rotating.take_lost()), ((voice.part_id,), ()))  # 說一次就好


class TestCutting(CoreTestCase):
    """切譜與旋轉"""

    def setUp(self):
        super().setUp()
        folder = self.folder("望春風", "01-望春風-梆笛.pdf", "02-望春風-二胡.pdf")
        combined = numbered_pdf(os.path.join(self.outside, "合併譜.pdf"), "ALL", pages=4)
        self.core = core = self.open()
        self.piece_id = core.import_piece(replace(read_as_one(core, [folder]).chosen(), combined=(combined,)))
        piece = core.view.piece(self.piece_id)
        self.combined, self.voices = piece.combined[0], piece.voices

    def cut(self):
        """第 1、2 頁給梆笛，第 3、4 頁給二胡"""
        draft = self.core.cuts.open(self.combined.part_id, 4)
        cutting = draft.cutting.with_voice(0, self.voices[0].part_id).toggled(2).with_voice(2, self.voices[1].part_id)
        return replace(draft, cutting=cutting)

    def test_a_turned_combined_score_is_cut_turned(self):
        self.core.rotating.turn(self.combined.part_id, self.combined.md5, [0, 2, 3], TURN_LEFT)
        self.core.rotating.save()
        self.core.take_cut(self.cut())
        found = []
        for voice in self.core.view.piece(self.piece_id).voices:
            with pymupdf.open(self.core.score_path(voice.md5)) as doc:
                found.append([page.rotation for page in doc])
        self.assertEqual(found, [[270, 0], [270, 270]])

    def test_turned_and_cut_before_it_is_saved_it_is_still_cut_turned(self):
        """切好了、收下之前轉的還沒存：切出來的也是轉好的"""
        draft = self.cut()
        self.core.rotating.turn(self.combined.part_id, self.combined.md5, [0, 2], TURN_LEFT)
        self.core.take_cut(draft)
        found = []
        for voice in self.core.view.piece(self.piece_id).voices:
            with pymupdf.open(self.core.score_path(voice.md5)) as doc:
                found.append([page.rotation for page in doc])
        self.assertEqual(found, [[270, 0], [270, 0]])
        self.assertFalse(self.core.view.piece(self.piece_id).combined)

    def test_half_cut_then_turned_the_cutting_goes_on(self):
        draft = self.cut()
        self.core.cuts.keep(draft)
        self.core.rotating.turn(self.combined.part_id, self.combined.md5, [0], TURN_LEFT)
        self.core.rotating.save()
        for core in (self.core, self.open()):
            self.assertTrue(core.cuts.is_started(self.combined.part_id))
            self.assertEqual(core.cuts.open(self.combined.part_id, 4).cutting, draft.cutting)

    def test_a_turned_part_is_kept_when_cut_again(self):
        self.core.take_cut(self.cut())
        voice = self.core.view.piece(self.piece_id).voices[0]
        self.core.rotating.turn(voice.part_id, voice.md5, [0], TURN_LEFT)
        self.core.rotating.save()
        turned = self.core.view.piece(self.piece_id).voices[0].md5
        self.core.take_cut(self.core.cuts.open(self.voices[1].part_id, 4))
        self.assertEqual(self.core.view.piece(self.piece_id).voices[0].md5, turned)


class NoRoomForScores(FileService):
    """磁碟快滿了：放得下 catalog.json，放不下譜"""

    is_full = False

    def write_bytes(self, path, content) -> None:
        """譜放不下"""
        if self.is_full:
            raise OSError(errno.ENOSPC, os.strerror(errno.ENOSPC))
        super().write_bytes(path, content)


class TestSending(GoogleCoreTestCase):
    """送到 Drive 的是轉好的，傳一次"""

    def setUp(self):
        super().setUp()
        self.core = self.started()
        folder = self.folder("秦兵馬俑", "01-秦兵馬俑-梆笛.pdf", "02-秦兵馬俑-二胡.pdf")
        self.piece_id = self.import_into(self.core, folder)
        self.jobs.advance(60)

    def voice(self, core=None):
        """梆笛"""
        return (core or self.core).view.piece(self.piece_id).voices[0]

    def turn(self, angle=TURN_LEFT, core=None):
        """按一下"""
        core = core or self.core
        core.rotating.turn(self.voice(core).part_id, self.voice(core).md5, [0], angle)

    def file(self):
        """Drive 上的那個檔"""
        return self.google.drive.file(self.kept(self.core).rows[SHEET_PARTS][self.voice().part_id]["drive_file_id"])

    def test_drive_gets_the_turned_one_once_in_the_same_file(self):
        before, first = self.kept(self.core).rows[SHEET_PARTS][self.voice().part_id]["drive_file_id"], self.file().md5
        self.turn()
        self.turn()
        self.assertEqual((self.core.status.unsent, self.core.status.kind), (1, StatusKind.UPLOADING))  # 沒傳完時不說傳好了
        self.jobs.advance(60)
        self.assertEqual(self.file().md5, first)
        self.core.rotating.save()
        self.jobs.advance(60)
        self.assertEqual(self.core.status.kind, StatusKind.COMPLETE)
        self.assertEqual(self.kept(self.core).rows[SHEET_PARTS][self.voice().part_id]["drive_file_id"], before)
        self.assertEqual(self.file().md5, self.voice().md5)
        self.assertEqual(self.voice(self.started("另一台")).md5, self.voice().md5)

    def test_closing_sends_what_was_turned(self):
        self.turn()
        self.core.send_now()
        self.jobs.advance(1)
        self.assertEqual(self.file().md5, self.voice().md5)
        self.assertEqual(self.core.rotating.waiting, "")

    def olds(self) -> int:
        """梆笛有幾份以前的譜"""
        return len(self.core.old_scores(self.voice().part_id))

    def test_what_others_change_elsewhere_does_not_split_it(self):
        """人連續轉的時候，別台改別首的一格、改這個聲部的人數、換別份的譜，都不打斷；最後是一份以前的譜"""
        other, before = self.started("另一台"), self.olds()
        another = next(entry.id for entry in other.view.pieces if entry.id != self.piece_id)
        for name, change in (
            ("別首的一格", lambda: self.edit(other, SHEET_PIECES, another, notes="改過")),
            ("這個聲部的人數", lambda: other.set_headcount(self.voice().part_id, Headcount(2, 4))),
            ("別份的譜", lambda: self.replace_score(
                other, other.view.piece(self.piece_id).voices[1].part_id, numbered_pdf(os.path.join(self.outside, "新的.pdf"), "NEW"),
            )),
        ):
            with self.subTest(name=name):
                self.turn()
                change()
                self.jobs.advance(60)
                self.core.look()
                self.jobs.advance(60)
                self.assertEqual((self.core.rotating.waiting, self.olds()), (self.voice().part_id, before))
        self.assertEqual(self.core.view.piece(self.piece_id).voices[0].headcount, Headcount(2, 4))
        self.core.rotating.save()
        self.assertEqual(self.olds(), before + 1)
        self.jobs.advance(60)
        self.assertEqual((self.core.elsewhere.to_choose, self.file().md5), ((), self.voice().md5))

    def test_sending_the_one_before_does_not_split_it(self):
        """轉好一次、正在送的時候接著轉同一份：送完、讀回來都不打斷"""
        before = self.olds()
        self.turn()
        self.core.rotating.save()
        for _time in range(2):
            self.turn()
            self.jobs.advance(20)
            self.core.look()
            self.jobs.advance(20)
        self.assertEqual((self.core.rotating.angles(self.voice().part_id), self.olds()), ({0: 180}, before + 1))
        self.core.rotating.save()
        self.jobs.advance(60)
        self.assertEqual((self.olds(), self.file().md5), (before + 2, self.voice().md5))

    def test_another_computer_deleted_the_voice_meanwhile_the_person_chooses(self):
        """轉到一半，別台刪掉了那個聲部：轉的不會無聲不見"""
        other = self.started("另一台")
        self.turn()
        other.remove_voice(self.voice().part_id)
        self.jobs.advance(60)
        self.core.look()
        self.jobs.advance(60)
        self.assertEqual((len(self.core.elsewhere.to_choose), self.core.rotating.waiting), (1, ""))

    def test_another_computer_replaced_it_when_the_turned_one_has_no_room(self):
        """磁碟放不下轉好的，這時別台換了同一份：說寫不進這台電腦，轉的留著；清出空間後照常問人"""
        files = NoRoomForScores()
        self.core, other = self.started("這台", files), self.started("另一台")
        self.turn()
        files.is_full = True
        self.replace_score(other, self.voice().part_id, numbered_pdf(os.path.join(self.outside, "新的.pdf"), "NEW"))
        self.jobs.advance(60)
        self.core.look()
        self.jobs.advance(60)
        self.assertEqual((self.core.rotating.angles(self.voice().part_id), self.core.status.kind), ({0: 270}, StatusKind.FULL))
        files.is_full = False
        self.core.start()
        self.jobs.advance(60)
        self.assertEqual((len(self.core.elsewhere.to_choose), self.core.rotating.waiting), (1, ""))

    def test_another_computer_replaced_it_meanwhile_the_person_chooses(self):
        """轉到一半，別台換了同一份：兩份都留著讓人選，不是無聲蓋掉哪一份"""
        other = self.started("另一台")
        self.turn()
        self.replace_score(other, self.voice().part_id, os.path.join(self.folder("新的譜", "新的.pdf"), "新的.pdf"))
        self.jobs.advance(60)
        self.core.look()
        self.jobs.advance(60)
        self.assertEqual(len(self.core.elsewhere.to_choose), 1)


if __name__ == "__main__":
    unittest.main()
