# -*- coding: utf-8 -*-
"""
主視窗：把譜移到別首、從別首複製樂器表
"""
import os
import sys
import threading
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'src'))

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest

from core.catalog_cuts import add_combined
from core.locale import get_locale, set_locale, t
from core.models import Headcount
from core.piece_info import InfoField
from tests.catalog_core_case import add_places, read_as_one, score_folder
from tests.page_layout import layout_problems, out_of_keyboard_reach
from tests.synthetic_pdfs import numbered_pdf
from tests.test_library_window import LibraryTestCase
from tests.test_thrown_window import ThrownTestCase
from ui.app.other_piece_page import OtherPiecePage
from ui.app.parts import SearchField
from ui.app.score_pane import ScorePane
from ui.app.window import Place

SPRING, WIND = ("梆笛", "琵琶", "二胡 I", "二胡 II"), ("梆笛", "二胡 I", "二胡 II", "大提琴")


class OtherPieceTestCase(LibraryTestCase, ThrownTestCase):
    """「春江花月夜」裡放的其實是「望春風」的譜；望春風的二胡 2 缺譜，沒有琵琶。還有先建好、沒有譜的「雨夜花」，
    與兩個樂章、兩個版本的「四季」"""

    def setUp(self):
        super().setUp()
        core = self.open_core()
        ids = [core.import_piece(read_as_one(core, [score_folder(
            self.outside, title, f"00-{title}-總譜.pdf", *(f"0{number}-{title}-{voice}.pdf" for number, voice in enumerate(voices, 1)),
        )]).chosen()) for title, voices in (("春江花月夜", SPRING), ("望春風", WIND))]
        self.source, self.target = map(core.view.piece, ids)
        core.set_headcount(self.source.voices[1].part_id, Headcount(2, 4))
        core.drop_score(self.target.voices[2].part_id)
        self.empty = core.create_piece("雨夜花", "鄧雨賢")
        suite = core.import_piece(read_as_one(core, [score_folder(self.outside, "四季", "01-四季-梆笛.pdf")]).chosen())
        core._change(lambda edits: add_places(edits, suite))
        self.window = self.open_window()
        self.core, self.pane = self.catalogs.core, self.window.findChild(ScorePane)
        self.page = self.window.findChild(OtherPiecePage)
        self.open_piece("春江花月夜")

    def open_piece(self, title: str):
        """在曲目清單點一首"""
        self.click_words(self.window, "曲目", title)
        self.wait_until_drawn()

    def start_move(self, voice: str = "琵琶"):
        """點一個聲部，從「更多」打開「移到別首…」"""
        self.look_at(voice)
        self.open_menu()
        self.pick_from_menu("移到別首…")
        self.close_menus()
        self.assertTrue(self.page.isVisible())

    def choose_place(self, title: str, name: str = "曲目"):
        """在左邊挑一處"""
        self.click_words(self.page, name, title)

    def scores(self) -> dict:
        """右邊要移的每一份：聲部 → 右邊寫的"""
        return {row[0]: row[1] if len(row) > 1 else "" for row in ([w for w in row if w] for row in self.rows_of(self.page, "要移的譜"))}

    def told(self) -> str:
        """右邊最上面那句話"""
        return next(words for words in self.words_on(self.page) if words.startswith(("先在", "移到", "會放上", "「")))

    def accept_button(self):
        """右上那一顆"""
        return self.page._accept

    def shown_title(self) -> str:
        """現在打開的那一首，要回到樂器表與看譜"""
        self.assertFalse(self.page.isVisible())
        return self.window._catalog._voices.piece.full_title


