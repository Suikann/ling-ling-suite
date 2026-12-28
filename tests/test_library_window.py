# -*- coding: utf-8 -*-
"""
新的主視窗：譜庫那一頁與匯入（offscreen）

用滑鼠、鍵盤、選單與拖放操作，看畫面上的字；檔案是合成的 PDF，譜庫在臨時資料夾，關掉再開還在。
"""
import os
import sys
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'src'))

from PySide6.QtCore import QMimeData, QPointF, Qt, QUrl
from PySide6.QtGui import QDragEnterEvent, QDragLeaveEvent, QDragMoveEvent, QDropEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLineEdit, QWidget

from core.catalog_import import PieceImport, VoiceImport
from core.constants import LOCALE_EN, OrchestraType
from core.instrument_edits import InstrumentField
from core.locale import get_locale, t
from services.file_service import FileService
from tests.app_window_case import AppWindowTestCase
from tests.catalog_core_case import score_folder
from tests.failing_writes import SlowCopies
from tests.page_layout import layout_problems, out_of_keyboard_reach
from tests.synthetic_pdfs import encrypted_pdf, file_digest
from ui.app import look
from ui.app.window import Place


class LibraryTestCase(AppWindowTestCase):
    """放得進檔案的主視窗"""

    def folder(self, name: str, *files: str) -> str:
        """使用者的電腦上一個放著譜的資料夾（score_folder）"""
        return score_folder(self.outside, name, *files)

    def drag(self, window: QWidget, *paths: str) -> QMimeData:
        """把檔案或資料夾拖到視窗上面，還沒放下"""
        data = QMimeData()
        data.setUrls([QUrl.fromLocalFile(path) for path in paths])
        middle = window.rect().center()
        for kind in (QDragEnterEvent, QDragMoveEvent):
            event = kind(middle, Qt.CopyAction | Qt.MoveAction, data, Qt.LeftButton, Qt.NoModifier)
            QApplication.sendEvent(window, event)
        self.accepted = event.isAccepted()
        self.app.processEvents()
        return data

    def drop(self, window: QWidget, *paths: str):
        """把檔案或資料夾拖進視窗放下"""
        data = self.drag(window, *paths)
        event = QDropEvent(QPointF(window.rect().center()), Qt.CopyAction | Qt.MoveAction, data, Qt.LeftButton, Qt.NoModifier)
        QApplication.sendEvent(window, event)
        self.assertEqual(event.dropAction(), Qt.CopyAction, "搬移的話，有的檔案總管會刪掉原檔")

    def field(self, window: QWidget, name: str) -> QLineEdit:
        """叫這個名稱的欄位"""
        return next(each for each in window.findChildren(QLineEdit) if each.accessibleName() == name and each.isVisible())

    def rename_to(self, window: QWidget, words: str):
        """在打開的聲部名稱欄位打上名稱，按 Enter"""
        editor = self.field(window, "聲部名稱")
        self.type_words(editor, words)
        QTest.keyClick(editor, Qt.Key_Return)
        self.wait_for(lambda: any(words in row for row in self.rows_of(window, "譜")), f"改成「{words}」")

    def wait_for_import_page(self, window: QWidget):
        """等檔案讀好、匯入頁打開"""
        self.wait_for(lambda: "作曲" in self.words_on(window), "匯入頁")

    def accept(self, window: QWidget):
        """按「匯入譜庫」，等它放好"""
        self.click(window, "匯入譜庫")
        self.wait_for(lambda: "作曲" not in self.words_on(window), "匯入完")


