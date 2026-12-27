# -*- coding: utf-8 -*-
"""
收進的提示列與「查看」的接線測試（offscreen）

譜庫視窗與主視窗在收進人在譜庫目錄上改的內容之後，頂端的提示列寫出幾處、「查看」列出原值與新值；打開專案時先收進再
更新快照，存檔時不會用舊的值蓋掉剛收進的。收不收得進的規則在 tests/test_catalog_take_in.py，這裡不重測，也不測畫面。
"""
import os
import sys
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'src'))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import (
    QApplication, QComboBox, QDialog, QFormLayout, QGroupBox, QLabel, QLineEdit, QListWidget, QMessageBox, QPushButton,
    QTableWidget, QTabWidget, QTextEdit, QWidget,
)

from core.catalog_constants import (
    SHEET_COMPOSERS, SHEET_CONCERTS, SHEET_DURATIONS, SHEET_OVERVIEW, SHEET_PARTS, SHEET_PARTS_PAGE, SHEET_PERFORMANCES,
    SHEET_PERFORMANCES_PAGE, SHEET_PIECES,
)
from core.catalog_errors import CatalogErrorKind
from core.catalog_decisions import (
    Choice, ChoiceField, Dropped, PageSpot, Picked, PutBack, Removed, Typed, UndecidedChange, UndecidedKind,
)
from core.catalog_take_in_report import AddedKind, AddedRow, BlockedPage, DiscardedCell, TakeInReport, TakenCell, UnreadCell
from core.locale import get_locale, phrase, set_locale, t
from core.models import Headcount
from services.catalog_service import CatalogService
from test_catalog_link import records
from test_catalog_overview_page import COLUMNS
from test_catalog_refresh_window import RefreshWindowTestCase
from test_catalog_service import add_row
from test_catalog_window import WritesTestCase, wait_until
from tests.test_main_window import answering_prompts, opening
from ui.catalog_error_bar import CatalogErrorBar
from ui.decide_bar import DecideBar, DecideDialog
from ui.instrumentation_table import InstrumentationTable
from ui.take_in_bar import TakeInBar, TakeInDialog, notice_text


def type_on_page(google, column: str, value: str) -> None:
    """人在曲目總覽第一首的一欄打字"""
    google.sheets.set_cell(SHEET_OVERVIEW, f"{chr(ord('A') + COLUMNS.index(column))}2", value)


def viewed(bar: TakeInBar) -> list:
    """按提示列的「查看」，回傳對照表每一列的文字"""
    tables = []

    def read(dialog: TakeInDialog) -> int:
        """記下對照表的內容就關掉"""
        table = dialog.findChild(QTableWidget)
        tables.append([
            [table.item(row, column).text() for column in range(table.columnCount())] for row in range(table.rowCount())
        ])
        return 0
    with mock.patch.object(TakeInDialog, "exec", read):
        bar.view_button.click()
    return tables[0]


def click(dialog: DecideDialog, text: str) -> None:
    """按畫面上寫著 text 的按鈕，等它換好那一頁

    畫面以 0 毫秒的計時器換頁，處理一輪事件不保證輪到它；之後排的同樣計時器觸發了，它就做完了。
    """
    next(b for b in dialog.findChildren(QPushButton) if b.text() == text).click()
    done = []
    QTimer.singleShot(0, lambda: done.append(True))
    wait_until(lambda: bool(done))


def deciding(bar: DecideBar, *clicks: str) -> None:
    """按提示列的「處理…」，依序按畫面上的按鈕，最後按「套用」"""
    def choose(dialog: DecideDialog) -> int:
        """選好就套用"""
        for text in clicks:
            click(dialog, text)
        assert dialog.apply_button.isEnabled()
        return QDialog.Accepted
    with mock.patch.object(DecideDialog, "exec", choose):
        bar.open_button.click()


