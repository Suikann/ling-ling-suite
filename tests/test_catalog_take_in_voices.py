# -*- coding: utf-8 -*-
"""
收進「編制與分譜」的測試：對假 Google 驗證人改的人數、備註、聲部名稱與分譜連結，新增的聲部與刪掉的列怎麼進譜庫，
連著的專案怎麼跟著更新，判斷不了的怎麼列出與選擇，以及每一步失敗或回應沒收到後重新打開結果相同
"""
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from core.catalog_constants import (
    SHEET_EDITIONS, SHEET_INSTRUMENTATION_LOG, SHEET_MOVEMENTS, SHEET_PARTS, SHEET_PARTS_PAGE, SHEET_PIECES,
)
from core.catalog_decisions import UndecidedChange, UndecidedKind
from core.catalog_errors import CatalogError, CatalogErrorKind
from core.catalog_revert import KeepReason, RevertOutcome
from core.catalog_sync import WriteSource, place_writes
from core.catalog_take_in_report import AddedKind
from core.constants import OrchestraType
from core.models import Headcount, Project
from services.catalog_service import CatalogService, PendingRegistration
from test_catalog_decisions import DecisionTestCase, pick
from test_catalog_link import records
from test_catalog_other_pages import PARTS_COLUMNS
from test_catalog_service import add_row
from tests.registered_files import wrong_contents

FILE_URL = "https://drive.google.com/file/d/{}/view"


class VoicesTestCase(DecisionTestCase):
    """花好月圓（e1）整首有總譜、曲笛（都登記了檔案）、琵琶與二胡 I；山村組曲的甲版（e2）分兩個樂章，乙版（e3）整首"""

    def setUp(self):
        super().setUp()
        self.score_file, self.flute_file = (
            self.google.drive.add_file(name, self.moon_folder) for name in ("總譜.pdf", "曲笛.pdf")
        )
        for number, name in (("1", "晨霧"), ("2", "市集")):
            add_row(
                self.google, SHEET_MOVEMENTS, id=f"m{number}", piece_id="p2", movement_number=number, name=name, sort_order=number,
            )
        add_row(
            self.google, SHEET_PARTS, id="s1", edition_id="e1", is_score="TRUE", drive_file_id=self.score_file,
            file_name="總譜.pdf",
        )
        for part, edition, movement, order, voice, least, most in (
            ("t1", "e1", "", "1", "曲笛", "2", ""), ("t2", "e1", "", "2", "琵琶", "1", ""), ("t3", "e1", "", "3", "二胡 I", "6", ""),
            ("t4", "e2", "m1", "1", "曲笛", "1", ""), ("t5", "e2", "m2", "1", "琵琶", "1", ""), ("t6", "e3", "", "1", "揚琴", "1", ""),
        ):
            file = {"drive_file_id": self.flute_file, "file_name": "曲笛.pdf"} if part == "t1" else {}
            add_row(
                self.google, SHEET_PARTS, id=part, edition_id=edition, movement_id=movement, sort_order=order,
                instrument_name=voice, headcount_min=least, headcount_max=most, **file,
            )
        self.open()
        self.reports.clear()

    # --- 編制與分譜這一頁 ---

    def voices_page(self) -> list:
        """編制與分譜的每一列（欄名對值），依頁上的順序"""
        rows = self.google.sheets.rows(SHEET_PARTS_PAGE)
        self.assertEqual(rows[0], PARTS_COLUMNS)
        return [dict(zip(PARTS_COLUMNS, row + [""] * (len(PARTS_COLUMNS) - len(row)))) for row in rows[1:]]

    def voice_row(self, row_id: str) -> dict:
        """編號是 row_id 的那一列"""
        return next(row for row in self.voices_page() if row["編號"] == row_id)

    def voice_cell(self, row_id: str, column: str) -> str:
        """編號是 row_id 的那一列的一欄現在的位置"""
        number = next(n for n, row in enumerate(self.voices_page(), start=2) if row["編號"] == row_id)
        return f"{chr(ord('A') + PARTS_COLUMNS.index(column))}{number}"

    def type_voice(self, row_id: str, column: str, value: str) -> None:
        """人在編號是 row_id 的那一列的一欄打字"""
        self.google.sheets.set_cell(SHEET_PARTS_PAGE, self.voice_cell(row_id, column), value)

    def paste_file(self, row_id: str, file_id: str) -> None:
        """人在分譜欄貼上檔案的網址"""
        url = FILE_URL.format(file_id)
        self.google.sheets.type_link(SHEET_PARTS_PAGE, self.voice_cell(row_id, "分譜"), url, url)

    def marked(self, row_id: str, column: str) -> bool:
        """一格標了紅底沒有"""
        return self.google.sheets.is_marked(SHEET_PARTS_PAGE, self.voice_cell(row_id, column))

    # --- 結果 ---

    def instrumentation(self, edition_id: str, movement_id: str = "") -> list:
        """譜庫裡一處的聲部與人數，依樂器表的順序"""
        place = self.catalog.read_place(edition_id, movement_id, OrchestraType.CHINESE)
        return [(name, headcount.stored_text()) for name, headcount in place.voices]

    def log(self) -> list:
        """編制寫入紀錄的每一列：（來源，版本，樂章，聲部，欄位，原值，新值）"""
        return [
            tuple(row[key] for key in ("source", "edition_id", "movement_id", "voice", "field", "old_value", "new_value"))
            for row in records(self.google, SHEET_INSTRUMENTATION_LOG)
        ]

    def edits(self) -> list:
        """通知過的每一處修改：（曲目，哪一筆，欄，原值，新值）"""
        return [
            (cell.spot.title, cell.spot.record, cell.spot.column, cell.old, cell.new)
            for report in self.reports for cell in report.taken
        ]

    def unread_cells(self) -> list:
        """最近一次通知裡看不懂的：（哪一筆，欄，打的字，沿用的值，該怎麼寫）"""
        return [(cell.spot.record, cell.spot.column, cell.typed, cell.kept, cell.hint) for cell in self.reports[-1].unread]


