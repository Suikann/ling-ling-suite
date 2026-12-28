# -*- coding: utf-8 -*-
"""
壓縮的畫面：超過上限才有、看得到做到哪裡、停得下來、切換著比較再決定；背後換了內容時不會蓋掉別的
"""
import os
import shutil
import sys
import threading
import unittest
from dataclasses import replace

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

import pymupdf
from PySide6.QtCore import QEvent, QObject, QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QPushButton

from core.constants import CompressionLevel, CompressionProblem, CompressionStatus
from core.locale import get_locale
from services.compression_service import CompressionProgress, CompressionResult
from services.squeezer import Squeezer
from ui.app.compare_bar import CompareBar
from ui.app.parts import Switch
from ui.app.score_pane import ScorePane
from ui.app.score_view import ScoreView
from ui.app.voice_list import VoiceList
from ui.app.window import Place
from tests.catalog_core_case import read_as_one, score_folder
from tests.failing_writes import FailingWrites
from tests.page_layout import layout_problems, out_of_keyboard_reach
from tests.synthetic_pdfs import file_digest, numbered_pdf, scanned_pdf
from tests.test_thrown_window import ThrownTestCase

START = "太大，壓縮"
LIMIT = 200_000


class HandSqueeze:
    """一份「正在壓縮」的，做到哪裡由測試說"""

    def __init__(self, source: str, told, folder: str):
        self.source, self._told, self._folder = source, told, folder
        self.is_cancelled = False

    def tell(self, page: int, count: int = 3, level=CompressionLevel.DPI_300, checking: bool = False):
        """做到第幾頁"""
        self._say(CompressionProgress(level, checking, page, count))

    def finish(self, status=CompressionStatus.COMPRESSED, before: int = 24_100_000, after: int = 6_300_000, **why):
        """壓好了，或沒壓成（沒有檔）"""
        path = None
        if status in (CompressionStatus.COMPRESSED, CompressionStatus.STILL_TOO_LARGE):
            os.makedirs(self._folder, exist_ok=True)
            path = numbered_pdf(os.path.join(self._folder, os.path.basename(self.source)), "SMALL", pages=3)
        self._say(CompressionResult(self.source, status, before, compressed_size=after if path else None, output_path=path, **why))

    def _say(self, news):
        """跟真的一樣，在背後的執行緒說"""
        if not self.is_cancelled:
            thread = threading.Thread(target=self._told, args=(news,))
            thread.start()
            thread.join()

    def cancel(self):
        """不壓了，壓好的也丟掉"""
        self.is_cancelled = True
        if os.path.exists(self._folder):
            shutil.rmtree(self._folder)


class HandSqueezer:
    """不真的壓縮的 Squeezer，只換掉慢的那一段；真的那一個在 tests/test_squeezer.py 與這裡的 TestForReal"""

    def __init__(self, folder: str, size_limit: int = LIMIT):
        self.size_limit, self._folder, self.made, self.is_closed = size_limit, folder, [], False

    def start(self, source, told) -> HandSqueeze:
        """開始壓一份"""
        self.made.append(HandSqueeze(source, told, os.path.join(self._folder, str(len(self.made)))))
        return self.made[-1]

    def close(self):
        """都不壓了"""
        self.is_closed = True


class SqueezingCase(ThrownTestCase):
    """打開「將進酒」：梆笛、二胡超過上限，琵琶沒有；另有一份也很大的合併譜"""

    def make_squeezer(self, folder: str):
        """用哪一個壓"""
        return HandSqueezer(folder)

    def setUp(self):
        super().setUp()
        folder = score_folder(self.outside, "將進酒", "01-將進酒-梆笛.pdf", "02-將進酒-琵琶.pdf", "03-將進酒-二胡.pdf")
        self.big = [scanned_pdf(os.path.join(folder, name), 300, pages=3, jpeg=True) for name in ("01-將進酒-梆笛.pdf", "03-將進酒-二胡.pdf")]
        self.assertGreater(min(map(os.path.getsize, self.big)), LIMIT)
        with pymupdf.open(self.big[1]) as doc:  # 兩份內容不同
            doc[0].insert_text((50, 50), "ERHU")
            doc.save(self.big[1] + ".new")
        os.replace(self.big[1] + ".new", self.big[1])
        combined = scanned_pdf(os.path.join(self.outside, "合併譜.pdf"), 300, pages=4, jpeg=True)
        core = self.open_core()
        self.piece_id = core.import_piece(replace(read_as_one(core, [folder]).chosen(), combined=(combined,)))
        core.stop()
        self.files = FailingWrites()
        self.squeezer = self.make_squeezer(os.path.join(self.outside, "..", "temp"))
        self.window = self.open_window()
        self.core = self.catalogs.core
        self.pane, self.voices = self.window.findChild(ScorePane), self.window.findChild(VoiceList)

    def start(self, voice: str = "梆笛"):
        """看一個聲部，按「太大，壓縮」；交出正在壓的那一份"""
        self.look_at(voice)
        self.click(self.pane, START)
        self.app.processEvents()
        return self.squeezer.made[-1] if isinstance(self.squeezer, HandSqueezer) else None

    def switch(self) -> Switch:
        """「看壓縮後的」"""
        return next(each for each in self.pane.findChildren(Switch) if each.text() == "看壓縮後的")

    def path_shown(self) -> str:
        """看譜那一欄看的是哪個檔"""
        return self.pane.findChild(ScoreView)._path

    def enabled(self, words: str) -> bool:
        """一顆按鈕按不按得下去"""
        return next(each for each in self.pane.findChildren(QPushButton) if each.text() == words and each.isVisible()).isEnabled()


