# -*- coding: utf-8 -*-
"""
主視窗的匯入頁，匯入的其他情況：譜庫已有同名的、整套樂章、好幾首、壓縮檔、先建還沒有譜的曲目
"""
import os
import shutil
import sys
import threading
import unittest
import zipfile
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'src'))

from PySide6.QtCore import QPoint, QRect, Qt
from PySide6.QtTest import QTest

from core.catalog_import import PieceImport, VoiceImport
from core.import_draft import FileKind
from core.locale import get_locale, t
from core.movement_guess import movement_from
from core.piece_info import InfoField
from services import import_reader
from services.file_service import FileService
from tests.failing_writes import SlowCopies
from tests.page_layout import WIDTHS, layout_problems, out_of_keyboard_reach, problems_now, wider_letters
from tests.test_library_window import LibraryTestCase
from ui.app.import_page import ImportPage
from ui.app.window import Place

QUESTION = "譜庫已經有同名的"
SEASONS = ("春", "夏", "秋", "冬")


class ImportCase(LibraryTestCase):
    """譜庫裡先有幾首，再拖進新的"""

    def stock(self, title: str, composer: str, *voices: str, movements=("",)) -> str:
        """譜庫裡先有一首，每個聲部都有譜，回傳曲目的編號"""
        def path(movement: str, voice: str) -> str:
            """使用者電腦上的一份，內容都不同"""
            name = f"{title}{composer}{movement}{voice}"
            return os.path.join(self.folder(f"原本的{name}", f"{name}.pdf"), f"{name}.pdf")
        placed, = self.open_core().import_pieces([[PieceImport(
            title, composer, path(movement, "總譜"), tuple(VoiceImport(voice, path(movement, voice)) for voice in voices),
            movement=movement_from(movement) if movement else None,
        ) for movement in movements]])
        return placed.piece_id

    def opened(self, *paths: str):
        """打開視窗，拖進這些，等匯入頁"""
        window = self.open_window()
        self.drop(window, *paths)
        self.wait_for_import_page(window)
        return window

    def options(self, window) -> list:
        """問的每一個選項：（選了沒有，叫什麼，說明）"""
        drawn = self.drawn_list(window, QUESTION)
        return [
            (drawn.line(row).key == drawn.chosen(), *words) for row, words in enumerate(self.rows_of(window, QUESTION))
        ]

    def fill(self, window, name: str, words: str):
        """把一格換成這些字；空字串是清掉"""
        field = self.field(window, name)
        field.setFocus()
        field.selectAll()
        QTest.keyClick(field, Qt.Key_Delete)
        self.type_words(field, words)

    def pick(self, window, words: str):
        """選一個叫這個（連同前後的字）的選項"""
        name = next(option[1] for option in self.options(window) if words in option[1])
        self.click_words(window, QUESTION, name)

    def press(self, window, *keys):
        """依序按鍵盤"""
        for key in keys:
            QTest.keyClick(self.app.focusWidget() or window, key)

    def _window_draft(self, window):
        """匯入頁正在改的那一首"""
        return window.findChild(ImportPage).draft

    def archive(self, name: str, *entries: str) -> str:
        """使用者電腦上的一份壓縮檔，裡面是這幾份 PDF"""
        path, inside = os.path.join(self.outside, name), self.folder(f"{name}裡面的", *entries)
        with zipfile.ZipFile(path, "w") as archive:
            for entry in entries:
                archive.write(os.path.join(inside, *entry.split("/")), entry)
        return path

    def kept_scores(self) -> int:
        """譜庫裡有幾份譜，內容都在這台電腦上"""
        core = self.catalogs.core
        return sum(bool(row["md5"] and core.score_path(row["md5"])) for row in core._state.rows["分譜"].values())

    def can_import(self, window, words: str = "匯入譜庫") -> bool:
        """「匯入譜庫」按不按得下去"""
        return self.button(window, words).isEnabled()

    def said(self, window, words: str):
        """等下方說這句"""
        self.wait_for(lambda: words in self.words_on(window), f"說「{words}」")

    def seasons(self, folder: str = "四季") -> str:
        """四個樂章的資料夾，每個一份總譜一份梆笛"""
        return self.folder(folder, *(f"{season}/{name}.pdf" for season in SEASONS for name in ("總譜", "梆笛")))