class TestImport(LibraryTestCase):
    """匯入一首切好的譜"""

    FILES = ("00-望春風-總譜.pdf", "01-望春風-梆笛.pdf", "02-望春風-高笙.pdf", "03-望春風-揚琴.pdf", "04-望春風-二胡.pdf", "封面.jpg")

    def test_from_dragging_a_folder_in_to_opening_it_again(self):
        """拖進資料夾、改掉猜錯的、匯入、關掉再開"""
        folder = self.folder("0312", *self.FILES)
        before = {name: file_digest(os.path.join(folder, name)) for name in os.listdir(folder)}
        window = self.open_window()
        self.assertIn("譜庫還沒有曲目", self.words_on(window))
        self.click(window, "演出")
        self.drop(window, folder)
        self.wait_for_import_page(window)
        self.assertIn("略過 1 個不是 PDF 的檔", self.words_on(window))
        self.assertIn("4 份分譜　總譜", self.words_on(window))
        self.assertEqual(self.field(window, "曲名").text(), "望春風")
        self.assertEqual(self.rows_of(window, "譜"), [
            ["總", "總譜", "00-望春風-總譜.pdf　1 頁", "更改"], ["1", "梆笛", "01-望春風-梆笛.pdf　1 頁", "更改"],
            ["2", "高音笙", "02-望春風-高笙.pdf　1 頁", "更改"], ["3", "揚琴", "03-望春風-揚琴.pdf　1 頁", "更改"],
            ["4", "二胡", "04-望春風-二胡.pdf　1 頁", "更改"],
        ])
        self.click_words(window, "譜", "高音笙")
        self.rename_to(window, "中音笙")
        self.click_words(window, "譜", "揚琴", "更改")
        self.pick_from_menu("不要")
        self.assertIn("3 份分譜　總譜", self.words_on(window))
        self.type_words(self.field(window, "作曲"), "鄧雨賢")
        self.accept(window)
        self.assertIn("匯入了「望春風」", self.words_on(window))
        self.assertTrue(self.button(window, "譜庫").isChecked())
        shown = lambda window: (self.rows_of(window, "曲目"), self.rows_of(window, "樂器表"))
        expected = [["望春風", "鄧雨賢"]], [
            ["總", "總譜"], ["吹管　2"], ["1", "梆笛"], ["2", "中音笙"], ["拉弦　1"], ["3", "二胡"],
        ]
        self.assertEqual(shown(window), expected)
        self.assertIn("鄧雨賢　3 個聲部", self.words_on(window))
        window.close()
        self.assertEqual(shown(self.open_window()), expected)
        self.assertEqual({name: file_digest(os.path.join(folder, name)) for name in os.listdir(folder)}, before)

    def test_every_way_in_leads_to_the_same_page(self):
        folder = self.folder("望春風", *self.FILES)
        files = [os.path.join(folder, name) for name in self.FILES if name.endswith(".pdf")]
        def choose_files(window):
            """選單的「選檔案…」"""
            self.picker.files = files
            self.click(window, "匯入")
            self.pick_from_menu("選檔案…")
        def choose_folder(window):
            """選單的「選資料夾…」"""
            self.picker.chosen_folder = folder
            self.click(window, "匯入")
            self.pick_from_menu("選資料夾…")
        ways = {
            "拖進資料夾": lambda window: self.drop(window, folder), "拖進幾個 PDF": lambda window: self.drop(window, *files),
            "選檔案": choose_files, "選資料夾": choose_folder,
        }
        for name, way in ways.items():
            with self.subTest(way=name):
                window = self.open_window()
                way(window)
                self.wait_for_import_page(window)
                self.assertEqual(self.field(window, "曲名").text(), "望春風")
                self.assertEqual([row[1] for row in self.rows_of(window, "譜")], ["總譜", "梆笛", "高音笙", "揚琴", "二胡"])

    def test_everything_can_be_done_with_the_keyboard(self):
        folder = self.folder("0312", "望春風-總譜.pdf", "望春風-高笙.pdf", "望春風-二胡.pdf")
        window = self.open_window()
        self.activate(window)
        self.drop(window, folder)
        self.wait_for_import_page(window)
        self.assertTrue(self.field(window, "曲名").hasFocus())
        self.type_words(self.field(window, "曲名"), "（新編）")
        self.press(window, Qt.Key_Tab)
        self.type_words(self.field(window, "作曲"), "鄧雨賢")
        self.press(window, Qt.Key_Tab, Qt.Key_Tab, Qt.Key_Down, Qt.Key_F2)
        self.rename_to(window, "中音笙")
        self.press(window, Qt.Key_Down, Qt.Key_Return)
        actions = [action.text() for action in QApplication.activePopupWidget().actions()]
        self.assertEqual(actions, ["改聲部名稱", "總譜", "合併譜", "不要"])
        self.press(window, Qt.Key_Down, Qt.Key_Return)
        self.rename_to(window, "二胡 I")
        self.press(window, Qt.Key_Tab, Qt.Key_Tab, Qt.Key_Return)
        self.wait_for(lambda: "作曲" not in self.words_on(window), "匯入完")
        self.assertEqual(self.rows_of(window, "曲目"), [["望春風（新編）", "鄧雨賢"]])
        self.assertEqual(self.rows_of(window, "樂器表"), [["總", "總譜"], ["吹管　1"], ["1", "中音笙"], ["拉弦　1"], ["2", "二胡 I"]])
        self.assertTrue(self.drawn_list(window, "樂器表").hasFocus())

    def press(self, window: QWidget, *keys):
        """一個一個按鍵，送給焦點所在的元件或打開的選單"""
        for key in keys:
            QTest.keyClick(QApplication.activePopupWidget() or QApplication.focusWidget() or window, key)
            self.app.processEvents()

    def test_pressing_change_while_a_name_is_still_being_typed(self):
        """打到一半就去按別列的「更改」：打的收下、清單重寫，按的那一列還在原處，選單照開"""
        window = self.open_window()
        self.drop(window, self.folder("望春風", *self.FILES))
        self.wait_for_import_page(window)
        self.click_words(window, "譜", "高音笙")
        self.type_words(self.field(window, "聲部名稱"), "中音笙")
        files = self.drawn_list(window, "譜")
        change = next(text for text in files.texts_in(4) if text.words == "更改").box.center().toPoint()
        self.hold(files, change)
        self.pick_from_menu("不要")
        self.assertEqual([row[1] for row in self.rows_of(window, "譜")], ["總譜", "梆笛", "中音笙", "揚琴", "不要"])

    def test_the_score_can_be_another_file(self):
        folder = self.folder("望春風", "望春風-總譜.pdf", "望春風-總譜修正.pdf", "望春風-二胡.pdf")
        window = self.open_window()
        self.drop(window, folder)
        self.wait_for_import_page(window)
        self.click_words(window, "譜", "總譜修正", "更改")
        self.pick_from_menu("總譜")
        self.assertEqual(self.rows_of(window, "譜"), [
            ["總", "總譜", "望春風-總譜修正.pdf　1 頁", "更改"], ["1", "二胡", "望春風-二胡.pdf　1 頁", "更改"],
            ["–", "不要", "望春風-總譜.pdf　1 頁", "更改"],
        ])
        self.click_words(window, "譜", "不要", "更改")
        self.pick_from_menu("分譜")
        self.assertEqual(self.field(window, "聲部名稱").text(), "總譜")
        self.rename_to(window, "曲笛")
        self.assertIn("2 份分譜　總譜", self.words_on(window))
        self.accept(window)
        self.assertEqual(self.rows_of(window, "樂器表"), [["總", "總譜"], ["吹管　1"], ["1", "曲笛"], ["拉弦　1"], ["2", "二胡"]])

    def test_a_part_whose_voice_is_unknown_is_marked_and_can_be_imported(self):
        folder = self.folder("望春風", "望春風-01.pdf", "望春風-02.pdf", "望春風-二胡.pdf")
        window = self.open_window()
        self.drop(window, folder)
        self.wait_for_import_page(window)
        self.assertIn("3 份分譜　沒有總譜", self.words_on(window))
        self.assertIn("2 份看不出聲部", self.words_on(window))
        self.assertEqual(self.rows_of(window, "譜")[0], ["1", "01", "望春風-01.pdf　1 頁", "看不出聲部", "更改"])
        self.click_words(window, "譜", "01")
        self.rename_to(window, "梆笛")
        self.assertIn("1 份看不出聲部", self.words_on(window))
        self.accept(window)
        self.assertEqual(self.rows_of(window, "樂器表"), [
            ["總", "總譜", "缺"], ["吹管　1"], ["1", "梆笛"], ["未設定　1"], ["2", "02"], ["拉弦　1"], ["3", "二胡"],
        ])

    def test_a_piece_needs_a_title(self):
        window = self.open_window()
        self.drop(window, self.folder("望春風", "望春風-二胡.pdf"))
        self.wait_for_import_page(window)
        title = self.field(window, "曲名")
        title.selectAll()
        QTest.keyClick(title, Qt.Key_Delete)
        self.assertFalse(self.button(window, "匯入譜庫").isEnabled())

    def test_what_is_wrong_with_a_file_is_written_next_to_it(self):
        folder = self.folder("望春風", "1 二胡 I.pdf", "2 二胡1.pdf", "3 中胡.pdf")
        with open(os.path.join(folder, "3 中胡.pdf"), "wb") as f:
            f.write(b"not a pdf")
        encrypted_pdf(os.path.join(folder, "4 高胡.pdf"), 72)
        window = self.open_window()
        self.drop(window, folder)
        self.wait_for_import_page(window)
        self.assertEqual(self.rows_of(window, "譜"), [
            ["1", "二胡 I", "1 二胡 I.pdf　1 頁", "重複", "更改"], ["2", "二胡 I", "2 二胡1.pdf　1 頁", "重複", "更改"],
            ["3", "中胡", "3 中胡.pdf", "打不開", "更改"], ["4", "高胡", "4 高胡.pdf", "有密碼，打不開", "更改"],
        ])
        self.assertIn("2 份打不開", self.words_on(window))
        self.click_words(window, "譜", "高胡", "更改")
        self.pick_from_menu("不要")
        self.accept(window)
        self.assertEqual(self.rows_of(window, "樂器表")[2:], [["1", "二胡 I", "重名"], ["2", "二胡 I", "重名"], ["3", "中胡", "缺"]])

    def test_a_name_changed_in_settings_reaches_what_is_being_imported(self):
        """匯入頁開著時，樂器多了一個寫法、聲部名稱換了語言：馬上照新的寫，同一種樂器的標出重複；自己改過的留著"""
        window = self.open_window()
        self.drop(window, self.folder("望春風", "1 南胡.pdf", "2 二胡.pdf", "3 b.di.pdf"))
        self.wait_for_import_page(window)
        core = self.catalogs.core
        self.assertEqual([row[1] for row in self.rows_of(window, "譜")], ["南胡", "二胡", "梆笛"])
        core.set_instrument(core.view.book.instrument_of("二胡"), InstrumentField.ALIASES, "南胡")
        QTest.qWait(1)
        self.assertEqual([(row[1], "重複" in row) for row in self.rows_of(window, "譜")], [("二胡", True), ("二胡", True), ("梆笛", False)])
        core.set_voice_language(LOCALE_EN)
        QTest.qWait(1)
        self.assertEqual([row[1] for row in self.rows_of(window, "譜")], ["Erhu", "Erhu", "Bangdi"])

    def test_a_name_half_typed_while_the_instruments_change(self):
        """聲部名稱改到一半，別處換了聲部組、寫法或語言：接著打，按 Enter 才收下整個名稱；不改了就換上現在的寫法"""
        window = self.open_window()
        self.activate(window)
        self.drop(window, self.folder("望春風", "1 南胡.pdf", "2 二胡.pdf", "3 b.di.pdf"))
        self.wait_for_import_page(window)
        core = self.catalogs.core
        erhu = core.view.book.instrument_of("二胡")
        self.click_words(window, "譜", "梆笛")
        editor = self.field(window, "聲部名稱")
        self.type_words(editor, "中")
        core.set_instrument_section(erhu, OrchestraType.CHINESE, "低音")
        core.set_instrument(erhu, InstrumentField.ALIASES, "南胡")
        QTest.qWait(1)
        self.assertEqual((QApplication.focusWidget() is editor, editor.text()), (True, "中"))
        self.type_words(editor, "音笙")
        QTest.keyClick(editor, Qt.Key_Return)
        QTest.qWait(1)
        self.assertIsNone(QApplication.activePopupWidget())
        self.assertEqual([(row[1], "重複" in row) for row in self.rows_of(window, "譜")], [("二胡", True), ("二胡", True), ("中音笙", False)])
        self.press(window, Qt.Key_F2)
        editor = self.field(window, "聲部名稱")
        self.type_words(editor, "高")
        core.set_voice_language(LOCALE_EN)
        QTest.qWait(1)
        QTest.keyClick(editor, Qt.Key_Escape)
        QTest.qWait(1)
        self.assertEqual([row[1] for row in self.rows_of(window, "譜")], ["Erhu", "Erhu", "Alto Sheng"])

    def test_cancelling_leaves_the_catalog_as_it_was(self):
        window = self.open_window()
        self.drop(window, self.folder("望春風", "望春風-梆笛.pdf"))
        self.wait_for_import_page(window)
        self.assertEqual(self.rows_of(window, "曲目"), [["望春風", "還沒匯入"]])
        self.click(window, "取消")
        self.assertIn("譜庫還沒有曲目", self.words_on(window))
        self.assertEqual(self.rows_of(window, "曲目"), [])

    def test_folders_without_any_pdf_say_so(self):
        window = self.open_window()
        self.drop(window, self.folder("照片", "封面.jpg"))
        self.wait_for(lambda: "裡面沒有 PDF" in self.words_on(window), "說裡面沒有 PDF")
        self.assertNotIn("作曲", self.words_on(window))

    def test_closing_the_file_dialog_without_choosing_does_nothing(self):
        window = self.open_window()
        for words in ("選檔案…", "選資料夾…"):
            self.click(window, "匯入")
            self.pick_from_menu(words)
            self.assertTrue(self.button(window, "匯入").isEnabled())
        self.assertIn("譜庫還沒有曲目", self.words_on(window))

    def test_when_it_cannot_be_imported_the_page_stays_and_says_why(self):
        folder = self.folder("望春風", "望春風-梆笛.pdf", "望春風-二胡.pdf")
        window = self.open_window()
        self.drop(window, folder)
        self.wait_for_import_page(window)
        gone = os.path.join(folder, "望春風-二胡.pdf")
        os.rename(gone, gone + ".away")
        failed = lambda: [words for words in self.words_on(window) if words.startswith("沒有匯入：")]
        self.click(window, "匯入譜庫")
        self.wait_for(failed, "說沒有匯入")
        self.assertIn("二胡", failed()[0])
        self.assertEqual(self.rows_of(window, "曲目"), [["望春風", "還沒匯入"]])
        os.rename(gone + ".away", gone)
        self.accept(window)
        self.assertEqual(failed(), [])
        self.assertEqual(self.rows_of(window, "曲目"), [["望春風", "作曲家未填", "缺 1"]])

    def test_cancelling_after_a_failure_takes_the_reason_away(self):
        folder = self.folder("望春風", "望春風-梆笛.pdf")
        window = self.open_window()
        self.drop(window, folder)
        self.wait_for_import_page(window)
        os.remove(os.path.join(folder, "望春風-梆笛.pdf"))
        failed = lambda: [words for words in self.words_on(window) if words.startswith("沒有匯入：")]
        self.click(window, "匯入譜庫")
        self.wait_for(failed, "說沒有匯入")
        self.click(window, "取消")
        self.assertEqual(failed(), [])

    def test_files_dropped_on_the_import_page_join_the_same_piece(self):
        window = self.open_window()
        self.drop(window, self.folder("0312", "望春風-高笙.pdf", "望春風-二胡.pdf"))
        self.wait_for_import_page(window)
        self.type_words(self.field(window, "作曲"), "鄧雨賢")
        self.click_words(window, "譜", "高音笙")
        self.type_words(self.field(window, "聲部名稱"), "中音笙")  # 還沒按 Enter
        self.drop(window, self.folder("總譜", "望春風-總譜.pdf", "封面.jpg"))
        self.wait_for(lambda: "加進 1 份　略過 1 個不是 PDF 的檔" in self.words_on(window), "說加進 1 份")
        self.assertEqual(self.field(window, "作曲").text(), "鄧雨賢")
        self.assertEqual([row[1] for row in self.rows_of(window, "譜")], ["總譜", "中音笙", "二胡"])
        self.assertEqual(self.rows_of(window, "曲目"), [["望春風", "還沒匯入"]])
        self.picker.files = [os.path.join(self.outside, "總譜", "望春風-總譜.pdf")]
        self.click(window, "匯入")
        self.pick_from_menu("選檔案…")
        self.wait_for(lambda: "這些都已經在裡面了" in self.words_on(window), "說已經在裡面")

    def test_a_piece_half_way_through_importing_waits_in_the_list(self):
        self.open_core().import_piece(PieceImport("四季", "盧亮輝", "", (VoiceImport("梆笛", ""),)))
        window = self.open_window()
        self.drop(window, self.folder("望春風", "望春風-梆笛.pdf"))
        self.wait_for_import_page(window)
        self.type_words(self.field(window, "曲名"), "（新編）")
        self.click_words(window, "譜", "梆笛")
        self.rename_to(window, "曲笛")
        self.assertEqual(self.rows_of(window, "曲目"), [["望春風（新編）", "還沒匯入"], ["四季", "盧亮輝", "缺 2"]])
        self.click_words(window, "曲目", "四季")
        self.assertIn("盧亮輝　1 個聲部　缺 2", self.words_on(window))
        self.drop(window, self.folder("將軍令", "將軍令-梆笛.pdf"))
        self.wait_for_import_page(window)
        self.assertEqual(self.field(window, "曲名").text(), "將軍令")
        self.assertEqual([row[0] for row in self.rows_of(window, "曲目")], ["望春風（新編）", "將軍令", "四季"])
        self.click_words(window, "曲目", "望春風（新編）")
        self.assertEqual(self.field(window, "曲名").text(), "望春風（新編）")
        self.assertEqual([row[1] for row in self.rows_of(window, "譜")], ["曲笛"])
        self.accept(window)
        self.assertEqual([row[0] for row in self.rows_of(window, "曲目")], ["將軍令", "四季", "望春風（新編）"])


