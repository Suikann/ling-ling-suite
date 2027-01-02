# -*- coding: utf-8 -*-
"""
主視窗：匯出一份、一首或整場，從看譜上方與演出的「更多」進去
"""
import errno
import os
import shutil
import sys
import threading
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pymupdf
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QAbstractButton, QApplication, QLabel

from core.concerts import Pick
from core.locale import get_locale
from core.models import Headcount
from core.piece_info import InfoField
from tests.app_window_case import AppWindowTestCase
from tests.catalog_core_case import add_places, read_as_one, score_folder
from tests.failing_writes import FullDisk, Meanwhile, SlowCopies
from tests.page_layout import layout_problems, out_of_keyboard_reach
from tests.test_turn_window import TurningCase
from ui.app.score_pane import ScorePane
from ui.app.window import Place

VOICES = ("梆笛", "高音笙", "二胡")
NAMES = ["00-將進酒-總譜.pdf", "01-將進酒-梆笛.pdf", "02-將進酒-高音笙.pdf", "03-將進酒-二胡.pdf"]
ROWS = "要匯出的譜"


class ExportWindowCase(AppWindowTestCase):
    """打開「將進酒」：總譜與三個聲部；人選的資料夾是空的"""

    def setUp(self):
        super().setUp()
        self.target = os.path.join(self.outside, "隨身碟")
        os.makedirs(self.target)
        folder = score_folder(self.outside, "將進酒", *NAMES)
        core = self.open_core()
        self.piece_id = core.import_piece(read_as_one(core, [folder]).chosen())
        self.core = core

    def open_it(self, files=None):
        """打開主視窗；files 是要模擬寫不進去的檔案服務"""
        self.core.stop()
        self.files = files or self.files
        self.window = self.open_window()
        self.core, self.page = self.catalogs.core, self.window._export
        self.picker.export_to = self.target
        return self.window

    def export_from(self, voice: str = "高音笙"):
        """點一個聲部，按看譜上方的「匯出」"""
        self.click_words(self.window, "樂器表", voice)
        self.click(self.window.findChild(ScorePane), "匯出")

    def rows(self) -> list:
        """清單每一列的字，右邊的在最後：勾選盒寫成 ＋、－，只勾一部分是 ～，沒有勾選盒的沒有"""
        marks = {"勾著": "＋", "沒有勾": "－", "勾了一部分": "～"}
        drawn, found = self.drawn_list(self.window, ROWS), []
        self.app.processEvents()
        for row in range(drawn.count()):
            texts = sorted(drawn.texts_in(row), key=lambda text: (
                not text.icon, text.align == Qt.AlignRight, text.box.top(), text.box.left(),
            ))
            found.append([marks[text.words] if text.icon else text.words.replace(os.sep, "/") for text in texts])
        return found

    def ticked(self) -> list:
        """勾著的每一列叫什麼"""
        return [row[1] for row in self.rows() if row[0] == "＋"]

    def there(self) -> list:
        """選的資料夾裡有什麼，連同每一層底下的"""
        return sorted(
            os.path.relpath(os.path.join(folder, name), self.target).replace(os.sep, "/")
            for folder, _inside, names in os.walk(self.target) for name in names
        )

    def wide_folder(self) -> str:
        """很寬的資料夾，路徑寫到最寬也放不下：臨時資料夾的名稱每次不同，短的路徑有時寬有時窄，量不準"""
        folder = os.path.join(self.outside, "MWMWMW 國樂社演出用樂譜與分譜備份隨身碟 WMWMWM")
        os.makedirs(folder)
        return folder

    def put_there(self, *names: str):
        """人的資料夾裡本來就有的檔"""
        for name in names:
            with open(os.path.join(self.target, name), "wb") as f:
                f.write(b"theirs")

    def said(self) -> str:
        """下方那句話"""
        return next((label.text() for label in self.window._toast.findChildren(QLabel) if label.isVisible()), "")

    def warned(self) -> list:
        """上方提示的每一句"""
        return [label.text() for label in self.window._notices.findChildren(QLabel) if label.isVisible()]

    def finish(self):
        """看資料夾、寫檔都做完，畫面也重寫好；回到原本那一頁的，過了按了不算的那一下"""
        self.wait_for(lambda: not self.page.is_busy and self.page._looking is None and not self.window._turned.is_on, "匯出做完")

    def accept(self) -> QAbstractButton:
        """右上強調的那一顆"""
        return self.page._accept