class TestSqueezing(SqueezingCase):
    """什麼時候有、做到哪裡、怎麼決定"""

    def test_only_what_is_over_the_limit_can_be_squeezed(self):
        self.look_at("琵琶")
        self.assertNotIn(START, self.shown_buttons())
        self.look_at("梆笛")
        self.assertEqual(self.shown_buttons(), [START, "切譜", "匯出", "更多", "收起譜"])
        self.look_at("合併譜")  # 不送去華夏，切好的每一份各自看
        self.assertNotIn(START, self.shown_buttons())
        self.core.drop_score(self.part_id("梆笛"))
        self.look_at("梆笛")
        self.assertNotIn(START, self.shown_buttons())

    def test_too_narrow_for_it_the_menu_has_it(self):
        """英文、很窄時放不下：先收起「切譜」，再收起它，兩個都在「更多」裡"""
        self.window.go(Place.SETTINGS)
        self.choose(self.window, "介面語言", "en")
        self.window.go(Place.CATALOG)
        self.window.resize(900, 700)
        self.window._catalog._voices.pick(self.part_id("梆笛"))
        self.wait_until_drawn()
        self.assertEqual(self.shown_buttons(), ["More", "Hide"])
        self.assertEqual(self.open_menu(button="More")[:2], ["Too large, compress", "Split"])
        self.pick_from_menu("Too large, compress")
        self.assertEqual(len(self.squeezer.made), 1)

    def test_exactly_the_limit_is_not_too_big(self):
        self.look_at("梆笛")
        size = self.core.size_of(self.score_of("梆笛"))
        for limit, shown in ((size, False), (size - 1, True)):
            self.squeezer.size_limit = limit
            self.pane.refit()
            self.assertEqual(START in self.shown_buttons(), shown)

    def test_it_says_how_far_it_is_while_the_score_can_still_be_read(self):
        squeeze = self.start()
        self.assertEqual(self.shown_buttons(), ["不壓縮", "用壓縮的"])
        self.assertFalse(self.enabled("用壓縮的"))
        self.assertIn("正在壓縮", self.on_pane())  # 只有這一份：還沒開始也不寫在等別份
        for args, words in (
            (dict(page=0, level=CompressionLevel.LOSSLESS), "正在壓縮"), (dict(page=2), "正在壓縮到 300 dpi　2／3 頁"),
            (dict(page=3, checking=True), "正在檢查　3／3 頁"),
        ):
            squeeze.tell(**args)
            self.app.processEvents()
            self.assertIn(words, self.on_pane())
        self.assertEqual(self.showing(), self.score_of("梆笛"))

    def test_before_and_after_are_compared_in_place_then_used(self):
        before, when = file_digest(self.big[0]), self.score_of("梆笛")
        squeeze = self.start()
        view = self.pane.findChild(ScoreView)
        view.verticalScrollBar().setValue(120)
        place = view.verticalScrollBar().value()
        squeeze.finish()
        self.app.processEvents()
        self.wait_until_drawn()
        self.assertIn("24.1 MB → 6.3 MB", self.on_pane())
        self.assertFalse(any("還是超過" in words for words in self.on_pane()))
        small = self.path_shown()
        for _time in range(3):
            self.switch().click()
            self.wait_until_drawn()
            self.assertEqual((self.showing(), view.verticalScrollBar().value()), (when, place))
            self.switch().click()
            self.wait_until_drawn()
            self.assertEqual((self.path_shown(), view.verticalScrollBar().value()), (small, place))
        self.assertEqual(self.score_of("梆笛"), when)  # 還沒決定
        self.click(self.pane, "用壓縮的")
        self.finish()
        self.assertNotEqual(self.score_of("梆笛"), when)
        self.assertEqual((self.showing(), view.verticalScrollBar().value()), (self.score_of("梆笛"), place))
        self.assertEqual(self.said(), "「將進酒」的「梆笛」換成壓縮的了")
        self.assertEqual(self.shown_buttons(), ["切譜", "匯出", "更多", "收起譜"])  # 不大了
        self.assertEqual([entry.scores[0].md5 for entry in self.core.old_scores(self.part_id("梆笛"))], [when])
        self.assertFalse(os.path.exists(small))
        self.assertEqual(file_digest(self.big[0]), before)
        self.click(self.window._toast, "復原")
        self.assertEqual(self.score_of("梆笛"), when)
        self.assertIn(START, self.shown_buttons())

    def test_still_over_the_limit_is_said_but_can_be_used(self):
        squeeze = self.start()
        squeeze.finish(CompressionStatus.STILL_TOO_LARGE, before=60_000_000, after=31_000_000)
        self.app.processEvents()
        self.assertIn("60.0 MB → 31.0 MB　還是超過 0.2 MB", self.on_pane())
        self.assertTrue(self.enabled("用壓縮的"))

    def test_what_cannot_be_made_smaller_says_so(self):
        for finish, words in (
            (dict(status=CompressionStatus.FAILED, problem=CompressionProblem.PSNR, detail="28"), "「將進酒」的「梆笛」壓不下去，要另外找小一點的檔"),
            (dict(status=CompressionStatus.STILL_TOO_LARGE, after=24_100_000), "「將進酒」的「梆笛」壓不下去，要另外找小一點的檔"),
            (dict(status=CompressionStatus.FAILED, problem=CompressionProblem.WRITE_FAILED, detail="disk"), "「將進酒」的「梆笛」沒有壓成：disk"),
        ):
            with self.subTest(words=words):
                self.start().finish(**finish)
                self.app.processEvents()
                self.assertEqual(self.said(), words)
                self.assertEqual(self.shown_buttons(), [START, "切譜", "匯出", "更多", "收起譜"])

    def test_changing_the_mind_leaves_everything_as_it_was(self):
        before = self.score_of("梆笛")
        for is_done in (False, True):
            squeeze = self.start()
            if is_done:
                squeeze.finish()
                self.app.processEvents()
            self.click(self.pane, "不壓縮")
            self.wait_until_drawn()
            self.assertEqual((squeeze.is_cancelled, self.score_of("梆笛"), self.showing()), (True, before, before))
            self.assertEqual(self.shown_buttons(), [START, "切譜", "匯出", "更多", "收起譜"])
        self.assertEqual(self.core.old_scores(self.part_id("梆笛")), ())

    def test_the_button_under_the_mouse_stays_when_it_is_done(self):
        """正要按「不壓縮」時剛好壓好：同一個地方還是「不壓縮」"""
        for width in (1400, 900):
            self.window.resize(width, 700)
            squeeze = self.start()
            squeeze.tell(1)
            self.app.processEvents()
            no = next(each for each in self.pane.findChildren(QPushButton) if each.text() == "不壓縮" and each.isVisible())
            place = no.mapTo(self.window, QPoint())
            QTest.mousePress(no, Qt.LeftButton)
            squeeze.finish()
            self.app.processEvents()
            with self.subTest(width=width):
                self.assertEqual(no.mapTo(self.window, QPoint()), place)
            QTest.mouseRelease(no, Qt.LeftButton)
            self.app.processEvents()
            self.assertTrue(squeeze.is_cancelled)


