# -*- coding: utf-8 -*-
"""
曲目總覽（譜庫目錄的第一頁）的測試：對假 Google 驗證每一欄的內容、打開既有的譜庫時補上、泠靈每次寫入時一起更新、
人排序過或改過的列不受影響，以及請求數不隨曲目數增加
"""
import itertools
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from core.catalog_constants import (
    SHEET_COMPOSERS, SHEET_CONCERTS, SHEET_DURATIONS, SHEET_EDITIONS, SHEET_HEADERS, SHEET_MENU, SHEET_MOVEMENTS, SHEET_OVERVIEW,
    SHEET_PAGE_RECORD, SHEET_PARTS, SHEET_PERFORMANCES, SHEET_PIECES,
)
from core.catalog_errors import CatalogError, CatalogErrorKind
from core.catalog_models import DriveFile, EditionFields
from core.catalog_pages import PAGES
from core.catalog_sync import WriteSource, place_writes
from core.constants import OrchestraType
from core.deposit import DepositAction, DepositRecord
from core.deposit_revert import RevertAction, RevertFile
from core.models import Headcount, Project
from core.publish_log import PublishAction, PublishRecord
from services.catalog_service import CatalogService, PendingEdition, PendingRegistration
from test_catalog_service import CatalogTestCase, add_row

# 曲目總覽的欄，依看到的順序（案卷 #156 的三頁的內容；編號藏在曲名後面）
COLUMNS = [
    "曲名", "編號", "作曲家", "編曲", "區別", "體裁", "版本", "出版社", "年份", "不可外借", "曲種", "難度", "時長", "編制", "缺譜",
    "樂譜", "上次演出", "備註", "版本備註",
]


class OverviewPageTestCase(CatalogTestCase):
    """中文欄名、還沒有曲目總覽的譜庫目錄；編號依序抽成 n1、n2…"""

    def setUp(self):
        super().setUp()
        numbers = itertools.count(1)
        self.catalog = CatalogService(
            self.google.sheets, self.google.drive, sleep=self.waits.append, new_id=lambda: f"n{next(numbers)}",
        )
        for sheet in (SHEET_PAGE_RECORD, SHEET_MENU):
            self.google.sheets.delete_tab(sheet)
        self.catalog.set_header_locale("zh_TW")
        add_row(self.google, SHEET_COMPOSERS, id="c1", name="黃貽鈞")

    def add_moon(self) -> None:
        """《花好月圓》：每一欄都填了，一個版本，編制四個聲部，缺中阮"""
        add_row(
            self.google, SHEET_PIECES, id="p1", composer_id="c1", title="花好月圓", arranger="彭修文", genre="合奏",
            difficulty_level="3", notes="適合迎新", active_edition_id="e1",
        )
        add_row(self.google, SHEET_EDITIONS, id="e1", piece_id="p1", drive_folder_id="folder-1", notes="有弓法")
        add_row(self.google, SHEET_DURATIONS, id="d1", piece_id="p1", edition_id="e1", seconds="270")
        add_row(self.google, SHEET_PARTS, id="s1", edition_id="e1", is_score="TRUE", drive_file_id="f0")
        for order, (name, least, most, file) in enumerate(
            [("曲笛", "2", "", "f1"), ("琵琶", "1", "", "f2"), ("中阮", "2", "", ""), ("二胡 I", "6", "8", "f3")], start=1,
        ):
            add_row(
                self.google, SHEET_PARTS, id=f"t{order}", edition_id="e1", instrument_name=name, sort_order=str(order),
                headcount_min=least, headcount_max=most, drive_file_id=file,
            )
        add_row(
            self.google, SHEET_PERFORMANCES, id="s1", piece_id="p1", edition_id="e1", performance_date="2026-12-11",
            status="performed",
        )

    def page(self) -> list:
        """曲目總覽的每一列（欄名對值），依頁上的順序"""
        rows = self.google.sheets.rows(SHEET_OVERVIEW)
        self.assertEqual(rows[0], COLUMNS)
        return [dict(zip(COLUMNS, row + [""] * (len(COLUMNS) - len(row)))) for row in rows[1:]]

    def column(self, name: str) -> list:
        """曲目總覽每一列某一欄的值"""
        return [row[name] for row in self.page()]