class TestEditedRow(VoicesTestCase):
    """改既有的一列"""

    def test_a_changed_headcount_is_in_the_catalog_and_the_overview(self):
        self.type_voice("t3", "人數", "6-8")
        self.open()
        self.assertEqual(self.instrumentation("e1"), [("曲笛", "2"), ("琵琶", "1"), ("二胡 I", "6-8")])
        self.assertEqual(self.shown("e1")["編制"], "曲笛×2、琵琶、二胡 I×6-8")
        self.assertEqual(self.edits(), [("花好月圓", "二胡 I", "人數", "6", "6-8")])
        self.assertEqual(self.log(), [("spreadsheet", "e1", "", "二胡 I", "headcount", "6", "6-8")])
        writes = len(self.google.sheets.writes)
        self.open()
        self.assertEqual(len(self.google.sheets.writes), writes)

    def test_every_way_to_write_a_headcount(self):
        for typed, shown in (
            ("0-1", "0-1"), ("6 以上", "6↑"), ("2↑", "2↑"), ("６－８", "6-8"), ("6 ~ 8", "6-8"), ("3-3", "3"), ("0", "0"), ("", ""),
        ):
            with self.subTest(typed=typed):
                self.type_voice("t2", "人數", typed)
                self.open()
                self.assertEqual((dict(self.instrumentation("e1"))["琵琶"], self.voice_row("t2")["人數"]), (shown, shown))
                self.assertFalse(self.marked("t2", "人數"))

    def test_a_headcount_that_cannot_be_read_stays_marked_until_it_is_fixed(self):
        for typed in ("六人", "8-6", "6-8↑", "1000", "6 7"):
            with self.subTest(typed=typed):
                self.type_voice("t3", "人數", typed)
                self.open()
                self.assertEqual((dict(self.instrumentation("e1"))["二胡 I"], self.voice_row("t3")["人數"]), ("6", typed))
                self.assertTrue(self.marked("t3", "人數"))
                self.assertEqual(self.unread_cells(), [("二胡 I", "人數", typed, "6", "6、6-8、2↑，可有可無寫 0-1")])
        self.type_voice("t3", "人數", "7")
        self.open()
        self.assertEqual((dict(self.instrumentation("e1"))["二胡 I"], self.marked("t3", "人數")), ("7", False))

    def test_another_way_to_write_the_same_headcount_is_not_an_edit(self):
        self.type_voice("t3", "人數", " 6-6 ")
        self.open()
        self.assertEqual((self.voice_row("t3")["人數"], self.reports, self.log()), ("6", [], []))

    def test_notes_of_a_voice_and_of_the_score(self):
        self.type_voice("t2", "備註", " 可用柳琴 ")
        self.type_voice("score:e1:", "備註", "有弓法")
        self.type_voice("score:e3:", "備註", "向作曲家要")
        self.open()
        self.assertEqual((self.record(SHEET_PARTS, "t2")["notes"], self.record(SHEET_PARTS, "s1")["notes"]), ("可用柳琴", "有弓法"))
        added = [part for part in records(self.google, SHEET_PARTS) if part["edition_id"] == "e3" and part["is_score"]]
        self.assertEqual([(part["notes"], part["instrument_name"]) for part in added], [("向作曲家要", "")])
        self.assertEqual(self.voice_row("score:e3:")["備註"], "向作曲家要")
        self.assertEqual(self.log(), [])

    def test_renaming_a_voice_keeps_its_file_headcount_and_place(self):
        self.type_voice("t1", "聲部", "梆笛")
        before = self.record(SHEET_PARTS, "t1")
        self.open()
        self.assertEqual(self.record(SHEET_PARTS, "t1"), {**before, "instrument_name": "梆笛"})
        self.assertEqual(self.instrumentation("e1")[0], ("梆笛", "2"))
        self.assertEqual(self.edits(), [("花好月圓", "梆笛", "聲部", "曲笛", "梆笛")])
        # 跟存檔時改名一樣，記成刪掉舊的、新增新的
        self.assertEqual(self.log(), [
            ("spreadsheet", "e1", "", "曲笛", "voice", "曲笛", ""), ("spreadsheet", "e1", "", "梆笛", "voice", "", "梆笛"),
        ])

    def test_another_spelling_of_the_same_voice_is_put_back_to_the_full_name(self):
        self.type_voice("t3", "聲部", "二胡1")
        self.open()
        self.assertEqual(self.record(SHEET_PARTS, "t3")["instrument_name"], "二胡 I")
        self.assertEqual((self.voice_row("t3")["聲部"], self.log()), ("二胡 I", []))

    def test_an_abbreviation_is_taken_in_as_the_full_name(self):
        self.type_voice("t3", "聲部", "高嗩2")
        self.open()
        self.assertEqual((self.record(SHEET_PARTS, "t3")["instrument_name"], self.voice_row("t3")["聲部"]), ("高音嗩吶 II", "高音嗩吶 II"))

    def test_two_voices_can_trade_names(self):
        self.type_voice("t1", "聲部", "琵琶")
        self.type_voice("t2", "聲部", "曲笛")
        self.open()
        self.assertEqual(self.instrumentation("e1")[:2], [("琵琶", "2"), ("曲笛", "1")])

    def test_a_blank_voice_is_not_read(self):
        self.type_voice("t2", "聲部", "")
        self.open()
        self.assertEqual((self.instrumentation("e1")[1], self.marked("t2", "聲部")), (("琵琶", "1"), True))

    def test_a_pasted_file_is_registered_and_the_one_before_stays_on_drive(self):
        other = self.google.drive.add_file("曲笛 新版.pdf", self.root)
        drive = self.google.drive.everything()
        self.paste_file("t1", other)
        self.paste_file("score:e3:", self.score_file)
        self.open()
        part = self.record(SHEET_PARTS, "t1")
        self.assertEqual((part["drive_file_id"], part["file_name"]), (other, "曲笛 新版.pdf"))
        self.assertEqual(wrong_contents(self.google, "t1", self.record_of_score("e3")["id"]), [])
        self.assertEqual(self.google.drive.everything(), drive)
        self.assertEqual(self.voice_row("t1")["分譜"], "開啟分譜")
        self.assertEqual(self.google.sheets.link(SHEET_PARTS_PAGE, self.voice_cell("t1", "分譜")), FILE_URL.format(other))
        self.assertEqual(self.voice_row("score:e3:")["分譜"], "開啟總譜")
        self.assertEqual(self.shown("e3")["缺譜"], "缺 1：揚琴")

    def record_of_score(self, edition_id: str) -> dict:
        """一個版本整首的總譜那一列"""
        return next(row for row in records(self.google, SHEET_PARTS) if row["edition_id"] == edition_id and row["is_score"])

    def test_a_cleared_link_only_takes_the_registration_away(self):
        self.paste_file("t1", self.google.drive.add_file("曲笛 新版.pdf", self.root))
        self.open()
        drive = self.google.drive.everything()
        self.google.sheets.type_link(SHEET_PARTS_PAGE, self.voice_cell("t1", "分譜"), "", "")
        self.open()
        part = self.record(SHEET_PARTS, "t1")
        self.assertEqual((part["drive_file_id"], part["file_name"], self.google.drive.everything()), ("", "", drive))
        self.assertEqual(wrong_contents(self.google, "t1"), [])
        self.assertEqual(self.shown("e1")["缺譜"], "缺 3：曲笛、琵琶、二胡 I")

    def test_the_order_of_the_rows_is_not_the_order_of_the_voices(self):
        self.google.sheets.sort_rows(SHEET_PARTS_PAGE, PARTS_COLUMNS.index("聲部"), reverse=True)
        self.type_voice("t1", "人數", "3")
        page = [row["編號"] for row in self.voices_page()]
        self.open()
        self.assertEqual([name for name, _ in self.instrumentation("e1")], ["曲笛", "琵琶", "二胡 I"])
        self.assertEqual([self.record(SHEET_PARTS, f"t{n}")["sort_order"] for n in (1, 2, 3)], ["1", "2", "3"])
        self.assertEqual([row["編號"] for row in self.voices_page()], page)

    def test_what_belongs_to_the_piece_is_not_changed_here(self):
        for row, column, typed, kept, hint in (
            ("t2", "曲名", "山村組曲", "花好月圓", "這一欄要在泠靈裡改"),
            ("t4", "版本", "乙版", "甲版", "這一欄要在泠靈裡改"),
            ("t4", "樂章", "2 市集", "1 晨霧", "這一欄要在泠靈裡改"),
            ("score:e1:", "人數", "1", "", "總譜只能填分譜與備註"),
            ("score:e1:", "聲部", "指揮譜", "總譜", "總譜只能填分譜與備註"),
        ):
            with self.subTest(column=column, row=row):
                self.setUp()
                before = records(self.google, SHEET_PARTS)
                self.type_voice(row, column, typed)
                self.type_voice("t3", "備註", "照收")
                self.open()
                self.assertEqual([part for part in records(self.google, SHEET_PARTS) if part["id"] != "t3"],
                                 [part for part in before if part["id"] != "t3"])
                self.assertEqual(self.record(SHEET_PARTS, "t3")["notes"], "照收")
                self.assertEqual((self.voice_row(row)[column], self.marked(row, column)), (typed, True))
                self.assertEqual([cell[1:] for cell in self.unread_cells()], [(column, typed, kept, hint)])
                self.assertEqual(self.reports[-1].undecided, ())
                self.type_voice(row, column, f"{kept} ")
                self.open()
                self.assertEqual((self.voice_row(row)[column], self.marked(row, column)), (kept, False))

    def test_an_edition_and_a_movement_tell_which_row_it_is(self):
        self.type_voice("t4", "人數", "2")
        self.open()
        self.assertEqual(self.edits(), [("山村組曲", "甲版 › 1 晨霧 › 曲笛", "人數", "1", "2")])


