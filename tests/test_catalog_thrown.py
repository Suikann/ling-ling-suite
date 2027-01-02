# -*- coding: utf-8 -*-
"""
換譜、刪除，30 天內找得回來：這台電腦、Drive 的垃圾桶與別台電腦

復原與重做在 tests/test_catalog_undo.py 與兩支亂做一通的測試，清譜檔在 tests/test_catalog_cleaning.py。
"""
import itertools
import os
import sys
import unittest
from dataclasses import replace
from datetime import timedelta

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core.catalog_constants import (
    KEPT_DAYS, SHEET_CONCERTS, SHEET_EDITIONS, SHEET_HEADERS, SHEET_LOANS, SHEET_MOVEMENTS, SHEET_OVERVIEW, SHEET_PARTS,
    SHEET_PERFORMANCES, SHEET_PERFORMANCES_PAGE, SHEET_PIECES,
)
from core.catalog_conflicts import Conflict
from core.catalog_drive_bin import with_overwritten
from core.catalog_errors import CatalogErrorKind
from core.catalog_models import DriveFile
from core.catalog_renames import ours
from core.catalog_scores import SeenContent
from core.catalog_state import CatalogState
from core.catalog_status import StatusKind
from core.catalog_strange_files import is_strange, with_contents_told
from core.catalog_unsent_scores import wanted_uploads, without_file, without_ours
from core.constants import LOCALE_ZH_TW
from core.drive_name_keys import file_key
from core.locale import phrase
from core.models import Headcount
from core.movement_folders import live_folders
from core.score_edits import OnHuaXia
from core.voice_edits import NotThere
from core.piece_info import InfoField
from services.catalog_sending import QUIET_SECONDS
from services.score_actions import Fetched, ScoreNotHere
from tests.catalog_core_case import CoreTestCase, GoogleCoreTestCase, add_places
from tests.synthetic_pdfs import numbered_pdf

VOICES = ("梆笛", "曲笛", "二胡", "高胡")
# 人直接在 Drive 換掉的問要哪一邊時，兩邊各寫在哪裡改的：沒有記是誰換的，不寫成這台電腦
FROM_DRIVE = [phrase("elsewhere.here"), phrase("elsewhere.somewhere")]


class ThrownCase:
    """匯入「將進酒」：總譜與四個聲部"""

    def piece_in(self, core):
        """匯入，回傳打開的那一首"""
        return self.imported(core, self.folder(
            "將進酒", "00-將進酒-總譜.pdf", *(f"0{number}-將進酒-{voice}.pdf" for number, voice in enumerate(VOICES, start=1)),
        ))

    def new_score(self, name: str = "new") -> str:
        """使用者電腦上的另一份譜"""
        path = os.path.join(self.outside, f"{name}.pdf")
        return path if os.path.exists(path) else numbered_pdf(path, name)

    def names(self, core, piece_id: str) -> list:
        """樂器表：聲部，缺譜的後面寫「缺」"""
        return [voice.name + ("（缺）" if voice.missing else "") for voice in core.view.piece(piece_id).voices]

    def listed(self, core) -> list:
        """「刪掉和換掉的」：（是什麼，在哪一首，是不是要先看過才換回來）"""
        return [(entry.name, entry.title, entry.is_replaced) for entry in core.thrown]


