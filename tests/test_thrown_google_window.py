# -*- coding: utf-8 -*-
"""
主視窗：以前的譜不在這台電腦上，要先向 Google 要；要到之前人可能已經去做別的
"""
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLineEdit

from core.catalog_constants import SHEET_PARTS
from core.catalog_errors import CatalogErrorKind
from ui.app.score_view import ScoreView
from ui.app.window import Place
from tests.test_google_window import GoogleWindowTestCase
from tests.test_thrown_window import TestSettings, ThrownTestCase

DISK_FULL = OSError(28, "No space left on device")


class ThrownGoogleTestCase(GoogleWindowTestCase, ThrownTestCase):
    """打開「望春風」，每個聲部都有譜、都傳到 Google 了"""

    def setUp(self):
        super().setUp()
        self.window = self.signed_in_window()
        self.core = self.catalogs.core
        self.pane, self.voices = self.window._catalog._score, self.window._catalog._voices
        self.piece_id = next(piece.id for piece in self.core.view.pieces if piece.title == "望春風")
        self.window.go(Place.CATALOG)
        self.click_words(self.window, "曲目", "望春風")
        self.voice = self.core.view.piece(self.piece_id).voices[0].name
        for voice in self.core.view.piece(self.piece_id).voices:
            self.put(voice.name, f"first {voice.name}")

    def put(self, voice: str, label: str) -> str:
        """放上一份譜，傳好；回傳它的內容"""
        self.core.put_score(self.piece_id, "", self.part_id(voice), self.new_score(label))
        self.jobs.advance(30)
        self.finish_jobs()
        return self.score_of(voice)

    def forget(self, md5: str):
        """這台電腦上沒有這份了，只有 Google 有"""
        os.remove(self.core.score_path(md5))

    def replaced(self, *labels: str) -> list:
        """第一個聲部一次一次換掉，選到它；回傳每一次換下來的，先換的在前"""
        olds = []
        for label in labels:
            olds.append(self.score_of(self.voice))
            self.put(self.voice, label)
        self.look_at(self.voice)
        return olds

    def ask_for(self, number: int = 0):
        """「更多」的「以前的譜」選第幾份，新的在前"""
        olds = self.open_menu("以前的譜")
        self.pick_from_menu(olds[number])
        self.close_menus()

    def arrive(self):
        """向 Google 要的到了"""
        self.finish_jobs()
        QTest.qWait(30)
        self.wait_until_drawn()

    def throw(self) -> str:
        """刪掉第一個聲部的譜，這台電腦上也沒有了，到設定；回傳刪掉的是哪個內容"""
        md5 = self.score_of(self.voice)
        self.core.drop_score(self.part_id(self.voice))
        self.jobs.advance(30)
        self.finish_jobs()
        self.forget(md5)
        self.window.go(Place.SETTINGS)
        self.app.processEvents()
        return md5

    def take_back(self):
        """按清單上那份譜的「拿回來」"""
        self.click_words(self.window, TestSettings.TITLE, f"{self.voice}的譜", "拿回來")


