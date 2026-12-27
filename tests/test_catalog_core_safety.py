# -*- coding: utf-8 -*-
"""
送到 Google 的路上不能無聲弄丟的：馬上改回去、回應沒收到、兩台同時送、有人在 Drive 上刪了東西

每一種都先有人這樣弄丟過（規格 #155 工單 #211 的審查）；亂做一通的在 tests/test_catalog_core_random.py。
"""
import itertools
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from core.catalog_constants import SHEET_COMPOSERS, SHEET_EDITIONS, SHEET_OVERVIEW, SHEET_PARTS, SHEET_PIECES, STAMPS
from core.catalog_errors import CatalogError, CatalogErrorKind
from core.catalog_status import StatusKind, Why
from services.catalog_core import CatalogCore
from services.catalog_sending import QUIET_SECONDS
from services.catalog_service import CatalogService
from tests.catalog_core_case import GoogleCoreTestCase
from tests.synthetic_pdfs import numbered_pdf

# 送一次的第幾個請求是寫入：列出工作表、讀、寫
WRITE = 3


class SafetyTestCase(GoogleCoreTestCase):
    """讀好了的電腦"""

    def piece(self, core: CatalogCore, title: str = "望春風") -> str:
        """一首曲目的編號"""
        return next(entry.id for entry in core.view.pieces if entry.title == title)

    def part(self, core: CatalogCore, voice: str = "梆笛", title: str = "望春風") -> dict:
        """一個聲部在這台電腦上的那一列"""
        voices = core.view.piece(self.piece(core, title)).voices
        return self.row(core, SHEET_PARTS, next(row.part_id for row in voices if row.name == voice))

    def row(self, core: CatalogCore, sheet: str, row_id: str) -> dict:
        """這台電腦上的一列；沒有時為 None"""
        return self.kept(core).rows[sheet].get(row_id)

    def there(self, sheet: str, row_id: str) -> dict:
        """Google 上的那一列；沒有時為 None"""
        return next((row for row in self.rows_of(sheet) if row["id"] == row_id), None)

    def new_score(self, core: CatalogCore, part: dict, text: str) -> str:
        """換一份譜，回傳新的內容"""
        return self.replace_score(core, part["id"], numbered_pdf(os.path.join(self.outside, f"{text}.pdf"), text))

    def reopened(self, core: CatalogCore) -> CatalogCore:
        """關掉再開，讀完送完"""
        core.stop()
        return self.started()

    def assert_sent(self, core: CatalogCore):
        """都傳好了，沒有要人選的"""
        status = core.status
        self.assertEqual((status.kind, status.unsent, status.to_choose), (StatusKind.COMPLETE, 0, 0), status)


class TestReplacedAndPutBack(SafetyTestCase):
    """換了一份譜又馬上改回去：Drive 上要換回原本的那一份"""

    def test_before_the_sheet_knew(self):
        core = self.started()
        part = self.part(core)
        new = self.new_score(core, part, "新的")
        self.jobs.finish()
        self.assertEqual(self.google.drive.file(part["drive_file_id"]).md5, new, "已經到 Drive 了")
        self.edit(core, SHEET_PARTS, part["id"], md5=part["md5"])
        self.assertEqual(core.status.unsent, 1)
        self.jobs.advance(60)
        self.assertEqual(self.google.drive.file(part["drive_file_id"]).md5, part["md5"])
        self.assert_sent(core)
        self.assertEqual(self.part(self.started("別台"))["md5"], part["md5"])
        self.assertEqual(self.part(self.reopened(core))["md5"], part["md5"])

    def test_while_it_was_going_up(self):
        for applied in (True, False):
            with self.subTest(applied=applied):
                core = self.started()
                part = self.part(core)
                self.new_score(core, part, f"新的 {applied}")
                self.google.fail_at(self.google.requests + 2, CatalogErrorKind.OFFLINE, applied=applied)
                self.jobs.finish()
                self.edit(core, SHEET_PARTS, part["id"], md5=part["md5"])
                core = self.reopened(core)
                self.assertEqual(self.google.drive.file(part["drive_file_id"]).md5, part["md5"])
                self.assertEqual(self.part(core)["md5"], part["md5"])
                self.assert_sent(core)

    def test_while_the_catalog_was_being_read(self):
        core = self.started()
        part = self.part(core)
        self.new_score(core, part, "新的")
        self.jobs.finish()
        read, on_drive = self.google.drive.list_files, []

        def slow(*given):
            """列出 Drive 上的檔之後、合進來之前，改回去的那一份傳好了"""
            found = read(*given)
            del self.google.drive.list_files
            self.edit(core, SHEET_PARTS, part["id"], md5=part["md5"])
            self.jobs.finish()
            on_drive.append(self.google.drive.file(part["drive_file_id"]).md5)
            return found
        self.google.drive.list_files = slow
        self.sheets.set_cell(SHEET_PIECES, self.sheets.cell_of(SHEET_PIECES, "備註", 2), "別台改的")
        core.look()
        self.jobs.finish()
        self.assertEqual(on_drive, [part["md5"]])
        self.assertEqual(self.part(core)["md5"], part["md5"])
        self.jobs.advance(60)
        self.assert_sent(core)

    def test_before_the_original_was_downloaded(self):
        other, core = self.started("別台"), self.computer()
        part = self.part(other)
        theirs = self.new_score(other, part, "別台換的")
        self.jobs.advance(60)
        self.google.drive.corrupt_downloads(part["drive_file_id"])
        core.start()
        self.jobs.advance(60)
        self.new_score(core, part, "又換了")
        self.jobs.advance(60)
        self.assertEqual(core.score_path(theirs), "", "別台換的那一份一直沒有抄下來")
        self.edit(core, SHEET_PARTS, part["id"], md5=theirs)
        self.jobs.advance(60)
        self.assertEqual(self.google.drive.file(part["drive_file_id"]).md5, theirs, "從 Drive 的舊版本拿回來")
        self.assertNotEqual(core.score_path(theirs), "")
        self.assert_sent(core)

    def test_a_replaced_score_whose_voice_is_deleted_is_deleted(self):
        core = self.started()
        part = self.part(core)
        self.new_score(core, part, "新的")
        self.jobs.finish()
        core.stop()
        core = self.computer()
        self.remove(core, (SHEET_PARTS, part["id"]))
        core.start()
        self.jobs.advance(60)
        self.assertIsNone(self.there(SHEET_PARTS, part["id"]))
        self.assert_sent(core)