class TestHere(ThrownCase, CoreTestCase):
    """不接 Google"""

    def setUp(self):
        super().setUp()
        self.core = self.open()
        self.piece = self.piece_in(self.core)

    def voice(self, number: int):
        """樂器表現在的第幾個"""
        return self.core.view.piece(self.piece.id).voices[number]

    def test_a_replaced_score_is_kept_and_can_be_put_back(self):
        voice, old = self.voice(2), self.content(self.core, self.voice(2))
        self.core.put_score(self.piece.id, "", voice.part_id, self.new_score())
        self.assertNotEqual(self.content(self.core, self.voice(2)), old)
        self.assertEqual(self.listed(self.core), [("二胡", "將進酒", True)])
        self.core = self.open()
        entry, = self.core.old_scores(voice.part_id)
        new = self.content(self.core, self.voice(2))
        self.core.take_back(entry.mark)
        self.assertEqual(self.content(self.core, self.voice(2)), old)
        entry, = self.core.old_scores(voice.part_id)  # 換下來的那份也找得回來
        self.core.take_back(entry.mark)
        self.assertEqual(self.content(self.core, self.voice(2)), new)

    def test_a_missing_score_is_filled_in(self):
        part_id = self.core.add_voice(self.piece.id, "", "中胡")
        self.core.put_score(self.piece.id, "", part_id, self.new_score())
        self.assertEqual(self.names(self.core, self.piece.id), [*VOICES, "中胡"])
        self.assertEqual(self.core.thrown, ())

    def test_the_first_full_score_is_filled_in(self):
        piece = self.imported(self.core, self.folder("望春風", "01-望春風-梆笛.pdf"))
        self.assertTrue(piece.score.missing)
        part_id = self.core.put_score(piece.id, "", piece.score.part_id, self.new_score())
        now = self.core.view.piece(piece.id)
        self.assertEqual((now.score.part_id, now.score.missing, now.missing), (part_id, False, 0))

    def test_deleting_a_score_keeps_the_voice(self):
        voice, old = self.voice(1), self.content(self.core, self.voice(1))
        self.core.drop_score(voice.part_id)
        self.assertEqual(self.names(self.core, self.piece.id), ["梆笛", "曲笛（缺）", "二胡", "高胡"])
        self.assertEqual(self.listed(self.core), [("曲笛", "將進酒", False)])
        self.core.take_back(self.core.thrown[0].mark)
        self.assertEqual((self.names(self.core, self.piece.id), self.content(self.core, self.voice(1))), ([*VOICES], old))
        self.assertEqual(self.core.thrown, ())

    def test_deleting_a_voice_takes_its_score_along(self):
        voice, old = self.voice(1), self.content(self.core, self.voice(1))
        self.core.set_headcount(voice.part_id, Headcount(2))
        self.core.remove_voice(voice.part_id)
        self.assertEqual(self.names(self.core, self.piece.id), ["梆笛", "二胡", "高胡"])
        # 之後又改了別的：拿回來時留著，還是回到原本的位置
        self.core.rename_voice(self.voice(1).part_id, "中胡")
        self.core.add_voice(self.piece.id, "", "琵琶")
        self.core.take_back(self.core.thrown[0].mark)
        self.assertEqual(self.names(self.core, self.piece.id), ["梆笛", "曲笛", "琵琶（缺）", "中胡", "高胡"])
        self.assertEqual((self.voice(1).headcount, self.content(self.core, self.voice(1))), (Headcount(2), old))

    def test_two_scores_change_places(self):
        first, second = (self.content(self.core, self.voice(number)) for number in (0, 3))
        self.core.swap_scores(self.voice(0).part_id, self.voice(3).part_id)
        self.assertEqual([self.content(self.core, self.voice(number)) for number in (0, 3)], [second, first])
        self.assertEqual(self.core.thrown, (), "兩份都還在譜庫裡")
        self.core.drop_score(self.voice(3).part_id)
        self.core.swap_scores(self.voice(3).part_id, self.voice(0).part_id)
        self.assertEqual(self.names(self.core, self.piece.id), ["梆笛（缺）", "曲笛", "二胡", "高胡"])
        self.assertEqual(self.content(self.core, self.voice(3)), second)

    def test_a_whole_piece_comes_back_where_it_was(self):
        before, last = self.shown(self.core), self.imported(self.core, self.folder("望春風", "01-望春風-梆笛.pdf"))
        self.core.remove_piece(self.piece.id)
        self.assertEqual(self.listed(self.core), [("將進酒", "", False)])
        self.core.take_back(self.core.thrown[0].mark)
        self.assertEqual([piece.title for piece in self.core.view.pieces], ["將進酒", "望春風"])
        self.assertEqual(self.shown(self.core)[:1], before)
        self.assertIsNotNone(self.core.view.piece(last.id))

    def test_one_movement_or_one_edition(self):
        self.core._change(lambda edits: add_places(edits, self.piece.id))
        rows = self.core._state.rows
        before = self.places()
        movement, edition = list(rows[SHEET_MOVEMENTS])[1], list(rows[SHEET_EDITIONS])[0]
        for remove, row_id, name in ((self.core.remove_movement, movement, "Ⅱ 春雨"), (self.core.remove_edition, edition, "")):
            with self.subTest(name=name):
                remove(row_id)
                self.assertEqual([piece.title for piece in self.core.view.pieces], ["將進酒"])
                self.assertEqual(self.listed(self.core)[0], (name, "將進酒", False))
                self.core.take_back(self.core.thrown[0].mark)
                self.assertEqual((self.places(), self.core.thrown), (before, ()))

    def places(self) -> list:
        """譜庫裡全部的分譜、版本與樂章，依先後，不含什麼時候改的"""
        return [
            {key: value for key, value in row.items() if not key.startswith("changed")}
            for sheet in (SHEET_PIECES, SHEET_EDITIONS, SHEET_MOVEMENTS, SHEET_PARTS) for row in self.core._state.rows[sheet].values()
        ]

    def test_taking_back_leaves_what_was_made_in_the_same_step(self):
        """一次做好幾件：刪了一首、加了一首、改了另一首，復原又重做；拿回刪掉的，另外兩件不跟著改回去"""
        other = self.imported(self.core, self.folder("春天", "01-春天-梆笛.pdf"))
        with self.core.one_step():
            self.core.remove_piece(self.piece.id)
            made = self.core.create_piece("望春風")  # 還沒有譜
            self.core.set_info(other.id, "", other.edition_id, InfoField.TITLE, "春天組曲")
        self.core.undo()
        self.core.redo()
        self.core.take_back(next(entry.mark for entry in self.core.thrown if entry.piece_id == self.piece.id))
        self.assertEqual({entry.title for entry in self.core.view.pieces}, {self.piece.title, "望春風", "春天組曲"})
        self.assertIsNotNone(self.core.view.piece(made))

    def test_it_comes_back_after_what_was_made_in_the_same_step_changed_again(self):
        """同上，另外加的那一首後來又放上譜：刪掉的那一首還列著，也真的拿得回來"""
        with self.core.one_step():
            made = self.core.create_piece("望春風")
            self.core.remove_piece(self.piece.id)
        self.core.undo()
        self.core.redo()
        self.core.add_voice(made, "", "梆笛")
        entry = next(entry for entry in self.core.thrown if entry.piece_id == self.piece.id)
        self.assertEqual(self.core.take_back(entry.mark).title, "")
        self.assertEqual({entry.title for entry in self.core.view.pieces}, {self.piece.title, "望春風"})
        self.assertEqual([voice.name for voice in self.core.view.piece(made).voices], ["梆笛"])

    def test_the_only_edition_is_not_deleted_alone(self):
        with self.assertRaises(ValueError):
            self.core.remove_edition(list(self.core._state.rows[SHEET_EDITIONS])[0])

    def test_a_voice_whose_piece_is_gone_waits_for_the_piece(self):
        self.core.remove_voice(self.voice(0).part_id)
        self.core.remove_piece(self.piece.id)
        self.assertEqual(self.listed(self.core), [("將進酒", "", False)])
        self.core.take_back(self.core.thrown[0].mark)
        self.assertEqual(self.listed(self.core), [("梆笛", "將進酒", False)])
        self.core.take_back(self.core.thrown[0].mark)
        self.assertEqual(self.names(self.core, self.piece.id), [*VOICES])

    def test_the_same_one_is_listed_once(self):
        voice = self.voice(0)
        for name in ("a", "b", "a", "b"):
            self.core.put_score(self.piece.id, "", voice.part_id, self.new_score(name))
        self.assertEqual(len(self.core.old_scores(voice.part_id)), 2)  # 原本的與 a

    def test_the_newest_is_first_even_within_a_second(self):
        for number in range(3):
            self.core.drop_score(self.voice(number).part_id)
        self.assertEqual([name for name, _title, _is_replaced in self.listed(self.core)], ["二胡", "曲笛", "梆笛"])

    def test_undoing_an_import_is_not_deleting(self):
        self.core.undo()
        self.assertEqual((self.core.view.pieces, self.core.thrown), ((), ()))

    def test_a_voice_added_beside_one_does_not_count_as_replacing_its_score(self):
        """加在旁邊時只記下它排在哪裡，譜沒有動；之後復原放上的譜，不會列成換掉的"""
        added = self.core.add_voice(self.piece.id, "", "中胡", self.voice(3).part_id)
        self.core.put_score(self.piece.id, "", added, self.new_score())
        self.core.add_voice(self.piece.id, "", "新笛", self.voice(0).part_id)
        self.assertEqual(self.core._state.thrown, ())
        for _step in range(2):
            self.core.undo()
        self.assertEqual(self.listed(self.core), [])

    def test_it_can_be_taken_back_only_once(self):
        self.core.drop_score(self.voice(0).part_id)
        mark = self.core.thrown[0].mark
        self.core.take_back(mark)
        with self.assertRaises(NotThere):
            self.core.take_back(mark)

    def test_lost_scores_come_back_as_missing(self):
        """不接 Google 時，譜檔被人刪掉了就是沒有了"""
        self.core.remove_piece(self.piece.id)
        entry, found = self.core.thrown[0], []
        os.remove(self.core.score_path(self.piece.voices[1].md5))
        self.core.bring_scores(entry.scores, found.append)
        self.assertEqual([each.md5 for each in found[0].lost], [self.piece.voices[1].md5])
        self.core.take_back(entry.mark, found[0].lost)
        self.assertEqual(self.names(self.core, self.piece.id), ["梆笛", "曲笛（缺）", "二胡", "高胡"])


