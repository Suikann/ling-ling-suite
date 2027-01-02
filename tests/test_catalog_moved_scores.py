# -*- coding: utf-8 -*-
"""
把一首的譜移到別首、抄別首的樂器表：從譜庫核心測，不接 Google 與接著假的 Google 各一半

移的先後照原型：那首的「春江花月夜」匯進了「將進酒」的譜，一次移過去。
"""
import os
import sys
import unittest
import unittest.mock
from dataclasses import replace

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from core.catalog_constants import REGISTER, SHEET_EDITIONS, SHEET_PARTS
from core.catalog_cuts import add_combined
from core.catalog_errors import CatalogErrorKind
from core.catalog_status import StatusKind
from core.cutting import SCORE_VOICE
from core.models import Headcount
from core.movement_folders import movement_folders
from core.piece_info import InfoField
from core.score_moves import Fate, copied_sheet, movable, planned_moves
from services.catalog_sending import QUIET_SECONDS
from services.file_service import FileService
from services.score_actions import NotAsShown, ScoreNotHere
from tests.catalog_core_case import CoreTestCase, GoogleCoreTestCase, add_places
from tests.synthetic_pdfs import numbered_pdf


class MovedCase:
    """「春江花月夜」裡放的其實是「將進酒」的譜"""

    def two_pieces(self, core):
        """匯入兩首，回傳（移走的那首在哪裡，移去的那首在哪裡）：將進酒的二胡 II 缺譜，沒有琵琶"""
        source = self.imported(core, self.folder(
            "春江花月夜", "00-春江花月夜-總譜.pdf", "01-春江花月夜-梆笛.pdf", "02-春江花月夜-琵琶.pdf", "03-春江花月夜-二胡I.pdf",
            "04-春江花月夜-二胡II.pdf",
        ))
        target = self.imported(core, self.folder(
            "將進酒", "00-將進酒-總譜.pdf", "01-將進酒-梆笛.pdf", "02-將進酒-二胡1.pdf", "03-將進酒-二胡2.pdf", "04-將進酒-大提琴.pdf",
        ))
        core.set_headcount(source.voices[1].part_id, Headcount(2, 4))
        core.drop_score(target.voices[2].part_id)
        return source.place, target.place

    def planned(self, core, source, target, *names):
        """移這幾個聲部（空字串是總譜）會怎樣；省略時是有譜的每一份"""
        here, there = core.view.at(source), core.view.at(target)
        rows = [row for row in (here.score, *here.combined, *here.voices) if row.has_score]
        return planned_moves(here, there, [row.part_id for row in rows if not names or row.name in names], self.core.view.book)

    def table(self, core, place):
        """一處的樂器表：（聲部，譜的內容），總譜在最前面"""
        piece = core.view.at(place)
        return [(row.name, self.content(core, row)) for row in (piece.score, *piece.voices)]