class TestNoAnswer(SafetyTestCase):
    """寫進去了，回應沒收到，人又改回去"""

    def lose_the_answer(self, core: CatalogCore, looks: int = 0):
        """送一次，寫進去了但回應沒收到；looks 是送之前先看了幾個檔（要拿掉登記的）"""
        self.google.fail_at(self.google.requests + looks + WRITE, CatalogErrorKind.OFFLINE, applied=True)
        self.jobs.advance(QUIET_SECONDS)
        self.assertIs(core.status.kind, StatusKind.OFFLINE)

    def test_a_deleted_row_that_is_put_back_is_there_again(self):
        for reopen in (False, True):
            with self.subTest(reopen=reopen):
                core = self.started()
                part = self.part(core)
                self.remove(core, (SHEET_PARTS, part["id"]))
                self.lose_the_answer(core, looks=1)
                self.assertIsNone(self.there(SHEET_PARTS, part["id"]))
                self.put_back(core, (SHEET_PARTS, part))
                self.assertEqual(core.status.unsent, 1)
                core = self.reopened(core) if reopen else core
                self.jobs.advance(60)
                self.assertEqual(self.row(core, SHEET_PARTS, part["id"])["md5"], part["md5"])
                self.assertEqual(self.there(SHEET_PARTS, part["id"])["drive_file_id"], part["drive_file_id"])
                self.assert_sent(core)

    def test_a_whole_piece_deleted_before_a_crash_is_there_again(self):
        core = self.started()
        whole = self.whole_piece(core, self.piece(core))
        shown = self.shown(core)
        self.remove(core, *((sheet, row["id"]) for sheet, row in reversed(whole)))
        self.lose_the_answer(core)
        core.stop()
        core = self.computer()
        self.put_back(core, *whole)
        core.start()
        self.jobs.advance(60)
        self.assertCountEqual(self.shown(core), shown)
        self.assertCountEqual(self.shown(self.started("別台")), shown)
        self.assert_sent(core)

    def test_a_cell_put_back_is_put_back_on_google(self):
        core = self.started()
        piece = core.view.pieces[0].id
        before = self.row(core, SHEET_PIECES, piece)["notes"]
        self.edit(core, SHEET_PIECES, piece, notes="打錯")
        self.lose_the_answer(core)
        self.edit(core, SHEET_PIECES, piece, notes=before)
        self.assertEqual(core.status.unsent, 1)
        self.jobs.advance(60)
        self.assertEqual((self.there(SHEET_PIECES, piece)["notes"], self.row(core, SHEET_PIECES, piece)["notes"]), (before, before))
        self.assert_sent(core)

    def test_undone_while_a_write_that_worked_is_being_tried_again(self):
        """寫進去了，回應卻是斷線、出錯或達到用量上限；等著再試的時候人按了復原，在之後的每一個請求之前各試一次。復原要有效"""
        def rows(core) -> list:
            """曲目與分譜的每一列，照編號排（先後由 Google 那一邊決定），不含什麼時候、在哪裡改的"""
            found = self.kept(core).rows
            return sorted((
                {key: value for key, value in row.items() if key not in STAMPS}
                for sheet in (SHEET_PIECES, SHEET_PARTS) for row in found[sheet].values()
            ), key=lambda row: row["id"])
        for kind in (CatalogErrorKind.OFFLINE, CatalogErrorKind.OTHER, CatalogErrorKind.RATE_LIMITED):
            for name in ("改一格", "刪一個聲部", "換一份譜"):
                for number in itertools.count(1):
                    with self.subTest(kind=kind, name=name, number=number):
                        self.doCleanups()
                        self.setUp()
                        core, undone = self.started(), []
                        piece = core.view.piece(core.view.pieces[0].id)
                        voice, before = next(each for each in piece.voices if each.has_score), rows(core)
                        if name == "改一格":
                            self.edit(core, SHEET_PIECES, piece.id, notes="打錯")
                        elif name == "刪一個聲部":
                            core.remove_voice(voice.part_id)
                        else:
                            self.replace_score(core, voice.part_id, numbered_pdf(os.path.join(self.outside, "new.pdf"), "new"))
                        self.sheets.fail_write(1, kind, applied=True)
                        self.google.before_request(self.google.requests + number, lambda: undone.append(core.undo()))
                        self.jobs.advance(120)
                        if undone:
                            status = core.status
                            self.assertEqual((status.kind, status.unsent, status.to_choose), (StatusKind.COMPLETE, 0, 0))
                            self.assertEqual(rows(core), before)
                            core.start()  # 還沒送就復原的，什麼時候改的等再讀一次才照 Google 的
                            self.jobs.advance(60)
                            self.assert_same_as_google(core)
                    if not undone:
                        break
                self.assertGreater(number, 4)

    def on_both_sides(self, part_id: str, *cores) -> list:
        """一份分譜的內容：試算表寫的、Drive 上真的，與每台電腦的"""
        row = self.row_of(SHEET_PARTS, id=part_id)
        return [row["md5"], self.google.drive.file(row["drive_file_id"]).md5, *(self.row(core, SHEET_PARTS, part_id)["md5"] for core in cores)]

    def other_put_a_score(self) -> tuple:
        """兩台都一樣之後，那台換了一份：Drive 上是新的，試算表還沒寫。（這台，那台，分譜的編號，原本的 PDF，新的內容）"""
        here, there = self.started("這台"), self.started("那台")
        part_id = next(voice.part_id for voice in here.view.piece(self.piece(here)).voices if voice.name == "梆笛")
        before = numbered_pdf(os.path.join(self.outside, "原本的.pdf"), "原本的")
        self.replace_score(here, part_id, before)
        for core in (here, there):
            core.start()
            self.jobs.advance(60)
        new = self.replace_score(there, part_id, numbered_pdf(os.path.join(self.outside, "那台換的.pdf"), "那台換的"))
        while self.on_both_sides(part_id)[1] != new:
            self.jobs.step() if self.jobs.busy else self.jobs.advance(0.2)
        self.assertNotEqual(self.on_both_sides(part_id)[0], new, "試算表還沒寫")
        return here, there, part_id, before, new

    def test_a_fingerprint_written_after_the_file_was_changed_back_is_put_right(self):
        """這台看到那台換的、放回原本的；那台斷過線，之後才把它的內容寫進試算表：Drive 上是這台放的，試算表也要跟上"""
        here, there, part_id, before, _new = self.other_put_a_score()
        there.stop()
        here.start()
        self.jobs.advance(1)
        old = self.replace_score(here, part_id, before)
        self.jobs.advance(60)
        for core in (there, here, there):
            core.start()
            self.jobs.advance(120)
        self.assertEqual(self.on_both_sides(part_id, here, there), [old] * 4)

    def test_it_does_not_keep_asking_while_this_computer_has_another_content(self):
        """試算表寫的不是 Drive 上的，這台又換成別的、等人選：還不知道要寫哪一個，不會一直送請求"""
        here, there, part_id, _before, new = self.other_put_a_score()
        there.stop()
        here.stop()
        self.replace_score(here, part_id, numbered_pdf(os.path.join(self.outside, "這台換的.pdf"), "這台換的"))
        here.start()
        self.jobs.advance(300)
        self.assertEqual((here.status.kind, here.status.to_choose), (StatusKind.UNDECIDED, 1))
        requests = self.google.requests
        self.jobs.advance(600)
        self.assertEqual(self.google.requests, requests)
        here.choose(here.elsewhere.to_choose[0], 1)
        there.start()
        self.jobs.advance(300)
        self.assertEqual(self.on_both_sides(part_id, here, there), [new] * 4, "那台又連上，自己寫")

    def test_what_the_other_computer_is_about_to_write_is_left_to_it(self):
        """那台傳好了、正要寫試算表，這台剛好讀到：不搶著寫，才留得下是那台什麼時候換的"""
        here, there, part_id, _before, new = self.other_put_a_score()
        here.start()
        self.jobs.advance(120)
        self.assertEqual(self.on_both_sides(part_id, here, there), [new] * 4)
        self.assertEqual(self.row_of(SHEET_PARTS, id=part_id)["changed_by"], "那台")

    def test_an_import_taken_back_is_gone_from_google(self):
        core = self.started()
        piece = self.import_into(core, self.folder("將進酒", "01-將進酒-梆笛.pdf"))
        self.sheets.fail_write(1, CatalogErrorKind.OFFLINE, applied=True)
        self.jobs.advance(QUIET_SECONDS)
        self.assertIsNotNone(self.there(SHEET_PIECES, piece))
        self.remove(core, *((sheet, row["id"]) for sheet, row in reversed(self.whole_piece(core, piece))))
        self.assertGreater(core.status.unsent, 0)
        self.jobs.advance(60)
        self.assertIsNone(self.there(SHEET_PIECES, piece))
        self.assert_sent(core)