class TestDecideDialog(unittest.TestCase):
    """一次看一處的畫面：只照 UndecidedChange 寫，不認得個別的種類"""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    @staticmethod
    def missing(title: str) -> UndecidedChange:
        """少了一列"""
        return UndecidedChange(
            PageSpot(SHEET_OVERVIEW, title, "", title, title), UndecidedKind.MISSING, phrase("decide.why.missing"),
            (
                Choice(phrase("decide.put_back"), (PutBack(title),)),
                Choice(phrase("decide.remove"), (Removed(title),), note=(phrase("decide.remove.drive_kept"),), danger=True),
            ),
        )

    # 有選單與要打字的欄位，種類的名稱與選擇都由資料給
    NEW = UndecidedChange(
        PageSpot("演出", "added:5", "", "", "展覽會之畫"), UndecidedKind.INDISTINCT, phrase("decide.why.indistinct_new"),
        (
            Choice(phrase("decide.other_piece"), (Typed("added:5", "piece", field="piece"),), (
                ChoiceField("piece", phrase("decide.text", text="曲目"), phrase("decide.text", text="選一首"), ("甲", "乙")),
            )),
            Choice(phrase("decide.rewrite_distinction"), (), (
                ChoiceField("x", phrase("decide.field.distinction"), phrase("decide.hint.distinction")),
            )),
            Choice(phrase("decide.drop"), (Dropped("added:5"),)),
        ),
    )

    def dialog(self, *changes: UndecidedChange) -> DecideDialog:
        """開著這幾處的畫面"""
        dialog = DecideDialog(changes)
        self.addCleanup(dialog.deleteLater)
        return dialog

    def names(self, dialog: DecideDialog) -> QListWidget:
        """左邊的清單"""
        return dialog.findChild(QListWidget)

    def test_a_choice_without_fields_goes_on_to_the_next_and_again_takes_it_back(self):
        first, second = self.missing("花好月圓"), self.missing("山村組曲")
        dialog = self.dialog(first, second)
        self.assertEqual((dialog.count.text(), dialog.apply_button.isEnabled()), ("選好 0 處，2 處先不處理", False))
        click(dialog, "從譜庫移除")
        wait_until(lambda: self.names(dialog).currentRow() == 1)
        self.assertEqual(self.names(dialog).item(0).text(), "花好月圓\n少了一列｜從譜庫移除")
        self.assertEqual((dialog.count.text(), dialog.apply_button.isEnabled()), ("選好 1 處，1 處先不處理", True))
        self.assertEqual(dialog.decisions(), [Picked(first, 1)])
        self.names(dialog).setCurrentRow(0)
        click(dialog, "✓ 從譜庫移除")
        self.assertEqual((dialog.decisions(), dialog.apply_button.isEnabled()), ([], False))

    def test_fields_are_filled_before_it_can_be_applied(self):
        dialog = self.dialog(self.NEW, self.missing("花好月圓"))
        click(dialog, "是另一首曲目")
        menu = dialog.findChild(QComboBox)
        self.assertEqual((menu.currentIndex(), dialog.apply_button.isEnabled()), (-1, False))
        self.assertEqual(dialog.count.text(), "選好 0 處，1 處還沒填完，1 處先不處理")
        self.assertIn("是另一首曲目（還沒填）", self.names(dialog).item(0).text())
        menu.setCurrentText("乙")
        self.assertEqual(dialog.decisions(), [Picked(self.NEW, 0, (("piece", "乙"),))])
        click(dialog, "改寫區別")
        edit = dialog.findChild(QLineEdit)
        edit.setText("  ")
        self.assertFalse(dialog.apply_button.isEnabled())
        edit.setText("簡易版")
        self.assertTrue(dialog.apply_button.isEnabled())
        click(dialog, "下一處")
        self.assertEqual(self.names(dialog).currentRow(), 1)
        self.names(dialog).setCurrentRow(0)
        self.assertEqual(dialog.findChild(QLineEdit).text(), "簡易版")

    def test_missing_rows_are_put_back_together(self):
        gone = self.missing("花好月圓"), self.missing("山村組曲")
        dialog = self.dialog(self.NEW, *gone)
        click(dialog, "少的 2 列全部放回")
        self.assertEqual(dialog.decisions(), [Picked(change, 0) for change in gone])

    def test_a_single_one_has_no_list(self):
        dialog = self.dialog(self.missing("花好月圓"))
        self.assertTrue(self.names(dialog).parentWidget().isHidden())
        self.assertIn("Drive 上的檔不動。", [label.text() for label in dialog.findChildren(QLabel)])

    def test_later_hides_the_same_ones_until_something_else_comes_up(self):
        bar = DecideBar(lambda decisions: None)
        one, two = self.missing("花好月圓"), self.missing("山村組曲")
        bar.show_changes((one, two))
        self.assertEqual((bar.message.text(), bar.isHidden()), ("譜庫目錄有 2 處改動要由你決定。", False))
        bar.later_button.click()
        bar.show_changes((one,))
        self.assertTrue(bar.isHidden())
        bar.show_changes(None)
        self.assertTrue(bar.isHidden())
        bar.show_changes((one, self.NEW), relisted=1)
        self.assertEqual((bar.message.text(), bar.isHidden()),
                         ("譜庫目錄有 2 處改動要由你決定。1 處剛才又變了，沒有套用。", False))
        bar.show_changes(())
        self.assertTrue(bar.isHidden())