class TestRecords(ThrownCase, GoogleCoreTestCase):
    """刪掉用過的曲目：演出與外借的紀錄留著"""

    def setUp(self):
        super().setUp()
        self.core = self.started()
        self.piece = self.piece_in(self.core)
        self.edition = next(
            row_id for row_id, row in self.core._state.rows[SHEET_EDITIONS].items() if row["piece_id"] == self.piece.id
        )

    def performed(self, **values: str) -> str:
        """這一首演過一次"""
        def plan(edits):
            """加一場、加一筆演出與一筆外借"""
            concert = edits.add(SHEET_CONCERTS, {"name": "春季公演", "date": "2026/03/14"})
            edits.add(SHEET_LOANS, {"edition_id": self.edition, "date": "2026/04/01", "borrower": "友團"})
            return edits.add(SHEET_PERFORMANCES, {
                "piece_id": self.piece.id, "edition_id": self.edition, "concert_id": concert, "performance_date": "2026/03/14", **values,
            })
        return self.core._change(plan)

    def page(self) -> list:
        """給人看的演出頁上，這一場的曲名"""
        self.jobs.advance(60)
        with_dates = [row for row in self.sheets.rows(SHEET_PERFORMANCES_PAGE) if "2026/03/14" in row]
        return [text for row in with_dates for text in row if "將進酒" in text]

    def test_the_performance_keeps_the_title(self):
        performance = self.performed()
        before = self.page()
        self.assertEqual(len(before), 1)
        self.core.remove_piece(self.piece.id)
        rows = self.kept(self.core).rows
        self.assertEqual(rows[SHEET_PERFORMANCES][performance]["piece_title"], "將進酒")
        self.assertEqual([row["piece_title"] for row in rows[SHEET_LOANS].values()], ["將進酒"])
        self.assertEqual(self.page(), before)
        self.core.take_back(self.core.thrown[0].mark)
        rows = self.kept(self.core).rows
        self.assertEqual((rows[SHEET_PERFORMANCES][performance]["piece_title"], self.page()), ("", before))

    def test_a_piece_still_on_huaxia_is_not_deleted(self):
        performance = self.performed(huaxia_piece_id="9f2c61d0-0000-4000-8000-000000000000")
        self.core._change(lambda edits: add_places(edits, self.piece.id))
        rows = self.core._state.rows
        movement = next(row_id for row_id, row in rows[SHEET_MOVEMENTS].items() if row["piece_id"] == self.piece.id)
        for remove, row_id in (
            (self.core.remove_piece, self.piece.id), (self.core.remove_edition, self.edition), (self.core.remove_movement, movement),
        ):
            with self.subTest(remove=remove.__name__), self.assertRaises(OnHuaXia) as raised:
                remove(row_id)
            self.assertEqual(raised.exception.concerts, ["春季公演"])
        self.edit(self.core, SHEET_PERFORMANCES, performance, huaxia_piece_id="")  # 收回了
        self.core.remove_piece(self.piece.id)