class TestLateOldScore(ThrownGoogleTestCase):
    """看以前的譜，要到的時候人在做什麼"""

    def test_it_shows_when_it_arrives(self):
        old, = self.replaced("now")
        self.forget(old)
        self.ask_for()
        self.assertEqual((self.said(), self.showing()), ("正在向 Google 要這份譜", self.score_of(self.voice)))
        self.arrive()
        self.assertEqual((self.showing(), self.shown_buttons()), (old, ["看以前的", "取消", "換回以前的"]))

    def test_the_one_asked_for_later_stays(self):
        """先要一份 Google 才有的，再看這台電腦有的：前者晚到，不換掉人正在看的"""
        far, near = self.replaced("near", "now")
        self.forget(far)
        self.ask_for(1)
        self.ask_for(0)
        self.wait_until_drawn()
        self.hold_button(self.button(self.pane, "換回以前的"), self.arrive)
        self.assertEqual(self.score_of(self.voice), near)

    def test_typing_goes_on(self):
        """等的時候在打字：以前的譜換上了，焦點與打到一半的字都在，按 Enter 不會變成「換回以前的」"""
        old, = self.replaced("now")
        self.forget(old)
        now = self.score_of(self.voice)
        self.activate(self.window)
        self.ask_for()
        field = next(
            each for each in self.window.findChildren(QLineEdit) if each.isVisible() and each.placeholderText().startswith("新增聲部")
        )
        field.setFocus()
        self.type_words(field, "中")
        self.arrive()
        self.assertEqual((self.showing(), QApplication.focusWidget(), field.text()), (old, field, "中"))
        QTest.keyClick(QApplication.focusWidget(), Qt.Key_Return)
        QTest.qWait(30)
        self.assertEqual(self.score_of(self.voice), now)

    def test_enter_on_what_took_the_focus_does_not_put_it_back(self):
        """焦點在「更多」：它收起來了，焦點不能落在「換回以前的」"""
        old, = self.replaced("now")
        self.forget(old)
        now = self.score_of(self.voice)
        self.activate(self.window)
        self.ask_for()
        self.button(self.pane, "更多").setFocus(Qt.TabFocusReason)
        self.arrive()
        self.assertEqual(self.showing(), old)
        QTest.keyClick(QApplication.focusWidget(), Qt.Key_Return)
        QTest.qWait(30)
        self.assertEqual(self.score_of(self.voice), now)

    def test_leaving_is_not_wanting_it_any_more(self):
        """等的時候去看別的聲部、切譜、設定或收起譜，再回來：留在現在的譜"""
        old, = self.replaced("now")
        self.forget(old)
        other = self.core.view.piece(self.piece_id).voices[1].name

        def cut():
            """去切譜，取消回來"""
            self.click(self.pane, "切譜")
            QTest.qWait(30)
            self.click(self.window._catalog.cut, "取消")

        def settings():
            """去設定再回來"""
            self.window.go(Place.SETTINGS)
            self.window.go(Place.CATALOG)

        def fold():
            """收起譜再打開"""
            self.click(self.pane, "收起譜")
            self.click(self.window._catalog, "看譜")
        for name, leave in (("別的聲部", lambda: (self.look_at(other), self.look_at(self.voice))), ("切譜", cut), ("設定", settings), ("收起譜", fold)):
            with self.subTest(name=name):
                self.ask_for()
                leave()
                self.arrive()
                self.assertEqual((self.showing(), self.shown_buttons()), (self.score_of(self.voice), ["切譜", "匯出", "更多", "收起譜"]))
                self.forget(old)

    def test_the_present_one_that_came_down_meanwhile_is_there_after_cancelling(self):
        """看以前的時，現在那份剛好抄下來：可以切換著比，按「取消」看得到它"""
        self.replaced("now")
        now = self.score_of(self.voice)
        with open(self.core.score_path(now), "rb") as f:
            content = f.read()
        self.forget(now)
        other = self.core.view.piece(self.piece_id).voices[1].name
        for compares in (False, True):
            with self.subTest(compares=compares):
                self.look_at(other)
                self.look_at(self.voice)
                self.ask_for()
                self.wait_until_drawn()
                self.assertEqual(self.shown_buttons(), ["取消", "換回以前的"])
                self.core._store.put(now, content)
                self.window._show_status()
                self.app.processEvents()
                self.assertEqual(self.shown_buttons(), ["看以前的", "取消", "換回以前的"])
                if compares:
                    self.click(self.pane, "看以前的")
                    self.wait_until_drawn()
                    self.assertEqual(self.showing(), now)
                self.click(self.pane, "取消")
                self.wait_until_drawn()
                self.assertTrue(self.pane.findChild(ScoreView).isVisible())
                self.assertEqual((self.showing(), self.shown_buttons()), (now, ["切譜", "匯出", "更多", "收起譜"]))
                self.forget(now)

    def test_a_full_disk_is_not_blamed_on_google(self):
        old, = self.replaced("now")
        self.forget(old)
        with mock.patch.object(type(self.core._store), "put", side_effect=DISK_FULL):
            self.ask_for()
            self.arrive()
        self.assertEqual(self.said(), f"「{self.voice}」沒有存到這台電腦：磁碟滿了")
        self.ask_for()
        self.arrive()
        self.assertEqual(self.showing(), old, "連線沒有停下來，騰出空間之後再要就有")

    def test_it_says_when_google_cannot_be_reached(self):
        old, = self.replaced("now")
        self.forget(old)
        self.google.fail_next(CatalogErrorKind.OFFLINE, times=100)
        self.ask_for()
        self.arrive()
        self.assertEqual(self.said(), "連不上 Google，這份譜不在這台電腦上")


class TestTheirOwnFile(ThrownGoogleTestCase):
    """登記的檔被人搬到自己的資料夾"""

    def test_replacing_it_says_the_link_changed(self):
        part_id = self.part_id(self.voice)
        file_id = self.core._state.rows[SHEET_PARTS][part_id]["drive_file_id"]
        self.google.drive.move(file_id, self.google.drive.add_folder("我的譜"))
        self.look_at(self.voice)
        self.picker.chosen_score = self.new_score("now")
        self.open_menu("換成別的譜")
        self.pick_from_menu("選另一個檔案…")
        self.close_menus()
        self.wait_for(self.window._catalog.can_import, "放好譜")
        self.jobs.advance(30)
        self.finish_jobs()
        self.assertEqual(self.said(), f"換了「{self.voice}」的譜", "「復原」還按得到")
        self.window._toast.hide()
        QTest.qWait(30)
        self.assertEqual(self.said(), f"「望春風」的{self.voice}另外傳了一份，連結換了")
        self.window._toast.hide()
        QTest.qWait(30)
        self.assertEqual(self.said(), "")


class TestLateTakingBack(ThrownGoogleTestCase):
    """設定的「拿回來」，要到的時候已經不一樣了"""

    def test_pressing_again_after_the_connection_started_over(self):
        old = self.throw()
        self.take_back()
        self.core.start()
        self.finish_jobs()
        self.take_back()
        self.finish_jobs()
        self.assertEqual((self.score_of(self.voice), self.said()), (old, f"「望春風」的{self.voice}的譜拿回來了"))

    def test_pressing_twice_while_waiting_takes_it_back_once(self):
        old = self.throw()
        self.take_back()
        self.take_back()
        self.finish_jobs()
        self.assertEqual((self.score_of(self.voice), self.said()), (old, f"「望春風」的{self.voice}的譜拿回來了"))

    def test_one_filled_in_meanwhile_is_looked_at_first(self):
        """要的時候那個聲部補上了：不換掉剛補的，那一列變成「換回…」"""
        self.throw()
        self.take_back()
        self.core.put_score(self.piece_id, "", self.part_id(self.voice), self.new_score("filled"))
        filled = self.score_of(self.voice)
        self.finish_jobs()
        self.assertEqual((self.score_of(self.voice), self.said()), (filled, f"「{self.voice}」已經放上別的譜，沒有換掉它"))
        self.assertIn([f"{self.voice}的譜", "望春風", "換回…"], [row[1:] for row in self.rows_of(self.window, TestSettings.TITLE)])


if __name__ == "__main__":
    unittest.main()