class TestOnePiece(ExportWindowCase):
    """一份、一首"""

    def test_the_part_being_viewed_is_ticked_first(self):
        self.open_it()
        self.export_from("高音笙")
        self.assertIn("匯出「將進酒」", self.words_on(self.window))
        self.assertEqual(self.rows(), [["～", "全部"], *([("＋" if "高音笙" in name else "－"), name] for name in NAMES)])
        self.assertEqual((self.accept().text(), self.words_on(self.page)[1:3]), ("選資料夾，匯出 1 份", ["匯出到", "還沒選資料夾"]))
        self.assertTrue(self.window._place_buttons[Place.CATALOG].isChecked())

    def test_choosing_the_folder_from_the_button_exports_right_away(self):
        self.open_it()
        self.export_from("高音笙")
        self.click(self.window, "選資料夾，匯出 1 份")
        self.finish()
        self.assertEqual((self.there(), self.said()), ([NAMES[2]], "匯出了 1 份"))
        self.assertTrue(self.window._catalog.isVisible(), "回到來的地方")
        self.click(self.window._toast, "打開資料夾")
        self.assertEqual(self.opener.opened, [self.target])

    def test_all_and_some(self):
        """全選盒：全勾、全不勾，只勾一部分是一條橫線，點了是全勾"""
        self.open_it()
        self.export_from()
        for states, button in ((["＋"] * 5, "選資料夾，匯出 4 份"), (["－"] * 5, "匯出"), (["＋"] * 5, "選資料夾，匯出 4 份")):
            self.click_words(self.window, ROWS, "全部")
            self.assertEqual(([row[0] for row in self.rows()], self.accept().text()), (states, button))
            self.assertEqual(self.accept().isEnabled(), button != "匯出")
        self.click_words(self.window, ROWS, NAMES[1])
        self.assertEqual([row[0] for row in self.rows()], ["～", "＋", "－", "＋", "＋"])

    def test_with_the_keyboard(self):
        self.open_it()
        self.activate(self.window)
        self.export_from("梆笛")
        rows = self.drawn_list(self.window, ROWS)
        self.assertIs(QApplication.focusWidget(), rows)
        QTest.keyClick(rows, Qt.Key_Down)
        QTest.keyClick(rows, Qt.Key_Space)
        self.assertEqual(self.ticked(), NAMES[1:3])
        QTest.keyClick(rows, Qt.Key_Home)
        QTest.keyClick(rows, Qt.Key_Return)
        self.assertEqual(self.ticked(), ["全部", *NAMES])
        self.accept().setFocus()
        QTest.keyClick(self.accept(), Qt.Key_Return)
        self.finish()
        self.assertEqual(self.there(), NAMES)

    def test_a_voice_without_a_score_cannot_be_ticked(self):
        self.open_it()
        self.core.drop_score(self.core.view.piece(self.piece_id).voices[1].part_id)
        self.app.processEvents()
        self.export_from("二胡")
        self.assertEqual(self.rows()[3], ["高音笙", "缺譜"])
        self.click_words(self.window, ROWS, "高音笙")
        self.assertEqual(self.ticked(), [NAMES[3]])
        self.click_words(self.window, ROWS, "全部")
        self.assertEqual(self.ticked(), ["全部", NAMES[0], NAMES[1], NAMES[3]])

    def test_says_which_edition(self):
        """有好幾個版本時，標題寫出是正在看的那一個"""
        self.core._change(lambda edits: add_places(edits, self.piece_id))
        self.open_it()
        other = next(each for each in self.core.view.piece(self.piece_id).all_editions if each.name == "手抄譜")
        self.window._catalog.open_piece(self.piece_id, "", other.id)
        self.export_from("梆笛")
        self.assertIn("匯出「將進酒」　手抄譜", self.words_on(self.page))
        self.assertEqual(self.rows(), [
            ["～", "全部"], ["＋", "Ⅰ 水鄉綠野"], ["總譜", "缺譜"], ["＋", "01-水鄉綠野-梆笛.pdf"],
            ["－", "Ⅱ 春雨"], ["總譜", "缺譜"], ["－", "01-春雨-梆笛.pdf"],
        ])
        self.click_words(self.window, ROWS, "Ⅰ 水鄉綠野")
        self.click_words(self.window, ROWS, "Ⅱ 春雨")
        self.assertEqual(self.ticked(), ["Ⅱ 春雨", "01-春雨-梆笛.pdf"])

    def test_cancel_goes_back(self):
        self.open_it()
        self.export_from()
        self.click(self.page, "取消")
        self.assertTrue(self.window._catalog.isVisible())
        self.assertEqual(self.there(), [])

    def test_the_folder_is_remembered_for_the_next_one(self):
        self.open_it()
        self.export_from()
        self.click(self.window, "選資料夾，匯出 1 份")
        self.finish()
        self.picker.export_to = ""
        self.export_from("二胡")
        self.finish()
        self.assertIn(self.target, self.words_on(self.page))
        self.click(self.window, "匯出 1 份")
        self.finish()
        self.assertEqual(self.there(), NAMES[2:])

    def test_the_second_click_does_not_reach_the_page_behind(self):
        """在「匯出」連按兩下：一份很快就寫好、換回看譜，第二下底下是「收起譜」"""
        self.open_it()
        self.export_from()
        self.click(self.window, "選資料夾")
        self.finish()
        place = self.accept().mapTo(self.window, self.accept().rect().center())
        QTest.mouseClick(self.accept(), Qt.LeftButton)
        self.wait_for(lambda: not self.page.isVisible(), "回到看譜")
        below = self.window.childAt(place)
        self.assertIsInstance(below, QAbstractButton)
        pressed = []
        below.clicked.connect(lambda: pressed.append(True))
        QTest.mouseDClick(self.window.windowHandle(), Qt.LeftButton, Qt.NoModifier, place)
        QTest.keyClick(self.app.focusWidget(), Qt.Key_Return)
        self.app.processEvents()
        self.assertEqual(pressed, [])
        self.wait_for(lambda: not self.window._turned.is_on, "過了那一下")
        QTest.mouseClick(self.window.windowHandle(), Qt.LeftButton, Qt.NoModifier, place)
        self.app.processEvents()
        self.assertEqual(pressed, [True])

    def test_a_folder_that_cannot_be_opened_afterwards(self):
        self.open_it()
        self.opener.works = False
        self.export_from()
        self.click(self.window, "選資料夾，匯出 1 份")
        self.finish()
        self.click(self.window._toast, "打開資料夾")
        self.assertEqual(self.said(), f"打不開「{self.target}」")