class TestLinkedProject(VoicesTestCase):
    """連著花好月圓的專案"""

    def setUp(self):
        super().setUp()
        self.project = Project()
        self.group = self.project.add_group("花好月圓", "總譜")
        self.project.link_group(self.group, self.catalog.read_place("e1", "", self.project.orchestra_type))

    def open_project(self) -> None:
        """開啟專案時：收進後讀那處，更新快照"""
        opened = self.catalog.open_with(lambda: self.catalog.read_places([("e1", "")], self.project.orchestra_type))
        self.assertIsNone(opened.error)
        self.project.refresh_catalog(self.group, opened.value[0])

    def save(self, decisions=None):
        """存檔時寫回譜庫"""
        return self.catalog.sync_instrumentation(
            place_writes(self.project), self.project.orchestra_type, "me@example.com", WriteSource.SAVE, decisions or {},
        )

    def test_a_headcount_typed_on_the_page_is_in_the_project_right_away(self):
        self.type_voice("t3", "人數", "6-8")
        self.open_project()
        self.assertEqual(self.group.headcounts[2], Headcount(6, 8))
        self.assertIsNone(self.project.catalog_list_change(self.group))

    def test_a_value_not_written_back_yet_is_a_conflict(self):
        self.project.set_headcount(self.group, 2, Headcount(4))
        self.type_voice("t3", "人數", "6-8")
        self.open_project()
        self.assertEqual(self.group.headcounts[2], Headcount(4))
        outcome = self.save()
        self.assertEqual([review.theirs for _, review in outcome.conflicts], [Headcount(6, 8)])
        self.assertEqual(dict(self.instrumentation("e1"))["二胡 I"], "6-8")

    def test_saving_takes_the_page_in_first_and_finds_the_conflict(self):
        self.project.set_headcount(self.group, 2, Headcount(4))
        self.type_voice("t3", "人數", "6-8")
        self.assertEqual(len(self.save().conflicts), 1)
        self.assertEqual(self.voice_row("t3")["人數"], "6-8")

    def test_a_renamed_voice_waits_for_the_person(self):
        self.type_voice("t1", "聲部", "梆笛")
        self.open_project()
        self.assertEqual(self.group.instruments, ["曲笛", "琵琶", "二胡 I"])
        change = self.project.catalog_list_change(self.group)
        self.assertEqual([name for name, _ in change.voices], ["梆笛", "琵琶", "二胡 I"])

    def test_what_the_project_wrote_cannot_be_reverted_after_the_page_changed_it(self):
        self.project.set_headcount(self.group, 2, Headcount(4))
        self.assertTrue(self.save().written)
        self.type_voice("t3", "人數", "6-8")
        self.open()
        rows = self.catalog.revert_rows("e1", "", self.group.id, self.group.name, self.project.orchestra_type)
        # 不知道是誰改的，說是在試算表上改過
        self.assertEqual([(row.outcome, row.keep_reason) for row in rows], [(RevertOutcome.KEEP, KeepReason.EDITED)])


class NewVoicesTestCase(VoicesTestCase):
    """人在表格下面加列"""

    def add_voice(self, **cells: str) -> None:
        """人在表格下面第一個空白列打一列（欄名對值），編號空白"""
        self.google.sheets.type_row(SHEET_PARTS_PAGE, [cells.get(column, "") for column in PARTS_COLUMNS])

    def add_with_file(self, file_id: str, **cells: str) -> None:
        """加一列並在分譜欄貼上檔案的網址"""
        self.add_voice(**cells)
        url = FILE_URL.format(file_id)
        self.google.sheets.type_link(SHEET_PARTS_PAGE, f"G{len(self.google.sheets.rows(SHEET_PARTS_PAGE))}", url, url)

    def copy_voice(self, row_id: str, **cells: str) -> None:
        """人複製編號是 row_id 的那一列、貼在最後，改其中幾格"""
        self.google.sheets.copy_row(SHEET_PARTS_PAGE, int(self.voice_cell(row_id, "曲名")[1:]))
        last = len(self.google.sheets.rows(SHEET_PARTS_PAGE))
        for column, value in cells.items():
            self.google.sheets.set_cell(SHEET_PARTS_PAGE, f"{chr(ord('A') + PARTS_COLUMNS.index(column))}{last}", value)

    def voice(self, name: str) -> dict:
        """分譜工作表裡叫 name 的那一列（只有一列）"""
        found = [part for part in records(self.google, SHEET_PARTS) if part["instrument_name"] == name]
        self.assertEqual(len(found), 1, name)
        return found[0]

    def added(self) -> list:
        """通知過的每一列新增：（種類，曲目，哪一筆，填了的欄）"""
        return [(row.kind, row.spot.title, row.spot.record, row.fields) for report in self.reports for row in report.added]