class TestClosing(LibraryTestCase):
    """匯入到一半關掉視窗"""

    def setUp(self):
        super().setUp()
        self.files = SlowCopies()
        self.addCleanup(self.files.release)

    def closing(self) -> QWidget:
        """匯入到一半，按了關閉"""
        window = self.open_window()
        self.drop(window, self.folder("望春風", "望春風-梆笛.pdf"))
        self.wait_for_import_page(window)
        self.click(window, "匯入譜庫")
        self.assertTrue(self.files.waiting.wait(30))
        window.close()
        self.assertTrue(window.isVisible())
        self.assertIn("「望春風」還沒匯入完", self.words_on(window))
        return window

    def test_it_can_finish_first_and_then_close(self):
        window = self.closing()
        self.click(window, "做完再關")
        self.assertIn("「望春風」匯入完就關閉", self.words_on(window))
        self.files.release()
        self.wait_for(lambda: not window.isVisible(), "視窗關閉")
        window = self.open_window()
        self.assertEqual(self.rows_of(window, "曲目"), [["望春風", "作曲家未填", "缺 1"]])
        self.assertEqual([words for words in self.words_on(window) if "還沒匯入完" in words], [])

    def test_when_it_finishes_before_an_answer_the_window_stays(self):
        window = self.closing()
        self.files.release()
        self.wait_for(lambda: "匯入了「望春風」" in self.words_on(window), "匯入完")
        self.assertTrue(window.isVisible())
        self.assertNotIn("「望春風」還沒匯入完", self.words_on(window))

    def test_closing_now_says_next_time_what_was_left_out(self):
        for way in ("現在關閉", "再按一次關閉"):
            with self.subTest(way=way):
                self.setUp()
                window = self.closing()
                window.close() if way == "再按一次關閉" else self.click(window, way)
                self.assertFalse(window.isVisible())
                self.files.end_process()
                self.files = FileService()
                window = self.open_window()
                self.assertIn("上次關閉時「望春風」還沒匯入完，沒有放進來", self.words_on(window))
                self.assertEqual(self.rows_of(window, "曲目"), [])


