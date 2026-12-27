# -*- coding: utf-8 -*-
"""
改了曲名、作曲、樂章、版本名稱、聲部順序或檔名格式之後，Drive 上的資料夾與檔名跟著改，連結不變（core/catalog_renames.py、
services/catalog_renames.py），從譜庫核心改
"""
import itertools
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from core.catalog_constants import CHANGED_ON_SHEET, SHEET_EDITIONS, SHEET_MOVEMENTS, SHEET_OVERVIEW, SHEET_PARTS, SHEET_PIECES
from core.catalog_errors import CatalogErrorKind
from core.catalog_status import StatusKind, Why
from core.piece_info import InfoField
from services.catalog_core import CatalogCore
from tests.catalog_core_case import GoogleCoreTestCase, add_places

FILES = ("00-春天-總譜.pdf", "01-春天-梆笛.pdf", "02-春天-二胡.pdf")


class RenamesTestCase(GoogleCoreTestCase):
    """一台電腦匯入「春天」（梆笛、二胡），傳好了"""

    def setUp(self):
        super().setUp()
        self.core = self.started()
        self.piece = self.import_into(self.core, self.folder("春天", *FILES))
        self.jobs.advance(60)
        self.edition = next(row["id"] for row in self.rows(SHEET_EDITIONS) if row["piece_id"] == self.piece)

    def rows(self, sheet: str) -> list:
        """這台電腦上一張工作表的每一列"""
        return list(self.kept(self.core).rows[sheet].values())

    def paths(self) -> dict:
        """這一首登記的每一份譜：Drive 檔的 ID → 在 Drive 上的哪裡"""
        editions = {row["id"] for row in self.rows(SHEET_EDITIONS) if row["piece_id"] == self.piece}
        return {
            row["drive_file_id"]: self.drive_path(row["drive_file_id"]) for row in self.rows(SHEET_PARTS)
            if row["edition_id"] in editions and row["drive_file_id"]
        }

    def names(self) -> list:
        """同上，只要在哪裡，依名稱"""
        return sorted(self.paths().values())

    def finish(self, core: CatalogCore = None) -> None:
        """等到全部做好"""
        self.jobs.advance(60)
        status = (core or self.core).status
        self.assertEqual((status.kind, status.unsent, status.not_sent), (StatusKind.COMPLETE, 0, ()))

    def with_places(self) -> dict:
        """再加上第二個版本與兩個樂章，每一處都有譜；回傳樂章的編號 → 名稱"""
        self.core._change(lambda edits: add_places(edits, self.piece))
        for row in self.rows(SHEET_PARTS):
            if not row["md5"] and row["edition_id"] in {each["id"] for each in self.rows(SHEET_EDITIONS) if each["piece_id"] == self.piece}:
                self.replace_score(self.core, row["id"], os.path.join(self.folder(row["id"], "a.pdf"), "a.pdf"))
        self.finish()
        return {row["id"]: row["name"] for row in self.rows(SHEET_MOVEMENTS) if row["piece_id"] == self.piece}


