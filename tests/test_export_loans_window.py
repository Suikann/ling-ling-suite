# -*- coding: utf-8 -*-
"""
匯出時借給誰：填了就順便記一筆，不可外借的不能填；整場的不可外借的勾不了（ui/app/export_page.py、borrower_bar.py）
"""
import errno
import os
import sys
import unittest
from datetime import datetime

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from PySide6.QtCore import QEvent, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QAbstractButton, QLabel

from core.catalog_constants import SHEET_EDITIONS, SHEET_LOANS
from core.concerts import Pick
from core.constants import LOCALE_EN
from core.locale import set_locale
from core.piece_info import InfoField
from tests.catalog_core_case import add_places, read_as_one, score_folder
from tests.failing_writes import FailingWrites, Meanwhile
from tests.page_layout import layout_problems, out_of_keyboard_reach
from tests.test_export_window import NAMES, ExportWindowCase
from ui.app.parts import Field


class LendingCase(ExportWindowCase):
    """「將進酒」只有一個版本；「春天」兩個版本，各有整首與兩個樂章"""

    def setUp(self):
        super().setUp()
        folder = score_folder(self.outside, "春天", "春天-總譜.pdf", "春天-梆笛.pdf")
        self.spring = self.core.import_piece(read_as_one(self.core, [folder]).chosen())
        self.core._change(lambda edits: add_places(edits, self.spring))
        self.first, self.second = self.editions(self.spring)
        self.sole, = self.editions(self.piece_id)

    def editions(self, piece_id: str) -> list:
        """一首的版本（編號）"""
        return [row_id for row_id, row in self.core.view.rows[SHEET_EDITIONS].items() if row["piece_id"] == piece_id]

    def open_it(self, files=None):
        """同上，今天是 2026-12-28"""
        window = super().open_it(files)
        self.core._now = lambda: datetime(2026, 12, 28, 20, 0).astimezone()
        return window

    def export_from(self, voice: str = "高音笙"):
        """點「將進酒」的一個聲部，按「匯出」"""
        self.click_words(self.window, "曲目", "將進酒")
        super().export_from(voice)

    @property
    def field(self) -> Field:
        """借給誰"""
        return next(field for field in self.page.findChildren(Field) if field.accessibleName() == "借給")

    def lend_to(self, name: str):
        """填借給誰"""
        self.field.setFocus()
        self.field.selectAll()
        self.type_words(self.field, name)
        QTest.qWait(1)

    def loans(self) -> list:
        """譜庫記著的每一筆：版本、日期、借給誰、給了什麼"""
        rows = self.core.view.rows[SHEET_LOANS].values()
        return [(row["edition_id"], row["date"], row["borrower"], row["items"]) for row in rows]

    def export_all(self, name: str = ""):
        """整首匯出給 name"""
        self.export_from("高音笙")
        self.click_words(self.window, "要匯出的譜", "全部")
        if name:
            self.lend_to(name)
        self.accept().click()
        self.finish()