class TestOnDrive(ThrownCase, GoogleCoreTestCase):
    """Drive 上：換譜是同一個檔的新版本，刪掉的進垃圾桶，拿回來的從垃圾桶拿回來"""

    def setUp(self):
        super().setUp()
        self.core = self.started("甲")
        self.piece = self.piece_in(self.core)
        self.jobs.advance(60)

    def file_of(self, part_id: str) -> str:
        """試算表上這個分譜登記的 Drive 檔"""
        return self.row_of(SHEET_PARTS, id=part_id)["drive_file_id"]

    def settled(self, core=None) -> None:
        """做完，兩邊一樣，垃圾桶也對"""
        core = core or self.core
        self.jobs.advance(60)
        self.assertEqual((core.status.kind, core.status.unsent), (StatusKind.COMPLETE, 0), core.status)
        self.assert_same_as_google(core)
        self.assert_trash_is_right()

    def test_a_replaced_score_is_a_new_version_of_the_same_file(self):
        voice = self.piece.voices[0]
        file_id = self.file_of(voice.part_id)
        path = self.new_score()
        self.core.put_score(self.piece.id, "", voice.part_id, path)
        self.settled()
        self.assertEqual(self.file_of(voice.part_id), file_id)
        self.assertEqual(len(self.google.drive.revisions(file_id)), 2)
        with open(path, "rb") as f:
            self.assertEqual(self.google.drive.content(file_id), f.read())
        self.core.take_back(self.core.old_scores(voice.part_id)[0].mark)
        self.settled()
        self.assertEqual((self.file_of(voice.part_id), len(self.google.drive.revisions(file_id))), (file_id, 3))

    def test_undoing_a_replacement_before_the_old_one_was_downloaded(self):
        """別台放的、還沒抄下來就換掉，傳上去了又復原：回到原本那一份，不會把自己剛傳的當成別處換的"""
        other = self.started("乙")
        voice = self.piece.voices[0]
        file_id, old = self.file_of(voice.part_id), voice.md5
        os.remove(other.score_path(old))
        other._store.here.discard(old)
        other.put_score(self.piece.id, "", voice.part_id, self.new_score())
        self.settled(other)
        other.undo()
        self.settled(other)
        self.assertEqual(other.view.piece(self.piece.id).voices[0].md5, old)
        self.assertEqual(self.google.drive.file(file_id).md5, old)
        self.assertTrue(other.score_path(old))

    def test_a_folder_made_without_an_answer_is_not_left_after_the_piece_comes_back(self):
        """樂章的子資料夾其實建好了、沒收到回應，這時刪掉整首、送完又拿回來：不留下一個空的同名的"""
        movement_id = self.core._change(lambda edits: edits.add(SHEET_MOVEMENTS, {"piece_id": self.piece.id, "name": "甲段", "sort_order": "1"}))
        self.settled()
        self.google.drive.fail_create_folder(self.google.drive._folders_created + 1, CatalogErrorKind.OFFLINE, applied=True)
        self.core.put_score(self.piece.id, movement_id, "", self.new_score())
        for _job in range(200):
            if any(each.name == "甲段" for each in self.google.drive.everything()):
                break
            self.jobs.one_more()
        self.core.remove_piece(self.piece.id)
        self.settled()
        self.assertEqual([each.name for each in self.google.drive.everything() if not each.trashed and "將進酒" in self.drive_path(each.id)], [])
        self.core.undo()
        self.settled()
        folder, = (each for each in self.google.drive.everything() if each.name == "甲段" and not each.trashed)
        self.assertEqual(len(self.google.drive.children(folder.id)), 1)

    def test_deleted_ones_go_to_the_trash_and_come_back_with_the_same_link(self):
        part_id = self.piece.voices[1].part_id
        links = {voice.part_id: self.file_of(voice.part_id) for voice in self.piece.voices}
        for name, remove in (
            ("譜", lambda: self.core.drop_score(part_id)), ("聲部", lambda: self.core.remove_voice(part_id)),
            ("曲目", lambda: self.core.remove_piece(self.piece.id)),
        ):
            with self.subTest(name=name):
                remove()
                self.settled()
                self.assertTrue(self.google.drive.is_trashed(links[part_id]))
                self.core.take_back(self.core.thrown[0].mark)
                self.settled()
                self.assertEqual({voice.part_id: self.file_of(voice.part_id) for voice in self.piece.voices}, links)
                self.assertFalse(self.google.drive.is_trashed(links[part_id]))

    def test_the_folder_of_a_deleted_piece_goes_too_unless_people_put_something_there(self):
        for has_others in (False, True):
            with self.subTest(has_others=has_others):
                self.setUp()
                edition = next(row for row in self.rows_of(SHEET_EDITIONS) if row["piece_id"] == self.piece.id)
                folder = edition["drive_folder_id"]
                if has_others:
                    self.google.drive.add_file("弓法.pdf", folder, b"%PDF-")
                self.core.remove_piece(self.piece.id)
                self.settled()
                self.assertEqual(self.google.drive.is_trashed(folder), not has_others)
                self.core.take_back(self.core.thrown[0].mark)
                self.settled()
                self.assertFalse(self.google.drive.is_trashed(folder))

    def test_a_voice_added_above_a_deleted_piece_stays_in_the_table(self):
        """同一次寫入：頁上最後一首刪掉，它上面那一首的最後加了聲部"""
        for piece in self.core.view.pieces:
            if piece.id != self.piece.id:
                self.core.add_voice(piece.id, piece.movements[-1].id if piece.movements else "", "低音提琴")
        self.core.remove_piece(self.piece.id)
        self.settled()
        self.assert_tables_are_whole()

    def test_the_last_piece_can_be_deleted_too(self):
        """頁上的表格至少要有一列：全部刪掉時留一列空白，不會一直寫不進去"""
        before, pieces = self.titles_on_the_page(), [piece.id for piece in self.core.view.pieces]
        for piece_id in pieces:
            self.core.remove_piece(piece_id)
        self.settled()
        self.assertEqual(self.titles_on_the_page(), [])
        for entry in self.core.thrown:
            self.core.take_back(entry.mark)
        self.settled()
        self.assertCountEqual(self.titles_on_the_page(), before)

    def titles_on_the_page(self) -> list:
        """曲目總覽上的曲名"""
        header, *lines = self.sheets.rows(SHEET_OVERVIEW)
        place = header.index("曲名")
        return [line[place] for line in lines if len(line) > place and line[place]]

    def test_two_that_put_the_same_piece_back_do_not_lose_what_was_typed(self):
        """同一首兩台都拿回來，一台還改了它：另一台在它的每一個請求之前插隊、整個送完，各一次"""
        for number in range(1, 100):
            with self.subTest(number=number):
                self.doCleanups()
                self.setUp()
                other, cut_ins = self.started("乙"), []
                self.core.remove_piece(self.piece.id)
                self.settled()
                other.look()
                self.jobs.advance(60)
                self.core.take_back(self.core.thrown[0].mark)
                self.edit(self.core, SHEET_PIECES, self.piece.id, notes="甲寫的")

                def cut_in():
                    """乙也拿回來，送完"""
                    cut_ins.append(True)
                    other.take_back(other.thrown[0].mark)
                    other.send_now()
                    while self.jobs.busy and (other._state.sent or other.status.unsent):
                        self.jobs.step_newest()
                self.google.before_request(self.google.requests + number, cut_in)
                self.core.send_now()
                self.jobs.advance(60)
                self.assertEqual(self.core._state.rows[SHEET_PIECES][self.piece.id]["notes"], "甲寫的")
                self.assertEqual(self.row_of(SHEET_PIECES, id=self.piece.id)["notes"], "甲寫的")
            if not cut_ins:
                break
        self.assertGreater(number, 5)

    def test_what_another_computer_deleted_can_be_taken_back_here(self):
        other, voice = self.started("乙"), self.piece.voices[2]
        links, before = self.file_of(voice.part_id), self.shown(self.core)
        self.core.remove_voice(voice.part_id)
        self.settled()
        other.look()
        self.jobs.advance(60)
        self.assertEqual(self.listed(other), [("二胡", "將進酒", False)])
        other.take_back(other.thrown[0].mark)
        self.settled(other)
        self.core.look()
        self.settled()
        self.assertEqual((self.file_of(voice.part_id), self.shown(self.core), self.core.thrown), (links, before, ()))

    def test_what_another_computer_replaced_can_be_seen_here(self):
        other, voice = self.started("乙"), self.piece.voices[2]
        old = self.content(self.core, voice)
        self.core.put_score(self.piece.id, "", voice.part_id, self.new_score())
        self.settled()
        other.look()
        self.jobs.advance(60)
        entry, = other.old_scores(voice.part_id)
        other.take_back(entry.mark)
        self.settled(other)
        self.assertEqual(self.google.drive.content(self.file_of(voice.part_id)), old)

    def taken_back(self, core, mark: str):
        """向 Google 要，再拿回來；回傳要的結果"""
        found = []
        core.bring_scores(next(entry for entry in core.thrown if entry.mark == mark).scores, found.append)
        self.jobs.advance(1)
        core.take_back(mark, found[0].lost)
        return found[0]

    def without_scores(self, name: str):
        """一台還沒抄下譜的電腦：讀到譜庫目錄之後就斷線"""
        core = self.computer(name)
        core.start()
        self.jobs.step()
        core.stop()
        for folder, _folders, files in os.walk(os.path.join(self._folders[core], "files")):
            for file in files:
                os.remove(os.path.join(folder, file))
        return self.computer(name)

    def test_a_score_not_on_this_computer_is_asked_from_drive(self):
        part_id = self.piece.voices[0].part_id
        for name, throw in (
            ("垃圾桶", lambda: self.core.drop_score(part_id)),
            ("舊版本", lambda: self.core.put_score(self.piece.id, "", part_id, self.new_score())),
        ):
            with self.subTest(name=name):
                other = self.without_scores(name)
                content = self.content(self.core, self.core.view.piece(self.piece.id).voices[0])
                throw()
                self.settled()
                other.start()
                self.jobs.advance(60)
                entry = other.thrown[0]
                self.assertEqual(other.score_path(entry.scores[0].md5), "")
                self.assertEqual(self.taken_back(other, entry.mark), Fetched())
                self.settled(other)
                self.assertEqual(self.content(other, other.view.piece(self.piece.id).voices[0]), content)
                other.stop()
                self.core.look()
                self.settled()

    def test_one_that_arrives_damaged_is_not_said_to_be_lost(self):
        """抄到一半的：檔還在 Drive 上，再要一次就好，不說成沒有了"""
        other, found = self.without_scores("乙"), []
        voice = self.piece.voices[0]
        self.google.drive.corrupt_downloads(self.file_of(voice.part_id))
        self.core.remove_voice(voice.part_id)
        self.settled()
        other.start()
        self.jobs.advance(60)
        for _again in range(2):
            other.bring_scores(other.thrown[0].scores, found.append)
            self.jobs.advance(1)
            self.google.drive.mend_downloads()
        self.assertEqual(found, [Fetched(failed=CatalogErrorKind.OTHER), Fetched()])

    def test_it_says_when_drive_no_longer_has_it_either(self):
        other = self.without_scores("乙")
        voice = self.piece.voices[0]
        file_id = self.file_of(voice.part_id)
        self.core.remove_voice(voice.part_id)
        self.settled()
        self.google.drive.delete_forever(file_id)  # 有人清空了垃圾桶
        other.start()
        self.jobs.advance(60)
        fetched = self.taken_back(other, other.thrown[0].mark)
        self.assertEqual([each.file_id for each in fetched.lost], [file_id])
        self.assertEqual(self.names(other, self.piece.id), ["梆笛（缺）", "曲笛", "二胡", "高胡"])
        self.settled(other)

    def test_without_a_connection_it_says_so_instead_of_giving_up(self):
        other = self.without_scores("乙")
        self.core.drop_score(self.piece.voices[0].part_id)
        self.settled()
        other.start()
        self.jobs.advance(60)
        found, entry = [], other.thrown[0]
        self.google.fail_at(self.google.requests + 1, CatalogErrorKind.OFFLINE)
        other.bring_scores(entry.scores, found.append)
        self.jobs.step()
        other.bring_scores(entry.scores, found.append)  # 已經知道斷線了
        self.assertEqual([each.failed for each in found], [CatalogErrorKind.OFFLINE] * 2)

    def test_signed_out_it_says_to_sign_in(self):
        other = self.without_scores("乙")
        self.core.drop_score(self.piece.voices[0].part_id)
        self.settled()
        other.start()
        self.jobs.advance(60)
        found, entry = [], other.thrown[0]
        other.stop()
        other = self.computer("乙")  # 重開之後還沒登入
        other.bring_scores(entry.scores, found.append)
        self.assertEqual([each.failed for each in found], [CatalogErrorKind.SIGN_IN])

    def test_the_trash_was_emptied_but_this_computer_still_has_it(self):
        voice = self.piece.voices[3]
        old, content = self.file_of(voice.part_id), self.content(self.core, voice)
        self.core.remove_voice(voice.part_id)
        self.settled()
        self.google.drive.delete_forever(old)
        self.core.take_back(self.core.thrown[0].mark)
        self.settled()
        self.assertNotEqual(self.file_of(voice.part_id), old)
        self.assertEqual(self.google.drive.content(self.file_of(voice.part_id)), content)

    def test_people_and_other_computers_touch_the_trash_too(self):
        """刪的時候已經有人丟了、清掉了；丟了之後有人又拿出來了"""
        voice = self.piece.voices[0]
        file_id = self.file_of(voice.part_id)
        for name, touch in (
            ("丟了", lambda: self.google.drive.trash(file_id)), ("拿出來了", lambda: None),
            ("清掉了", lambda: self.google.drive.delete_forever(file_id)),
        ):
            with self.subTest(name=name):
                touch()
                self.core.drop_score(voice.part_id)
                self.jobs.advance(60)
                self.assertEqual(self.core.status.unsent, 0)
                if name == "拿出來了":
                    self.google.drive.take_out_of_trash(file_id)
                    self.jobs.advance(60)
                self.core.take_back(self.core.thrown[0].mark)
                self.settled()

    def test_put_back_elsewhere_just_before_it_is_thrown_away(self):
        """甲刪掉，試算表寫好了、還沒丟檔案就斷線；乙先拿了回來"""
        other, voice = self.started("乙"), self.piece.voices[0]
        file_id = self.file_of(voice.part_id)
        self.google.drive.fail_trash(1, CatalogErrorKind.OFFLINE)
        self.core.remove_voice(voice.part_id)
        self.jobs.advance(4)
        self.assertFalse(self.google.drive.is_trashed(file_id))
        self.core.stop()
        other.look()
        self.jobs.advance(60)
        other.take_back(other.thrown[0].mark)
        self.settled(other)
        self.core = self.computer("甲")
        self.google.drive.move_to_trash(file_id)  # 甲的那個請求晚了一步才到
        self.core.start()
        self.settled()
        self.assertEqual(self.file_of(voice.part_id), file_id)

    def not_registered_yet(self):
        """甲補上一份譜，乙讀到時還沒傳好，不知道在哪個檔；乙斷線之後甲才登記

        Returns:
            乙（斷線中）、那個聲部的編號
        """
        part_id = self.core.add_voice(self.piece.id, "", "中胡")
        self.settled()
        other = self.started("乙")
        for number in range(1, 40):  # 沒有照平常回應，試幾次就先不傳
            self.google.drive.fail_upload(number, CatalogErrorKind.OTHER)
        self.core.put_score(self.piece.id, "", part_id, self.new_score())
        while not self.row_of(SHEET_PARTS, id=part_id)["md5"]:
            self.jobs.advance(1)
        other.look()
        self.jobs.step()
        other.stop()
        self.google.drive.mend_uploads()
        self.core.start()
        self.assertEqual(other._state.rows[SHEET_PARTS][part_id]["drive_file_id"], "")
        self.settled()
        return other, part_id

    def test_a_file_registered_meanwhile_is_thrown_away_by_the_one_that_deletes_it(self):
        other, part_id = self.not_registered_yet()
        file_id = self.file_of(part_id)
        other.drop_score(part_id)
        other.start()
        self.jobs.advance(60)
        self.settled(other)
        self.assertEqual((self.file_of(part_id), self.google.drive.is_trashed(file_id)), ("", True))

    def test_what_another_computer_deletes_is_thrown_away_by_that_one(self):
        """甲刪掉、試算表上也沒有了，還沒丟就關掉：乙看到了不替它丟，甲再打開才丟"""
        other, file_id = self.started("乙"), self.file_of(self.piece.voices[0].part_id)
        self.jobs.advance(60)
        self.core.remove_voice(self.piece.voices[0].part_id)
        self.core.send_now()
        while any(row["drive_file_id"] == file_id for row in self.rows_of(SHEET_PARTS)):
            self.jobs.step()
        self.core.stop()
        other.look()
        self.jobs.advance(60)
        self.assertEqual(self.names(other, self.piece.id), ["曲笛", "二胡", "高胡"])
        self.assertEqual((self.google.drive.is_trashed(file_id), dict(self.kept(other).drive_bin)), (False, {}))
        self.core = self.computer("甲")
        self.core.start()
        self.settled()
        self.assertTrue(self.google.drive.is_trashed(file_id))

    def test_putting_a_score_where_another_computer_deleted_it_and_undoing_leaves_nothing_behind(self):
        """甲刪掉、都在垃圾桶裡了，乙還不知道，放了一份進去（檔與資料夾從垃圾桶拿回來）又復原：沒有人要的由乙再丟，不會留在 Drive 上"""
        deletes = {
            "刪掉譜": lambda part: self.core.drop_score(part["id"]), "刪聲部": lambda part: self.core.remove_voice(part["id"]),
            "刪樂章": lambda part: self.core.remove_movement(part["movement_id"]),
            "刪版本": lambda part: self.core.remove_edition(part["edition_id"]), "刪整首": lambda part: self.core.remove_piece(self.piece.id),
        }
        for (name, delete), puts, steps in itertools.product(deletes.items(), ("換掉", "刪了再放", "加一個聲部"), (1, 6)):
            with self.subTest(name, puts=puts, steps=steps):
                self.doCleanups()
                self.setUp()
                self.core._change(lambda edits: add_places(edits, self.piece.id))
                self.jobs.advance(60)
                other = self.started("乙")
                part = next(row for row in self.rows_of(SHEET_PARTS) if row["movement_id"] and row["drive_file_id"].startswith("gen-"))
                delete(part)
                self.jobs.advance(20)
                voice, before = part["id"], len(self.kept(other).steps)
                if puts == "刪了再放":
                    other.drop_score(voice)
                elif puts == "加一個聲部":
                    voice = other.add_voice(self.piece.id, part["movement_id"], "中胡", edition_id=part["edition_id"])
                other.put_score(self.piece.id, part["movement_id"], voice, self.new_score(), part["edition_id"])
                for _step in range(steps):
                    self.jobs.one_more()
                while len(self.kept(other).steps) > before:
                    other.undo()
                for core in (self.core, other) * 2:
                    core.start()
                    self.jobs.advance(60)
                for core in (self.core, other):
                    self.settled(core)
                drive, rows = self.google.drive, self.kept(self.core).rows
                used = live_folders(rows) | {row["drive_folder_id"] for row in rows[SHEET_EDITIONS].values()}
                left = [
                    self.drive_path(each.id) for each in drive.everything() if each.is_folder and each.id.startswith("gen-")
                    and not each.trashed and not drive.children(each.id) and each.id not in used
                ]
                self.assertEqual(left, [], "空的資料夾留著")

    def test_a_replacement_put_back_elsewhere_before_it_was_written_down(self):
        """甲換成新的、傳上去了，試算表還沒寫；乙看到之後換回原本的。甲接著不把自己那份寫進試算表：三邊都是原本的，甲換的那份找得回來"""
        other, voice = self.started("乙"), self.piece.voices[0]
        self.jobs.advance(60)
        file_id = self.file_of(voice.part_id)
        self.core.put_score(self.piece.id, "", voice.part_id, self.new_score())
        new = self.core.view.piece(self.piece.id).voices[0].md5
        while self.google.drive.file(file_id).md5 != new:
            self.jobs.step()
        self.assertEqual(self.row_of(SHEET_PARTS, id=voice.part_id)["md5"], voice.md5, "試算表還沒寫")
        self.core.stop()
        other.start()
        self.jobs.advance(60)
        self.assertEqual(other.view.piece(self.piece.id).voices[0].md5, new)
        other.take_back(other.old_scores(voice.part_id)[0].mark)
        self.jobs.advance(60)
        self.assertEqual(self.google.drive.file(file_id).md5, voice.md5)
        self.core = self.computer("甲")
        self.core.start()
        self.settled()
        self.assertEqual(self.core.view.piece(self.piece.id).voices[0].md5, voice.md5)
        self.assertEqual((self.row_of(SHEET_PARTS, id=voice.part_id)["md5"], self.google.drive.file(file_id).md5), (voice.md5, voice.md5))
        self.assertIn(new, [score.md5 for entry in self.core.old_scores(voice.part_id) for score in entry.scores])

    def test_choosing_ones_own_after_both_replaced_it_goes_on_by_itself(self):
        """兩台都換了同一份，後傳的那台停在「別處也換過」；選「用這台的」之後自己接著傳，不必按「再試一次」"""
        other, voice = self.started("乙"), self.piece.voices[0]
        self.jobs.advance(60)
        contents = {}
        for name, core in (("甲", self.core), ("乙", other)):
            core.put_score(self.piece.id, "", voice.part_id, self.new_score(name))
            contents[name] = core.view.piece(self.piece.id).voices[0].md5
        self.jobs.advance(60)
        for core in (self.core, other):
            core.look()
        self.jobs.advance(60)
        late, mine = next((core, contents[name]) for name, core in (("甲", self.core), ("乙", other)) if core.elsewhere.to_choose)
        late.choose(late.elsewhere.to_choose[0], 0)
        self.jobs.advance(60)
        self.settled(late)
        self.assertEqual(self.google.drive.file(self.file_of(voice.part_id)).md5, mine)
        for core in (self.core, other):
            core.look()
            self.settled(core)
            self.assertEqual(core.view.piece(self.piece.id).voices[0].md5, mine)

    def test_when_both_upload_the_same_one_again_the_spare_is_thrown_away(self):
        """Drive 上清掉了、兩台都有內容，同時拿回來：各傳了一個檔，試算表只登記一個，沒登記的由傳它的那一台丟"""
        other, voice = self.started("乙"), self.piece.voices[0]
        self.jobs.advance(60)
        file_id = self.file_of(voice.part_id)
        self.core.remove_voice(voice.part_id)
        self.settled()
        other.look()
        self.jobs.advance(60)
        self.google.drive.delete_forever(file_id)
        for core in (self.core, other):
            core.take_back(core.thrown[0].mark)
        for _time in range(2):
            self.jobs.advance(60)
            self.core.look()
            other.look()
        self.settled(other)
        self.settled()
        spare = [file for file in self.google.drive.everything() if file.md5 == voice.md5]
        self.assertEqual(sorted(file.trashed for file in spare), [False, True])

    def test_put_back_by_one_that_never_knew_the_file(self):
        """乙刪掉再復原，放回來的那一列不知道是哪個檔：知道的那一台接回去，連結不變"""
        other, part_id = self.not_registered_yet()
        file_id = self.file_of(part_id)
        other.drop_score(part_id)
        for change in (other.start, self.core.look, other.undo, self.core.look, other.look):
            change()
            self.jobs.advance(60)
        self.settled()
        self.assertEqual(self.file_of(part_id), file_id)

    def test_files_that_cannot_be_thrown_away_do_not_stop_the_rest(self):
        self.google.drive.fail_trash(1, CatalogErrorKind.NO_PERMISSION)
        self.core.remove_piece(self.piece.id)
        self.jobs.advance(60)
        self.assertEqual((self.core.status.kind, self.core.status.not_sent), (StatusKind.COMPLETE, ()))

    def test_every_request_fails_once(self):
        """刪掉再拿回來，每一個請求輪流失敗：沒生效、回應沒收到各一次"""
        for action in (self.throw_away, self.bring_back):
            for applied in (False, True):
                for number in range(1, 200):
                    with self.subTest(action=action.__name__, applied=applied, number=number):
                        self.doCleanups()
                        self.setUp()
                        if action == self.bring_back:
                            self.throw_away()
                            self.settled()
                        first = self.google.requests
                        self.google.fail_at(first + number, CatalogErrorKind.OFFLINE, applied=applied)
                        action()
                        self.settled()
                        reached = self.google.requests >= first + number
                        self.google.stop_failing()
                    if not reached:
                        break
                self.assertGreater(number, 5)

    def throw_away(self) -> None:
        """刪掉一首、換掉別首的一份"""
        self.core.remove_piece(self.piece.id)

    def bring_back(self) -> None:
        """拿回來"""
        self.core.take_back(self.core.thrown[0].mark)

    def test_a_score_not_downloaded_yet_cannot_change_places(self):
        other = self.without_scores("乙")
        rows = other._state.rows[SHEET_PARTS]
        first, second = [part_id for part_id, row in rows.items() if row["md5"]][:2]
        with self.assertRaises(ScoreNotHere):
            other.swap_scores(first, second)

    def test_what_came_back_without_its_score_is_listed_where_the_score_still_is(self):
        """甲刪掉一份，Drive 上也清掉了；乙沒有內容，拿回來是缺譜。甲還有內容：列得出來，拿得回來，乙也就有了"""
        for action in ("remove_voice", "remove_piece"):
            with self.subTest(action=action):
                self.doCleanups()
                self.setUp()
                other, voice = self.without_scores("乙"), self.piece.voices[0]
                file_id = self.file_of(voice.part_id)
                getattr(self.core, action)(self.piece.id if action == "remove_piece" else voice.part_id)
                self.settled()
                self.google.drive.delete_forever(file_id)
                other.start()
                self.jobs.advance(60)
                self.taken_back(other, other.thrown[0].mark)
                self.settled(other)
                self.assertEqual((self.names(other, self.piece.id)[0], other.thrown), ("梆笛（缺）", ()))
                self.core.look()
                self.jobs.advance(60)
                self.assertEqual(self.listed(self.core), [("梆笛", "將進酒", False)])
                self.assertTrue(self.core.thrown[0].is_score)
                self.core.take_back(self.core.thrown[0].mark)
                self.settled()
                other.look()
                self.jobs.advance(60)
                self.assertEqual(self.names(other, self.piece.id)[0], "梆笛")

    def test_a_version_someone_just_put_on_drive_is_asked_about_first(self):
        """人直接在 Drive 換了新版本，泠靈還沒看到就刪掉：跟兩台都換過一樣先問人，不把沒看過的丟掉"""
        for action in ("drop_score", "remove_voice", "remove_piece"):
            for use_theirs in (True, False):
                with self.subTest(action=action, use_theirs=use_theirs):
                    self.doCleanups()
                    self.setUp()
                    voice = self.piece.voices[0]
                    file_id = self.file_of(voice.part_id)
                    with open(self.new_score("theirs"), "rb") as f:
                        content = f.read()
                    self.google.drive.set_content(file_id, content)
                    getattr(self.core, action)(self.piece.id if action == "remove_piece" else voice.part_id)
                    self.jobs.advance(60)
                    self.assertFalse(self.google.drive.is_trashed(file_id))
                    asked, = self.core.elsewhere.to_choose
                    self.assertEqual([each.who for each in asked.options], FROM_DRIVE)
                    self.core.choose(asked, 1 if use_theirs else 0)
                    self.jobs.advance(60)
                    self.assertEqual((self.core.status.kind, self.core.status.unsent), (StatusKind.COMPLETE, 0))
                    self.assert_trash_is_right()
                    self.assertEqual(self.google.drive.is_trashed(file_id), not use_theirs)
                    self.assertEqual(self.google.drive.content(file_id), content)
                    if use_theirs:
                        now = next(each for each in self.core.view.piece(self.piece.id).voices if each.part_id == voice.part_id)
                        self.assertEqual((self.file_of(voice.part_id), now.md5), (file_id, self.google.drive.file(file_id).md5))

    def put_on_drive(self, file_id: str, name: str) -> str:
        """人直接在 Drive 把一個檔換成另一份譜，回傳新的內容（MD5）"""
        with open(self.new_score(name), "rb") as f:
            self.google.drive.set_content(file_id, f.read())
        return self.google.drive.file(file_id).md5

    def test_one_put_on_drive_after_this_computer_replaced_it_is_asked_about_too(self):
        """打開時整份讀過，之後這台換了譜、寫好了，人才在 Drive 換：不管過多久才刪都先問，不照讀的時候試算表寫的來比"""
        for action, wait in itertools.product(("drop_score", "remove_voice", "remove_piece"), (None, 0, 300, 900)):
            with self.subTest(action=action, wait=wait):
                self.doCleanups()
                self.setUp()
                self.core.stop()
                self.core = self.started("甲")
                voice = self.piece.voices[0]
                file_id = self.file_of(voice.part_id)
                self.replace_score(self.core, voice.part_id, self.new_score("mine"))
                if wait is None:  # 寫進試算表了，回應沒收到：這台還不知道寫進去了就刪
                    self.sheets.fail_write(1, CatalogErrorKind.OFFLINE, applied=True)
                self.jobs.advance(60 if wait is not None else QUIET_SECONDS)
                theirs = self.put_on_drive(file_id, "theirs")
                self.jobs.advance(wait or 0)
                getattr(self.core, action)(self.piece.id if action == "remove_piece" else voice.part_id)
                self.jobs.advance(60)
                self.assertFalse(self.google.drive.is_trashed(file_id))
                asked, = self.core.elsewhere.to_choose
                self.assertEqual(self.file_of(voice.part_id), file_id)  # 選好之前試算表不動，別台才不會跟著不見
                self.core.choose(asked, 1)
                self.jobs.advance(60)
                now = next(each for each in self.core.view.piece(self.piece.id).voices if each.part_id == voice.part_id)
                self.assertEqual((now.md5, self.file_of(voice.part_id)), (theirs, file_id))
                self.assertEqual((self.core.status.kind, self.core.status.unsent), (StatusKind.COMPLETE, 0))
                self.assert_trash_is_right()

    def test_one_changed_on_drive_before_it_was_registered_is_asked_about_too(self):
        """檔剛傳好、還沒寫進試算表，人就在 Drive 換掉它：這台接著不要它、又換一份，也不會無聲進垃圾桶"""
        ways = {
            "復原": lambda core, part_id: core.undo(),
            "重做": lambda core, part_id: (core.undo(), core.redo()),
            "又換一份": lambda core, part_id: self.replace_score(core, part_id, self.new_score("again")),
            "拿掉譜": lambda core, part_id: core.drop_score(part_id),
            "刪聲部": lambda core, part_id: core.remove_voice(part_id),
            "刪整首": lambda core, part_id: core.remove_piece(self.piece.id),
        }
        for (how, do), use_theirs in itertools.product(ways.items(), (True, False)):
            with self.subTest(how=how, use_theirs=use_theirs):
                self.doCleanups()
                self.setUp()
                part_id = self.core.add_voice(self.piece.id, "", "中胡")
                self.settled()
                self.replace_score(self.core, part_id, self.new_score("mine"))
                self.jobs.finish()
                file_id = self.kept(self.core).rows[SHEET_PARTS][part_id]["drive_file_id"]
                self.assertEqual(self.file_of(part_id), "")
                theirs = self.put_on_drive(file_id, "theirs")
                do(self.core, part_id)
                self.jobs.advance(60)
                self.assertFalse(self.google.drive.is_trashed(file_id))
                asked, = self.core.elsewhere.to_choose
                self.assertEqual([each.who for each in asked.options], FROM_DRIVE)
                self.core.choose(asked, 1 if use_theirs else 0)
                self.settled()
                row = self.kept(self.core).rows[SHEET_PARTS].get(part_id)
                self.assertEqual(row is not None and row["md5"] == theirs, use_theirs)
                if use_theirs:
                    self.assertEqual(row["drive_file_id"], file_id)
                    self.assertTrue(self.core.score_path(theirs))

    def test_one_changed_on_drive_before_this_computer_heard_it_arrived_is_asked_about(self):
        """傳到了、沒收到回應，人在那之間換掉了它：再傳的時候看到，不另外傳一份了事"""
        for use_theirs in (True, False):
            with self.subTest(use_theirs=use_theirs):
                self.doCleanups()
                self.setUp()
                part_id = self.core.add_voice(self.piece.id, "", "中胡")
                self.settled()
                self.google.drive.fail_upload(self.google.drive._uploads + 1, CatalogErrorKind.OFFLINE, applied=True)
                mine = self.replace_score(self.core, part_id, self.new_score("mine"))
                self.jobs.finish()
                file_id, = (file.id for file in self.google.drive.everything() if file.md5 == mine)
                theirs = self.put_on_drive(file_id, "theirs")
                self.jobs.advance(60)
                asked, = self.core.elsewhere.to_choose
                self.core.choose(asked, 1 if use_theirs else 0)
                self.settled()
                row = self.row_of(SHEET_PARTS, id=part_id)
                self.assertEqual((row["md5"], row["drive_file_id"] == file_id), (theirs if use_theirs else mine, use_theirs))

    def test_one_that_cannot_be_asked_about_is_said_to_be_left_on_drive(self):
        """人換掉了它，這台卻說不出是哪一份的：復原之後又放了別的總譜，或聲部與整首先後刪掉。檔留在原處，在「別處改的」說是哪個檔、在哪裡，
        看過就收"""
        for how, movement in itertools.product(("又放了一份", "先後刪掉"), ("", "甲段")):
            with self.subTest(how=how, movement=movement):
                self.doCleanups()
                self.setUp()
                piece = self.imported(self.core, self.folder("月兒高", "01-月兒高-梆笛.pdf", "02-月兒高-高胡.pdf"))
                if movement:
                    self.core.set_info(piece.id, "", piece.edition_id, InfoField.MOVEMENT, movement)
                    self.settled()
                movement_id = next((place.id for place in self.core.view.piece(piece.id).places), "")
                self.settled()
                part_id = self.core.put_score(piece.id, movement_id, "", self.new_score("mine"))
                self.jobs.finish()
                file_id = self.kept(self.core).rows[SHEET_PARTS][part_id]["drive_file_id"]
                name = self.google.drive.file(file_id).name
                self.put_on_drive(file_id, "theirs")
                if how == "又放了一份":
                    self.core.undo()
                    self.core.put_score(piece.id, movement_id, "", self.new_score("again"))
                else:
                    self.core.remove_voice(part_id)
                    self.core.remove_piece(piece.id)
                self.core.mark_seen()
                self.jobs.advance(60)
                self.assertFalse(self.google.drive.is_trashed(file_id))
                self.assertEqual((self.core.status.kind, self.core.elsewhere.to_choose), (StatusKind.COMPLETE, ()))
                self.assertTrue(self.core.elsewhere.is_new)
                self.assertFalse(self.core.elsewhere.is_empty)
                self.core.stop()
                self.core = self.started("甲")
                left, = self.core.elsewhere.left
                self.assertEqual((left.name, left.folder), (name, "月兒高/甲段" if movement else "月兒高"))
                self.core.mark_seen()
                self.assertEqual((self.core.elsewhere.left, self.core.elsewhere.is_new), ((), False))

    def test_choosing_the_first_of_two_put_on_drive_gets_it_from_the_old_versions(self):
        """人在 Drive 上連換兩次，問的是第一次的：選了它之後又問第二次的，還是用第一次的，就從舊版本拿，不說內容沒有了"""
        part_id = self.core.add_voice(self.piece.id, "", "中胡")
        self.settled()
        self.replace_score(self.core, part_id, self.new_score("mine"))
        self.jobs.finish()
        file_id = self.kept(self.core).rows[SHEET_PARTS][part_id]["drive_file_id"]
        first = self.put_on_drive(file_id, "first")
        self.core.drop_score(part_id)
        self.jobs.advance(60)
        asked, = self.core.elsewhere.to_choose
        second = self.put_on_drive(file_id, "second")
        self.core.choose(asked, 1)
        self.jobs.advance(60)
        asked, = self.core.elsewhere.to_choose
        self.core.choose(asked, 0)
        self.settled()
        self.assertEqual(self.row_of(SHEET_PARTS, id=part_id)["md5"], first)
        self.assertTrue(self.core.score_path(first))
        self.assertTrue(self.google.drive.is_trashed(file_id))
        self.assertEqual(self.google.drive.file(file_id).md5, second)

    def test_undoing_an_import_keeps_what_was_put_on_drive_meanwhile(self):
        """匯入剛傳好、還沒寫進試算表，人就換掉其中一份；復原匯入時先問，選了 Drive 上的整首就回來"""
        for use_theirs in (True, False):
            with self.subTest(use_theirs=use_theirs):
                self.doCleanups()
                self.setUp()
                piece = self.imported(self.core, self.folder("月兒高", "01-月兒高-梆笛.pdf", "02-月兒高-高胡.pdf"))
                self.jobs.finish()
                parts = self.kept(self.core).rows[SHEET_PARTS]
                file_id, other_id = (parts[voice.part_id]["drive_file_id"] for voice in piece.voices)
                theirs = self.put_on_drive(file_id, "theirs")
                self.core.undo()
                self.jobs.advance(60)
                self.assertFalse(self.google.drive.is_trashed(file_id))
                asked, = self.core.elsewhere.to_choose
                self.core.choose(asked, 1 if use_theirs else 0)
                self.settled()
                self.assertEqual([self.google.drive.is_trashed(each) for each in (file_id, other_id)], [not use_theirs] * 2)
                self.assertEqual([entry.title for entry in self.core.view.pieces if entry.id == piece.id], ["月兒高"] * use_theirs)
                if use_theirs:
                    self.assertEqual([each.md5 for each in self.core.view.piece(piece.id).voices], [theirs, piece.voices[1].md5])

    def test_after_thirty_days_it_is_gone(self):
        self.core.remove_voice(self.piece.voices[0].part_id)
        self.settled()
        self.core.stop()
        self.core = self.started("甲")  # 剛開的譜庫第一次不清
        for days in (10, 10, KEPT_DAYS - 21):
            self.jobs.advance(timedelta(days=days).total_seconds())
            self.core.look_if_due()
            self.assertEqual(self.listed(self.core), [("梆笛", "將進酒", False)])
        self.jobs.advance(timedelta(days=2).total_seconds())
        self.core.look_if_due()
        self.assertEqual(self.core.thrown, ())
        state = self.kept(self.core)
        self.assertEqual((state.thrown, state.drive_bin), ((), {}))
        self.assertTrue(self.core.score_path(self.piece.voices[0].md5), "還復原得回來的留著")