class TestWhatFollows(RenamesTestCase):
    """改什麼，哪裡跟著改"""

    def test_the_title_changes_the_folder_and_every_file(self):
        before = self.paths()
        self.edit(self.core, SHEET_PIECES, self.piece, title="四季")
        self.finish()
        after = self.paths()
        self.assertEqual(set(after), set(before))
        self.assertEqual(sorted(after.values()), ["樂譜/四季/00-四季-總譜.pdf", "樂譜/四季/01-四季-梆笛.pdf", "樂譜/四季/02-四季-二胡.pdf"])
        self.assertEqual({row["file_name"] for row in self.rows_of(SHEET_PARTS) if row["drive_file_id"] in after}, {
            "00-四季-總譜.pdf", "01-四季-梆笛.pdf", "02-四季-二胡.pdf",
        })

    def test_undoing_it_changes_them_back(self):
        before = self.paths()
        self.edit(self.core, SHEET_PIECES, self.piece, title="四季")
        self.finish()
        self.core.undo()
        self.finish()
        self.assertEqual(self.paths(), before)
        self.core.redo()
        self.finish()
        self.assertIn("樂譜/四季/01-四季-梆笛.pdf", self.names())

    def test_the_arranger_only_changes_the_folder(self):
        self.edit(self.core, SHEET_PIECES, self.piece, arranger="彭修文")
        self.finish()
        self.assertEqual(self.names()[1], "樂譜/春天（彭修文 編曲）/01-春天-梆笛.pdf")

    def test_the_order_of_the_voices_changes_the_numbers(self):
        flute, erhu = (voice.part_id for voice in self.core.view.piece(self.piece).voices)
        self.core.move_voice(flute, erhu, self.core.view.piece(self.piece).voices[1].section)
        self.finish()
        self.assertEqual(self.names()[1:], ["樂譜/春天/01-春天-二胡.pdf", "樂譜/春天/02-春天-梆笛.pdf"])

    def test_the_name_of_a_voice(self):
        self.core.rename_voice(self.core.view.piece(self.piece).voices[0].part_id, "曲笛")
        self.finish()
        self.assertEqual(self.names()[1], "樂譜/春天/01-春天-曲笛.pdf")

    def test_the_format_changes_every_file_in_the_library(self):
        released = [row["drive_file_id"] for row in self.rows(SHEET_PARTS) if row["drive_file_id"] not in self.paths() and row["drive_file_id"]]
        self.core.set_file_format("{聲部} {序號}")
        self.finish()
        self.assertEqual(self.names(), ["樂譜/春天/二胡 02.pdf", "樂譜/春天/梆笛 01.pdf", "樂譜/春天/總譜 00.pdf"])
        self.assertTrue(released)
        for file_id in released:
            self.assertRegex(self.google.drive.file(file_id).name, r"^\S+.* \d\d\.pdf$")
        self.core.undo()
        self.finish()
        self.assertEqual(self.names()[1], "樂譜/春天/01-春天-梆笛.pdf")

    def test_movements_and_editions_have_folders_of_their_own(self):
        movements = self.with_places()
        movement = next(iter(movements))
        self.edit(self.core, SHEET_MOVEMENTS, movement, movement_number="Ⅳ", name="水鄉綠野")
        for row in self.rows(SHEET_EDITIONS):
            if row["piece_id"] == self.piece:
                self.edit(self.core, SHEET_EDITIONS, row["id"], edition_label=f"新{row['edition_label'] or '版'}")
        before = self.paths()
        self.finish()
        self.assertEqual(set(self.paths()), set(before))
        labels = {row["id"]: row["edition_label"] for row in self.rows(SHEET_EDITIONS)}
        for row in self.rows(SHEET_PARTS):
            if row["drive_file_id"] in before:
                path = self.paths()[row["drive_file_id"]].split("/")
                self.assertEqual(path[1], "春天")
                self.assertEqual(path[2], labels[row["edition_id"]])
                if row["movement_id"] == movement:
                    self.assertEqual(path[3], "Ⅳ 水鄉綠野")
                    self.assertIn("-水鄉綠野-", path[4])

    def test_a_whole_piece_that_becomes_a_movement_moves_into_its_folder(self):
        before = self.paths()
        movement = self.core.set_info(self.piece, "", self.edition, InfoField.MOVEMENT, "水鄉綠野")
        self.core.set_info(self.piece, movement, self.edition, InfoField.NUMBER, "4")
        self.finish()
        self.assertEqual(set(self.paths()), set(before))
        self.assertEqual(self.names()[1], "樂譜/春天/Ⅳ 水鄉綠野/01-水鄉綠野-梆笛.pdf")
        self.core.undo()
        self.core.undo()
        self.finish()
        self.assertEqual(self.paths(), before)
        self.assertEqual([file.name for file in self.google.drive.everything() if "水鄉" in file.name and not self.google.drive.is_trashed(file.id)], [])

    def test_a_format_that_cannot_be_used_moves_nothing(self):
        before = self.paths()
        self.core._change(lambda edits: edits.add("社團設定", {"鍵": "檔名格式", "值": "{曲名}"}))
        self.finish()
        self.assertEqual(self.paths(), before)