class TestMove(OtherPieceTestCase):
    """移到別首"""

    def test_it_shows_what_happens_to_each_before_moving_them(self):
        self.start_move("琵琶")
        self.assertIn("把「春江花月夜」的譜移到別首", self.words_on(self.page))
        self.assertEqual(self.told(), "先在左邊挑要移到哪一首")
        self.assertFalse(self.accept_button().isEnabled())
        self.assertEqual(self.scores(), {"全部": "", "總譜": "1 頁", **{voice: "1 頁" for voice in SPRING}})
        self.choose_place("望春風")
        self.assertEqual((self.told(), self.accept_button().text()), ("移到「望春風」", "移 1 份"))
        self.assertEqual(self.scores()["琵琶"], "那首會多這個聲部")
        self.choose_place("全部", "要移的譜")
        self.assertEqual(self.scores(), {
            "全部": "", "總譜": "會換掉那首現在的", "梆笛": "會換掉那首現在的", "琵琶": "那首會多這個聲部",
            "二胡 I": "會換掉那首現在的", "二胡 II": "補上那首缺的",
        })
        self.assertEqual((self.told(), self.accept_button().text()), ("移到「望春風」，會換掉那首的 3 份", "移 5 份"))
        self.choose_place("梆笛", "要移的譜")
        self.assertEqual((self.scores()["梆笛"], self.told()), ("1 頁", "移到「望春風」，會換掉那首的 2 份"))
        self.click(self.page, "移 4 份")
        self.wait_until_drawn()
        self.assertEqual((self.shown_title(), self.said()), ("望春風", "4 份移到「望春風」了"))
        piece = self.core.view.piece(self.target.id)
        self.assertEqual([voice.name for voice in piece.voices if voice.missing], [])
        self.assertEqual([voice.name for voice in self.core.view.piece(self.source.id).voices if voice.missing], ["琵琶", "二胡 I", "二胡 II"])
        # 換掉的找得回來
        self.look_at("二胡 I")
        self.assertIn("以前的譜", self.open_menu())
        self.close_menus()
        # 復原一次，回到原本那首的那一份
        self.click(self.window._toast, "復原")
        self.assertEqual(self.shown_title(), "春江花月夜")
        self.assertEqual(self.window._catalog._voices.voice().name, "")
        for before in (self.source, self.target):
            now = self.core.view.piece(before.id)
            self.assertEqual([row.md5 for row in (now.score, *now.voices)], [
                "" if row is self.target.voices[2] else row.md5 for row in (before.score, *before.voices)
            ])

    def test_every_movement_and_edition_is_a_row_and_this_piece_is_not(self):
        self.start_move()
        self.assertEqual(self.rows_of(self.page, "曲目"), [
            ["四季", "作曲家未填　整首　沒有名稱的版本"], ["四季 Ⅰ 水鄉綠野", "作曲家未填　沒有名稱的版本"], ["四季 Ⅰ 水鄉綠野", "作曲家未填　手抄譜"],
            ["四季 Ⅱ 春雨", "作曲家未填　沒有名稱的版本"], ["四季 Ⅱ 春雨", "作曲家未填　手抄譜"], ["雨夜花", "鄧雨賢"], ["望春風", "作曲家未填"],
        ])
        field = self.page.findChild(SearchField)
        self.assertTrue(field.hasFocus() or self.window.focusWidget() is field)
        self.type_words(field, "春雨")
        self.assertEqual([title for title, _about in self.rows_of(self.page, "曲目")], ["四季 Ⅱ 春雨"] * 2)
        QTest.keyClick(field, Qt.Key_Down)
        QTest.keyClick(self.drawn_list(self.page, "曲目"), Qt.Key_Down)
        QTest.keyClick(self.drawn_list(self.page, "曲目"), Qt.Key_Return)
        self.assertEqual(self.told(), "移到「四季 Ⅱ 春雨（手抄譜）」")
        self.click(self.page, "移 1 份")
        self.assertEqual((self.shown_title(), self.said()), ("四季 Ⅱ 春雨", "1 份移到「四季 Ⅱ 春雨（手抄譜）」了"))
        self.assertEqual(self.window._catalog._voices.piece.edition, "手抄譜")
        self.assertEqual(self.window._catalog._voices.voice().name, "琵琶")

    def test_a_combined_score_not_cut_yet_can_be_moved(self):
        path = numbered_pdf(os.path.join(self.outside, "合奏譜.pdf"), "ALL", pages=3)
        md5 = self.core._store.keep(path).md5
        self.core._change(lambda edits: add_combined(edits, self.source.edition_id, "", md5, "合奏譜.pdf"))
        self.app.processEvents()
        self.start_move("合併譜")
        self.choose_place("望春風")
        self.assertEqual((self.scores()["合併譜"], self.told()), ("放進那首", "移到「望春風」"))
        self.click(self.page, "移 1 份")
        self.assertEqual(self.shown_title(), "望春風")
        self.assertEqual([row.md5 for row in self.core.view.piece(self.target.id).combined], [md5])
        self.assertEqual(self.core.view.piece(self.source.id).combined, ())
        self.assertTrue(self.window._catalog._voices.voice().is_combined)

    def test_cancelling_goes_back_and_the_keyboard_ticks_rows(self):
        self.start_move("梆笛")
        scores = self.drawn_list(self.page, "要移的譜")
        scores.setFocus()
        for key in (Qt.Key_Home, Qt.Key_Space):
            QTest.keyClick(scores, key)
        self.choose_place("雨夜花")
        self.assertEqual(self.accept_button().text(), "移 5 份")
        QTest.keyClick(scores, Qt.Key_Space)
        self.assertEqual((self.accept_button().text(), self.accept_button().isEnabled()), ("移過去", False))
        self.click(self.page, "取消")
        self.assertEqual(self.shown_title(), "春江花月夜")
        self.assertIs(self.window.focusWidget(), self.window._catalog._voices.rows)
        self.assertEqual(self.window._catalog._voices.voice().name, "梆笛")

    def test_what_changed_behind_before_letting_go_is_not_done(self):
        """按下與放開之間，那首改名、補上了、刪掉了，或這首換了譜：不移，寫的換成現在的"""
        def new_score() -> str:
            """另一份譜"""
            return self.new_score(f"behind{len(os.listdir(self.outside))}")
        behind = {
            "改名": lambda: self.core.set_info(*self.target.place, InfoField.TITLE, "望春風二"),
            "補上了": lambda: self.core.put_score(self.target.id, "", self.target.voices[2].part_id, new_score()),
            "換過了": lambda: self.core.put_score(self.target.id, "", self.target.voices[0].part_id, new_score()),
            "這首換了譜": lambda: self.core.put_score(self.source.id, "", self.source.voices[0].part_id, new_score()),
            "刪掉了": lambda: self.core.remove_piece(self.target.id),
        }
        for name, change in behind.items():
            with self.subTest(name):
                self.start_move("梆笛")
                self.choose_place("望春風")
                self.choose_place("全部", "要移的譜")
                before = self.core.turns
                self.hold_button(self.accept_button(), change)
                self.assertEqual(self.core.turns, before + 1, "只有背後的那一次")
                self.assertTrue(self.page.isVisible())
                self.assertIn(self.said(), ("剛剛在別處改過，再看一次", "已經不在這裡了"))
                self.core.undo()
                self.app.processEvents()
                self.click(self.page, "取消")
                self.look_at("總譜")

    def behind(self, change):
        """別的執行緒收進別台的改動，像背後讀到的那樣：譜庫已經換了，畫面還沒收到通知"""
        thread = threading.Thread(target=change)
        thread.start()
        thread.join()

    def test_what_the_page_has_not_heard_of_yet_is_not_done_either(self):
        """譜庫剛剛改了，畫面還沒重寫就按下去：做的一定要是畫面上寫的那一份，不一樣就不做，重寫好讓人再看一次"""
        missing, filled = self.target.voices[2], self.new_score("別台補上的")
        self.start_move("二胡 II")
        self.choose_place("望春風")
        self.assertEqual((self.scores()["二胡 II"], self.accept_button().text()), ("補上那首缺的", "移 1 份"))
        self.behind(lambda: self.core.put_score(self.target.id, "", missing.part_id, filled))
        before = self.core.view.at(self.target.place)
        QTest.mouseClick(self.accept_button(), Qt.LeftButton)
        self.assertEqual(self.core.view.at(self.target.place), before, "別台剛補上的還在")
        self.app.processEvents()
        self.assertEqual((self.said(), self.page.isVisible()), ("剛剛在別處改過，再看一次", True))
        self.assertEqual((self.scores()["二胡 II"], self.told()), ("會換掉那首現在的", "移到「望春風」，會換掉那首的 1 份"))
        self.click(self.page, "移 1 份")
        self.assertEqual(self.shown_title(), "望春風")

    def test_the_keyboard_does_what_is_written_too(self):
        """同上，用鍵盤按"""
        self.start_move("琵琶")
        self.choose_place("望春風")
        self.behind(lambda: self.core.add_voice(self.target.id, "", "琵琶"))
        before = self.core.turns
        self.accept_button().setFocus()
        QTest.keyClick(self.accept_button(), Qt.Key_Space)
        self.app.processEvents()
        self.assertEqual((self.core.turns, self.said()), (before, "剛剛在別處改過，再看一次"))

    def test_this_piece_deleted_before_the_page_has_heard(self):
        """原本那一首剛被刪掉，畫面還沒收到通知就按哪裡：都不做，接著離開"""
        presses = {
            "勾一份": lambda: self.press("要移的譜", "梆笛"), "全部": lambda: self.press("要移的譜", "全部"),
            "挑一首": lambda: self.press("曲目", "雨夜花"), "移過去": lambda: QTest.mouseClick(self.accept_button(), Qt.LeftButton),
            "找曲目": lambda: QTest.keyClicks(self.page.findChild(SearchField), "a"),
        }
        for name, press in presses.items():
            with self.subTest(name):
                self.start_move("琵琶")
                self.choose_place("望春風")
                self.behind(lambda: self.core.remove_piece(self.source.id))
                before = self.core.turns
                press()
                self.assertEqual(self.core.turns, before)
                self.app.processEvents()
                self.assertFalse(self.page.isVisible())
                self.core.undo()
                self.app.processEvents()
                self.open_piece("春江花月夜")

    def press(self, name: str, words: str):
        """在清單上點一段字，不處理別的事件：畫面照舊"""
        drawn = self.drawn_list(self.page, name)
        QTest.mouseClick(drawn.viewport(), Qt.LeftButton, pos=self.place_in(drawn, words))

    def test_a_row_changed_while_pressing_it_is_not_ticked(self):
        self.start_move("琵琶")
        self.choose_place("望春風")
        scores = self.drawn_list(self.page, "要移的譜")
        self.hold(scores, self.place_in(scores, "琵琶"), lambda: self.core.add_voice(self.target.id, "", "琵琶"))
        self.assertEqual((self.scores()["琵琶"], self.accept_button().text()), ("補上那首缺的", "移 1 份"))
        self.hold(scores, self.place_in(scores, "梆笛"), lambda: self.core.rename_voice(self.source.voices[0].part_id, "新笛"))
        self.assertEqual(self.accept_button().text(), "移 2 份", "還是同一列，勾的還是它")

    def test_changes_behind_keep_what_was_typed_and_chosen(self):
        self.start_move("琵琶")
        self.choose_place("望春風")
        field = self.page.findChild(SearchField)
        self.type_words(field, "望春")
        self.core.create_piece("望春花")
        self.app.processEvents()
        self.assertEqual((field.text(), self.told()), ("望春", "移到「望春風」"))
        self.assertEqual(len(self.rows_of(self.page, "曲目")), 2)
        self.core.remove_piece(self.target.id)  # 挑好的不在了：重新挑
        self.app.processEvents()
        self.assertEqual(self.told(), "「望春風」已經不在了，在左邊再挑一首")
        self.assertFalse(self.accept_button().isEnabled())
        self.core.remove_piece(self.source.id)  # 這一首也不在了：離開
        self.app.processEvents()
        self.assertFalse(self.page.isVisible())

    def test_the_chosen_piece_deleted_while_on_another_page(self):
        """挑到一半去別頁：不在那裡說，下方那句留著；回來看得到是哪一首不在了"""
        self.start_move("琵琶")
        self.choose_place("望春風")
        self.window.go(Place.SETTINGS)
        self.window.say("改好了別的事")
        self.core.remove_piece(self.target.id)
        self.app.processEvents()
        self.assertEqual(self.said(), "改好了別的事")
        self.window.go(Place.CATALOG)
        self.app.processEvents()
        self.assertEqual((self.told(), self.accept_button().isEnabled()), ("「望春風」已經不在了，在左邊再挑一首", False))
        self.choose_place("雨夜花")
        self.assertEqual(self.told(), "移到「雨夜花」")

    def test_dropping_a_folder_opens_the_import_page(self):
        """挑到一半把資料夾拖進來、按「去看」：離開挑另一首，看得到匯入頁"""
        folder = score_folder(self.outside, "太平山", "01-太平山-梆笛.pdf", "02-太平山-二胡.pdf")
        for how in ("拖進來", "去看"):
            with self.subTest(how):
                self.start_move("琵琶")
                self.choose_place("望春風")
                if how == "拖進來":
                    self.drop(self.window, folder)
                    self.wait_for(lambda: not self.page.isVisible(), "離開挑另一首")
                else:
                    self.window._catalog._show_read(self.core.read_batches([folder]), False, None)
                    self.app.processEvents()
                    self.click(self.window, "去看")
                self.wait_for_import_page(self.window)
                self.assertFalse(self.page.isVisible())
                self.click(self.window, "取消")
                self.open_piece("春江花月夜")

    def test_a_score_not_on_this_computer_yet_is_told_and_nothing_moves(self):
        self.start_move("二胡 II")
        self.choose_place("望春風")
        before = self.core.turns
        with mock.patch.object(type(self.core), "_has_score", lambda _core, _md5: False):
            self.click(self.page, "移 1 份")
        self.assertEqual((self.said(), self.core.turns), ("「二胡 II」還沒抄到這台電腦，抄好了再移", before))
        self.assertTrue(self.page.isVisible())

    def test_nothing_is_stored_nothing_moves(self):
        self.start_move("琵琶")
        self.choose_place("望春風")
        with mock.patch.object(self.core._store, "save", side_effect=OSError(28, "No space left on device")):
            self.click(self.page, "移 1 份")
        self.assertTrue(self.page.isVisible())
        self.assertTrue(any("寫不進" in words or "磁碟" in words for words in self.words_on(self.window)), self.words_on(self.window))
        self.click(self.page, "移 1 份")
        self.assertEqual(self.shown_title(), "望春風")

    def test_the_words_follow_the_language_when_coming_back(self):
        self.start_move("琵琶")
        self.type_words(self.page.findChild(SearchField), "春雨")
        self.click_words(self.page, "曲目", "作曲家未填　沒有名稱的版本")
        self.addCleanup(set_locale, get_locale())
        self.window.go(Place.SETTINGS)
        self.choose(self.window, "介面語言", "en")
        self.window.go(Place.CATALOG)
        self.assertIn("Move to “四季 Ⅱ 春雨 (Unnamed edition)”", self.words_on(self.page))
        self.assertEqual(self.rows_of(self.page, "Files to move")[0], ["All"])

    def test_leaving_by_the_rail_or_undo_shows_the_piece(self):
        self.start_move("琵琶")
        self.click(self.window, "設定")
        self.click(self.window, "譜庫")
        self.assertTrue(self.page.isVisible(), "去別頁再回來還在挑")
        self.click(self.window, "譜庫")
        self.assertEqual(self.shown_title(), "春江花月夜")
        self.start_move("琵琶")
        self.window.undo()
        self.assertFalse(self.page.isVisible())