class TestNewVoice(NewVoicesTestCase):
    """新增一列是那一處的新聲部"""

    def test_a_new_voice_goes_last_and_counts_as_missing(self):
        self.add_voice(曲名="花好月圓", 聲部="中阮", 人數="2-3", 備註="可用大阮")
        row = len(self.google.sheets.rows(SHEET_PARTS_PAGE))
        self.open()
        self.assertEqual(self.instrumentation("e1"), [("曲笛", "2"), ("琵琶", "1"), ("二胡 I", "6"), ("中阮", "2-3")])
        self.assertEqual(self.shown("e1")["缺譜"], "缺 3：琵琶、二胡 I、中阮")
        part = self.voice("中阮")
        self.assertEqual((part["sort_order"], part["notes"], part["movement_id"]), ("4", "可用大阮", ""))
        self.assertEqual(self.google.sheets.rows(SHEET_PARTS_PAGE)[row - 1], ["花好月圓", part["id"], "", "", "中阮", "2-3", "", "可用大阮"])
        self.assertEqual(self.added(), [(AddedKind.VOICE, "花好月圓", "中阮", (("人數", "2-3"), ("備註", "可用大阮")))])
        self.assertEqual(self.log(), [
            ("spreadsheet", "e1", "", "中阮", "voice", "", "中阮"), ("spreadsheet", "e1", "", "中阮", "headcount", "", "2-3"),
        ])
        writes = len(self.google.sheets.writes)
        self.open()
        self.assertEqual((len(self.google.sheets.writes), len(self.instrumentation("e1"))), (writes, 4))

    def test_the_edition_and_the_movement_say_where_it_goes(self):
        for label, movement in (("甲版", "1 晨霧"), (" 甲版 ", "市集"), ("乙版", ""), ("乙版", "整首")):
            with self.subTest(label=label, movement=movement):
                self.setUp()
                self.add_voice(曲名="山村組曲", 版本=label, 樂章=movement, 聲部="中阮")
                self.open()
                part = self.voice("中阮")
                wanted = {"1 晨霧": ("e2", "m1", "2"), "市集": ("e2", "m2", "2")}.get(movement, ("e3", "", "2"))
                self.assertEqual((part["edition_id"], part["movement_id"], part["sort_order"]), wanted)
                shown = self.voice_row(part["id"])
                self.assertEqual((shown["版本"], shown["樂章"]),
                                 {"m1": ("甲版", "1 晨霧"), "m2": ("甲版", "2 市集"), "": ("乙版", "")}[wanted[1]])

    def test_movement_can_be_told_by_its_number(self):
        self.add_voice(曲名="山村組曲", 版本="甲版", 樂章="2", 聲部="中阮")
        self.open()
        self.assertEqual(self.voice("中阮")["movement_id"], "m2")

    def test_a_new_voice_goes_last_even_where_the_order_was_never_filled_in(self):
        add_row(self.google, SHEET_PARTS, id="t7", edition_id="e3", instrument_name="古箏")
        self.open()
        self.add_voice(曲名="山村組曲", 版本="乙版", 聲部="中阮")
        self.add_voice(曲名="山村組曲", 版本="乙版", 聲部="大阮")
        self.open()
        self.assertEqual([name for name, _ in self.instrumentation("e3")], ["揚琴", "古箏", "中阮", "大阮"])

    def test_registering_a_file_for_a_new_voice_from_an_old_folder_goes_last_too(self):
        add_row(self.google, SHEET_PARTS, id="t7", edition_id="e3", instrument_name="古箏")
        file = self.google.drive.file(self.flute_file)
        self.catalog.register_files(PendingRegistration("e3", "", {"中阮": file, "大阮": file}, add_voices=True))
        self.assertEqual([name for name, _ in self.instrumentation("e3")], ["揚琴", "古箏", "中阮", "大阮"])

    def test_a_pasted_file_is_registered_with_the_voice(self):
        file = self.google.drive.add_file("中阮.pdf", self.root)
        drive = self.google.drive.everything()
        self.add_with_file(file, 曲名="花好月圓", 聲部="中阮")
        self.open()
        part = self.voice("中阮")
        self.assertEqual((part["drive_file_id"], part["file_name"], self.google.drive.everything()), (file, "中阮.pdf", drive))
        self.assertEqual(wrong_contents(self.google, part["id"]), [])
        self.assertEqual(self.added()[0][3], (("分譜", "中阮.pdf"),))
        self.assertEqual(self.voice_row(part["id"])["分譜"], "開啟分譜")

    def test_a_copied_row_with_another_voice_does_not_take_the_file_along(self):
        self.copy_voice("t1", 聲部="梆笛")
        self.google.sheets.sort_rows(SHEET_PARTS_PAGE, PARTS_COLUMNS.index("聲部"), reverse=True)
        self.open()
        self.assertEqual((self.voice("梆笛")["drive_file_id"], self.voice("梆笛")["headcount_min"]), ("", "2"))
        self.assertEqual(self.record(SHEET_PARTS, "t1")["drive_file_id"], self.flute_file)
        self.assertEqual(self.voice_row(self.voice("梆笛")["id"])["分譜"], "")

    def test_a_headcount_that_cannot_be_read_is_marked_and_the_voice_is_taken_in(self):
        self.add_voice(曲名="花好月圓", 聲部="中阮", 人數="兩人")
        self.open()
        new = self.voice("中阮")["id"]
        self.assertTrue(self.marked(new, "人數"))
        self.assertEqual([cell[:3] for cell in self.unread_cells()], [("中阮", "人數", "兩人")])
        self.type_voice(new, "人數", "2")
        self.open()
        self.assertEqual((self.instrumentation("e1")[-1], self.marked(new, "人數")), (("中阮", "2"), False))

    def test_a_row_without_a_title_or_a_voice_stays_and_is_listed(self):
        self.add_voice(聲部="中阮", 人數="2")
        self.add_voice(曲名="花好月圓", 人數="2")
        before = self.google.sheets.rows(SHEET_PARTS_PAGE)
        self.open()
        self.assertEqual(self.google.sheets.rows(SHEET_PARTS_PAGE), before)
        self.assertEqual([(cell.spot.title, cell.spot.record, cell.spot.column) for cell in self.reports[-1].unread],
                         [("第 12 列", "中阮", "曲名"), ("花好月圓", "", "聲部")])

    def test_a_typed_score_is_the_score_and_not_a_voice(self):
        add_row(self.google, SHEET_PIECES, id="p3", title="步步高", active_edition_id="e4")
        add_row(self.google, SHEET_EDITIONS, id="e4", piece_id="p3")
        self.open()
        self.add_with_file(self.score_file, 曲名="步步高", 聲部="總譜", 人數="1", 備註="手抄")
        self.add_voice(曲名="步步高", 聲部="揚琴")
        self.open()
        self.assertEqual(self.instrumentation("e4"), [("揚琴", "")])
        score = self.voice_row("score:e4:")
        self.assertEqual((score["聲部"], score["分譜"], score["備註"], score["人數"]), ("總譜", "開啟總譜", "手抄", "1"))
        self.assertTrue(self.marked("score:e4:", "人數"))
        self.assertEqual(self.shown("e4")["缺譜"], "缺 1：揚琴")
        self.assertEqual([row[0] for row in self.added()], [AddedKind.SCORE, AddedKind.VOICE])
        self.assertEqual([row["聲部"] for row in self.voices_page() if row["曲名"] == "步步高"], ["總譜", "揚琴"])

    def test_a_piece_without_an_edition_gets_its_first(self):
        add_row(self.google, SHEET_PIECES, id="p3", title="將軍令")
        self.open()
        self.add_voice(曲名="將軍令", 版本="甲版", 聲部="嗩吶")
        self.add_voice(曲名="將軍令", 聲部="鑼")
        self.open()
        editions = self.editions("將軍令")
        self.assertEqual([edition["edition_label"] for edition in editions], ["甲版"])
        self.assertEqual(self.piece("將軍令")["active_edition_id"], editions[0]["id"])
        self.assertEqual([name for name, _ in self.instrumentation(editions[0]["id"])], ["嗩吶", "鑼"])
        self.assertEqual([(row["編號"], row["編制"]) for row in self.rows_of("將軍令")], [(editions[0]["id"], "嗩吶、鑼")])

    def test_a_new_piece_and_its_voices_are_taken_in_together(self):
        self.add(曲名="步步高", 作曲家="呂文成")
        self.add_voice(曲名="步步高", 聲部="高胡", 人數="2")
        self.add_voice(曲名="步步高", 聲部="揚琴", 人數="1")
        self.open()
        edition = self.editions("步步高")[0]
        self.assertEqual(self.instrumentation(edition["id"]), [("高胡", "2"), ("揚琴", "1")])
        self.assertEqual(self.shown(edition["id"])["編制"], "高胡×2、揚琴")
        self.assertEqual([row["聲部"] for row in self.voices_page() if row["曲名"] == "步步高"], ["總譜", "高胡", "揚琴"])
        self.assertEqual([row[0] for row in self.added()], [AddedKind.PIECE, AddedKind.VOICE, AddedKind.VOICE])

    def test_a_bare_title_two_pieces_have_is_asked_and_the_picked_piece_is_remembered(self):
        # 選了哪一首之後還要問版本：再問的時候不會又回到哪一首
        add_row(self.google, SHEET_PIECES, id="p4", title="山村組曲", arranger="彭修文")
        self.open()
        self.add_voice(曲名="山村組曲", 聲部="中阮")
        change = self.only()
        self.assertEqual((change.kind, change.reason.text), (UndecidedKind.UNKNOWN_PIECE, "譜庫裡有 2 首「山村組曲」。"))
        change, = self.settle(pick(change, "是這一首", 曲目="山村組曲（沒寫作曲家）"))
        self.assertEqual(change.kind, UndecidedKind.UNKNOWN_EDITION)
        self.assertEqual(self.settle(pick(change, "是這個版本", 版本="乙版")), [])
        self.assertEqual(self.instrumentation("e3"), [("揚琴", "1"), ("中阮", "")])

    def test_the_title_is_the_one_the_menu_showed_even_when_it_changes_at_the_same_time(self):
        self.type("e1", "曲名", "花好月圓夜")
        self.add_voice(曲名="花好月圓", 聲部="中阮")
        self.add_voice(曲名="花好月圓夜", 聲部="大阮")
        self.open()
        self.assertEqual([name for name, _ in self.instrumentation("e1")][3:], ["中阮", "大阮"])
        self.assertEqual(self.voice_row(self.voice("中阮")["id"])["曲名"], "花好月圓夜")

    def test_the_edition_can_be_written_the_way_it_was_before_it_was_renamed(self):
        self.type("e2", "版本", "丁版")
        self.add_voice(曲名="山村組曲", 版本="甲版", 樂章="1 晨霧", 聲部="中阮")
        self.open()
        self.assertEqual(self.voice("中阮")["edition_id"], "e2")
        self.assertEqual(self.voice_row(self.voice("中阮")["id"])["版本"], "丁版")

    def test_a_project_linked_to_the_piece_asks_before_taking_the_new_voice(self):
        project = Project()
        group = project.add_group("花好月圓", "總譜")
        project.link_group(group, self.catalog.read_place("e1", "", project.orchestra_type))
        self.add_voice(曲名="花好月圓", 聲部="中阮")
        opened = self.catalog.open_with(lambda: self.catalog.read_places([("e1", "")], project.orchestra_type))
        project.refresh_catalog(group, opened.value[0])
        self.assertEqual((group.instruments, project.catalog_list_change(group).added), (["曲笛", "琵琶", "二胡 I"], ["中阮"]))

    def test_the_requests_do_not_grow_with_the_number_of_rows(self):
        counts = []
        for size in (1, 60):
            self.setUp()
            for n in range(size):
                self.add_voice(曲名="花好月圓", 聲部=f"樂器{n}號琴")
            before = self.google.requests
            self.open()
            self.assertEqual(len(self.reports[0].added), size)
            counts.append(self.google.requests - before)
        self.assertEqual(counts, [3, 3])