class TestWhoseName(RenamesTestCase):
    """人取的名稱不動"""

    def test_a_name_given_on_drive_stays(self):
        mine, other = (next(file for file, path in self.paths().items() if voice in path) for voice in ("梆笛", "二胡"))
        self.google.drive.rename_or_move(mine, name="一號笛.pdf")
        self.edit(self.core, SHEET_PIECES, self.piece, title="四季")
        self.finish()
        self.assertEqual((self.paths()[mine], self.paths()[other]), ("樂譜/四季/一號笛.pdf", "樂譜/四季/02-四季-二胡.pdf"))

    def test_a_file_pasted_on_the_sheet_keeps_its_name(self):
        other = self.started("另一台")
        part = self.core.view.piece(self.piece).voices[0].part_id
        mine = self.google.drive.add_file("一號笛.pdf", self.released.root, b"%PDF-1.4 pasted")
        row = next(number for number, line in enumerate(self.sheets.rows(SHEET_PARTS), start=1) if line and line[0] == part)
        for column, value in (("Drive 檔案 ID", mine), ("檔名", "一號笛.pdf"), ("在哪裡改的", CHANGED_ON_SHEET)):
            self.sheets.set_cell(SHEET_PARTS, self.sheets.cell_of(SHEET_PARTS, column, row), value)
        self.sheets.touch()
        for core in (self.core, other):
            core.look()
            self.jobs.advance(60)
        self.assertEqual(self.google.drive.file(mine).name, "一號笛.pdf")

    def test_two_computers_that_renamed_it_differently_agree_in_the_end(self):
        """兩台先後照不同的先後改了同一份，後寫的那一台又不是最後改 Drive 的那一台"""
        other = self.started("另一台")
        file_id = next(file for file, path in self.paths().items() if "二胡" in path)
        self.core.add_voice(self.piece, "", "曲笛", self.core.view.piece(self.piece).voices[0].part_id)
        self.jobs.advance(4)
        added = next(voice.part_id for voice in other.view.piece(self.piece).voices if voice.name == "二胡")
        other.rename_voice(added, "中胡")
        for _time in range(3):
            for core in (self.core, other):
                core.look()
            self.jobs.advance(60)
        self.assertEqual(self.drive_path(file_id), "樂譜/春天/03-春天-中胡.pdf")

    def test_a_folder_named_on_drive_stays(self):
        folder = next(row["drive_folder_id"] for row in self.rows(SHEET_EDITIONS) if row["piece_id"] == self.piece)
        self.google.drive.rename_or_move(folder, name="我的春天")
        self.edit(self.core, SHEET_PIECES, self.piece, title="四季")
        self.finish()
        self.assertEqual(self.names()[1], "樂譜/我的春天/01-四季-梆笛.pdf")

    def test_opening_an_older_library_renames_nothing(self):
        files = {file.id: file.name for file in self.google.drive.everything()}
        other = self.started("另一台")
        self.finish(other)
        self.assertEqual({file.id: file.name for file in self.google.drive.everything()}, files)

    def test_an_older_name_follows_once_the_piece_changes(self):
        part = next(row for row in self.rows(SHEET_PARTS) if row["drive_file_id"].startswith("released-") and row["instrument_name"])
        edition = self.kept(self.core).rows[SHEET_EDITIONS][part["edition_id"]]
        self.edit(self.core, SHEET_PIECES, edition["piece_id"], title="新的曲名")
        self.finish()
        self.assertIn("新的曲名", self.drive_path(part["drive_file_id"]))


