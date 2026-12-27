# -*- coding: utf-8 -*-
"""
曲目資訊：改每一欄影響哪些、改不行的說為什麼、節目單與華夏與檔名會變成什麼樣子（core/piece_edits.py、core/piece_info.py），從譜庫核心改
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from core.catalog_constants import SHEET_COMPOSERS, SHEET_OVERVIEW, SHEET_PIECES
from core.catalog_steps import Area, Spot
from core.piece_edits import BadInfo, InfoProblem
from core.piece_info import FIELD_ON_OVERVIEW, GENRES, InfoField
from core.voice_edits import NotThere
from services.catalog_core import CatalogCore
from tests.catalog_core_case import CoreTestCase, GoogleCoreTestCase, add_places
from tests.stocked_catalog import Stocked, StockedMovement, stock

SPRING = Stocked("春天", "顧冠仁", movements=(
    StockedMovement("1", "杜鵑花開", ("梆笛", "二胡")), StockedMovement("3", "採茶對歌", ("梆笛",)),
    StockedMovement("4", "水鄉綠野", ("梆笛 曲笛", "二胡"), lacking=("二胡",)),
), composer_short="顧")


class InfoTestCase(CoreTestCase):
    """「春天」三個樂章，「望春風」沒有分樂章"""

    def setUp(self):
        super().setUp()
        stock(self.catalog, SPRING, Stocked("望春風", "鄧雨賢", ("梆笛", "二胡")))
        self.core = self.open()
        self.spring, self.wind = (piece.id for piece in self.core.view.pieces)
        self.movements = [each.id for each in self.core.view.pieces[0].movements]

    def set(self, field: InfoField, text: str, movement: int = 2, piece: str = "", edition: str = "") -> str:
        """在「春天」的一個樂章（給了 piece 時是那一首整首）改一欄"""
        piece = piece or self.spring
        movement_id = self.movements[movement] if piece == self.spring else ""
        edition = edition or self.core.view.piece(piece).edition_id
        return self.core.set_info(piece, movement_id, edition, field, text)

    def value(self, field: InfoField, movement: int = 2, piece: str = "", edition: str = "") -> str:
        """現在填了什麼"""
        piece = piece or self.spring
        return self.core.view.info(piece, self.movements[movement] if piece == self.spring else "", edition).values[field]

    def refused(self, *args, **places) -> InfoProblem:
        """改不行的原因；譜庫沒有變"""
        turns = self.core.turns
        with self.assertRaises(BadInfo) as caught:
            self.set(*args, **places)
        self.assertEqual(self.core.turns, turns)
        return caught.exception.problem


class TestWhatIsShared(InfoTestCase):
    """整套的改一次每個樂章都改，樂章的只改那一個"""

    def test_the_piece_fields_change_every_movement(self):
        for field, text in (
            (InfoField.TITLE, "四季"), (InfoField.FORM, "組曲"), (InfoField.COMPOSER, "彭修文"), (InfoField.ARRANGER, "盧亮輝"),
            (InfoField.GENRE, "國樂合奏"), (InfoField.LEVEL, "難"), (InfoField.NOTES, "定弦低半音"),
        ):
            with self.subTest(field=field):
                self.set(field, f" {text} ")
                self.assertEqual([self.value(field, movement) for movement in range(3)], [text] * 3)
        self.assertEqual(self.core.view.pieces[0].title, "四季")

    def test_the_movement_fields_change_one(self):
        for field, text, expected in ((InfoField.MOVEMENT, "水鄉", "水鄉"), (InfoField.NUMBER, "第五樂章", "Ⅴ"), (InfoField.DURATION, "12.5", "12.5")):
            with self.subTest(field=field):
                others = [self.value(field, movement) for movement in range(2)]
                self.set(field, text)
                self.assertEqual([self.value(field, movement) for movement in range(3)], [*others, expected])

    def test_every_way_of_writing_the_number(self):
        for text in ("6", "VI", "Ⅵ", "六", "第六樂章", "06", "6.", "VI.", "６"):
            with self.subTest(text=text):
                self.set(InfoField.NUMBER, "4")
                self.set(InfoField.NUMBER, text)
                self.assertEqual(self.value(InfoField.NUMBER), "Ⅵ")

    def test_editions_share_the_movements_but_not_the_publisher(self):
        self.core._change(lambda edits: add_places(edits, self.wind))
        first, second = self.core.view.piece(self.wind).all_editions
        self.set(InfoField.PUBLISHER, "香港中樂團", piece=self.wind, edition=second.id)
        self.set(InfoField.YEAR, "1985", piece=self.wind, edition=second.id)
        self.assertEqual([self.value(InfoField.PUBLISHER, piece=self.wind, edition=each.id) for each in (first, second)], ["", "香港中樂團"])
        movement = self.core.view.piece(self.wind).places[1].id
        self.core.set_info(self.wind, movement, second.id, InfoField.DURATION, "3")
        for each in (first, second):
            self.assertEqual(self.core.view.info(self.wind, movement, each.id).values[InfoField.DURATION], "3")

    def test_the_composer_is_the_one_already_there(self):
        self.set(InfoField.COMPOSER, "鄧雨賢")
        self.assertEqual([row["name"] for row in self.core._state.rows[SHEET_COMPOSERS].values()].count("鄧雨賢"), 1)
        self.set(InfoField.COMPOSER, "")
        self.assertEqual((self.value(InfoField.COMPOSER), self.core.view.pieces[0].composer), ("", ""))

    def test_the_whole_piece_adds_up_its_movements(self):
        for movement, minutes in enumerate(("3", "4", "5.5")):
            self.set(InfoField.DURATION, minutes, movement)
        info = self.core.view.info(self.spring, self.movements[0])
        self.assertEqual(info.values[InfoField.DURATION], "3")

    def test_the_time_is_shown_as_minutes(self):
        for typed, shown in (
            ("12", "12"), ("12.5", "12.5"), ("12:30", "12.5"), ("8:20", "8:20"), ("12 分", "12"), ("", ""), ("4分05", "4:05"),
            ("1分鐘30", "1.5"), ("5分30秒", "5.5"), ("4'05\"", "4:05"), ("4′05″", "4:05"), ("45秒", "0:45"), ("１２分３０秒", "12.5"),
        ):
            with self.subTest(typed=typed):
                self.set(InfoField.DURATION, typed)
                self.assertEqual(self.value(InfoField.DURATION), shown)


    def test_a_time_that_cannot_be_read_is_not_kept_as_something_else(self):
        for typed in ("4分75", "5分半", "1小時", "4.5分30秒", "半", "4'05'30"):
            with self.subTest(typed=typed):
                self.assertIs(self.refused(InfoField.DURATION, typed), InfoProblem.DURATION)


class TestMovements(InfoTestCase):
    """成為樂章、改回整首、照編號排"""

    def test_a_whole_piece_becomes_a_movement_with_its_scores(self):
        self.set(InfoField.DURATION, "6", piece=self.wind)
        voices = [voice.part_id for voice in self.core.view.piece(self.wind).voices]
        movement = self.set(InfoField.NUMBER, "2", piece=self.wind)
        piece = self.core.view.piece(self.wind, movement)
        self.assertEqual((piece.full_title, [voice.part_id for voice in piece.voices]), ("望春風 Ⅱ", voices))
        self.assertEqual(self.core.view.info(self.wind, movement).values[InfoField.DURATION], "6")
        self.core.set_info(self.wind, movement, piece.edition_id, InfoField.NUMBER, "")
        piece = self.core.view.piece(self.wind)
        self.assertEqual((piece.movement, [voice.part_id for voice in piece.voices]), (None, voices))
        self.assertEqual(self.value(InfoField.DURATION, piece=self.wind), "6")

    def test_becoming_the_whole_piece_again_throws_nothing_away(self):
        movement = self.set(InfoField.MOVEMENT, "序", piece=self.wind)
        self.core.set_info(self.wind, movement, "", InfoField.MOVEMENT, "")
        self.assertEqual(self.core.thrown, ())

    def test_a_blank_edition_field_of_a_piece_without_editions_is_no_change(self):
        piece = self.core._change(lambda edits: edits.add(SHEET_PIECES, {"title": "先建的"}))
        turns = self.core.turns
        for field in (InfoField.PUBLISHER, InfoField.YEAR, InfoField.EDITION):
            self.core.set_info(piece, "", "", field, " ")
        self.assertEqual((self.core.turns, self.core.view.piece(piece).all_editions), (turns, ()))

    def test_they_go_in_the_order_of_their_numbers(self):
        self.set(InfoField.NUMBER, "2", 2)
        self.assertEqual([each.number for each in self.core.view.pieces[0].movements], ["Ⅰ", "Ⅱ", "Ⅲ"])
        self.core.undo()
        self.assertEqual([each.number for each in self.core.view.pieces[0].movements], ["Ⅰ", "Ⅲ", "Ⅳ"])

    def test_one_without_a_number_stays_where_it_is(self):
        self.set(InfoField.NUMBER, "", 1)
        self.set(InfoField.NUMBER, "9", 0)
        self.assertEqual([each.number for each in self.core.view.pieces[0].movements], ["Ⅸ", "", "Ⅳ"])


class TestRefused(InfoTestCase):
    """改不行的，什麼都不改，說為什麼"""

    def test_each_reason(self):
        self.set(InfoField.MOVEMENT, "", 1)
        for args, places, problem in (
            ((InfoField.TITLE, " "), {}, InfoProblem.NO_TITLE), ((InfoField.NUMBER, "尾聲"), {}, InfoProblem.NUMBER),
            ((InfoField.NUMBER, "0"), {}, InfoProblem.NUMBER), ((InfoField.DURATION, "很久"), {}, InfoProblem.DURATION),
            ((InfoField.YEAR, "很久以前"), {}, InfoProblem.YEAR),
            ((InfoField.NUMBER, ""), {"movement": 1}, InfoProblem.NO_MOVEMENT_NAME),
        ):
            with self.subTest(problem=problem, args=args):
                self.assertIs(self.refused(*args, **places), problem)

    def test_two_movements_cannot_be_called_the_same(self):
        self.set(InfoField.MOVEMENT, "", 1)
        self.set(InfoField.MOVEMENT, "", 2)
        self.assertIs(self.refused(InfoField.NUMBER, "3"), InfoProblem.SAME_MOVEMENT)

    def test_a_piece_that_could_not_be_told_from_another(self):
        self.set(InfoField.COMPOSER, "鄧雨賢")
        self.assertIs(self.refused(InfoField.TITLE, "望春風"), InfoProblem.SAME_PIECE)
        self.set(InfoField.ARRANGER, "盧亮輝")
        self.set(InfoField.TITLE, "望春風")
        self.assertIs(self.refused(InfoField.ARRANGER, ""), InfoProblem.SAME_PIECE)

    def test_two_editions_need_names_of_their_own(self):
        self.core._change(lambda edits: add_places(edits, self.wind))
        first, second = self.core.view.piece(self.wind).all_editions
        self.assertIs(self.refused(InfoField.EDITION, "手抄譜", piece=self.wind, edition=first.id), InfoProblem.SAME_EDITION_NAME)
        self.assertIs(self.refused(InfoField.EDITION, "", piece=self.wind, edition=second.id), InfoProblem.NO_EDITION_NAME)
        self.set(InfoField.EDITION, "總譜縮排版", piece=self.wind, edition=first.id)
        self.assertEqual([each.name for each in self.core.view.piece(self.wind).all_editions], ["總譜縮排版", "手抄譜"])

    def test_an_edition_without_a_name_goes_by_its_publisher(self):
        """清單、Drive 上的資料夾都照出版社叫：改了、清空了之後也要分得出來"""
        self.core._change(lambda edits: add_places(edits, self.wind))
        first, second = (each.id for each in self.core.view.piece(self.wind).all_editions)
        self.set(InfoField.PUBLISHER, "學藝", piece=self.wind, edition=first)
        self.set(InfoField.PUBLISHER, "香港中樂團", piece=self.wind, edition=second)
        self.set(InfoField.EDITION, "", piece=self.wind, edition=second)
        self.assertEqual([each.name for each in self.core.view.piece(self.wind).all_editions], ["學藝", "香港中樂團"])
        self.assertIs(self.refused(InfoField.PUBLISHER, "學藝", piece=self.wind, edition=second), InfoProblem.SAME_EDITION_NAME)
        self.assertIs(self.refused(InfoField.PUBLISHER, "", piece=self.wind, edition=second), InfoProblem.NO_EDITION_NAME)
        self.set(InfoField.EDITION, "縮排版", piece=self.wind, edition=second)
        self.set(InfoField.PUBLISHER, "學藝", piece=self.wind, edition=second)

    def test_the_only_edition_needs_no_name(self):
        self.set(InfoField.EDITION, "總譜", piece=self.wind)
        self.set(InfoField.EDITION, "", piece=self.wind)
        self.assertEqual(self.value(InfoField.EDITION, piece=self.wind), "")

    def test_what_was_deleted_meanwhile(self):
        edition = self.core.view.piece(self.wind).edition_id
        self.core.remove_piece(self.wind)
        for field in InfoField:
            with self.subTest(field=field), self.assertRaises(NotThere):
                self.core.set_info(self.wind, "", edition, field, "1")


class TestUndo(InfoTestCase):
    """每一欄都復原得回來，回到同一頁"""

    def test_every_field_goes_back_to_the_same_page(self):
        texts = {InfoField.DURATION: "7", InfoField.NUMBER: "9", InfoField.YEAR: "民國 74 年"}
        for field in InfoField:
            with self.subTest(field=field):
                before = self.value(field)
                self.set(field, texts.get(field, "新的"))
                self.assertNotEqual(self.value(field), before)
                self.assertEqual(self.core.undo().spot, Spot(Area.INFO, self.spring, self.movements[2]))
                self.assertEqual(self.value(field), before)

    def test_the_same_again_is_not_a_change(self):
        for field in InfoField:
            with self.subTest(field=field):
                turns = self.core.turns
                self.set(field, f" {self.value(field)} ")
                self.assertEqual(self.core.turns, turns)


class TestPreview(InfoTestCase):
    """節目單、華夏、檔名"""

    def previewed(self, core: CatalogCore, *place, **typed) -> tuple:
        """打成這樣時的三行"""
        preview = core.view.info(*place).preview({InfoField(name): text for name, text in typed.items()})
        return preview.program, preview.huaxia, preview.file

    def test_a_movement(self):
        place = self.spring, self.movements[2]
        self.assertEqual(self.previewed(self.core, *place), ("《春天》 Ⅰ、Ⅲ、Ⅳ", "春天 Ⅳ 水鄉綠野", "01-水鄉綠野-梆笛 曲笛.pdf"))
        self.assertEqual(self.previewed(self.core, *place, form="組曲", number="五", movement="水鄉"), (
            "《春天》組曲 Ⅰ、Ⅲ、Ⅴ", "春天 Ⅴ 水鄉", "01-水鄉-梆笛 曲笛.pdf",
        ))

    def test_a_piece_without_movements(self):
        self.assertEqual(self.previewed(self.core, self.wind), ("《望春風》", "望春風", "01-望春風-梆笛.pdf"))
        self.assertEqual(self.previewed(self.core, self.wind, number="1", movement="序"), ("望春風 Ⅰ 序", "望春風 Ⅰ 序", "01-序-梆笛.pdf"))

    def test_they_are_listed_in_the_order_they_will_have(self):
        place = self.spring, self.movements[2]
        self.assertEqual(self.previewed(self.core, *place, number="2")[0], "《春天》 Ⅰ、Ⅱ、Ⅲ")
        self.set(InfoField.NUMBER, "2")
        self.assertEqual(self.previewed(self.core, *place)[0], "《春天》 Ⅰ、Ⅱ、Ⅲ")

    def test_a_movement_cannot_be_left_with_nothing(self):
        """編號清空、也沒有名稱的不收：照原本的寫"""
        self.set(InfoField.MOVEMENT, "")
        self.assertEqual(self.previewed(self.core, self.spring, self.movements[2], number=""), (
            "《春天》 Ⅰ、Ⅲ、Ⅳ", "春天 Ⅳ", "01-春天 Ⅳ-梆笛 曲笛.pdf",
        ))

    def test_the_only_movement_left_with_nothing_is_the_whole_piece(self):
        movement = self.set(InfoField.NUMBER, "1", piece=self.wind)
        self.assertEqual(self.previewed(self.core, self.wind, movement, number=""), ("《望春風》", "望春風", "01-望春風-梆笛.pdf"))

    def test_what_cannot_be_read_yet_stays(self):
        self.assertEqual(self.previewed(self.core, self.spring, self.movements[2], title="", number="尾")[1], "春天 Ⅳ 水鄉綠野")

    def test_the_file_follows_the_format_of_the_library(self):
        self.core.set_file_format("{作曲家}-{樂章}-{聲部}")
        place = self.spring, self.movements[2]
        self.assertEqual(self.previewed(self.core, *place)[2], "顧-Ⅳ-梆笛 曲笛.pdf")
        self.assertEqual(self.previewed(self.core, *place, composer="彭修文")[2], "彭修文-Ⅳ-梆笛 曲笛.pdf")

    def test_it_is_what_really_happens(self):
        """照預覽改了之後，華夏的曲名就是打開來寫的，檔名就是傳到 Drive 的那個"""
        from core.catalog_drive_names import drive_names
        place = self.spring, self.movements[2]
        shown = self.previewed(self.core, *place, movement="水鄉", title="江南")
        self.set(InfoField.MOVEMENT, "水鄉")
        self.set(InfoField.TITLE, "江南")
        piece = self.core.view.piece(*place)
        self.assertEqual(shown[1:], (piece.full_title, drive_names(self.core._state, [piece.voices[0].part_id])[piece.voices[0].part_id]))


class TestTypedMeanwhile(GoogleCoreTestCase):
    """人在一欄打字的時候，別處把同一欄改掉了、已經收進來"""

    def setUp(self):
        super().setUp()
        self.core, self.other = self.started(), self.started("另一台")
        self.piece = next(entry.id for entry in self.core.view.pieces if entry.title == "望春風")

    def typed(self, field: InfoField, before: str, theirs: str, mine: str, core: CatalogCore = None) -> str:
        """先都是 before；人開始打字，另一台改成 theirs，收進來之後才存 mine。回傳這台現在寫什麼"""
        for text, core in ((before, self.core), (theirs, self.other)):
            seen = self.core.view
            core.set_info(self.piece, "", core.view.piece(self.piece).edition_id, field, text)
            self.sync()
        self.assertEqual(self.value(self.core, field), theirs)
        self.core.set_info(self.piece, "", self.core.view.piece(self.piece).edition_id, field, mine, seen)
        self.sync()
        return self.value(self.core, field)

    def sync(self) -> None:
        """兩台都送完、讀過"""
        for core in (self.core, self.other, self.core):
            core.look()
            self.jobs.advance(60)

    def value(self, core: CatalogCore, field: InfoField) -> str:
        """一台電腦上那一欄寫什麼"""
        return core.view.info(self.piece).values[field]

    def test_it_is_asked_instead_of_written_over(self):
        for field, before, theirs, mine in (
            (InfoField.TITLE, "四季", "春光", "雨夜花"), (InfoField.NOTES, "一", "別台寫的", "這台寫的"), (InfoField.LEVEL, "", "難", "中"),
            (InfoField.COMPOSER, "顧冠仁", "彭修文", "劉天華"), (InfoField.PUBLISHER, "", "學藝", "香港中樂團"), (InfoField.DURATION, "5", "6", "7"),
        ):
            for option in (0, 1):
                with self.subTest(field=field, option=option):
                    self.assertEqual(self.typed(field, before, theirs, mine), mine)
                    self.assertEqual(self.value(self.other, field), theirs)
                    asked, = self.core.elsewhere.to_choose
                    self.assertTrue(self.core.choose(asked, option))
                    self.sync()
                    values = {self.value(core, field) for core in (self.core, self.other)}
                    self.assertEqual(len(values), 1)
                    self.assertIn(values.pop(), (mine, theirs))
                    self.assertEqual((self.core.elsewhere.to_choose, self.core.status.unsent), ((), 0))

    def test_both_values_come_out_of_the_choice(self):
        found = set()
        for option in (0, 1):
            self.typed(InfoField.NOTES, "一", "別台寫的", "這台寫的")
            self.core.choose(self.core.elsewhere.to_choose[0], option)
            self.sync()
            found.add(self.value(self.other, InfoField.NOTES))
        self.assertEqual(found, {"別台寫的", "這台寫的"})

    def test_what_this_computer_did_itself_is_no_question(self):
        """自己存、復原，打字時又按「重做」：這一格都是自己改的，沒有兩台"""
        edition = self.core.view.piece(self.piece).edition_id
        self.core.set_info(self.piece, "", edition, InfoField.NOTES, "甲")
        self.sync()
        self.core.undo()
        seen = self.core.view
        self.core.redo()
        self.core.set_info(self.piece, "", edition, InfoField.NOTES, "乙", seen)
        self.sync()
        self.assertEqual((self.core.elsewhere.to_choose, [self.value(each, InfoField.NOTES) for each in (self.core, self.other)]), ((), ["乙"] * 2))

    def test_changed_elsewhere_and_then_here_again_while_typing(self):
        """別處改的收進來之後，這台又自己改過同一格：打好的換掉的是自己的"""
        edition = self.core.view.piece(self.piece).edition_id
        seen = self.core.view
        self.other.set_info(self.piece, "", edition, InfoField.NOTES, "別台寫的")
        self.sync()
        self.core.set_info(self.piece, "", edition, InfoField.NOTES, "這台又改的")
        self.core.set_info(self.piece, "", edition, InfoField.NOTES, "打好的", seen)
        self.sync()
        self.assertEqual((self.core.elsewhere.to_choose, self.value(self.other, InfoField.NOTES)), ((), "打好的"))

    def test_the_same_words_need_no_choice(self):
        self.assertEqual(self.typed(InfoField.NOTES, "一", "一樣", "一樣"), "一樣")
        self.assertEqual((self.core.elsewhere.to_choose, self.core.status.unsent), ((), 0))

    def test_another_field_changed_meanwhile_is_no_question(self):
        seen = self.core.view
        self.other.set_info(self.piece, "", self.other.view.piece(self.piece).edition_id, InfoField.LEVEL, "難")
        self.sync()
        self.core.set_info(self.piece, "", self.core.view.piece(self.piece).edition_id, InfoField.NOTES, "這台寫的", seen)
        self.sync()
        self.assertEqual((self.value(self.other, InfoField.NOTES), self.value(self.other, InfoField.LEVEL)), ("這台寫的", "難"))
        self.assertEqual(self.core.elsewhere.to_choose, ())

    def test_undoing_it_leaves_what_the_other_wrote(self):
        self.typed(InfoField.NOTES, "一", "別台寫的", "這台寫的")
        self.core.undo()
        self.sync()
        self.assertEqual([self.value(core, InfoField.NOTES) for core in (self.core, self.other)], ["別台寫的"] * 2)
        self.assertEqual((self.core.elsewhere.to_choose, self.core.status.unsent), ((), 0))

    def test_a_piece_the_other_made_a_movement_of_gets_no_second_one(self):
        seen = self.core.view
        self.other.set_info(self.piece, "", self.other.view.piece(self.piece).edition_id, InfoField.MOVEMENT, "序")
        self.sync()
        self.core.set_info(self.piece, "", self.core.view.piece(self.piece).edition_id, InfoField.NUMBER, "2", seen)
        self.sync()
        for core in (self.core, self.other):
            self.assertEqual([(each.number, each.name) for each in core.view.piece(self.piece).places], [("Ⅱ", "序")])


class TestOnTheSheet(GoogleCoreTestCase):
    """在試算表的曲目總覽上改，泠靈收得進來；看不懂的不收"""

    def setUp(self):
        super().setUp()
        self.core = self.started()
        self.piece = next(entry.id for entry in self.core.view.pieces if entry.title == "望春風")

    def type(self, column: str, value: str) -> None:
        """人在那一首的一格打字，泠靈去看"""
        number = next(number for number, row in enumerate(self.sheets.rows(SHEET_OVERVIEW), start=1) if "望春風" in row)
        self.sheets.set_cell(SHEET_OVERVIEW, self.sheets.cell_of(SHEET_OVERVIEW, column, number), value)
        self.sheets.touch()
        self.core.look()
        self.jobs.advance(60)

    def value(self, field: InfoField) -> str:
        """泠靈裡那一欄現在寫什麼"""
        return self.core.view.info(self.piece).values[field]

    def unread_years(self) -> list:
        """年份看不懂的；那個譜庫原本就有一格看不懂的時長"""
        return [cell for cell in self.core.elsewhere.unread if cell.source.spot.key == "year"]

    def test_every_column_of_the_page_reaches_the_info_page(self):
        for column, field, typed, shown in (
            ("體裁", InfoField.FORM, "組曲", "組曲"), ("出版社", InfoField.PUBLISHER, "香港中樂團", "香港中樂團"), ("年份", InfoField.YEAR, "1985", "1985"),
            ("編曲", InfoField.ARRANGER, "彭修文", "彭修文"), ("曲種", InfoField.GENRE, "絲竹", "絲竹"), ("難度", InfoField.LEVEL, "難", "難"),
            ("時長", InfoField.DURATION, "12:30", "12.5"), ("備註", InfoField.NOTES, "定弦低半音", "定弦低半音"),
            ("作曲家", InfoField.COMPOSER, "鄧雨賢先生", "鄧雨賢先生"), ("版本", InfoField.EDITION, "社團版", "社團版"),
        ):
            with self.subTest(column=column):
                self.type(column, typed)
                self.assertEqual(self.value(field), shown)
        self.assertEqual(self.unread_years(), [])

    def test_what_is_not_a_year_stays_on_the_page(self):
        self.type("年份", "1985")
        self.type("年份", "很久以前")
        self.assertEqual(self.value(InfoField.YEAR), "1985")
        (cell,) = self.unread_years()
        self.assertEqual((cell.typed, cell.kept), ("很久以前", "1985"))
        self.assertIs(FIELD_ON_OVERVIEW[cell.source.spot.key], InfoField.YEAR)
        self.core.set_info(self.piece, "", self.core.view.piece(self.piece).edition_id, InfoField.YEAR, "1990")
        self.jobs.advance(60)
        self.assertEqual((self.value(InfoField.YEAR), self.unread_years()), ("1990", []))


class TestInOneEdition(InfoTestCase):
    """打開哪個版本就改哪個版本的樂器表"""

    def test_voices_presets_and_scores_go_into_the_edition_that_is_open(self):
        self.core._change(lambda edits: add_places(edits, self.wind))
        first, second = (each.id for each in self.core.view.piece(self.wind).all_editions)
        movement = self.core.view.piece(self.wind, "", second).movement.id
        self.core.put_score(self.wind, movement, "", os.path.join(self.folder("總譜", "a.pdf"), "a.pdf"), second)
        self.core.use_preset(self.wind, "", ("梆笛", "二胡", "琵琶"), second)
        self.assertEqual([self.core.view.piece(self.wind, movement, each).score.missing for each in (first, second)], [True, False])
        self.assertEqual([len(self.core.view.piece(self.wind, "", each).voices) for each in (first, second)], [2, 3])
        self.assertEqual(self.core.undo().spot, Spot(piece_id=self.wind, edition_id=second))
        with self.assertRaises(NotThere):
            self.core.add_voice(self.wind, movement, "二胡", edition_id="0" * 16)


class TestMenus(InfoTestCase):
    """選單"""

    def test_the_genres(self):
        self.set(InfoField.GENRE, "吹打樂")
        self.set(InfoField.GENRE, "絲竹", piece=self.wind)
        self.assertEqual(self.core.view.genres, (*GENRES, "吹打樂"))

    def test_the_places_say_what_is_missing_in_this_edition(self):
        self.core._change(lambda edits: add_places(edits, self.wind))
        first, second = self.core.view.piece(self.wind).all_editions
        for edition, expected in ((first, ["", "Ⅰ", "Ⅱ"]), (second, ["Ⅰ", "Ⅱ"])):
            places = self.core.view.piece(self.wind, "", edition.id).places
            self.assertEqual([each.number for each in places], expected)
        self.assertEqual([each.missing for each in self.core.view.piece(self.spring).places], [0, 0, 1])


if __name__ == "__main__":
    unittest.main()
