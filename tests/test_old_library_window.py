# -*- coding: utf-8 -*-
"""
主視窗的「搬舊的譜庫進來」：從設定選資料夾、讀到一首列一首、勾選、單獨看一首、一次匯入與復原
"""
import os
import shutil
import sys
import threading
import time
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'src'))

from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest

from core.catalog_import import PieceImport, VoiceImport
from core.import_draft import ScoreFile
from core.locale import get_locale
from services import old_library
from services.catalog_core import CatalogCore
from tests.failing_writes import SlowCopies
from tests.page_layout import layout_problems, out_of_keyboard_reach
from tests.synthetic_pdfs import encrypted_pdf
from tests.test_catalog_speed import TIMES, fixed_work, spent
from tests.test_library_window import LibraryTestCase
from ui.app.parts import Switch
from ui.app.window import Place

LIST = "舊的譜庫裡的每一首"
CHOOSE, LOOK, BACK = "選資料夾…", "看這首", "回到清單"


class SlowReading:
    """讀的時候由測試放行：一次放一份"""

    def __init__(self):
        """一開始一份都不放"""
        self._gate, self._is_open = threading.Semaphore(0), False
        self._probed = old_library.probed

    def __call__(self, path):
        """代替 probed"""
        if not self._is_open:
            self._gate.acquire()
        return self._probed(path)

    def let(self, count: int):
        """放行幾份"""
        for _each in range(count):
            self._gate.release()

    def finish(self):
        """不再擋"""
        self._is_open = True
        self.let(1000)


class OldLibraryCase(LibraryTestCase):
    """使用者有一個舊的譜庫"""

    def old(self, *files: str) -> str:
        """舊的譜庫，連同裡面的檔"""
        return self.folder("舊譜庫", *files)

    def start(self, folder: str, window=None):
        """從設定選這個資料夾"""
        window = window or self.open_window()
        self.picker.chosen_folder = folder
        window.go(Place.SETTINGS)
        self.click(window, CHOOSE)
        return window

    def opened(self, *files: str):
        """打開視窗，選舊的譜庫，等它讀完"""
        window = self.start(self.old(*files))
        self.wait_read(window)
        return window

    def wait_read(self, window):
        """等讀完：不必看畫面上的字，看還有沒有在讀"""
        self.wait_for(lambda: window._old._task is None, "讀完")

    def slowly(self) -> SlowReading:
        """讀的時候一份一份放行"""
        slow = SlowReading()
        patched = mock.patch.object(old_library, "probed", slow)
        patched.start()
        self.addCleanup(patched.stop)
        self.addCleanup(slow.finish)
        return slow

    def listed(self, window) -> list:
        """清單每一列的字，不含「看這首」"""
        return [[words for words in row if words != LOOK] for row in self.rows_of(window, LIST)]

    def checks(self, window) -> dict:
        """有勾選盒的每一列：曲名 → 勾了沒有"""
        drawn = self.drawn_list(window, LIST)
        found = {}
        for row in range(drawn.count()):
            box = next((text.words for text in drawn.texts_in(row) if text.icon), None)
            if box is not None:
                found[next(text.words for text in drawn.texts_in(row) if not text.icon and text.words != LOOK)] = box
        return found

    def titles(self) -> list:
        """譜庫裡有哪幾首"""
        return sorted(piece.title for piece in self.catalogs.core.view.pieces)

    def accept_all(self, window, count: int):
        """按「匯入 N 首」，等它放好"""
        self.click(window, f"匯入 {count} 首")
        self.wait_for(lambda: window._catalog._task is None, "放好")