def with_concerts(google, before: dict) -> dict:
    """打開之後該有的：每一筆演出紀錄只多了是哪一場，場次多了那幾場，其他一格都不變"""
    concerts = google.sheets.rows(SHEET_CONCERTS)
    column = SHEET_HEADERS[SHEET_PERFORMANCES].index("concert_id")
    header, *rows = before[SHEET_PERFORMANCES]
    ids = {(row[2], row[3] if len(row) > 3 else ""): row[0] for row in concerts[1:]}
    padded = [row + [""] * (column + 1 - len(row)) for row in rows]
    placed = [[*row[:column], ids[(row[3], row[4])], *row[column + 1:]] for row in padded]
    return {**before, SHEET_PERFORMANCES: [header, *placed], SHEET_CONCERTS: concerts}


class TestAddedOnOpen(OverviewPageTestCase):
    """既有的譜庫第一次打開時補上曲目總覽"""

    def test_opening_a_catalog_without_the_page_puts_it_in_front_with_a_row_for_the_edition(self):
        self.add_moon()
        self.assertIsNone(self.catalog.open_with(lambda: None).error)
        self.assertEqual(self.google.sheets.tabs()[0], SHEET_OVERVIEW)
        self.assertEqual(self.page(), [dict(zip(COLUMNS, [
            "花好月圓", "e1", "黃貽鈞", "彭修文", "", "", "", "", "", "", "合奏", "3", "4:30", "曲笛×2、琵琶、中阮×2、二胡 I×6-8",
            "缺 1：中阮", "開啟資料夾", "2026-12-11", "適合迎新", "有弓法",
        ]))])
        self.assertEqual(self.google.sheets.link(SHEET_OVERVIEW, self.google.sheets.cell_of(SHEET_OVERVIEW, "樂譜", 2)), "https://drive.google.com/drive/folders/folder-1")

    def test_adding_the_page_leaves_every_other_sheet_as_it_was(self):
        self.add_moon()
        before = {title: self.google.sheets.rows(title) for title in self.google.sheets.tabs()}
        self.catalog.open_with(lambda: None).error
        after = {title: self.google.sheets.rows(title) for title in self.google.sheets.tabs()}
        self.assertEqual({title: after[title] for title in before}, with_concerts(self.google, before))
        self.assertEqual(set(after) - set(before), {*(page.title for page in PAGES), SHEET_PAGE_RECORD, SHEET_MENU})
        self.assertTrue(self.google.sheets.is_hidden(SHEET_PAGE_RECORD))

    def test_a_failure_leaves_the_catalog_as_it_was_and_the_next_open_adds_the_page(self):
        self.add_moon()
        before = {title: self.google.sheets.rows(title) for title in self.google.sheets.tabs()}
        self.google.sheets.fail_write(1, CatalogErrorKind.OFFLINE)
        self.assertIs(self.catalog.open_with(lambda: None).error.kind, CatalogErrorKind.OFFLINE)
        self.assertEqual({title: self.google.sheets.rows(title) for title in self.google.sheets.tabs()}, before)
        self.assertIsNone(self.catalog.open_with(lambda: None).error)
        self.assertEqual(self.column("曲名"), ["花好月圓"])

    def test_opening_again_after_the_response_was_lost_writes_nothing_more(self):
        self.add_moon()
        self.google.sheets.fail_write(1, CatalogErrorKind.OFFLINE, applied=True)
        self.assertIs(self.catalog.open_with(lambda: None).error.kind, CatalogErrorKind.OFFLINE)
        writes = len(self.google.sheets.writes)
        self.assertIsNone(self.catalog.open_with(lambda: None).error)
        self.assertEqual(len(self.google.sheets.writes), writes)
        self.assertEqual(self.column("曲名"), ["花好月圓"])

    def test_opening_adds_the_page_with_the_same_requests_for_1_and_200_pieces(self):
        counts = []
        for size in (1, 200):
            self.setUp()
            for n in range(size):
                add_row(self.google, SHEET_PIECES, id=f"x{n}", title=f"曲{n}")
                add_row(self.google, SHEET_EDITIONS, id=f"y{n}", piece_id=f"x{n}")
            before = self.google.requests
            self.catalog.open_with(lambda: None).error
            self.assertEqual(len(self.page()), size)
            counts.append(self.google.requests - before)
        # 列出工作表名稱、讀取、寫入各一次
        self.assertEqual(counts, [3, 3])

    def test_pieces_added_by_hand_get_their_id_and_their_row_in_the_same_request(self):
        add_row(self.google, SHEET_PIECES, title="將軍令", composer_id="新作曲家")
        self.catalog.open_with(lambda: None).error
        piece_id = self.google.sheets.rows(SHEET_PIECES)[1][0]
        self.assertEqual([(row["曲名"], row["編號"], row["作曲家"]) for row in self.page()], [("將軍令", piece_id, "新作曲家")])
        self.assertEqual(len(self.google.sheets.writes), 2)

    def test_a_catalog_without_pieces_gets_an_empty_page_that_the_first_piece_fills(self):
        self.catalog.open_with(lambda: None).error
        self.assertEqual(self.page(), [])
        self.catalog.add_rows(self.catalog.new_rows(SHEET_PIECES, [{"title": "將軍令"}]))
        self.assertEqual(self.column("曲名"), ["將軍令"])
        self.assertEqual(self.google.sheets.table_end(SHEET_OVERVIEW), 2)

    def test_deleting_the_page_brings_it_back_on_the_next_open(self):
        self.add_moon()
        self.catalog.open_with(lambda: None).error
        self.google.sheets.delete_tab(SHEET_OVERVIEW)
        self.catalog.update_piece("p1", {"title": "花好月圓夜"})
        self.assertNotIn(SHEET_OVERVIEW, self.google.sheets.tabs())
        self.catalog.open_with(lambda: None).error
        self.assertEqual((self.google.sheets.tabs()[0], self.column("曲名")), (SHEET_OVERVIEW, ["花好月圓夜"]))

    def test_blank_cells_that_are_still_to_be_filled_are_marked(self):
        self.catalog.open_with(lambda: None).error
        columns = self.google.sheets.page(SHEET_OVERVIEW).page.columns
        self.assertEqual([c.names[0] for c in columns if c.needed], ["作曲家", "曲種", "難度", "時長"])
        self.assertEqual([c.names[0] for c in columns if c.computed], ["編制", "缺譜", "上次演出"])