class TestOnePiece(LendingCase):
    """匯出一首"""

    def test_exporting_to_somebody_records_it(self):
        self.open_it()
        self.export_all("甲團")
        self.assertEqual(self.there(), sorted(NAMES))
        self.assertEqual(self.loans(), [(self.sole, "2026-12-28", "甲團", f"{len(NAMES)} 份")])
        self.assertEqual(self.said(), f"匯出了 {len(NAMES)} 份　記下了借給甲團")
        self.window.undo()
        self.assertEqual(self.loans(), [])

    def test_for_oneself_nothing_is_recorded(self):
        self.open_it()
        self.export_all()
        self.assertEqual((self.loans(), self.said()), ([], f"匯出了 {len(NAMES)} 份"))
        self.assertFalse(self.core.view.rows[SHEET_LOANS])
        self.export_from("高音笙")
        self.assertEqual(self.field.text(), "")

    def test_the_next_export_starts_with_nobody(self):
        self.open_it()
        self.export_all("甲團")
        self.export_from("高音笙")
        self.assertEqual(self.field.text(), "")

    def test_an_edition_not_for_loan_can_still_be_exported_for_oneself(self):
        self.core.set_not_for_loan(self.piece_id, self.sole, True)
        self.open_it()
        self.export_from("高音笙")
        self.assertIn("此版本不可外借", self.words_on(self.page))
        self.assertFalse(self.field.isVisible())
        self.accept().click()
        self.finish()
        self.assertEqual((self.there(), self.loans()), ([NAMES[2]], []))

    def test_what_to_look_at_before_lending(self):
        self.core.set_info(self.piece_id, "", self.sole, InfoField.NOTES, "借給學弟妹前先問老師")
        self.core.lend(self.piece_id, self.sole, "某某大學國樂社", "2024-03-08")
        self.open_it()
        self.export_from("高音笙")
        self.assertIn("借給學弟妹前先問老師　借給過某某大學國樂社", self.words_on(self.page))
        self.core.lend(self.piece_id, self.sole, "某某高中國樂社", "2025-09-03")
        QTest.qWait(1)
        self.assertIn("借給學弟妹前先問老師　借過 2 次，上次某某高中國樂社", self.words_on(self.page))

    def test_only_the_other_edition_is_not_for_loan(self):
        self.core.set_not_for_loan(self.spring, self.second, True)
        self.open_it()
        self.window._export_piece(self.spring, self.second, "")
        self.assertFalse(self.field.isVisible())
        self.click(self.window, "取消")
        self.window._export_piece(self.spring, self.first, "")
        self.assertTrue(self.field.isVisible())

    def test_closed_elsewhere_while_the_button_is_held(self):
        self.open_it()
        self.export_from("高音笙")
        self.page._change_folder()
        self.finish()
        self.lend_to("甲團")
        self.hold_button(self.accept(), lambda: self.core.set_not_for_loan(self.piece_id, self.sole, True))
        self.finish()
        self.assertEqual((self.there(), self.loans()), ([], []))
        self.assertIn("此版本不可外借", self.words_on(self.page))