class TestUndecidedVoice(NewVoicesTestCase):
    """判斷不了的：列得出來、選得了，選之前什麼都不改"""

    def asked(self, kind: UndecidedKind, reason: str, *choices: str) -> UndecidedChange:
        """打開譜庫，只有這一處判斷不了；打開兩次內容都不變"""
        before = self.everything()
        change = self.only()
        self.assertEqual((change.kind, change.reason.text, [choice.text.text for choice in change.choices]),
                         (kind, reason, list(choices)))
        self.assertEqual(self.everything(), before)
        return change

    def test_a_title_that_is_not_in_the_catalog_can_be_one_of_the_pieces(self):
        self.add_voice(曲名="花好月園", 聲部="中阮", 人數="2")
        change = self.asked(UndecidedKind.UNKNOWN_PIECE, "譜庫裡沒有「花好月園」。", "是這一首", "不要這一列")
        self.assertEqual((change.spot.title, change.spot.record, change.choices[0].fields[0].options),
                         ("花好月園", "中阮", ("花好月圓", "山村組曲")))
        self.assertEqual(self.settle(pick(change, "是這一首", 曲目="花好月圓")), [])
        self.assertEqual(self.instrumentation("e1")[-1], ("中阮", "2"))
        self.assertEqual(self.voice_row(self.voice("中阮")["id"])["曲名"], "花好月圓")

    def test_the_row_is_not_wanted(self):
        page = self.voices_page()
        self.add_voice(曲名="花好月園", 聲部="中阮")
        self.assertEqual(self.settle(pick(self.only(), "不要這一列")), [])
        self.assertEqual(self.voices_page(), page)

    def test_a_title_of_two_pieces_offers_only_those(self):
        add_row(self.google, SHEET_PIECES, id="p3", title="花好月圓", arranger="彭修文", active_edition_id="e4")
        add_row(self.google, SHEET_EDITIONS, id="e4", piece_id="p3")
        self.open()
        self.add_voice(曲名="花好月圓", 聲部="中阮")
        change = self.asked(UndecidedKind.UNKNOWN_PIECE, "譜庫裡有 2 首「花好月圓」。", "是這一首", "不要這一列")
        self.assertEqual(change.choices[0].fields[0].options, ("花好月圓（黃貽鈞）", "花好月圓（彭修文 編曲）"))
        self.assertEqual(self.settle(pick(change, "是這一首", 曲目="花好月圓（彭修文 編曲）")), [])
        self.assertEqual(self.voice("中阮")["edition_id"], "e4")

    def test_an_edition_that_is_missing_or_unknown(self):
        for label, reason in (("", "這首有兩個以上版本，要寫是哪一個。"), ("丙版", "「山村組曲」沒有叫「丙版」的版本。")):
            with self.subTest(label=label):
                self.setUp()
                self.add_voice(曲名="山村組曲", 版本=label, 聲部="中阮")
                change = self.asked(UndecidedKind.UNKNOWN_EDITION, reason, "是這個版本", "不要這一列")
                self.assertEqual(change.choices[0].fields[0].options, ("甲版", "乙版"))
                self.assertEqual(self.settle(pick(change, "是這個版本", 版本="乙版")), [])
                self.assertEqual(self.voice("中阮")["edition_id"], "e3")

    def test_an_edition_typed_for_a_piece_with_only_one(self):
        self.add_voice(曲名="花好月圓", 版本="甲版", 聲部="中阮")
        change = self.asked(UndecidedKind.UNKNOWN_EDITION, "「花好月圓」沒有叫「甲版」的版本。", "版本留空", "不要這一列")
        self.assertEqual(self.settle(pick(change, "版本留空")), [])
        self.assertEqual((self.voice("中阮")["edition_id"], self.record(SHEET_EDITIONS, "e1")["edition_label"]), ("e1", ""))

    def test_a_movement_that_is_missing_or_unknown(self):
        for movement, reason in (("", "這個版本分樂章，要寫是哪一個。"), ("3 終曲", "這首沒有「3 終曲」這個樂章。")):
            with self.subTest(movement=movement):
                self.setUp()
                self.add_voice(曲名="山村組曲", 版本="甲版", 樂章=movement, 聲部="中阮")
                change = self.asked(UndecidedKind.MOVEMENT, reason, "放在這個樂章", "不要這一列")
                self.assertEqual(change.choices[0].fields[0].options, ("整首", "1 晨霧", "2 市集"))
                self.assertEqual(self.settle(pick(change, "放在這個樂章", 樂章="2 市集")), [])
                self.assertEqual(self.voice("中阮")["movement_id"], "m2")

    def test_the_whole_piece_can_be_meant_where_there_are_movements(self):
        self.add_voice(曲名="山村組曲", 版本="甲版", 聲部="中阮")
        self.assertEqual(self.settle(pick(self.only(), "放在這個樂章", 樂章="整首")), [])
        self.assertEqual((self.voice("中阮")["movement_id"], self.voice_row(self.voice("中阮")["id"])["樂章"]), ("", ""))

    def test_a_voice_that_is_already_there_is_not_added_twice(self):
        for name, there in (("二胡1", "二胡 I"), ("總譜", "總譜")):
            with self.subTest(name=name):
                self.setUp()
                self.add_voice(曲名="花好月圓", 聲部=name)
                change = self.asked(UndecidedKind.VOICE, f"這一處已經有「{there}」。", "改寫聲部名稱", "不要這一列")
                self.assertEqual(self.settle(pick(change, "改寫聲部名稱", 聲部名稱="二胡 II")), [])
                self.assertEqual([voice for voice, _ in self.instrumentation("e1")], ["曲笛", "琵琶", "二胡 I", "二胡 II"])

    def test_the_same_new_voice_twice_is_taken_in_once(self):
        for _ in range(2):
            self.add_voice(曲名="花好月圓", 聲部="中阮")
        self.assertEqual(self.only().kind, UndecidedKind.VOICE)
        self.voice("中阮")

    def test_a_voice_renamed_to_one_that_is_there(self):
        for choice, fields, wanted in (("改回「琵琶」", {}, "琵琶"), ("改寫聲部名稱", {"聲部名稱": "柳琴"}, "柳琴")):
            with self.subTest(choice=choice):
                self.setUp()
                self.type_voice("t2", "聲部", "曲笛")
                self.type_voice("t2", "人數", "3")
                change = self.only()
                self.assertEqual((change.kind, change.reason.text, change.spot.record, change.spot.column),
                                 (UndecidedKind.VOICE, "這一處已經有「曲笛」。", "琵琶", "聲部"))
                self.assertEqual(self.instrumentation("e1")[1], ("琵琶", "3"))
                self.assertEqual(self.settle(pick(change, choice, **fields)), [])
                self.assertEqual((self.instrumentation("e1")[1], self.voice_row("t2")["聲部"]), ((wanted, "3"), wanted))

    def test_a_file_that_cannot_be_read_or_is_not_a_pdf(self):
        reason = "讀不到貼上的檔案：沒有分享給譜庫帳號、已經刪除，或不是 PDF。"
        for file_id in ("nowhere", self.moon_folder):
            with self.subTest(file=file_id):
                self.setUp()
                self.paste_file("t1", file_id)
                self.asked(UndecidedKind.FILE, reason, "用原本的檔案", "換一個連結")
                self.assertEqual(self.settle(pick(self.only(), "用原本的檔案")), [])
                self.assertEqual(self.google.sheets.link(SHEET_PARTS_PAGE, self.voice_cell("t1", "分譜")), FILE_URL.format(self.flute_file))
                self.paste_file("t2", file_id)
                change = self.asked(UndecidedKind.FILE, reason, "清空連結", "換一個連結")
                other = self.google.drive.add_file("琵琶.pdf", self.root)
                self.assertEqual(self.settle(pick(change, "換一個連結", 連結=FILE_URL.format(other))), [])
                self.assertEqual(self.record(SHEET_PARTS, "t2")["file_name"], "琵琶.pdf")

    def test_a_new_row_with_a_file_that_cannot_be_read(self):
        self.add_with_file("nowhere", 曲名="花好月圓", 聲部="中阮")
        change = self.asked(
            UndecidedKind.FILE, "讀不到貼上的檔案：沒有分享給譜庫帳號、已經刪除，或不是 PDF。", "不登記檔案", "換一個連結", "不要這一列",
        )
        self.assertEqual(self.settle(pick(change, "不登記檔案")), [])
        self.assertEqual((self.voice("中阮")["drive_file_id"], self.voice_row(self.voice("中阮")["id"])["分譜"]), ("", ""))

    def test_a_headcount_changed_on_both_sides(self):
        for choice, wanted in (("用譜庫目錄的「8」", "8"), ("用泠靈的「7」", "7")):
            with self.subTest(choice=choice):
                self.setUp()
                self.type_voice("t3", "人數", "8")
                self.google.sheets.set_cell(SHEET_PARTS, f"J{self.sheet_row('t3')}", "7")
                change = self.only()
                self.assertEqual((change.kind, change.spot.record), (UndecidedKind.BOTH_CHANGED, "二胡 I"))
                self.assertEqual(self.settle(pick(change, choice)), [])
                self.assertEqual((self.instrumentation("e1")[2][1], self.voice_row("t3")["人數"]), (wanted, wanted))

    def sheet_row(self, part_id: str) -> int:
        """分譜工作表裡這一列的列號"""
        return next(n for n, row in enumerate(self.google.sheets.rows(SHEET_PARTS), start=1) if row[0] == part_id)

    def test_the_rest_is_taken_in_and_an_ordinary_write_does_not_ask(self):
        self.add_voice(曲名="花好月園", 聲部="中阮")
        self.add_voice(曲名="花好月圓", 聲部="大阮")
        self.catalog.update_piece("p1", {"notes": "一"})
        self.assertEqual([row[2] for row in self.added()], ["大阮"])
        self.assertEqual(self.only().kind, UndecidedKind.UNKNOWN_PIECE)


