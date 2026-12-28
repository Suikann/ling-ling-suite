# -*- coding: utf-8 -*-
"""
不在譜庫資料夾裡的 Drive 檔是人自己的：刪除、換譜、拿回來都不動它；泠靈自己的照樣丟、照樣換
"""
import itertools
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core.catalog_constants import SHEET_EDITIONS, SHEET_MOVEMENTS, SHEET_PARTS, SHEET_PARTS_PAGE
from core.catalog_errors import CatalogErrorKind
from core.catalog_status import StatusKind, Why
from core.movement_folders import COLUMN
from core.piece_info import InfoField
from tests.catalog_core_case import GoogleCoreTestCase, add_places
from tests.synthetic_pdfs import numbered_pdf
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

    def moved_to_root(self) -> str:
        """泠靈傳的檔被人搬到根資料夾，散著放"""
        file_id = self.file_of()
        self.google.drive.move(file_id, self.released.root)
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
        for name in ("moved_out", "moved_to_root", "pasted"):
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
        for name in ("moved_out", "moved_to_root", "pasted"):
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

    def test_undoing_a_replacement_that_was_moved_out_before_it_was_written_down(self):
        """換好了、還沒寫進試算表，人就把檔搬走（有時候接著丟掉），這時復原：留著復原之後的，不當成別處換過"""
        for is_thrown in (False, True):
            with self.subTest(is_thrown=is_thrown):
                self.doCleanups()
                self.setUp()
                file_id, old = self.file_of(), self.voice.md5
                self.core.put_score(self.piece.id, "", self.voice.part_id, self.new_score())
                while self.google.drive.file(file_id).md5 == old:
                    self.assertTrue(self.jobs.one_more())
                self.assertEqual(self.row_of(SHEET_PARTS, id=self.voice.part_id)["md5"], old)
                self.google.drive.move(file_id, self.google.drive.add_folder("我的譜"))
                if is_thrown:
                    self.google.drive.trash(file_id)
                theirs = self.outside_library()
                self.core.undo()
                self.settle()
                self.assertEqual(self.core.view.piece(self.piece.id).voices[0].md5, old)
                self.assertEqual(self.google.drive.file(self.file_of()).md5, old)
                self.assert_theirs_unchanged(theirs)

    def test_what_was_put_in_it_just_before_it_was_moved_away_is_not_taken_for_theirs(self):
        """換過的已經到了 Drive、試算表還沒寫，人把檔搬走，這台又換一次：另外傳一個，不把自己剛放進去的當成別處換的來問"""
        file_id = self.file_of()
        self.core.put_score(self.piece.id, "", self.voice.part_id, self.new_score("first"))
        first = self.core.view.piece(self.piece.id).voices[0].md5
        self.jobs.advance(1)
        self.assertEqual(self.google.drive.file(file_id).md5, first)
        self.assertNotEqual(self.row_of(SHEET_PARTS, id=self.voice.part_id)["md5"], first)
        self.moved_out()
        self.core.put_score(self.piece.id, "", self.voice.part_id, self.new_score("second"))
        self.settle()
        self.assertEqual(self.core.elsewhere.to_choose, ())
        self.assertEqual(self.google.drive.file(file_id).md5, first)
        self.assertEqual(self.google.drive.file(self.file_of()).md5, self.core.view.piece(self.piece.id).voices[0].md5)

    def test_taking_the_old_one_back_after_it_was_moved_away_stays_taken_back(self):
        """換過的已經到了 Drive、試算表還沒寫，這台又拿回原本的，人把檔搬走：拿回的跟試算表上的一樣，看起來像沒有改過，也不能默默
        變回新的那一份"""
        for back in ("take_back", "undo"):
            with self.subTest(back=back):
                self.doCleanups()
                self.setUp()
                old = self.core.view.piece(self.piece.id).voices[0].md5
                self.core.put_score(self.piece.id, "", self.voice.part_id, self.new_score("first"))
                self.jobs.advance(1)
                self.assertNotEqual(self.google.drive.file(self.file_of()).md5, old)
                file_id = self.moved_out()
                if back == "undo":
                    self.core.undo()
                else:
                    self.core.take_back(self.core.thrown[0].mark)
                self.settle()
                self.look_again()
                self.assertEqual(self.core.view.piece(self.piece.id).voices[0].md5, old, "人選的不見了")
                self.assertNotEqual(self.file_of(), file_id)
                self.assertEqual(self.google.drive.file(self.file_of()).md5, old)

    def look_again(self) -> None:
        """再讀一次整份：登記的檔現在在 Drive 上是什麼內容"""
        self.core.start()
        self.settle()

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