class TestDragging(LibraryTestCase):
    """拖進視窗"""

    def test_dragging_shows_where_to_let_go_and_never_moves_the_files(self):
        window = self.open_window()
        folder = self.folder("望春風", "望春風-梆笛.pdf")
        self.drag(window, folder)
        self.assertTrue(self.accepted)
        self.assertIn("匯入譜庫", self.words_on(window))
        self.app.sendEvent(window, QDragLeaveEvent())
        self.assertNotIn("匯入譜庫", self.words_on(window))
        data = QMimeData()
        data.setText("望春風")
        event = QDragEnterEvent(window.rect().center(), Qt.CopyAction, data, Qt.LeftButton, Qt.NoModifier)
        self.app.sendEvent(window, event)
        self.assertFalse(event.isAccepted())
        self.assertNotIn("匯入譜庫", self.words_on(window))

    def test_nothing_else_in_the_window_catches_dropped_files(self):
        """欄位自己會接住拖來的檔案，把路徑當文字貼上"""
        window = self.open_window()
        self.drop(window, self.folder("望春風", "望春風-梆笛.pdf"))
        self.wait_for_import_page(window)
        self.assertEqual([each for each in window.findChildren(QWidget) if each.acceptDrops()], [])


class TestCatalogPage(LibraryTestCase):
    """曲目清單與樂器表"""

    def setUp(self):
        super().setUp()
        folder = self.folder("望春風", "梆笛.pdf", "揚琴.pdf")
        wind, plucked = (os.path.join(folder, name) for name in ("梆笛.pdf", "揚琴.pdf"))
        core = self.open_core()
        core.import_piece(PieceImport("望春風", "鄧雨賢", wind, (
            VoiceImport("梆笛", wind), VoiceImport("低音笙", ""), VoiceImport("揚琴", plucked), VoiceImport("口白", plucked),
        )))
        core.import_piece(PieceImport("四季", "", "", (VoiceImport("揚琴", plucked),)))
        core.import_piece(PieceImport("月兒高", "古曲", wind, ()))

    def test_missing_scores_are_marked_and_counted(self):
        window = self.open_window()
        self.assertEqual(self.rows_of(window, "曲目"), [
            ["月兒高", "古曲"], ["四季", "作曲家未填", "缺 1"], ["望春風", "鄧雨賢", "缺 1"],
        ])
        self.click_words(window, "曲目", "望春風")
        self.assertIn("鄧雨賢　4 個聲部　缺 1", self.words_on(window))
        self.assertEqual(self.rows_of(window, "樂器表"), [
            ["總", "總譜"], ["吹管　2"], ["1", "梆笛"], ["2", "低音笙", "缺"], ["彈撥　1"], ["3", "揚琴"], ["未設定　1"], ["4", "口白"],
        ])
        self.click_words(window, "曲目", "四季")
        self.assertEqual(self.rows_of(window, "樂器表"), [["總", "總譜", "缺"], ["彈撥　1"], ["1", "揚琴"]])
        self.click_words(window, "曲目", "月兒高")
        self.assertEqual(self.rows_of(window, "樂器表"), [["總", "總譜"]])

    def test_the_voice_picked_is_named_above_the_score(self):
        window = self.open_window()
        self.activate(window)
        self.click_words(window, "曲目", "望春風")
        self.click_words(window, "樂器表", "揚琴")
        self.assertIn("揚琴", self.words_on(window))
        sheet = self.drawn_list(window, "樂器表")
        QTest.keyClick(sheet, Qt.Key_Down)
        self.assertIn("口白", self.words_on(window))
        self.assertEqual(
            [sheet.item(row).data(Qt.AccessibleTextRole) for row in range(sheet.count())],
            ["總譜", "吹管　2", "梆笛", "低音笙　缺", "彈撥　1", "揚琴", "未設定　1", "口白"],
        )
        self.assertNotIn("揚琴", self.words_on(window))
        self.click_words(window, "曲目", "四季")
        self.assertIn("總譜", self.words_on(window))

    def test_the_keyboard_opens_a_piece_with_enter(self):
        window = self.open_window()
        self.activate(window)
        pieces = self.drawn_list(window, "曲目")
        pieces.setFocus(Qt.TabFocusReason)
        QTest.keyClick(pieces, Qt.Key_Down)
        self.assertIn("古曲", self.words_on(window))
        QTest.keyClick(pieces, Qt.Key_Return)
        self.assertIn("作曲家未填　1 個聲部　缺 1", self.words_on(window))

    def test_the_keyboard_shows_where_it_is_in_a_list(self):
        window = self.open_window()
        self.activate(window)
        pieces, outline = self.drawn_list(window, "曲目"), look.colors().accent_text
        outlined = lambda: [
            row for row in range(pieces.count())
            if self.color_at(pieces, pieces.width() // 2, pieces.visualItemRect(pieces.item(row)).top() + 1) == outline
        ]
        self.click_words(window, "曲目", "四季")
        self.assertEqual(outlined(), [])
        for _step in range(20):
            QTest.keyClick(QApplication.focusWidget() or window, Qt.Key_Tab)
            if pieces.hasFocus():
                break
        self.assertEqual(outlined(), [1])
        QTest.keyClick(pieces, Qt.Key_Down)
        self.assertEqual(outlined(), [2])

    def color_at(self, drawn: QWidget, x: int, y: int) -> str:
        """清單上一點的顏色"""
        return drawn.viewport().grab().toImage().pixelColor(x, y).name()

    def test_the_language_changes_what_is_drawn_too(self):
        window = self.open_window()
        self.click(window, "設定")
        self.choose(window, "介面語言", "en")
        self.click(window, "Catalog")
        self.click_words(window, "Pieces", "望春風")
        self.assertEqual(self.rows_of(window, "Pieces")[1], ["四季", "No composer", "Missing 1"])
        self.assertEqual(self.rows_of(window, "Instrument list"), [
            ["S", "Score"], ["Winds　2".replace("　", "\u2003")], ["1", "梆笛"], ["2", "低音笙", "Missing"], ["Plucked Strings\u20031"],
            ["3", "揚琴"], ["Not set\u20031"], ["4", "口白"],
        ])


class TestTrouble(LibraryTestCase):
    """這台電腦上的譜庫打不開"""

    def write(self, content: str) -> str:
        """先放好一份 catalog.json"""
        os.makedirs(self.catalog)
        path = os.path.join(self.catalog, "catalog.json")
        with open(path, "w", encoding="utf-8") as f:
            f.write(content)
        return path

    def test_a_catalog_that_makes_no_sense_is_kept_aside_and_says_where(self):
        self.write("{")
        window = self.open_window()
        words = next(words for words in self.words_on(window) if words.startswith("譜庫讀不出來，原本的檔留在 "))
        self.assertTrue(os.path.exists(words.removeprefix("譜庫讀不出來，原本的檔留在 ")))
        self.assertTrue(self.button(window, "匯入").isEnabled())

    def test_a_catalog_from_a_newer_version_can_only_be_looked_at(self):
        path = self.write('{"format": 999}')
        window = self.open_window()
        self.assertIn("譜庫是更新版的泠靈存的，更新泠靈才能打開", self.words_on(window))
        self.click(window, "先不理")
        self.assertIn("譜庫是更新版的泠靈存的，更新泠靈才能打開", self.words_on(window))
        self.assertNotIn("譜庫還沒有曲目", self.words_on(window))
        self.assertFalse(self.button(window, "匯入").isEnabled())
        self.drag(window, self.folder("望春風", "望春風-梆笛.pdf"))
        self.assertFalse(self.accepted)
        with open(path, encoding="utf-8") as f:
            self.assertEqual(f.read(), '{"format": 999}')


class TestLayout(LibraryTestCase):
    """各種寬度下對齊、不截字、不重疊；鍵盤碰得到每一個能按的"""

    def each_page(self):
        """每種語言的譜庫頁與匯入頁：有缺譜的、名稱很長的、打不開的"""
        folder = self.folder(
            "神遊浯州醉金城", *(f"{number:02d}-神遊浯州醉金城-{name}.pdf" for number, name in enumerate(
                ("總譜", "梆笛", "竹笛Ⅰ兼口笛與簫、壎，第二樂章起換新笛", "二胡 I", "二胡1", "高胡"),
            )), "神遊浯州醉金城.pdf",
        )
        with open(os.path.join(folder, "05-神遊浯州醉金城-高胡.pdf"), "wb") as f:
            f.write(b"not a pdf")
        one = os.path.join(folder, "01-神遊浯州醉金城-梆笛.pdf")
        core = self.open_core()
        for title in ("望春風", "幻想曲《秦・兵馬俑》與另一首名稱很長很長的曲子"):
            core.import_piece(PieceImport(title, "鄧雨賢、另一位名字也很長的作曲家與編曲者", "", (
                VoiceImport("竹笛Ⅰ兼口笛與簫、壎，第二樂章起換新笛", ""), VoiceImport("揚琴", one),
            )))
        window = self.open_window()
        for language in ("zh_TW", "en"):
            window.go(Place.SETTINGS)
            self.choose(window, "介面語言" if get_locale() == "zh_TW" else "Language", language)
            window.go(Place.CATALOG)
            yield window, language, "譜庫"
            self.drop(window, folder)
            self.wait_for(lambda: t("import.field.composer") in self.words_on(window), "匯入頁")
            yield window, language, "匯入"
            window.go(Place.CATALOG)
            self.click_words(window, t("library.pieces"), "望春風")
            yield window, language, "還沒匯入的在清單上"
            self.click_words(window, t("library.pieces"), "神遊浯州醉金城")
            self.click(window, t("import.cancel"))

    def test_every_page_is_tidy_at_every_width(self):
        for window, language, page in self.each_page():
            with self.subTest(language=language, page=page):
                self.assertEqual(layout_problems(window.centralWidget()), [])

    def test_the_keyboard_reaches_everything_that_can_be_pressed(self):
        for window, language, page in self.each_page():
            with self.subTest(language=language, page=page):
                self.assertEqual(out_of_keyboard_reach(window), [])


if __name__ == "__main__":
    unittest.main()
