# -*- coding: utf-8 -*-
"""
旋轉的測試：按一下就看得到、當掉不會白做，停手才存成一份；存好的換到 Drive、切譜都是轉好的
"""
import os
import sys
import tempfile
import threading
import unittest
from dataclasses import replace

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

import pymupdf

from core.catalog_constants import SHEET_PARTS
from core.catalog_status import StatusKind
from core.score_turns import TURN_LEFT, TURN_RIGHT
from core.voice_edits import NotThere
from services.pdf_service import turned_pdf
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
        self.core.rotating.turn(voice.part_id, voice.md5, [0], TURN_LEFT)
        self.core.rename_voice(self.voice(1).part_id, "高胡")
        self.assertEqual((self.voice(1).name, self.voice().md5), ("高胡", voice.md5))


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