class TestTurned(TurningCase):
    """轉到一半、還沒按「完成」就匯出：寫出來的是看到的樣子"""

    def setUp(self):
        super().setUp()
        self.target = self.picker.export_to = os.path.join(self.outside, "隨身碟")
        os.makedirs(self.target)

    def side_of(self, page: pymupdf.Page) -> str:
        """這一頁畫出來，那塊顏色在紙的哪一邊"""
        image = page.get_pixmap()
        sides = {"上": (0.5, 0.1), "下": (0.5, 0.9), "左": (0.1, 0.5), "右": (0.9, 0.5)}
        return "".join(
            side for side, (across, down) in sides.items()
            if len(set(image.pixel(int(image.width * across), int(image.height * down))[:3])) > 1
        )

    def test_the_pages_are_turned_as_shown(self):
        self.start()
        self.press(1)
        self.press(2, right=True)
        shown = [self.block_at(number) for number in (1, 2, 3)]
        self.assertEqual(shown, ["左", "右", "上"])
        self.click(self.pane, "匯出")
        self.click(self.window, "選資料夾，匯出 1 份")
        self.wait_for(lambda: not self.window._export.isVisible(), "匯出做完")
        with pymupdf.open(os.path.join(self.target, "01-將進酒-梆笛.pdf")) as document:
            self.assertEqual([self.side_of(page) for page in document], shown)
        self.assertEqual(self.rotations("梆笛"), [270, 90, 0], "譜庫裡的也存好了")

    def test_not_exported_when_it_cannot_be_saved(self):
        self.start()
        self.press(1)
        self.files.block(os.path.join(self.catalog, "catalog.json"))
        self.click(self.pane, "匯出")
        self.assertFalse(self.window._export.isVisible())
        self.assertTrue(any("轉好的還沒存下來" in words for words in self.words_on(self.window)))
        self.files.unblock()
        self.click(self.pane, "匯出")
        self.assertTrue(self.window._export.isVisible())


class TestSameNames(ExportWindowCase):
    """資料夾裡已經有同名的"""

    def test_the_other_name_is_shown_before_anything_is_written(self):
        self.put_there(NAMES[2])
        self.open_it()
        self.export_from("高音笙")
        self.click(self.window, "選資料夾")
        self.finish()
        self.assertEqual(self.rows()[3], ["＋", NAMES[2], "已經有同名的，會存成「02-將進酒-高音笙 (2).pdf」"])
        self.click(self.window, "匯出 1 份")
        self.finish()
        self.assertEqual(self.there(), ["02-將進酒-高音笙 (2).pdf", NAMES[2]])
        with open(os.path.join(self.target, NAMES[2]), "rb") as f:
            self.assertEqual(f.read(), b"theirs")

    def test_choosing_from_the_button_stops_to_show_them(self):
        """直接按「選資料夾，匯出」：有同名的先給人看，再按一次才寫"""
        self.put_there(NAMES[2])
        self.open_it()
        self.export_from("高音笙")
        self.click(self.window, "選資料夾，匯出 1 份")
        self.finish()
        self.assertEqual((self.there(), self.said()), ([NAMES[2]], "資料夾裡有同名的，看過會存成什麼再按一次"))
        self.assertIn("已經有同名的，會存成「02-將進酒-高音笙 (2).pdf」", self.rows()[3])
        self.click(self.window, "匯出 1 份")
        self.finish()
        self.assertEqual(self.there(), ["02-將進酒-高音笙 (2).pdf", NAMES[2]])

    def test_only_what_is_ticked_takes_a_name(self):
        """檔名格式不放樂章，三處的梆笛都叫同一個名稱：資料夾是空的，只匯出一個就叫那個名稱；勾選變了，寫的名稱跟著變"""
        self.core._change(lambda edits: add_places(edits, self.piece_id))
        self.core.set_file_format("{聲部}")
        places = self.core.view.piece(self.piece_id).places
        parts = [self.core.view.piece(self.piece_id, place.id).voices[0].part_id for place in places[1:]]
        self.open_it()
        self.window._export_piece(self.piece_id, "", parts[1])
        self.click(self.window, "選資料夾")
        self.finish()
        same = [row for row in self.rows() if row[1] == "梆笛.pdf"]
        self.assertEqual(same, [["－", "梆笛.pdf"], ["－", "梆笛.pdf"], ["＋", "梆笛.pdf"]])
        self.page._rows.checked.emit((parts[0],), True)
        self.assertEqual([row for row in self.rows() if row[1] == "梆笛.pdf"], [
            ["－", "梆笛.pdf"], ["＋", "梆笛.pdf"], ["＋", "梆笛.pdf", "已經有同名的，會存成「梆笛 (2).pdf」"],
        ])
        self.page._rows.checked.emit((parts[0],), False)
        self.assertEqual([row for row in self.rows() if row[1] == "梆笛.pdf"], same)
        self.click(self.window, "匯出 1 份")
        self.finish()
        self.assertEqual(self.there(), ["梆笛.pdf"])

    def test_one_that_appears_after_looking(self):
        self.open_it()
        self.export_from("高音笙")
        self.click(self.window, "選資料夾")
        self.finish()
        self.put_there(NAMES[2])
        self.click(self.window, "匯出 1 份")
        self.finish()
        self.assertEqual(self.there(), [NAMES[2]])
        self.assertIn("已經有同名的，會存成「02-將進酒-高音笙 (2).pdf」", self.rows()[3])

    def test_one_that_appears_while_writing(self):
        files = Meanwhile()
        self.open_it(files)
        files.happenings["every"] = lambda _temporary: self.put_there(NAMES[2])
        self.export_from("高音笙")
        self.click(self.window, "選資料夾，匯出 1 份")
        self.finish()
        self.assertEqual(self.there(), ["02-將進酒-高音笙 (2).pdf", NAMES[2]])
        self.assertEqual(self.said(), "匯出了 1 份　剛剛又有同名的，存成「02-將進酒-高音笙 (2).pdf」")

    def test_looks_again_when_the_window_comes_back(self):
        self.put_there(NAMES[2])
        self.open_it()
        self.activate(self.window)
        self.export_from("高音笙")
        self.click(self.window, "選資料夾")
        self.finish()
        os.remove(os.path.join(self.target, NAMES[2]))
        other = AppWindowTestCase.open_window(self)
        self.activate(other)
        self.activate(self.window)
        self.finish()
        self.assertEqual(self.rows()[3], ["＋", NAMES[2]])