class TestDeletedWhileGoingUp(SafetyTestCase):
    """匯入的正在傳的時候整首刪掉，之後又放回去"""

    def files(self) -> list:
        """Drive 上這首的譜，不連同垃圾桶裡的：（檔名，ID）"""
        return sorted(
            (file.name, file.id) for file in self.google.drive.everything() if "將進酒" in file.name and file.md5 and not file.trashed
        )

    def test_the_files_go_to_the_trash_and_come_back(self):
        for put_back in (True, False):
            for number in itertools.count(1):
                with self.subTest(put_back=put_back, number=number):
                    core, removed = self.started(), []
                    whole = self.whole_piece(core, self.import_into(core, self.folder("將進酒", "01-將進酒-梆笛.pdf", "02-將進酒-二胡.pdf")))

                    def remove():
                        """整首刪掉"""
                        self.remove(core, *((sheet, row["id"]) for sheet, row in reversed(whole)))
                        removed.append(True)
                    self.google.before_request(self.google.requests + number, remove)
                    self.jobs.advance(60)
                    if removed:
                        self.assertEqual(self.files(), [], "傳上去了的都進垃圾桶")
                        if put_back:
                            self.put_back(core, *whole)  # 刪掉的時候還不知道 Drive 檔的那幾列
                            self.jobs.advance(60)
                            self.assertEqual([name for name, _file_id in self.files()], ["01-將進酒-梆笛.pdf", "02-將進酒-二胡.pdf"])
                            self.assert_same_as_google(core)
                        self.assert_sent(core)
                core.stop()
                self.doCleanups()
                self.setUp()
                if not removed:
                    break
            self.assertGreater(number, 8)