class TestElsewhere(RenamesTestCase):
    """別台、試算表上改的"""

    def test_changed_on_the_sheet_and_put_back(self):
        before = self.paths()
        rows = self.sheets.rows(SHEET_OVERVIEW)
        number = next(number for number, row in enumerate(rows, start=1) if "春天" in row)
        self.sheets.set_cell(SHEET_OVERVIEW, self.sheets.cell_of(SHEET_OVERVIEW, "曲名", number), "四季")
        self.sheets.touch()
        self.core.look()
        self.finish()
        self.assertIn("樂譜/四季/01-四季-梆笛.pdf", self.names())
        self.core.put_back(self.core.elsewhere.on_sheet[0])
        self.finish()
        self.assertEqual(self.paths(), before)

    def test_the_other_computer_finds_nothing_left_to_do(self):
        other = self.started("另一台")
        self.edit(self.core, SHEET_PIECES, self.piece, title="四季")
        self.finish()
        names = self.names()
        other.look()
        self.finish(other)
        self.assertEqual(self.names(), names)
        self.assert_same_as_google(other)

    def test_both_change_the_title_and_the_names_follow_the_one_chosen(self):
        other = self.started("另一台")
        self.edit(self.core, SHEET_PIECES, self.piece, title="四季")
        self.edit(other, SHEET_PIECES, self.piece, title="春光")
        self.jobs.advance(60)
        waiting = next(core for core in (self.core, other) if core.elsewhere.to_choose)
        waiting.choose(waiting.elsewhere.to_choose[0], 0)
        for _time in range(2):
            for core in (self.core, other):
                core.look()
            self.jobs.advance(60)
        title = self.core.view.piece(self.piece).title
        self.assertEqual(title, other.view.piece(self.piece).title)
        self.assertEqual(self.names()[1], f"樂譜/{title}/01-{title}-梆笛.pdf")


class TestInterrupted(RenamesTestCase):
    """中斷"""

    def test_every_request_fails_once(self):
        """改曲名又接著改回去之前、之後，每一個請求各失敗一次：沒生效與回應沒收到，做到一半關掉再開"""
        self.edit(self.core, SHEET_PIECES, self.piece, title="四季")
        start = self.google.requests
        self.finish()
        count = self.google.requests - start
        self.assertLess(count, 25)
        titles = itertools.cycle(("春天", "四季"))
        for number, applied, reopen in itertools.product(range(1, count + 1), (False, True), (False, True)):
            title = next(titles)
            with self.subTest(number=number, applied=applied, reopen=reopen):
                self.edit(self.core, SHEET_PIECES, self.piece, title=title)
                self.google.fail_at(self.google.requests + number, CatalogErrorKind.OFFLINE, applied=applied)
                self.jobs.advance(4)
                if reopen:
                    self.core.stop()
                    self.core = self.started()
                self.jobs.advance(120)
                self.finish()
                self.google.stop_failing()
                self.assertEqual(self.names()[1], f"樂譜/{title}/01-{title}-梆笛.pdf")

    def test_changed_again_when_the_answer_never_came(self):
        self.edit(self.core, SHEET_PIECES, self.piece, title="四季")
        self.google.fail_next(CatalogErrorKind.OFFLINE, times=0)
        while not any("四季" in path for path in self.names()):
            self.jobs.advance(1) if not self.jobs.busy else self.jobs.step()
        self.edit(self.core, SHEET_PIECES, self.piece, title="春光")
        self.core.stop()
        self.core = self.started()
        self.finish()
        self.assertEqual(self.names()[1], "樂譜/春光/01-春光-梆笛.pdf")

    def test_what_cannot_be_renamed_is_told_and_does_not_keep_the_window_open(self):
        self.google.drive.fail_renames = CatalogErrorKind.NO_PERMISSION
        self.edit(self.core, SHEET_PIECES, self.piece, title="四季")
        self.jobs.advance(60)
        status = self.core.status
        self.assertEqual((status.unsent, [each.why for each in status.not_sent]), (0, [Why.NOT_RENAMED]))
        self.assertEqual(status.not_sent[0].place.title, "四季")
        self.google.drive.fail_renames = None
        self.core.start()
        self.finish()
        self.assertEqual(self.names()[1], "樂譜/四季/01-四季-梆笛.pdf")

    def test_a_score_going_up_is_renamed_afterwards(self):
        part = self.core.view.piece(self.piece).voices[0].part_id
        self.replace_score(self.core, part, os.path.join(self.folder("新的", "a.pdf"), "a.pdf"))
        self.edit(self.core, SHEET_PIECES, self.piece, title="四季")
        self.finish()
        self.assertEqual(self.names()[1], "樂譜/四季/01-四季-梆笛.pdf")