class TestMove(MovedCase, CoreTestCase):
    """不接 Google"""

    def setUp(self):
        super().setUp()
        self.core = self.open()
        self.source, self.target = self.two_pieces(self.core)

    def test_each_score_goes_to_the_same_voice_over_there(self):
        before = dict(self.table(self.core, self.source))
        there = dict(self.table(self.core, self.target))
        plan = self.planned(self.core, self.source, self.target)
        self.assertEqual([(move.name, move.fate) for move in plan.moves], [
            ("", Fate.REPLACES), ("梆笛", Fate.REPLACES), ("琵琶", Fate.ADDS), ("二胡 I", Fate.REPLACES), ("二胡 II", Fate.FILLS),
        ])
        self.assertEqual(plan.replaced, 3)
        self.core.move_scores(self.source, self.target, plan)
        self.assertEqual(self.table(self.core, self.source), [(name, None) for name in before], "原本的聲部都留著，變成缺")
        self.assertEqual(self.table(self.core, self.target), [
            ("", before[""]), ("梆笛", before["梆笛"]), ("琵琶", before["琵琶"]), ("二胡 I", before["二胡 I"]),
            ("二胡 II", before["二胡 II"]), ("大提琴", there["大提琴"]),
        ])
        self.assertEqual(self.core.view.at(self.target).voices[1].headcount, Headcount(2, 4), "多的聲部連人數一起")

    def test_only_what_was_there_is_in_the_old_scores(self):
        old = dict(self.table(self.core, self.target))
        self.core.move_scores(self.source, self.target, self.planned(self.core, self.source, self.target, "梆笛", "琵琶", "二胡 II"))
        there = self.core.view.at(self.target)
        entry, = [entry for entry in self.core.thrown if entry.name == "梆笛"]
        self.assertEqual((entry.title, entry.part_id, entry.was_replaced), ("將進酒", there.voices[0].part_id, True))
        self.assertEqual([each.title for each in self.core.thrown], ["將進酒"] * 2, "移走的還在譜庫裡，不算刪掉；另一件是先刪掉的二胡 2")
        self.core.take_back(entry.mark)
        self.assertEqual(self.content(self.core, self.core.view.at(self.target).voices[0]), old["梆笛"])

    def test_undone_once_both_are_as_they_were_and_it_goes_back_to_the_first(self):
        before, listed = self.shown(self.core), self.core.thrown
        plan = self.planned(self.core, self.source, self.target)
        self.core.move_scores(self.source, self.target, plan)
        after = self.shown(self.core)
        self.core = self.open()
        done = self.core.undo()
        self.assertEqual((done.spot.piece_id, done.spot.part_id, done.skipped), (self.source.piece_id, plan.moves[0].part_id, 0))
        self.assertEqual((self.shown(self.core), self.core.thrown), (before, listed))
        self.core.redo()
        self.assertEqual(self.shown(self.core), after)

    def test_a_combined_score_not_cut_yet_goes_along_as_it_is(self):
        pdf = numbered_pdf(os.path.join(self.outside, "合奏譜.pdf"), "ALL", pages=4)
        self.core._change(lambda edits: add_combined(
            edits, self.source.edition_id, "", self.core._store.keep(pdf).md5, "合奏譜.pdf",
        ))
        combined, = self.core.view.at(self.source).combined
        before = self.shown(self.core)
        plan = planned_moves(self.core.view.at(self.source), self.core.view.at(self.target), [combined.part_id], self.core.view.book)
        self.assertEqual([(move.fate, plan.replaced) for move in plan.moves], [(Fate.JOINS, 0)])
        listed = self.core.thrown
        self.core.move_scores(self.source, self.target, plan)
        moved, = self.core.view.at(self.target).combined
        self.assertEqual((self.core.view.at(self.source).combined, moved.md5), ((), combined.md5))
        self.assertEqual(self.core.cuts.source_name(moved.part_id), "合奏譜.pdf")
        self.assertEqual(self.core.thrown, listed, "搬到別首的不算刪掉")
        self.core.undo()
        self.assertEqual((self.shown(self.core), self.core.view.at(self.source).combined), (before, (combined,)))

    def test_a_piece_without_a_list_yet_gets_the_voices_in_the_same_order(self):
        piece_id = self.core.create_piece("雨夜花")
        empty = self.core.view.piece(piece_id).place
        self.core.move_voice(self.core.view.at(self.source).voices[3].part_id, "", "拉弦")  # 人自己排的：二胡 II 在最前面
        before = self.table(self.core, self.source)
        self.core.move_scores(self.source, empty, self.planned(self.core, self.source, empty))
        self.assertEqual(self.table(self.core, empty), before)

    def test_two_voices_with_the_same_name_do_not_end_up_in_one(self):
        self.core.rename_voice(self.core.view.at(self.source).voices[1].part_id, "梆笛")
        before = self.table(self.core, self.source)
        plan = self.planned(self.core, self.source, self.target, "梆笛")
        self.assertEqual([move.fate for move in plan.moves], [Fate.REPLACES, Fate.ADDS])
        self.core.move_scores(self.source, self.target, plan)
        self.assertEqual([content for name, content in self.table(self.core, self.target) if name == "梆笛"], [before[1][1], before[2][1]])
        # 只勾第二個時，換的是那首唯一的一個
        self.core.undo()
        second = planned_moves(
            self.core.view.at(self.source), self.core.view.at(self.target), [self.core.view.at(self.source).voices[1].part_id],
            self.core.view.book,
        )
        self.assertEqual([move.fate for move in second.moves], [Fate.REPLACES])

    def test_it_stops_when_it_would_do_something_else_than_shown(self):
        there, here = self.core.view.at(self.target), self.core.view.at(self.source)
        behind = {
            "那首補上了": lambda: self.core.put_score(*self.target[:2], there.voices[2].part_id, self.new_score()),
            "那首換過了": lambda: self.core.put_score(*self.target[:2], there.voices[0].part_id, self.new_score()),
            "那首多了琵琶": lambda: self.core.add_voice(self.target.piece_id, "", "琵琶"),
            "那首改名了": lambda: self.core.set_info(*self.target, InfoField.TITLE, "將進酒（合唱）"),
            "那首刪掉了": lambda: self.core.remove_piece(self.target.piece_id),
            "這首的譜換過了": lambda: self.core.put_score(*self.source[:2], here.voices[0].part_id, self.new_score()),
            "這首的聲部改名了": lambda: self.core.rename_voice(here.voices[0].part_id, "新笛"),
            "這首的譜刪掉了": lambda: self.core.drop_score(here.voices[1].part_id),
            "這首刪掉了": lambda: self.core.remove_piece(self.source.piece_id),
        }
        for name, change in behind.items():
            with self.subTest(name):
                plan = self.planned(self.core, self.source, self.target)
                change()
                before = self.shown(self.core)
                with self.assertRaises(NotAsShown):
                    self.core.move_scores(self.source, self.target, plan)
                self.assertEqual(self.shown(self.core), before)
                self.core.undo()

    def test_scores_cut_from_a_combined_one_can_be_cut_again_over_there(self):
        """「琵琶」「二胡 II」從一份六頁的合併譜切出來，移過去之後再按「切譜」，還是那一份、只有它們兩個的頁"""
        here = self.core.view.at(self.source)
        pdf = numbered_pdf(os.path.join(self.outside, "合奏譜.pdf"), "ALL", pages=6)
        combined = self.core._change(lambda edits: add_combined(edits, self.source.edition_id, "", self.core._store.keep(pdf).md5))
        cutting = self.core.cuts.open(combined, 6).cutting
        for page, voice in ((0, SCORE_VOICE), (1, here.voices[1].part_id), (3, here.voices[3].part_id), (5, here.voices[0].part_id)):
            cutting = (cutting.toggled(page) if page else cutting).with_voice(page, voice)
        self.core.take_cut(replace(self.core.cuts.open(combined, 6), cutting=cutting))
        whole = self.core.cuts.source_path(here.voices[1].part_id)
        self.core.move_scores(self.source, self.target, self.planned(self.core, self.source, self.target, "琵琶", "二胡 II"))
        for _time in range(2):
            pipa, erhu = (self.core.view.at(self.target).voices[number].part_id for number in (1, 3))
            self.assertEqual([self.core.cuts.source_path(part_id) for part_id in (pipa, erhu)], [whole, whole])
            draft = self.core.cuts.open(pipa, 6)
            voices = [voice.part_id for voice in self.core.cuts.voices(draft)]
            self.assertEqual(draft.cutting.kept(voices), {pipa: (1, 2), erhu: (3, 4)})
            self.assertEqual(self.core.cuts.replaced(draft, voices), set())
            self.core = self.open()  # 關掉再開也一樣
        self.assertEqual(self.core.cuts.source_path(here.voices[0].part_id), whole, "沒移走的照舊")
        self.core.undo()
        draft = self.core.cuts.open(here.voices[1].part_id, 6)
        self.assertEqual(draft.cutting.kept([voice.part_id for voice in self.core.cuts.voices(draft)])[here.voices[3].part_id], (3, 4))

    def test_moving_to_where_it_already_is_changes_nothing(self):
        before = self.shown(self.core)
        with self.assertRaises(NotAsShown):
            self.core.move_scores(self.source, self.source, self.planned(self.core, self.source, self.source))
        self.assertEqual(self.shown(self.core), before)

    def test_a_copied_list_has_the_voices_and_headcounts_and_is_its_own(self):
        piece_id = self.core.create_piece("雨夜花")
        empty, there = self.core.view.piece(piece_id).place, self.core.view.at(self.source)
        before = self.shown(self.core)
        self.assertEqual(self.core.copy_sheet(self.source, empty, copied_sheet(there)), 4)
        copied = self.core.view.at(empty)
        self.assertEqual([(row.name, row.headcount) for row in copied.voices], [(row.name, row.headcount) for row in there.voices])
        self.assertEqual(copied.voices[1].headcount, Headcount(2, 4))
        self.assertTrue(all(row.missing for row in copied.voices), "譜不會一起過來")
        self.core.rename_voice(copied.voices[0].part_id, "曲笛")
        self.core.remove_voice(copied.voices[3].part_id)
        self.core.set_headcount(there.voices[2].part_id, Headcount(8))
        self.assertEqual([row.name for row in self.core.view.at(self.source).voices], ["梆笛", "琵琶", "二胡 I", "二胡 II"])
        self.assertEqual([(row.name, row.headcount) for row in self.core.view.at(empty).voices], [
            ("曲笛", Headcount()), ("琵琶", Headcount(2, 4)), ("二胡 I", Headcount()),
        ])
        for _step in range(4):
            done = self.core.undo()
        self.assertEqual((self.shown(self.core), done.spot.piece_id), (before, piece_id))

    def test_a_copied_list_stops_when_it_would_be_another(self):
        piece_id = self.core.create_piece("雨夜花")
        empty, there = self.core.view.piece(piece_id).place, self.core.view.at(self.source)
        for name, change in {
            "那首改了人數": lambda: self.core.set_headcount(there.voices[0].part_id, Headcount(3)),
            "那首改了曲名": lambda: self.core.set_info(*self.source, InfoField.TITLE, "春江"),
            "那首刪掉了": lambda: self.core.remove_piece(self.source.piece_id),
            "這首有樂器表了": lambda: self.core.add_voice(piece_id, "", "琵琶"),
            "這首刪掉了": lambda: self.core.remove_piece(piece_id),
        }.items():
            with self.subTest(name):
                shown = copied_sheet(self.core.view.at(self.source))
                change()
                before = self.shown(self.core)
                with self.assertRaises(NotAsShown):
                    self.core.copy_sheet(self.source, empty, shown)
                self.assertEqual(self.shown(self.core), before)
                self.core.undo()

    def new_score(self):
        """使用者電腦上的另一份譜"""
        path = os.path.join(self.outside, "另一份.pdf")
        return path if os.path.exists(path) else numbered_pdf(path, "NEW")


