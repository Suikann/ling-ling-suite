# -*- coding: utf-8 -*-
"""
「樂器」那一頁：列出譜庫用到的與改過的，在試算表上改的收得進來；聲部名稱寫英文時，試算表與 Drive 上的檔名都跟著換
"""
import os
import sys
import unittest
from dataclasses import replace

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from core.catalog_constants import (
    CLUB_SETTING_VOICE_LANGUAGE, SHEET_CLUB_SETTINGS, SHEET_EDITIONS, SHEET_INSTRUMENTS, SHEET_INSTRUMENTS_PAGE, SHEET_PARTS,
    SHEET_PARTS_PAGE, SHEET_PIECES, SHEET_SECTIONS,
)
from core.catalog_import import PieceImport, VoiceImport
from core.constants import LOCALE_EN, LOCALE_ZH_TW, OrchestraType
from core.instrument_book import InstrumentBook
from core.instrument_edits import InstrumentField
from core.locale import written
from tests.catalog_core_case import GoogleCoreTestCase, read_as_one
from tests.synthetic_pdfs import numbered_pdf

COLUMNS = ["樂器", "編號", "英文", "譜上也會寫成", "國樂團聲部組", "西樂團聲部組"]

BOOK = InstrumentBook()
ERHU, SUONA = BOOK.instrument_of("二胡"), BOOK.instrument_of("高音嗩吶")


class PageTestCase(GoogleCoreTestCase):
    """接上 Google 的譜庫，多放進一首"""

    def setUp(self):
        super().setUp()
        self.core = self.started()
        self.piece = self.core.import_piece(PieceImport("夜深沉", "", "", tuple(
            VoiceImport(voice, "") for voice in ("梆笛", "高音嗩吶 I", "二胡 I", "二胡 II", "大提琴", "口白")
        )))
        self.jobs.advance(60)

    def page(self) -> dict:
        """「樂器」那一頁：樂器 → 其他的欄（編號不列）"""
        header, *rows = self.sheets.rows(SHEET_INSTRUMENTS_PAGE)
        self.assertEqual(header, COLUMNS)
        rows = [row + [""] * (len(COLUMNS) - len(row)) for row in rows]
        return {row[0]: (row[2], row[3], row[4], row[5]) for row in rows}

    def number(self, name: str) -> int:
        """一種樂器在頁上第幾列"""
        return next(number for number, row in enumerate(self.sheets.rows(SHEET_INSTRUMENTS_PAGE), start=1) if row[0] == name)

    def type(self, name: str, column: str, value: str) -> None:
        """人在頁上改一格，泠靈再看一次"""
        self.sheets.set_cell(SHEET_INSTRUMENTS_PAGE, self.sheets.cell_of(SHEET_INSTRUMENTS_PAGE, column, self.number(name)), value)
        self.look()

    def look(self) -> None:
        """試算表改過了，泠靈看一次、送完"""
        self.sheets.touch()
        self.core.look()
        self.jobs.advance(60)

    def names(self, core=None) -> list:
        """「夜深沉」的聲部名稱"""
        return [voice.name for voice in (core or self.core).view.piece(self.piece).voices]

    def unread(self) -> list:
        """這一頁看不懂的：哪種樂器、打的字"""
        return [
            (cell.title, cell.typed) for cell in self.core.elsewhere.unread if cell.source.spot.page == SHEET_INSTRUMENTS_PAGE
        ]