class TestMeanwhile(SqueezingCase):
    """壓的時候去做別的、背後換了內容"""

    def test_other_scores_can_be_read_and_it_goes_on(self):
        squeeze = self.start()
        self.look_at("琵琶")
        self.assertEqual(self.shown_buttons(), ["切譜", "匯出", "更多", "收起譜"])
        squeeze.finish()
        self.app.processEvents()
        self.assertEqual((self.said(), self.showing()), ("「將進酒」的「梆笛」壓好了", self.score_of("琵琶")))
        self.look_at("梆笛")
        self.assertIn("24.1 MB → 6.3 MB", self.on_pane())
        self.assertTrue(self.switch().isChecked())
        self.assertNotEqual(self.path_shown(), self.core.score_path(self.score_of("梆笛")))

    def test_two_at_once_are_kept_apart(self):
        one, two = self.start("梆笛"), self.start("二胡")
        self.assertNotEqual(one.source, two.source)
        one.finish()
        self.app.processEvents()
        self.assertFalse(self.enabled("用壓縮的"))  # 看的是二胡，還沒好
        self.click(self.pane, "不壓縮")
        self.assertEqual((one.is_cancelled, two.is_cancelled), (False, True))
        self.look_at("梆笛")
        self.click(self.pane, "用壓縮的")
        self.finish()
        self.assertEqual(self.core.old_scores(self.part_id("二胡")), ())
        self.assertEqual(len(self.core.old_scores(self.part_id("梆笛"))), 1)

    def test_only_the_second_one_waits_for_the_first(self):
        one, two = self.start("梆笛"), self.start("二胡")
        self.assertIn("等前一份壓好", self.on_pane())
        self.look_at("梆笛")
        self.assertIn("正在壓縮", self.on_pane())
        self.look_at("二胡")
        self.assertIn("等前一份壓好", self.on_pane())
        one.finish()
        self.app.processEvents()
        self.assertIn("正在壓縮", self.on_pane())
        two.tell(2)
        self.app.processEvents()
        self.assertIn("正在壓縮到 300 dpi　2／3 頁", self.on_pane())

    def test_from_a_finished_one_to_one_still_going(self):
        """一份壓好了、去看還在壓的那一份：寫的是它的，還不能按「用壓縮的」；回來又是壓好的那一份"""
        self.start("梆笛")
        two = self.start("二胡")
        two.finish()
        self.app.processEvents()
        for _time in range(2):
            self.look_at("梆笛")
            self.assertEqual((self.enabled("用壓縮的"), self.path_shown()), (False, self.core.score_path(self.score_of("梆笛"))))
            self.assertFalse(any("MB" in words for words in self.on_pane()))
            self.look_at("二胡")
            self.assertTrue(self.enabled("用壓縮的"))
            self.assertIn("24.1 MB → 6.3 MB", self.on_pane())

    def test_the_first_one_cancelled_the_second_does_not_wait(self):
        self.start("梆笛")
        self.start("二胡")
        self.look_at("梆笛")
        self.click(self.pane, "不壓縮")
        self.look_at("二胡")
        self.assertIn("正在壓縮", self.on_pane())

    def test_while_it_is_being_put_in_neither_can_be_pressed(self):
        """按了「用壓縮的」、還在抄：「不壓縮」按不下去，不會說好了不要又換掉"""
        go, keep = threading.Event(), self.core._store.keep
        self.core._store.keep = lambda path: (go.wait(10), keep(path))[1]
        squeeze, before = self.start(), self.score_of("梆笛")
        squeeze.finish()
        self.app.processEvents()
        self.click(self.pane, "用壓縮的")
        self.assertEqual((self.enabled("不壓縮"), self.enabled("用壓縮的")), (False, False))
        go.set()
        self.finish()
        self.assertNotEqual(self.score_of("梆笛"), before)
        self.core.put_score(self.piece_id, "", self.part_id("梆笛"), self.big[0])
        self.app.processEvents()
        self.start()
        self.assertTrue(self.enabled("不壓縮"))  # 下一次又按得下去

    def test_in_another_piece_it_says_which_piece(self):
        """去看別首時壓好了、換過了：說是哪一首的哪一份"""
        squeeze, other = self.start(), self.core.create_piece("薰風")
        self.window._catalog.open_piece(other)
        self.app.processEvents()
        squeeze.finish()
        self.app.processEvents()
        self.assertEqual(self.said(), "「將進酒」的「梆笛」壓好了")
        self.core.put_score(self.piece_id, "", self.part_id("梆笛"), self.new_score())
        self.app.processEvents()
        self.assertEqual(self.said(), "「將進酒」的「梆笛」換過了，不壓縮了")

    def test_replaced_behind_it_stops_and_says_so(self):
        for is_done in (False, True):
            with self.subTest(is_done=is_done):
                squeeze = self.start("二胡" if is_done else "梆笛")
                voice = "二胡" if is_done else "梆笛"
                if is_done:
                    squeeze.finish()
                    self.app.processEvents()
                self.core.put_score(self.piece_id, "", self.part_id(voice), self.new_score(f"new{is_done}"))
                self.app.processEvents()
                self.wait_until_drawn()
                self.assertEqual((squeeze.is_cancelled, self.said()), (True, f"「將進酒」的「{voice}」換過了，不壓縮了"))
                self.assertEqual((self.shown_buttons(), self.showing()), (["切譜", "匯出", "更多", "收起譜"], self.score_of(voice)))

    def test_replaced_between_press_and_release_the_new_one_stays(self):
        squeeze = self.start()
        squeeze.finish()
        self.app.processEvents()
        button = next(each for each in self.pane.findChildren(QPushButton) if each.text() == "用壓縮的" and each.isVisible())
        self.hold_button(button, lambda: self.core.put_score(self.piece_id, "", self.part_id("梆笛"), self.new_score()))
        self.finish()
        with pymupdf.open(self.core.score_path(self.score_of("梆笛"))) as doc:
            self.assertIn("new", doc[0].get_text())

    def test_undoing_an_earlier_change_of_it_stops_too(self):
        self.core.swap_scores(self.part_id("梆笛"), self.part_id("二胡"))
        self.app.processEvents()
        squeeze = self.start()
        self.window.undo()
        self.app.processEvents()
        self.assertTrue(squeeze.is_cancelled)

    def test_the_voice_deleted_meanwhile(self):
        squeeze = self.start()
        self.core.remove_voice(self.part_id("梆笛"))
        self.app.processEvents()
        self.assertTrue(squeeze.is_cancelled)
        self.look_at("二胡")
        self.assertIn(START, self.shown_buttons())

    def test_what_was_being_turned_is_what_gets_squeezed(self):
        self.look_at("梆笛")
        turning = self.window._catalog._tools._turning
        turning.start()
        self.wait_for(turning.sheet.is_drawn, "每一頁畫好")
        turning._turn([0], 90)
        squeeze = self.start()
        self.assertEqual(os.path.basename(squeeze.source), self.score_of("梆笛") + ".pdf")
        with pymupdf.open(squeeze.source) as doc:
            self.assertEqual(doc[0].rotation, 90)
        self.assertFalse(turning.is_on)

    def test_turning_ends_at_the_one_being_squeezed(self):
        """正在轉的時候點到正在壓縮的那一份：轉的存好、結束，不會一半一半"""
        self.start("梆笛")
        self.look_at("琵琶")
        turning = self.window._catalog._tools._turning
        turning.start()
        self.wait_for(turning.sheet.is_drawn, "每一頁畫好")
        turning._turn([0], 90)
        self.look_at("梆笛")
        self.assertEqual((turning.is_on, self.shown_buttons()), (False, ["不壓縮", "用壓縮的"]))
        with pymupdf.open(self.core.score_path(self.score_of("琵琶"))) as doc:
            self.assertEqual(doc[0].rotation, 90)
        self.look_at("二胡")
        more = next(each for each in self.pane.findChildren(QPushButton) if each.text() == "更多")
        self.assertEqual((more.property("kind"), self.shown_buttons()), ("plain", [START, "切譜", "匯出", "更多", "收起譜"]))

    def test_when_it_cannot_be_stored_it_can_be_pressed_again(self):
        squeeze = self.start()
        squeeze.finish()
        self.app.processEvents()
        before = self.score_of("梆笛")
        self.files.block(os.path.join(self.catalog, "catalog.json"))
        self.click(self.pane, "用壓縮的")
        self.finish()
        self.assertEqual(self.score_of("梆笛"), before)
        self.assertTrue(self.said().startswith("「將進酒」的「梆笛」沒有壓成"))
        self.files.unblock()
        self.click(self.pane, "用壓縮的")
        self.finish()
        self.assertNotEqual(self.score_of("梆笛"), before)

    def test_old_scores_seen_meanwhile_then_back_to_comparing(self):
        self.core.put_score(self.piece_id, "", self.part_id("梆笛"), self.big[1])
        self.app.processEvents()
        squeeze = self.start()
        self.window._catalog._tools.look_at(self.core.old_scores(self.part_id("梆笛"))[0])
        self.app.processEvents()
        self.assertEqual(self.shown_buttons(), ["看以前的", "取消", "換回以前的"])
        squeeze.finish()
        self.app.processEvents()
        self.assertEqual(self.shown_buttons(), ["看以前的", "取消", "換回以前的"])
        self.click(self.pane, "取消")
        self.wait_until_drawn()
        self.assertEqual(self.shown_buttons(), ["看壓縮後的", "不壓縮", "用壓縮的"])

    def test_closing_the_window_stops_it(self):
        squeeze = self.start()
        self.window.close()
        self.assertTrue(squeeze.is_cancelled and self.squeezer.is_closed)