class TestFolderMovedOut(OwnFilesCase):
    """版本、樂章的資料夾被人搬出譜庫：跟被刪掉一樣，要放新的譜時在譜庫裡重建一個、改登記新的"""

    def setUp(self):
        super().setUp()
        self.core._change(lambda edits: add_places(edits, self.piece.id))
        self.settle()
        self.edition = self.piece.edition_id
        self.part, self.movement = next(
            (row["id"], row["movement_id"]) for row in self.rows_of(SHEET_PARTS) if row["edition_id"] == self.edition and row["movement_id"]
        )

    def home(self) -> str:
        """版本登記的資料夾"""
        return self.row_of(SHEET_EDITIONS, id=self.edition)["drive_folder_id"]

    def taken_away(self, folder_id: str, is_thrown: bool, reopens: bool) -> None:
        """人把資料夾搬走；reopens 時泠靈那時沒有開著"""
        if reopens:
            self.core.stop()
        self.google.drive.move(folder_id, self.google.drive.add_folder("我的譜"))
        if is_thrown:
            self.google.drive.trash(folder_id)
        self.theirs = self.outside_library()
        if reopens:
            self.core = self.started("甲")

    def test_what_is_put_afterwards_goes_to_a_new_folder(self):
        for is_movement in (False, True):
            for is_thrown in (False, True):
                for reopens in (False, True):
                    with self.subTest(is_movement=is_movement, is_thrown=is_thrown, reopens=reopens):
                        self.doCleanups()
                        self.setUp()
                        moved = self.google.drive.file(self.file_of(self.part)).parents[0] if is_movement else self.home()
                        before = {row["id"]: row["drive_file_id"] for row in self.rows_of(SHEET_PARTS)}
                        self.taken_away(moved, is_thrown, reopens)
                        self.core.put_score(self.piece.id, self.movement, self.part, self.new_score())
                        if not is_movement:
                            self.core.put_score(self.piece.id, "", self.voice.part_id, self.new_score("another"))
                        self.settle()
                        self.assert_theirs_unchanged(self.theirs)
                        put = {self.part} if is_movement else {self.part, self.voice.part_id}
                        after = {row["id"]: row["drive_file_id"] for row in self.rows_of(SHEET_PARTS)}
                        self.assertEqual({part_id for part_id in after if after[part_id] != before[part_id]}, put, "其他的照舊登記")
                        folder = self.google.drive.file(self.file_of(self.part)).parents[0]
                        self.assertTrue(self.is_in_library(self.home()) and self.is_in_library(folder))
                        self.assertEqual((moved in (self.home(), folder), self.google.drive.file(folder).parents), (False, (self.home(),)))

    def test_moved_out_just_before_a_score_is_put_where_it_belongs(self):
        """傳好了、沒收到回應，接著整首成為樂章，那一份要搬進樂章的資料夾；看過那個資料夾之後人才搬走：另外建一個"""
        piece = self.imported(self.core, self.folder("陽關三疊", "01-陽關三疊-梆笛.pdf"))
        drive = self.google.drive
        drive.fail_upload(drive._uploads + 1, CatalogErrorKind.OFFLINE, applied=True)
        while self.core.status.kind is not StatusKind.OFFLINE:
            self.assertTrue(self.jobs.one_more())
        self.core.set_info(piece.id, "", piece.edition_id, InfoField.NUMBER, "1")
        upload, moved = drive.upload, []

        def upload_then_move_away(file_id, name, folder_id, content):
            """Drive 說已經有了，這時人把樂章的資料夾搬走"""
            try:
                return upload(file_id, name, folder_id, content)
            finally:
                if not moved:
                    moved.append(folder_id)
                    drive.move(folder_id, drive.add_folder("我的譜"))
                    self.theirs = self.outside_library()
        drive.upload = upload_then_move_away
        self.settle()
        self.assert_theirs_unchanged(self.theirs)
        voice, = self.core.view.piece(piece.id).voices
        file = drive.file(self.file_of(voice.part_id))
        self.assertEqual((file.md5, self.is_in_library(file.id)), (voice.md5, True))
        self.assertNotIn(file.parents[0], (self.row_of(SHEET_EDITIONS, id=piece.edition_id)["drive_folder_id"], *moved))

    def test_moved_out_just_after_the_piece_folder_for_a_second_edition_was_made(self):
        """替第二個版本放上譜，要把第一個版本的資料夾搬進剛建好的曲目資料夾：看過之後人才搬走的，不管是第一個版本的，還是剛建好的那一個，
        都不改名、不搬、不放東西進去"""
        for is_home in (True, False):
            with self.subTest(is_home=is_home):
                self.doCleanups()
                self.setUp()
                piece = self.imported(self.core, self.folder("陽關三疊", "01-陽關三疊-梆笛.pdf"))
                self.settle()
                drive, made = self.google.drive, []
                home = self.row_of(SHEET_EDITIONS, id=piece.edition_id)["drive_folder_id"]
                scores, create = drive.file(home).parents[0], drive.create_folder

                def create_then_move_away(name, parent, file_id=""):
                    """曲目資料夾剛建好，人就把其中一個搬走"""
                    folder = create(name, parent, file_id)
                    if parent == scores and not made:
                        made.append(folder.id)
                        drive.move(home if is_home else folder.id, drive.add_folder("我的譜"))
                        self.theirs = self.outside_library()
                    return folder
                drive.create_folder = create_then_move_away
                edition = self.core._change(lambda edits: edits.add(SHEET_EDITIONS, {"piece_id": piece.id, "edition_label": "手抄譜"}))
                voice = self.core.add_voice(piece.id, "", "笙", edition_id=edition)
                self.core.put_score(piece.id, "", voice, self.new_score(), edition)
                self.settle()
                self.assertTrue(made)
                self.assert_theirs_unchanged(self.theirs)
                file = drive.file(self.file_of(voice))
                self.assertEqual((drive.file(file.parents[0]).name, self.is_in_library(file.id)), ("手抄譜", True))

    def test_two_computers_agree_on_the_movement_folders_afterwards(self):
        """版本的資料夾搬走了、甲重建一個：裡面的樂章資料夾也不再記著，兩台不會一個拿掉、一個放回去"""
        other = self.started("乙")
        self.taken_away(self.home(), False, False)
        self.core.put_score(self.piece.id, "", self.voice.part_id, self.new_score())
        for _time in range(3):
            for core in (other, self.core):
                core.look()
                self.settle()
        cell = self.row_of(SHEET_EDITIONS, id=self.edition)[COLUMN]
        for core in (other, self.core):
            core.start()
            self.settle()
            self.assert_same_as_google(core)
        self.assertEqual((cell, self.row_of(SHEET_EDITIONS, id=self.edition)[COLUMN]), ("", ""))
        self.assert_theirs_unchanged(self.theirs)

    def test_taking_back_a_piece_whose_folder_was_moved_out(self):
        """刪掉整首之前就被人搬走的：拿回來時照舊登記，人的那些不動"""
        self.taken_away(self.google.drive.file(self.home()).parents[0], False, True)
        self.core.remove_piece(self.piece.id)
        self.settle()
        self.core.take_back(self.core.thrown[0].mark)
        self.settle()
        self.assert_theirs_unchanged(self.theirs)


