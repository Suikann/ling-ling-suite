# -*- coding: utf-8 -*-
"""
新的主視窗：看譜（offscreen）

譜是合成的 PDF，由真的畫譜行程畫；看抓下來的畫面，不看裡面怎麼做。
"""
import contextlib
import multiprocessing
import multiprocessing.connection
import multiprocessing.spawn
import os
import subprocess
import sys
import time
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'src'))

import pymupdf
from PIL import Image, ImageChops
from PySide6.QtCore import QEvent, QPoint, QPointF, Qt, QTimer
from PySide6.QtGui import QImage, QNativeGestureEvent, QPointingDevice, QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QAbstractButton, QAbstractSlider, QApplication, QWidget

from core.catalog_import import PieceImport, VoiceImport
from core.locale import get_locale, t
from services.page_drawer import DrawJob, MusicJob, OpenJob
from tests.app_window_case import AppWindowTestCase
from tests.page_layout import WIDTHS, layout_problems, out_of_keyboard_reach, wider_letters
from tests.scaled_window import PAGE_TOP, SCROLLED, grab_window, hold_window, on_screen
from tests.synthetic_pdfs import (
    A4, MarkedPage, dotted_pdf, encrypted_pdf, framed_pdf, heavy_scan_pdf, marked_pdf,
)
from ui.app import look
from ui.app.parts import PushButton
from ui.app.score_pane import ScorePane
from ui.app.score_view import ScoreView
from ui.app.window import Place

RED, GREEN, BLUE, CYAN, MAGENTA = (1, 0, 0), (0, 1, 0), (0, 0, 1), (0, 1, 1), (1, 0, 1)
PERCENT = "%"