class TestUndecided(RenamesTestCase):
    """還沒選好、還在垃圾桶裡的先等"""

    def test_while_the_order_is_undecided_nobody_renames_back_and_forth(self):
        other = self.started("另一台")
        flute, erhu = (voice.part_id for voice in self.core.view.piece(self.piece).voices)
        for core, name in ((self.core, "曲笛"), (other, "新笛")):
            core.rename_voice(flute, name)
        self.jobs.advance(60)
        for _time in range(3):
            for core in (self.core, other):
                core.start()
            self.jobs.advance(60)
        requests = self.google.requests
        self.jobs.advance(1800)
        self.assertEqual(self.google.requests, requests)
        waiting = next(core for core in (self.core, other) if core.elsewhere.to_choose)
        waiting.choose(waiting.elsewhere.to_choose[0], 0)
        for _time in range(2):
            self.jobs.advance(60)
            for core in (self.core, other):
                core.look()
        self.jobs.advance(60)
        name = self.core.view.piece(self.piece).voices[0].name
        self.assertEqual((name, self.names()[1]), (other.view.piece(self.piece).voices[0].name, f"樂譜/春天/01-春天-{name}.pdf"))

    def test_a_piece_taken_back_after_the_format_changed_gets_the_new_names(self):
        self.core.remove_piece(self.piece)
        self.finish()
        self.core.set_file_format("{聲部} {序號}")
        self.finish()
        self.core.take_back(self.core.thrown[0].mark)
        self.finish()
        self.assertEqual(self.names(), ["樂譜/春天/二胡 02.pdf", "樂譜/春天/梆笛 01.pdf", "樂譜/春天/總譜 00.pdf"])


class TestHowManyRequests(RenamesTestCase):
    """請求數"""

    def test_typing_several_fields_renames_once(self):
        start = self.google.drive_requests
        for title in ("四", "四季", "四季組曲"):
            self.edit(self.core, SHEET_PIECES, self.piece, title=title)
            self.jobs.advance(1)
        self.finish()
        self.assertLessEqual(self.google.drive_requests - start, 12)

    def test_the_whole_library_takes_one_request_a_file_and_a_few_a_piece(self):
        """一份一個請求，每首另外看幾個；聲部多的那首不會多看"""
        big = self.import_into(self.core, self.folder("大曲", *(f"{number:02}-大曲-二胡{number}.pdf" for number in range(1, 31))))
        self.finish()
        files, start = self.core.view.files_on_drive, self.google.drive_requests
        self.core.set_file_format("{聲部} {序號}")
        for _time in range(10):
            self.jobs.advance(60)
        self.finish()
        self.assertLessEqual(self.google.drive_requests - start, files + 4 * len(self.core.view.pieces) + 20)
        self.assertTrue(self.core.view.piece(big))

    def test_closed_half_way_through_the_library_it_goes_on(self):
        self.core.set_file_format("{聲部} {序號}")
        while not any(path.endswith("梆笛 01.pdf") for path in self.names()):
            self.jobs.advance(1) if not self.jobs.busy else self.jobs.step()
        self.core.stop()
        self.jobs.advance(1)
        self.core = self.started()
        self.finish()
        self.assertEqual(self.names(), ["樂譜/春天/二胡 02.pdf", "樂譜/春天/梆笛 01.pdf", "樂譜/春天/總譜 00.pdf"])
        self.assertEqual(self.core.view.file_format, "{聲部} {序號}")

    def test_what_does_not_change_a_name_asks_drive_nothing_more(self):
        self.edit(self.core, SHEET_PIECES, self.piece, notes="先送一次")
        self.finish()
        start = self.google.drive_requests
        self.edit(self.core, SHEET_PIECES, self.piece, notes="再送一次")
        self.finish()
        self.assertLessEqual(self.google.drive_requests - start, 2)


if __name__ == "__main__":
    unittest.main()