class TestNamesakes(ImportCase):
    """譜庫已有同名的"""

    def test_nothing_is_picked_and_it_cannot_be_imported_before_picking(self):
        self.stock("望春風", "鄧雨賢", "梆笛", "二胡")
        window = self.opened(self.folder("新的", "望春風-梆笛.pdf", "望春風-琵琶.pdf"))
        self.assertEqual(self.options(window), [
            (False, "就是鄧雨賢的「望春風」，換成修正過的譜", "換 1 份，多 1 份，總譜、二胡留著原本的譜"),
            (False, "就是鄧雨賢的「望春風」，另一個版本", "兩份都留著，各有名字"), (False, "不是，只是同名", "作曲家或編曲不同"),
        ])
        self.assertFalse(self.can_import(window))
        self.pick(window, "換成修正過的譜")
        self.assertEqual([option[0] for option in self.options(window)], [True, False, False])
        self.accept(window)
        self.assertEqual(self.rows_of(window, "曲目"), [["望春風", "鄧雨賢"]])
        self.assertEqual([row[1] for row in self.rows_of(window, "樂器表") if row[0].isdigit()], ["梆笛", "琵琶", "二胡"])
        self.assertEqual([entry.name for entry in self.catalogs.core.thrown], ["梆笛"], "舊的在以前的譜")
        self.catalogs.core.undo()
        self.wait_for(lambda: "琵琶" not in str(self.rows_of(window, "樂器表")), "復原")
        self.assertEqual([row[1] for row in self.rows_of(window, "樂器表") if row[0].isdigit()], ["梆笛", "二胡"])

    def test_it_says_which_combined_score_is_replaced(self):
        """上下兩份的合併譜，只補下半"""
        parts = [self.folder("舊", "春江花月夜-上半.pdf", "春江花月夜-下半.pdf"), self.folder("新", "春江花月夜-下半.pdf", "附錄.pdf")]
        paths = [os.path.join(parts[0], name) for name in ("春江花月夜-上半.pdf", "春江花月夜-下半.pdf")]
        self.open_core().import_piece(PieceImport("春江花月夜", "", "", (), combined=tuple(paths)))
        window = self.opened(parts[1])
        for name in ("春江花月夜-下半.pdf", "附錄.pdf"):
            self._window_draft(window).set_kind(next(
                file for file in self._window_draft(window).files if file.name == name), FileKind.COMBINED)
        self.fill(window, "曲名", "春江花月夜")
        self.assertEqual(self.options(window)[0][2], "換掉合併譜「春江花月夜-下半.pdf」，多 1 份合併譜")

    def test_what_a_suite_keeps_is_told_by_movement(self):
        """好幾個樂章都留著二胡：不寫成「二胡、二胡」"""
        self.stock("四季", "彭修文", "梆笛", "二胡", movements=SEASONS)
        window = self.opened(self.folder("四季", "春/梆笛.pdf", "春/二胡.pdf", "春/總譜.pdf", "夏/梆笛.pdf", "秋/梆笛.pdf"))
        self.assertEqual(self.options(window)[0][2], "換 5 份，Ⅱ 夏、Ⅲ 秋有 4 份留著原本的譜")

    def test_another_edition_needs_both_names(self):
        self.stock("望春風", "鄧雨賢", "梆笛")
        window = self.opened(self.folder("新的", "望春風-梆笛.pdf"))
        self.pick(window, "另一個版本")
        self.assertFalse(self.can_import(window))
        self.fill(window, "這份叫什麼", "社團打的")
        self.assertFalse(self.can_import(window))
        self.fill(window, "原本那份叫什麼", "社團打的")
        self.assertIn("跟別的版本同名", self.words_on(window))
        self.assertFalse(self.can_import(window))
        self.fill(window, "原本那份叫什麼", "手抄譜")
        self.accept(window)
        core = self.catalogs.core
        self.assertEqual(core.view.piece(core.view.pieces[0].id).editions, 2)
        self.assertEqual({row["edition_label"] for row in core._state.rows["版本"].values()}, {"手抄譜", "社團打的"})

    def test_only_the_same_title_needs_a_composer_or_an_arranger(self):
        self.stock("望春風", "鄧雨賢", "梆笛")
        window = self.opened(self.folder("新的", "望春風-梆笛.pdf"))
        self.pick(window, "不是，只是同名")
        self.assertFalse(self.can_import(window))
        self.fill(window, "作曲家", "鄧雨賢")
        self.assertEqual(self.field(window, "作曲").text(), "鄧雨賢", "上面那一格是同一件事")
        self.assertIn("譜庫已經有一樣的「望春風」", self.words_on(window))
        self.fill(window, "編曲者", "關迺忠")
        self.accept(window)
        self.assertEqual(self.rows_of(window, "曲目"), [["望春風", "鄧雨賢"], ["望春風", "鄧雨賢", "缺 1"]])

    def test_two_composers_which_one_is_asked_first(self):
        """盧亮輝與彭修文的《四季》"""
        for composer in ("盧亮輝", "彭修文"):
            self.stock("四季", composer, "梆笛", movements=("春之晨", "夏之夜") if composer == "彭修文" else ("",))
        spring = os.path.join(self.seasons(), "春")
        window = self.opened(spring)
        self.fill(window, "曲名", "四季")
        self.fill(window, "樂章", "春")
        self.assertEqual(self.options(window), [
            (False, "盧亮輝的「四季」", "譜庫已經有"), (False, "彭修文的「四季」", "譜庫已經有"), (False, "都不是", "同名的另一首"),
        ])
        self.assertFalse(self.can_import(window))
        self.pick(window, "彭修文的")
        self.assertEqual(self.field(window, "作曲").text(), "彭修文")
        self.assertEqual(self.options(window)[0], (False, "就是彭修文的「四季 Ⅰ 春之晨」，換成修正過的譜", "換 2 份"))
        self.assertFalse(self.can_import(window))
        self.fill(window, "作曲", "")
        self.assertEqual(len(self.options(window)), 3, "清掉作曲家就回到問哪一位的")
        self.assertEqual(self.options(window)[2][1], "都不是")
        self.pick(window, "彭修文的")
        self.pick(window, "換成修正過的譜")
        self.accept(window)
        self.assertEqual(len(self.rows_of(window, "曲目")), 2)

    def test_a_composer_that_was_filled_in_goes_away_with_the_title(self):
        """說了是彭修文的那一首，又改成別的曲名：自動填的作曲家不算了，畫面上的那一格也是；人打的留著"""
        for composer in ("盧亮輝", "彭修文"):
            self.stock("四季", composer, "梆笛")
        for typed in ("", "民間樂曲"):
            with self.subTest(typed):
                window = self.opened(self.folder(f"四季{typed}", "四季-梆笛.pdf"))
                self.fill(window, "作曲", typed)
                self.pick(window, "彭修文的")
                self.assertEqual(self.field(window, "作曲").text(), "彭修文")
                self.fill(window, "曲名", f"春江花月夜{typed}")
                self.assertEqual(self.field(window, "作曲").text(), typed)
                self.accept(window)
                self.assertIn(typed, [each.composer for each in self.catalogs.core.view.pieces if each.title.startswith("春江花月夜")])

    def test_one_added_before_its_scores_is_filled_without_asking(self):
        window = self.open_window()
        self.click(window, "匯入")
        self.pick_from_menu("還沒有譜，先建曲目")
        self.assertIn("先建曲目", self.words_on(window))
        self.assertFalse(self.can_import(window, "建立"))
        self.fill(window, "曲名", "彝族舞曲")
        self.fill(window, "作曲", "王惠然")
        self.click(window, "建立")
        self.said(window, "建好了「彝族舞曲」")
        self.assertEqual(self.rows_of(window, "曲目"), [["彝族舞曲", "王惠然"]])
        self.drop(window, self.folder("彝族舞曲", "彝族舞曲-琵琶.pdf", "彝族舞曲-總譜.pdf"))
        self.wait_for_import_page(window)
        self.assertIn("會放進王惠然的「彝族舞曲」，那一首還沒有譜", self.words_on(window))
        self.accept(window)
        self.assertEqual(self.rows_of(window, "曲目"), [["彝族舞曲", "王惠然"]])
        self.assertEqual(self.rows_of(window, "樂器表")[-1][:2], ["1", "琵琶"])

    def test_one_already_there_cannot_be_added_again(self):
        self.stock("望春風", "鄧雨賢", "梆笛")
        window = self.open_window()
        self.click(window, "匯入")
        self.pick_from_menu("還沒有譜，先建曲目")
        self.fill(window, "曲名", "望春風")
        self.assertIn("譜庫已經有一樣的「望春風」", self.words_on(window))
        self.assertFalse(self.can_import(window, "建立"))
        for name, words in (("作曲", "別人"), ("編曲者", "關迺忠")):
            self.fill(window, name, words)
            self.assertTrue(self.can_import(window, "建立"))
            self.fill(window, name, "")
            self.assertFalse(self.can_import(window, "建立"))
        self.click(window, "取消")
        self.assertEqual(len(self.rows_of(window, "曲目")), 1)

    def test_a_similar_title_is_only_mentioned(self):
        self.stock("漁舟唱晚", "", "高胡")
        window = self.opened(self.folder("漁舟唱晚新編", "漁舟唱晚新編-高胡.pdf"))
        self.assertEqual(self.field(window, "曲名").text(), "漁舟唱晚新編")
        self.assertIn("譜庫有「漁舟唱晚」，曲名不同，會是另一首", self.words_on(window))
        self.accept(window)
        self.assertEqual([row[0] for row in self.rows_of(window, "曲目")], ["漁舟唱晚", "漁舟唱晚新編"])

    def test_someone_elses_piece_of_the_same_title_is_mentioned_by_composer(self):
        """譜庫先建了別人的同名曲目：曲名一樣，不說「曲名不同」，說是哪一位的"""
        self.open_core().create_piece("陽關三疊", "王震亞")
        window = self.opened(self.folder("陽關三疊", "陽關三疊-琵琶.pdf"))
        self.fill(window, "作曲", "黎英海")
        self.assertIn("譜庫有王震亞的「陽關三疊」，會是同名的另一首", self.words_on(window))

    def test_the_option_changes_while_it_is_being_pressed(self):
        """按下去之後譜庫的版本變了，同一個地方已經是別的選項：放開不算"""
        piece_id = self.stock("望春風", "鄧雨賢", "梆笛")
        window = self.opened(self.folder("新的", "望春風-梆笛.pdf"))
        core, options = self.catalogs.core, self.drawn_list(window, QUESTION)

        def another_edition():
            """別處加了一個版本，「另一個版本」往下移了一列"""
            core._change(lambda edits: edits.add("版本", {"piece_id": piece_id, "edition_label": "甲"}))
        self.hold(options, self.place_in(options, "就是鄧雨賢的「望春風」，另一個版本"), another_edition)
        self.assertEqual([option[0] for option in self.options(window)], [False] * 4)
        self.assertFalse(self.can_import(window))

    def test_what_was_picked_is_gone_by_the_time_it_is_imported(self):
        """選好之後那一首在別處刪掉了：停下來說，再選一次才放，不會自己變成匯入新的一首"""
        piece_id = self.stock("望春風", "鄧雨賢", "梆笛")
        window = self.opened(self.folder("新的", "望春風-梆笛.pdf"))
        self.pick(window, "換成修正過的譜")
        self.catalogs.core.remove_piece(piece_id)
        self.said(window, "譜庫的「望春風」剛剛變了，再選一次")
        self.assertFalse(self.can_import(window))
        self.assertEqual(self.options(window), [(False, "當成新的一首", "選過的那一首已經不在譜庫")])
        self.pick(window, "當成新的一首")
        self.accept(window)
        self.assertEqual(self.rows_of(window, "曲目"), [["望春風", "作曲家未填", "缺 1"]])

    def test_what_was_picked_is_renamed_elsewhere(self):
        """選好之後別處改了它的曲名：還是那一首，寫出新的名稱"""
        piece_id = self.stock("望春風", "鄧雨賢", "梆笛")
        window = self.opened(self.folder("新的", "望春風-梆笛.pdf"))
        self.pick(window, "換成修正過的譜")
        self.catalogs.core.set_info(piece_id, "", "", InfoField.TITLE, "望春風（新編）")
        self.wait_for(lambda: "新編" in str(self.options(window)), "寫出新的名稱")
        self.assertEqual(self.options(window)[0][:2], (True, "就是鄧雨賢的「望春風（新編）」，換成修正過的譜"))
        self.accept(window)
        self.assertEqual(self.rows_of(window, "曲目"), [["望春風（新編）", "鄧雨賢"]])

    def test_the_answer_changes_while_the_button_is_being_pressed(self):
        """按下「匯入譜庫」之後先建的那一首不見了：放開不會匯入成新的一首"""
        piece_id = self.open_core().create_piece("望春風", "鄧雨賢")
        window = self.opened(self.folder("新的", "望春風-梆笛.pdf"))
        self.assertIn("會放進鄧雨賢的「望春風」，那一首還沒有譜", self.words_on(window))
        button = self.button(window, "匯入譜庫")
        QTest.mousePress(button, Qt.LeftButton)
        self.catalogs.core.remove_piece(piece_id)
        self.wait_for(lambda: "會放進" not in str(self.words_on(window)), "重新看過")
        QTest.mouseRelease(button, Qt.LeftButton)
        QTest.qWait(50)
        self.assertEqual(len(self.catalogs.core.view.pieces), 0)
        self.assertIn("譜庫的「望春風」剛剛變了，再選一次", self.words_on(window))
        self.assertTrue(self.can_import(window))

    def test_it_is_imported_only_once(self):
        """選好了按匯入，還沒放好時又按：按鈕寫匯入中、按不下去，只放一次"""
        for way, names, editions in (("換成修正過的譜", (), 1), ("另一個版本", ("社團打的", "手抄譜"), 2)):
            with self.subTest(way):
                self.setUp()
                self.stock("望春風", "鄧雨賢", "梆笛")
                self.files = SlowCopies()
                self.addCleanup(self.files.release)
                window = self.opened(self.folder("新的", "望春風-梆笛.pdf"))
                self.pick(window, way)
                for field, name in zip(("這份叫什麼", "原本那份叫什麼"), names):
                    self.fill(window, field, name)
                core, turns = self.catalogs.core, self.catalogs.core.turns
                self.click(window, "匯入譜庫")
                self.assertTrue(self.files.waiting.wait(30))
                self.assertFalse(self.can_import(window, "匯入中"))
                self.assertEqual([option[1] for option in self.options(window) if option[0]], [f"就是鄧雨賢的「望春風」，{way}"], "選的還看得到")
                self.click(window, "匯入中")
                self.files.release()
                self.said(window, "匯入了「望春風」")
                self.assertEqual((core.turns, core.view.piece(core.view.pieces[0].id).editions), (turns + 1, editions))

    def test_the_new_edition_is_opened(self):
        """匯入成另一個版本之後，打開的是新的那一個，不是使用中的"""
        self.stock("望春風", "鄧雨賢", "梆笛")
        window = self.opened(self.folder("新的", "望春風-琵琶.pdf"))
        self.pick(window, "另一個版本")
        self.fill(window, "這份叫什麼", "社團打的")
        self.fill(window, "原本那份叫什麼", "手抄譜")
        self.accept(window)
        self.assertEqual([row[1] for row in self.rows_of(window, "樂器表") if row[0].isdigit()], ["琵琶"])

    def test_the_keyboard_outline_stays_after_answering(self):
        """用鍵盤說了是哪一位的，換成別的選項之後外框還在"""
        for composer in ("盧亮輝", "彭修文"):
            self.stock("四季", composer, "梆笛")
        window = self.opened(self.folder("四季", "四季-梆笛.pdf"))
        options = self.drawn_list(window, QUESTION)
        self.field(window, "樂章").setFocus()
        self.press(window, Qt.Key_Tab, Qt.Key_Down, Qt.Key_Space)
        self.assertIn("就是彭修文的", self.options(window)[0][1])
        self.assertEqual((self.app.focusWidget(), options.outlined_row()), (options, 0))

    def test_every_option_can_be_reached_in_a_short_window(self):
        """版本很多、視窗很矮：選項自己捲，檔案的清單也還看得到"""
        piece_id = self.stock("望春風", "鄧雨賢", "梆笛")
        for number in range(8):
            self.open_core()._change(lambda edits: edits.add("版本", {"piece_id": piece_id, "edition_label": f"第 {number} 版"}))
        window = self.opened(self.folder("新的", "望春風-梆笛.pdf"))
        window.resize(900, 640)
        QTest.qWait(50)
        options = self.drawn_list(window, QUESTION)
        bottom = options.mapTo(window, options.rect().bottomLeft()).y()
        self.assertLess(bottom, 600)
        options.setFocus()
        self.press(window, Qt.Key_End, Qt.Key_Space)
        self.assertEqual([option[1] for option in self.options(window) if option[0]], ["不是，只是同名"])
        self.assertTrue(options.viewport().rect().contains(options.visualItemRect(options.item(options.count() - 1)).topLeft()))
        composer = self.field(window, "作曲家")
        self.assertTrue(options.viewport().rect().contains(composer.geometry()), "要打的字也看得到")

    def test_the_keyboard_can_answer(self):
        self.stock("望春風", "鄧雨賢", "梆笛")
        window = self.opened(self.folder("新的", "望春風-梆笛.pdf"))
        self.press(window, Qt.Key_Tab, Qt.Key_Tab, Qt.Key_Tab, Qt.Key_Down, Qt.Key_Space)
        self.assertEqual([option[0] for option in self.options(window)], [False, True, False])
        self.assertIs(self.app.focusWidget(), self.field(window, "這份叫什麼"), "選了就接著打名稱")