class TestTwoAtOnce(SafetyTestCase):
    """兩台差不多同時送：一台整個送完，剛好在另一台讀到與寫入之間"""

    def between_reading_and_writing(self, core: CatalogCore, other: CatalogCore):
        """core 送一次，other 在它讀到與寫入之間送完"""
        def send_the_other():
            """另一台整個送完"""
            other.send_now()
            self.jobs.step()
        self.google.before_request(self.google.requests + WRITE, send_the_other)
        core.send_now()
        self.jobs.advance(60)
        for each in (core, other):
            each.start()
        self.jobs.advance(60)

    def test_deleting_does_not_move_what_the_other_writes(self):
        first, second = self.started("甲"), self.started("乙")
        parts = [row["id"] for row in self.rows_of(SHEET_PARTS)]
        pieces = [row["id"] for row in self.rows_of(SHEET_PIECES)]
        self.remove(first, (SHEET_PARTS, parts[3]))
        self.edit(first, SHEET_PARTS, parts[-1], notes="甲改的")
        self.remove(second, (SHEET_PARTS, parts[0]))
        self.edit(second, SHEET_PIECES, pieces[1], notes="乙改的")
        self.between_reading_and_writing(first, second)
        self.assertEqual([row["id"] for row in self.rows_of(SHEET_PARTS)], [each for each in parts if each not in (parts[0], parts[3])])
        self.assertEqual([self.there(SHEET_PARTS, parts[-1])["notes"], self.there(SHEET_PIECES, pieces[1])["notes"]], ["甲改的", "乙改的"])
        for core in (first, second):
            self.assert_sent(core)
            self.assertEqual(list(self.kept(core).rows[SHEET_PARTS]), [row["id"] for row in self.rows_of(SHEET_PARTS)])

    def test_the_pages_are_written_on_the_right_row(self):
        for title, changed in (("花好月圓", "四季"), ("望春風", "將軍令"), ("四季", "望春風")):
            with self.subTest(deleted=title, changed=changed):
                first, second = self.started("甲"), self.started("乙")
                piece = self.piece(first, changed)
                self.edit(first, SHEET_PIECES, piece, notes="甲改的")
                self.remove(second, *((sheet, row["id"]) for sheet, row in reversed(self.whole_piece(second, self.piece(second, title)))))
                self.between_reading_and_writing(first, second)
                header, *lines = self.sheets.rows(SHEET_OVERVIEW)
                lines = [[*line, *[""] * len(header)] for line in lines]
                shown = {line[header.index("曲名")]: line[header.index("備註")] for line in lines}
                self.assertEqual(shown, {row["title"]: row["notes"] for row in self.rows_of(SHEET_PIECES)})
                self.assertEqual([name for name, notes in shown.items() if notes == "甲改的"], [changed])
                for core in (first, second):
                    self.assert_sent(core)
                    core.stop()
                self.doCleanups()
                self.setUp()

    def test_always_being_outrun_waits_longer_and_is_not_offline(self):
        core = self.started()
        piece = core.view.pieces[0].id
        overtaken = []

        def overtake():
            """每一次都有別台先寫"""
            overtaken.append(self.jobs.now())
            self.sheets.marked += 1
        self.sheets.before_each_write(overtake)
        self.edit(core, SHEET_PIECES, piece, notes="一直寫不進去")
        self.jobs.advance(QUIET_SECONDS)
        waits = [(later - sooner).total_seconds() for sooner, later in zip(overtaken, overtaken[1:])]
        self.assertEqual(waits, [0, 1, 2, 4, 8], "馬上重讀一次，再不行才隔久一點，有上限")
        self.assertEqual((core.status.kind, core.status.unsent), (StatusKind.UPLOADING, 1))
        self.jobs.advance(600)
        self.assertLess(len(overtaken), 200)
        self.assertEqual((core.status.kind, core.status.unsent), (StatusKind.NOT_UPDATED, 1), "不能說傳好了")
        self.sheets._before_writes.clear()
        self.jobs.advance(60)
        self.assertEqual(self.there(SHEET_PIECES, piece)["notes"], "一直寫不進去")
        self.assert_sent(core)

    def test_an_older_version_writing_at_the_same_time_keeps_its_rows(self):
        """舊版泠靈不帶寫入記號，擋不住它；程式用的工作表不刪列，它讀到的列號才還是對的"""
        core = self.started()
        parts = [row["id"] for row in self.rows_of(SHEET_PARTS)]
        older = CatalogService(self.sheets, self.google.drive)
        self.remove(core, (SHEET_PARTS, parts[0]))

        def send():
            """新版在它讀到與寫入之間送完"""
            core.send_now()
            self.jobs.step_newest()
        self.google.before_request(self.google.requests + WRITE, send)
        older.update_record(SHEET_PARTS, parts[4], {"notes": "舊版改的"})
        self.assertEqual({row["id"]: row["notes"] for row in self.rows_of(SHEET_PARTS) if row["notes"] == "舊版改的"}, {parts[4]: "舊版改的"})
        self.assertNotIn(parts[0], [row["id"] for row in self.rows_of(SHEET_PARTS)])

    def test_the_emptied_rows_are_not_taken_for_new_ones(self):
        core = self.started()
        parts = self.rows_of(SHEET_PARTS)
        last = self.sheets.cell_of(SHEET_PARTS, "在哪裡改的", 3)
        beside = chr(ord(last[0]) + 1) + last[1:]  # 人自己加在右邊的一欄
        self.sheets.set_cell(SHEET_PARTS, beside, "人寫的")
        self.remove(core, (SHEET_PARTS, parts[1]["id"]), (SHEET_PARTS, parts[-1]["id"]))
        self.jobs.advance(60)
        left = [row["id"] for row in parts[2:-1]]
        for _again in range(2):  # 別台打開時整理一次，舊的譜庫目錄還會排序
            other = self.started("別台")
            self.assertEqual([row["id"] for row in self.rows_of(SHEET_PARTS)], [parts[0]["id"], *left])
            self.assertEqual(self.shown(other), self.shown(core))
            other.stop()
            self.sheets.sort_rows(SHEET_PARTS, 0)
        piece = self.import_into(core, self.folder("將進酒", "01-將進酒-梆笛.pdf"))
        self.jobs.advance(60)
        self.assertEqual(self.started("別台").view.piece(piece).title, "將進酒")

    def test_a_composer_the_other_added_first_shows_at_once(self):
        first, second = self.started("甲"), self.started("乙")
        first._change(lambda edits: edits.add(SHEET_COMPOSERS, {"name": "周成龍", "name_short": "周氏"}))
        self.jobs.advance(60)

        def add_piece(edits):
            """同一位作曲家，還不知道另一台已經加了"""
            composer = edits.add(SHEET_COMPOSERS, {"name": "周成龍"})
            return edits.add(SHEET_PIECES, {"title": "將進酒", "composer_id": composer})
        piece, told = second._change(add_piece), []
        second.subscribe(lambda: told.append([entry.composer for entry in second.view.pieces if entry.id == piece]))
        self.google.fail_at(self.google.requests + WRITE, CatalogErrorKind.OFFLINE)
        self.jobs.advance(QUIET_SECONDS)
        self.assertEqual(told, [["周氏"]], "換成那一位的時候就要通知，不是等寫進去")
        self.jobs.advance(60)
        self.assert_sent(second)

    def test_the_same_score_replaced_on_both_is_asked_about(self):
        first, second = self.started("甲"), self.started("乙")
        part = self.part(first)
        contents = {self.new_score(first, part, "甲的"), self.new_score(second, part, "乙的")}
        update = self.google.drive.update_content

        def slow(*given):
            """甲看過 Drive 上還是原本的、正在傳的時候，乙整個換完"""
            del self.google.drive.update_content
            second.send_now()
            self.jobs.finish()
            self.jobs.advance(QUIET_SECONDS)
            return update(*given)
        self.google.drive.update_content = slow
        self.jobs.step()
        self.jobs.advance(60)
        for _again in range(2):
            for core in (first, second):
                core.start()
            self.jobs.advance(60)
        self.assertEqual((first.status.to_choose, second.status.to_choose), (1, 0))
        there = self.there(SHEET_PARTS, part["id"])["md5"]
        self.assertEqual({there, self.row(first, SHEET_PARTS, part["id"])["md5"]}, contents, "兩份都還說得出來")