class ScoreTestCase(AppWindowTestCase):
    """譜庫裡有一首的主視窗，與看畫面用的"""

    def pdf(self, name: str, *pages: MarkedPage) -> str:
        """使用者的電腦上一份看得出哪一頁的譜（marked_pdf）"""
        return marked_pdf(os.path.join(self.outside, name), *pages)

    def window_with(self, score: str, voices: dict, title: str = "望春風"):
        """譜庫裡有這一首，打開主視窗

        Args:
            score: 總譜的檔；缺譜時為空字串
            voices: 聲部名稱 → 檔；缺譜時為空字串
            title: 曲名
        """
        self.open_core().import_piece(
            PieceImport(title, "鄧雨賢", score, tuple(VoiceImport(*voice) for voice in voices.items())),
        )
        window = self.open_window()
        self.core = self.catalogs.core  # 主視窗用的那一份核心，測試改譜庫時它會知道
        self.activate(window)
        return window

    def view(self, window: QWidget) -> ScoreView:
        """畫面上的看譜"""
        found = [view for view in window.findChildren(ScoreView) if view.isVisible()]
        self.assertEqual(len(found), 1)
        return found[0]

    def shown(self, window: QWidget) -> Image.Image:
        """看譜那一塊現在的樣子"""
        image = self.view(window).viewport().grab().toImage().convertToFormat(QImage.Format_RGB888)
        return Image.frombuffer(
            "RGB", (image.width(), image.height()), bytes(image.constBits()), "raw", "RGB", image.bytesPerLine(), 1,
        )

    def area_of(self, window: QWidget, color: tuple):
        """畫面上這個純色占的範圍：左、上、右、下；沒有時為 None"""
        off = [band.point(lambda value, want=want * 255: 255 * (value != want)) for band, want in zip(self.shown(window).split(), color)]
        return ImageChops.invert(ImageChops.lighter(ImageChops.lighter(*off[:2]), off[2])).getbbox()

    def spot_of(self, window: QWidget, color: tuple):
        """畫面上這個純色的正中間在哪裡；沒有時為 None"""
        area = self.area_of(window, color)
        return ((area[0] + area[2]) / 2, (area[1] + area[3]) / 2) if area else None

    def top_color(self, window: QWidget) -> tuple:
        """打開之後第一頁的上緣停在哪裡，那裡的顏色（紅綠藍，1 是滿的）"""
        image = self.shown(window)
        return tuple(value / 255 for value in image.getpixel((image.width // 2, look.PAPER_MARGIN + 4)))

    def wait_for_color(self, window: QWidget, color: tuple):
        """等到停在這個顏色的那一頁的上緣"""
        self.wait_for(lambda: self.top_color(window) == color, f"看到 {color}")

    def wait_until_drawn(self, window: QWidget):
        """等到看得到的都照現在的大小畫好"""
        self.wait_for(self.view(window).is_drawn, "畫好")

    def run_for(self, seconds: float):
        """讓畫面跑一陣子；QTest.qWait 不讓別的執行緒動，畫好的頁會送不進來"""
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            self.app.processEvents()
            time.sleep(0.005)

    def time_to_draw(self, path: str, wide: int) -> float:
        """在這個行程直接畫第一頁，這個行程要算幾秒：三次裡最快的；不算主機在忙別的的時間"""
        taken = []
        for _time in range(3):
            started = time.process_time()
            with pymupdf.open(path) as doc:
                doc[0].get_pixmap(matrix=pymupdf.Matrix(wide / A4[0], wide / A4[0]))
            taken.append(time.process_time() - started)
        return min(taken)

    def named_button(self, window: QWidget, name: str) -> QAbstractButton:
        """只有圖示的按鈕，照給螢幕閱讀器的名稱找"""
        return next(b for b in window.findChildren(QAbstractButton) if b.accessibleName().startswith(name) and b.isVisible())

    def percent(self, window: QWidget) -> QAbstractButton:
        """寫著比例的那顆"""
        return next(b for b in window.findChildren(QAbstractButton) if b.text().endswith(PERCENT) and b.isVisible())


def scroll(view: ScoreView, down: int, at: QPointF = None, modifiers=Qt.NoModifier):
    """在看譜的地方轉滾輪

    Args:
        view: 看譜
        down: 往下轉多少（一格是 120）；負的往上
        at: 滑鼠在哪裡；省略時是正中間
        modifiers: 按著哪些鍵
    """
    port = view.viewport()
    at = at or QPointF(port.rect().center())
    QApplication.sendEvent(port, QWheelEvent(
        at, QPointF(port.mapToGlobal(at.toPoint())), QPoint(), QPoint(0, -down), Qt.NoButton, modifiers, Qt.NoScrollPhase, False,
    ))
    QApplication.processEvents()


@contextlib.contextmanager
def out_of_memory(times: int):
    """這段期間，收下畫譜行程的結果時有幾次記憶體不夠

    Args:
        times: 前幾次
    """
    pipe, left = multiprocessing.connection._ConnectionBase, [times]  # Windows 與其他平台的管子共用的
    real = pipe.recv
    def recv(self):
        """收下結果，或記憶體不夠"""
        if left[0]:
            left[0] -= 1
            raise MemoryError
        return real(self)
    with mock.patch.object(pipe, "recv", recv):
        yield


class TestPicking(ScoreTestCase):
    """點哪個聲部看哪份"""

    def test_picking_a_voice_shows_its_score(self):
        window = self.window_with(self.pdf("總譜.pdf", MarkedPage(RED), MarkedPage(CYAN)), {
            "梆笛": self.pdf("梆笛.pdf", MarkedPage(GREEN)), "揚琴": self.pdf("揚琴.pdf", *[MarkedPage(BLUE)] * 3),
        })
        self.wait_for_color(window, RED)
        self.assertIn("2 頁", self.words_on(window))
        self.click_words(window, "樂器表", "梆笛")
        self.wait_for_color(window, GREEN)
        self.assertIn("1 頁", self.words_on(window))
        QTest.keyClick(self.drawn_list(window, "樂器表"), Qt.Key_Down)
        self.wait_for_color(window, BLUE)
        self.assertIn("3 頁", self.words_on(window))
        QTest.keyClick(self.drawn_list(window, "樂器表"), Qt.Key_Up)
        self.wait_for_color(window, GREEN)

    def test_a_missing_score_says_which_one(self):
        window = self.window_with("", {"低音笙": "", "揚琴": self.pdf("揚琴.pdf", MarkedPage(BLUE))})
        self.assertIn("缺總譜", self.words_on(window))
        self.click_words(window, "樂器表", "低音笙")
        self.assertIn("缺低音笙的譜", self.words_on(window))
        self.click_words(window, "樂器表", "揚琴")
        self.assertNotIn("缺低音笙的譜", self.words_on(window))
        self.wait_for_color(window, BLUE)

    def test_a_score_that_is_not_on_this_computer_is_not_called_missing(self):
        window = self.window_with(self.pdf("總譜.pdf", MarkedPage(RED)), {"揚琴": self.pdf("揚琴.pdf", MarkedPage(BLUE))})
        self.wait_for_color(window, RED)
        os.remove(self.kept_file(window, "揚琴"))
        self.click_words(window, "樂器表", "揚琴")
        self.assertIn("這台電腦上還沒有揚琴的譜", self.words_on(window))
        self.assertNotIn("1 頁", self.words_on(window))

    def test_a_file_that_cannot_be_opened_says_why_and_the_others_still_show(self):
        window = self.window_with(self.pdf("總譜.pdf", MarkedPage(RED)), {
            "梆笛": self.pdf("梆笛.pdf", MarkedPage(GREEN)), "揚琴": self.pdf("揚琴.pdf", MarkedPage(BLUE)),
            "二胡": self.pdf("二胡.pdf", MarkedPage(CYAN)),
        })
        with open(self.kept_file(window, "梆笛"), "wb") as f:
            f.write(b"not a pdf")
        encrypted_pdf(self.kept_file(window, "揚琴"), 72)
        self.click_words(window, "樂器表", "梆笛")
        self.wait_for(lambda: "梆笛的譜打不開" in self.words_on(window), "打不開的原因")
        self.assertTrue(any(words.startswith("檔案的內容讀不出來") for words in self.words_on(window)), self.words_on(window))
        self.click_words(window, "樂器表", "揚琴")
        self.wait_for(lambda: "揚琴的譜打不開" in self.words_on(window), "打不開的原因")
        self.assertIn("要密碼才打得開", self.words_on(window))
        self.click_words(window, "樂器表", "二胡")
        self.wait_for_color(window, CYAN)
        self.assertNotIn("要密碼才打得開", self.words_on(window))

    def test_changes_elsewhere_leave_the_page_where_it_is(self):
        window = self.window_with(self.pdf("總譜.pdf", *[MarkedPage(RED, 25)] * 4), {})
        self.wait_for_color(window, RED)
        scroll(self.view(window), 700)
        self.wait_until_drawn(window)
        before = self.shown(window)
        self.assertNotEqual(self.top_color(window), RED)
        self.core.import_piece(PieceImport("四季", "", "", (VoiceImport("揚琴", ""),)))
        self.wait_for(lambda: len(self.rows_of(window, "曲目")) == 2, "清單多一首")
        self.assertEqual(self.shown(window), before)

    def test_making_the_window_narrower_stays_at_the_same_place(self):
        colors = (RED, GREEN, BLUE, CYAN)
        window = self.window_with("", {"揚琴": self.pdf("揚琴.pdf", *(MarkedPage(color, 25) for color in colors))})
        self.click_words(window, "樂器表", "揚琴")
        self.wait_for_color(window, RED)
        view, turns = self.view(window), 0
        while not self.area_of(window, BLUE) or self.area_of(window, BLUE)[1] > 40:
            scroll(view, 40)
            self.wait_until_drawn(window)
            turns += 1
            self.assertLess(turns, 200)
        before = self.area_of(window, BLUE)
        window.resize(window.width() - 150, window.height())
        self.wait_until_drawn(window)
        after = self.area_of(window, BLUE)
        self.assertLess(after[2] - after[0], before[2] - before[0])
        self.assertLessEqual(abs(after[1] - before[1]), 12)

    def test_picking_the_same_score_again_starts_from_the_top(self):
        both = self.pdf("揚琴.pdf", *[MarkedPage(BLUE, 25)] * 4)
        window = self.window_with("", {"揚琴（線譜）": both, "揚琴（簡譜）": both})
        self.click_words(window, "樂器表", "揚琴（線譜）")
        self.wait_for_color(window, BLUE)
        scroll(self.view(window), 700)
        self.assertNotEqual(self.top_color(window), BLUE)
        self.click_words(window, "樂器表", "揚琴（簡譜）")
        self.assertEqual(self.top_color(window), BLUE)

    def kept_file(self, window: QWidget, voice: str) -> str:
        """譜庫裡這個聲部的檔"""
        piece = self.core.view.piece(self.core.view.pieces[0].id)
        return self.core.score_path(next(each.md5 for each in piece.voices if each.name == voice))


class TestCover(ScoreTestCase):
    """總譜打開時略過封面"""

    COVER, MUSIC = MarkedPage(RED, 6), MarkedPage(GREEN, 20)

    def test_a_full_score_opens_at_the_first_page_with_music(self):
        inside = MarkedPage(CYAN, 19)
        window = self.window_with(self.pdf("總譜.pdf", self.COVER, inside, self.MUSIC, MarkedPage(BLUE, 30)), {})
        self.wait_for_color(window, GREEN)
        for _turn in range(4):
            scroll(self.view(window), -2400)
        self.wait_for_color(window, RED)

    def test_the_pages_show_before_the_whole_search_for_the_music_is_over(self):
        """前幾頁都沒有五線譜（例如簡譜）：看完八頁之前就看得到第一頁，換到別份也不必等"""
        slow = heavy_scan_pdf(os.path.join(self.outside, "簡譜.pdf"), pages=8, lines=6)
        window = self.window_with(self.pdf("總譜.pdf", MarkedPage(RED, 25)), {})
        self.wait_for_color(window, RED)
        self.core.import_piece(PieceImport("四季", "", slow, (VoiceImport("揚琴", self.pdf("揚琴.pdf", MarkedPage(BLUE))),)))
        self.wait_for(lambda: len(self.rows_of(window, "曲目")) == 2, "清單多一首")
        done = self.jobs_done(window)
        self.click_words(window, "曲目", "四季")
        self.wait_for(lambda: "8 頁" in self.words_on(window), "打開")
        self.wait_for(lambda: self.has_grain(window), "第一頁")
        self.wait_for(lambda: MusicJob(done[0].path, 2) in done, "接著找第三頁")
        first = next(index for index, job in enumerate(done) if isinstance(job, DrawJob))
        self.assertIsInstance(done[0], OpenJob)
        # 只先看兩頁就畫第一頁，其他六頁排在後面
        self.assertEqual({job.page for job in done[:first] if isinstance(job, MusicJob)}, {0, 1})
        self.click_words(window, "樂器表", "揚琴")
        before = len(done)
        self.wait_for_color(window, BLUE)
        # 換走的那一刻最多一頁看到一半；還沒看的不看了，揚琴不必等
        self.assertLessEqual(sum(isinstance(job, MusicJob) for job in done[before:]), 1)

    def jobs_done(self, window: QWidget) -> list:
        """畫譜的行程之後替看譜做好的每一件，依先後；一邊做一邊多"""
        view, done = self.view(window), []
        hear = view._hear

        def note(job, answer):
            """記下來，照樣交給看譜"""
            done.append(job)
            hear(job, answer)
        view._hear = note  # 先後在另一個行程決定，畫面上只看得到結果；量時間的話主機一忙就不準
        return done

    def has_grain(self, window: QWidget) -> bool:
        """掃描的第一頁畫出來了：紙上有灰的顆粒"""
        return self.shown(window).crop((60, 100, 160, 160)).getextrema()[0][0] < 255

    def test_someone_who_already_scrolled_is_not_pulled_back(self):
        """還在找第一頁有樂譜的，人就捲走了：找到之後不拉回去"""
        slow = heavy_scan_pdf(os.path.join(self.outside, "scan.pdf"), pages=4, lines=6)
        with pymupdf.open(slow) as doc, pymupdf.open(self.pdf("rest.pdf", self.COVER, self.MUSIC, *[MarkedPage(BLUE, 30)] * 3)) as rest:
            doc.insert_pdf(rest)
            doc.save(os.path.join(self.outside, "總譜.pdf"))
        window = self.window_with(os.path.join(self.outside, "總譜.pdf"), {})
        self.wait_for(lambda: "9 頁" in self.words_on(window), "打開")
        scroll(self.view(window), 120)
        place = self.view(window).verticalScrollBar().value()
        self.assertGreater(place, 0)
        self.wait_until_drawn(window)
        self.run_for(0.3)
        self.assertEqual(self.view(window).verticalScrollBar().value(), place, "被拉到別的地方了")

    def test_without_a_cover_it_opens_at_the_first_page(self):
        window = self.window_with(self.pdf("總譜.pdf", self.MUSIC, MarkedPage(BLUE, 30)), {})
        self.wait_for_color(window, GREEN)

    def test_without_any_music_in_the_first_pages_it_opens_at_the_first_page(self):
        window = self.window_with(self.pdf("總譜.pdf", *[self.COVER] * 8, self.MUSIC), {})
        self.wait_for_color(window, RED)

    def test_a_part_always_opens_at_the_first_page(self):
        window = self.window_with("", {"揚琴": self.pdf("揚琴.pdf", self.COVER, self.MUSIC)})
        self.click_words(window, "樂器表", "揚琴")
        self.wait_for_color(window, RED)

    def test_making_the_window_smaller_stays_at_the_start_until_someone_scrolls(self):
        window = self.window_with(self.pdf("總譜.pdf", self.COVER, self.MUSIC, *[MarkedPage(BLUE, 30)] * 3), {})
        self.wait_for_color(window, GREEN)
        window.resize(1000, 700)
        self.wait_for_color(window, GREEN)


class TestZoom(ScoreTestCase):
    """放大縮小：右下角的按鈕、鍵盤、滾輪、兩指開合與拖著看"""

    def setUp(self):
        super().setUp()
        dots = dotted_pdf(os.path.join(self.outside, "揚琴.pdf"), (RED, 0.5, 0.5), (BLUE, 0.3, 0.45))
        self.window = self.window_with("", {
            "揚琴": dots, "二胡": self.pdf("二胡.pdf", MarkedPage(CYAN, 25)), "高胡": self.pdf("高胡.pdf", MarkedPage(MAGENTA, 25)),
        })
        self.click_words(self.window, "樂器表", "揚琴")
        self.wait_for(lambda: self.spot_of(self.window, RED), "畫好")
        self.port = self.view(self.window).viewport()

    def assert_near(self, color: tuple, expected: tuple, within: float = 2):
        """這個顏色的方塊在畫面的這裡，差不到 within"""
        spot = self.spot_of(self.window, color)
        self.assertIsNotNone(spot, "不在畫面上")
        self.assertLessEqual(max(abs(one - other) for one, other in zip(spot, expected)), within, f"在 {spot}，不在 {expected}")

    def drag(self, start: tuple, end: tuple):
        """在譜上按住，從一點拖到另一點放開"""
        start, end = QPoint(*map(round, start)), QPoint(*map(round, end))
        QTest.mousePress(self.port, Qt.LeftButton, pos=start)
        self.assertEqual(self.port.cursor().shape(), Qt.ClosedHandCursor)
        for part in range(1, 5):
            QTest.mouseMove(self.port, start + (end - start) * part / 4)
        QTest.mouseRelease(self.port, Qt.LeftButton, pos=end)
        self.assertNotEqual(self.port.cursor().shape(), Qt.ClosedHandCursor)

    def test_pressing_plus_again_and_again_keeps_the_buttons_and_the_middle_in_place(self):
        middle = (self.port.width() / 2, self.port.height() / 2)
        self.drag(self.spot_of(self.window, RED), middle)
        self.assert_near(RED, middle)
        plus, percent = self.named_button(self.window, "放大"), self.percent(self.window)
        places = plus.geometry(), percent.geometry(), plus.parentWidget().geometry()
        seen = [percent.text()]
        for _step in range(9):
            QTest.mouseClick(plus, Qt.LeftButton)
            self.app.processEvents()
            seen.append(percent.text())
            self.assertEqual((plus.geometry(), percent.geometry(), plus.parentWidget().geometry()), places)
            self.assert_near(RED, middle)  # 還沒重畫，先拿舊的圖撐著
        self.assertEqual(seen, ["100%", "110%", "125%", "150%", "175%", "200%", "250%", "300%", "400%", "400%"])
        self.wait_until_drawn(self.window)
        self.assert_near(RED, middle)
        minus = self.named_button(self.window, "縮小")
        for _step in range(13):
            QTest.mouseClick(minus, Qt.LeftButton)
        self.app.processEvents()
        self.assertEqual(percent.text(), "50%")
        self.assertEqual((plus.geometry(), percent.geometry()), places[:2])
        QTest.mouseClick(percent, Qt.LeftButton)
        self.assertEqual(percent.text(), "100%")

    def test_holding_plus_down_keeps_zooming(self):
        plus = self.named_button(self.window, "放大")
        QTest.mousePress(plus, Qt.LeftButton)
        self.wait_for(lambda: self.percent(self.window).text() == "150%", "按著不放時一直放大")
        QTest.mouseRelease(plus, Qt.LeftButton)
        stopped = self.percent(self.window).text()
        self.run_for(0.5)
        self.assertEqual(self.percent(self.window).text(), stopped)

    def test_the_keyboard_zooms_and_leaves_the_voice_list_alone(self):
        sheet = self.drawn_list(self.window, "樂器表")
        sheet.setFocus()
        keypad = Qt.ControlModifier | Qt.KeypadModifier
        for key, held, expected in (
            (Qt.Key_Plus, Qt.ControlModifier, "110%"), (Qt.Key_Equal, Qt.ControlModifier, "125%"), (Qt.Key_Plus, keypad, "150%"),
            (Qt.Key_Minus, Qt.ControlModifier, "125%"), (Qt.Key_0, Qt.ControlModifier, "100%"),
        ):
            QTest.keyClick(sheet, key, held)
            self.assertEqual(self.percent(self.window).text(), expected)
        self.assertEqual(sheet.chosen(), sheet.current_key())
        self.assertIn("揚琴", self.words_on(self.window))

    def test_up_and_down_still_change_the_voice_after_the_mouse_used_the_zoom_buttons(self):
        for name in ("放大", "縮小"):
            QTest.mouseClick(self.named_button(self.window, name), Qt.LeftButton)
        QTest.mouseClick(self.percent(self.window), Qt.LeftButton)
        QTest.mouseClick(self.port, Qt.LeftButton)
        QTest.keyClick(QApplication.focusWidget(), Qt.Key_Down)
        self.wait_for_color(self.window, CYAN)

    def test_the_corner_between_the_scroll_bars_is_the_same_color_as_around_it(self):
        for _step in range(5):
            QTest.mouseClick(self.named_button(self.window, "放大"), Qt.LeftButton)
        self.wait_until_drawn(self.window)
        view = self.view(self.window)
        self.assertTrue(view.horizontalScrollBar().isVisible() and view.verticalScrollBar().isVisible())
        corner = view.grab().toImage().pixelColor(view.width() - 4, view.height() - 4).name()
        self.assertEqual(corner, look.colors().canvas)

    def test_the_wheel_with_ctrl_zooms_around_the_mouse(self):
        blue = self.spot_of(self.window, BLUE)
        for _turn in range(5):
            scroll(self.view(self.window), -120, QPointF(*blue), Qt.ControlModifier)
        self.assertGreater(int(self.percent(self.window).text().rstrip(PERCENT)), 200)
        self.wait_until_drawn(self.window)
        self.assert_near(BLUE, blue)
        for _turn in range(5):
            scroll(self.view(self.window), 120, QPointF(*blue), Qt.ControlModifier)
        self.assertEqual(self.percent(self.window).text(), "100%")

    def test_pinching_a_touchpad_zooms_a_little_at_a_time(self):
        blue = self.spot_of(self.window, BLUE)
        place = QPointF(*blue)
        for _part in range(60):
            QApplication.sendEvent(self.port, QNativeGestureEvent(
                Qt.ZoomNativeGesture, QPointingDevice.primaryPointingDevice(), 2, place, place, place, 0.01, QPointF(),
            ))
        self.assertIn(self.percent(self.window).text(), ("181%", "182%"))
        self.wait_until_drawn(self.window)
        self.assert_near(BLUE, blue)

    def test_the_next_score_is_just_as_big(self):
        def width_of(voice: str, color: tuple) -> int:
            """看這個聲部，量這個顏色多寬"""
            self.click_words(self.window, "樂器表", voice)
            self.wait_for_color(self.window, color)
            self.wait_until_drawn(self.window)
            left, _top, right, _bottom = self.area_of(self.window, color)
            return right - left
        before = width_of("二胡", CYAN)
        for _step in range(3):
            QTest.mouseClick(self.named_button(self.window, "放大"), Qt.LeftButton)
        width_of("高胡", MAGENTA)
        self.assertLessEqual(abs(width_of("二胡", CYAN) - before * 1.5), 4)  # 邊緣沒占滿的像素不算純色
        self.assertEqual(self.percent(self.window).text(), "150%")
        self.assertLessEqual(abs(self.spot_of(self.window, CYAN)[0] - self.port.width() / 2), 8)  # 左右還是看著中間


class TestDrawing(ScoreTestCase):
    """畫譜在另一個行程做"""

    def test_drawing_a_heavy_scan_does_not_hold_up_the_window(self):
        """換到很重的掃描譜：名稱與畫面立刻換掉，畫的時候主執行緒停住的時間遠短於畫一頁要的時間

        量的是這個行程算了多久：在這個行程裡畫的話，不管哪條執行緒畫，都會算在主執行緒停住的那一次裡。
        """
        scans = [heavy_scan_pdf(os.path.join(self.outside, f"scan{number}.pdf")) for number in range(3)]
        window = self.window_with(self.pdf("總譜.pdf", MarkedPage(RED)), {
            "二胡": scans[0], "中胡": scans[1], "高胡": scans[2], "揚琴": self.pdf("揚琴.pdf", MarkedPage(BLUE)),
        })
        self.wait_for_color(window, RED)
        sheet, longest = self.drawn_list(window, "樂器表"), 0
        for name in ("高胡", "二胡", "中胡"):
            self.click_words(window, "樂器表", name)
            self.assertIn(name, self.words_on(window))
            self.assertNotEqual(self.top_color(window), RED)
            end = time.monotonic() + 0.6
            while time.monotonic() < end or not self.view(window).is_drawn():
                started = time.process_time()
                self.app.processEvents()
                time.sleep(0.001)
                longest = max(longest, time.process_time() - started)
                self.assertLess(time.monotonic(), end + 60, "一直沒有畫出來")
        tick = 1 / 64 if sys.platform == "win32" else 0  # Windows 的這個鐘一格約 16 毫秒，量出來的可能多一格
        self.assertLess(longest - tick, self.time_to_draw(scans[0], round(self.view(window).width() * 0.9)) / 2)
        for _step in range(4):  # 一路按過去，畫面停在最後那一份
            QTest.keyClick(sheet, Qt.Key_Down)
        self.assertEqual(sheet.chosen(), sheet.current_key())

    def test_scores_still_show_after_the_drawing_process_is_killed(self):
        window = self.window_with(self.pdf("總譜.pdf", MarkedPage(RED)), {"揚琴": self.pdf("揚琴.pdf", MarkedPage(BLUE))})
        self.wait_for_color(window, RED)
        self.kill_drawing()
        self.click_words(window, "樂器表", "揚琴")
        self.wait_for_color(window, BLUE)

    def test_a_page_that_cannot_be_drawn_says_so_and_is_tried_again_next_time(self):
        """畫譜的行程一直當掉（例如記憶體不夠）：那一頁寫畫不出來，不會一直重試；下次點這個聲部再畫"""
        window = self.window_with(self.pdf("總譜.pdf", MarkedPage(RED)), {
            "二胡": heavy_scan_pdf(os.path.join(self.outside, "scan.pdf")),
        })
        self.wait_for_color(window, RED)
        self.wait_until_drawn(window)
        self.click_words(window, "樂器表", "二胡")
        self.wait_for(lambda: "1 頁" in self.words_on(window), "打開")
        def killed_until_it_gives_up() -> bool:
            """一直砍掉畫譜的行程，直到不再畫"""
            for process in multiprocessing.active_children():
                process.kill()
            return self.view(window).is_drawn()
        self.wait_for(killed_until_it_gives_up, "放棄這一頁")
        view = self.view(window)
        paper = self.shown(window).crop((60, look.PAPER_MARGIN + 10, view.width() - 60, view.height()))
        self.assertEqual(paper.crop((0, 0, 100, 100)).getextrema(), ((255, 255),) * 3)  # 沒有掃描的顆粒
        self.assertLess(min(low for low, _high in paper.getextrema()), 200, "沒有寫字")
        self.click_words(window, "樂器表", "總譜")
        self.click_words(window, "樂器表", "二胡")
        self.wait_until_drawn(window)
        self.assertLess(self.shown(window).crop((60, 60, 160, 160)).getextrema()[0][0], 255)

    def test_something_else_going_wrong_with_one_page_does_not_stop_the_others(self):
        """收下畫好的一頁時記憶體不夠：再試一次就有，之後的照畫"""
        window = self.window_with(self.pdf("總譜.pdf", MarkedPage(RED)), {
            "揚琴": self.pdf("揚琴.pdf", MarkedPage(BLUE)), "二胡": self.pdf("二胡.pdf", MarkedPage(CYAN)),
        })
        self.wait_for_color(window, RED)
        with out_of_memory(times=1):
            self.click_words(window, "樂器表", "揚琴")
            self.wait_for_color(window, BLUE)
        with out_of_memory(times=1000):
            self.click_words(window, "樂器表", "二胡")
            self.wait_for(lambda: "二胡的譜打不開" in self.words_on(window), "放棄這一份")
        self.click_words(window, "樂器表", "總譜")
        self.click_words(window, "樂器表", "二胡")
        self.wait_for_color(window, CYAN)

    def test_when_the_drawing_process_cannot_start_the_file_is_not_blamed(self):
        window = self.window_with(self.pdf("總譜.pdf", MarkedPage(RED)), {"揚琴": self.pdf("揚琴.pdf", MarkedPage(BLUE))})
        self.wait_for_color(window, RED)
        self.addCleanup(multiprocessing.spawn.set_executable, multiprocessing.spawn.get_executable())
        multiprocessing.spawn.set_executable(os.path.join(self.outside, "沒有這個程式"))
        self.kill_drawing()
        self.click_words(window, "樂器表", "揚琴")
        self.wait_for(lambda: "揚琴的譜打不開" in self.words_on(window), "打不開的原因")
        self.assertTrue(any(words.startswith("畫譜的程式跑不起來") for words in self.words_on(window)), self.words_on(window))
        self.assertFalse(any("檔案" in words for words in self.words_on(window)), self.words_on(window))

    def test_the_file_is_free_once_opened(self):
        """打開之後不佔著檔案、也不再讀它：Windows 上換得掉、刪得掉。把內容清掉，後面的頁照樣畫得出來"""
        window = self.window_with(self.pdf("總譜.pdf", *[MarkedPage(RED, 25)] * 9, *[MarkedPage(GREEN, 25)] * 3), {})
        self.wait_for_color(window, RED)
        self.wait_until_drawn(window)
        with open(self.core.score_path(self.core.view.piece(self.core.view.pieces[0].id).score.md5), "wb") as f:
            f.write(b"")
        self.view(window).verticalScrollBar().triggerAction(QAbstractSlider.SliderToMaximum)
        self.wait_until_drawn(window)
        self.assertIsNotNone(self.area_of(window, GREEN))

    def test_what_can_be_seen_is_drawn_first(self):
        """捲到第二頁再放大一點：看得到的第二頁先畫，剛好在上面看不到的第一頁後畫"""
        window = self.window_with("", {"二胡": heavy_scan_pdf(os.path.join(self.outside, "scan.pdf"), pages=3)})
        self.click_words(window, "樂器表", "二胡")
        self.wait_until_drawn(window)
        view = self.view(window)
        down = view.verticalScrollBar()
        whole = down.maximum() + view.viewport().height() - 2 * look.PAPER_MARGIN + look.PAPER_GAP  # 三頁，各連著一個間隔
        down.setValue(look.PAPER_MARGIN + whole // 3 - 10)
        scroll(view, -120, QPointF(300, 10), Qt.ControlModifier)
        self.wait_until_drawn(window)
        down.setValue(down.value() - 100)
        self.assertFalse(view.is_drawn(), "看不到的先畫了")

    def test_only_so_many_drawn_pages_are_kept(self):
        """畫好的最多留 200 MB：剛看過的還在，隔了一百多頁的要重畫"""
        window = self.window_with(self.pdf("總譜.pdf", *[MarkedPage(RED, 25)] * 160), {})
        self.wait_for_color(window, RED)
        self.wait_until_drawn(window)
        down = self.view(window).verticalScrollBar()
        page = (down.maximum() + down.pageStep()) // 160
        def go_to(number: int) -> bool:
            """捲到第幾頁，說出是不是馬上就有"""
            down.setValue(number * page)
            ready = self.view(window).is_drawn()
            self.wait_until_drawn(window)
            return ready
        for number in range(1, 6):
            go_to(number)
        self.assertTrue(go_to(0), "剛看過的不必重畫")
        for number in range(1, 150):
            go_to(number)
        self.assertTrue(go_to(147), "剛看過的不必重畫")
        self.assertFalse(go_to(0), "留了超過 200 MB")

    def kill_drawing(self):
        """畫譜的行程被系統結束"""
        for process in multiprocessing.active_children():
            process.kill()
            process.join()

    def test_closing_the_window_leaves_no_process_behind(self):
        window = self.window_with(heavy_scan_pdf(os.path.join(self.outside, "scan.pdf")), {})
        self.wait_for(multiprocessing.active_children, "畫譜的行程")
        self.assertTrue(window.close())
        self.assertEqual(multiprocessing.active_children(), [])

    def test_the_drawing_process_ends_when_the_program_crashes(self):
        window, drawing = hold_window(self.pdf("總譜.pdf", MarkedPage(RED, 25)), self.outside)
        try:
            self.assertTrue(is_running(drawing))
        finally:
            window.kill()
            window.wait(30)
            window.stdout.close()
        self.wait_for(lambda: not is_running(drawing), "畫譜的行程自己結束")

    def test_what_is_on_screen_is_exactly_what_was_drawn(self):
        """螢幕縮放 100%、125%、150%：螢幕上的跟直接畫的逐點相同，紙也剛好在該在的地方；打開時與捲到第二頁時都是"""
        for scale in ("1", "1.25", "1.5"):
            with self.subTest(scale=scale):
                self.check_paper(framed_pdf(os.path.join(self.outside, "framed.pdf")), scale)

    def test_moving_to_a_screen_with_another_scaling_draws_it_again(self):
        self.check_paper(framed_pdf(os.path.join(self.outside, "framed.pdf")), "1.5", from_another_screen=True)

    def check_paper(self, pdf: str, scale: str, **how):
        """抓下主視窗，兩張圖上的紙都在該在的地方、跟直接畫的逐點相同

        Args:
            pdf: 哪一份譜
            scale: 螢幕縮放的倍數
            how: 見 grab_window
        """
        grabbed = grab_window(pdf, scale, self.outside, **how)
        self.assertGreater(grabbed.wide, 400)
        for page, picture in enumerate((grabbed.first, grabbed.second), start=1):
            box = self.paper_on(picture, float(scale), page)
            self.assertEqual((box[0], box[2] - box[0]), (grabbed.left, grabbed.wide), f"第 {page} 頁的左緣與寬")
            self.assertEqual(self.difference(picture, box, pdf, page, grabbed.wide), 0, f"第 {page} 頁")
            with Image.open(picture) as window, Image.open(on_screen(picture)) as screen:
                seen = screen.convert("RGB")
                self.assertEqual(ImageChops.difference(window.convert("RGB").crop((0, 0, *seen.size)), seen).getbbox(), None)
        self.assertEqual(self.paper_on(grabbed.first, float(scale))[1], grabbed.top)

    def test_a_page_too_big_to_draw_in_one_go_has_no_seams(self):
        """放到 400%：一頁分成好幾塊畫，接起來跟整頁一次畫的一樣，差的只有斜線邊緣的深淺"""
        pdf = framed_pdf(os.path.join(self.outside, "framed.pdf"))
        grabbed = grab_window(pdf, "1", self.outside, zoom="4")
        left, top, right, bottom = self.paper_on(grabbed.first, 1, whole=False)
        self.assertEqual((left, top), (grabbed.left, grabbed.top))
        self.assertLess(self.difference(grabbed.first, (left, top, right, bottom), pdf, 1, grabbed.wide), 40)
        margin = look.PAPER_MARGIN
        box, inside = (left - margin, top - margin, right, bottom), SCROLLED - margin
        self.assertGreater(inside + min(box[2] - box[0], box[3] - box[1]), 1100, "看不到兩塊相接的地方")
        self.assertLess(self.difference(grabbed.second, box, pdf, 1, grabbed.wide, (inside, inside)), 40)

    def paper_on(self, picture: str, scale: float, page: int = 1, whole: bool = True) -> tuple:
        """紙在圖的哪裡（左、上、右、下）：從黑框的左上角到右邊的框，下面到右下角的按鈕上面

        Args:
            picture: 整個視窗的圖
            scale: 螢幕縮放的倍數
            page: 捲到第幾頁
            whole: 右邊的框看得到；看不到時取到捲軸前面
        """
        with Image.open(picture) as opened:
            window = opened.convert("L")
        dark = lambda x, y: window.getpixel((x, y)) < 120
        bottom, edge = window.height - round(60 * scale), window.width - round(20 * scale)
        start = round((look.RAIL_WIDTH + look.LIST_WIDTH + look.SHEET_WIDTH) * scale)
        upright = [x for x in range(start, edge) if dark(x, bottom - 3) and dark(x, bottom - 43)]
        left, right = upright[0], upright[-1] + 1 if whole else edge
        above = look.TOP if page == 1 else look.TOP + PAGE_TOP - look.PAPER_GAP // 2
        top = next(y for y in range(round(above * scale), bottom) if dark(left + 20, y) and dark(left + 60, y))
        return left, top, right, bottom

    def difference(self, picture: str, box: tuple, pdf: str, page: int, wide: int, at: tuple = (0, 0)) -> int:
        """圖上的紙跟直接畫的，差最多的一點差多少；加深照規格 #155 的數字

        Args:
            picture: 整個視窗的圖
            box: 比圖上的哪一塊
            pdf: 哪一份譜
            page: 第幾頁
            wide: 直接把整頁畫成幾個像素寬
            at: 那一塊的左上角是紙的哪裡（像素）
        """
        scale = wide / A4[0]
        with pymupdf.open(pdf) as doc:
            drawn = doc[page - 1].get_pixmap(matrix=pymupdf.Matrix(scale, scale), alpha=False)
            if scale < 2.2:
                drawn.gamma_with(1.6 - 0.6 * max(0, scale - 1) / 1.2)
            direct = Image.frombytes("RGB", (drawn.width, drawn.height), drawn.samples)
        with Image.open(picture) as opened:
            paper = opened.convert("RGB").crop(box)
        same = direct.crop((*at, at[0] + paper.width, at[1] + paper.height))
        return max(high for _low, high in ImageChops.difference(paper, same).getextrema())


def is_running(pid: int) -> bool:
    """這個編號的行程還在不在；結束了還沒收掉的不算"""
    if sys.platform == "win32":
        listed = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH"], capture_output=True, text=True, check=True)
        return str(pid) in listed.stdout
    try:
        with open(f"/proc/{pid}/stat", encoding="utf-8") as f:
            return f.read().rpartition(")")[2].split()[0] != "Z"
    except (FileNotFoundError, ProcessLookupError):  # 後者是打開之後、讀之前剛好結束
        return False


class TestFolding(ScoreTestCase):
    """收起譜，只留清單"""

    def test_the_score_folds_away_and_comes_back(self):
        window = self.window_with(self.pdf("總譜.pdf", MarkedPage(RED)), {"揚琴": self.pdf("揚琴.pdf", MarkedPage(BLUE))})
        self.wait_for_color(window, RED)
        sheet = self.drawn_list(window, "樂器表")
        before = sheet.width()
        self.click(window, "收起譜")
        self.assertEqual([view for view in window.findChildren(ScoreView) if view.isVisible()], [])
        self.assertGreater(sheet.width(), window.width() - look.LIST_WIDTH - 2 * look.RAIL_WIDTH)
        self.click_words(window, "樂器表", "揚琴")
        window.resize(window.width() - 100, window.height())
        self.app.processEvents()
        self.assertGreater(sheet.width(), before)
        self.click(window, "看譜")
        self.wait_for_color(window, BLUE)
        self.assertEqual(sheet.width(), before)

    def test_up_and_down_still_change_the_voice_after_the_mouse_folded_the_score(self):
        window = self.window_with(self.pdf("總譜.pdf", MarkedPage(RED)), {"揚琴": self.pdf("揚琴.pdf", MarkedPage(BLUE))})
        self.click_words(window, "樂器表", "總譜")
        self.click(window, "收起譜")
        QTest.keyClick(QApplication.focusWidget(), Qt.Key_Down)
        self.click(window, "看譜")
        self.wait_for_color(window, BLUE)
        QTest.keyClick(QApplication.focusWidget(), Qt.Key_Up)
        self.wait_for_color(window, RED)

    def test_folding_the_list_leaves_no_gap_when_the_score_is_folded_too(self):
        window = self.window_with(self.pdf("總譜.pdf", MarkedPage(RED)), {})
        window.resize(1000, 700)
        self.click(window, "收起譜")
        self.click(window, "收起清單")
        sheet = self.drawn_list(window, "樂器表")
        self.assertEqual(sheet.mapTo(window, sheet.rect().topRight()).x(), window.width() - 1)

    def test_the_keyboard_can_fold_and_unfold_again_and_again(self):
        window = self.window_with(self.pdf("總譜.pdf", MarkedPage(RED)), {})
        self.button(window, "收起譜").setFocus()
        for words in ("看譜", "收起譜", "看譜"):
            QTest.keyClick(QApplication.focusWidget(), Qt.Key_Return)
            self.app.processEvents()
            self.assertIs(QApplication.focusWidget(), self.button(window, words))


class TestScorePaneLayout(ScoreTestCase):
    """上方只有一排；很窄時按鈕只留字，不截字"""

    def test_narrow_buttons_keep_their_words_and_drop_the_icon(self):
        window = self.window_with(self.pdf("總譜.pdf", MarkedPage(RED)), {})
        self.wait_for(lambda: "1 頁" in self.words_on(window), "頁數")
        self.assertFalse(self.button(window, "收起譜").icon().isNull())
        window.resize(900, 700)
        self.assertNotIn("1 頁", self.words_on(window))
        self.assertTrue(self.button(window, "收起譜").icon().isNull())
        self.assertIn("總譜", self.words_on(window))
        window.resize(1300, 700)
        self.assertIn("1 頁", self.words_on(window))
        self.assertFalse(self.button(window, "收起譜").icon().isNull())

    def test_what_fits_is_looked_at_again_when_the_letters_change(self):
        """寬度不變、字變寬又變回來：那一排寫得下什麼，跟重新拉到這個寬度一樣"""
        window = self.window_with(self.pdf("總譜.pdf", MarkedPage(RED)), {"口白": self.pdf("口白.pdf", MarkedPage(BLUE))})
        window.resize(1400, 700)
        self.click_words(window, "樂器表", "口白")
        self.wait_for(lambda: "1 頁" in self.words_on(window), "頁數")

        def shown() -> list:
            """那一欄看得到的字，與按鈕有沒有圖示"""
            pane = window.findChild(ScorePane)
            return self.words_on(pane) + [(each.text(), each.icon().isNull()) for each in pane.findChildren(PushButton) if each.isVisible()]

        def shown_after_pulling(width: int) -> list:
            """重新拉到這個寬度"""
            for there in (width + 1, width):
                window.resize(there, 700)
                self.app.processEvents()
            return shown()
        for language in ("zh_TW", "en"):
            window.go(Place.SETTINGS)
            self.choose(window, "介面語言" if get_locale() == "zh_TW" else "Language", language)
            window.go(Place.CATALOG)
            different = 0
            for width in WIDTHS[::2]:
                with self.subTest(language=language, width=width):
                    normal = shown_after_pulling(width)
                    with wider_letters(window, 130):
                        wide = shown()
                        self.assertEqual(wide, shown_after_pulling(width), "字變寬")
                    self.assertEqual(shown(), normal, "字變回來")
                    different += wide != normal
            self.assertGreater(different, 0, "沒有一種寬度量得到放不下的")

    def test_every_state_is_tidy_and_within_reach_of_the_keyboard(self):
        """看著一份、缺譜、不在這台電腦上、打不開、收起來：中英文各一次"""
        name = "竹笛 I 兼口笛與簫、壎，第二樂章起換新笛"
        window = self.window_with(self.pdf("總譜.pdf", *[MarkedPage(RED, 25)] * 12), {
            name: "", "揚琴": self.pdf("揚琴.pdf", MarkedPage(BLUE)), "二胡": self.pdf("二胡.pdf", MarkedPage(CYAN)),
        })
        gone, broken = (self.core.score_path(voice.md5) for voice in self.core.view.piece(self.core.view.pieces[0].id).voices[1:])
        os.remove(gone)
        with open(broken, "wb") as f:
            f.write(b"not a pdf")
        for language in ("zh_TW", "en"):
            window.go(Place.SETTINGS)
            self.choose(window, "介面語言" if get_locale() == "zh_TW" else "Language", language)
            window.go(Place.CATALOG)
            for voice, words in (
                (t("library.score"), t("score.pages", count=12)), (name, t("score.missing", name=name)),
                ("揚琴", t("score.not_here", name="揚琴")), ("二胡", t("score.unreadable", name="二胡")),
            ):
                window.resize(1400, 700)
                self.click_words(window, t("library.sheet"), voice)
                self.wait_for(lambda: words in self.words_on(window), words)
                with self.subTest(language=language, voice=voice):
                    self.assertEqual(layout_problems(window.centralWidget()), [])
                    self.assertEqual(out_of_keyboard_reach(window), [])
            self.click(window, t("score.hide"))
            with self.subTest(language=language, voice="收起來"):
                self.assertEqual(layout_problems(window.centralWidget()), [])
                self.assertEqual(out_of_keyboard_reach(window), [])
            self.click(window, t("score.show"))

    def test_the_keyboard_scrolls_the_score_and_shows_where_it_is(self):
        window = self.window_with(self.pdf("總譜.pdf", *[MarkedPage(RED, 25)] * 4), {})
        self.wait_for_color(window, RED)
        view, outline = self.view(window), look.colors().accent_text
        corner = lambda: view.viewport().grab().toImage().pixelColor(0, 0).name()
        self.assertNotEqual(corner(), outline)
        for _step in range(20):
            QTest.keyClick(QApplication.focusWidget() or window, Qt.Key_Tab)
            if view.hasFocus():
                break
        self.assertEqual(corner(), outline)
        for _step in range(30):
            QTest.keyClick(view, Qt.Key_Down)
        self.assertNotEqual(self.top_color(window), RED)


if __name__ == "__main__":
    unittest.main()