class TestTakenIn(PageTestCase):
    """在試算表上改"""

    def test_what_the_library_uses_is_listed_with_what_is_built_in(self):
        page = self.page()
        self.assertEqual(page["梆笛"], ("Bangdi", "b.di", "吹管", ""))
        self.assertEqual(page["大提琴"], ("Cello", "Violoncello", "低音", "弦樂"))
        self.assertEqual(page["口白"], ("", "", "", ""))
        self.assertEqual(self.kept_on_google(SHEET_INSTRUMENTS), {})

    def test_every_column_is_taken_in(self):
        for name, column, value, expected in (
            ("二胡", "英文", "Er-hu", ("Er-hu", "", "拉弦", "弦樂")), ("二胡", "譜上也會寫成", "南胡, 奚琴", ("Er-hu", "南胡、奚琴", "拉弦", "弦樂")),
            ("二胡", "國樂團聲部組", "低音", ("Er-hu", "南胡、奚琴", "低音", "弦樂")),
            ("二胡", "西樂團聲部組", "Woodwinds", ("Er-hu", "南胡、奚琴", "低音", "木管")),
            ("口白", "國樂團聲部組", "其他", ("", "", "其他", "")),
        ):
            with self.subTest(name=name, column=column):
                self.type(name, column, value)
                self.assertEqual(self.page()[name], expected)
                self.assert_same_as_google(self.core)
        self.assertEqual([voice.section for voice in self.core.view.piece(self.piece).voices][2:], ["低音", "低音", "低音", "其他"])
        self.assertEqual(self.unread(), [])

    def test_a_new_full_name_changes_every_piece(self):
        self.type("高音嗩吶", "樂器", "大嗩吶")
        self.assertEqual(self.names()[1], "大嗩吶 I")
        self.assertIn("大嗩吶 I", [cell for row in self.sheets.rows(SHEET_PARTS_PAGE) for cell in row])
        self.assertTrue(self.page()["大嗩吶"][1].endswith("高音嗩吶"))
        self.assertNotIn("高音嗩吶", self.page())
        self.assertEqual(self.names(self.started("別台")), self.names())

    def test_a_whole_row_changed_at_once(self):
        """全名、譜上的寫法與聲部組一次改完才看到：都是同一種樂器的，不會改到別種"""
        number = self.number("二胡")
        for column, value in (("樂器", "南胡"), ("譜上也會寫成", "奚琴"), ("國樂團聲部組", "低音"), ("英文", "Nanhu")):
            self.sheets.set_cell(SHEET_INSTRUMENTS_PAGE, self.sheets.cell_of(SHEET_INSTRUMENTS_PAGE, column, number), value)
        self.look()
        self.assertEqual(self.page()["南胡"], ("Nanhu", "奚琴、二胡", "低音", "弦樂"))
        self.assertEqual((len(self.kept_on_google(SHEET_INSTRUMENTS)), self.unread(), self.names()[2]), (1, [], "南胡 I"))
        self.assertEqual([voice.section for voice in self.core.view.piece(self.piece).voices][2:4], ["低音", "低音"])

    def test_what_cannot_be_used_stays_and_is_listed(self):
        before = self.page()
        for name, column, value in (
            ("二胡", "樂器", "大提琴"), ("二胡", "樂器", ""), ("二胡", "譜上也會寫成", "b.di"), ("二胡", "國樂團聲部組", "弦樂器"),
        ):
            with self.subTest(column=column, value=value):
                cell = self.sheets.cell_of(SHEET_INSTRUMENTS_PAGE, column, self.number("二胡"))
                self.type("二胡", column, value)
                self.assertEqual(self.unread(), [("二胡", value)])
                self.assertTrue(self.sheets.is_marked(SHEET_INSTRUMENTS_PAGE, cell))
                self.assertEqual(self.names()[2], "二胡 I")
                self.sheets.set_cell(SHEET_INSTRUMENTS_PAGE, cell, dict(zip(COLUMNS, ("二胡", "", *before["二胡"])))[column])
                self.look()
                self.assertEqual(self.unread(), [])

    def test_an_instrument_added_on_the_page(self):
        self.sheets.type_cells(SHEET_INSTRUMENTS_PAGE, 樂器="鋸琴", 英文="Musical Saw", 譜上也會寫成="saw、b.di", 國樂團聲部組="拉弦")
        self.look()
        self.assertEqual(self.page()["鋸琴"], ("Musical Saw", "saw、b.di", "拉弦", ""))
        self.assertEqual(self.unread(), [("鋸琴", "saw、b.di")])
        self.core.add_voice(self.piece, "", "Musical Saw 1")
        self.assertIn("鋸琴 I", self.names())

    def test_one_added_by_another_way_of_writing_it(self):
        """加一列「低嗩」「Tuba」：就是內建的那一種，不是縮寫當全名；已經有的留在頁上"""
        for typed, name, english in (("低嗩", "低音嗩吶", "Bass Suona"), ("Tuba", "低音號", "Tuba")):
            with self.subTest(typed=typed):
                self.sheets.type_cells(SHEET_INSTRUMENTS_PAGE, 樂器=typed)
                self.look()
                self.assertEqual((self.page()[name][0], typed in self.page()), (english, False))
        self.sheets.type_cells(SHEET_INSTRUMENTS_PAGE, 樂器="erhu")
        self.look()
        self.assertEqual(self.unread(), [("erhu", "erhu")])

    def test_a_row_that_is_gone(self):
        """還有曲目用到的放回去；沒有用到的由人選，移除的復原得回來"""
        self.sheets.type_cells(SHEET_INSTRUMENTS_PAGE, 樂器="鋸琴")
        self.look()
        self.sheets.remove_row(SHEET_INSTRUMENTS_PAGE, self.number("二胡"))
        self.look()
        self.assertIn("二胡", self.page())
        self.assertEqual(self.core.elsewhere.to_choose, ())
        self.sheets.remove_row(SHEET_INSTRUMENTS_PAGE, self.number("鋸琴"))
        self.look()
        item, = self.core.elsewhere.to_choose
        self.core.choose(item, len(item.options) - 1)
        self.jobs.advance(60)
        self.assertEqual((self.kept_on_google(SHEET_INSTRUMENTS), "鋸琴" in self.page()), ({}, False))
        self.core.undo()
        self.jobs.advance(60)
        self.assertIn("鋸琴", self.page())

    def test_typing_on_one_whose_last_piece_is_being_deleted_is_told(self):
        """頁上打了不能用的，用到它的那一首接著在泠靈刪掉：說那一筆已經沒有了，譜庫照樣讀得到"""
        self.type("口白", "譜上也會寫成", "b.di")
        self.core.remove_piece(self.piece)
        self.jobs.advance(60)
        self.assertNotIn("口白", self.page())
        self.assertIn(("口白", "b.di", None), [(cell.title, cell.typed, cell.source) for cell in self.core.elsewhere.unread])
        self.assert_same_as_google(self.core)

    def test_percussion_split_among_desks_typed_on_the_page(self):
        """在「編制與分譜」打 1-1 這種寫法：同一首裡的 1-2 照原樣，既有的列與新加的列都是；只有 1-2 時是兩部"""
        def type_voice(row_name: str, value: str) -> None:
            """改既有的一列"""
            header, *rows = self.sheets.rows(SHEET_PARTS_PAGE)
            number = next(
                number for number, row in enumerate(rows, start=2)
                if (row[header.index("曲名")], row[header.index("聲部")]) == ("夜深沉", row_name)
            )
            self.sheets.set_cell(SHEET_PARTS_PAGE, self.sheets.cell_of(SHEET_PARTS_PAGE, "聲部", number), value)
        type_voice("二胡 I", "擊樂 1-2")
        self.look()
        self.assertEqual(self.names()[2], "擊樂 I、II")
        type_voice("擊樂 I、II", "擊樂 1-2")
        type_voice("二胡 II", "擊樂 2-1")
        for name in ("擊樂 1-1", "擊樂 1-3", "新笛 1-2"):
            self.sheets.type_cells(SHEET_PARTS_PAGE, 曲名="夜深沉", 聲部=name)
        self.look()
        self.assertEqual(self.names()[2:4] + self.names()[6:], ["擊樂 1-2", "擊樂 2-1", "擊樂 1-1", "擊樂 1-3", "新笛 I、II"])
        self.assertEqual([item for item in self.core.elsewhere.unread if item.source.spot.page == SHEET_PARTS_PAGE], [])
        self.look()
        self.assert_same_as_google(self.core)

    def test_the_old_table_moves_to_the_page_and_is_hidden(self):
        old = [("chinese", "二胡", "低音"), ("chinese", "口白", "其他"), ("western", "Kazoo", "木管"), ("chinese", "竹笛兼口笛", "吹管")]
        had = len(self.rows_of(SHEET_SECTIONS))
        for number, row in enumerate(old, start=1):
            self.sheets.type_row(SHEET_SECTIONS, [f"s{number}", *row])
        self.look()
        self.core = self.started("另一台")
        self.core.set_headcount(self.core.view.piece(self.piece).voices[0].part_id, self.core.view.piece(self.piece).voices[0].headcount)
        page = self.page()
        self.assertEqual([page["二胡"][2], page["口白"][2], page["Kazoo"][3], page["竹笛兼口笛"][2]], ["低音", "其他", "木管", "吹管"])
        self.assertNotIn(SHEET_SECTIONS, self.sheets.visible_tabs())
        self.assertEqual(len(self.rows_of(SHEET_SECTIONS)), had + len(old))