class TestAskedAbout(SafetyTestCase):
    """兩台改到同一處，等人選的時候"""

    def test_a_score_both_replaced_is_not_said_to_be_uploading(self):
        first, second = self.started("甲"), self.started("乙")
        part = self.part(first)
        second.stop()
        theirs, mine = self.new_score(first, part, "甲的"), self.new_score(second, part, "乙的")
        self.jobs.advance(60)
        second.start()
        self.jobs.advance(60)
        status = second.status
        self.assertEqual((status.kind, status.unsent, status.to_choose), (StatusKind.UNDECIDED, 0, 1))
        self.assertFalse(status.will_send or status.can_retry)
        requests = self.google.requests
        self.jobs.advance(3600)
        self.assertEqual(self.google.requests, requests)
        self.assertEqual(self.google.drive.file(part["drive_file_id"]).md5, theirs)
        conflict, = self.kept(second).conflicts
        row = conflict.theirs[SHEET_PARTS][part["id"]]
        self.assertEqual((row["md5"], row["changed_by"], row["changed_at"] != ""), (theirs, "甲", True))
        self.assertEqual(self.row(second, SHEET_PARTS, part["id"])["md5"], mine)

    def test_it_is_still_said_after_closing_without_a_network(self):
        first, second = self.started("甲"), self.started("乙")
        piece = first.view.pieces[0].id
        second.stop()
        self.edit(first, SHEET_PIECES, piece, notes="甲改的")
        self.edit(second, SHEET_PIECES, piece, notes="乙改的")
        self.jobs.advance(60)
        self.assertEqual(second.status.to_choose, 0, "還沒連上，看不出來")
        second.start()
        self.jobs.advance(60)
        second.stop()
        self.google.fail_next(CatalogErrorKind.OFFLINE, times=1000)
        second = self.computer("乙")
        second.start()
        self.jobs.advance(60)
        status = second.status
        self.assertEqual((status.kind, status.unsent, status.to_choose), (StatusKind.OFFLINE, 0, 1), "不能說連上就自動傳")

    def test_changing_it_to_what_the_other_has_settles_it(self):
        first, second = self.started("甲"), self.started("乙")
        piece = first.view.pieces[0].id
        self.edit(first, SHEET_PIECES, piece, notes="甲改的", genre="合奏曲")
        self.edit(second, SHEET_PIECES, piece, notes="乙改的")
        self.jobs.advance(60)
        self.assertEqual(second.status.to_choose, 1)
        self.edit(second, SHEET_PIECES, piece, notes="又改了")
        self.jobs.advance(60)
        self.assertEqual((second.status.to_choose, self.there(SHEET_PIECES, piece)["notes"]), (1, "甲改的"))
        self.edit(second, SHEET_PIECES, piece, notes="甲改的")
        self.jobs.advance(60)
        self.assert_sent(second)

    def test_a_piece_deleted_on_one_and_changed_on_the_other_stays_whole_on_both(self):
        first, second = self.started("甲"), self.started("乙")
        piece, part = self.piece(first), self.part(first)
        whole, shown = self.whole_piece(first, piece), self.shown(second)
        second.stop()
        new = self.new_score(second, part, "乙的")
        self.remove(first, *((sheet, row["id"]) for sheet, row in reversed(whole)))
        self.jobs.advance(60)
        self.assertIsNone(self.there(SHEET_PIECES, piece))
        second.start()
        self.jobs.advance(60)
        self.assertEqual((second.status.kind, second.status.to_choose), (StatusKind.UNDECIDED, 1))
        self.assertEqual(sorted(row[:3] for row in self.shown(second)), sorted(row[:3] for row in shown))
        self.assertEqual(self.part(second)["md5"], new)
        self.assertEqual([row for row in self.rows_of(SHEET_PARTS) if row["edition_id"] == part["edition_id"]], [], "沒有版本的不留在 Google 上")

    def test_changing_one_that_was_deleted_offline_is_seen_when_it_is_put_back(self):
        first, second = self.started("甲"), self.started("乙")
        piece = self.piece(first)
        whole = self.whole_piece(first, piece)
        first.stop()
        self.remove(first, *((sheet, row["id"]) for sheet, row in reversed(whole)))
        self.edit(second, SHEET_PIECES, piece, notes="乙改的")
        self.jobs.advance(60)
        first.start()
        self.jobs.advance(60)
        self.assertEqual((first.status.kind, first.status.to_choose), (StatusKind.UNDECIDED, 1))
        self.assertEqual(len([row for row in self.rows_of(SHEET_PARTS) if row["edition_id"] == whole[1][1]["id"]]), len(whole) - 2)
        self.put_back(first, *whole)
        self.jobs.advance(60)
        self.assertEqual(self.row(first, SHEET_PIECES, piece)["notes"], "乙改的")
        self.assert_sent(first)