class TestRows(OverviewPageTestCase):
    """一個版本一列"""

    def test_editions_of_a_piece_are_next_to_each_other_and_a_piece_without_one_has_a_row(self):
        for piece_id, title in (("p1", "展覽會之畫"), ("p2", "夜行船")):
            add_row(self.google, SHEET_PIECES, id=piece_id, title=title)
        add_row(self.google, SHEET_EDITIONS, id="e1", piece_id="p1", edition_label="甲出版社版")
        add_row(self.google, SHEET_PIECES, id="p3", title="牧歌")
        add_row(self.google, SHEET_EDITIONS, id="e2", piece_id="p2")
        add_row(self.google, SHEET_EDITIONS, id="e3", piece_id="p1", edition_label="乙出版社版")
        self.catalog.open_with(lambda: None).error
        self.assertEqual([(row["曲名"], row["版本"], row["編號"]) for row in self.page()], [
            ("展覽會之畫", "甲出版社版", "e1"), ("展覽會之畫", "乙出版社版", "e3"), ("夜行船", "", "e2"), ("牧歌", "", "p3"),
        ])
        self.assertEqual(self.google.sheets.link(SHEET_OVERVIEW, self.google.sheets.cell_of(SHEET_OVERVIEW, "樂譜", 2)), "")

    def test_the_instrumentation_is_the_one_of_the_edition_in_the_row(self):
        add_row(self.google, SHEET_PIECES, id="p1", title="展覽會之畫", active_edition_id="e1")
        for edition, voice in (("e1", "Flute"), ("e2", "Oboe")):
            add_row(self.google, SHEET_EDITIONS, id=edition, piece_id="p1", edition_label=edition)
            add_row(self.google, SHEET_PARTS, id=f"t-{edition}", edition_id=edition, instrument_name=voice)
        self.catalog.open_with(lambda: None).error
        self.assertEqual(self.column("編制"), ["長笛", "雙簧管"])

    def test_only_the_movements_have_a_duration(self):
        add_row(self.google, SHEET_PIECES, id="p1", title="山村組曲")
        for movement, seconds in (("m1", "150"), ("m2", "120")):
            add_row(self.google, SHEET_MOVEMENTS, id=movement, piece_id="p1", name=movement)
            add_row(self.google, SHEET_DURATIONS, id=f"d-{movement}", piece_id="p1", movement_id=movement, seconds=seconds)
        self.catalog.open_with(lambda: None).error
        self.assertEqual(self.column("時長"), ["4:30"])