class TestWhileWaiting(OwnFilesCase):
    """達到用量上限，等著再送的時候人搬走了：等之前問到的不算數"""

    def setUp(self):
        self.while_waiting = lambda: None
        super().setUp()

    def connect(self, sheets=None):
        """等的時候做 while_waiting"""
        self.jobs.sleep = lambda _seconds: self.while_waiting()
        return super().connect(sheets)

    def test_every_request_that_has_to_wait(self):
        """刪譜、換譜、改名的每一個請求各等一次；搬走的是那一份，或整個資料夾"""
        voice = lambda: self.piece.voices[0].part_id
        for name, act in (
            ("刪譜", lambda: self.core.drop_score(voice())),
            ("換譜", lambda: self.core.put_score(self.piece.id, "", voice(), self.new_score())),
            ("改名", lambda: self.core.rename_voice(voice(), "高笛")),
        ):
            for level in ("檔", "資料夾"):
                for number in itertools.count(1):
                    with self.subTest(name=name, level=level, number=number):
                        self.doCleanups()
                        self.setUp()
                        file_id, waited = self.file_of(), []
                        moved = file_id if level == "檔" else self.google.drive.file(file_id).parents[0]

                        def move_away() -> None:
                            """等的時候人搬走"""
                            if not waited:
                                self.google.drive.move(moved, self.google.drive.add_folder("我的譜"))
                                waited.append(self.outside_library())
                        self.while_waiting = move_away
                        self.google.fail_at(self.google.requests + number, CatalogErrorKind.RATE_LIMITED)
                        act()
                        self.jobs.advance(120)
                        if not waited:
                            break
                        if not self.google.drive.file(file_id).trashed or self.acts.late:  # 等之前就丟好的不算
                            self.assert_theirs_unchanged(waited[0])
                self.assertGreater(number, 5, (name, level))