class TestCannotWrite(ExportWindowCase):
    """寫不出去：留在這一頁，說得出哪幾份好了、哪幾份沒有"""

    def export_all(self):
        """全部勾起來匯出"""
        self.export_from()
        self.click_words(self.window, ROWS, "全部")
        self.click(self.window, "選資料夾，匯出 4 份")
        self.finish()

    def test_a_full_disk(self):
        size = os.path.getsize(self.core.score_path(self.core.view.piece(self.piece_id).score.md5))
        disk = FullDisk(self.target, int(size * 2.5))
        self.open_it(disk)
        self.export_all()
        self.assertEqual(self.warned(), ["「將進酒」匯出了 2 份，2 份沒有：磁碟滿了"])
        self.assertEqual(self.rows(), [
            ["～", "全部"], ["－", NAMES[0], "已匯出"], ["－", NAMES[1], "已匯出"], ["＋", NAMES[2], "沒有匯出"], ["＋", NAMES[3], "沒有匯出"],
        ])
        self.assertTrue(self.page.isVisible())
        disk.capacity *= 10
        self.click(self.window, "匯出 2 份")
        self.finish()
        self.assertEqual((self.there(), self.said(), self.warned()), (NAMES, "匯出了 4 份", []))

    def fill_the_disk(self):
        """寫好兩份之後磁碟滿了，回傳那個檔案服務"""
        files = Meanwhile()
        self.open_it(files)
        files.happenings["copy_3"], files.copied = OSError(errno.ENOSPC, "full"), 0
        self.export_all()
        files.happenings.clear()
        self.assertEqual(self.warned(), ["「將進酒」匯出了 2 份，2 份沒有：磁碟滿了"])
        return files

    def test_another_folder_starts_from_the_beginning(self):
        """換到另一個隨身碟：手上那一個是完整的一套，說的份數與打開的資料夾都是它"""
        self.fill_the_disk()
        first, self.target = self.target, os.path.join(self.outside, "另一個隨身碟")
        os.makedirs(self.target)
        self.picker.export_to = first
        self.click(self.window, "換資料夾")
        self.finish()
        self.assertEqual(self.accept().text(), "匯出 2 份", "選了同一個，接著寫剩下的")
        self.picker.export_to = self.target
        self.click(self.window, "換資料夾")
        self.finish()
        self.assertEqual((self.warned(), self.ticked()), ([], ["全部", *NAMES]))
        self.click(self.window, "匯出 4 份")
        self.finish()
        self.assertEqual((self.there(), self.said()), (NAMES, "匯出了 4 份"))
        self.click(self.window._toast, "打開資料夾")
        self.assertEqual(self.opener.opened, [self.target])

    def test_another_drive_in_the_same_place(self):
        """拔掉換一支，還是同一個代號：寫好的都不在上面，從頭匯出"""
        self.fill_the_disk()
        os.rename(self.target, self.target + "拔掉的")
        os.makedirs(self.target)
        self.click(self.window, "匯出 2 份")
        self.finish()
        self.assertEqual((self.there(), self.said(), self.warned()), ([], "剛剛匯出的不在這個資料夾裡，再按一次會全部匯出", []))
        self.click(self.window, "匯出 4 份")
        self.finish()
        self.assertEqual((self.there(), self.said()), (NAMES, "匯出了 4 份"))

    def test_a_drive_that_was_pulled_out(self):
        """接回去再按一次就接著寫"""
        files = Meanwhile()
        self.open_it(files)
        away = self.target + "拔掉的"
        files.happenings["copy_2"] = lambda _temporary: os.rename(self.target, away)
        files.copied = 0
        self.export_all()
        self.assertEqual(self.warned(), ["「將進酒」匯出了 1 份，3 份沒有：「隨身碟」連不上，接回去再按一次"])
        files.happenings.clear()
        self.click(self.window, "匯出 3 份")
        self.finish()
        self.assertEqual(self.warned(), ["匯出不到這裡：「隨身碟」連不上，接回去再按一次"])
        self.assertEqual(self.rows()[1:3], [["－", NAMES[0], "已匯出"], ["＋", NAMES[1], "沒有匯出"]], "還是那三份沒有寫")
        self.picker.while_choosing = lambda: self.fail("不必重新選資料夾")
        self.come_back()
        self.assertIn(self.target, self.words_on(self.page), "切走再切回來，還是那一個")
        self.assertEqual(self.warned(), ["匯出不到這裡：「隨身碟」連不上，接回去再按一次"])
        os.rename(away, self.target)
        self.come_back()
        self.assertEqual(self.warned(), ["「將進酒」匯出了 1 份，3 份沒有：「隨身碟」連不上，接回去再按一次"])
        self.click(self.window, "匯出 3 份")
        self.finish()
        self.assertEqual([name for name in self.there() if not name.startswith("~")], NAMES)
        self.assertEqual((self.said(), self.warned()), ("匯出了 4 份", []))

    def come_back(self):
        """切到別的程式再切回來"""
        self.page.look_again()
        self.finish()

    def test_no_permission(self):
        files = Meanwhile()
        self.open_it(files)
        files.happenings["every"] = PermissionError(errno.EACCES, "Permission denied")
        self.export_all()
        self.assertEqual(self.warned(), ["「將進酒」沒有匯出：「隨身碟」不能寫入，換一個資料夾"])
        self.assertEqual(self.rows()[1], ["＋", NAMES[0], "不能寫入", "沒有匯出"])

    def test_different_reasons_are_in_the_list(self):
        files = Meanwhile()
        self.open_it(files)
        files.happenings.update(copy_1=PermissionError(errno.EACCES, "no"), copy_2=OSError(errno.ENAMETOOLONG, "long"))
        files.copied = 0
        self.export_all()
        self.assertEqual(self.warned(), ["「將進酒」匯出了 2 份，2 份沒有：原因寫在清單上"])
        self.assertEqual(self.rows()[1:3], [
            ["＋", NAMES[0], "不能寫入", "沒有匯出"], ["＋", NAMES[1], "路徑太長，換一個近一點的資料夾", "沒有匯出"],
        ])

    def test_a_chosen_folder_nobody_can_look_into(self):
        self.open_it()
        self.export_from()
        self.picker.export_to = os.path.join(self.outside, "不在了")
        self.click(self.window, "選資料夾")
        self.finish()
        self.assertEqual(self.warned(), ["匯出不到這裡：「不在了」連不上，接回去再按一次"])
        self.picker.export_to = self.target
        self.click(self.window, "換資料夾")
        self.finish()
        self.assertEqual(self.warned(), [], "換成好的了")

    def test_a_chosen_drive_put_back(self):
        """剛選好就拔掉：接回去再按一次就寫，不必再選"""
        away = os.path.join(self.outside, "接回去之前")
        self.open_it()
        self.export_from()
        os.rename(self.target, away)
        self.click(self.window, "選資料夾")
        self.finish()
        self.assertEqual(self.warned(), ["匯出不到這裡：「隨身碟」連不上，接回去再按一次"])
        os.rename(away, self.target)
        self.click(self.window, "匯出 1 份")
        self.finish()
        self.assertEqual((self.there(), self.warned()), ([NAMES[2]], []))

    def test_a_remembered_folder_that_is_gone_has_to_be_chosen_again(self):
        self.open_it()
        self.export_from()
        self.click(self.window, "選資料夾，匯出 1 份")
        self.finish()
        shutil.rmtree(self.target)
        self.export_from()
        self.finish()
        self.assertIn("還沒選資料夾", self.words_on(self.page))
        self.assertEqual(self.warned(), [])