class TestHalfWay(LendingCase):
    """只寫好一部分、停下來、關視窗"""

    def test_a_full_disk_records_what_was_written_and_the_rest_joins_it(self):
        files = Meanwhile()
        self.open_it(files)
        files.happenings["copy_3"] = OSError(errno.ENOSPC, "full")
        self.export_all("甲團")
        self.assertEqual(len(self.there()), 2)
        self.assertEqual(self.loans(), [(self.sole, "2026-12-28", "甲團", "2 份")])
        self.assertEqual(self.said(), "記下了借給甲團")
        self.accept().click()
        self.finish()
        self.assertEqual(self.loans(), [(self.sole, "2026-12-28", "甲團", f"{len(NAMES)} 份")])

    def half_way(self, name: str = "甲團"):
        """匯出給 name，寫好兩份之後磁碟滿了"""
        files = Meanwhile()
        self.open_it(files)
        files.happenings["copy_3"] = OSError(errno.ENOSPC, "full")
        self.export_all(name)
        self.assertEqual(len(self.there()), 2)

    def go_on(self):
        """再按一次匯出，寫完剩下的"""
        self.accept().click()
        self.finish()

    def test_starting_over_in_another_folder_is_still_the_same_record(self):
        """隨身碟滿了換一個大的，從頭寫：同一份只算一次"""
        self.half_way()
        self.target = self.picker.export_to = os.path.join(self.outside, "大的隨身碟")
        os.makedirs(self.target)
        self.page._change_folder()
        self.finish()
        self.go_on()
        self.assertEqual(self.there(), sorted(NAMES))
        self.assertEqual(self.loans(), [(self.sole, "2026-12-28", "甲團", f"{len(NAMES)} 份")])
        self.assertEqual(self.said(), f"匯出了 {len(NAMES)} 份　記下了借給甲團")

    def test_another_folder_for_somebody_else_counts_all_of_it(self):
        self.half_way()
        self.picker.export_to = os.path.join(self.outside, "乙團的")
        os.makedirs(self.picker.export_to)
        self.page._change_folder()
        self.finish()
        self.lend_to("乙團")
        self.go_on()
        self.assertEqual([each[2:] for each in self.loans()], [("甲團", "2 份"), ("乙團", f"{len(NAMES)} 份")])

    def test_the_name_filled_in_half_way_counts_what_was_already_written(self):
        """一開始忘了填：同一個資料夾裡的都是給出去的"""
        self.half_way("")
        self.assertEqual(self.loans(), [])
        self.lend_to("甲團")
        self.go_on()
        self.assertEqual(self.loans(), [(self.sole, "2026-12-28", "甲團", f"{len(NAMES)} 份")])

    def test_a_wrong_name_undone_goes_to_the_right_one(self):
        self.half_way("申團")
        self.core.undo()
        QTest.qWait(1)
        self.lend_to("甲團")
        self.go_on()
        self.assertEqual(self.loans(), [(self.sole, "2026-12-28", "甲團", f"{len(NAMES)} 份")])

    def test_the_rest_for_somebody_else_counts_only_the_rest(self):
        self.half_way()
        self.lend_to("乙團")
        self.go_on()
        self.assertEqual([each[2:] for each in self.loans()], [("甲團", "2 份"), ("乙團", f"{len(NAMES) - 2} 份")])

    def test_stopping_records_what_was_given(self):
        files = Meanwhile()
        self.open_it(files)
        files.happenings["copy_2"] = self.page_stops
        self.export_all("甲團")
        self.assertEqual(self.loans(), [(self.sole, "2026-12-28", "甲團", f"{len(self.there())} 份")])
        self.assertIn("記下了借給甲團", self.said())

    def page_stops(self, _target):
        """人按了「停下來」"""
        self.page._stop_writing()

    def test_nothing_written_is_not_recorded(self):
        files = Meanwhile()
        self.open_it(files)
        files.happenings["copy_1"] = OSError(errno.ENOSPC, "full")
        self.export_all("甲團")
        self.assertEqual((self.there(), self.loans()), ([], []))

    def test_closing_the_window_half_way_records_what_was_given(self):
        files = Meanwhile()
        self.open_it(files)
        files.happenings["copy_3"] = lambda _target: self.page._writing.cancel()
        self.export_from("高音笙")
        self.click_words(self.window, "要匯出的譜", "全部")
        self.lend_to("甲團")
        self.accept().click()
        self.window.close()  # 先問要不要做完
        self.window.close()
        written = len(self.there())
        again = self.open_core()
        self.assertEqual([row["items"] for row in again.view.rows[SHEET_LOANS].values()], [f"{written} 份"] if written else [])

    def test_when_the_record_cannot_be_stored_it_says_so_and_tries_again(self):
        files = FailingWrites()
        self.open_it(files)
        self.export_from("高音笙")
        self.lend_to("甲團")
        files.block(os.path.join(self.catalog, "catalog.json"))
        self.accept().click()
        self.finish()
        self.assertEqual((len(self.there()), self.loans()), (1, []))
        self.assertTrue(any(words.startswith("沒有記下借給甲團：") for words in self.warned()), self.warned())
        self.assertEqual(self.said(), "匯出了 1 份")
        files.unblock()
        self.click(self.window._notices, "再記一次")
        self.assertEqual(self.loans(), [(self.sole, "2026-12-28", "甲團", "1 份")])
        self.assertFalse(any("沒有記下" in words for words in self.warned()))