class TestRemovedVoice(NewVoicesTestCase):
    """刪掉一列：登記了檔案的直接放回，其餘由人選"""

    def remove_voice(self, *row_ids: str) -> None:
        """人在編制與分譜刪掉這幾列"""
        for row_id in row_ids:
            self.google.sheets.remove_row(SHEET_PARTS_PAGE, int(self.voice_cell(row_id, "曲名")[1:]))

    def restored(self) -> list:
        """通知過的每一列放回：（哪一筆，為什麼）"""
        return [(row.spot.record, row.reason.text) for report in self.reports for row in report.restored]

    def test_a_voice_without_a_file_can_be_put_back_or_removed(self):
        for choice, left in (("放回", ["曲笛", "琵琶", "二胡 I"]), ("從譜庫移除", ["曲笛", "二胡 I"])):
            with self.subTest(choice=choice):
                self.setUp()
                page = self.voices_page()
                self.remove_voice("t2")
                before = self.everything()
                change = self.only()
                self.assertEqual((change.kind, change.spot.record, [each.text.text for each in change.choices]),
                                 (UndecidedKind.MISSING, "琵琶", ["放回", "從譜庫移除"]))
                self.assertEqual((self.everything(), self.restored()), (before, []))
                self.assertEqual(self.settle(pick(change, choice)), [])
                self.assertEqual([name for name, _ in self.instrumentation("e1")], left)
                self.assertEqual(self.voices_page(), [row for row in page if row["編號"] != "t2" or "琵琶" in left])
                self.assertEqual(self.log(), [("spreadsheet", "e1", "", "琵琶", "voice", "琵琶", "")] if len(left) == 2 else [])

    def test_a_voice_whose_score_is_not_on_drive_yet_comes_straight_back(self):
        """另一台電腦匯入、還沒上傳的：只記著內容，不是缺譜"""
        add_row(self.google, SHEET_PARTS, id="t9", edition_id="e1", instrument_name="古箏", sort_order="9", md5="9e107d9d372bb6826bd81d3542a419d6")
        self.open()
        self.remove_voice("t9")
        self.assertEqual((self.listed(), self.restored()), ([], [("古箏", "登記了檔案，只能放回")]))
        self.assertIn("古箏", [name for name, _ in self.instrumentation("e1")])

    def test_a_voice_with_a_file_and_the_score_come_straight_back(self):
        page = sorted(self.voices_page(), key=lambda row: row["編號"])
        parts = records(self.google, SHEET_PARTS)
        self.remove_voice("t1", "score:e1:", "score:e3:")
        self.assertEqual(self.listed(), [])
        self.assertEqual(sorted(self.voices_page(), key=lambda row: row["編號"]), page)
        self.assertEqual((records(self.google, SHEET_PARTS), self.log()), (parts, []))
        self.assertEqual(self.restored(), [
            ("總譜", "每一處都有總譜，不能刪"), ("曲笛", "登記了檔案，只能放回"), ("乙版 › 總譜", "每一處都有總譜，不能刪"),
        ])
        self.assertEqual(self.google.sheets.link(SHEET_PARTS_PAGE, self.voice_cell("t1", "分譜")), FILE_URL.format(self.flute_file))
        self.reports.clear()
        self.open()
        self.assertEqual(self.reports, [])

    def test_an_ordinary_write_puts_it_back_too(self):
        self.remove_voice("t1")
        self.catalog.update_piece("p1", {"notes": "一"})
        self.assertEqual((self.voice_row("t1")["聲部"], self.restored()), ("曲笛", [("曲笛", "登記了檔案，只能放回")]))

    def test_an_emptied_row(self):
        for row_id in ("t1", "t2"):
            for column in PARTS_COLUMNS:
                if column != "編號":
                    self.google.sheets.type_link(SHEET_PARTS_PAGE, self.voice_cell(row_id, column), "", "")
        change = self.only()
        self.assertEqual((change.kind, change.spot.record), (UndecidedKind.EMPTIED, "琵琶"))
        self.assertEqual((self.voice_row("t1")["聲部"], self.voice_row("t1")["人數"], self.restored()),
                         ("曲笛", "2", [("曲笛", "登記了檔案，只能放回")]))
        self.assertEqual(self.google.sheets.link(SHEET_PARTS_PAGE, self.voice_cell("t1", "分譜")), FILE_URL.format(self.flute_file))
        self.assertEqual(self.settle(pick(change, "從譜庫移除")), [])
        self.assertEqual([name for name, _ in self.instrumentation("e1")], ["曲笛", "二胡 I"])

    def test_every_row_of_a_place_removed(self):
        self.remove_voice("score:e3:", "t6")
        change = self.only()
        self.assertEqual(self.settle(pick(change, "從譜庫移除")), [])
        self.assertEqual([row for row in self.voices_page() if row["版本"] == "乙版"], [])
        self.assertEqual(self.shown("e3")["缺譜"], "還沒登記編制")

    def test_a_file_registered_meanwhile_is_not_lost(self):
        self.remove_voice("t2")
        decision = pick(self.only(), "從譜庫移除")
        file = self.google.drive.file(self.flute_file)
        CatalogService(self.google.sheets, self.google.drive).register_files(PendingRegistration("e1", "", {"琵琶": file}))
        self.catalog.settle([decision])
        self.assertEqual([name for name, _ in self.instrumentation("e1")], ["曲笛", "琵琶", "二胡 I"])
        self.assertEqual(self.voice_row("t2")["分譜"], "開啟分譜")

    def test_the_edition_removed_together_with_its_rows(self):
        self.remove("e3")
        self.remove_voice("score:e3:", "t6")
        changes = self.listed()
        self.assertEqual(self.settle(*(pick(change, "從譜庫移除") for change in changes)), [])
        self.assertEqual(([part["id"] for part in records(self.google, SHEET_PARTS)], len(self.editions("山村組曲"))),
                         (["s1", "t1", "t2", "t3", "t4", "t5"], 1))

    def test_a_voice_retyped_after_its_row_was_removed(self):
        self.remove_voice("t2")
        self.add_voice(曲名="花好月圓", 聲部="琵琶", 人數="4")
        gone = next(change for change in self.listed() if change.kind is UndecidedKind.MISSING)
        self.assertEqual(self.settle(pick(gone, "從譜庫移除")), [])
        self.assertEqual(self.instrumentation("e1"), [("曲笛", "2"), ("二胡 I", "6"), ("琵琶", "4")])