class TestPutBackByAnother(SafetyTestCase):
    """一台刪掉又放回去的聲部，另一台還記得它的譜在哪裡"""

    def test_the_file_is_found_again_by_whoever_put_it_there(self):
        for downloaded in (False, True):
            with self.subTest(downloaded=downloaded):
                first, second = self.started("甲"), self.started("乙")
                piece = self.import_into(second, self.folder("將進酒", "01-將進酒-梆笛.pdf"))
                self.jobs.advance(60)
                first.start()
                self.jobs.advance(60 if downloaded else 0)
                whole = [(sheet, {**row, "drive_file_id": "", "file_name": ""} if sheet == SHEET_PARTS else row)
                         for sheet, row in self.whole_piece(first, piece)] if downloaded else self.whole_piece(second, piece)
                files = {file.id for file in self.google.drive.everything()}
                self.remove(first, *((sheet, row["id"]) for sheet, row in reversed(whole)))
                self.jobs.advance(60)
                second.start()
                self.jobs.advance(60)
                self.put_back(first, *whole)
                for core in (first, second, first):
                    self.jobs.advance(60)
                    core.start()
                self.jobs.advance(60)
                part = next(row for row in self.rows_of(SHEET_PARTS) if row["id"] == whole[-1][1]["id"])
                self.assertEqual(self.google.drive.file(part["drive_file_id"]).md5, whole[-1][1]["md5"])
                self.assertEqual({file.id for file in self.google.drive.everything()}, files, "不另外傳一份")
                for core in (first, second):
                    self.assert_sent(core)
                    core.stop()
                self.doCleanups()
                self.setUp()


    def test_a_row_put_back_without_its_file_gets_it_again(self):
        """另一台看到的時候還沒傳好，刪掉又復原：放回去的那一列不知道是哪個檔，傳的那一台一直沒有看到它不見過"""
        first, second = self.started("甲"), self.started("乙")
        piece = self.import_into(first, self.folder("將進酒", "01-將進酒-梆笛.pdf"))
        first.send_now()
        self.jobs.step_newest()  # 試算表寫好了，譜還沒傳
        second.start()
        self.jobs.step_newest()
        whole = self.whole_piece(second, piece)
        self.assertEqual((whole[-1][1]["md5"] != "", whole[-1][1]["drive_file_id"]), (True, ""))
        second.stop()
        self.jobs.advance(60)
        file_id = self.there(SHEET_PARTS, whole[-1][1]["id"])["drive_file_id"]
        self.assertNotEqual(file_id, "")
        first.stop()
        self.remove(second, *((sheet, row["id"]) for sheet, row in reversed(whole)))
        second.start()
        self.jobs.advance(60)
        self.put_back(second, *whole)
        self.jobs.advance(60)
        self.assertEqual(self.there(SHEET_PARTS, whole[-1][1]["id"])["md5"], whole[-1][1]["md5"])
        for core in (first, second):
            core.start()
            self.jobs.advance(60)
        self.assertEqual(self.there(SHEET_PARTS, whole[-1][1]["id"])["drive_file_id"], file_id)
        self.assertEqual([file.name for file in self.google.drive.everything() if "將進酒" in file.name and file.md5], ["01-將進酒-梆笛.pdf"])