class TestTwoComputers(PageTestCase):
    """兩台電腦各改各的，之後才連上"""

    def setUp(self):
        super().setUp()
        self.other = self.started("別台")

    def both_look(self) -> None:
        """兩台輪流看到都一樣"""
        for _time in range(3):
            for core in (self.core, self.other):
                core.look()
                self.jobs.advance(60)

    def test_different_columns_come_together(self):
        """改同一種樂器的不同欄，不必選"""
        self.core.set_instrument(ERHU, InstrumentField.NAME, "南胡")
        self.other.set_instrument(ERHU, InstrumentField.ALIASES, "奚琴")
        self.other.set_instrument_section(ERHU, OrchestraType.CHINESE, "低音")
        self.both_look()
        for core in (self.core, self.other):
            self.assertEqual(core.elsewhere.to_choose, ())
            entry = core.view.book.entry(ERHU)
            self.assertEqual((entry.name, entry.aliases, entry.section(OrchestraType.CHINESE)), ("南胡", ("奚琴", "二胡"), "低音"))
        self.core.undo()  # 別台已經在同一列改了別的欄，改回去的只有自己的
        self.both_look()
        self.assertEqual([core.view.book.entry(ERHU).name for core in (self.core, self.other)], ["二胡", "二胡"])
        self.assertEqual(self.core.view.book.entry(ERHU).section(OrchestraType.CHINESE), "低音")

    def test_two_kinds_given_the_same_name(self):
        """由人選哪一種叫它；選好之前兩種分得開，選好之後兩台一樣"""
        gaohu = BOOK.instrument_of("高胡")
        self.other.add_voice(self.piece, "", "高胡")
        self.both_look()
        for left in ("高胡", "二胡"):
            with self.subTest(left=left):
                self.other.set_instrument(gaohu, InstrumentField.NAME, "胡琴")
                self.jobs.advance(60)
                self.core.set_instrument(ERHU, InstrumentField.NAME, "胡琴")
                self.jobs.advance(60)
                self.both_look()
                asked = next(core for core in (self.core, self.other) if core.elsewhere.to_choose)
                item, = asked.elsewhere.to_choose
                self.assertEqual(written(item.what), "哪一種樂器叫「胡琴」")
                self.assertEqual({written(option.value) for option in item.options}, {"二胡", "高胡"})
                self.assertEqual(len(set(self.names(asked))), 7)
                index = next(place for place, option in enumerate(item.options) if written(option.value) != left)
                asked.choose(item, index)
                self.both_look()
                for core in (self.core, self.other):
                    self.assertEqual(core.elsewhere.to_choose, ())
                    self.assertEqual({core.view.book.entry(each).name for each in (ERHU, gaohu)}, {"胡琴", left})
                self.assertEqual(self.names(self.core), self.names(self.other))
                for each, name in ((ERHU, "二胡"), (gaohu, "高胡")):
                    self.core.set_instrument(each, InstrumentField.NAME, name)
                self.both_look()

    def test_typing_over_a_name_the_page_cannot_show_is_asked_about(self):
        """兩種都叫胡琴時，後面那一種在頁上寫原本的名稱：在頁上改掉它的人沒有看過胡琴，不能無聲換掉"""
        gaohu = BOOK.instrument_of("高胡")
        for left in ("南胡", "胡琴"):
            with self.subTest(left=left):
                self.setUp()
                self.other.add_voice(self.piece, "", "高胡")
                self.both_look()
                self.core.set_instrument(ERHU, InstrumentField.NAME, "胡琴")
                self.core.set_instrument(gaohu, InstrumentField.NAME, "大胡琴")
                self.other.set_instrument(gaohu, InstrumentField.NAME, "胡琴")
                self.other.send_now()
                self.jobs.advance(60)
                self.assertEqual([row["name_zh"] for row in self.kept_on_google(SHEET_INSTRUMENTS).values()], ["胡琴", "胡琴"])
                self.type("二胡", "樂器", "南胡")
                self.both_look()
                self.assertEqual(self.core.view.book.entry(ERHU).name, "胡琴")
                item = next(each for each in self.core.elsewhere.to_choose if each.title == "二胡")
                self.assertEqual([written(option.value) for option in item.options], ["南胡", "胡琴"])
                self.core.choose(item, [written(option.value) for option in item.options].index(left))
                self.both_look()
                for item in self.core.elsewhere.to_choose:  # 高胡還是叫大胡琴
                    self.core.choose(item, 0)
                self.both_look()
                for core in (self.core, self.other):
                    self.assertEqual(core.elsewhere.to_choose, ())
                    self.assertEqual([core.view.book.entry(each).name for each in (ERHU, gaohu)], [left, "大胡琴"])
                self.assertIn(left, self.page())

    def test_the_name_and_other_ways_of_writing_it_come_together(self):
        """改了全名，原本的名稱自己接在頁上「譜上也會寫成」後面，不是有人改了那一格：同時在頁上打的照收，不必選"""
        for before, after in ((None, "南胡"), ("南胡", "二胡")):
            with self.subTest(after=after):
                self.setUp()
                if before:
                    self.core.set_instrument(ERHU, InstrumentField.NAME, before)
                    self.both_look()
                number, header = self.number(before or "二胡"), self.sheets.rows(SHEET_PIECES)[0]
                self.sheets.delete_tab(SHEET_PIECES)
                self.sheets.create_tab(SHEET_PIECES, [header])
                self.look()
                self.core.set_instrument(ERHU, InstrumentField.NAME, after)
                self.sheets.set_cell(SHEET_INSTRUMENTS_PAGE, self.sheets.cell_of(SHEET_INSTRUMENTS_PAGE, "譜上也會寫成", number), "奚琴")
                self.core.choose(self.core.elsewhere.to_choose[0], 0)  # 放回去的那一次不看頁，下一次才收
                self.look()
                self.both_look()
                self.assertEqual([core.elsewhere.to_choose for core in (self.core, self.other)], [(), ()])
                entry = self.other.view.book.entry(ERHU)
                self.assertEqual((entry.name, entry.aliases[0]), (after, "奚琴"))

    def test_a_voice_added_elsewhere_stays_when_the_name_comes_back(self):
        self.core.set_instrument(ERHU, InstrumentField.NAME, "南胡")
        self.both_look()
        self.other.add_voice(self.piece, "", "南胡 3")
        self.core.undo()
        self.both_look()
        for core in (self.core, self.other):
            self.assertEqual([name for name in self.names(core) if "胡" in name], ["二胡 I", "二胡 II", "二胡 III"])
            self.assertEqual({core.view.book.instrument_of(name) for name in self.names(core) if "胡" in name}, {ERHU})