class TestMovingIn(OldLibraryCase):
    """從選資料夾到放進譜庫"""

    def test_three_sections_and_one_undo(self):
        """分三段，寫出原因；匯入勾著的算一步，復原之後人還在清單上"""
        window = self.start(self.old(
            "月夜/總譜.pdf", "月夜/二胡.pdf", "湖畔組曲/第一樂章/梆笛.pdf", "湖畔組曲/第二樂章/梆笛.pdf",
            "山歌/二胡.pdf", "山歌/二胡 .pdf", "月光曲/曲笛.pdf", "舊倉庫/月光曲/梆笛.pdf",
        ))
        self.wait_read(window)
        self.assertEqual(self.listed(window), [
            ["認得出來的　2 首"], ["月夜", "1 份分譜　總譜"], ["湖畔組曲", "2 個樂章　2 份分譜　沒有總譜"],
            ["要看一下的　3 首"], ["山歌", "2 份分譜　沒有總譜", "有兩份是同一個聲部：二胡"],
            ["月光曲", "1 份分譜　沒有總譜", "有 2 首同名的，這首在「舊譜庫/月光曲」資料夾"],
            ["月光曲", "1 份分譜　沒有總譜", "有 2 首同名的，這首在「舊倉庫/月光曲」資料夾"],
        ])
        self.accept_all(window, 2)
        self.assertEqual(self.titles(), ["月夜", "湖畔"])
        self.assertEqual(self.listed(window)[-3:], [
            ["已經在譜庫裡　2 首"], ["月夜", "1 份分譜　總譜"], ["湖畔組曲", "2 個樂章　2 份分譜　沒有總譜"],
        ])
        self.assertIn("匯入了 2 首", self.words_on(window))
        self.assertFalse(self.button(window, "匯入").isEnabled())
        window.undo()
        self.assertEqual(self.titles(), [])
        self.assertEqual(self.checks(window), {"認得出來的　2 首": "勾著", "月夜": "勾著", "湖畔組曲": "勾著"})

    def test_listed_as_soon_as_read_and_the_window_still_works(self):
        """讀到一首列一首，寫第幾首；還在讀的時候按不下匯入，但是勾選、換頁照樣能用，換到別頁也看得到讀到第幾首"""
        slow = self.slowly()
        window = self.start(self.old("月夜/二胡.pdf", "山歌/二胡.pdf", "漁歌/二胡.pdf"))
        slow.let(1)
        self.wait_for(lambda: "讀了 1／3 首" in self.words_on(window), "第一首")
        first = self.listed(window)[1][0]
        self.assertEqual(self.listed(window)[0], ["認得出來的　1 首"])
        self.click_words(window, LIST, first)
        self.assertEqual(self.checks(window)[first], "沒有勾")
        self.assertFalse(self.button(window, "匯入").isEnabled())
        window.go(Place.SETTINGS)
        self.assertIn("正在讀舊的譜庫，讀了 1／3 首", self.words_on(window))
        slow.let(1)
        self.wait_for(lambda: "正在讀舊的譜庫，讀了 2／3 首" in self.words_on(window), "第二首")
        slow.finish()
        self.wait_for(lambda: "舊的譜庫讀好了，共 3 首" in self.words_on(window), "讀完")
        self.click(window, "去看")
        self.assertEqual(self.checks(window)[first], "沒有勾")
        self.accept_all(window, 2)
        self.assertNotIn(first, self.titles())

    def test_stopping_and_closing_and_going_on(self):
        """停下來，讀好的留著也放得進去；關閉之後再選同一個資料夾，放過的在最下面"""
        slow = self.slowly()
        folder = self.old("月夜/二胡.pdf", "山歌/二胡.pdf", "漁歌/二胡.pdf")
        window = self.start(folder)
        slow.let(1)
        self.wait_for(lambda: "讀了 1／3 首" in self.words_on(window), "第一首")
        self.click(window, "停下來")
        self.assertIn("停下來了，還有 2 首沒有讀", self.words_on(window))
        self.accept_all(window, 1)
        done, = self.titles()
        self.click(window, "關閉")
        slow.finish()
        self.start(folder, window)
        self.wait_read(window)
        self.assertEqual([self.listed(window)[0], *self.listed(window)[-2:]], [
            ["認得出來的　2 首"], ["已經在譜庫裡　1 首"], [done, "1 份分譜　沒有總譜"],
        ])

    def test_look_at_one_and_come_back(self):
        """按「看這首」到匯入頁改好，回到清單就變成認得出來的；放好的也回到清單，算自己的一步"""
        window = self.opened("山歌/二胡.pdf", "山歌/二胡 .pdf", "望春風/二胡.pdf", "望春風/二胡 .pdf")
        self.click_words(window, LIST, "山歌", LOOK)
        self.wait_for_import_page(window)
        self.click_words(window, "譜", "二胡", "更改")
        self.pick_from_menu("不要")
        self.click(window, BACK)
        self.assertEqual(self.listed(window)[:2], [["認得出來的　1 首"], ["山歌", "1 份分譜　沒有總譜"]])
        self.click_words(window, LIST, "望春風", LOOK)
        self.wait_for_import_page(window)
        self.assertEqual(self.field(window, "曲名").text(), "望春風")
        self.click_words(window, "譜", "二胡", "更改")
        self.pick_from_menu("不要")
        self.click(window, "匯入譜庫")
        self.wait_for(lambda: window._catalog._task is None, "放好")
        self.assertEqual(self.titles(), ["望春風"])
        self.assertEqual(self.listed(window)[-2:], [["已經在譜庫裡　1 首"], ["望春風", "1 份分譜　沒有總譜"]])
        window.undo()
        self.assertEqual([row[0] for row in self.listed(window)], ["認得出來的　2 首", "山歌", "望春風"])

    def test_a_same_title_is_chosen_there(self):
        """譜庫已經有同名的：單獨看時選好怎麼放，回到清單就可以跟別首一起放"""
        path = os.path.join(self.folder("原本的", "高胡.pdf"), "高胡.pdf")
        self.open_core().import_piece(PieceImport("望春風", "", "", (VoiceImport("高胡", path),)))
        window = self.opened("望春風/二胡.pdf", "月夜/二胡.pdf")
        self.assertIn(["望春風", "1 份分譜　沒有總譜", "譜庫已經有同名的"], self.listed(window))
        self.click_words(window, LIST, "望春風", LOOK)
        self.wait_for_import_page(window)
        self.assertFalse(self.button(window, "匯入譜庫").isEnabled())
        self.click_words(window, "譜庫已經有同名的", "不是，只是同名")
        self.type_words(self.field(window, "作曲家"), "鄧雨賢")
        self.click(window, BACK)
        self.accept_all(window, 2)
        self.assertEqual(self.titles(), ["月夜", "望春風", "望春風"])

    def test_why_is_written_there_too(self):
        """匯入頁上看不出來的原因，單獨看時也寫著；改好了就不寫"""
        window = self.opened("月夜/二胡.pdf", "月夜/0312.pdf")
        self.click_words(window, LIST, "月夜", LOOK)
        self.wait_for_import_page(window)
        self.assertIn("1 份認不出是什麼聲部", self.words_on(window))
        self.click_words(window, "譜", "0312")
        self.rename_to(window, "高胡")
        self.assertNotIn("1 份認不出是什麼聲部", self.words_on(window))
        self.click(window, BACK)
        self.assertEqual(self.listed(window)[0], ["認得出來的　1 首"])

    def test_leaving_the_one_being_looked_at_keeps_it(self):
        """看到一半去別頁：改的都在曲目清單上；從設定回到清單，曲目清單上就不留了"""
        window = self.opened("山歌/二胡.pdf", "山歌/二胡 .pdf")
        self.click_words(window, LIST, "山歌", LOOK)
        self.wait_for_import_page(window)
        self.field(window, "曲名").selectAll()
        self.type_words(self.field(window, "曲名"), "小調")
        window.go(Place.SETTINGS)
        self.click(window, BACK)
        self.assertEqual(self.listed(window)[1][0], "小調")
        window.go(Place.CATALOG)
        self.assertNotIn("作曲", self.words_on(window))

    def test_one_that_does_not_go_in_does_not_stop_the_others(self):
        """放不進去的那一首留在清單上寫出原因，上方說是哪一首；其他的放好了"""
        folder = self.old("月夜/二胡.pdf", "山歌/二胡.pdf")
        window = self.start(folder)
        self.wait_read(window)
        os.remove(os.path.join(folder, "山歌", "二胡.pdf"))
        self.accept_all(window, 2)
        self.assertEqual(self.titles(), ["月夜"])
        words = self.words_on(window)
        self.assertIn("沒有放進譜庫：山歌", words)
        self.assertIn("匯入了 1 首，1 首沒有放進去", words)
        self.assertIn(["山歌", "1 份分譜　沒有總譜", "沒有放進去：檔案不在了"], self.listed(window))

    def test_the_folder_goes_away(self):
        """讀到一半拔掉：上方說不見了，讀好的還在；接回去按「再讀一次」"""
        slow = self.slowly()
        folder = self.old("月夜/二胡.pdf", "山歌/二胡.pdf", "漁歌/二胡.pdf")
        window = self.start(folder)
        self.wait_for(lambda: "讀了 0／3 首" in self.words_on(window), "開始讀")
        os.rename(folder, folder + "拔掉了")
        slow.finish()
        self.wait_read(window)
        self.assertIn("讀到一半，「舊譜庫」不見了；讀好的還在。接回去再讀一次", self.words_on(window))
        os.rename(folder + "拔掉了", folder)
        self.click(window, "再讀一次")
        self.wait_read(window)
        self.assertEqual(self.listed(window)[0], ["認得出來的　3 首"])

    def test_not_finished_is_not_said_to_be_finished_elsewhere(self):
        """人在別頁時資料夾不見了、停下來：上方不說成讀好了"""
        slow = self.slowly()
        folder = self.old("月夜/二胡.pdf", "山歌/二胡.pdf", "漁歌/二胡.pdf")
        window = self.start(folder)
        self.wait_for(lambda: "讀了 0／3 首" in self.words_on(window), "開始讀")
        window.go(Place.SETTINGS)
        slow.let(1)
        self.wait_for(lambda: "正在讀舊的譜庫，讀了 1／3 首" in self.words_on(window), "讀好一首")
        self.click(window, "停下來")
        self.assertIn("停下來了，還有 2 首沒有讀", self.words_on(window))
        self.click(window, "去看")
        self.click(window, "關閉")
        self.start(folder, window)
        self.wait_for(lambda: "讀了 0／3 首" in self.words_on(window), "開始讀")
        window.go(Place.SETTINGS)
        os.rename(folder, folder + "拔掉了")
        slow.finish()
        self.wait_read(window)
        words = self.words_on(window)
        self.assertTrue([each for each in words if "「舊譜庫」不見了" in each], words)
        self.assertFalse([each for each in words if "讀好了" in each], words)

    def test_empty_folder_and_what_was_not_read(self):
        """沒有譜的資料夾說一聲；讀不到的自成一段"""
        window = self.opened("說明.txt")
        self.assertIn("這個資料夾裡沒有譜", self.words_on(window))
        self.click(window, "關閉")
        folder = self.old("月夜/二胡.pdf")
        with open(os.path.join(folder, "壞掉的.zip"), "wb") as f:
            f.write(b"broken")
        self.start(folder, window)
        self.wait_read(window)
        self.assertEqual(self.listed(window)[-2:], [["沒有讀的　1 個"], ["壞掉的.zip", "舊譜庫", "壞掉了"]])
        self.assertIn("略過 1 個不是 PDF 的檔", self.words_on(window))

    def test_closing_the_window_while_reading(self):
        """還在讀的時候關視窗：不等它讀完，也不會有東西沒人接"""
        self.slowly()
        window = self.start(self.old("月夜/二胡.pdf", "山歌/二胡.pdf"))
        self.wait_for(lambda: "讀了 0／2 首" in self.words_on(window), "開始讀")
        with mock.patch("ui.app.old_library_page.CLOSE_WAIT_SECONDS", 0.05):
            self.assertTrue(window.close())