class TestUndoFromWhatItSays(LendingCase):
    """匯出時順便記下的，說的那句附「復原」：只拿掉它說的那一筆，匯出的檔留著"""

    def offered(self) -> list:
        """下方那句話附的按鈕"""
        return [button.text() for button in self.window._toast.findChildren(QAbstractButton) if button.isVisible()]

    def test_everything_written(self):
        self.open_it()
        self.export_all("甲團")
        self.assertEqual((self.said(), self.offered()), (f"匯出了 {len(NAMES)} 份　記下了借給甲團", ["打開資料夾", "復原"]))
        self.click(self.window._toast, "復原")
        self.assertEqual((self.loans(), len(self.there())), ([], len(NAMES)))

    def test_something_else_changed_afterwards(self):
        """又改了別的：「復原」收起來，「打開資料夾」還在"""
        self.open_it()
        self.export_all("甲團")
        self.core.create_piece("又新增一首")
        QTest.qWait(1)
        self.assertEqual(self.offered(), ["打開資料夾"])
        self.click(self.window._toast, "打開資料夾")
        self.assertEqual((self.opener.opened, len(self.loans())), ([self.target], 1))

    def test_for_oneself_there_is_nothing_to_undo(self):
        self.open_it()
        self.export_all()
        self.assertEqual(self.offered(), ["打開資料夾"])

    def half_way(self, happening):
        """寫到第三份時出了事：記下了寫好的，說的那句復原得回來"""
        files = Meanwhile()
        self.open_it(files)
        files.happenings["copy_3"] = happening
        self.export_all("甲團")
        self.assertEqual((len(self.loans()), self.offered()), (1, ["復原"]), self.said())
        self.click(self.window._toast, "復原")
        self.assertEqual(self.loans(), [])

    def test_half_written(self):
        self.half_way(OSError(errno.ENOSPC, "full"))

    def test_stopped(self):
        self.half_way(lambda _temporary: self.page._writing.cancel())

    def test_recorded_again(self):
        """沒有記成的有兩團：一次記好、說是哪兩團，復原也是一次"""
        files = FailingWrites()
        self.open_it(files)
        files.block(os.path.join(self.catalog, "catalog.json"))
        for name in ("甲團", "乙團"):
            self.export_from("高音笙")
            self.lend_to(name)
            self.accept().click()
            self.finish()
        files.unblock()
        self.click(self.window._notices, "再記一次")
        self.assertEqual((self.said(), self.offered()), ("記下了借給甲團、乙團", ["復原"]))
        self.assertEqual([each[2] for each in self.loans()], ["甲團", "乙團"])
        self.click(self.window._toast, "復原")
        self.assertEqual(self.loans(), [])


class ConcertCase(LendingCase):
    """整場：「將進酒」、「春天」第二個版本的兩個樂章與第一個版本的第一個樂章"""

    def setUp(self):
        super().setUp()
        self.concert = self.core.add_concert("夏季公演", "2027-07-17", "中山堂")
        movements = [each.id for each in next(entry for entry in self.core.view.pieces if entry.id == self.spring).movements]
        self.core.add_to_program(self.concert, [
            Pick(self.piece_id), *(Pick(self.spring, each, self.second) for each in movements), Pick(self.spring, movements[0], self.first),
        ])


class TestWholeConcert(ConcertCase):
    """整場"""

    def test_what_is_not_for_loan_cannot_be_ticked_while_lending(self):
        self.core.set_not_for_loan(self.spring, self.first, True)
        self.open_it()
        self.window._export_concert(self.concert)
        self.assertEqual(len(self.ticked()), 5)  # 連同「全部」
        self.lend_to("甲團")
        rows = self.rows()
        self.assertEqual((rows[0][0], len(self.ticked())), ("＋", 4))
        self.assertEqual((rows[-1][0], rows[-1][-1]), ("春天 Ⅰ 水鄉綠野", "不可外借"))
        both = [row[-2] for row in rows if "春天 Ⅰ 水鄉綠野" in row]  # 同一個樂章的兩個版本，看資料夾分得出是哪一個
        self.assertEqual(len(set(both)), 2, both)
        self.click_words(self.window, "要匯出的譜", "不可外借")
        self.assertEqual(len(self.ticked()), 4)
        self.field.clear()
        self.page._borrower.changed.emit()
        self.assertEqual(len(self.ticked()), 5, "不借了就勾回來")

    def test_one_record_for_each_edition_says_which_movements(self):
        self.open_it()
        self.window._export_concert(self.concert)
        self.lend_to("甲團")
        self.accept().click()
        self.finish()
        self.assertEqual(sorted(self.loans()), sorted([
            (self.sole, "2026-12-28", "甲團", f"{len(NAMES)} 份"),
            (self.second, "2026-12-28", "甲團", "Ⅰ 水鄉綠野　1 份、Ⅱ 春雨　1 份"), (self.first, "2026-12-28", "甲團", "Ⅰ 水鄉綠野　1 份"),
        ]))
        self.window.undo()
        self.assertEqual(self.loans(), [])

    def test_each_piece_says_who_borrowed_it_while_lending(self):
        self.core.lend(self.piece_id, self.sole, "某某大學國樂社", "2024-03-08")
        self.open_it()
        self.window._export_concert(self.concert)
        self.assertNotIn("某某大學", str(self.rows()))
        self.lend_to("甲團")
        self.assertIn("借給過某某大學國樂社", str(self.rows()[1]))