class TestCopy(OtherPieceTestCase):
    """從別首複製樂器表"""

    def test_only_pieces_with_a_list_and_only_voices_and_headcounts(self):
        self.open_piece("雨夜花")
        self.click(self.window, "從別首複製")
        self.assertIn("從別首複製樂器表", self.words_on(self.page))
        self.assertEqual(self.told(), "先在左邊挑一首")
        self.assertNotIn("雨夜花", [title for title, _about in self.rows_of(self.page, "曲目")])
        self.choose_place("春江花月夜")
        self.assertEqual((self.told(), self.accept_button().text()), ("會放上這 4 個聲部，譜不會一起過來", "複製 4 個聲部"))
        self.assertEqual([[w for w in row if w] for row in self.rows_of(self.page, "要放上的聲部")], [
            ["1", "梆笛"], ["2", "琵琶", "2–4 人"], ["3", "二胡 I"], ["4", "二胡 II"],
        ])
        self.click(self.page, "複製 4 個聲部")
        self.assertEqual((self.shown_title(), self.said()), ("雨夜花", "放上 4 個聲部"))
        piece = self.core.view.piece(self.empty)
        self.assertEqual([(row.name, row.headcount, row.missing) for row in piece.voices], [
            (voice, Headcount(2, 4) if voice == "琵琶" else Headcount(), True) for voice in SPRING
        ])
        self.assertFalse(any(button.text() == "從別首複製" and button.isVisible() for button in self.window.findChildren(type(self.accept_button()))))
        self.click(self.window._toast, "復原")
        self.assertEqual((self.shown_title(), self.core.view.piece(self.empty).voices), ("雨夜花", ()))

    def test_it_stops_when_the_list_or_this_piece_changed_behind(self):
        self.open_piece("雨夜花")
        self.click(self.window, "從別首複製")
        self.choose_place("望春風")
        self.hold_button(self.accept_button(), lambda: self.core.add_voice(self.target.id, "", "中胡"))
        self.assertEqual((self.said(), self.accept_button().text()), ("剛剛在別處改過，再看一次", "複製 5 個聲部"))
        self.assertEqual(self.core.view.piece(self.empty).voices, ())
        for voice in self.core.view.piece(self.target.id).voices:  # 挑好的那首樂器表空了：沒有可以抄的
            self.core.remove_voice(voice.part_id)
        self.app.processEvents()
        self.assertEqual((self.told(), self.accept_button().isEnabled()), ("「望春風」沒有聲部可以抄了，在左邊再挑一首", False))
        self.core.add_voice(self.empty, "", "琵琶")  # 別處替這一首加了聲部：不必抄了
        self.app.processEvents()
        self.assertEqual(self.shown_title(), "雨夜花")