class TestMeanwhile(ExportWindowCase):
    """寫的時候、按著的時候背後有事"""

    def start_slowly(self) -> SlowCopies:
        """全部勾起來匯出，停在第一份抄到一半"""
        self.slow = SlowCopies()
        self.open_it()
        self.window._catalogs.core._files.copy_counting_md5 = self.slow.copy_counting_md5
        self.addCleanup(self.slow.release)
        self.export_from()
        self.click_words(self.window, ROWS, "全部")
        self.click(self.window, "選資料夾，匯出 4 份")
        self.assertTrue(self.slow.waiting.wait(10))
        return self.slow

    def test_goes_on_while_doing_something_else(self):
        self.start_slowly()
        self.assertEqual((self.accept().text(), self.accept().isEnabled()), ("匯出中 0／4", False))
        self.window.go(Place.SETTINGS)
        self.assertEqual(self.warned(), ["正在匯出「將進酒」，寫好 0／4 份"])
        self.click(self.window._notices, "去看")
        self.assertTrue(self.page.isVisible())
        self.assertEqual(self.warned(), [])
        self.window.go(Place.SETTINGS)
        self.slow.release()
        self.finish()
        self.assertEqual((self.there(), self.said(), self.warned()), (NAMES, "匯出了 4 份", []))
        self.assertTrue(self.window._place_buttons[Place.SETTINGS].isChecked(), "人在別頁，不拉回來")

    def test_does_not_hide_an_undo(self):
        """人在別頁剛做了可以復原的事：說完那句才說寫好了"""
        self.start_slowly()
        self.window.go(Place.CATALOG)
        self.core.set_info(self.piece_id, "", "", InfoField.COMPOSER, "關迺忠")
        self.app.processEvents()
        self.window.say("換了", undoable=True)
        self.slow.release()
        self.finish()
        self.assertEqual(self.said(), "換了")
        self.window._toast.hide()
        self.app.processEvents()
        self.assertEqual(self.said(), "匯出了 4 份")

    def test_another_one_waits(self):
        self.start_slowly()
        self.window.go(Place.CATALOG)
        self.export_from("梆笛")
        self.assertEqual((self.said(), self.accept().text()), ("還在匯出「將進酒」", "匯出中 0／4"))
        self.slow.release()
        self.finish()

    def test_stopping(self):
        self.start_slowly()
        self.click(self.page, "停下來")
        self.slow.release()
        self.finish()
        self.assertEqual((self.said(), self.there(), self.warned()), ("停下來了，匯出了 1 份", NAMES[:1], []))
        self.assertEqual(self.rows()[1:3], [["－", NAMES[0], "已匯出"], ["＋", NAMES[1]]])

    def test_closing_the_window_asks_first(self):
        self.start_slowly()
        self.assertFalse(self.window.close())
        self.assertEqual(self.warned(), ["「將進酒」還沒匯出完"])
        self.click(self.window._notices, "做完再關")
        self.assertEqual(self.warned(), ["「將進酒」匯出完就關閉"])
        self.slow.release()
        self.wait_for(lambda: not self.window.isVisible(), "關閉")
        self.assertEqual(self.there(), NAMES)

    def test_closing_now_leaves_nothing_half_written(self):
        self.start_slowly()
        self.window.close()
        threading.Timer(0.3, self.slow.release).start()
        self.click(self.window._notices, "現在關閉")
        self.assertFalse(self.window.isVisible())
        self.assertEqual(self.there(), NAMES[:1])

    def test_the_catalog_is_not_changed_meanwhile(self):
        self.start_slowly()
        self.window._use_library(None, False)
        self.assertEqual(self.said(), "正在匯出，做完再換譜庫")
        self.slow.release()
        self.finish()

    def test_what_is_written_is_what_was_shown_when_pressed(self):
        self.start_slowly()
        voices = self.core.view.piece(self.piece_id).voices
        with open(self.core.score_path(voices[1].md5), "rb") as f:
            before = f.read()
        self.core.remove_voice(voices[1].part_id)
        self.slow.release()
        self.finish()
        self.assertEqual(self.there(), NAMES)
        with open(os.path.join(self.target, NAMES[2]), "rb") as f:
            self.assertEqual(f.read(), before)

    def test_the_list_follows_the_catalog_and_keeps_what_was_ticked(self):
        self.open_it()
        self.export_from("二胡")
        self.click_words(self.window, ROWS, NAMES[1])
        self.core.rename_voice(self.core.view.piece(self.piece_id).voices[0].part_id, "曲笛")
        self.app.processEvents()
        self.assertEqual(self.ticked(), ["01-將進酒-曲笛.pdf", NAMES[3]])
        self.core.drop_score(self.core.view.piece(self.piece_id).voices[2].part_id)
        self.app.processEvents()
        self.assertEqual(self.ticked(), ["01-將進酒-曲笛.pdf"])
        self.core.undo()
        self.app.processEvents()
        self.assertEqual(self.ticked(), ["01-將進酒-曲笛.pdf"], "譜沒了又回來的，不自己勾起來")

    def test_all_does_what_it_said_when_pressed(self):
        """按著「全部」的時候，沒勾的那一份沒了譜：剩下的都勾著，放開不會變成全不勾"""
        self.open_it()
        self.export_from("二胡")
        self.click_words(self.window, ROWS, "全部")
        self.click_words(self.window, ROWS, NAMES[3])
        drawn = self.drawn_list(self.window, ROWS)
        self.hold(drawn, self.place_in(drawn, "全部"), lambda: self.core.drop_score(self.core.view.piece(self.piece_id).voices[2].part_id))
        self.assertEqual(self.ticked(), ["全部", *NAMES[:3]])

    def test_open_folder_stays_when_the_catalog_changes(self):
        self.open_it()
        self.export_from()
        self.click(self.window, "選資料夾，匯出 1 份")
        self.finish()
        self.core.set_info(self.piece_id, "", "", InfoField.COMPOSER, "關迺忠")
        self.app.processEvents()
        self.assertEqual(self.said(), "匯出了 1 份")

    def test_a_change_between_press_and_release_does_nothing(self):
        self.open_it()
        self.export_from("二胡")
        self.click(self.window, "選資料夾")
        self.finish()
        self.hold_button(self.accept(), lambda: self.core.set_info(self.piece_id, "", "", InfoField.TITLE, "將進酒 改"))
        self.finish()
        self.assertEqual((self.there(), self.said()), ([], "譜剛剛變了，看過再按一次"))
        self.assertEqual(self.ticked(), ["03-將進酒 改-二胡.pdf"])
        self.click(self.window, "匯出 1 份")
        self.finish()
        self.assertEqual(self.there(), ["03-將進酒 改-二胡.pdf"])

    def test_a_change_while_choosing_the_folder_does_nothing(self):
        self.open_it()
        self.export_from("二胡")
        self.picker.while_choosing = lambda: self.core.set_info(self.piece_id, "", "", InfoField.TITLE, "將進酒 改")
        self.click(self.window, "選資料夾，匯出 1 份")
        self.finish()
        self.assertEqual((self.there(), self.said()), ([], "譜剛剛變了，看過再按一次"))

    def test_the_piece_is_deleted_elsewhere(self):
        self.open_it()
        self.export_from()
        self.core.remove_piece(self.piece_id)
        self.app.processEvents()
        self.assertEqual((self.page.isVisible(), self.said()), (False, "「將進酒」已經不在了"))