class TestLanguage(PageTestCase):
    """聲部名稱寫英文"""

    def setUp(self):
        super().setUp()
        for voice, name in zip(self.core.view.piece(self.piece).voices[:2], ("梆笛.pdf", "高嗩.pdf")):
            self.core.put_score(self.piece, "", voice.part_id, os.path.join(self.folder("譜", name), name))
        self.jobs.advance(60)

    def files(self) -> list:
        """這一首在 Drive 上的檔名"""
        parts = {voice.part_id for voice in self.core.view.piece(self.piece).voices}
        return [self.google.drive.file(row["drive_file_id"]).name for row in self.rows_of(SHEET_PARTS)
                if row["id"] in parts and row["drive_file_id"]]

    def voices_on_page(self) -> list:
        """編制與分譜那一頁，這一首的聲部"""
        ids = {voice.part_id for voice in self.core.view.piece(self.piece).voices}
        header, *rows = self.sheets.rows(SHEET_PARTS_PAGE)
        return [row[header.index("聲部")] for row in rows if row[header.index("編號")] in ids]

    def test_the_spreadsheet_and_drive_follow_and_come_back_exactly(self):
        chinese = self.names(), self.voices_on_page(), self.files()
        stored = self.kept_on_google(SHEET_PARTS)
        self.assertEqual(chinese[2], ["01-夜深沉-梆笛.pdf", "02-夜深沉-高音嗩吶 I.pdf"])
        self.core.set_voice_language(LOCALE_EN)
        self.jobs.advance(120)
        english = ["Bangdi", "Soprano Suona I", "Erhu I", "Erhu II", "Cello", "口白"]
        self.assertEqual((self.names(), self.voices_on_page()), (english, english))
        self.assertEqual(self.files(), ["01-夜深沉-Bangdi.pdf", "02-夜深沉-Soprano Suona I.pdf"])
        self.assertEqual(
            {row_id: row["instrument_name"] for row_id, row in self.kept_on_google(SHEET_PARTS).items()},
            {row_id: row["instrument_name"] for row_id, row in stored.items()},
        )
        self.core.set_voice_language(LOCALE_ZH_TW)
        self.jobs.advance(120)
        self.assertEqual((self.names(), self.voices_on_page(), self.files()), chinese)

    def test_the_score_is_named_in_the_same_language(self):
        """檔名上的總譜與合併譜，跟聲部名稱寫同一種語言；換回來一樣"""
        files = self.folder("別首", "00-江河水-總譜.pdf", "01-江河水-二胡.pdf")
        piece = self.core.import_piece(replace(read_as_one(self.core, [files]).chosen(), combined=(
            numbered_pdf(os.path.join(self.outside, "合.pdf"), "ALL", pages=4),
        )))
        self.jobs.advance(60)

        def names() -> list:
            """這一首在 Drive 上的檔名"""
            editions = {row["id"] for row in self.rows_of(SHEET_EDITIONS) if row["piece_id"] == piece}
            files = [row["drive_file_id"] for row in self.rows_of(SHEET_PARTS) if row["edition_id"] in editions]
            return sorted(self.google.drive.file(file_id).name for file_id in files)
        chinese = names()
        self.assertEqual(chinese, ["00-江河水-總譜.pdf", "01-江河水-二胡.pdf", "江河水-合併譜.pdf"])
        self.core.set_voice_language(LOCALE_EN)
        self.jobs.advance(120)
        self.assertEqual(names(), ["00-江河水-Score.pdf", "01-江河水-Erhu.pdf", "江河水-Combined PDF.pdf"])
        self.core.set_voice_language(LOCALE_ZH_TW)
        self.jobs.advance(120)
        self.assertEqual(names(), chinese)

    def test_a_new_full_name_renames_the_files(self):
        self.core.set_instrument(SUONA, InstrumentField.NAME, "大嗩吶")
        self.jobs.advance(120)
        self.assertEqual(self.files(), ["01-夜深沉-梆笛.pdf", "02-夜深沉-大嗩吶 I.pdf"])
        self.core.undo()
        self.jobs.advance(120)
        self.assertEqual(self.files(), ["01-夜深沉-梆笛.pdf", "02-夜深沉-高音嗩吶 I.pdf"])

    def test_two_full_names_wait_for_someone_to_choose(self):
        """兩台把同一種樂器改成不同的全名，要選的那一台又復原：選好之前檔名不動，不會改來改去；選好之後兩台與 Drive 都一樣"""
        other = self.started("別台")
        self.core.set_instrument(SUONA, InstrumentField.NAME, "大嗩吶")
        other.set_instrument(SUONA, InstrumentField.NAME, "海笛")
        self.jobs.advance(60)
        for _time in range(3):
            for core in (self.core, other):
                core.look()
                self.jobs.advance(60)
        asked = [core for core in (self.core, other) if core.elsewhere.to_choose]
        self.assertEqual(len(asked), 1)
        asked[0].undo()
        for _time in range(2):
            for core in (self.core, other):
                core.look()
                self.jobs.advance(60)
        there = {row_id: row["file_name"] for row_id, row in self.kept_on_google(SHEET_PARTS).items()}
        for core in (self.core, other):
            self.assertEqual({row_id: row["file_name"] for row_id, row in self.kept(core).rows[SHEET_PARTS].items()}, there)
        item, = asked[0].elsewhere.to_choose
        asked[0].choose(item, 0)
        for _time in range(3):
            for core in (self.core, other):
                core.look()
                self.jobs.advance(60)
        self.assertEqual(self.names(self.core), self.names(other))
        self.assertEqual(self.files()[1], f"02-夜深沉-{self.names()[1]}.pdf")

    def test_it_can_be_changed_on_the_spreadsheet(self):
        self.core.set_voice_language(LOCALE_EN)
        self.jobs.advance(120)
        self.assertEqual(self.row_of(SHEET_CLUB_SETTINGS, 鍵=CLUB_SETTING_VOICE_LANGUAGE)["值"], "英文")
        number = next(n for n, row in enumerate(self.sheets.rows(SHEET_CLUB_SETTINGS), start=1) if row[0] == CLUB_SETTING_VOICE_LANGUAGE)
        self.sheets.set_cell(SHEET_CLUB_SETTINGS, f"B{number}", "中文")
        self.look()
        self.assertEqual(self.names()[0], "梆笛")
        for typed, name in (("en", "Bangdi"), ("中文", "梆笛"), ("英語", "Bangdi")):
            self.sheets.set_cell(SHEET_CLUB_SETTINGS, f"B{number}", typed)
            self.look()
            self.assertEqual(self.names()[0], name)

    def test_a_language_nobody_understands_is_listed(self):
        """「聲部名稱」打看不懂的：列在看不懂的裡面，重打就好；Drive 上的檔名先不動。打對了說從什麼改成什麼"""
        self.core.set_voice_language(LOCALE_EN)
        self.jobs.advance(120)
        files = self.files()
        number = next(n for n, row in enumerate(self.sheets.rows(SHEET_CLUB_SETTINGS), start=1) if row[0] == CLUB_SETTING_VOICE_LANGUAGE)
        self.sheets.set_cell(SHEET_CLUB_SETTINGS, f"B{number}", "日文")
        self.look()
        item = self.core.elsewhere.unread[-1]
        self.assertEqual((written(item.what), item.typed, written(item.kept), item.hint), ("聲部名稱的語言", "日文", "中文", "寫「中文」或「英文」"))
        self.assertEqual(self.names()[0], "梆笛")
        self.jobs.advance(120)
        self.assertEqual(self.files(), files)
        self.core.retype(item, "english")
        self.jobs.advance(120)
        self.assertEqual(self.files(), files)
        self.assertNotIn("聲部名稱的語言", [written(each.what) for each in self.core.elsewhere.unread])
        self.assertEqual(self.names()[0], "Bangdi")
        self.assertEqual(self.row_of(SHEET_CLUB_SETTINGS, 鍵=CLUB_SETTING_VOICE_LANGUAGE)["值"], "英文")

    def test_what_was_set_elsewhere_is_told_with_its_value(self):
        """社團設定沒有記在哪裡改的：不說是試算表上改的，寫出從什麼改成什麼"""
        other = self.started("別台")
        other.set_voice_language(LOCALE_EN)
        self.jobs.advance(60)
        self.core.look()
        self.jobs.advance(60)
        elsewhere = self.core.elsewhere
        item, = elsewhere.somewhere
        self.assertEqual((written(item.before), written(item.after)), ("中文", "英文"))
        self.assertEqual((elsewhere.on_sheet, elsewhere.is_new, elsewhere.changed_to_tell), ((), True, 1))
        self.assertTrue(self.core.put_back(item).is_changed)
        self.assertEqual(self.names()[0], "梆笛")

    def test_a_renamed_instrument_is_told_with_what_it_was(self):
        """別台改了全名：寫從哪個名稱改成哪個，不是「空白」；改回去只有那一格"""
        other = self.started("別台")
        other.set_instrument(ERHU, InstrumentField.NAME, "南胡")
        other.set_instrument_section(ERHU, OrchestraType.CHINESE, "低音")
        self.jobs.advance(60)
        self.core.look()
        self.jobs.advance(60)
        items = {written(item.what): item for item in self.core.elsewhere.on_computer}
        self.assertEqual(
            {what: (written(item.before), written(item.after)) for what, item in items.items()},
            {"中文全名": ("二胡", "南胡"), "國樂團聲部組": ("拉弦", "低音")},
        )
        self.core.put_back(items["中文全名"])
        self.assertEqual((self.names()[2], self.core.view.book.section_of("二胡", OrchestraType.CHINESE)), ("二胡 I", "低音"))

    def test_the_question_is_written_in_the_language_of_the_page(self):
        """選英文時在頁上改成已經有的聲部：要人選的那句跟頁上寫的一樣"""
        self.core.set_voice_language(LOCALE_EN)
        self.jobs.advance(120)
        header, *rows = self.sheets.rows(SHEET_PARTS_PAGE)
        part_id = self.core.view.piece(self.piece).voices[2].part_id
        number = next(n for n, row in enumerate(rows, start=2) if row[header.index("編號")] == part_id)
        self.sheets.set_cell(SHEET_PARTS_PAGE, self.sheets.cell_of(SHEET_PARTS_PAGE, "聲部", number), "二胡 2")
        self.look()
        item, = self.core.elsewhere.to_choose
        self.assertEqual(written(item.why), "這一處已經有「Erhu II」。")

    def test_english_names_typed_on_the_page_are_the_same_instruments(self):
        self.core.set_voice_language(LOCALE_EN)
        self.jobs.advance(120)
        header, *rows = self.sheets.rows(SHEET_PARTS_PAGE)
        part_id = self.core.view.piece(self.piece).voices[2].part_id
        number = next(n for n, row in enumerate(rows, start=2) if row[header.index("編號")] == part_id)
        self.sheets.set_cell(SHEET_PARTS_PAGE, self.sheets.cell_of(SHEET_PARTS_PAGE, "聲部", number), "gaohu 2")
        self.look()
        self.assertEqual((self.names()[2], self.kept_on_google(SHEET_PARTS)[part_id]["instrument_name"]), ("Gaohu II", "高胡 II"))


if __name__ == "__main__":
    unittest.main()