class TestOnDrive(MovedCase, GoogleCoreTestCase):
    """接著 Google：檔跟著搬、跟著改名"""

    def setUp(self):
        super().setUp()
        self.core = self.started()
        self.source, self.target = self.two_pieces(self.core)
        self.settle()

    def settle(self):
        """做完：都傳好了，丟的、留的都對，另一台看到的一樣"""
        self.jobs.advance(60)
        self.assertEqual((self.core.status.kind, self.core.status.unsent), (StatusKind.COMPLETE, 0), self.core.status)
        self.assert_same_as_google(self.core)
        self.assert_trash_is_right()

    def files(self, place):
        """一處每個聲部登記的（Drive 檔的 ID，在 Drive 的哪裡）；缺譜的不列"""
        piece = self.core.view.at(place)
        registered = {row.name: self.row_of(SHEET_PARTS, id=row.part_id)["drive_file_id"] for row in (piece.score, *piece.voices) if row.has_score}
        return {name: (file_id, self.drive_path(file_id)) for name, file_id in registered.items() if file_id}

    def test_files_move_to_the_other_folder_and_replaced_ones_keep_their_link(self):
        here, there, uploads = self.files(self.source), self.files(self.target), len(self.google.drive.everything())
        self.core.move_scores(self.source, self.target, self.planned(self.core, self.source, self.target))
        self.settle()
        self.assertEqual(self.files(self.source), {})
        self.assertEqual(self.files(self.target), {
            "": there[""], "梆笛": there["梆笛"], "二胡 I": (there["二胡 I"][0], "樂譜/將進酒/03-將進酒-二胡 I.pdf"),
            "琵琶": (here["琵琶"][0], "樂譜/將進酒/02-將進酒-琵琶.pdf"), "二胡 II": (here["二胡 II"][0], "樂譜/將進酒/04-將進酒-二胡 II.pdf"),
            "大提琴": (there["大提琴"][0], "樂譜/將進酒/05-將進酒-大提琴.pdf"),
        })
        self.assertEqual(len(self.google.drive.everything()), uploads, "沒有另外傳")
        for turn, expected in ((self.core.undo, (here, there)), (self.core.redo, None), (self.core.undo, (here, there))):
            self.assertEqual(turn().skipped, 0)
            self.settle()
            if expected:
                self.assertEqual((self.files(self.source), self.files(self.target)), expected)

    def test_a_piece_never_uploaded_gets_its_folder_and_a_movement_its_own(self):
        here = self.files(self.source)
        piece_id = self.core.create_piece("雨夜花")
        empty = self.core.view.piece(piece_id).place
        self.core.move_scores(self.source, empty, self.planned(self.core, self.source, empty, "梆笛", "琵琶"))
        self.settle()
        self.assertEqual(self.files(empty), {
            "梆笛": (here["梆笛"][0], "樂譜/雨夜花/01-雨夜花-梆笛.pdf"), "琵琶": (here["琵琶"][0], "樂譜/雨夜花/02-雨夜花-琵琶.pdf"),
        })
        self.core.undo()
        self.settle()
        self.assertEqual(self.files(self.source), here)
        self.core._change(lambda edits: add_places(edits, self.target.piece_id))
        self.settle()
        spring = self.core.view.pieces[-2].places[-1].place  # 將進酒的第二個樂章，手抄譜
        self.assertEqual(self.core.view.at(spring).full_title, "將進酒 Ⅱ 春雨")
        self.core.move_scores(self.source, spring, self.planned(self.core, self.source, spring, "琵琶"))
        self.settle()
        file_id, path = self.files(spring)["琵琶"]
        self.assertEqual((file_id, path), (here["琵琶"][0], "樂譜/將進酒/手抄譜/Ⅱ 春雨/02-春雨-琵琶.pdf"))

    def test_another_computer_finishes_moving_the_files(self):
        """這台寫進試算表就關了：另一台看到的時候接著搬、改名"""
        other, here = self.started("另一台"), self.files(self.source)
        self.core.move_scores(self.source, self.target, self.planned(self.core, self.source, self.target, "琵琶"))
        while not any(row["drive_file_id"] == here["琵琶"][0] for row in self.rows_of(SHEET_PARTS) if row["edition_id"] == self.target.edition_id):
            self.assertTrue(self.jobs.one_more())
        self.core.stop()
        self.assertEqual(self.drive_path(here["琵琶"][0]), here["琵琶"][1])
        other.look()
        self.jobs.advance(60)
        self.assertEqual(self.drive_path(here["琵琶"][0]), "樂譜/將進酒/02-將進酒-琵琶.pdf")

    def test_replacing_it_where_it_was_at_the_same_time_does_not_change_what_was_moved(self):
        """這台把琵琶移走、另一台同時把原本那個聲部換成別的譜，內容先到了 Drive：移過去的還是原本那一份、另外一個檔，換上的那一份等人選"""
        other, path = self.started("另一台"), numbered_pdf(os.path.join(self.outside, "換的琵琶.pdf"), "NEW")
        file_id, old = self.files(self.source)["琵琶"][0], dict(self.table(self.core, self.source))["琵琶"]
        part_id = self.core.view.at(self.source).voices[1].part_id
        self.core.move_scores(self.source, self.target, self.planned(self.core, self.source, self.target, "琵琶"))
        self.jobs.advance(QUIET_SECONDS - 1)
        other.put_score(*self.source[:2], part_id, path)
        self.jobs.finish()  # 換的已經放進那個檔；還不知道檔跟著譜移走了
        self.assertEqual(self.google.drive.file(file_id).md5, FileService().md5(path))
        self.jobs.advance(60)
        for core in (self.core, other):
            core.look()
            self.jobs.advance(60)
        moved, moved_file = self.core.view.at(self.target).voices[1], self.files(self.target)["琵琶"][0]
        self.assertNotEqual(moved_file, file_id)
        for core in (self.core, other):
            self.assertEqual(dict(self.table(core, self.target))["琵琶"], old)
        self.assertEqual(self.google.drive.file(moved_file).md5, moved.md5)
        for conflict in self.core.elsewhere.to_choose:  # 選了留另一台換的
            self.core.choose(conflict, 1)
        self.jobs.advance(60)
        with open(path, "rb") as f:
            self.assertEqual(dict(self.table(other, self.source))["琵琶"], f.read())

    def test_replaced_and_written_before_the_move_is_written_both_keep_their_own(self):
        """另一台換好、寫進試算表了，這台才把移動寫上去：移過去的是原本那一份，另外一個檔；換上的那一份等人選"""
        other, path = self.started("另一台"), numbered_pdf(os.path.join(self.outside, "換的琵琶.pdf"), "NEW")
        file_id, old = self.files(self.source)["琵琶"][0], dict(self.table(self.core, self.source))["琵琶"]
        part_id = self.core.view.at(self.source).voices[1].part_id
        other.put_score(*self.source[:2], part_id, path)
        self.jobs.advance(QUIET_SECONDS - 1)
        self.core.move_scores(self.source, self.target, self.planned(self.core, self.source, self.target, "琵琶"))
        self.jobs.advance(60)
        for core in (self.core, other):
            core.look()
            self.jobs.advance(60)
        for core in (self.core, other):
            self.assertEqual(dict(self.table(core, self.target))["琵琶"], old)
        moved = self.files(self.target)["琵琶"][0]
        self.assertNotEqual(moved, file_id)
        self.assertEqual(self.google.drive.file(moved).md5, self.core.view.at(self.target).voices[1].md5)
        for conflict in self.core.elsewhere.to_choose:  # 選了留另一台換的
            self.core.choose(conflict, 1)
        self.jobs.advance(60)
        other.look()
        self.jobs.advance(60)
        for core in (self.core, other):
            with open(path, "rb") as f:
                self.assertEqual(dict(self.table(core, self.source))["琵琶"], f.read())
            self.assertEqual(dict(self.table(core, self.target))["琵琶"], old)

    def test_replaced_elsewhere_while_its_voice_is_removed_here(self):
        """移走之後把原本的聲部也刪了，另一台卻已經替它換了譜：移過去的還是原本那一份"""
        other, path = self.started("另一台"), numbered_pdf(os.path.join(self.outside, "換的琵琶.pdf"), "NEW")
        old, part_id = dict(self.table(self.core, self.source))["琵琶"], self.core.view.at(self.source).voices[1].part_id
        other.put_score(*self.source[:2], part_id, path)
        self.jobs.advance(QUIET_SECONDS - 1)
        self.core.move_scores(self.source, self.target, self.planned(self.core, self.source, self.target, "琵琶"))
        self.core.remove_voice(part_id)
        for _time in range(3):
            self.jobs.advance(60)
            for core in (self.core, other):
                core.look()
        self.jobs.advance(60)
        moved = self.files(self.target)["琵琶"][0]
        for core in (self.core, other):
            self.assertEqual(dict(self.table(core, self.target))["琵琶"], old)
        self.assertEqual(self.google.drive.file(moved).md5, self.core.view.at(self.target).voices[1].md5)

    def test_a_moved_score_replaced_right_away_does_not_change_the_old_place_for_others(self):
        """移過去馬上又換一份：試算表上檔還登記在原本那個聲部時，不先放新的進去，別台看到的原本那一份才不會變"""
        other, path = self.started("另一台"), numbered_pdf(os.path.join(self.outside, "換的琵琶.pdf"), "NEW")
        file_id, old = self.files(self.source)["琵琶"][0], dict(self.table(self.core, self.source))["琵琶"]
        before = self.google.drive.file(file_id).md5
        self.core.move_scores(self.source, self.target, self.planned(self.core, self.source, self.target, "琵琶"))
        self.core.put_score(*self.target[:2], self.core.view.at(self.target).voices[1].part_id, path)
        self.jobs.finish()
        self.assertEqual(self.google.drive.file(file_id).md5, before)
        other.look()
        self.jobs.finish()
        self.assertEqual(dict(self.table(other, self.source))["琵琶"], old)
        self.settle()
        other.look()
        self.jobs.advance(60)
        with open(path, "rb") as f:
            new = f.read()
        for core in (self.core, other):
            self.assertEqual([dict(self.table(core, place))["琵琶"] for place in (self.source, self.target)], [None, new])
        self.assertNotEqual(self.files(self.target)["琵琶"][0], file_id, "內容換過了，另外傳一個")
        self.assertEqual([entry.name for entry in self.core.thrown if entry.title == "將進酒"][0], "琵琶", "原本那一份在以前的譜")

    def test_after_moving_everything_out_deleting_what_is_left_leaves_no_empty_folder(self):
        """匯入錯了，全部移到對的那首，再把錯的那首（或那個樂章、那個版本）刪掉：Drive 上不留空的資料夾"""
        self.core._change(lambda edits: add_places(edits, self.source.piece_id))
        self.settle()
        whole, first, _first_other, second, second_other = self.core.view.pieces[-2].places
        self.assertEqual([place.edition for place in (whole, first, second_other)], ["", "", "手抄譜"])
        folders = {"樂章": movement_folders(self.row_of(SHEET_EDITIONS, id=self.source.edition_id))[first.place.movement_id].folder_id}
        for place in (first, second, second_other):
            self.core.move_scores(place.place, self.target, self.planned(self.core, place.place, self.target))
            self.settle()
        self.core.remove_movement(first.place.movement_id)
        self.settle()
        self.assertTrue(self.google.drive.is_trashed(folders["樂章"]))
        self.core.move_scores(self.source, self.target, self.planned(self.core, self.source, self.target))
        self.settle()
        folders = {row["edition_label"] or "第一個版本": row["drive_folder_id"] for row in self.rows_of(SHEET_EDITIONS) if row["piece_id"] == self.source.piece_id}
        self.core.remove_piece(self.source.piece_id)
        self.settle()
        self.assertEqual({name: self.google.drive.is_trashed(folder_id) for name, folder_id in folders.items()}, dict.fromkeys(folders, True))
        self.assertEqual([file.name for file in self.google.drive.everything() if file.is_folder and not file.trashed and "春江花月夜" in file.name], [])

    def test_a_folder_left_empty_after_its_piece_was_deleted_is_thrown_away(self):
        """譜移走了、還沒搬，那首就刪掉了：刪的時候資料夾裡還有檔，搬空之後也要丟掉"""
        folder_id = self.row_of(SHEET_EDITIONS, id=self.source.edition_id)["drive_folder_id"]
        self.core.move_scores(self.source, self.target, self.planned(self.core, self.source, self.target, "琵琶", "二胡 II"))
        self.google.drive.fail_renames = CatalogErrorKind.OTHER  # 改不了名稱，這一首就還沒搬
        self.jobs.advance(20)
        self.core.remove_piece(self.source.piece_id)
        self.jobs.advance(60)
        self.assertEqual({os.path.dirname(path) for _file_id, path in self.files(self.target).values()}, {"樂譜/春江花月夜", "樂譜/將進酒"})
        self.google.drive.fail_renames = None
        self.core = self.started()
        self.settle()
        self.assertEqual({os.path.dirname(path) for _file_id, path in self.files(self.target).values()}, {"樂譜/將進酒"})
        self.assertTrue(self.google.drive.is_trashed(folder_id))

    def test_only_the_computer_that_moved_it_makes_the_folder(self):
        """移到還沒有資料夾的一首：另一台同時看到了也不建，不然會有兩個同名的資料夾"""
        other = self.started("另一台")
        piece_id = self.core.create_piece("雨夜花")
        self.settle()
        other.look()
        self.jobs.advance(60)
        empty = self.core.view.piece(piece_id).place
        self.core.move_scores(self.source, empty, self.planned(self.core, self.source, empty, "琵琶"))
        while not any(row["edition_id"] == empty.edition_id and row["drive_file_id"] for row in self.rows_of(SHEET_PARTS)):
            self.assertTrue(self.jobs.one_more())
        other.look()
        while self.jobs.busy:  # 另一台剛排進來的先做
            self.jobs.step_newest()
        self.settle()
        made = [file for file in self.google.drive.everything() if file.is_folder and file.name == "雨夜花"]
        self.assertEqual(len(made), 1)
        self.assertEqual(self.files(empty)["琵琶"][1], "樂譜/雨夜花/01-雨夜花-琵琶.pdf")
        self.assertEqual(self.shown(other), self.shown(self.core))

    def test_a_file_registered_again_after_a_while_goes_to_the_piece_it_is_in_now(self):
        """移過去之後那一首刪掉了，別台又把原本那一列放回來：檔回到原本那首的資料夾，名稱也是"""
        here = self.files(self.source)
        part = dict(self.row_of(SHEET_PARTS, id=self.core.view.at(self.source).voices[1].part_id))
        piece_id = self.core.create_piece("雨夜花")
        empty = self.core.view.piece(piece_id).place
        self.core.move_scores(self.source, empty, self.planned(self.core, self.source, empty, "琵琶"))
        self.settle()
        self.core.remove_piece(piece_id)
        self.settle()
        self.edit(self.core, SHEET_PARTS, part["id"], **{key: part[key] for key in REGISTER})
        self.settle()
        self.assertEqual(self.files(self.source), here)

    def test_two_computers_moving_the_same_score_to_two_pieces_both_get_it(self):
        """兩台同時把琵琶移到不同的兩首：兩首都有，各自一個檔，之後換一首的不會動到另一首"""
        piece_id = self.core.create_piece("雨夜花")
        self.settle()
        other, here = self.started("另一台"), self.files(self.source)
        third, old = self.core.view.piece(piece_id).place, dict(self.table(self.core, self.source))["琵琶"]
        self.core.move_scores(self.source, self.target, self.planned(self.core, self.source, self.target, "琵琶"))
        other.move_scores(self.source, third, self.planned(other, self.source, third, "琵琶"))
        self.jobs.advance(60)
        other.look()
        self.jobs.advance(60)
        self.core.look()
        self.settle()
        files = {self.files(self.target)["琵琶"], self.files(third)["琵琶"]}
        self.assertEqual({path for _file_id, path in files}, {"樂譜/將進酒/02-將進酒-琵琶.pdf", "樂譜/雨夜花/01-雨夜花-琵琶.pdf"})
        self.assertIn(here["琵琶"][0], {file_id for file_id, _path in files})
        for core in (self.core, other):
            self.assertEqual([dict(self.table(core, place))["琵琶"] for place in (self.target, third)], [old, old])

    def test_a_score_another_computer_has_not_sent_yet_is_not_moved(self):
        """別台剛放的，試算表上看得到、檔還沒傳好：移走的話沒有人傳它"""
        other = self.started("另一台")
        path = numbered_pdf(os.path.join(self.outside, "新的琵琶.pdf"), "NEW")
        other.put_score(*self.source[:2], other.view.at(self.source).voices[1].part_id, path)
        while self.row_of(SHEET_PARTS, id=self.core.view.at(self.source).voices[1].part_id)["md5"] == self.core.view.at(self.source).voices[1].md5:
            self.assertTrue(self.jobs.one_more())
        with unittest.mock.patch.object(self.core._store, "score_path", return_value=""):
            with self.assertRaises(ScoreNotHere):
                self.core.move_scores(self.source, self.target, self.planned(self.core, self.source, self.target, "琵琶"))
        self.core.look()
        self.settle()
        self.core.move_scores(self.source, self.target, self.planned(self.core, self.source, self.target, "琵琶"))
        self.settle()
        with open(path, "rb") as f:
            self.assertEqual(dict(self.table(self.core, self.target))["琵琶"], f.read())

    def test_files_that_belong_to_people_are_not_written_or_thrown_away(self):
        """要換掉的那首登記的是人自己的檔：另外傳一份、連結換了會說；移走的是人自己的檔：不丟"""
        here, there = self.files(self.source), self.files(self.target)
        away = self.google.drive.add_folder("我的譜")
        theirs = (here["二胡 I"][0], there["梆笛"][0])
        for file_id in theirs:
            self.google.drive.move(file_id, away)
        self.core.look()
        self.settle()
        before, old = {file_id: self.google.drive.file(file_id) for file_id in theirs}, dict(self.table(self.core, self.source))
        self.core.move_scores(self.source, self.target, self.planned(self.core, self.source, self.target, "梆笛", "二胡 I"))
        self.settle()
        now = {file_id: self.google.drive.file(file_id) for file_id in theirs}
        self.assertEqual({key: (f.name, f.parents, f.md5, f.trashed) for key, f in now.items()}, {
            key: (f.name, f.parents, f.md5, f.trashed) for key, f in before.items()
        })
        after = self.files(self.target)
        self.assertNotIn(after["梆笛"][0], theirs)
        self.assertEqual((after["二胡 I"][0], after["梆笛"][1]), (there["二胡 I"][0], "樂譜/將進酒/01-將進酒-梆笛.pdf"))
        self.assertEqual([place.voice for place in self.core.take_relinked()], ["梆笛"])
        table = dict(self.table(self.core, self.target))
        self.assertEqual((table["梆笛"], table["二胡 I"]), (old["梆笛"], old["二胡 I"]))
        self.core.undo()
        self.settle()
        self.assertEqual({key: self.google.drive.file(key).md5 for key in theirs}, {key: f.md5 for key, f in before.items()})

    def test_files_people_put_elsewhere_stay_there(self):
        """人把檔搬到自己的資料夾，或譜庫裡別的地方：移到別首時不搬、不改名"""
        here = self.files(self.source)
        away = self.google.drive.add_folder("我的譜")
        folder_id = self.row_of(SHEET_EDITIONS, id=self.source.edition_id)["drive_folder_id"]
        scores, = self.google.drive.file(folder_id).parents
        self.google.drive.move(here["琵琶"][0], away)
        self.google.drive.move(here["梆笛"][0], self.google.drive.add_folder("借給高雄的", scores))
        self.core.look()
        self.settle()
        at = {name: self.drive_path(here[name][0]) for name in ("琵琶", "梆笛")}
        self.core.create_piece("雨夜花")
        empty = self.core.view.pieces[-1].places[0].place
        self.core.move_scores(self.source, empty, self.planned(self.core, self.source, empty, "梆笛", "琵琶"))
        self.settle()
        self.assertEqual({name: file_id for name, (file_id, _path) in self.files(empty).items()}, {name: here[name][0] for name in at})
        self.assertEqual(self.drive_path(here["琵琶"][0]), at["琵琶"])
        self.assertEqual(os.path.dirname(self.drive_path(here["梆笛"][0])), os.path.dirname(at["梆笛"]))

    def test_a_movement_folder_of_an_old_library_named_by_people_is_still_where_it_was(self):
        """舊的泠靈建的樂章子資料夾，人改過名稱：沒有記過是哪一個、名稱也對不上，檔照樣跟著譜搬走；資料夾的名稱不動"""
        file_id, folder_id, home = self.moved_out_of_an_old_movement(lambda _file_id, folder_id: self.google.drive.call(folder_id, "我的夏天"))
        self.assertEqual(self.google.drive.file(file_id).parents, (home,))
        self.assertEqual(self.google.drive.file(folder_id).name, "我的夏天")

    def test_a_file_people_put_in_their_own_folder_inside_the_piece_stays_there(self):
        """人在那一首的資料夾裡自己建了一個，把檔搬進去：樂章的子資料夾還在，看得出是人搬的，移到別首時不搬"""
        def put_away(file_id: str, folder_id: str) -> None:
            """自己建一個，跟樂章的子資料夾並排"""
            made = self.google.drive.add_folder("我的夏天", self.google.drive.file(folder_id).parents[0])
            self.google.drive.move(file_id, made)
        file_id, _folder_id, _home = self.moved_out_of_an_old_movement(put_away)
        self.assertTrue(self.drive_path(file_id).startswith("樂譜/四季（盧亮輝）/我的夏天/"))

    def moved_out_of_an_old_movement(self, meanwhile) -> tuple:
        """舊的泠靈放的一份，人在 Drive 上動過它的資料夾之後，移到剛建好的一首

        Args:
            meanwhile: 人做了什麼，收到那份檔與樂章的子資料夾

        Returns:
            （那份檔，原本的子資料夾，那首的資料夾）
        """
        suite = next(piece for piece in self.core.view.pieces if piece.title == "四季")
        place = next(each.place for each in suite.places if each.movement and movable(self.core.view.at(each.place)))
        row = movable(self.core.view.at(place))[0]
        file_id = self.row_of(SHEET_PARTS, id=row.part_id)["drive_file_id"]
        folder_id, = self.google.drive.file(file_id).parents
        meanwhile(file_id, folder_id)
        self.core.look()
        self.settle()
        piece_id = self.core.create_piece("雨夜花")
        empty = self.core.view.piece(piece_id).place
        self.core.move_scores(place, empty, planned_moves(
            self.core.view.at(place), self.core.view.at(empty), [row.part_id], self.core.view.book,
        ))
        self.settle()
        self.assertEqual([registered for registered, _path in self.files(empty).values()], [file_id])
        return file_id, folder_id, self.row_of(SHEET_EDITIONS, id=self.core.view.at(empty).edition_id)["drive_folder_id"]


if __name__ == "__main__":
    unittest.main()