class TestWholeConcert(ExportWindowCase):
    """整場，從演出的「更多」"""

    def setUp(self):
        super().setUp()
        core = self.core
        folder = score_folder(self.outside, "春天", "00-春天-總譜.pdf", "01-春天-梆笛.pdf", "02-春天-高胡.pdf")
        self.spring = core.import_piece(read_as_one(core, [folder]).chosen())
        core.set_info(self.spring, "", "", InfoField.FORM, "組曲")
        core.set_info(self.spring, "", "", InfoField.NUMBER, "4")
        core.set_info(self.spring, core.view.piece(self.spring).movement.id, "", InfoField.MOVEMENT, "水鄉綠野")
        self.concert_id = core.add_concert("夏季公演 臺北場", "2027-07-17", "中山堂")
        movement = core.view.piece(self.spring).movement.id
        rows = core.add_to_program(self.concert_id, [Pick(self.piece_id), Pick(self.spring, movement)])
        voices = core.view.piece(self.piece_id).voices
        core.set_stage_headcount(rows[0], voices[0].part_id, Headcount(0))
        core.drop_score(voices[2].part_id)

    def open_concert(self, files=None):
        """到演出那一頁，選「更多」的「匯出這場的譜」"""
        self.open_it(files)
        self.window.go(Place.PERFORMANCES)
        self.click(self.window._concerts, "更多")
        self.pick_from_menu("匯出這場的譜")

    def test_one_folder_a_piece(self):
        self.open_concert()
        self.assertIn("匯出「夏季公演 臺北場」", self.words_on(self.page))
        self.assertTrue(self.window._place_buttons[Place.PERFORMANCES].isChecked())
        self.assertEqual(self.rows(), [
            ["＋", "全部"], ["＋", "將進酒", "2 份　夏季公演 臺北場/將進酒/", "缺 二胡"],
            ["＋", "春天 Ⅳ 水鄉綠野", "3 份　夏季公演 臺北場/春天組曲/Ⅳ 水鄉綠野/"],
        ])
        self.click(self.window, "選資料夾，匯出 5 份")
        self.finish()
        self.assertEqual(self.there(), [
            "夏季公演 臺北場/將進酒/00-將進酒-總譜.pdf", "夏季公演 臺北場/將進酒/02-將進酒-高音笙.pdf",
            *(f"夏季公演 臺北場/春天組曲/Ⅳ 水鄉綠野/{name}" for name in ("00-水鄉綠野-總譜.pdf", "01-水鄉綠野-梆笛.pdf", "02-水鄉綠野-高胡.pdf")),
        ])
        self.assertTrue(self.window._concerts.isVisible())
        self.assertEqual(self.said(), "匯出了 5 份")
        self.click(self.window._toast, "打開資料夾")
        self.assertEqual(self.opener.opened, [os.path.join(self.target, "夏季公演 臺北場")])

    def test_exporting_again_says_how_many_have_the_same_name(self):
        self.open_concert()
        self.click(self.window, "選資料夾，匯出 5 份")
        self.finish()
        self.click(self.window._concerts, "更多")
        self.pick_from_menu("匯出這場的譜")
        self.finish()
        self.assertEqual(self.rows()[1:], [
            ["＋", "將進酒", "2 份　夏季公演 臺北場/將進酒/", "2 份已經有同名的，會存成「00-將進酒-總譜 (2).pdf」等　缺 二胡"],
            [
                "＋", "春天 Ⅳ 水鄉綠野", "3 份　夏季公演 臺北場/春天組曲/Ⅳ 水鄉綠野/",
                "3 份已經有同名的，會存成「00-水鄉綠野-總譜 (2).pdf」等",
            ],
        ])
        self.click(self.window, "匯出 5 份")
        self.finish()
        self.assertEqual(len(self.there()), 10)

    def test_a_piece_only_partly_written_says_which(self):
        files = Meanwhile()
        self.open_concert(files)
        files.happenings["copy_4"], files.copied = OSError(errno.ENOSPC, "full"), 0
        self.click(self.window, "選資料夾，匯出 5 份")
        self.finish()
        self.assertEqual(self.warned(), ["「夏季公演 臺北場」匯出了 3 份，2 份沒有：磁碟滿了"])
        self.assertEqual(self.rows(), [
            ["～", "全部"], ["－", "將進酒", "2 份　夏季公演 臺北場/將進酒/", "缺 二胡", "已匯出"],
            ["＋", "春天 Ⅳ 水鄉綠野", "已匯出：總譜", "沒有匯出：梆笛、高胡"],
        ])
        self.click(self.window, "匯出 2 份")
        self.finish()
        self.assertEqual(len(self.there()), 5)

    def test_a_whole_suite_says_which_movement(self):
        """整套一起演是一列：沒寫好的寫出是哪個樂章的"""
        self.core._change(lambda edits: add_places(edits, self.spring))
        rows = [row.id for row in self.core.view.concerts.concert(self.concert_id).rows]
        self.core.remove_from_program(rows)
        self.core.add_to_program(self.concert_id, [Pick(self.spring)])
        files = Meanwhile()
        self.open_concert(files)
        files.happenings["copy_4"], files.copied = OSError(errno.ENOSPC, "full"), 0
        self.click(self.window._export, self.accept().text())
        self.finish()
        words = " ".join(self.rows()[1])
        self.assertRegex(words, "已匯出：Ⅳ 水鄉綠野　總譜.*沒有匯出：.*Ⅳ 水鄉綠野　高胡")

    def test_a_movement_deleted_behind_is_said_and_no_other_takes_its_place(self):
        self.core._change(lambda edits: add_places(edits, self.spring))
        self.open_concert()
        self.assertEqual(self.accept().text(), "選資料夾，匯出 5 份")
        movement = self.core.view.concerts.concert(self.concert_id).rows[1].movement_id
        self.core.remove_movement(movement)
        self.app.processEvents()
        self.assertEqual(self.rows()[2], ["春天 Ⅳ 水鄉綠野", "刪掉的樂章"])
        self.click(self.window, "選資料夾，匯出 2 份")
        self.finish()
        self.assertEqual({os.path.dirname(path) for path in self.there()}, {"夏季公演 臺北場/將進酒"})

    def test_a_concert_without_pieces_has_nothing_to_export(self):
        self.core.remove_from_program([row.id for row in self.core.view.concerts.concert(self.concert_id).rows])
        self.open_it()
        self.window.go(Place.PERFORMANCES)
        self.click(self.window._concerts, "更多")
        menu = QApplication.activePopupWidget()
        self.assertEqual([action.text() for action in menu.actions()], ["刪除這場"])
        menu.close()


