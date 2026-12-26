# -*- coding: utf-8 -*-
"""
編制與分譜、演出兩頁，與程式用的工作表隱藏起來的測試：對假 Google 驗證每一欄的內容、曲名與狀態的選單、
打開既有的譜庫時只補缺的、泠靈每次寫入時一起更新，以及請求數不隨曲目數與聲部數增加
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from core.catalog_constants import (
    SHEET_CLUB_SETTINGS, SHEET_COMPOSERS, SHEET_DEPOSIT_LOG, SHEET_EDITIONS, SHEET_HEADERS, SHEET_MENU, SHEET_MOVEMENTS,
    SHEET_OVERVIEW, SHEET_PAGE_RECORD, SHEET_PARTS, SHEET_PARTS_PAGE, SHEET_PERFORMANCES, SHEET_PERFORMANCES_PAGE, SHEET_PIECES,
    SHEET_PUBLISH_LOG, SHEET_SECTIONS,
)
from core.catalog_errors import CatalogErrorKind
from core.catalog_models import DriveFile
from core.catalog_sync import WriteSource, place_writes
from core.catalog_page_layout import LAYOUTS_PAGE
from core.constants import OrchestraType
from core.deposit import DepositAction, DepositRecord
from core.models import Headcount, Project
from core.publish_log import PublishAction, PublishRecord
from services.catalog_ports import SheetWrite
from services.catalog_service import PendingRegistration
from test_catalog_overview_page import OverviewPageTestCase
from test_catalog_link import records
from test_catalog_service import add_row

# 兩頁的欄，依看到的順序（#175 的定案；編號藏在主要那一欄後面）
PARTS_COLUMNS = ["曲名", "編號", "版本", "樂章", "聲部", "人數", "分譜", "備註"]
PERFORMANCES_COLUMNS = [
    "日期", "編號", "演出名稱", "曲名", "版本", "樂章", "場地", "指揮", "獨奏", "演出團體", "狀態", "節目序", "這場人數", "備註",
]
# 看得到的工作表，依先後（案卷 #156）；其餘 SHEET_HEADERS 的工作表都是程式用的
VISIBLE = ["曲目總覽", "演出", "外借", "樂器", "編制與分譜", "社團設定", "聲部組對照"]


class OtherPagesTestCase(OverviewPageTestCase):
    """中文欄名、還沒有給人看的頁的譜庫目錄"""

    def shown(self, title: str, columns: list) -> list:
        """一頁的每一列（欄名對值），依頁上的順序"""
        rows = self.google.sheets.rows(title)
        self.assertEqual(rows[0], columns)
        return [dict(zip(columns, row + [""] * (len(columns) - len(row)))) for row in rows[1:]]

    def parts(self, *columns: str) -> list:
        """編制與分譜每一列的這幾欄"""
        return [tuple(row[column] for column in columns) for row in self.shown(SHEET_PARTS_PAGE, PARTS_COLUMNS)]

    def performances(self, *columns: str) -> list:
        """演出每一列的這幾欄"""
        rows = self.shown(SHEET_PERFORMANCES_PAGE, PERFORMANCES_COLUMNS)
        return [tuple(row[column] for column in columns) for row in rows]


class TestPartsPage(OtherPagesTestCase):
    """編制與分譜：一個聲部一列，總譜也列一列"""

    def test_each_voice_and_the_score_have_a_row_with_headcount_and_link(self):
        self.add_moon()
        self.google.sheets.set_cell(SHEET_PARTS, "I3", "可用新笛代替")
        self.catalog.open_with(lambda: None).error
        self.assertEqual(self.google.sheets.tabs()[4], SHEET_PARTS_PAGE)
        self.assertEqual(self.parts("曲名", "版本", "樂章", "聲部", "人數", "分譜", "備註"), [
            ("花好月圓", "", "", "總譜", "", "開啟總譜", ""),
            ("花好月圓", "", "", "曲笛", "2", "開啟分譜", "可用新笛代替"),
            ("花好月圓", "", "", "琵琶", "1", "開啟分譜", ""),
            ("花好月圓", "", "", "中阮", "2", "", ""),
            ("花好月圓", "", "", "二胡 I", "6-8", "開啟分譜", ""),
        ])
        self.assertEqual(self.google.sheets.link(SHEET_PARTS_PAGE, "G2"), "https://drive.google.com/file/d/f0/view")
        self.assertEqual(self.google.sheets.link(SHEET_PARTS_PAGE, "G5"), "")
        self.assertEqual([name for name, in self.parts("編號")][1:], ["t1", "t2", "t3", "t4"])

    def test_the_title_column_says_what_the_page_is_for(self):
        self.catalog.open_with(lambda: None)
        header = self.google.sheets.page(SHEET_PARTS_PAGE).header
        self.assertEqual((header[0].text, header[0].note), ("曲名", "平常在泠靈裡改編制，不必填這一頁；泠靈打不開時才在這裡改\n必填"))
        self.assertEqual({name.text: name.note for name in header}["聲部"], "必填，一個聲部一列，例如琵琶")

    def test_every_movement_lists_its_own_voices_and_score_in_order(self):
        self.catalog_with_movements()
        self.catalog.open_with(lambda: None).error
        self.assertEqual(self.parts("曲名", "版本", "樂章", "聲部", "分譜"), [
            ("山村組曲", "甲版", "1 晨霧", "總譜", "開啟總譜"), ("山村組曲", "甲版", "1 晨霧", "曲笛", ""),
            ("山村組曲", "甲版", "2 市集", "總譜", ""), ("山村組曲", "甲版", "2 市集", "琵琶", ""),
            ("山村組曲", "甲版", "2 市集", "二胡", ""),
            ("山村組曲", "乙版", "", "總譜", ""), ("山村組曲", "乙版", "", "揚琴", ""),
        ])

    def catalog_with_movements(self) -> None:
        """《山村組曲》：甲版兩個樂章各有編制，只有第一樂章登記了總譜；乙版整首一份；工作表的順序故意打亂"""
        add_row(self.google, SHEET_PIECES, id="p1", title="山村組曲")
        for edition, label in (("e1", "甲版"), ("e2", "乙版")):
            add_row(self.google, SHEET_EDITIONS, id=edition, piece_id="p1", edition_label=label)
        for number, name in (("2", "市集"), ("1", "晨霧")):
            add_row(self.google, SHEET_MOVEMENTS, id=f"m{number}", piece_id="p1", movement_number=number, name=name, sort_order=number)
        for edition, movement, order, voice in (
            ("e2", "", "1", "揚琴"), ("e1", "m2", "2", "二胡"), ("e1", "m2", "1", "琵琶"), ("e1", "m1", "1", "曲笛"),
        ):
            add_row(
                self.google, SHEET_PARTS, id=f"t-{voice}", edition_id=edition, movement_id=movement, sort_order=order,
                instrument_name=voice, headcount_min="1",
            )
        add_row(self.google, SHEET_PARTS, id="t-score", edition_id="e1", movement_id="m1", is_score="TRUE", drive_file_id="f0")


class TestPerformancesPage(OtherPagesTestCase):
    """演出：一首曲目演一次一列"""

    def setUp(self):
        super().setUp()
        add_row(self.google, SHEET_PIECES, id="p1", title="展覽會之畫")
        add_row(self.google, SHEET_PIECES, id="p2", title="春日序曲")
        for edition, label in (("e1", "甲出版社版"), ("e2", "乙出版社版")):
            add_row(self.google, SHEET_EDITIONS, id=edition, piece_id="p1", edition_label=label)

    def perform(self, performance_id: str, piece_id: str, date: str, order: str, status: str = "performed", **values) -> None:
        """登記一首曲目演一次"""
        add_row(
            self.google, SHEET_PERFORMANCES, id=performance_id, piece_id=piece_id, performance_date=date,
            program_order=order, status=status, **values,
        )

    def test_every_column_of_a_performance(self):
        self.perform(
            "s1", "p1", "2026-12-11", "2", edition_id="e2", venue="藝文中心", conductor="周指揮", ensemble="聯合樂團", notes="安可",
        )
        self.catalog.open_with(lambda: None).error
        self.assertEqual(self.google.sheets.tabs()[1], SHEET_PERFORMANCES_PAGE)
        self.assertEqual(self.performances(*PERFORMANCES_COLUMNS), [
            ("2026-12-11", "s1", "", "展覽會之畫", "乙出版社版", "", "藝文中心", "周指揮", "", "聯合樂團", "已演出", "2", "", "安可"),
        ])

    def test_rows_go_by_date_and_programme_order_and_those_without_a_date_last(self):
        self.perform("s1", "p1", "", "1", "planned")
        self.perform("s2", "p1", "2026-12-11", "10")
        self.perform("s3", "p2", "2026-12-11", "2")
        self.perform("s4", "p2", "2026-06-06", "1")
        self.catalog.open_with(lambda: None).error
        self.assertEqual([row for row, in self.performances("編號")], ["s4", "s3", "s2", "s1"])

    def test_the_status_is_written_in_the_language_of_the_catalog(self):
        for number, status in enumerate(["planned", "rehearsing", "performed", "cancelled", "改期", ""], start=1):
            self.perform(f"s{number}", "p1", "2026-12-11", str(number), status)
        self.catalog.open_with(lambda: None).error
        self.assertEqual([row for row, in self.performances("狀態")], ["已規劃", "排練中", "已演出", "已取消", "改期", ""])
        self.assertEqual(self.google.sheets.choices(SHEET_PERFORMANCES_PAGE, "狀態"), ["已規劃", "排練中", "已演出", "已取消"])
        self.catalog.set_header_locale("en")
        rows, status = self.google.sheets.rows(SHEET_PERFORMANCES_PAGE), PERFORMANCES_COLUMNS.index("狀態")
        self.assertEqual([row[status] if len(row) > status else "" for row in rows],
                         ["Status", "Planned", "Rehearsing", "Performed", "Cancelled", "改期", ""])
        self.assertEqual(self.google.sheets.choices(SHEET_PERFORMANCES_PAGE, "Status"),
                         ["Planned", "Rehearsing", "Performed", "Cancelled"])

    def test_a_new_performance_goes_last_even_when_its_piece_was_played_before(self):
        self.perform("s1", "p1", "2026-06-06", "1")
        self.perform("s2", "p2", "2026-06-06", "2")
        self.catalog.open_with(lambda: None).error
        self.catalog.add_rows(self.catalog.new_rows(SHEET_PERFORMANCES, [
            {"piece_id": "p1", "performance_date": "2026-12-11", "status": "planned"},
        ]))
        self.assertEqual(self.performances("日期", "曲名", "狀態"), [
            ("2026-06-06", "展覽會之畫", "已演出"), ("2026-06-06", "春日序曲", "已演出"), ("2026-12-11", "展覽會之畫", "已規劃"),
        ])


class TestPieceMenu(OtherPagesTestCase):
    """曲名的選單：每首曲目的顯示文字，同名的分得出來"""

    def menu(self) -> list:
        """選單工作表的每一列（曲目編號，顯示文字）"""
        return [tuple(row) for row in self.google.sheets.rows(SHEET_MENU)[1:]]

    def namesakes(self) -> None:
        """《花好月圓》四首：編曲者不同、編曲者相同而作曲家不同、只有區別"""
        add_row(self.google, SHEET_COMPOSERS, id="c2", name="林假名")
        for piece_id, values in {
            "p1": {"composer_id": "c1", "arranger": "彭修文"}, "p2": {"composer_id": "c2", "arranger": "彭修文"},
            "p3": {"composer_id": "c1"}, "p4": {"distinction": "簡易版"},
        }.items():
            add_row(self.google, SHEET_PIECES, id=piece_id, title="花好月圓", **values)
        add_row(self.google, SHEET_PIECES, id="p5", title="將軍令", arranger="彭修文")

    def test_the_hidden_menu_lists_what_each_piece_is_called_and_namesakes_differ(self):
        self.namesakes()
        self.catalog.open_with(lambda: None).error
        self.assertTrue(self.google.sheets.is_hidden(SHEET_MENU))
        self.assertEqual(self.menu(), [
            ("p1", "花好月圓（黃貽鈞，彭修文 編曲）"), ("p2", "花好月圓（林假名，彭修文 編曲）"),
            ("p3", "花好月圓（黃貽鈞）"), ("p4", "花好月圓（簡易版）"), ("p5", "將軍令"),
        ])
        for title in (SHEET_PARTS_PAGE, SHEET_PERFORMANCES_PAGE):
            self.assertEqual(self.google.sheets.menu(title, "曲名"), (SHEET_MENU, "B"))

    def test_the_menu_comes_back_after_its_sheet_was_deleted(self):
        self.add_moon()
        self.catalog.open_with(lambda: None).error
        self.google.sheets.delete_tab(SHEET_MENU)
        self.assertIsNone(self.google.sheets.menu(SHEET_PARTS_PAGE, "曲名"))
        self.catalog.update_piece("p1", {"title": "花好月圓夜"})
        self.assertNotIn(SHEET_MENU, self.google.sheets.tabs())
        self.catalog.open_with(lambda: None).error
        self.assertEqual(self.menu(), [("p1", "花好月圓夜")])
        for title in (SHEET_PARTS_PAGE, SHEET_PERFORMANCES_PAGE):
            self.assertEqual(self.google.sheets.menu(title, "曲名"), (SHEET_MENU, "B"))

    def test_the_page_writes_the_title_the_way_the_menu_does(self):
        self.namesakes()
        add_row(self.google, SHEET_EDITIONS, id="e1", piece_id="p2")
        add_row(self.google, SHEET_PARTS, id="t1", edition_id="e1", instrument_name="二胡")
        self.catalog.open_with(lambda: None).error
        self.assertEqual(self.parts("曲名", "聲部")[1], ("花好月圓（林假名，彭修文 編曲）", "二胡"))

    def test_a_piece_that_becomes_a_namesake_changes_the_menu_and_the_rows_in_the_same_request(self):
        self.add_moon()
        self.catalog.open_with(lambda: None).error
        self.assertEqual(self.menu(), [("p1", "花好月圓")])
        writes = len(self.google.sheets.writes)
        self.catalog.add_rows(self.catalog.new_rows(SHEET_PIECES, [{"title": "花好月圓", "distinction": "簡易版"}]))
        self.assertEqual(len(self.google.sheets.writes), writes + 1)
        self.assertEqual([text for _, text in self.menu()], ["花好月圓（彭修文 編曲）", "花好月圓（簡易版）"])
        self.assertEqual({title for title, in self.parts("曲名")}, {"花好月圓（彭修文 編曲）"})
        self.catalog.delete_piece("p1")
        self.assertEqual([text for _, text in self.menu()], ["花好月圓"])


class TestUpdatedWithEveryWrite(OtherPagesTestCase):
    """泠靈每次寫入譜庫時，在同一個請求裡更新兩頁有變的格子與列"""

    def setUp(self):
        super().setUp()
        self.root = self.google.drive.add_folder("譜庫")
        self.catalog.scores_folder(self.root)
        self.add_moon()
        self.catalog.open_with(lambda: None).error

    def written(self, title: str, write) -> list:
        """執行 write，回傳它寫進一頁的範圍；一定在一次寫入裡"""
        before = len(self.google.sheets.writes)
        write()
        sent = self.google.sheets.writes[before:]
        self.assertEqual(len(sent), 1)
        return [cell for cell, _ in sent[0] if cell.startswith(f"'{title}'")]

    def sync(self, change) -> None:
        """在連到這個版本的專案裡做 change（專案、群組），存檔時寫回譜庫"""
        project = Project()
        group = project.add_group("花好月圓", "總譜")
        project.link_group(group, self.catalog.read_place("e1", "", OrchestraType.CHINESE))
        change(project, group)
        self.assertTrue(self.catalog.sync_instrumentation(
            place_writes(project), OrchestraType.CHINESE, "me@example.com", WriteSource.SAVE, {},
        ).written)

    def test_only_the_cell_of_a_changed_headcount_is_sent(self):
        sent = self.written(
            SHEET_PARTS_PAGE, lambda: self.sync(lambda project, group: project.set_headcount(group, 0, Headcount(3))),
        )
        self.assertEqual((sent, self.parts("聲部", "人數")[1]), ([f"'{SHEET_PARTS_PAGE}'!F3"], ("曲笛", "3")))

    def test_a_voice_added_to_the_instrumentation_goes_after_the_one_before_it(self):
        add_row(self.google, SHEET_PIECES, id="p2", title="將軍令")
        add_row(self.google, SHEET_EDITIONS, id="e2", piece_id="p2")
        add_row(self.google, SHEET_PARTS, id="u1", edition_id="e2", instrument_name="笛")
        self.catalog.open_with(lambda: None).error

        def add_between(project, group) -> None:
            """把笙加在曲笛與琵琶之間"""
            project.add_instrument(group, "笙")
            project.move_instruments(group, [4], 1)
        self.sync(add_between)
        self.assertEqual([voice for voice, in self.parts("聲部")],
                         ["總譜", "曲笛", "笙", "琵琶", "中阮", "二胡 I", "總譜", "笛"])

    def test_registering_and_removing_a_file(self):
        file = DriveFile("f9", "中阮.pdf")
        sent = self.written(
            SHEET_PARTS_PAGE, lambda: self.catalog.register_files(PendingRegistration("e1", "", {"中阮": file}, None)),
        )
        self.assertEqual(sent, [f"'{SHEET_PARTS_PAGE}'!G5"])
        self.assertEqual(self.google.sheets.link(SHEET_PARTS_PAGE, "G5"), "https://drive.google.com/file/d/f9/view")
        self.catalog.update_record(SHEET_PARTS, "t3", {"drive_file_id": ""})
        self.assertEqual((self.parts("分譜")[3], self.google.sheets.link(SHEET_PARTS_PAGE, "G5")), (("",), ""))

    def test_the_score_keeps_its_row_when_it_is_registered_and_deleted(self):
        self.catalog.delete_record(SHEET_PARTS, "s1")
        self.assertEqual(self.parts("聲部", "分譜")[0], ("總譜", ""))
        score = self.google.sheets.rows(SHEET_PARTS_PAGE)[1]
        self.catalog.register_files(PendingRegistration("e1", "", {}, DriveFile("f8", "總譜.pdf")))
        self.assertEqual(self.google.sheets.rows(SHEET_PARTS_PAGE)[1][:5], score[:5])
        self.assertEqual(self.google.sheets.link(SHEET_PARTS_PAGE, "G2"), "https://drive.google.com/file/d/f8/view")

    def test_depositing_a_part(self):
        file = DriveFile("f9", "中阮.pdf")
        record = DepositRecord("e1", "", "g1", "花好月圓", "中阮", "總譜", "中阮.pdf", file, DepositAction.NEW)
        deposit_id = self.catalog.begin_deposit([record], "me@example.com")
        self.catalog.record_deposits(deposit_id, [record], "me@example.com")
        self.assertEqual(self.google.sheets.link(SHEET_PARTS_PAGE, "G5"), "https://drive.google.com/file/d/f9/view")

    def test_changing_and_deleting_a_performance(self):
        sent = self.written(
            SHEET_PERFORMANCES_PAGE, lambda: self.catalog.update_record(SHEET_PERFORMANCES, "s1", {"status": "cancelled"}),
        )
        self.assertEqual((sent, self.performances("狀態")), ([f"'{SHEET_PERFORMANCES_PAGE}'!K2"], [("已取消",)]))
        self.catalog.delete_record(SHEET_PERFORMANCES, "s1")
        self.assertEqual(self.performances("日期"), [])

    def test_deleting_a_piece_removes_its_rows_from_both_pages(self):
        self.catalog.delete_piece("p1")
        self.assertEqual((self.parts("聲部"), self.performances("日期")), ([], []))
        self.assertEqual({row[1] for row in self.google.sheets.rows(SHEET_PAGE_RECORD)[1:]}, {LAYOUTS_PAGE})

    def test_what_a_person_typed_stays_until_it_is_taken_in(self):
        self.google.sheets.set_cell(SHEET_PARTS_PAGE, "F3", "六人")
        self.google.sheets.set_cell(SHEET_PERFORMANCES_PAGE, "A2", "去年底")
        self.catalog.update_piece("p1", {"title": "花好月圓夜"})
        self.assertEqual(self.parts("曲名", "人數")[1], ("花好月圓夜", "六人"))
        self.assertEqual(self.performances("日期", "曲名"), [("去年底", "花好月圓夜")])

    def test_after_sorting_the_right_rows_are_still_the_ones_updated(self):
        self.google.sheets.sort_rows(SHEET_PARTS_PAGE, 4)
        order = self.parts("聲部")
        self.sync(lambda project, group: project.set_headcount(group, 0, Headcount(3)))
        self.assertEqual(self.parts("聲部"), order)
        self.assertEqual(dict(self.parts("聲部", "人數"))["曲笛"], "3")

    def test_requests_do_not_grow_with_the_pieces_and_only_changed_rows_are_sent(self):
        counts = []
        for size in (0, 200):
            for n in range(size):
                add_row(self.google, SHEET_PIECES, id=f"x{n}", title=f"曲{n}")
                add_row(self.google, SHEET_EDITIONS, id=f"y{n}", piece_id=f"x{n}")
                add_row(self.google, SHEET_PARTS, id=f"z{n}", edition_id=f"y{n}", instrument_name="二胡")
                add_row(self.google, SHEET_PERFORMANCES, id=f"w{n}", piece_id=f"x{n}", performance_date="2026-01-01")
            before = self.google.sheets_requests
            self.catalog.open_with(lambda: None).error
            opened = self.google.sheets_requests - before
            before = self.google.sheets_requests
            sent = self.written(
                SHEET_PARTS_PAGE, lambda: self.catalog.update_record(SHEET_PARTS, "t1", {"notes": f"第 {size} 次"}),
            )
            self.assertEqual(sent, [f"'{SHEET_PARTS_PAGE}'!H3"])
            counts.append((opened, self.google.sheets_requests - before))
        # 列出工作表名稱、讀取、寫入各一次；沒有要改的時不寫
        self.assertEqual(counts, [(2, 3), (3, 3)])


class TestLayout(OtherPagesTestCase):
    """打開譜庫目錄只看得到給人用的頁，程式用的工作表隱藏並設編輯警告"""

    def setUp(self):
        super().setUp()
        self.add_moon()

    def everything(self) -> list:
        """每張工作表的名稱、內容與看不看得到，依先後"""
        sheets = self.google.sheets
        return [(title, sheets.rows(title), sheets.is_hidden(title), sheets.is_warned(title)) for title in sheets.tabs()]

    def assert_laid_out(self) -> None:
        """看得到的依序是那五頁，其餘的都隱藏並設編輯警告"""
        sheets = self.google.sheets
        self.assertEqual(sheets.visible_tabs(), VISIBLE)
        internal = [title for title in sheets.tabs() if title not in VISIBLE]
        self.assertEqual(sorted(internal), sorted(set(SHEET_HEADERS) - set(VISIBLE)))
        self.assertEqual([title for title in internal if not sheets.is_warned(title)], [])
        self.assertEqual([title for title in VISIBLE if sheets.is_warned(title)], [])

    def test_opening_an_existing_catalog_shows_only_the_sheets_for_people(self):
        before = {title: self.google.sheets.rows(title) for title in self.google.sheets.tabs()}
        self.assertIsNone(self.catalog.open_with(lambda: None).error)
        self.assert_laid_out()
        self.assertEqual({title: self.google.sheets.rows(title) for title in before}, before)
        self.assertEqual(len(self.google.sheets.writes), 2)

    def test_no_column_name_is_cut_inside_a_word_in_either_language(self):
        self.catalog.open_with(lambda: None)
        # 在真的試算表上量的：粗體的英文字母約 7.2 像素、中文字約 14 像素，兩側留白與欄名旁的箭頭共約 40 像素
        needed = lambda word: 40 + sum(14 if ord(letter) > 0x2E80 else 7.2 for letter in word)
        for title in VISIBLE[:3]:
            for column in self.google.sheets.page(title).page.columns:
                if column.key == "id":
                    continue
                for word in " ".join(column.names).split():
                    with self.subTest(page=title, word=word):
                        self.assertLessEqual(needed(word), column.width)

    def test_opening_again_writes_nothing(self):
        self.catalog.open_with(lambda: None).error
        writes = len(self.google.sheets.writes)
        self.assertIsNone(self.catalog.open_with(lambda: None).error)
        self.assertEqual(len(self.google.sheets.writes), writes)

    def with_only_the_overview(self) -> None:
        """只補過曲目總覽的譜庫目錄：沒有另外兩頁與選單，程式用的工作表還看得到"""
        self.catalog.open_with(lambda: None).error
        sheets = self.google.sheets
        for title in (SHEET_PARTS_PAGE, SHEET_PERFORMANCES_PAGE, SHEET_MENU):
            sheets.delete_tab(title)
        records = sheets.rows(SHEET_PAGE_RECORD)
        for title in [title for title in sheets.tabs() if title in SHEET_HEADERS]:
            rows = records[:1] + [row for row in records if row[1] == SHEET_OVERVIEW] if title == SHEET_PAGE_RECORD else sheets.rows(title)
            sheets.delete_tab(title)
            sheets.create_tab(title, rows)

    def test_a_catalog_that_only_has_the_overview_gets_only_what_is_missing(self):
        self.with_only_the_overview()
        self.google.sheets.set_cell(SHEET_OVERVIEW, self.google.sheets.cell_of(SHEET_OVERVIEW, "難度", 2), "五")
        before = {title: self.google.sheets.rows(title) for title in self.google.sheets.tabs() if title != SHEET_PAGE_RECORD}
        writes = len(self.google.sheets.writes)
        self.assertIsNone(self.catalog.open_with(lambda: None).error)
        self.assert_laid_out()
        # 人在曲目總覽上改的難度收進曲目工作表，其餘不變
        before[SHEET_PIECES][1][9] = "五"
        self.assertEqual({title: self.google.sheets.rows(title) for title in before}, before)
        self.assertEqual(len(self.parts("聲部")), 5)
        self.assertEqual(len(self.google.sheets.writes), writes + 1)
        self.catalog.open_with(lambda: None).error
        self.assertEqual(len(self.google.sheets.writes), writes + 1)

    def test_a_failure_half_way_leaves_everything_as_it_was(self):
        self.with_only_the_overview()
        before = self.everything()
        self.google.sheets.fail_write(1, CatalogErrorKind.OFFLINE)
        self.assertIs(self.catalog.open_with(lambda: None).error.kind, CatalogErrorKind.OFFLINE)
        self.assertEqual(self.everything(), before)
        self.assertIsNone(self.catalog.open_with(lambda: None).error)
        self.assert_laid_out()

    def test_the_sheets_people_fill_in_are_created_when_an_old_catalog_lacks_them(self):
        for sheet in (SHEET_CLUB_SETTINGS, SHEET_SECTIONS):
            self.google.sheets.delete_tab(sheet)
        self.catalog.open_with(lambda: None).error
        self.assert_laid_out()
        self.assertEqual(self.google.sheets.rows(SHEET_CLUB_SETTINGS), [["鍵", "值"]])
        self.assertEqual(self.google.sheets.rows(SHEET_SECTIONS), [["編號", "樂團類型", "樂器", "聲部組"]])

    def test_a_sheet_an_older_version_added_and_one_a_person_unhid_are_hidden_again(self):
        self.google.sheets.delete_tab(SHEET_DEPOSIT_LOG)
        self.catalog.open_with(lambda: None).error
        self.google.sheets.create_tab(SHEET_DEPOSIT_LOG, [SHEET_HEADERS[SHEET_DEPOSIT_LOG]])
        self.google.sheets.show_tab(SHEET_PIECES)
        self.catalog.open_with(lambda: None).error
        self.assert_laid_out()

    def test_a_log_created_by_a_later_write_is_hidden_from_the_start(self):
        self.google.sheets.delete_tab(SHEET_PUBLISH_LOG)
        self.catalog.open_with(lambda: None).error
        self.catalog.begin_publish([PublishRecord(PublishAction.START, group="花好月圓")], "officer_amy")
        self.assert_laid_out()

    def test_sheets_in_another_order_are_put_back_and_a_sheet_of_their_own_is_left_alone(self):
        self.google.sheets.create_tab("選曲草稿", [["想演的"]])
        self.catalog.open_with(lambda: None).error
        self.google.sheets.move_tab(SHEET_PERFORMANCES_PAGE, 0)
        self.google.sheets.move_tab(SHEET_SECTIONS, 0)
        self.catalog.open_with(lambda: None).error
        self.assertEqual(self.google.sheets.visible_tabs()[:7], VISIBLE)
        self.assertEqual(self.google.sheets.visible_tabs()[7:], ["選曲草稿"])
        self.assertFalse(self.google.sheets.is_warned("選曲草稿"))

    def test_a_column_named_the_old_way_gets_its_new_name_and_what_was_typed_there_is_taken_in(self):
        self.catalog.open_with(lambda: None)
        self.google.sheets.set_cell(
            SHEET_PERFORMANCES_PAGE, self.google.sheets.cell_of(SHEET_PERFORMANCES_PAGE, "演出團體", 2), "聯合樂團",
        )
        self.google.sheets.set_cell(
            SHEET_PERFORMANCES_PAGE, self.google.sheets.cell_of(SHEET_PERFORMANCES_PAGE, "演出團體", 1), "團體",
        )
        self.assertIsNone(self.catalog.open_with(lambda: None).error)
        self.assertEqual(self.google.sheets.rows(SHEET_PERFORMANCES_PAGE)[0], PERFORMANCES_COLUMNS)
        self.assertEqual(records(self.google, SHEET_PERFORMANCES)[0]["ensemble"], "聯合樂團")

    def test_a_renamed_page_gets_its_name_back_and_nothing_typed_on_it_is_lost(self):
        self.catalog.open_with(lambda: None)
        self.google.sheets.set_cell(
            SHEET_PERFORMANCES_PAGE, self.google.sheets.cell_of(SHEET_PERFORMANCES_PAGE, "場地", 2), "藝文中心",
        )
        self.google.sheets.rename_tab(SHEET_PERFORMANCES_PAGE, "演出紀錄（115）")
        self.google.sheets.move_tab("演出紀錄（115）", 4)
        self.assertIsNone(self.catalog.open_with(lambda: None).error)
        self.assertEqual(self.google.sheets.visible_tabs(), VISIBLE)
        self.assertNotIn("演出紀錄（115）", self.google.sheets.tabs())
        self.assertEqual(records(self.google, SHEET_PERFORMANCES)[0]["venue"], "藝文中心")
        writes = len(self.google.sheets.writes)
        self.catalog.open_with(lambda: None)
        self.assertEqual(len(self.google.sheets.writes), writes)

    def test_another_write_gives_a_renamed_page_its_name_back_too(self):
        self.catalog.open_with(lambda: None)
        self.google.sheets.rename_tab(SHEET_OVERVIEW, "總表")
        self.catalog.update_piece("p1", {"notes": "適合迎新"})
        self.assertIn("適合迎新", self.google.sheets.rows(SHEET_OVERVIEW)[1])

    def test_an_older_version_still_reads_and_writes_the_hidden_sheets(self):
        self.catalog.open_with(lambda: None).error
        # 舊版泠靈只認得程式用的工作表，以名稱與位置讀寫
        self.assertEqual(self.google.sheets.read_ranges([f"'{SHEET_PARTS}'!A:ZZ"])[0][2][3], "曲笛")
        self.google.sheets.write_cells(SheetWrite([(f"'{SHEET_PARTS}'!J3", [["3"]])]))
        self.google.sheets.write_cells(SheetWrite([], [(SHEET_PERFORMANCES, [["s2", "p1", "", "2027-06-05", "", "", "", "planned"]])]))
        self.assertIsNone(self.catalog.open_with(lambda: None).error)
        self.assertEqual(self.parts("聲部", "人數")[1], ("曲笛", "3"))
        self.assertEqual(self.performances("日期", "狀態"), [("2026-12-11", "已演出"), ("2027-06-05", "已規劃")])


if __name__ == '__main__':
    unittest.main()