class TestVersionsAndSuites(OldLibraryCase):
    """認不準的在「看這首」裡改成人要的樣子"""

    def test_two_versions_become_two_editions(self):
        """「望春風/舊版」與「望春風/新版」：先放一個，另一個選「另一個版本」，兩個叫什麼都填好了"""
        window = self.opened("望春風/舊版/二胡.pdf", "望春風/新版/二胡.pdf")
        why = "這首有 2 個版本，這個在「望春風/{}版」資料夾"
        self.assertEqual(self.listed(window), [
            ["要看一下的　2 首"], ["望春風", "1 份分譜　沒有總譜", why.format("新")], ["望春風", "1 份分譜　沒有總譜", why.format("舊")],
        ])
        self.click_words(window, LIST, why.format("舊"), LOOK)
        self.wait_for_import_page(window)
        self.click(window, "匯入譜庫")
        self.wait_for(lambda: window._catalog._task is None, "放好")
        self.click_words(window, LIST, "譜庫已經有同名的", LOOK)
        self.wait_for_import_page(window)
        self.click_words(window, "譜庫已經有同名的", "就是沒寫作曲家的「望春風」，另一個版本")
        self.assertEqual((self.field(window, "這份叫什麼").text(), self.field(window, "原本那份叫什麼").text()), ("新版", "舊版"))
        self.click(window, "匯入譜庫")
        self.wait_for(lambda: window._catalog._task is None, "放好")
        piece, = self.catalogs.core.view.pieces
        self.assertEqual([edition.name for edition in self.catalogs.core.view.piece(piece.id).all_editions], ["舊版", "新版"])
        self.assertEqual(self.listed(window)[0], ["已經在譜庫裡　2 首"])

    def test_maybe_a_suite_can_be_said_so_or_not(self):
        """看不出是不是同一套的放在一起看：說是，回到清單就可以放；說不是，各自一首"""
        window = self.opened("湖畔組曲/第一樂章 晨/梆笛.pdf", "湖畔組曲/第二樂章 午/梆笛.pdf", "湖畔組曲/尾段/梆笛.pdf")
        self.assertEqual(self.listed(window)[1], ["湖畔組曲", "3 個樂章　3 份分譜　沒有總譜", "不確定是不是同一套的樂章"])
        self.click_words(window, LIST, "湖畔組曲", LOOK)
        self.wait_for_import_page(window)
        self.assertIn("不確定是不是同一套的樂章", self.words_on(window))
        switch = next(each for each in window.findChildren(Switch) if each.isVisible() and each.text() == "是同一首的樂章")
        QTest.mouseClick(switch, Qt.LeftButton)
        QTest.mouseClick(switch, Qt.LeftButton)
        self.assertNotIn("不確定是不是同一套的樂章", self.words_on(window))
        self.click(window, BACK)
        self.accept_all(window, 1)
        piece, = self.catalogs.core.view.pieces
        self.assertEqual([place.name for place in self.catalogs.core.view.piece(piece.id).places], ["晨", "午", "尾段"])