class TestMissingParts(OverviewPageTestCase):
    """缺譜：有沒有登記檔案，跟版本頁相同；總譜也算一份"""

    def setUp(self):
        super().setUp()
        add_row(self.google, SHEET_PIECES, id="p1", title="山村組曲")
        add_row(self.google, SHEET_EDITIONS, id="e1", piece_id="p1")

    def part(self, voice: str, file: str = "", movement: str = "", least: str = "1", most: str = "") -> None:
        """在一處加一個聲部；voice 是「總譜」時加總譜列"""
        values = {"is_score": "TRUE"} if voice == "總譜" else {"instrument_name": voice}
        add_row(
            self.google, SHEET_PARTS, id=f"{movement}-{voice}", edition_id="e1", movement_id=movement, drive_file_id=file,
            headcount_min=least, headcount_max=most, **values,
        )

    def missing(self) -> str:
        """打開譜庫後，這一列的缺譜"""
        self.catalog.open_with(lambda: None).error
        return self.column("缺譜")[0]

    def test_everything_is_there(self):
        self.part("總譜", "f0")
        self.part("二胡", "f1")
        self.assertEqual(self.missing(), "齊全")

    def test_missing_voices_and_the_score_are_counted_and_named(self):
        self.part("二胡", "f1")
        self.part("中阮")
        self.part("大提琴")
        self.assertEqual(self.missing(), "缺 3：總譜、中阮、大提琴")

    def test_a_score_row_without_a_file_is_missing_too(self):
        self.part("總譜")
        self.part("二胡", "f1")
        self.assertEqual(self.missing(), "缺 1：總譜")

    def test_an_optional_voice_says_so(self):
        self.part("總譜", "f0")
        self.part("古箏", least="0", most="1")
        self.assertEqual(self.missing(), "缺 1：古箏（可有可無）")

    def test_without_an_instrumentation_nothing_is_known(self):
        self.part("總譜", "f0")
        self.assertEqual(self.missing(), "還沒登記編制")

    def test_movements_are_named(self):
        add_row(self.google, SHEET_MOVEMENTS, id="m2", piece_id="p1", movement_number="2", name="市集", sort_order="2")
        add_row(self.google, SHEET_MOVEMENTS, id="m1", piece_id="p1", movement_number="1", name="晨霧", sort_order="1")
        for movement in ("m2", "m1"):
            self.part("總譜", "f0" if movement == "m1" else "", movement)
            self.part("二胡", movement=movement)
        self.assertEqual(self.missing(), "缺 3：1 晨霧：二胡、2 市集：總譜、2 市集：二胡")