class TestNotice(unittest.TestCase):
    """提示列的句子：各算各的，沒有的不寫"""

    SPOT = PageSpot(SHEET_OVERVIEW, "e1", "level", "p1", "花好月圓", "", "難度")

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_new_pieces_new_editions_edits_and_unreadable_cells_are_counted_separately(self):
        report = TakeInReport(
            taken=(TakenCell(self.SPOT, "3", "4"),) * 7,
            added=(AddedRow(self.SPOT, AddedKind.PIECE),) * 3 + (AddedRow(self.SPOT, AddedKind.EDITION),)
            + (AddedRow(self.SPOT, AddedKind.PERFORMANCE),) * 2,
            unread=(UnreadCell(self.SPOT, "四", "3"),) * 2,
        )
        self.assertEqual(notice_text(report), "已從譜庫目錄收進 3 首新曲目、1 個新版本、2 場演出、7 處修改。2 格看不懂，沒有收。")
        self.assertEqual(notice_text(TakeInReport(taken=report.taken[:1])), "已從譜庫目錄收進 1 處修改。")
        self.assertEqual(notice_text(TakeInReport(unread=report.unread[:1])), "1 格看不懂，沒有收。")

    def test_a_page_with_moved_columns_says_which_and_why(self):
        report = TakeInReport(blocked=(BlockedPage(SHEET_OVERVIEW, "作曲家", "D", "C"),))
        self.assertEqual(notice_text(report), "「曲目總覽」沒有收也沒有更新：「作曲家」在 D 欄，請移回 C 欄。")

    def test_edits_of_something_that_is_gone_are_told_and_listed(self):
        bar = TakeInBar(lambda: None)
        bar.show_report(TakeInReport(discarded=(DiscardedCell(self.SPOT, "4", "3"),)))
        self.assertEqual(bar.message.text(), "1 處改動沒有收：那一筆已經不在譜庫。")
        self.assertEqual(viewed(bar), [
            ["那一筆已經不在譜庫，沒有收（1）", "", "", "", ""], ["曲目總覽", "花好月圓", "難度", "3", "4"],
        ])

    def test_what_is_taken_in_before_closing_adds_up_and_closing_starts_over(self):
        bar = TakeInBar(lambda: None)
        bar.show_report(TakeInReport(unread=(UnreadCell(self.SPOT, "四", "3"),)))
        bar.show_report(TakeInReport(taken=(TakenCell(self.SPOT, "3", "4"),)))
        self.assertEqual(bar.message.text(), "已從譜庫目錄收進 1 處修改。")
        bar.close_button.click()
        self.assertTrue(bar.isHidden())
        bar.show_report(TakeInReport(taken=(TakenCell(self.SPOT, "4", "5"),)))
        self.assertEqual(bar.message.text(), "已從譜庫目錄收進 1 處修改。")