class TestWhileBusy(OldLibraryCase):
    """讀很多、匯入很多的時候"""

    def test_a_hundred_folders_while_the_window_still_works(self):
        """一百個資料夾、兩千份：讀到一半就列得出來、按得到，每一下主執行緒自己都不會算很久"""
        folder = os.path.join(self.outside, "舊譜庫")
        voices = ("總譜", "梆笛", "曲笛", "新笛", "高音笙", "中音笙", "低音笙", "高音嗩吶", "中音嗩吶", "揚琴", "柳琴", "琵琶", "中阮", "大阮",
                  "古箏", "高胡", "二胡", "中胡", "大提琴", "低音提琴")
        for number in range(100):
            place = os.path.join(folder, f"曲目{chr(0x4e00 + number * 37)}")
            os.makedirs(place)
            for voice in voices:
                with open(os.path.join(place, f"{voice}.pdf"), "w", encoding="utf-8") as f:
                    f.write(f"{number}{voice}")
        read, half = [], threading.Event()
        self.addCleanup(half.set)

        def probed(path):
            """讀到一半等畫面列出來，不靠哪邊剛好比較快"""
            read.append(path)
            if len(read) == 1000:
                half.wait(30)
            return ScoreFile(path, 2)
        with mock.patch.object(old_library, "probed", probed):
            window = self.start(folder)
            used = []
            while window._old._task is not None:
                before = time.thread_time()
                self.app.processEvents()
                used.append(time.thread_time() - before)
                if not half.is_set() and len(read) == 1000 and "讀了 49／100 首" in self.words_on(window):
                    first = self.listed(window)[1][0]
                    self.click_words(window, LIST, first)
                    self.assertEqual(self.checks(window)[first], "沒有勾")
                    half.set()
                time.sleep(0.002)
        self.assertEqual(self.listed(window)[0], ["認得出來的　100 首"])
        self.assertTrue(half.is_set(), "讀到一半就要列得出來")
        # 慢的、正在忙的主機什麼都要算比較久：拿同一時刻做一件固定的事當尺，維護者的電腦閒著時一遍約 0.01 秒
        slower = max(1, min(spent(fixed_work) for _turn in range(3)) / TIMES / 0.01)
        self.assertLess(max(used), 0.4 * slower)

    def test_closing_while_importing_many(self):
        """一次匯入好幾首到一半要關視窗：寫還有幾首，做完再關"""
        self.files = SlowCopies()
        self.addCleanup(self.files.release)
        window = self.opened("月夜/二胡.pdf", "山歌/二胡.pdf")
        self.click(window, "匯入 2 首")
        self.assertFalse(window.close())
        self.assertIn("還有 2 首沒匯入完", self.words_on(window))
        self.click(window, "做完再關")
        self.assertIn("2 首匯入完就關閉", self.words_on(window))
        self.files.release()
        self.wait_for(lambda: not window.isVisible(), "關閉")
        self.assertEqual(sorted(piece.title for piece in self.open_core().view.pieces), ["山歌", "月夜"])

    def test_what_is_being_imported_cannot_be_touched(self):
        """正在匯入的那幾首不能看、改不了勾，寫著匯入中；別首照樣可以"""
        self.files = SlowCopies()
        self.addCleanup(self.files.release)
        window = self.opened("月夜/二胡.pdf", "山歌/二胡.pdf", "漁歌/二胡.pdf", "破浪/二胡.pdf", "破浪/二胡 .pdf")
        self.click_words(window, LIST, "漁歌")
        self.click(window, "匯入 2 首")
        self.assertEqual([row for row in self.rows_of(window, LIST) if "匯入中" in row], [["山歌", "匯入中"], ["月夜", "匯入中"]])
        self.click_words(window, LIST, "月夜")
        self.click_words(window, LIST, "漁歌")
        self.assertEqual(self.checks(window), {"認得出來的　3 首": "勾著", "月夜": "勾著", "山歌": "勾著", "漁歌": "勾著"})
        self.click_words(window, LIST, "認得出來的　3 首")
        self.assertEqual(self.checks(window), {"認得出來的　3 首": "勾了一部分", "月夜": "勾著", "山歌": "勾著", "漁歌": "沒有勾"})
        drawn = self.drawn_list(window, LIST)
        drawn.go_to(next(piece.key for piece in window._old._library.pieces if piece.title == "月夜"))
        QTest.keyClick(drawn, Qt.Key_Return)
        self.assertTrue(window._old.isVisible())
        self.files.release()
        self.wait_for(lambda: window._catalog._task is None, "放好")
        self.assertEqual(self.titles(), ["山歌", "月夜"])

    def test_closing_the_folder_while_importing(self):
        """匯入到一半按了「關閉」，又有一首沒放進去：說得出是哪一首，「再讀一次」打開的是那時候的資料夾"""
        self.files = SlowCopies()
        self.addCleanup(self.files.release)
        folder = self.old("月夜/二胡.pdf", "山歌/二胡.pdf")
        window = self.start(folder)
        self.wait_read(window)
        os.remove(os.path.join(folder, "山歌", "二胡.pdf"))
        self.click(window, "匯入 2 首")
        self.click(window, "關閉")
        self.files.release()
        self.wait_for(lambda: window._catalog._task is None, "放好")
        self.assertIn("沒有放進譜庫：山歌", self.words_on(window))
        self.click(window, "再讀一次")
        self.wait_read(window)
        self.assertEqual(self.listed(window), [["已經在譜庫裡　1 首"], ["月夜", "1 份分譜　沒有總譜"]])

    def test_reading_again_keeps_what_was_unchecked_and_changed(self):
        """有一首沒放進去，照提示再讀一次：拿掉的勾、改過的曲名都還在，不會放進人不要的"""
        folder = self.old("月夜/二胡.pdf", "山歌/二胡.pdf", "漁歌/二胡.pdf", "破浪/二胡.pdf")
        window = self.start(folder)
        self.wait_read(window)
        self.click_words(window, LIST, "漁歌")
        self.click_words(window, LIST, "破浪", LOOK)
        self.wait_for_import_page(window)
        self.field(window, "曲名").selectAll()
        self.type_words(self.field(window, "曲名"), "乘風破浪")
        self.click(window, BACK)
        path = os.path.join(folder, "山歌", "二胡.pdf")
        os.rename(path, path + "不見")
        self.accept_all(window, 3)
        os.rename(path + "不見", path)
        self.click(window, "再讀一次")
        self.wait_read(window)
        self.assertEqual({title: box for title, box in self.checks(window).items() if "首" not in title}, {"山歌": "勾著", "漁歌": "沒有勾"})
        self.accept_all(window, 1)
        self.assertEqual(self.titles(), ["乘風破浪", "山歌", "月夜"])

    def test_reading_again_before_the_folder_is_back(self):
        """隨身碟拔掉，還沒插回去就按「再讀一次」，按幾次都一樣：說的跟看到的一致，插回去之後改過的都還在"""
        folder = self.old("月夜/二胡.pdf", "山歌/二胡.pdf", "漁歌/二胡.pdf", "破浪/二胡.pdf")
        window = self.start(folder)
        self.wait_read(window)
        self.click_words(window, LIST, "漁歌")
        self.click_words(window, LIST, "破浪", LOOK)
        self.wait_for_import_page(window)
        self.field(window, "曲名").selectAll()
        self.type_words(self.field(window, "曲名"), "乘風破浪")
        self.click(window, BACK)
        os.rename(folder, folder + "拔掉了")
        self.accept_all(window, 3)
        for _time in range(2):
            self.click(window, "再讀一次")
            self.wait_read(window)
            words = self.words_on(window)
            self.assertEqual(self.listed(window), [])
            self.assertIn("「舊譜庫」不見了。接回去再讀一次", words)
            self.assertIn("還沒讀到譜", words)
            self.assertFalse([each for each in words if "讀好的還在" in each or "沒有譜" in each], words)
        os.rename(folder + "拔掉了", folder)
        self.click(window, "再讀一次")
        self.wait_read(window)
        self.assertEqual({title: box for title, box in self.checks(window).items() if "首" not in title}, {
            "月夜": "勾著", "山歌": "勾著", "漁歌": "沒有勾", "乘風破浪": "勾著"})
        self.accept_all(window, 3)
        self.assertEqual(self.titles(), ["乘風破浪", "山歌", "月夜"])

    def test_stopping_before_anything_is_found(self):
        """還在找有哪幾首就停下來：不說成沒有譜"""
        window = self.open_window()
        gate = threading.Event()
        self.addCleanup(gate.set)
        listing = self.files.list_level

        def slowly(folder):
            """放行才列得出來"""
            gate.wait(10)
            return listing(folder)
        with mock.patch.object(self.files, "list_level", slowly):
            self.start(self.old("月夜/二胡.pdf"), window)
            self.wait_for(lambda: "正在找有哪幾首" in self.words_on(window), "開始找")
            self.click(window, "停下來")
            words = self.words_on(window)
            gate.set()
        self.assertIn("停下來了，還沒找完", words)
        self.assertNotIn("這個資料夾裡沒有譜", words)

    @unittest.skipIf(os.name == "nt" or not hasattr(os, "geteuid") or os.geteuid() == 0, "擋不住自己讀")
    def test_no_permission_is_said_in_our_own_words(self):
        """放不進去的原因照介面語言寫，不寫系統的錯誤與路徑"""
        folder = self.old("月夜/二胡.pdf", "山歌/二胡.pdf")
        window = self.start(folder)
        self.wait_read(window)
        path = os.path.join(folder, "山歌", "二胡.pdf")
        os.chmod(path, 0)
        self.addCleanup(os.chmod, path, 0o600)
        self.accept_all(window, 2)
        self.assertIn(["山歌", "1 份分譜　沒有總譜", "沒有放進去：沒有權限"], self.listed(window))
        window._choose_language("en")
        self.assertIn(["山歌", "1 part(s)\u2003No score", "Not added: no permission"], [
            [words for words in row if words != "Look"] for row in self.rows_of(window, "Pieces in the old library")])

    def test_the_catalog_is_changed_while_moving_in(self):
        """換了另一個譜庫：同一個資料夾重新讀一次，放過了沒有看新的譜庫；單獨看到一半的不會留下兩份"""
        window = self.opened("月夜/二胡.pdf", "山歌/二胡.pdf", "山歌/二胡 .pdf")
        self.accept_all(window, 1)
        self.click_words(window, LIST, "山歌", LOOK)
        self.wait_for_import_page(window)
        self.assertEqual(window._catalog.leave(), [])
        other = CatalogCore(os.path.join(self.outside, "另一個譜庫"), self.files, get_locale())
        with mock.patch.object(self.catalogs, "core", other):
            window._old.change_catalog()
            self.wait_read(window)
            window._old._judge()
            found = {each.piece.title: each.section.value for each in window._old._verdicts}
        self.assertEqual(found, {"月夜": "ready", "山歌": "look"})