class TestSuites(ImportCase):
    """整套樂章，與一次好幾首"""

    def test_a_whole_suite_goes_in_at_once_and_comes_out_at_once(self):
        window = self.opened(self.seasons())
        self.assertIn("第 1 個樂章，共 4 個", self.words_on(window))
        self.assertTrue(self.button(window, "是同一首的樂章").isChecked())
        self.assertEqual([row[0] for row in self.rows_of(window, "曲目")], ["四季 Ⅰ 春", "四季 Ⅱ 夏", "四季 Ⅲ 秋", "四季 Ⅳ 冬"])
        self.assertEqual(self.field(window, "樂章").text(), "Ⅰ 春")
        self.fill(window, "作曲", "盧亮輝")
        self.click_words(window, "曲目", "四季 Ⅲ 秋")
        self.assertIn("第 3 個樂章，共 4 個", self.words_on(window))
        self.assertEqual(self.field(window, "作曲").text(), "盧亮輝", "作曲家填一次整套都填")
        self.click(window, "匯入整套")
        self.said(window, "匯入了「四季」的 4 個樂章")
        self.assertEqual(self.rows_of(window, "曲目"), [["四季", "盧亮輝　4 個樂章"]])
        self.catalogs.core.undo()
        self.wait_for(lambda: not self.rows_of(window, "曲目"), "一次全部拿掉")

    def test_one_answer_for_every_movement(self):
        self.stock("四季", "彭修文", "梆笛", movements=("春之晨", "夏之夜", "秋之歌"))
        window = self.opened(self.seasons())
        self.assertEqual(self.options(window)[0], (False, "就是彭修文的「四季」，換成修正過的譜", "換 6 份，多 2 份"))
        self.assertFalse(self.can_import(window, "匯入整套"))
        self.click_words(window, "曲目", "四季 Ⅱ 夏")
        self.pick(window, "換成修正過的譜")
        self.click(window, "匯入整套")
        self.said(window, "匯入了「四季」的 4 個樂章")
        self.assertEqual(self.rows_of(window, "曲目"), [["四季", "彭修文　4 個樂章"]])

    def test_a_movement_to_look_at_is_marked(self):
        """別的樂章有看不出聲部的，不必一個一個點開來找"""
        folder = self.folder("四季", "春/梆笛.pdf", "春/二胡.pdf", "夏/01.pdf", "夏/梆笛.pdf", "夏/二胡.pdf")
        window = self.opened(folder)
        self.assertIn("其他樂章有 1 份要看一下", self.words_on(window))
        self.assertEqual(self.rows_of(window, "曲目")[1], ["四季 Ⅱ 夏", "還沒匯入", "1 份要看"])

    def test_not_a_suite_after_all(self):
        """關掉「是同一首的樂章」：各自一首，一首一首匯入，放好一首接著看下一首"""
        window = self.opened(self.seasons())
        self.click(window, "是同一首的樂章")
        self.assertEqual([row[0] for row in self.rows_of(window, "曲目")], list(SEASONS))
        self.assertIn("第 1 首，共 4 首", self.words_on(window))
        self.click(window, "匯入這首")
        self.said(window, "匯入了「春」")
        self.assertEqual((self.field(window, "曲名").text(), self.rows_of(window, "曲目")[-1]), ("夏", ["春", "作曲家未填"]))
        self.click(window, "取消")
        self.assertEqual(self.field(window, "曲名").text(), "秋")
        self.click(window, "2 首都這樣放")
        self.said(window, "匯入了 2 首")
        self.assertEqual(len(self.rows_of(window, "曲目")), 3)

    def test_several_pieces_leave_the_ones_that_need_an_answer(self):
        """好幾首一起放：要另外選的留在匯入頁"""
        self.stock("月兒高", "", "琵琶")
        window = self.opened(self.folder("音樂會", "1 望春風/望春風-梆笛.pdf", "2 月兒高/月兒高-琵琶.pdf", "3 將軍令/將軍令-嗩吶.pdf"))
        self.assertFalse([each for each in self.words_on(window) if each.startswith("就是")])
        self.click(window, "2 首都這樣放")
        self.said(window, "匯入了 2 首")
        self.assertEqual(self.field(window, "曲名").text(), "月兒高")
        self.assertEqual(self.options(window)[0][1], "就是沒寫作曲家的「月兒高」，換成修正過的譜")

    def test_cancelling_a_suite_cancels_all_of_it_and_can_be_undone(self):
        """整套都拿掉；按「復原」回來，改到一半的都還在，解開的壓縮檔也還在"""
        path = self.archive("四季.zip", *(f"{season}/{season}-梆笛.pdf" for season in SEASONS))
        window = self.opened(path)
        self.fill(window, "作曲", "彭修文")
        self.click(window, "取消")
        self.assertEqual(self.rows_of(window, "曲目"), [])
        self.assertIn("不匯入「四季」了", self.words_on(window))
        self.click(window._toast, "復原")
        self.assertEqual(len(self.rows_of(window, "曲目")), 4)
        self.assertEqual(self.field(window, "作曲").text(), "彭修文")
        self.click(window, "匯入整套")
        self.said(window, "匯入了「四季」的 4 個樂章")
        self.assertEqual(self.kept_scores(), 4)

    def test_a_movement_without_scores_is_named_and_can_be_left_out(self):
        """夏只有一份打不開的：清單標出來、警示寫是哪個樂章，只拿掉它就放得進去"""
        folder = self.folder("四季", *(f"{season}/梆笛.pdf" for season in SEASONS))
        with open(os.path.join(folder, "夏", "梆笛.pdf"), "wb") as f:
            f.write(b"broken")
        window = self.opened(folder)
        self.assertIn("Ⅱ 夏沒有可以放的譜", str(self.words_on(window)))
        self.assertEqual([row[-1] for row in self.rows_of(window, "曲目")], ["還沒匯入", "沒有譜", "還沒匯入", "還沒匯入"])
        self.assertFalse(self.can_import(window, "匯入整套"))
        self.click_words(window, "曲目", "四季 Ⅱ 夏")
        self.click(window, "不要這個樂章")
        self.assertIn("不匯入「四季 Ⅱ 夏」了", self.words_on(window))
        self.assertTrue(self.can_import(window, "匯入整套"))
        self.click(window._toast, "復原")
        self.assertEqual(len(self.rows_of(window, "曲目")), 4)
        self.assertFalse(self.can_import(window, "匯入整套"))

    def test_score_and_parts_in_their_own_folders(self):
        """認得出總譜，看得出在哪個子資料夾"""
        window = self.opened(self.folder("下載", "總譜/春江花月夜.pdf", "分譜/梆笛.pdf"))
        self.assertEqual(self.field(window, "曲名").text(), "春江花月夜")
        self.assertEqual([row[:3] for row in self.rows_of(window, "譜")], [
            ["總", "總譜", "總譜/春江花月夜.pdf　1 頁"], ["1", "梆笛", "分譜/梆笛.pdf　1 頁"],
        ])