class TestLayout(OtherPieceTestCase):
    """版面與鍵盤"""

    def test_it_is_tidy_and_the_keyboard_reaches_everything(self):
        self.core.set_info(*self.source.place, InfoField.TITLE, "春江花月夜" * 6)
        self.core.rename_voice(self.source.voices[0].part_id, "梆笛、曲笛、新笛、大笛（線譜與簡譜各一份）" * 2)
        self.app.processEvents()
        self.addCleanup(set_locale, get_locale())
        for language in ("zh_TW", "en"):
            if language == "en":
                self.window.go(Place.SETTINGS)
                self.choose(self.window, "介面語言", language)
                self.window.go(Place.CATALOG)
            with self.subTest(language=language, page="move"):
                self.window._catalog._open_move(self.source.voices[1].part_id)
                self.check()
                self.choose_place("望春風", t("pick.list"))
                self.choose_place(t("pick.move.all"), t("pick.move.list"))
                self.check()
                self.click(self.page, t("import.cancel"))
            with self.subTest(language=language, page="copy"):
                self.window._catalog.open_piece(self.empty)
                self.check()
                self.click(self.window, t("pick.copy"))
                self.check()
                self.choose_place("春江花月夜" * 6, t("pick.list"))
                self.check()
                self.click(self.page, t("import.cancel"))
                self.window._catalog.open_piece(self.source.id)

    def check(self):
        """各種寬度都放得下、對得齊，鍵盤到得了"""
        self.app.processEvents()
        self.assertEqual(layout_problems(self.window.centralWidget()), [])
        self.assertEqual(out_of_keyboard_reach(self.window), [])


if __name__ == "__main__":
    unittest.main()