class TestWhatWasSeenIsWhatHappens(OldLibraryCase):
    """按到的一定要是人看到的那一項"""

    def test_new_rows_while_pressing(self):
        """按著「看這首」時又讀到別首、清單往下長：看的是按下去的那一首，不是移到同一個地方的別首"""
        slow = self.slowly()
        window = self.start(self.old("丙/二胡.pdf", "丙/二胡 .pdf", "甲/二胡.pdf", "乙/二胡.pdf"))
        order = window._old._library
        slow.let(2)
        self.wait_for(lambda: self.listed(window), "第一首")
        drawn = self.drawn_list(window, LIST)
        title = next(row[0] for row in self.listed(window) if len(row) > 1)
        place = self.place_in(drawn, LOOK)
        count = drawn.count()

        def more():
            """又讀到別首"""
            slow.finish()
            self.wait_read(window)
            self.assertGreater(drawn.count(), count)
        self.hold(drawn, place, more)
        if self.drawn_or_none(window) is None:
            self.assertEqual(self.field(window, "曲名").text(), title)
        self.assertEqual(len(order.pieces), 3)

    def drawn_or_none(self, window):
        """還在清單那一頁時是清單，不然是 None"""
        return window._old._list if window._old.isVisible() else None

    def test_a_row_that_moves_to_another_section_while_pressing(self):
        """按著的時候譜庫多了同名的一首，那一列換到「要看一下的」：按著「匯入」的不放、說一聲；按著勾選盒的不算"""
        window = self.opened("月夜/二胡.pdf", "山歌/二胡.pdf", "漁歌/二胡.pdf")
        drawn = self.drawn_list(window, LIST)
        path = os.path.join(self.folder("別處", "高胡.pdf"), "高胡.pdf")

        def someone_adds(title):
            """譜庫多了一首"""
            self.catalogs.core.import_piece(PieceImport(title, "", "", (VoiceImport("高胡", path),)))
            self.app.processEvents()
        self.hold_button(self.button(window, "匯入 3 首"), lambda: someone_adds("月夜"))
        self.assertIn("清單剛剛變了，看過再按一次", self.words_on(window))
        self.hold(drawn, self.place_in(drawn, "山歌"), lambda: someone_adds("山歌"))
        library = window._old._library
        self.assertTrue(all(library.is_checked(piece.key) for piece in library.pieces))
        self.assertEqual(self.titles(), ["山歌", "月夜"])

    def test_a_row_that_gets_a_check_while_pressing(self):
        """按著「要看一下的」那一列時，譜庫同名的那一首被刪掉了，同一個地方變成勾著的：放開不算，不會把勾拿掉"""
        path = os.path.join(self.folder("別處", "高胡.pdf"), "高胡.pdf")
        self.open_core().import_piece(PieceImport("月夜", "", "", (VoiceImport("高胡", path),)))
        window = self.opened("月夜/二胡.pdf")
        drawn = self.drawn_list(window, LIST)
        self.assertEqual(self.listed(window)[0], ["要看一下的　1 首"])

        def someone_removes():
            """譜庫的那一首不在了"""
            self.catalogs.core.remove_piece(self.catalogs.core.view.pieces[0].id)
            self.app.processEvents()
        self.hold(drawn, self.place_in(drawn, "月夜"), someone_removes)
        self.assertEqual(self.checks(window), {"認得出來的　1 首": "勾著", "月夜": "勾著"})

    def test_checking_everything_with_the_keyboard(self):
        """全選那一列：全勾、只勾幾首、全不勾；空白鍵勾選，Enter 是看這首"""
        window = self.opened("月夜/二胡.pdf", "山歌/二胡.pdf")
        drawn = self.drawn_list(window, LIST)
        drawn.setFocus(Qt.TabFocusReason)
        QTest.keyClick(drawn, Qt.Key_Home)
        QTest.keyClick(drawn, Qt.Key_Down)
        QTest.keyClick(drawn, Qt.Key_Space)
        self.assertEqual(sorted(self.checks(window).values()), ["勾了一部分", "勾著", "沒有勾"])
        QTest.keyClick(drawn, Qt.Key_Home)
        QTest.keyClick(drawn, Qt.Key_Space)
        self.assertEqual(set(self.checks(window).values()), {"勾著"})
        QTest.keyClick(drawn, Qt.Key_Space)
        self.assertEqual(set(self.checks(window).values()), {"沒有勾"})
        self.assertFalse(self.button(window, "匯入").isEnabled())
        QTest.keyClick(drawn, Qt.Key_Down)
        QTest.keyClick(drawn, Qt.Key_Return)
        self.wait_for_import_page(window)

    def test_the_place_is_kept_when_rows_are_added_above(self):
        """捲到下面看的時候上面又多了幾首：看著的那一列留在原地"""
        slow = self.slowly()
        names = [f"{number:02}" for number in range(30)]
        files = [file for name in names for file in ((f"{name}/二胡.pdf", f"{name}/二胡 .pdf") if int(name) < 20 else (f"{name}/二胡.pdf",))]
        window = self.start(self.old(*files))
        slow.let(40)
        self.wait_for(lambda: "讀了 20／30 首" in self.words_on(window), "二十首")
        drawn = self.drawn_list(window, LIST)
        drawn.verticalScrollBar().setValue(300)
        top = drawn.itemAt(QPoint(5, 5))
        key, y = drawn.line(top.row()).key, drawn.visualItemRect(top).top()
        slow.finish()
        self.wait_read(window)
        row = next(row for row in range(drawn.count()) if drawn.line(row).key == key)
        self.assertEqual(drawn.visualItemRect(drawn.item(row)).top(), y)