class TestWrittenOver(unittest.TestCase):
    """寫進試算表時蓋掉了別台剛登記的檔"""

    def test_one_thrown_away_before_is_looked_at_again(self):
        """這台丟過，別台放回來又拿出垃圾桶：這台寫下去之後沒有人要了，要再丟一次"""
        state = replace(CatalogState.empty(LOCALE_ZH_TW), drive_bin={"f1": "2026-12-11T19:32:17+08:00"})
        part = {**dict.fromkeys(SHEET_HEADERS[SHEET_PARTS], ""), "id": "t1", "drive_file_id": "f1"}
        there = {**state.rows, SHEET_PARTS: {"t1": part}}
        self.assertEqual(with_overwritten(state, there, state.rows).drive_bin, {"f1": ""})
        self.assertEqual(with_overwritten(state, state.rows, state.rows).drive_bin, state.drive_bin)

    def test_the_name_of_a_file_no_longer_used_is_remembered(self):
        """登記的檔不能接著用、先拿掉登記：叫過什麼要記著。別台又把它登記回來時，才不會當成人取的名稱、之後都不跟著改"""
        state, edition = CatalogState.empty(LOCALE_ZH_TW), {**dict.fromkeys(SHEET_HEADERS[SHEET_EDITIONS], ""), "id": "e1"}
        part = {
            **dict.fromkeys(SHEET_HEADERS[SHEET_PARTS], ""), "id": "t1", "edition_id": "e1", "drive_file_id": "f1", "md5": "mine",
            "file_name": "01-春江-梆笛.pdf",
        }
        state = replace(state, rows={**state.rows, SHEET_EDITIONS: {"e1": edition}, SHEET_PARTS: {"t1": part}}, uploads={"t1": "f1"})
        upload, = wanted_uploads(state, None)
        self.assertIn("01-春江-梆笛.pdf", ours(without_file(state, upload), file_key("t1")))

    def test_what_was_in_it_is_not_taken_as_put_there_by_this_computer(self):
        """要丟的檔裡是什麼只用來認出人之後又換過；試算表又登記它時，裡面是別處換的，照 Drive 上的"""
        state = CatalogState.empty(LOCALE_ZH_TW)
        part = {**dict.fromkeys(SHEET_HEADERS[SHEET_PARTS], ""), "id": "t1", "drive_file_id": "f1", "md5": "theirs"}
        state = with_overwritten(state, {**state.rows, SHEET_PARTS: {"t1": part}}, state.rows)
        self.assertFalse(is_strange(state, DriveFile("f1", "", md5="theirs")))
        self.assertTrue(is_strange(state, DriveFile("f1", "", md5="later")))
        seen = {"t1": SeenContent("f1", "before", "theirs")}
        self.assertEqual(without_ours(seen, state, state.rows, frozenset()), seen)

    def test_choosing_about_a_movement_says_nothing_about_the_scores_in_it(self):
        """問樂章留不留時，兩邊都還在的分譜只選它在哪個樂章：譜不同的另外問，不能因此算看過、把這台的無聲寫上去"""
        state, blank = CatalogState.empty(LOCALE_ZH_TW), dict.fromkeys(SHEET_HEADERS[SHEET_PARTS], "")
        mine, theirs = ({**blank, "id": "t1", "drive_file_id": "f1", "md5": md5} for md5 in ("mine", "theirs"))
        now = replace(state, rows={**state.rows, SHEET_PARTS: {"t1": mine}})
        movement = Conflict(SHEET_MOVEMENTS, ("m1",), along=((SHEET_PARTS, "t1"),), theirs={SHEET_PARTS: {"t1": theirs}})
        self.assertEqual(with_contents_told(now, movement, state.rows), now)
        gone = with_contents_told(state, Conflict(SHEET_PARTS, ("t1",), theirs={SHEET_PARTS: {"t1": theirs}}), state.rows)
        self.assertFalse(is_strange(gone, DriveFile("f1", "", md5="theirs")))
        self.assertTrue(is_strange(gone, DriveFile("f1", "", md5="later")))


if __name__ == "__main__":
    unittest.main()