class TestArchives(ImportCase):
    """壓縮檔"""

    def test_it_is_read_like_a_folder_and_leaves_nothing_behind(self):
        path = shutil.make_archive(os.path.join(self.outside, "四季"), "zip", os.path.dirname(self.seasons("壓/四季")), "四季")
        window = self.opened(path)
        self.assertEqual([row[0] for row in self.rows_of(window, "曲目")], ["四季 Ⅰ 春", "四季 Ⅱ 夏", "四季 Ⅲ 秋", "四季 Ⅳ 冬"])
        self.click(window, "匯入整套")
        self.said(window, "匯入了「四季」的 4 個樂章")
        unpacked = [name for folder, _inside, names in os.walk(os.path.dirname(self.outside)) if "unpacked" in folder for name in names]
        self.assertEqual(unpacked, [])
        self.assertTrue(os.path.isfile(path))

    def test_the_one_that_cannot_be_used_is_named(self):
        bad = os.path.join(self.outside, "秋.zip")
        with open(bad, "wb") as f:
            f.write(b"PK")
        window = self.opened(bad, self.folder("望春風", "望春風-梆笛.pdf"))
        self.assertIn("「秋.zip」壞掉了，沒有讀進來", self.words_on(window))
        self.assertEqual(self.field(window, "曲名").text(), "望春風")
        self.click(window, "取消")
        self.assertNotIn("「秋.zip」壞掉了，沒有讀進來", self.words_on(window))
        self.drop(window, bad)
        self.said(window, "「秋.zip」壞掉了，沒有讀進來")