class TestLayout(OldLibraryCase):
    """版面與鍵盤，中英文各一次"""

    def check(self, language: str):
        """每一段都有、也有很長的名稱"""
        window = self.open_window()
        if get_locale() != language:
            window._choose_language(language)
        long = "神遊浯州醉金城與難忘的潑水節聯合演出版本的改編曲" * 2
        folder = self.old(
            "月夜/總譜.pdf", "月夜/二胡.pdf", "山歌/二胡.pdf", "山歌/二胡 .pdf", f"{long}/二胡.pdf", f"舊倉庫/{long}/梆笛.pdf", "漁歌/二胡.pdf",
        )
        encrypted_pdf(os.path.join(folder, "漁歌", "梆笛.pdf"), 50)
        with open(os.path.join(folder, "壞掉的.zip"), "wb") as f:
            f.write(b"broken")
        path = os.path.join(self.outside, "另外")
        shutil.copytree(os.path.join(folder, "月夜"), path)
        self.catalogs.core.import_piece(PieceImport("以前的", "", "", (VoiceImport("二胡", os.path.join(path, "二胡.pdf")),)))
        window._old.read(folder)
        window._open_old()
        self.wait_read(window)
        self.assertEqual(layout_problems(window.centralWidget()), [])
        self.assertEqual(out_of_keyboard_reach(window), [])
        window.go(Place.SETTINGS)
        self.assertEqual(layout_problems(window.centralWidget()), [])

    def test_chinese(self):
        self.check("zh_TW")

    def test_english(self):
        self.check("en")


if __name__ == "__main__":
    unittest.main()