class TestForReal(SqueezingCase):
    """真的在另一個行程壓一份"""

    def make_squeezer(self, folder: str):
        """真的壓"""
        self.temporary = folder
        return Squeezer(temp_dir=folder, size_limit=LIMIT)

    def test_it_is_squeezed_and_used(self):
        before = self.core.size_of(self.score_of("梆笛"))
        self.start()
        self.wait_for(lambda: self.enabled("用壓縮的"), "壓好")
        self.click(self.pane, "用壓縮的")
        self.finish()
        self.assertLess(self.core.size_of(self.score_of("梆笛")), before)
        self.wait_for(lambda: not os.listdir(self.temporary), "丟掉壓好的檔")


class TestLayout(SqueezingCase):
    """對齊、不截字；鍵盤碰得到"""

    def each_place(self):
        """每種語言：太大的、正在壓縮、壓好了還是太大"""
        for language in ("zh_TW", "en"):
            self.window.go(Place.SETTINGS)
            self.choose(self.window, "介面語言" if get_locale() == "zh_TW" else "Language", language)
            self.window.go(Place.CATALOG)
            self.look_at_row("二胡")
            yield language, "太大"
            self.look_at_row("梆笛")
            squeezing = self.window._catalog._tools._squeezing
            squeezing.start()
            squeeze = self.squeezer.made[-1]
            squeeze.tell(12, 104)
            self.app.processEvents()
            yield language, "正在壓縮"
            squeeze.finish(CompressionStatus.STILL_TOO_LARGE, before=60_000_000, after=31_000_000)
            self.app.processEvents()
            self.wait_until_drawn()
            yield language, "比較"
            squeezing._refuse()

    def look_at_row(self, voice: str):
        """看一個聲部，不管介面語言"""
        self.window._catalog._voices.pick(self.part_id(voice))
        self.wait_until_drawn()

    def test_every_width_is_tidy(self):
        for language, name in self.each_place():
            with self.subTest(language=language, name=name):
                self.assertEqual(layout_problems(self.window.centralWidget()), [])

    def test_what_it_says_is_never_cut_short(self):
        for language, name in self.each_place():
            for width in (900, 1000, 1240, 1400):
                self.window.resize(width, 700)
                self.app.processEvents()
                for bar in self.pane.findChildren(CompareBar):
                    if bar.isVisible():
                        with self.subTest(language=language, name=name, width=width):
                            self.assertGreaterEqual(bar._words.width(), bar._words.sizeHint().width())

    def test_nothing_moves_when_nobody_does_anything(self):
        """停在哪個寬度，看譜上面那幾排都不會一直重排"""
        class Asked(QObject):
            """數看譜那一欄被要求重排幾次"""
            count = 0

            def eventFilter(self, _watched, event):
                """重排的要求"""
                self.count += event.type() == QEvent.LayoutRequest
                return False
        for language, name in self.each_place():
            for width in (900, 1240):
                with self.subTest(language=language, name=name, width=width):
                    self.window.resize(width, 700)
                    QTest.qWait(50)
                    asked = Asked()
                    self.pane.installEventFilter(asked)
                    QTest.qWait(50)
                    self.pane.removeEventFilter(asked)
                    self.assertEqual(asked.count, 0)

    def test_the_keyboard_reaches_everything(self):
        for language, name in self.each_place():
            with self.subTest(language=language, name=name):
                self.assertEqual(out_of_keyboard_reach(self.window), [])

    def test_started_with_the_keyboard_the_focus_goes_to_keep_not_to_replace(self):
        self.look_at("梆笛")
        self.activate(self.window)
        next(each for each in self.pane.findChildren(QPushButton) if each.text() == START).setFocus()
        QTest.keyClick(self.window.focusWidget(), Qt.Key_Return)
        self.app.processEvents()
        self.assertEqual(self.window.focusWidget().text(), "不壓縮")
        self.squeezer.made[-1].finish()
        self.app.processEvents()
        self.assertEqual(self.window.focusWidget().text(), "不壓縮")
        QTest.keyClick(self.window.focusWidget(), Qt.Key_Return)
        self.app.processEvents()
        self.assertEqual(self.window.focusWidget().text(), "收起譜")


if __name__ == "__main__":
    unittest.main()