class TestCatalogWindow(WritesTestCase):
    """譜庫視窗：打開與寫入時收進的都寫在頂端"""

    def setUp(self):
        super().setUp()
        CatalogService(self.google.sheets, self.google.drive).set_header_locale("zh_TW")
        self.window = self.open_settled()
        self.bar_shown = self.window.findChild(TakeInBar)

    def refresh(self) -> None:
        """按工具列的重新整理，等讀好"""
        self.button(self.window, t("catalog.toolbar.refresh")).click()
        self.idle()

    def test_opening_tells_how_many_and_view_lists_them(self):
        self.assertTrue(self.bar_shown.isHidden())
        type_on_page(self.google, "曲名", "春江")
        type_on_page(self.google, "時長", "六分半")
        self.refresh()
        self.assertEqual(self.list_names(self.window), ["春江"])
        self.assertFalse(self.bar_shown.isHidden())
        self.assertEqual(self.bar_shown.message.text(), "已從譜庫目錄收進 1 處修改。1 格看不懂，沒有收。")
        self.assertEqual(viewed(self.bar_shown), [
            ["看不懂，沒有收（1）", "", "", "", ""],
            ["曲目總覽", "春江花月夜", "時長", "（空白）", "六分半（分:秒，例如 12:30；只寫 12 是 12 分鐘）"],
            ["修改（1）", "", "", "", ""],
            ["曲目總覽", "春江", "曲名", "春江花月夜", "春江（Drive 資料夾一起改名）"],
        ])
        self.bar_shown.close_button.click()
        self.assertTrue(self.bar_shown.isHidden())

    def test_a_page_that_went_wrong_is_told_and_logged_and_the_window_still_works(self):
        url = "https://drive.google.com/drive/folders/elsewhere"
        self.google.sheets.type_link(SHEET_OVERVIEW, f"{chr(ord('A') + COLUMNS.index('樂譜'))}2", url, url)
        with mock.patch.object(self.google.drive, "get_file", side_effect=KeyError("parents")):
            self.refresh()
        self.assertEqual(self.list_names(self.window), ["春江花月夜"])
        self.assertEqual(self.bar_shown.message.text(), "「曲目總覽」收進時出錯，有改動沒有收，下次再試。")
        heading, row = viewed(self.bar_shown)
        self.assertEqual((heading[0], row[0]), ("收進時出錯（1）", "曲目總覽"))
        self.assertIn("KeyError: 'parents'", row[4])
        logs = [os.path.join(self.log_dir, name) for name in os.listdir(self.log_dir)]
        with open(logs[0], encoding="utf-8") as log:
            self.assertIn(row[4], log.read())

    def test_the_folder_that_was_not_renamed_is_told_and_retry_renames_it(self):
        type_on_page(self.google, "曲名", "春江")
        # 列出工作表、讀取、寫入之後改名
        self.google.fail_at(self.google.requests + 4, CatalogErrorKind.OFFLINE)
        self.refresh()
        self.assertTrue(self.bar_text(self.window).startswith(t("take_in.folders_behind") + "｜連不上網路："))
        self.button(self.bar(self.window), "重試").click()
        self.idle()
        self.assertEqual(self.google.drive.file(self.piece_folder).name, "春江")
        self.assertTrue(self.bar(self.window).isHidden())

    def test_saving_a_form_read_earlier_does_not_put_back_what_was_just_taken_in(self):
        info = self.open_piece(self.window).widget(0)
        type_on_page(self.google, "備註", "適合迎新")
        next(e for e in info.findChildren(QLineEdit) if e.text() == "春江花月夜").setText("春江")
        self.button(info, t("catalog.save")).click()
        wait_until(lambda: records(self.google, SHEET_PIECES)[0]["title"] == "春江")
        self.idle()
        self.assertEqual(records(self.google, SHEET_PIECES)[0]["notes"], "適合迎新")
        self.assertFalse(self.bar_shown.isHidden())
        # 下方的欄位也換成收進之後的
        self.assertIn("適合迎新", [edit.toPlainText() for edit in self.window.findChildren(QTextEdit)])

    def test_saving_a_form_does_not_put_back_what_another_window_took_in_meanwhile(self):
        info = self.open_piece(self.window).widget(0)
        type_on_page(self.google, "備註", "適合迎新")
        CatalogService(self.google.sheets, self.google.drive).open_with(lambda: None).error
        next(e for e in info.findChildren(QLineEdit) if e.text() == "春江花月夜").setText("春江")
        self.button(info, t("catalog.save")).click()
        wait_until(lambda: records(self.google, SHEET_PIECES)[0]["title"] == "春江")
        self.idle()
        self.assertEqual(records(self.google, SHEET_PIECES)[0]["notes"], "適合迎新")

    def edit(self, tab: int, label: str, index: int = 0) -> QWidget:
        """下方第 tab 個頁籤裡，標籤是 label 的第 index 個欄位"""
        found = []
        for form in self.window.findChild(QTabWidget).widget(tab).findChildren(QFormLayout):
            for row in range(form.rowCount()):
                name, field = form.itemAt(row, QFormLayout.LabelRole), form.itemAt(row, QFormLayout.FieldRole)
                if name is not None and name.widget() is not None and name.widget().text() == label:
                    found.append(field.widget())
        return found[index]

    def test_what_was_typed_and_not_saved_stays_when_the_open_piece_is_taken_in(self):
        self.open_piece(self.window)
        self.edit(0, t("catalog.piece.name")).setText("春江")
        self.edit(0, t("catalog.piece.composer")).setEditText("任光")
        self.edit(4, t("catalog.edition.publisher")).setText("甲出版社")
        type_on_page(self.google, "難度", "4")
        type_on_page(self.google, "作曲家", "黃貽鈞")
        type_on_page(self.google, "版本備註", "有弓法")
        self.refresh()
        self.assertEqual(self.edit(0, t("catalog.piece.difficulty")).text(), "4")
        self.assertEqual(self.edit(4, t("catalog.edition.notes")).text(), "有弓法")
        self.assertEqual(self.edit(0, t("catalog.piece.name")).text(), "春江")
        self.assertEqual(self.edit(0, t("catalog.piece.composer")).currentText(), "任光")
        self.assertEqual(self.edit(4, t("catalog.edition.publisher")).text(), "甲出版社")
        self.button(self.window.findChild(QTabWidget).widget(0), t("catalog.save")).click()
        wait_until(lambda: records(self.google, SHEET_PIECES)[0]["title"] == "春江")
        self.idle()
        piece = records(self.google, SHEET_PIECES)[0]
        names = {composer["id"]: composer["name"] for composer in records(self.google, SHEET_COMPOSERS)}
        self.assertEqual((names[piece["composer_id"]], piece["difficulty_level"]), ("任光", "4"))

    def test_a_composer_taken_in_shows_in_a_form_nobody_typed_in(self):
        self.open_piece(self.window)
        type_on_page(self.google, "作曲家", "任光")
        self.refresh()
        self.assertEqual(self.edit(0, t("catalog.piece.composer")).currentText(), "任光")

    def test_an_unsaved_headcount_on_the_edition_page_stays(self):
        add_row(self.google, SHEET_PARTS, id="t1", edition_id="e1", instrument_name="琵琶", headcount_min="1")
        editor = self.open_piece(self.window).widget(1).findChild(InstrumentationTable)
        wait_until(lambda: editor.isEnabled())
        table = next(table for table in editor.findChildren(QTableWidget) if table.objectName() != "score_row")
        table.cellWidget(0, editor.column("minimum")).setValue(3)
        type_on_page(self.google, "難度", "4")
        self.refresh()
        self.assertEqual(self.edit(0, t("catalog.piece.difficulty")).text(), "4")
        self.button(self.window.findChild(QTabWidget).widget(1), t("catalog.save")).click()
        wait_until(lambda: records(self.google, SHEET_PARTS)[0]["headcount_min"] == "3")

    def test_the_field_being_typed_in_keeps_the_focus_and_the_cursor(self):
        self.open_piece(self.window)
        self.window.activateWindow()
        title = self.edit(0, t("catalog.piece.name"))
        title.setText("春江月夜")
        title.setFocus()
        title.setCursorPosition(2)
        type_on_page(self.google, "難度", "4")
        self.refresh()
        title = self.edit(0, t("catalog.piece.name"))
        self.assertIs(self.window.focusWidget(), title)
        self.assertEqual(title.cursorPosition(), 2)

    def test_new_rows_are_counted_listed_and_shown_in_the_list(self):
        self.google.sheets.type_cells(SHEET_OVERVIEW, 曲名="步步高", 作曲家="呂文成", 曲種="合奏")
        self.refresh()
        self.assertEqual(self.list_names(self.window), ["春江花月夜", "步步高"])
        self.assertEqual(self.bar_shown.message.text(), "已從譜庫目錄收進 1 首新曲目。")
        self.assertEqual(viewed(self.bar_shown)[1:], [
            ["曲目總覽", "步步高", "新曲目", "", "作曲家 呂文成、曲種 合奏（新增作曲家、資料夾由泠靈建立）"],
        ])

    def test_a_row_that_was_fixed_is_no_longer_listed_as_not_understood(self):
        self.google.sheets.type_row(SHEET_OVERVIEW, ["", "", "呂文成"])
        self.refresh()
        self.assertEqual(self.bar_shown.message.text(), "1 格看不懂，沒有收。")
        self.google.sheets.set_cell(SHEET_OVERVIEW, "A3", "步步高")
        self.refresh()
        self.assertEqual(self.bar_shown.message.text(), "已從譜庫目錄收進 1 首新曲目。")

    def test_a_row_taken_in_by_saving_an_edition_shows_in_the_list_and_on_the_open_piece(self):
        self.open_piece(self.window)
        self.google.sheets.type_row(SHEET_OVERVIEW, ["步步高"])
        type_on_page(self.google, "版本", "甲版")
        self.google.sheets.type_cells(SHEET_OVERVIEW, 曲名="春江花月夜", 版本="乙版")
        self.edit(4, t("catalog.edition.publisher")).setText("甲出版社")
        self.button(self.window.findChild(QTabWidget).widget(4).findChild(QGroupBox), t("catalog.save")).click()
        wait_until(lambda: "步步高" in self.list_names(self.window))
        self.idle()
        self.assertEqual(self.bar_shown.message.text(), "已從譜庫目錄收進 1 首新曲目、1 個新版本、1 處修改。")
        self.assertEqual(self.edit(4, t("catalog.edition.label"), 1).text(), "乙版")

    def test_new_voices_and_rows_that_cannot_be_deleted_are_told_and_listed(self):
        add_row(self.google, SHEET_PARTS, id="t1", edition_id="e1", instrument_name="琵琶", drive_file_id="f1")
        self.refresh()
        self.assertTrue(self.bar_shown.isHidden())
        number = next(n for n, row in enumerate(self.google.sheets.rows(SHEET_PARTS_PAGE), start=1) if row[1] == "t1")
        self.google.sheets.remove_row(SHEET_PARTS_PAGE, number)
        self.google.sheets.type_row(SHEET_PARTS_PAGE, ["春江花月夜", "", "", "", "中阮", "2-3"])
        self.refresh()
        self.assertEqual(self.bar_shown.message.text(), "已從譜庫目錄收進 1 個新聲部。1 列不能刪，已放回。")
        self.assertEqual(viewed(self.bar_shown), [
            ["不能刪，已放回（1）", "", "", "", ""],
            ["編制與分譜", "春江花月夜　琵琶", "", "", "登記了檔案，只能放回"],
            ["新增（1）", "", "", "", ""],
            ["編制與分譜", "春江花月夜　中阮", "新聲部", "", "人數 2-3"],
        ])
        self.assertTrue(self.window.findChild(DecideBar).isHidden())

    def perform(self, **values: str) -> QTableWidget:
        """春江花月夜演過一場（p1），顯示它的演出紀錄頁籤"""
        add_row(self.google, SHEET_PERFORMANCES, id="s1", piece_id="p1", performance_date="2026-05-20", venue="中山堂",
                **{"status": "performed", **values})
        self.refresh()
        self.open_piece(self.window)
        return self.performances()

    def performances(self) -> QTableWidget:
        """演出紀錄頁籤的表格"""
        return self.window.findChild(QTabWidget).widget(2).findChild(QTableWidget)

    def save_performance(self) -> None:
        """按第一場演出的「儲存」，等寫好"""
        self.performances().cellWidget(0, 6).click()
        self.idle()

    def test_a_performance_typed_on_the_page_shows_on_the_open_piece_and_in_the_list(self):
        self.perform()
        self.google.sheets.type_cells(
            SHEET_PERFORMANCES_PAGE, 日期="2026/12/24", 曲名="春江花月夜", 場地="藝文中心", 指揮="周指揮",
        )
        self.refresh()
        self.assertEqual([self.performances().item(row, 0).text() for row in range(self.performances().rowCount())],
                         ["2026-05-20", "2026-12-24"])
        self.assertEqual(self.bar_shown.message.text(), "已從譜庫目錄收進 1 場演出。")
        self.assertEqual(viewed(self.bar_shown)[1:], [
            ["演出", "春江花月夜　2026-12-24", "演出", "", "日期 2026-12-24、場地 藝文中心、指揮 周指揮"],
        ])

    def test_saving_a_performance_sends_only_what_was_edited(self):
        self.perform().item(0, 1).setText("藝文中心")
        self.google.sheets.set_cell(SHEET_PERFORMANCES_PAGE, "A2", "2026/6/6")
        self.google.sheets.set_cell(SHEET_PERFORMANCES_PAGE, self.google.sheets.cell_of(SHEET_PERFORMANCES_PAGE, "指揮", 2), "周指揮")
        CatalogService(self.google.sheets, self.google.drive).open_with(lambda: None).error
        self.save_performance()
        record = records(self.google, SHEET_PERFORMANCES)[0]
        self.assertEqual((record["venue"], record["performance_date"], record["conductor"]), ("藝文中心", "2026-06-06", "周指揮"))

    def test_a_date_typed_in_the_form_is_stored_the_same_way_and_an_old_one_is_left_alone(self):
        table = self.perform()
        for typed, stored in (("2026/6/6", "2026-06-06"), ("六月初", "六月初")):
            table.item(0, 0).setText(typed)
            self.save_performance()
            table = self.performances()
            self.assertEqual(records(self.google, SHEET_PERFORMANCES)[0]["performance_date"], stored)
        self.google.sheets.set_cell(SHEET_CONCERTS, "C2", "2026/6/6")
        self.refresh()
        self.performances().item(0, 1).setText("藝文中心")
        self.save_performance()
        self.assertEqual(records(self.google, SHEET_PERFORMANCES)[0]["performance_date"], "2026/6/6")

    def test_saving_a_performance_leaves_a_status_the_program_does_not_know(self):
        table = self.perform(status="改期")
        self.assertEqual(table.cellWidget(0, 4).currentText(), "改期")
        table.item(0, 1).setText("藝文中心")
        self.save_performance()
        record = records(self.google, SHEET_PERFORMANCES)[0]
        self.assertEqual((record["venue"], record["status"]), ("藝文中心", "改期"))
        status = self.performances().cellWidget(0, 4)
        status.setCurrentIndex(status.findText("已規劃"))
        self.save_performance()
        self.assertEqual(records(self.google, SHEET_PERFORMANCES)[0]["status"], "planned")

    def test_a_performance_moved_to_the_open_piece_while_saving_shows_up(self):
        add_row(self.google, SHEET_PIECES, id="p9", title="步步高")
        add_row(self.google, SHEET_PERFORMANCES, id="s9", piece_id="p9", performance_date="2026-10-10")
        self.perform().item(0, 1).setText("藝文中心")
        number = next(n for n, row in enumerate(self.google.sheets.rows(SHEET_PERFORMANCES_PAGE), start=1) if row[1] == "s9")
        self.google.sheets.set_cell(SHEET_PERFORMANCES_PAGE, self.google.sheets.cell_of(SHEET_PERFORMANCES_PAGE, "曲名", number), "春江花月夜")
        # 寫入其他曲目時收進：畫面上的這首多了一場
        self.window._write("", lambda catalog: catalog.update_piece("p9", {"genre": "合奏"}), lambda _result: None)
        self.idle()
        shown = {(self.performances().item(row, 0).text(), self.performances().item(row, 1).text()) for row in range(2)}
        self.assertEqual(shown, {("2026-05-20", "藝文中心"), ("2026-10-10", "")})

    def test_a_title_that_matches_nothing_is_picked_from_the_menu(self):
        self.google.sheets.type_cells(SHEET_PERFORMANCES_PAGE, 日期="2026-12-24", 曲名="春江花月亱")
        self.refresh()
        change, = self.decide_bar().changes

        def choose(dialog: DecideDialog) -> int:
            """挑選單裡的那一首，套用"""
            click(dialog, "是這一首")
            wait_until(lambda: dialog.findChild(QComboBox) is not None)
            dialog.findChild(QComboBox).setCurrentText("春江花月夜")
            assert dialog.apply_button.isEnabled()
            return QDialog.Accepted
        with mock.patch.object(DecideDialog, "exec", choose):
            self.decide_bar().open_button.click()
        self.idle()
        self.assertEqual((change.spot.title, records(self.google, SHEET_PERFORMANCES)[0]["piece_id"]), ("春江花月亱", "p1"))
        self.assertTrue(self.decide_bar().isHidden())

    def decide_bar(self) -> DecideBar:
        """頂端判斷不了的提示列"""
        return self.window.findChild(DecideBar)

    def test_a_missing_row_is_put_back_from_the_bar(self):
        self.assertTrue(self.decide_bar().isHidden())
        self.google.sheets.remove_row(SHEET_OVERVIEW, 2)
        self.refresh()
        self.assertEqual(self.decide_bar().message.text(), "譜庫目錄有 1 處改動要由你決定。")
        deciding(self.decide_bar(), "放回")
        self.idle()
        self.assertEqual([row[0] for row in self.google.sheets.rows(SHEET_OVERVIEW)[1:]], ["春江花月夜"])
        self.assertTrue(self.decide_bar().isHidden())

    def test_a_removed_piece_leaves_the_list_and_the_details(self):
        self.open_piece(self.window)
        self.google.sheets.remove_row(SHEET_OVERVIEW, 2)
        self.refresh()
        deciding(self.decide_bar(), "從譜庫移除")
        self.idle()
        self.assertEqual((records(self.google, SHEET_PIECES), self.list_names(self.window)), ([], []))
        self.assertIsNone(self.window.findChild(QTabWidget))

    def test_a_failure_is_told_and_retry_applies_the_same_choice(self):
        self.google.sheets.remove_row(SHEET_OVERVIEW, 2)
        self.refresh()
        self.google.fail_next(CatalogErrorKind.OFFLINE)
        deciding(self.decide_bar(), "放回")
        self.idle()
        self.assertEqual((self.decide_bar().isHidden(), len(self.google.sheets.rows(SHEET_OVERVIEW))), (False, 1))
        self.button(self.bar(self.window), "重試").click()
        self.idle()
        self.assertEqual((self.decide_bar().isHidden(), len(self.google.sheets.rows(SHEET_OVERVIEW))), (True, 2))

    def test_saving_is_not_interrupted_and_later_stays_until_refresh(self):
        info = self.open_piece(self.window).widget(0)
        self.google.sheets.remove_row(SHEET_OVERVIEW, 2)
        self.google.sheets.type_row(SHEET_OVERVIEW, ["春江花月夜"])
        self.button(info, t("catalog.save")).click()
        self.idle()
        with mock.patch.object(DecideDialog, "exec", side_effect=AssertionError("asked while saving")):
            next(e for e in self.window.findChildren(QLineEdit) if e.text() == "春江花月夜").setText("春江")
            self.button(self.window.findChild(QTabWidget).widget(0), t("catalog.save")).click()
            self.idle()
        self.assertEqual(records(self.google, SHEET_PIECES)[0]["title"], "春江")
        self.refresh()
        self.assertFalse(self.decide_bar().isHidden())
        self.decide_bar().later_button.click()
        self.window._refresh_all()
        self.idle()
        self.assertTrue(self.decide_bar().isHidden())
        self.refresh()
        self.assertFalse(self.decide_bar().isHidden())

    def test_view_opens_the_spreadsheet(self):
        opened = []
        dialog = TakeInDialog(TakeInReport(), lambda: opened.append(True))
        next(b for b in dialog.findChildren(QPushButton) if b.text() == t("catalog.toolbar.open_spreadsheet")).click()
        self.assertEqual(opened, [True])