class TestClosedAlreadyThere(ConcertCase):
    """一開始忘了填借給誰，不可外借的那一首已經寫進資料夾（decisions 第 30 條）：不記成借出，說要先拿掉"""

    TOLD = "給人之前先拿掉資料夾裡不可外借的「將進酒」"

    def half_way(self):
        """第一首不可外借；沒填借給誰，寫好兩份之後磁碟滿了"""
        self.core.set_not_for_loan(self.piece_id, self.sole, True)
        files = Meanwhile()
        self.open_it(files)
        files.happenings["copy_3"] = OSError(errno.ENOSPC, "full")
        self.window._export_concert(self.concert)
        self.accept().click()
        self.finish()
        self.assertEqual(len(self.there()), 2)
        self.assertNotIn(self.TOLD, self.warned())

    def test_it_is_said_and_not_recorded(self):
        self.half_way()
        self.lend_to("甲團")
        self.assertIn(self.TOLD, self.warned())
        row = next(row for row in self.rows() if "將進酒" in row)
        self.assertEqual((row[0], row[-1]), ("將進酒", "不可外借"))
        self.assertTrue(row[1].startswith("已匯出："), row)
        self.accept().click()
        self.finish()
        self.assertEqual({each[0] for each in self.loans()}, {self.first, self.second})
        self.assertIn(self.TOLD, self.warned(), "寫完了、回到來的地方，還沒給人")
        self.click(self.window._notices, "打開資料夾")
        self.assertEqual(self.opener.opened[-1:], [os.path.join(self.target, "夏季公演")])

    def test_the_whole_piece_says_exported(self):
        self.core.set_not_for_loan(self.spring, self.first, True)
        self.open_it()
        path = self.core.score_path(self.core.view.piece(self.piece_id).voices[0].md5)
        os.rename(path, path + ".away")  # 有一份寫不出去，其他的都寫好了
        self.window._export_concert(self.concert)
        self.accept().click()
        self.finish()
        self.lend_to("甲團")
        self.assertEqual(self.rows()[-1][-1], "已匯出　不可外借")
        os.rename(path + ".away", path)
        self.accept().click()
        self.finish()
        self.assertEqual({each[0] for each in self.loans()}, {self.sole, self.second})

    def test_what_to_do_is_seen_in_a_narrow_window(self):
        """好幾首、英文、視窗窄：放不下時縮的是曲名，人要做的事看得到"""
        for edition in (self.first, self.second):
            self.core.set_not_for_loan(self.spring, edition, True)
        self.core.set_not_for_loan(self.piece_id, self.sole, True)
        self.open_it()
        path = self.core.score_path(self.core.view.piece(self.piece_id).voices[0].md5)
        os.rename(path, path + ".away")  # 有一份寫不出去，才留在這一頁
        self.window._export_concert(self.concert)
        self.accept().click()
        self.finish()
        self.lend_to("甲團")
        self.window.resize(900, 700)
        self.addCleanup(set_locale, "zh_TW")
        for locale, told in (
            ("zh_TW", "給人之前先拿掉資料夾裡不可外借的"), (LOCALE_EN, "Remove before giving the folder away, not for loan:"),
        ):
            with self.subTest(locale=locale):
                self.window._choose_language(locale)
                QTest.qWait(1)
                label = next(label for label in self.window._notices.findChildren(QLabel) if "將進酒" in label.text())
                seen = label.fontMetrics().elidedText(label.text(), Qt.ElideRight, label.contentsRect().width())
                self.assertIn("春天 Ⅱ 春雨", label.text())
                self.assertTrue(seen.startswith(told), seen)

    def test_for_oneself_again_it_is_taken_back(self):
        self.half_way()
        self.lend_to("甲團")
        self.field.clear()
        self.page._borrower.changed.emit()
        self.assertNotIn(self.TOLD, self.warned())
        self.assertIn("已匯出", str(self.rows()))

    def test_taken_out_of_the_folder_it_is_no_longer_said(self):
        self.half_way()
        self.lend_to("甲團")
        self.take_out("將進酒")
        self.assertNotIn(self.TOLD, self.warned())

    def take_out(self, title: str):
        """人在檔案總管把這一首從資料夾拿掉，再切回視窗"""
        for folder, _inside, names in os.walk(self.target):
            for name in names:
                if title in name:
                    os.remove(os.path.join(folder, name))
        self.come_back()

    def come_back(self):
        """切回視窗"""
        self.app.sendEvent(self.window, QEvent(QEvent.ActivationChange))
        self.finish()

    def test_taken_out_after_everything_was_exported(self):
        """都寫好、離開匯出頁之後才拿掉：切回視窗就不再說；還沒拿掉、資料夾看不到的照樣說著"""
        self.half_way()
        self.lend_to("甲團")
        self.accept().click()
        self.finish()
        self.assertFalse(self.page.isVisible())
        self.come_back()
        self.assertIn(self.TOLD, self.warned())
        os.rename(self.target, self.target + "拔掉了")
        self.come_back()
        self.assertIn(self.TOLD, self.warned())
        os.rename(self.target + "拔掉了", self.target)
        self.take_out("將進酒")
        self.assertNotIn(self.TOLD, self.warned())
        self.assertEqual({each[0] for each in self.loans()}, {self.first, self.second})

    def test_dismissed_it_does_not_come_back_with_fewer_names(self):
        """按了「先不理」之後拿掉其中一首：不再跳出來"""
        for piece_id, edition in ((self.piece_id, self.sole), (self.spring, self.first)):
            self.core.set_not_for_loan(piece_id, edition, True)
        self.open_it()
        path = self.core.score_path(self.core.view.piece(self.piece_id).voices[0].md5)
        os.rename(path, path + ".away")
        self.window._export_concert(self.concert)
        self.accept().click()
        self.finish()
        self.lend_to("甲團")
        self.assertIn(f"{self.TOLD}、「春天 Ⅰ 水鄉綠野」", self.warned())
        next(each for each in reversed(self.window._notices.findChildren(QAbstractButton)) if each.text() == "先不理").click()
        QTest.qWait(1)
        self.assertNotIn("將進酒", str(self.warned()))
        self.take_out("將進酒")
        self.assertNotIn("春天", str(self.warned()))


class TestLayout(LendingCase):
    """放得下、鍵盤走得到"""

    def test_every_width_in_both_languages(self):
        self.core.set_info(self.piece_id, "", self.sole, InfoField.NOTES, "借給學弟妹前先問老師，影本不可以再給別人")
        self.core.lend(self.piece_id, self.sole, "某某高中國樂社與校友聯合演出團", "2025-09-03")
        self.target = self.picker.export_to = self.wide_folder()
        self.open_it()
        self.export_from("高音笙")
        self.page._change_folder()
        self.finish()
        self.addCleanup(set_locale, "zh_TW")
        for locale in ("zh_TW", LOCALE_EN):
            self.window._choose_language(locale)
            for closed in (False, True):
                self.core.set_not_for_loan(self.piece_id, self.sole, closed)
                QTest.qWait(1)
                with self.subTest(locale=locale, closed=closed):
                    self.assertEqual(layout_problems(self.window), [])
                    self.assertEqual(out_of_keyboard_reach(self.window), [])


if __name__ == "__main__":
    unittest.main()