class TestThrownAwayOnDrive(SafetyTestCase):
    """有人在 Drive 上把檔案或資料夾丟進垃圾桶、刪掉"""

    def song(self, core: CatalogCore) -> dict:
        """匯入一首、都傳好了，回傳它的版本"""
        piece = self.import_into(core, self.folder("將進酒", "01-將進酒-梆笛.pdf", "02-將進酒-二胡.pdf"))
        self.jobs.advance(60)
        return next(row for row in self.kept(core).rows[SHEET_EDITIONS].values() if row["piece_id"] == piece)

    def add_voice(self, core: CatalogCore, edition: dict) -> str:
        """加一個有譜的聲部，回傳它的編號；放進來的操作之後才有"""
        md5 = core._store.keep(numbered_pdf(os.path.join(self.outside, "高胡.pdf"), "高胡")).md5
        return core._change(lambda edits: edits.add(SHEET_PARTS, {
            "edition_id": edition["id"], "instrument_name": "高胡", "sort_order": "3", "md5": md5,
        }))

    def assert_safe(self, core: CatalogCore):
        """每一份都傳好了，都不在垃圾桶裡，也都在自己的資料夾"""
        self.assert_sent(core)
        for row in self.kept(core).rows[SHEET_PARTS].values():
            if row["md5"]:
                file = self.google.drive.file(row["drive_file_id"])
                self.assertEqual((file.md5, file.trashed), (row["md5"], False), row["instrument_name"])

    def test_a_folder_in_the_trash_is_taken_out_before_anything_goes_in(self):
        for where in ("版本", "樂譜"):
            with self.subTest(where):
                core = self.started()
                edition = self.song(core)
                folder = self.google.drive.file(edition["drive_folder_id"])
                self.google.drive.trash(folder.id if where == "版本" else folder.parents[0])
                part = self.add_voice(core, edition)
                self.jobs.advance(60)
                self.assert_safe(core)
                self.assertEqual(self.drive_path(self.there(SHEET_PARTS, part)["drive_file_id"]), "樂譜/將進酒/03-將進酒-高胡.pdf")
                core.stop()
                self.doCleanups()
                self.setUp()

    def test_a_folder_thrown_away_while_it_is_going_up(self):
        core = self.started()
        edition = self.song(core)
        self.add_voice(core, edition)
        upload = self.google.drive.upload

        def slow(*given):
            """看過資料夾還在、正要傳的時候被丟掉"""
            del self.google.drive.upload
            self.google.drive.trash(edition["drive_folder_id"])
            return upload(*given)
        self.google.drive.upload = slow
        self.jobs.advance(60)
        self.assert_safe(core)

    def test_a_folder_that_cannot_be_taken_out_is_made_again(self):
        core = self.started()
        edition = self.song(core)
        self.google.drive.trash(edition["drive_folder_id"])
        self.google.drive.take_out_of_trash = failing(CatalogErrorKind.NO_PERMISSION)
        part = self.add_voice(core, edition)
        self.jobs.advance(60)
        self.assert_sent(core)
        file = self.google.drive.file(self.there(SHEET_PARTS, part)["drive_file_id"])
        self.assertEqual((file.trashed, file.parents[0] != edition["drive_folder_id"]), (False, True))

    def test_a_replaced_score_whose_file_was_thrown_away(self):
        for name, throw, is_same in (
            ("拿得回來", lambda file_id: self.google.drive.trash(file_id), True),
            ("刪掉了", lambda file_id: self.google.drive.delete_forever(file_id), False),
        ):
            with self.subTest(name):
                core = self.started()
                part = self.part(core)
                throw(part["drive_file_id"])
                self.new_score(core, part, "新的")
                self.jobs.advance(60)
                self.assert_safe(core)
                self.assertEqual(self.part(core)["drive_file_id"] == part["drive_file_id"], is_same, "拿得回來的連結不變")
                self.assertEqual(self.part(self.started("別台")), self.part(core))
                core.stop()
                self.doCleanups()
                self.setUp()

    def test_a_file_that_cannot_be_taken_out_is_sent_as_a_new_one(self):
        core = self.started()
        part = self.part(core)
        self.google.drive.trash(part["drive_file_id"])
        self.google.drive.take_out_of_trash = failing(CatalogErrorKind.NO_PERMISSION)
        self.new_score(core, part, "新的")
        self.jobs.advance(60)
        self.assert_safe(core)

    def test_a_deleted_score_put_back_after_its_file_went_to_the_trash(self):
        for name, throw in (
            ("垃圾桶", lambda file_id: self.google.drive.trash(file_id)), ("刪掉了", lambda file_id: self.google.drive.delete_forever(file_id)),
        ):
            with self.subTest(name):
                core = self.started()
                part = self.part(core)
                self.remove(core, (SHEET_PARTS, part["id"]))
                self.jobs.advance(60)
                throw(part["drive_file_id"])
                self.put_back(core, (SHEET_PARTS, part))
                self.jobs.advance(60)
                self.assert_safe(core)
                self.assertEqual(self.part(core)["md5"], part["md5"])
                core.stop()
                self.doCleanups()
                self.setUp()

    def test_a_broken_file_put_in_again_goes_up_without_reopening(self):
        core = self.started()
        path = numbered_pdf(os.path.join(self.outside, "新的.pdf"), "新的")
        part = self.part(core)
        md5 = self.replace_score(core, part["id"], path)
        with open(core.score_path(md5), "wb") as f:
            f.write(b"broken")
        self.jobs.advance(60)
        self.assertEqual([each.why for each in core.status.not_sent], [Why.BROKEN])
        self.replace_score(core, part["id"], path)
        self.jobs.advance(60)
        self.assert_safe(core)


def failing(kind: CatalogErrorKind):
    """一個一律失敗的請求"""
    def request(*_given):
        """失敗"""
        raise CatalogError(kind, "fake")
    return request


if __name__ == "__main__":
    unittest.main()