class TestVoiceFailures(NewVoicesTestCase):
    """每一次請求失敗或回應沒收到後以新的譜庫服務重新打開，結果都一樣"""

    def reopened(self) -> None:
        super().reopened()
        self.catalog = CatalogService(self.google.sheets, self.google.drive, root_folder_id=self.root)
        self.catalog.watch_take_in(self.reports.append)

    def edit(self) -> None:
        """人改了這些：新曲目與它的聲部、既有曲目的人數、名稱、檔案與新聲部，刪掉一列登記了檔案的"""
        self.file = self.google.drive.add_file("琵琶.pdf", self.root)
        self.add(曲名="步步高", 作曲家="呂文成")
        self.type_voice("t3", "人數", "6-8")
        self.type_voice("t2", "聲部", "柳琴")
        self.paste_file("t2", self.file)
        self.add_with_file(self.score_file, 曲名="步步高", 聲部="總譜")
        self.add_voice(曲名="步步高", 聲部="高胡", 人數="2")
        self.add_voice(曲名="花好月圓", 聲部="中阮", 人數="1")
        self.google.sheets.remove_row(SHEET_PARTS_PAGE, int(self.voice_cell("t1", "曲名")[1:]))

    def assert_taken_in_once(self) -> None:
        """每一處都收進了一次，沒有多的列，沒有檔被丟進垃圾桶"""
        self.assertEqual(self.instrumentation("e1"), [("曲笛", "2"), ("柳琴", "1"), ("二胡 I", "6-8"), ("中阮", "1")])
        edition = self.editions("步步高")
        self.assertEqual(len(edition), 1)
        self.assertEqual(self.instrumentation(edition[0]["id"]), [("高胡", "2")])
        parts = records(self.google, SHEET_PARTS)
        self.assertEqual(sorted(part["drive_file_id"] for part in parts if part["drive_file_id"]),
                         sorted([self.score_file, self.score_file, self.flute_file, self.file]))
        self.assertEqual(len(parts), 10)
        self.assertEqual(sorted((voice, field, new) for *_, voice, field, _, new in self.log()), sorted([
            ("二胡 I", "headcount", "6-8"), ("琵琶", "voice", ""), ("柳琴", "voice", "柳琴"), ("高胡", "voice", "高胡"),
            ("高胡", "headcount", "2"), ("中阮", "voice", "中阮"), ("中阮", "headcount", "1"),
        ]))
        self.assertEqual(len(self.voices_page()), len({row["編號"] for row in self.voices_page()}))
        self.assertEqual(len(self.voices_page()), 13)
        self.assertFalse(any(self.google.drive.is_trashed(file) for file in (self.score_file, self.flute_file, self.file)))

    def fail_every_step(self, act) -> int:
        """act 的每一次請求各失敗一次（沒生效、生效了沒收到回應），之後以新的譜庫服務打開；回傳失敗過幾次"""
        reached = 0
        for applied in (False, True):
            for step in range(1, 40):
                with self.subTest(applied=applied, step=step):
                    self.setUp()
                    self.edit()
                    start = self.google.requests
                    self.google.fail_at(start + step, CatalogErrorKind.OFFLINE, applied=applied)
                    try:
                        act()
                    except CatalogError:
                        pass
                    if self.google.requests - start < step:
                        break
                    reached += 1
                    self.reopened()
                    self.assertEqual(self.listed(), [])
                    self.assert_taken_in_once()
                    writes = len(self.google.sheets.writes)
                    self.open()
                    self.assertEqual(len(self.google.sheets.writes), writes)
        return reached

    def test_opening(self):
        self.assertGreater(self.fail_every_step(lambda: self.catalog.open_with(lambda: None)), 10)

    def test_another_write(self):
        self.assertGreater(self.fail_every_step(lambda: self.catalog.update_piece("p2", {"genre": "合奏"})), 10)

    def test_settling(self):
        reached = 0
        for applied in (False, True):
            for step in range(1, 40):
                with self.subTest(applied=applied, step=step):
                    self.setUp()
                    self.add_voice(曲名="花好月園", 聲部="中阮")
                    self.google.sheets.remove_row(SHEET_PARTS_PAGE, int(self.voice_cell("t2", "曲名")[1:]))
                    gone, unknown = sorted(self.listed(), key=lambda change: change.kind is not UndecidedKind.MISSING)
                    decisions = [pick(gone, "從譜庫移除"), pick(unknown, "是這一首", 曲目="花好月圓")]
                    start = self.google.requests
                    self.google.fail_at(start + step, CatalogErrorKind.OFFLINE, applied=applied)
                    try:
                        self.catalog.settle(decisions)
                    except CatalogError:
                        pass
                    if self.google.requests - start < step:
                        break
                    reached += 1
                    self.assertEqual(self.catalog.settle(decisions).undecided, ())
                    self.assertEqual(self.instrumentation("e1"), [("曲笛", "2"), ("二胡 I", "6"), ("中阮", "")])
                    self.assertEqual([row[3:] for row in self.log()], [("琵琶", "voice", "琵琶", ""), ("中阮", "voice", "", "中阮")])
        self.assertGreater(reached, 4)