class TestWhileReading(ImportCase):
    """讀檔要一下子，人這段時間在做別的"""

    def setUp(self):
        super().setUp()
        self.gate = threading.Event()
        self.addCleanup(self.gate.set)
        real = import_reader.probe_pdf

        def held(path: str):
            """等測試放行才讀"""
            self.gate.wait(20)
            return real(path)
        patcher = mock.patch.object(import_reader, "probe_pdf", held)
        patcher.start()
        self.addCleanup(patcher.stop)

    def finish(self, window):
        """放行，等讀完"""
        self.gate.set()
        self.wait_for(lambda: "讀檔中" not in str(self.words_on(window)) and not window._catalog._task, "讀完")

    def test_what_is_being_typed_does_not_go_into_another_piece(self):
        """讀的時候人在搜尋：讀好了不換頁，在上方說，按了才過去"""
        self.stock("月兒高", "", "琵琶")
        window = self.open_window()
        self.drop(window, self.folder("新的", "望春風-梆笛.pdf", "望春風-二胡.pdf"))
        search = self.field(window, "找曲目")
        search.setFocus()
        self.type_words(search, "月")
        self.finish(window)
        self.type_words(search, "兒")
        self.assertEqual((search.text(), self.app.focusWidget()), ("月兒", search))
        self.assertIn("「望春風」讀好了", self.words_on(window))
        self.assertNotIn("匯入譜庫", self.words_on(window))
        window.go(Place.SETTINGS)
        self.click(window, "去看")
        self.assertEqual(self.field(window, "曲名").text(), "望春風")
        self.assertNotIn("「望春風」讀好了", self.words_on(window))

    def test_it_tells_how_far_it_is_and_can_be_stopped(self):
        window = self.open_window()
        self.drop(window, self.folder("新的", *(f"望春風-二胡 {number}.pdf" for number in range(1, 6))))
        self.said(window, "正在讀第 1 份，共 5 份")
        window.go(Place.SETTINGS)
        self.assertIn("正在讀第 1 份，共 5 份", self.words_on(window), "換頁也看得到")
        self.click(window, "停下來")
        self.gate.set()
        self.said(window, "停下來了，沒有放進來")
        self.assertNotIn("正在讀第 1 份，共 5 份", self.words_on(window))
        window.go(Place.CATALOG)
        self.assertEqual(self.rows_of(window, "曲目"), [])

    def test_it_tells_how_far_an_archive_is_unpacked(self):
        """只放進一份壓縮檔：解開才花時間，也寫得出第幾份"""
        path, gate, files = self.archive("四季.zip", "春/四季-梆笛.pdf", "夏/四季-梆笛.pdf"), self.gate, self.files

        def held(target, source):
            """等測試放行才解"""
            gate.wait(20)
            return FileService.write_stream(files, target, source)
        with mock.patch.object(files, "write_stream", held):
            window = self.open_window()
            self.drop(window, path)
            self.said(window, "正在解開第 1 份，共 2 份")
            self.finish(window)
        self.assertEqual(self.field(window, "曲名").text(), "四季")

    def test_cancelling_another_piece_leaves_the_archive_being_read(self):
        """讀壓縮檔時取消別首：正在解開的那一份不會被刪掉"""
        self.gate.set()
        window = self.opened(self.folder("月兒高", "月兒高-琵琶.pdf"))
        self.gate.clear()
        self.drop(window, self.archive("四季.zip", "春/四季-梆笛.pdf", "夏/四季-梆笛.pdf"))
        self.wait_for(lambda: os.path.isdir(self.unpacked()) and len(os.listdir(self.unpacked())) == 1, "解開了")
        self.click(window, "取消")
        self.finish(window)
        self.click(window, "去看")
        self.click(window, "匯入整套")
        self.said(window, "匯入了「四季」的 2 個樂章")
        self.assertEqual(self.kept_scores(), 2)

    def unpacked(self) -> str:
        """壓縮檔解到哪裡"""
        return self.catalogs.core._archives._folder


