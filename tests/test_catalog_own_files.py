# -*- coding: utf-8 -*-
"""
不在譜庫資料夾裡的 Drive 檔是人自己的：刪除、換譜、拿回來都不動它；泠靈自己的照樣丟、照樣換
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core.catalog_constants import SHEET_EDITIONS, SHEET_MOVEMENTS, SHEET_PARTS, SHEET_PARTS_PAGE
from core.catalog_status import StatusKind
from tests.catalog_core_case import GoogleCoreTestCase, add_places
from tests.test_catalog_thrown import ThrownCase

FILE_URL = "https://drive.google.com/file/d/{}/view"


class OwnFilesCase(ThrownCase, GoogleCoreTestCase):
    """「將進酒」都傳好了"""

    def setUp(self):
        super().setUp()
        self.core = self.started("甲")
        self.piece = self.piece_in(self.core)
        self.jobs.advance(60)
        self.voice = self.piece.voices[0]

    def file_of(self, part_id: str = "") -> str:
        """試算表上一個分譜登記的 Drive 檔；省略時是第一個聲部的"""
        return self.row_of(SHEET_PARTS, id=part_id or self.voice.part_id)["drive_file_id"]

    def settle(self) -> None:
        """做完，兩邊一樣"""
        self.jobs.advance(60)
        self.assertEqual((self.core.status.kind, self.core.status.unsent), (StatusKind.COMPLETE, 0), self.core.status)
        self.assert_same_as_google(self.core)

    def moved_out(self) -> str:
        """泠靈傳的檔被人搬到自己的資料夾"""
        file_id = self.file_of()
        self.google.drive.move(file_id, self.google.drive.add_folder("我的譜"))
        return file_id

    def pasted(self) -> str:
        """人在試算表上貼了自己資料夾裡的檔"""
        with open(self.new_score("bowing"), "rb") as f:
            file_id = self.google.drive.add_file("弓法.pdf", self.google.drive.add_folder("我的譜"), f.read())
        return self.paste(file_id)

    def paste(self, file_id: str) -> str:
        """在試算表上，第一個聲部的分譜貼上一個檔的連結"""
        rows = self.sheets.rows(SHEET_PARTS_PAGE)
        number = next(number for number, row in enumerate(rows, start=1) if self.voice.part_id in map(str, row))
        url = FILE_URL.format(file_id)
        self.sheets.type_link(SHEET_PARTS_PAGE, self.sheets.cell_of(SHEET_PARTS_PAGE, "分譜", number), url, url)
        self.sheets.touch()
        self.core.look()
        self.settle()
        self.assertEqual(self.file_of(), file_id)
        return file_id


class TestTheirs(OwnFilesCase):
    """人自己的檔"""

    def test_deleting_and_taking_back_only_changes_what_is_registered(self):
        for name in ("moved_out", "pasted"):
            for action, target in (
                ("drop_score", lambda: self.voice.part_id), ("remove_voice", lambda: self.voice.part_id),
                ("remove_piece", lambda: self.piece.id),
            ):
                with self.subTest(name=name, action=action):
                    self.doCleanups()
                    self.setUp()
                    file_id = getattr(self, name)()
                    before = self.google.drive.file(file_id)
                    getattr(self.core, action)(target())
                    self.settle()
                    self.assertEqual(self.google.drive.file(file_id), before)
                    self.core.take_back(self.core.thrown[0].mark)
                    self.settle()
                    self.assertEqual((self.google.drive.file(file_id), self.file_of()), (before, file_id))

    def test_replacing_uploads_another_file_and_says_so(self):
        for name in ("moved_out", "pasted"):
            with self.subTest(name=name):
                self.doCleanups()
                self.setUp()
                file_id = getattr(self, name)()
                before = self.google.drive.file(file_id)
                old = self.core.view.piece(self.piece.id).voices[0].md5
                self.core.put_score(self.piece.id, "", self.voice.part_id, self.new_score())
                self.settle()
                now = self.core.view.piece(self.piece.id).voices[0].md5
                self.assertEqual(self.google.drive.file(file_id), before)
                self.assertNotEqual(self.file_of(), file_id)
                self.assertEqual(self.google.drive.file(self.file_of()).md5, now)
                self.assertTrue(self.drive_path(self.file_of()).startswith("樂譜/將進酒/"), self.drive_path(self.file_of()))
                self.assertEqual([place.part_id for place in self.core.take_relinked()], [self.voice.part_id])
                self.assertEqual(self.core.take_relinked(), (), "只說一次")
                self.core.undo()
                self.settle()
                self.assertEqual(self.core.view.piece(self.piece.id).voices[0].md5, old)
                self.assertEqual(self.google.drive.file(self.file_of()).md5, old)
                self.assertEqual(self.google.drive.file(file_id), before)

    def test_putting_a_score_where_theirs_was_removed_uploads_another(self):
        """刪掉人的那一份之後放上別的：不接回人的檔、不換它的內容"""
        file_id = self.moved_out()
        before = self.google.drive.file(file_id)
        self.core.drop_score(self.voice.part_id)
        self.settle()
        self.core.put_score(self.piece.id, "", self.voice.part_id, self.new_score())
        self.settle()
        self.assertEqual(self.google.drive.file(file_id), before)
        self.assertNotEqual(self.file_of(), file_id)

    def test_one_they_threw_away_themselves_stays_in_the_trash(self):
        """人自己丟掉的，拿回來時不從垃圾桶拿出來，另外傳一份"""
        file_id = self.moved_out()
        self.core.drop_score(self.voice.part_id)
        self.settle()
        self.google.drive.trash(file_id)
        self.core.take_back(self.core.thrown[0].mark)
        self.settle()
        self.assertTrue(self.google.drive.is_trashed(file_id))
        self.assertEqual(self.google.drive.file(self.file_of()).md5, self.voice.md5)

    def test_a_folder_of_theirs_registered_as_the_edition_is_left_alone(self):
        edition = self.piece.edition_id
        made = self.google.drive.add_folder("我的將進酒")
        files = [self.file_of(part.part_id) for part in (self.piece.score, *self.piece.voices)]
        for file_id in files:
            self.google.drive.move(file_id, made)
        self.edit(self.core, SHEET_EDITIONS, edition, drive_folder_id=made)
        self.settle()
        self.core.remove_piece(self.piece.id)
        self.settle()
        self.assertEqual([file_id for file_id in (made, *files) if self.google.drive.is_trashed(file_id)], [])


class TestOurs(OwnFilesCase):
    """泠靈自己的"""

    def test_what_was_just_removed_is_still_ours(self):
        """版本、樂章、整首剛刪掉，資料夾已經沒有登記；舊的泠靈直接放在根資料夾的也是"""
        for name in ("子資料夾", "根資料夾"):
            for action in ("remove_edition", "remove_movement", "remove_piece"):
                with self.subTest(name=name, action=action):
                    self.doCleanups()
                    self.setUp()
                    self.core._change(lambda edits: add_places(edits, self.piece.id))
                    self.settle()
                    edition, movement = self.piece.edition_id, next(iter(
                        row["id"] for row in self.rows_of(SHEET_MOVEMENTS) if row["piece_id"] == self.piece.id
                    ))
                    folder = self.row_of(SHEET_EDITIONS, id=edition)["drive_folder_id"]
                    if name == "根資料夾":
                        self.google.drive.move(folder, self.released.root)
                    before = {
                        row["drive_file_id"] for row in self.rows_of(SHEET_PARTS)
                        if self.row_of(SHEET_EDITIONS, id=row["edition_id"])["piece_id"] == self.piece.id
                    }
                    getattr(self.core, action)({
                        "remove_edition": edition, "remove_movement": movement, "remove_piece": self.piece.id,
                    }[action])
                    self.settle()
                    left = {row["drive_file_id"] for row in self.rows_of(SHEET_PARTS)}
                    self.assertTrue(before - left)
                    self.assertEqual({file_id for file_id in before if self.google.drive.is_trashed(file_id)}, before - left)
                    self.assert_trash_is_right()

class TestEmptyFolders(OwnFilesCase):
    """泠靈替樂章、曲目建的資料夾：裡面的都丟了也一起丟，拿回來時一起回來"""

    def setUp(self):
        super().setUp()
        self.core._change(lambda edits: add_places(edits, self.piece.id))
        self.settle()
        self.movement = next(row["id"] for row in self.rows_of(SHEET_MOVEMENTS) if row["piece_id"] == self.piece.id)

    def folders(self) -> set:
        """這一首的資料夾，不在垃圾桶裡的"""
        paths = {self.drive_path(each.id) for each in self.google.drive.everything() if each.is_folder and not each.trashed}
        return {path.removeprefix("樂譜/") for path in paths if path.startswith("樂譜/將進酒")}

    def test_they_go_with_what_was_in_them(self):
        before = self.folders()
        self.assertEqual(len([path for path in before if path.endswith("Ⅰ 水鄉綠野")]), 2)
        self.core.remove_movement(self.movement)
        self.settle()
        self.assertEqual(self.folders(), {path for path in before if not path.endswith("Ⅰ 水鄉綠野")})
        self.core.remove_piece(self.piece.id)
        self.settle()
        self.assertEqual(self.folders(), set())
        for _number in range(2):
            self.core.take_back(self.core.thrown[0].mark)
            self.settle()
        self.assertEqual(self.folders(), before)
        self.assert_trash_is_right()

    def test_the_one_who_throws_away_the_last_file_throws_the_folder_away(self):
        """甲刪掉樂章時，資料夾裡還有乙剛傳上去、試算表還不知道的一份；乙選了跟著刪，空的資料夾由乙丟"""
        other = self.started("乙")
        self.jobs.advance(60)
        before = {each.id for each in self.google.drive.everything()}
        other.put_score(self.piece.id, self.movement, other.add_voice(self.piece.id, self.movement, "中胡"), self.new_score())
        while not (new := [each for each in self.google.drive.everything() if each.id not in before and each.md5]):
            self.jobs.step() if self.jobs.busy else other.send_now()
        other.stop()
        folder, = new[0].parents
        self.core.remove_movement(self.movement)
        self.settle()
        self.assertFalse(self.google.drive.is_trashed(folder), "裡面還有乙的")
        other = self.computer("乙")
        other.start()
        self.jobs.advance(60)
        for asked in other.elsewhere.to_choose:
            other.choose(asked, 1)
        self.jobs.advance(60)
        self.assertEqual([self.google.drive.is_trashed(each) for each in (new[0].id, folder)], [True, True])

    def test_one_people_put_something_in_or_made_stays(self):
        """樂章的子資料夾裡有人放的檔；譜被人搬進他自己建的資料夾"""
        first, second = [
            row["drive_file_id"] for row in self.rows_of(SHEET_PARTS) if row["movement_id"] == self.movement
        ]
        holding = self.google.drive.file(first).parents[0]
        self.google.drive.add_file("弓法.pdf", holding, b"theirs")
        made = self.google.drive.add_folder("備份", self.google.drive.file(second).parents[0])
        self.google.drive.move(second, made)
        self.core.remove_movement(self.movement)
        self.settle()
        self.assertEqual([self.google.drive.is_trashed(each) for each in (first, second, holding, made)], [True, True, False, False])


class TestShared(OwnFilesCase):
    """兩個聲部登記同一個 Drive 檔：舊的泠靈、或人在試算表上貼了同一個連結"""

    def setUp(self):
        super().setUp()
        self.other = self.piece.voices[1]
        self.shared = self.file_of(self.other.part_id)
        self.paste(self.shared)
        self.assertEqual((self.file_of(), self.md5_of(0)), (self.shared, self.other.md5))

    def md5_of(self, number: int) -> str:
        """第幾個聲部現在的內容"""
        return self.core.view.piece(self.piece.id).voices[number].md5

    def assert_other_is_left_alone(self):
        """另一個聲部的檔、內容都沒有動"""
        self.assertEqual((self.file_of(self.other.part_id), self.md5_of(1)), (self.shared, self.other.md5))
        self.assertEqual(self.google.drive.file(self.shared).md5, self.other.md5)

    def test_replacing_one_uploads_another_file(self):
        self.core.put_score(self.piece.id, "", self.voice.part_id, self.new_score())
        self.settle()
        self.assert_other_is_left_alone()
        self.assertNotEqual(self.file_of(), self.shared)
        self.assertEqual(self.google.drive.file(self.file_of()).md5, self.md5_of(0))
        self.assertEqual([place.part_id for place in self.core.take_relinked()], [self.voice.part_id])
        self.core.undo()
        self.settle()
        self.assert_other_is_left_alone()
        self.assertEqual((self.md5_of(0), self.google.drive.file(self.file_of()).md5), (self.other.md5, self.other.md5))

    def test_deleting_one_and_undoing(self):
        for action in ("drop_score", "remove_voice"):
            with self.subTest(action=action):
                getattr(self.core, action)(self.voice.part_id)
                self.settle()
                self.assertFalse(self.google.drive.is_trashed(self.shared))
                self.core.undo()
                self.settle()
                self.assert_other_is_left_alone()
                self.assertEqual((self.file_of(), self.md5_of(0)), (self.shared, self.other.md5))

    def test_deleting_both_and_taking_both_back(self):
        self.core.drop_score(self.voice.part_id)
        self.core.drop_score(self.other.part_id)
        self.settle()
        self.assertTrue(self.google.drive.is_trashed(self.shared))
        for entry in self.core.thrown[:2]:
            self.core.take_back(entry.mark)
            self.settle()
        self.assert_other_is_left_alone()
        self.assertEqual(self.md5_of(0), self.other.md5)

    def test_put_back_after_its_file_went_to_another_voice(self):
        """甲刪掉一份；乙拿回來、給了別的聲部；甲再復原：不會搶別的聲部的檔，也不會一直重傳"""
        self.core.put_score(self.piece.id, "", self.voice.part_id, self.new_score())
        self.settle()
        here, there = self.voice.part_id, self.other.part_id
        second = self.started("乙")
        self.jobs.advance(60)
        self.core.drop_score(here)
        self.settle()
        second.look()
        self.jobs.advance(60)
        second.take_back(second.thrown[0].mark)
        second.drop_score(there)
        second.swap_scores(here, there)
        self.jobs.advance(60)
        self.core.look()
        self.settle()
        self.core.undo()
        self.settle()
        files = [self.google.drive.file(self.file_of(part_id)) for part_id in (here, there)]
        self.assertEqual([file.md5 for file in files], [self.md5_of(0), self.md5_of(1)])
        self.assertEqual([file.trashed for file in files], [False, False])


if __name__ == "__main__":
    unittest.main()