class TestOpeningAProject(RefreshWindowTestCase):
    """打開連著譜庫的專案：先收進，再更新快照；離線照常開啟"""

    def setUp(self):
        super().setUp()
        self.connect().set_header_locale("zh_TW")
        whole = self.window.project.add_group("整首", "總譜")
        self.window.project.link_group(whole, self.connect().read_place("e1", "", self.window.project.orchestra_type))
        self.save()
        # 第一次打開補上曲目總覽
        self.reopen()

    def tearDown(self):
        """收尾時未同步的提醒按「是」"""
        with mock.patch.object(QMessageBox, "question", return_value=QMessageBox.Yes):
            super().tearDown()

    def notice(self) -> TakeInBar:
        """主視窗頂端的提示列"""
        return self.window.findChild(TakeInBar)

    def test_the_project_gets_what_was_typed_in_the_spreadsheet(self):
        self.assertTrue(self.notice().isHidden())
        type_on_page(self.google, "時長", "8")
        self.reopen()
        self.assertEqual(self.window.project.groups[1].duration_seconds, 480)
        self.assertEqual(self.notice().message.text(), "已從譜庫目錄收進 1 處修改。")
        self.assertFalse(self.is_marked_unsaved())

    def test_a_headcount_and_a_new_voice_typed_in_the_spreadsheet(self):
        rows = self.google.sheets.rows(SHEET_PARTS_PAGE)
        number, row = next((n, row) for n, row in enumerate(rows, start=1) if len(row) > 4 and row[4] == "琵琶")
        self.google.sheets.set_cell(SHEET_PARTS_PAGE, f"F{number}", "6-8")
        self.reopen()
        self.assertEqual((self.group.headcounts[1], self.list_bar().isHidden()), (Headcount(6, 8), True))
        self.assertFalse(self.is_marked_unsaved())
        self.google.sheets.type_row(SHEET_PARTS_PAGE, [row[0], "", row[2], row[3], "中阮"])
        self.reopen()
        self.assertEqual((self.group.instruments, self.list_bar().isHidden()), (["二胡 I", "琵琶"], False))

    def test_without_a_network_the_project_opens_and_the_next_open_takes_it_in(self):
        type_on_page(self.google, "時長", "8")
        self.google.fail_next(CatalogErrorKind.OFFLINE)
        self.reopen()
        self.assertEqual((self.group.instruments, self.table().isEnabled()), (["二胡 I", "琵琶"], True))
        self.assertTrue(self.notice().isHidden())
        self.reopen()
        self.assertEqual(self.window.project.groups[1].duration_seconds, 480)

    def test_unsynced_changes_are_written_after_taking_in(self):
        self.window.project.set_headcount(self.group, 1, Headcount(3))
        self.google.fail_next(CatalogErrorKind.OFFLINE)
        self.save()
        type_on_page(self.google, "難度", "4")
        type_on_page(self.google, "時長", "8")
        with answering_prompts(QMessageBox.Yes), opening(self.path):
            self.trigger_menu(t("menu.file.open"))
        self.assertEqual(self.headcount_in_catalog("琵琶"), "3")
        self.assertEqual(records(self.google, SHEET_PIECES)[0]["difficulty_level"], "4")
        self.assertEqual(self.window.project.groups[1].duration_seconds, 480)
        self.assertEqual(self.notice().message.text(), "已從譜庫目錄收進 2 處修改。")

    def test_a_conflict_is_listed_and_the_chosen_value_reaches_the_project(self):
        self.google.sheets.append_by_another_computer(SHEET_DURATIONS, ["d1", "e1", "", "300"])
        type_on_page(self.google, "時長", "8")
        self.reopen()
        bar = self.window.findChild(DecideBar)
        self.assertEqual(bar.message.text(), "譜庫目錄有 1 處改動要由你決定。")
        self.assertEqual(self.window.project.groups[1].duration_seconds, 300)
        deciding(bar, "用譜庫目錄的「8」")
        self.assertEqual(self.window.project.groups[1].duration_seconds, 480)
        self.assertTrue(bar.isHidden())

    def test_the_bar_stays_when_the_language_changes(self):
        self.google.sheets.remove_row(SHEET_OVERVIEW, 2)
        self.reopen()
        self.addCleanup(set_locale, get_locale())
        self.trigger_menu(t("menu.view.language.en"))
        shown = [bar for bar in self.window.findChildren(DecideBar) if not bar.isHidden()]
        self.assertEqual(shown[-1].message.text(), t("decide.bar", count=1))
        self.assertIn("1 change(s)", shown[-1].message.text())

    def test_what_the_catalog_window_solved_leaves_the_bar_here_too(self):
        self.google.sheets.remove_row(SHEET_OVERVIEW, 2)
        self.reopen()
        bar = self.window.findChild(DecideBar)
        self.assertFalse(bar.isHidden())
        with mock.patch.object(self.window, "_catalog_ready", return_value=True):
            self.window._open_catalog()
        window = self.window._catalog_window
        self.addCleanup(window.close)
        wait_until(lambda: not window.findChild(DecideBar).isHidden())
        deciding(window.findChild(DecideBar), "放回")
        wait_until(bar.isHidden)

    def test_saving_does_not_ask(self):
        self.google.sheets.remove_row(SHEET_OVERVIEW, 2)
        self.window.project.set_headcount(self.group, 1, Headcount(3))
        self.save()
        self.assertTrue(self.window.findChild(DecideBar).isHidden())
        self.assertEqual(self.headcount_in_catalog("琵琶"), "3")

    def test_saving_tells_what_was_taken_in(self):
        type_on_page(self.google, "難度", "4")
        self.window.project.set_headcount(self.group, 1, Headcount(3))
        self.save()
        self.assertEqual(self.notice().message.text(), "已從譜庫目錄收進 1 處修改。")
        self.assertEqual(viewed(self.notice())[1], ["曲目總覽", "春江花月夜", "難度", "（空白）", "4"])
        self.assertTrue(self.window.findChild(CatalogErrorBar).isHidden())


if __name__ == "__main__":
    unittest.main()