class TestDroppedOnTheImportPage(ImportCase):
    """匯入頁開著時再拖進來"""

    def test_only_loose_files_join_the_piece_being_looked_at(self):
        more = self.folder("另外的", "望春風-二胡.pdf", "望春風-琵琶.pdf")
        loose = [os.path.join(more, name) for name in sorted(os.listdir(more))]
        window = self.opened(self.folder("新的", "望春風-梆笛.pdf"))
        self.drop(window, *loose)
        self.said(window, "加進 2 份")
        self.assertEqual(len(self.rows_of(window, "曲目")), 1)

    def test_several_pieces_become_a_batch_of_their_own(self):
        window = self.opened(self.folder("新的", "望春風-梆笛.pdf"))
        self.drop(window, self.seasons())
        self.wait_for(lambda: len(self.rows_of(window, "曲目")) == 5, "另開一批")
        self.assertEqual(self.field(window, "曲名").text(), "四季")
        self.click_words(window, "曲目", "望春風")
        self.assertEqual(len(self.rows_of(window, "譜")), 1, "正在看的那首沒有多")

    def test_another_piece_does_not_join(self):
        window = self.opened(self.folder("新的", "望春風-梆笛.pdf"))
        self.drop(window, self.folder("月兒高", "月兒高-琵琶.pdf"))
        self.wait_for(lambda: len(self.rows_of(window, "曲目")) == 2, "另開一首")
        self.assertEqual(self.field(window, "曲名").text(), "月兒高")

    def test_adding_a_piece_twice_goes_back_to_the_empty_one(self):
        """連按「先建曲目」不會疊出好幾列；清單是空的，按 Tab 不停在那裡"""
        window = self.open_window()
        for _time in range(3):
            self.click(window, "匯入")
            self.pick_from_menu("還沒有譜，先建曲目")
        self.assertEqual(len(self.rows_of(window, "曲目")), 1)
        self.fill(window, "曲名", "彝族舞曲")
        self.field(window, "編曲者").setFocus()
        self.press(window, Qt.Key_Tab)
        self.assertEqual(self.app.focusWidget(), self.button(window, "取消"))