class TestUpdatedWithEveryWrite(OverviewPageTestCase):
    """泠靈每次寫入譜庫時，在同一個請求裡更新曲目總覽有變的格子"""

    def setUp(self):
        super().setUp()
        self.root = self.google.drive.add_folder("譜庫")
        self.scores = self.catalog.scores_folder(self.root)
        self.add_moon()
        self.catalog.open_with(lambda: None).error

    def cells_written(self, write) -> list:
        """執行 write，回傳它寫進曲目總覽的範圍；一定在一次寫入裡"""
        before = len(self.google.sheets.writes)
        write()
        sent = self.google.sheets.writes[before:]
        self.assertEqual(len(sent), 1)
        return [cell for cell, _ in sent[0] if cell.startswith(f"'{SHEET_OVERVIEW}'")]

    def test_editing_a_piece_changes_only_its_cell(self):
        sent = self.cells_written(lambda: self.catalog.update_piece("p1", {"difficulty_level": "4"}))
        self.assertEqual((sent, self.column("難度")), ([f"'{SHEET_OVERVIEW}'!L2"], ["4"]))

    def test_editing_a_piece_changes_every_edition_of_it(self):
        self.catalog.create_edition(PendingEdition("p1", EditionFields("乙版"), {"e1": EditionFields("甲版")}, self.root))
        self.catalog.update_piece("p1", {"title": "花好月圓夜"})
        self.assertEqual([(row["曲名"], row["版本"]) for row in self.page()], [("花好月圓夜", "甲版"), ("花好月圓夜", "乙版")])

    def test_the_duration_set_in_the_window(self):
        self.catalog.set_piece_duration("p1", 300, "me@example.com")
        self.assertEqual(self.column("時長"), ["5:00"])

    def test_registering_a_file_fills_the_missing_part(self):
        file = DriveFile("f9", "中阮.pdf")
        sent = self.cells_written(
            lambda: self.catalog.register_files(PendingRegistration("e1", "", {"中阮": file}, None)),
        )
        self.assertEqual((sent, self.column("缺譜")), ([f"'{SHEET_OVERVIEW}'!O2"], ["齊全"]))

    def test_saving_a_project(self):
        project = Project()
        group = project.add_group("花好月圓", "總譜")
        project.link_group(group, self.catalog.read_place("e1", "", OrchestraType.CHINESE))
        project.set_headcount(group, 0, Headcount(3))
        outcome = self.catalog.sync_instrumentation(
            place_writes(project), OrchestraType.CHINESE, "me@example.com", WriteSource.SAVE, {},
        )
        self.assertTrue(outcome.written)
        self.assertEqual(self.column("編制"), ["曲笛×3、琵琶、中阮×2、二胡 I×6-8"])

    def test_depositing_and_reverting_the_deposit(self):
        file = DriveFile("f9", "中阮.pdf")
        record = DepositRecord("e1", "", "g1", "花好月圓", "中阮", "總譜", "中阮.pdf", file, DepositAction.NEW)
        deposit_id = self.catalog.begin_deposit([record], "me@example.com")
        self.catalog.record_deposits(deposit_id, [record], "me@example.com")
        self.assertEqual(self.column("缺譜"), ["齊全"])
        entry = next(entry for entry in self.catalog.deposit_log() if not entry.pending)
        self.catalog.record_revert(deposit_id, [(RevertFile(entry, RevertAction.TRASH), "")], "me@example.com")
        self.assertEqual(self.column("缺譜"), ["缺 1：中阮"])

    def test_a_performance_changes_the_last_performed_date(self):
        self.catalog.add_rows(self.catalog.new_rows(SHEET_PERFORMANCES, [
            {"piece_id": "p1", "performance_date": "2027-06-05", "status": "performed"},
        ]))
        self.assertEqual(self.column("上次演出"), ["2027-06-05"])

    def test_a_new_edition_goes_next_to_the_others_of_its_piece(self):
        self.catalog.add_rows(self.catalog.new_rows(SHEET_PIECES, [{"title": "將軍令"}]))
        self.catalog.create_edition(PendingEdition("p1", EditionFields("乙版"), {"e1": EditionFields("甲版")}, self.root))
        self.assertEqual([(row["曲名"], row["版本"]) for row in self.page()],
                         [("花好月圓", "甲版"), ("花好月圓", "乙版"), ("將軍令", "")])
        self.assertEqual(self.google.sheets.table_end(SHEET_OVERVIEW), 4)

    def test_a_piece_keeps_its_row_when_it_gets_its_first_edition_and_when_it_loses_its_last(self):
        piece_id = self.catalog.add_rows(self.catalog.new_rows(SHEET_PIECES, [{"title": "將軍令"}]))[0]
        self.google.sheets.set_cell(SHEET_OVERVIEW, self.google.sheets.cell_of(SHEET_OVERVIEW, "難度", 3), "5")
        edition_id = self.catalog.create_edition(PendingEdition(piece_id, EditionFields(), {}, self.root))
        self.assertEqual([(row["曲名"], row["編號"], row["難度"]) for row in self.page()],
                         [("花好月圓", "e1", "3"), ("將軍令", edition_id, "5")])
        self.catalog.delete_record(SHEET_EDITIONS, edition_id)
        self.assertEqual([(row["曲名"], row["編號"], row["難度"], row["樂譜"]) for row in self.page()],
                         [("花好月圓", "e1", "3", "開啟資料夾"), ("將軍令", piece_id, "5", "")])

    def test_deleting_a_piece_removes_its_rows(self):
        self.catalog.add_rows(self.catalog.new_rows(SHEET_PIECES, [{"title": "將軍令"}]))
        self.catalog.delete_piece("p1")
        self.assertEqual(self.column("曲名"), ["將軍令"])
        self.assertEqual([row[1] for row in self.google.sheets.rows(SHEET_PAGE_RECORD)[1:]].count(SHEET_OVERVIEW), 1)

    def test_deleting_the_only_piece_leaves_a_blank_row_that_the_next_piece_fills(self):
        self.catalog.delete_piece("p1")
        self.assertEqual(self.page(), [])
        self.assertEqual(self.google.sheets.table_end(SHEET_OVERVIEW), 2)
        self.catalog.add_rows(self.catalog.new_rows(SHEET_PIECES, [{"title": "將軍令"}]))
        self.assertEqual(self.column("曲名"), ["將軍令"])
        self.assertEqual(self.google.sheets.table_end(SHEET_OVERVIEW), 2)

    def test_a_new_folder_brings_its_link(self):
        self.catalog.update_edition("e1", {"drive_folder_id": "folder-2"})
        self.assertEqual(self.google.sheets.link(SHEET_OVERVIEW, self.google.sheets.cell_of(SHEET_OVERVIEW, "樂譜", 2)), "https://drive.google.com/drive/folders/folder-2")
        self.catalog.update_edition("e1", {"drive_folder_id": ""})
        self.assertEqual((self.column("樂譜"), self.google.sheets.link(SHEET_OVERVIEW, self.google.sheets.cell_of(SHEET_OVERVIEW, "樂譜", 2))), ([""], ""))

    def test_logs_do_not_read_or_write_the_page(self):
        before = self.google.requests
        self.catalog.begin_publish([PublishRecord(PublishAction.START, group="花好月圓")], "officer_amy")
        self.assertEqual(self.google.requests - before, 3)
        self.assertEqual({cell.split("!")[0] for cell, _ in self.google.sheets.writes[-1]}, {"'發譜紀錄'"})

    def test_a_write_that_changes_nothing_sends_nothing(self):
        writes = len(self.google.sheets.writes)
        self.catalog.set_piece_duration("p1", 270, "me@example.com")
        self.catalog.open_with(lambda: None).error
        self.assertEqual(len(self.google.sheets.writes), writes)

    def test_a_failed_write_leaves_the_page_and_the_catalog_alone(self):
        self.google.sheets.fail_write(1, CatalogErrorKind.OFFLINE)
        with self.assertRaises(CatalogError):
            self.catalog.update_piece("p1", {"title": "花好月圓夜"})
        self.assertEqual((self.column("曲名"), self.google.sheets.rows(SHEET_PIECES)[1][2]), (["花好月圓"], "花好月圓"))

    def test_sending_a_new_piece_again_after_the_response_was_lost_adds_one_row(self):
        rows = self.catalog.new_rows(SHEET_PIECES, [{"title": "將軍令"}])
        self.google.sheets.fail_write(1, CatalogErrorKind.OFFLINE, applied=True)
        with self.assertRaises(CatalogError):
            self.catalog.add_rows(rows)
        self.catalog.add_rows(rows)
        self.assertEqual(self.column("曲名"), ["花好月圓", "將軍令"])

    def test_the_requests_of_a_write_do_not_grow_with_the_pieces(self):
        counts = []
        for size in (0, 200):
            for n in range(size):
                add_row(self.google, SHEET_PIECES, id=f"x{n}", title=f"曲{n}")
            self.catalog.open_with(lambda: None).error
            before = self.google.sheets_requests
            self.catalog.update_record(SHEET_PIECES, "p1", {"notes": f"第 {size} 次"})
            counts.append(self.google.sheets_requests - before)
        # 列出工作表名稱、讀取、寫入各一次
        self.assertEqual(counts, [3, 3])

    def test_what_an_older_version_wrote_shows_up_on_the_next_open(self):
        self.google.sheets.set_cell(SHEET_PIECES, "J2", "5")
        self.catalog.open_with(lambda: None).error
        self.assertEqual(self.column("難度"), ["5"])

    def test_changing_the_header_language_changes_the_page_too(self):
        self.google.sheets.set_cell(SHEET_OVERVIEW, self.google.sheets.cell_of(SHEET_OVERVIEW, "難度", 2), "5")
        self.catalog.set_header_locale("en")
        rows = self.google.sheets.rows(SHEET_OVERVIEW)
        self.assertEqual(rows[0][:4], ["Title", "ID", "Composer", "Arranger"])
        self.assertEqual(rows[1][COLUMNS.index("難度"):COLUMNS.index("樂譜") + 1], [
            "5", "4:30", "Qudi×2, Pipa, Zhongruan×2, Erhu I×6-8", "Missing 1: Zhongruan", "Open folder",
        ])
        self.catalog.set_header_locale("zh_TW")
        self.assertEqual([(row["缺譜"], row["樂譜"], row["難度"]) for row in self.page()], [("缺 1：中阮", "開啟資料夾", "5")])