class TestDeletedByAnOlderVersion(VoicesTestCase):
    """人在頁上打了字，舊版泠靈把那一筆從譜庫刪掉：那一列拿掉，打的字列在「查看」，不會悄悄不見"""

    def discarded(self) -> list:
        """通知過的、沒地方收的：（曲目，哪一筆，欄，原本，打的字）"""
        return [
            (cell.spot.title, cell.spot.record, cell.spot.column, cell.old, cell.typed)
            for report in self.reports for cell in report.discarded
        ]

    def delete(self, sheet: str, record_id: str) -> None:
        """舊版泠靈刪掉程式用的工作表的一列"""
        rows = self.google.sheets.rows(sheet)
        self.google.sheets.remove_row(sheet, next(n for n, row in enumerate(rows, start=1) if row[0] == record_id))

    def test_what_was_typed_on_a_replaced_voice_is_listed(self):
        self.type_voice("t2", "人數", "6-8")
        self.type_voice("t2", "備註", "請借二胡弓")
        self.type_voice("t2", "分譜", "")
        self.delete(SHEET_PARTS, "t2")
        add_row(self.google, SHEET_PARTS, id="t9", edition_id="e1", instrument_name="柳琴", sort_order="2", headcount_min="1")
        self.open()
        self.assertEqual(self.discarded(), [
            ("花好月圓", "琵琶", "人數", "1", "6-8"), ("花好月圓", "琵琶", "備註", "", "請借二胡弓"),
        ])
        self.assertNotIn("t2", [row["編號"] for row in self.voices_page()])
        writes = len(self.google.sheets.writes)
        self.open()
        self.assertEqual((len(self.google.sheets.writes), len(self.discarded())), (writes, 2))

    def test_what_was_typed_on_a_deleted_piece_is_listed_even_when_the_language_is_changed_first(self):
        self.type("e1", "備註", "重要：下學期要演")
        self.delete(SHEET_PIECES, "p1")
        self.delete(SHEET_EDITIONS, "e1")
        self.catalog.set_header_locale("en")
        self.catalog.set_header_locale("zh_TW")
        self.assertEqual(self.discarded(), [])
        self.catalog.update_piece("p2", {"notes": "適合迎新"})
        self.assertEqual(self.discarded(), [("花好月圓", "", "備註", "", "重要：下學期要演")])
        self.assertEqual({row["曲名"] for row in self.page()}, {"山村組曲"})

    def test_a_piece_deleted_in_ling_ling_is_not_a_loss(self):
        self.type("e1", "備註", "重要")
        self.catalog.delete_piece("p1")
        self.assertEqual(self.discarded(), [])


class TestPlannedBeforeRenaming(VoicesTestCase):
    """讀出來、規劃好之後，人在頁上改了聲部名稱"""

    def test_a_file_assigned_on_the_edition_page_goes_to_the_voice_that_was_shown(self):
        file = self.google.drive.file(self.google.drive.add_file("琵琶.pdf", self.moon_folder))
        page = self.catalog.edition_page("e1", "", OrchestraType.CHINESE)
        self.type_voice("t2", "聲部", "柳琴")
        self.type_voice("t3", "聲部", "琵琶")
        self.catalog.register_files(PendingRegistration("e1", "", {"琵琶": file}, part_ids=page.part_ids))
        self.assertEqual((self.record(SHEET_PARTS, "t2")["instrument_name"], self.record(SHEET_PARTS, "t2")["drive_file_id"]),
                         ("柳琴", file.id))
        self.assertEqual(self.record(SHEET_PARTS, "t3")["drive_file_id"], "")


class TestUnexpectedError(VoicesTestCase):
    """收一頁時程式出錯：那一頁這次不收也不寫，說明是哪一頁；譜庫照樣用得了，其他頁照收"""

    def setUp(self):
        super().setUp()
        self.type("e1", "難度", "5")
        self.paste_folder("e3", self.google.drive.add_folder("新的"))
        self.type_voice("t3", "人數", "8")
        self.add(曲名="步步高")
        broken = mock.patch.object(self.google.drive, "get_file", side_effect=KeyError("parents"))
        broken.start()
        self.repair = broken.stop
        self.addCleanup(mock.patch.stopall)

    def test_only_that_page_waits_and_it_is_said_every_time_it_is_opened(self):
        rows = self.page()
        for _ in range(2):
            self.reports.clear()
            self.open()
            failed = self.reports[-1].failed
            self.assertEqual([page.page for page in failed], ["曲目總覽"])
            self.assertIn("KeyError: 'parents'", failed[0].message)
            self.assertEqual(self.page(), rows)
        self.assertEqual(self.record(SHEET_PIECES, "p1")["difficulty_level"], "3")
        self.assertEqual(self.instrumentation("e1")[-1], ("二胡 I", "8"))
        self.assertEqual(len(records(self.google, SHEET_PIECES)), 2)

    def test_other_writes_work_and_nothing_typed_is_lost(self):
        self.catalog.update_piece("p2", {"notes": "適合迎新"})
        self.assertEqual(self.record(SHEET_PIECES, "p2")["notes"], "適合迎新")
        self.repair()
        self.open()
        self.assertEqual(self.reports[-1].failed, ())
        self.assertEqual((self.shown("e1")["難度"], self.shown("e2")["備註"]), ("5", "適合迎新"))
        self.assertEqual((self.record(SHEET_PIECES, "p1")["difficulty_level"], len(self.editions("步步高"))), ("5", 1))


if __name__ == "__main__":
    unittest.main()