class TestLayout(ImportCase):
    """各種寬度下對齊、不截字、不重疊；鍵盤碰得到每一個能按的"""

    def each_page(self):
        """每種語言，匯入頁的每一種樣子"""
        long = "神遊浯州醉金城"
        self.stock(long, "名字很長的作曲家、另一位名字也很長的作曲家與編曲者", "梆笛", "竹笛Ⅰ兼口笛與簫、壎，第二樂章起換新笛", "二胡", "琵琶", "高胡")
        for composer in ("盧亮輝", "彭修文"):
            self.stock("四季", composer, "梆笛", movements=SEASONS)
        window = self.open_window()
        for language in ("zh_TW", "en"):
            window.go(Place.SETTINGS)
            self.choose(window, "介面語言" if get_locale() == "zh_TW" else "Language", language)
            window.go(Place.CATALOG)
            self.drop(window, self.folder("新的", "總譜/一份.pdf", "分譜/梆笛.pdf", "分譜/中胡.pdf"))
            self.wait_for(lambda: t("import.field.composer") in self.words_on(window), "匯入頁")
            self.fill(window, t("import.field.title"), long)
            question = self.drawn_list(window, t("import.question"))
            yield window, language, "要問的"
            for row, page in ((1, "另一個版本"), (2, "只是同名")):
                rect = question.visualItemRect(question.item(row))
                QTest.mouseClick(question.viewport(), Qt.LeftButton, pos=QPoint(60, rect.top() + 12))
                yield window, language, page
            self.click(window, t("import.cancel"))
            self.drop(window, self.seasons())
            self.wait_for(lambda: t("import.place.suite", place=1, count=4) in self.words_on(window), "整套")
            yield window, language, "是哪一位的"
            self.click(window, t("import.suite"))
            yield window, language, "各自一首"
            self.click(window, t("import.suite"))
            self.click(window, t("import.cancel"))
            self.click(window, t("import.title"))
            self.pick_from_menu(t("import.blank"))
            yield window, language, "先建曲目"
            self.click(window, t("import.cancel"))

    def test_every_page_is_tidy_at_every_width(self):
        for window, language, page in self.each_page():
            with self.subTest(language=language, page=page):
                self.assertEqual(layout_problems(window.centralWidget()), [])

    def test_the_keyboard_reaches_everything_that_can_be_pressed(self):
        for window, language, page in self.each_page():
            with self.subTest(language=language, page=page):
                self.assertEqual(out_of_keyboard_reach(window), [])