class TestLayout(ExportWindowCase):
    """版面與鍵盤，中英文各一次"""

    LONG = "神遊浯州醉金城與難忘的潑水節聯合演出版本的改編曲"

    def setUp(self):
        super().setUp()
        self.target = self.picker.export_to = self.wide_folder()

    def check(self, language: str):
        """一首與整場，連同同名的、缺譜的、沒有寫好的"""
        self.core.set_info(self.piece_id, "", "", InfoField.TITLE, self.LONG)
        concert_id = self.core.add_concert(self.LONG, "2027-07-17", "")
        self.core.add_to_program(concert_id, [Pick(self.piece_id)])
        files = Meanwhile()
        window = self.open_it(files)
        if get_locale() != language:
            window._choose_language(language)
        self.core.drop_score(self.core.view.piece(self.piece_id).voices[0].part_id)
        self.put_there(f"02-{self.LONG}-高音笙.pdf")
        window._export_piece(self.piece_id, "", self.core.view.piece(self.piece_id).score.part_id)
        self.measure()
        self.page._change_folder()
        self.finish()
        self.measure()
        files.happenings["copy_2"], files.copied = OSError(errno.ENOSPC, "full"), 0
        window._export_concert(concert_id)
        self.finish()
        self.measure()
        self.page._start()
        self.finish()
        self.assertEqual(len(self.warned()), 1)
        self.measure(self.page)  # 上方提示的按鈕各頁都有，寬度不跟底下那一頁的對

    def measure(self, page=None):
        """現在這樣沒有截字、疊在一起，鍵盤都到得了；page 省略時連最左欄一起量"""
        self.assertEqual(layout_problems(page or self.window.centralWidget()), [])
        self.assertEqual(out_of_keyboard_reach(self.window), [])

    def test_chinese(self):
        self.check("zh_TW")

    def test_english(self):
        self.check("en")


if __name__ == "__main__":
    unittest.main()