class TestWhatPeopleDidOnThePage(OverviewPageTestCase):
    """人在頁上排序、改過、新增與刪掉的列，還沒收進之前都不動；算出來的欄照樣改回"""

    def setUp(self):
        super().setUp()
        self.add_moon()
        for piece_id, title, level in (("p2", "山村組曲", "4"), ("p3", "望月", "1")):
            add_row(self.google, SHEET_PIECES, id=piece_id, title=title, difficulty_level=level)
            add_row(self.google, SHEET_EDITIONS, id=f"e-{piece_id}", piece_id=piece_id, drive_folder_id=f"folder-{piece_id}")
        self.catalog.open_with(lambda: None).error

    def row(self, edition_id: str) -> dict:
        """頁上編號是 edition_id 的那一列"""
        return next(row for row in self.page() if row["編號"] == edition_id)

    def test_after_sorting_the_right_row_is_still_the_one_updated(self):
        self.google.sheets.sort_rows(SHEET_OVERVIEW, COLUMNS.index("難度"))
        self.assertEqual(self.column("曲名"), ["望月", "花好月圓", "山村組曲"])
        self.catalog.update_piece("p1", {"title": "花好月圓夜"})
        self.catalog.delete_piece("p3")
        self.assertEqual([(row["曲名"], row["編號"]) for row in self.page()], [("花好月圓夜", "e1"), ("山村組曲", "e-p2")])

    def test_a_cell_a_person_changed_is_kept_while_the_others_are_updated(self):
        self.google.sheets.set_cell(SHEET_OVERVIEW, self.google.sheets.cell_of(SHEET_OVERVIEW, "難度", 2), "五")
        self.catalog.update_piece("p1", {"title": "花好月圓夜", "difficulty_level": "2"})
        self.catalog.update_piece("p1", {"notes": "改過兩次"})
        row = self.row("e1")
        self.assertEqual((row["曲名"], row["難度"], row["備註"]), ("花好月圓夜", "五", "改過兩次"))

    def test_a_cell_a_person_emptied_stays_empty(self):
        self.google.sheets.set_cell(SHEET_OVERVIEW, self.google.sheets.cell_of(SHEET_OVERVIEW, "備註", 2), "")
        self.catalog.update_piece("p1", {"title": "花好月圓夜"})
        self.assertEqual(self.row("e1")["備註"], "")

    def test_a_cell_changed_to_the_same_value_on_both_sides_follows_the_catalog_again(self):
        self.google.sheets.set_cell(SHEET_OVERVIEW, self.google.sheets.cell_of(SHEET_OVERVIEW, "難度", 2), "5")
        self.catalog.update_piece("p1", {"difficulty_level": "5"})
        self.catalog.update_piece("p1", {"difficulty_level": "2"})
        self.assertEqual(self.row("e1")["難度"], "2")

    def test_the_computed_columns_are_put_back(self):
        for cell in (self.google.sheets.cell_of(SHEET_OVERVIEW, name, 2) for name in ("編制", "缺譜", "上次演出")):
            self.google.sheets.set_cell(SHEET_OVERVIEW, cell, "打錯地方")
        self.catalog.update_piece("p2", {"title": "山村"})
        row = self.row("e1")
        self.assertEqual((row["編制"], row["缺譜"], row["上次演出"]),
                         ("曲笛×2、琵琶、中阮×2、二胡 I×6-8", "缺 1：中阮", "2026-12-11"))

    def test_a_pasted_link_is_kept(self):
        url = "https://drive.google.com/drive/u/4/folders/another?usp=drive_link"
        self.google.sheets.type_link(SHEET_OVERVIEW, self.google.sheets.cell_of(SHEET_OVERVIEW, "樂譜", 2), url, url)
        self.catalog.update_edition("e1", {"drive_folder_id": "folder-9", "notes": "校過"})
        self.assertEqual((self.row("e1")["版本備註"], self.google.sheets.link(SHEET_OVERVIEW, self.google.sheets.cell_of(SHEET_OVERVIEW, "樂譜", 2))), ("校過", url))

    def test_the_same_folder_as_a_smart_chip_is_not_a_change_and_is_left_as_it_is(self):
        url = "https://drive.google.com/drive/folders/folder-1?usp=drive_link"
        self.google.sheets.type_link(SHEET_OVERVIEW, self.google.sheets.cell_of(SHEET_OVERVIEW, "樂譜", 2), "花好月圓（彭修文 編曲）", url)
        self.catalog.update_edition("e1", {"notes": "校過"})
        self.assertEqual(self.row("e1")["樂譜"], "花好月圓（彭修文 編曲）")
        self.catalog.update_edition("e1", {"drive_folder_id": "folder-9"})
        self.assertEqual(self.google.sheets.link(SHEET_OVERVIEW, self.google.sheets.cell_of(SHEET_OVERVIEW, "樂譜", 2)), "https://drive.google.com/drive/folders/folder-9")

    def test_a_row_typed_below_the_table_is_left_alone_and_new_pieces_go_after_it(self):
        self.google.sheets.type_row(SHEET_OVERVIEW, ["採茶小調", "", "不詳"])
        self.catalog.add_rows(self.catalog.new_rows(SHEET_PIECES, [{"title": "將軍令"}]))
        self.assertEqual([(row["曲名"], row["作曲家"]) for row in self.page()][3:], [("採茶小調", "不詳"), ("將軍令", "")])

    def test_a_copied_row_sorted_in_front_of_the_original_is_not_taken_for_it(self):
        copied = list(self.google.sheets.rows(SHEET_OVERVIEW)[1])
        copied[0], copied[COLUMNS.index("難度")] = "一首新的", "2"
        self.google.sheets.type_row(SHEET_OVERVIEW, copied)
        self.google.sheets.sort_rows(SHEET_OVERVIEW, COLUMNS.index("難度"))
        self.catalog.update_piece("p1", {"genre": "絲竹"})
        self.assertEqual([(row["曲名"], row["曲種"]) for row in self.page() if row["編號"] == "e1"],
                         [("一首新的", "合奏"), ("花好月圓", "絲竹")])

    def test_a_row_a_person_deleted_is_not_put_back(self):
        self.google.sheets.remove_row(SHEET_OVERVIEW, 3)
        self.catalog.update_piece("p2", {"notes": "改備註"})
        self.catalog.open_with(lambda: None).error
        self.assertEqual(self.column("曲名"), ["花好月圓", "望月"])
        records = self.google.sheets.rows(SHEET_PAGE_RECORD)[1:]
        self.assertEqual([row[0] for row in records if row[1] == SHEET_OVERVIEW], ["e1", "e-p2", "e-p3"])

    def test_without_the_record_a_cell_that_differs_is_kept(self):
        self.google.sheets.set_cell(SHEET_OVERVIEW, self.google.sheets.cell_of(SHEET_OVERVIEW, "難度", 2), "5")
        self.google.sheets.delete_tab(SHEET_PAGE_RECORD)
        self.catalog.update_piece("p1", {"title": "花好月圓夜"})
        self.catalog.update_piece("p1", {"notes": "再改一次"})
        row = self.row("e1")
        self.assertEqual((row["難度"], row["備註"]), ("5", "再改一次"))


if __name__ == '__main__':
    unittest.main()