class TestPlaceBreaks(ImportCase):
    """「第幾個樂章」與它的開關在標題列放不下時換到下一排：量的是剛好換排的那一點，不靠哪一種字型的字剛好多長"""

    # 字拉寬到百分之幾
    STRETCHES = (100, 115, 130)
    # 小螢幕上視窗可以比 900 窄：字窄的電腦也量得到換排的那一點
    SMALL, WIDEST = QRect(0, 0, 700, 700), WIDTHS[-1]

    def opened_at_seasons(self):
        """在小螢幕上拖進四個樂章，停在第一個"""
        window = self.open_window(self.SMALL)
        self.drop(window, self.seasons())
        self.wait_for_import_page(window)
        return window

    def speak(self, window, language: str):
        """到設定換介面語言，再回到匯入頁；視窗大小不變"""
        if get_locale() != language:
            window.go(Place.SETTINGS)
            self.choose(window, t("settings.language"), language)
            window.go(Place.CATALOG)

    def is_below(self, window) -> bool:
        """「第幾個樂章」在標題列的下一排"""
        switch, cancel = (self.button(window, t(key)) for key in ("import.suite", "import.cancel"))
        return switch.mapTo(window, QPoint(0, 0)).y() > cancel.mapTo(window, QPoint(0, cancel.height())).y()

    def pull(self, window, *widths: int):
        """拉著視窗的邊經過這些寬度，中間來不及做別的"""
        for width in widths:
            window.resize(width, window.height())

    def seen_now(self, window) -> tuple:
        """這一刻畫出來的匯入頁：（問題，「第幾個樂章」在不在下一排）"""
        return problems_now(window.findChild(ImportPage)), self.is_below(window)

    def break_of(self, window) -> int:
        """換到下一排的最寬的寬度，再寬 1 就在標題列；拉得到的寬度裡沒有這一點時是 0"""
        def is_below_at(width: int) -> bool:
            """這個寬度排好之後"""
            self.pull(window, width)
            QTest.qWait(1)
            self.app.processEvents()
            return self.is_below(window)
        narrow, wide = window.minimumWidth(), self.WIDEST
        if not is_below_at(narrow) or is_below_at(wide):
            return 0
        while wide - narrow > 1:
            middle = (narrow + wide) // 2
            narrow, wide = (middle, wide) if is_below_at(middle) else (narrow, middle)
        return narrow

    def each_break(self, window):
        """每種語言、整套與各自一首、每一種字寬：剛好換排的那一點"""
        for language in ("zh_TW", "en"):
            self.speak(window, language)
            for page in ("整套", "各自一首"):
                found = 0
                for stretch in self.STRETCHES:
                    with wider_letters(window, stretch):
                        width = self.break_of(window)
                        if width:
                            found += 1
                            yield width, {"language": language, "page": page, "stretch": stretch}
                self.assertGreater(found, 0, f"{language}、{page}：沒有一種字寬量得到換排的那一點")
                self.click(window, t("import.suite"))

    def test_it_is_in_place_however_the_window_got_there(self):
        window = self.opened_at_seasons()
        for width, about in self.each_break(window):
            for path in (
                (self.WIDEST, width), (width + 1, width), (window.minimumWidth(), width + 1), (width, width + 1),
                (width, width + 1, width), (width + 1, width, width + 1),
            ):
                with self.subTest(path=path, **about):
                    self.pull(window, path[0])
                    QTest.qWait(1)
                    self.pull(window, *path[1:])
                    self.assertEqual(self.seen_now(window), ([], path[-1] == width))

    def test_it_is_in_place_after_the_letters_change(self):
        window = self.opened_at_seasons()
        for width, about in self.each_break(window):
            with self.subTest(width=width, **about):
                self.pull(window, width + 1)
                with wider_letters(window, about["stretch"] + 15):
                    self.app.processEvents()
                    self.assertEqual(self.seen_now(window), ([], True), "字變寬")
                self.app.processEvents()
                self.assertEqual(self.seen_now(window), ([], False), "字變回來")

    def test_it_is_in_place_after_the_language_changes(self):
        window = self.opened_at_seasons()
        self.speak(window, "en")
        width = self.break_of(window)
        self.assertGreater(width, 0)
        self.pull(window, width)
        for language, is_below in (("zh_TW", False), ("en", True), ("zh_TW", False)):
            with self.subTest(language=language):
                self.speak(window, language)
                self.app.processEvents()
                self.assertEqual(self.seen_now(window), ([], is_below))

    def test_the_keyboard_stays_on_the_switch(self):
        window = self.opened_at_seasons()
        self.speak(window, "en")
        width = self.break_of(window)
        self.assertGreater(width, 0)
        for there in (width, width + 1, width):
            switch = self.button(window, t("import.suite"))
            switch.setFocus(Qt.TabFocusReason)
            self.pull(window, there)
            QTest.qWait(1)
            self.assertEqual((self.app.focusWidget(), self.is_below(window)), (switch, there == width))


if __name__ == "__main__":
    unittest.main()