class TestTheWholeLibraryInTheTrash(OwnFilesCase):
    """整個譜庫的根資料夾在垃圾桶裡"""

    def test_what_is_outside_the_library_is_not_taken_out(self):
        """根資料夾自己被丟掉的拿回來；裝著它的、人自己的資料夾被丟掉的，不替人拿出來，登記的照舊，人拿回來之後接著做"""
        for is_theirs in (False, True):
            with self.subTest(is_theirs=is_theirs):
                self.doCleanups()
                self.setUp()
                holding = self.google.drive.add_folder("國樂社")
                self.google.drive.move(self.released.root, holding)
                thrown = holding if is_theirs else self.released.root
                self.google.drive.trash(thrown)
                file_id, before = self.file_of(), len(self.google.drive.everything())
                self.core.put_score(self.piece.id, "", self.voice.part_id, self.new_score())
                self.jobs.advance(60)
                self.assertEqual(self.google.drive.was_thrown(thrown), is_theirs)
                if is_theirs:
                    self.assertEqual([each.why for each in self.core.status.not_sent], [Why.NO_FOLDER])
                    self.google.drive._items[holding].thrown_away = False
                    self.core.start()
                self.settle()
                self.assertEqual((self.file_of(), self.google.drive.is_trashed(file_id)), (file_id, False))
                self.assertEqual(self.google.drive.file(file_id).md5, self.core.view.piece(self.piece.id).voices[0].md5)
                self.assertEqual(len(self.google.drive.everything()), before)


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


class TestBeforeItIsWritten(GoogleCoreTestCase):
    """舊版泠靈登記的譜，試算表上沒有內容指紋：換過的傳上去了，還沒寫進試算表又改了，中間人把那個檔搬到自己的資料夾"""

    def setUp(self):
        super().setUp()
        self.core = self.started()
        self.on_sheet = {row["id"]: row for row in self.rows_of(SHEET_PARTS)}
        self.part_id = next(
            part_id for part_id, row in self.kept(self.core).rows[SHEET_PARTS].items()
            if row["md5"] and row["drive_file_id"] and not self.on_sheet[part_id]["md5"]
        )
        self.file_id, self.before = self.on_sheet[self.part_id]["drive_file_id"], self.here()
        self.first = self.replace("ONE")
        while self.google.drive.file(self.file_id).md5 != self.first:
            self.jobs.step() if self.jobs.busy else self.jobs.advance(0.5)

    def here(self) -> str:
        """這台電腦上那一份的內容"""
        return self.kept(self.core).rows[SHEET_PARTS][self.part_id]["md5"]

    def replace(self, words: str) -> str:
        """換一份，回傳新的內容"""
        return self.replace_score(self.core, self.part_id, numbered_pdf(os.path.join(self.outside, f"{words}.pdf"), words))

    def moved_out_and_sent(self) -> str:
        """人把那個檔搬走，送完、再讀幾次；回傳試算表上現在登記的檔"""
        self.google.drive.move(self.file_id, self.google.drive.add_folder("我的"))
        for _time in range(3):
            self.jobs.advance(60)
            self.core.start()
        self.jobs.advance(60)
        self.assertEqual(self.core.elsewhere.to_choose, ())
        self.assertEqual(self.google.drive.file(self.file_id).md5, self.first)  # 人自己的不動
        return self.row_of(SHEET_PARTS, id=self.part_id)["drive_file_id"]

    def test_replaced_again_nobody_is_asked(self):
        second = self.replace("TWO")
        file_id = self.moved_out_and_sent()
        self.assertNotEqual(file_id, self.file_id)
        self.assertEqual((self.google.drive.file(file_id).md5, self.here()), (second, second))

    def test_undone_it_does_not_come_back(self):
        self.core.undo()
        file_id = self.moved_out_and_sent()
        self.assertEqual((self.google.drive.file(file_id).md5, self.here()), (self.before, self.before))


if __name__ == "__main__":
    unittest.main()
