# -*- coding: utf-8 -*-
"""
從主視窗發譜：登入華夏、看差在哪、勾了發出去、斷線接著發，與在別頁時的提示

規則在 tests/test_publish_desk.py，這裡看的是畫面上的字、能不能按，與華夏上真的多了什麼。
"""
import os
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QLabel

from core.concerts import Pick
from core.locale import get_locale, t
from core.models import Headcount
from services.file_service import FileService
from services.publish_plan import huaxia_piece_id
from tests.app_window_case import AppWindowTestCase
from tests.page_layout import layout_problems, out_of_keyboard_reach
from tests.stocked_catalog import Stocked, StockedMovement, stock, stock_files
from ui.app.parts import Choice
from ui.app.rows import width_of
from ui.app.window import Place

LIBRARY = (
    Stocked("神遊浯州醉金城", "劉文祥", ("梆笛", "揚琴", "大鑼"), lacking=("大鑼",)),
    Stocked("春天", "顧冠仁", movements=(
        StockedMovement("1", "杜鵑花開", ("梆笛", "高胡")), StockedMovement("4", "水鄉綠野", ("高胡",)),
    ), form="組曲"),
    Stocked("望春風", "鄧雨賢", ("梆笛", "二胡 I", "二胡 II")),
)


class PublishWindowCase(AppWindowTestCase):
    """譜庫有三首、一場排好曲目的演出，停在演出那一頁；今天是 2026-12-11。背後的事由測試一步一步做"""

    IS_SIGNED_IN = True
    SIZES = {}

    def setUp(self):
        super().setUp()
        stock(self.catalog, *LIBRARY)
        stock_files(self.catalog, self.SIZES)
        self.event = self.officer.add_concert("臺北公演", "2027-07-17")
        self.officer.add_concert("高雄公演", "2027-07-24")
        self.huaxia = self.officer.huaxia
        if self.IS_SIGNED_IN:
            self.officer.sign_in()

    def open_page(self, name: str = "夏季公演 臺北場", width: int = 1400):
        """打開主視窗的演出那一頁"""
        window = self.open_window()
        window.resize(width, 880)
        core = self.catalogs.core
        if not core.view.concerts.entries:
            self.concert_id = core.add_concert(name, "2027-07-17", "中山堂")
            core.add_to_program(self.concert_id, [
                Pick(piece.id, each.id) for piece in core.view.pieces for each in piece.movements or [None] if each is not None
            ] + [Pick(piece.id) for piece in core.view.pieces if not piece.movements])
        window.go(Place.PERFORMANCES)
        self.app.processEvents()
        return window

    def open_publishing(self, window):
        """按「發譜」，等背後看好華夏"""
        self.click(window, t("distribute.send"))
        self.settle()

    def settle(self):
        """背後的事都做完，畫面也換好"""
        self.jobs.finish()
        QTest.qWait(1)
        self.app.processEvents()

    def step(self):
        """背後只做一件"""
        self.jobs.step()
        QTest.qWait(1)
        self.app.processEvents()

    def rows(self, window) -> list:
        """發譜頁清單的每一列寫什麼"""
        return self.rows_of(window, t("distribute.list"))

    def ticked(self, window) -> list:
        """勾著的是哪幾首"""
        drawn = self.drawn_list(window, t("distribute.list"))
        return [drawn.line(row).data.title for row in range(1, drawn.count()) if drawn.line(row).data.check]

    def program(self, window) -> list:
        """曲目單每一首右邊寫的發了沒有"""
        return [row[-1] for row in self.rows_of(window, "曲目單") if row[-1] in ("未發", "已發", "有更動")]

    def set_stage(self, title: str, voice: str, count: int):
        """改一首的一個聲部這場幾個人"""
        core = self.catalogs.core
        row = next(row for row in core.view.concerts.concert(self.concert_id).rows if row.full_title == title)
        part = next(each for each in core.view.concerts.stage(row.id).voices if each.name == voice)
        core.set_stage_headcount(row.id, part.part_id, Headcount(count))
        self.app.processEvents()


class TestSending(PublishWindowCase):
    """發出去"""

    def test_everything_new_is_ticked_and_goes_into_the_folder(self):
        window = self.open_page()
        self.open_publishing(window)
        self.assertEqual(self.rows(window)[1:], [
            ["春天 Ⅰ 杜鵑花開", "3 份"], ["春天 Ⅳ 水鄉綠野", "2 份"], ["神遊浯州醉金城", "3 份", "缺 大鑼"], ["望春風", "4 份"],
        ])
        self.assertIn("臺北公演　07/17", self.words_on(window))
        self.click(window, "發 4 首")
        self.step()
        self.step()
        self.assertTrue(self.button(window, "發 1／4"))
        self.assertEqual(self.rows(window)[1], ["春天 Ⅰ 杜鵑花開", "沒有變", "已發"])
        self.assertFalse(self.button(window, "發 4 首").isEnabled())
        self.settle()
        self.assertEqual(self.huaxia.folder("夏季公演 臺北場"), ["春天 Ⅰ 杜鵑花開", "春天 Ⅳ 水鄉綠野", "神遊浯州醉金城", "望春風"])
        self.assertEqual({row["event_id"] for row in self.huaxia.tables["event_pieces"]}, {self.event})
        self.assertIn("「夏季公演 臺北場」發好 4 首", self.words_on(window))
        self.assertEqual(self.program(window), ["已發"] * 4)
        self.assertTrue(self.button(window, "開這首的譜").isVisible())  # 發完回到曲目單
        self.assertEqual(self.app.focusWidget().accessibleName(), "曲目單")

    def test_only_what_changed_is_ticked_and_the_voices_are_named(self):
        window = self.open_page()
        self.open_publishing(window)
        self.click(window, "發 4 首")
        self.settle()
        self.set_stage("望春風", "二胡 I", 8)
        self.set_stage("望春風", "梆笛", 0)
        self.assertEqual(self.program(window), ["已發", "已發", "已發", "有更動"])
        self.open_publishing(window)
        self.assertEqual(self.rows(window)[3:], [["神遊浯州醉金城", "沒有變", "缺 大鑼"], ["望春風", "改人數：二胡 I　不用了：梆笛"]])
        self.assertEqual(self.ticked(window), ["望春風"])
        self.click_words(window, t("distribute.list"), "望春風")
        self.assertEqual((self.ticked(window), window._concerts._publish.send.isEnabled()), ([], False))
        self.click_words(window, t("distribute.list"), "全部")
        self.assertEqual(len(self.ticked(window)), 4)
        self.assertTrue(self.button(window, "發 4 首").isEnabled())

    def test_a_concert_without_a_name_cannot_be_sent(self):
        window = self.open_page(name="")
        self.click(window, "發譜")
        self.assertIn("先填演出名稱，華夏上的資料夾用這個名字", self.words_on(window))
        self.assertEqual(self.app.focusWidget().accessibleName(), "演出名稱")
        self.assertEqual(self.huaxia.tables["piece_folders"], [])

    def test_a_movement_deleted_from_the_library_is_listed_and_cannot_be_ticked(self):
        """發譜頁開著時刪掉也一樣；不會拿別的樂章去發"""
        window = self.open_page()
        self.open_publishing(window)
        core = self.catalogs.core
        first = core.view.concerts.concert(self.concert_id).rows[0]
        core.remove_movement(first.movement_id)
        self.app.processEvents()
        title = core.view.concerts.concert(self.concert_id).rows[0].full_title
        self.assertEqual(self.rows(window)[1], [title, "樂章已經從譜庫刪掉"])
        self.click_words(window, t("distribute.list"), title)
        self.assertEqual(self.ticked(window), ["春天 Ⅳ 水鄉綠野", "神遊浯州醉金城", "望春風"])
        self.click(window, "發 3 首")
        self.settle()
        self.assertEqual(self.huaxia.folder("夏季公演 臺北場"), ["春天 Ⅳ 水鄉綠野", "神遊浯州醉金城", "望春風"])
        window._concerts.open_performance(first.id)
        self.assertIn("這個樂章已經從譜庫刪掉了", self.words_on(window))

    def test_not_hanging_on_a_concert_says_attendance_is_not_counted(self):
        window = self.open_page()
        self.open_publishing(window)
        self.choose(window, "掛在公演行程", "")
        self.assertIn("出席率會算不到", self.words_on(window))
        self.click(window, "發 4 首")
        self.settle()
        self.assertEqual(self.huaxia.tables["event_pieces"], [])

    def test_a_new_name_can_be_sent_alone(self):
        window = self.open_page()
        self.open_publishing(window)
        self.click(window, "發 4 首")
        self.settle()
        self.catalogs.core.set_concert(self.concert_id, name="夏季公演 新北場")
        self.open_publishing(window)
        self.click(window, "更新華夏")
        self.settle()
        self.assertEqual(len(self.huaxia.folder("夏季公演 新北場")), 4)
        self.assertIn("華夏更新好了", self.words_on(window))

    def test_a_headcount_changed_on_huaxia_is_listed_to_choose(self):
        window = self.open_page()
        self.set_stage("望春風", "二胡 I", 6)
        self.open_publishing(window)
        self.click(window, "發 4 首")
        self.settle()
        part = next(row for row in self.huaxia.tables["piece_parts"] if row["name"] == "二胡 I")
        part.update(needed="9", needed_min=9)
        self.open_publishing(window)
        self.assertEqual(self.rows(window)[-1], ["二胡 I 改成 6 人", "華夏上是 9 人"])
        self.assertEqual(self.ticked(window), [])
        self.click_words(window, t("distribute.list"), "二胡 I 改成 6 人")
        self.click(window, "發 1 首")
        self.settle()
        self.assertEqual(part["needed"] if part in self.huaxia.tables["piece_parts"] else next(
            row["needed"] for row in self.huaxia.tables["piece_parts"] if row["name"] == "二胡 I"
        ), "6")

    def test_the_same_piece_twice_is_chosen_for_each(self):
        """同一首排了兩次，兩邊的人數都被人改過：按其中一列，不會連另一列一起選"""
        window = self.open_page()
        core = self.catalogs.core
        piece = next(piece for piece in core.view.pieces if piece.title == "望春風")
        core.set_headcount(next(each for each in core.view.piece(piece.id).voices if each.name == "二胡 I").part_id, Headcount(6))
        core.add_to_program(self.concert_id, [Pick(piece.id)])
        self.app.processEvents()
        self.open_publishing(window)
        self.click(window, "發 5 首")
        self.settle()
        for row in self.huaxia.tables["piece_parts"]:
            if row["name"] == "二胡 I":
                row.update(needed="9", needed_min=9)
        self.open_publishing(window)
        self.assertEqual([row for row in self.rows(window) if row[0] == "二胡 I 改成 6 人"], [["二胡 I 改成 6 人", "華夏上是 9 人"]] * 2)
        self.click_words(window, t("distribute.list"), "二胡 I 改成 6 人")
        drawn = self.drawn_list(window, t("distribute.list"))
        lines = [drawn.line(row).data for row in range(1, drawn.count())]
        self.assertEqual([line.check for line in lines if line.key.part_id], [True, False])
        self.click_words(window, t("distribute.list"), "全部")
        self.click(window, "發 5 首")
        self.settle()
        self.assertEqual([row["needed"] for row in self.huaxia.tables["piece_parts"] if row["name"] == "二胡 I"], ["6", "9"])

    def test_a_headcount_changed_on_huaxia_after_looking_is_kept_and_said(self):
        window = self.open_page()
        self.set_stage("望春風", "二胡 I", 6)
        self.open_publishing(window)
        self.click(window, "發 4 首")
        self.settle()
        self.set_stage("望春風", "二胡 I", 7)
        self.open_publishing(window)
        for row in self.huaxia.tables["piece_parts"]:
            if row["name"] == "二胡 I":
                row.update(needed="9", needed_min=9)
        self.click(window, "發 1 首")
        self.settle()
        said = "有人在華夏改過人數，「夏季公演 臺北場」先照華夏的：《望春風》二胡 I 9 人"
        self.assertIn(said, self.words_on(window))
        self.click(window, "去看")
        self.settle()
        self.assertNotIn(said, self.words_on(window))
        self.assertEqual(self.rows(window)[-1], ["二胡 I 改成 7 人", "華夏上是 9 人"])
        self.click_words(window, t("distribute.list"), "二胡 I 改成 7 人")
        self.click(window, "發 1 首")
        self.settle()
        self.assertEqual([row["needed"] for row in self.huaxia.tables["piece_parts"] if row["name"] == "二胡 I"], ["7"])

    def test_what_is_archived_on_huaxia_is_said_and_cannot_be_sent(self):
        window = self.open_page()
        self.open_publishing(window)
        self.click(window, "發 4 首")
        self.settle()
        piece = next(row["id"] for row in self.huaxia.tables["pieces"] if row["title"] == "望春風")
        self.huaxia.archive("pieces", piece)
        self.set_stage("望春風", "二胡 I", 6)
        self.open_publishing(window)
        row = next(row for row in self.rows(window) if row[0] == "望春風")
        self.assertIn("在華夏上封存了，團員看不到", row)
        self.assertEqual(self.ticked(window), [])
        folder = self.huaxia.tables["piece_folders"][0]["id"]
        self.huaxia.archive("pieces", piece, False)
        self.huaxia.archive("piece_folders", folder)
        self.click(window, "取消")
        self.open_publishing(window)
        said = "這場的資料夾在華夏上封存了，團員看不到；要發的話先到華夏取消封存"
        self.assertIn(said, self.words_on(window))
        self.assertFalse(self.button(window, "發 1 首").isEnabled())
        self.huaxia.archive("piece_folders", folder, False)
        self.click(window, "再試一次")
        self.settle()
        self.assertNotIn(said, self.words_on(window))
        self.click(window, "發 1 首")
        self.settle()
        self.assertEqual(self.program(window), ["已發"] * 4)

    def test_what_others_changed_on_huaxia_is_written_on_the_row(self):
        window = self.open_page()
        self.open_publishing(window)
        self.click(window, "發 4 首")
        self.settle()
        self.huaxia.remove_part(next(row["id"] for row in self.huaxia.tables["piece_parts"] if row["name"] == "二胡 I"))
        next(row for row in self.huaxia.tables["pieces"] if row["title"] == "望春風").update(title="望春風（合唱）")
        self.open_publishing(window)
        words = " ".join(next(row for row in self.rows(window) if row[0] == "望春風"))
        self.assertIn("華夏上不見了：二胡 I", words)
        self.assertIn("有人在華夏改過曲名，沒動", words)
        self.assertEqual(self.ticked(window), [])  # 可能是刻意拿掉的，要補由人勾
        self.click_words(window, t("distribute.list"), "望春風")
        self.click(window, "發 1 首")
        self.settle()
        self.assertIn("二胡 I", [row["name"] for row in self.huaxia.tables["piece_parts"]])

    def test_what_is_gone_from_huaxia_shows_in_a_narrow_window_too(self):
        """旁邊還有別的警示、英文又長時，勾著的原因要看得到"""
        window = self.open_page(width=900)
        window.go(Place.SETTINGS)
        self.choose(window, "介面語言", "en")
        window.go(Place.PERFORMANCES)
        self.open_publishing(window)
        self.click(window, "Send 4")
        self.settle()
        self.huaxia.remove_part(next(row["id"] for row in self.huaxia.tables["piece_parts"] if row["name"] == "二胡 I"))
        next(row for row in self.huaxia.tables["pieces"] if row["title"] == "望春風").update(title="望春風（合唱）", composer="李臨秋")
        self.set_stage("望春風", "二胡 II", 3)
        self.open_publishing(window)
        drawn = self.drawn_list(window, t("distribute.list"))
        row = next(row for row in range(drawn.count()) if drawn.line(row).data.title == "望春風")
        said = next(text for text in drawn.texts_in(row) if text.words.startswith("Not on HuaXia: 二胡 I"))
        self.assertGreaterEqual(said.box.width(), width_of("Not on HuaXia: 二胡 I", drawn.font(), said.size))
        self.assertIn("Not on HuaXia: 二胡 I", drawn.line(row).data.spoken())

    def test_how_many_are_assigned_is_shown_once_signed_in(self):
        window = self.open_page()
        self.open_publishing(window)
        self.click(window, "發 4 首")
        self.settle()
        self.set_stage("望春風", "二胡 I", 6)
        part = next(row for row in self.huaxia.tables["piece_parts"] if row["name"] == "二胡 I")
        self.huaxia.assign(part["id"], user_id="u1")
        window.close()
        window = self.open_page()
        self.settle()
        self.click_words(window, "曲目單", "《望春風》")
        self.assertIn("已排 1／6 人", self.words_on(window))

    def test_what_changed_between_press_and_release_is_not_sent(self):
        window = self.open_page()
        self.open_publishing(window)
        self.hold_button(self.button(window, "發 4 首"), lambda: self.set_stage("望春風", "二胡 I", 0))
        self.assertIsNone(self.catalogs.publishing.run)
        self.assertIn("剛剛有變，看過再發", self.words_on(window))


class TestTooLarge(PublishWindowCase):
    """超過單檔上限"""

    SIZES = {"揚琴": 20_000_001}

    def test_it_is_stopped_and_leads_to_the_score(self):
        window = self.open_page()
        self.open_publishing(window)
        self.assertEqual(self.rows(window)[3], ["神遊浯州醉金城", "太大：揚琴", "去壓縮"])
        self.assertEqual(len(self.ticked(window)), 3)
        self.click_words(window, t("distribute.list"), "神遊浯州醉金城", "去壓縮")
        self.assertIn("揚琴", self.words_on(window))
        self.assertTrue(self.drawn_list(window, t("library.pieces")).isVisible())


class TestInterrupted(PublishWindowCase):
    """發到一半"""

    def cut(self, window):
        """發到第三首斷線"""
        self.open_publishing(window)
        self.huaxia.drop_requests("POST", "/rest/v1/rpc/lingling_publish", skip=2)
        self.click(window, "發 4 首")

    def send_two(self, window):
        """按了發 4 首，發好前兩首"""
        self.open_publishing(window)
        self.click(window, "發 4 首")
        for _step in range(3):
            self.step()
        self.assertEqual(len(self.huaxia.tables["pieces"]), 2)

    def third(self) -> str:
        """第三首在華夏上的曲目編號"""
        return huaxia_piece_id(self.catalogs.core.view.concerts.concert(self.concert_id).ids[2])

    def test_the_page_shows_what_is_left_and_goes_on_with_it(self):
        window = self.open_page()
        self.cut(window)
        self.settle()
        self.assertEqual([row[-1] for row in self.rows(window)[1:]], ["已發", "已發", "未發", "未發"])
        self.assertEqual(self.ticked(window), ["神遊浯州醉金城", "望春風"])
        self.assertIn("連不上華夏", self.words_on(window))
        self.assertNotIn("接著發", [words for words in self.words_on(window)])
        self.assertTrue(self.button(window, "關閉").isVisible())
        self.click(window, "接著發 2 首")
        self.settle()
        self.assertEqual(len(self.huaxia.folder("夏季公演 臺北場")), 4)
        self.assertEqual(self.program(window), ["已發"] * 4)

    def test_elsewhere_it_is_said_on_top_and_one_press_goes_on(self):
        window = self.open_page()
        self.cut(window)
        window.go(Place.CATALOG)
        self.settle()
        self.assertIn("「夏季公演 臺北場」發到一半斷線，還有 2 首未發", self.words_on(window))
        window.close()
        window = self.open_page()  # 關掉再開還在
        window.go(Place.CATALOG)
        self.app.processEvents()
        self.assertIn("「夏季公演 臺北場」發到一半斷線，還有 2 首未發", self.words_on(window))
        self.click(window, "接著發")
        self.settle()
        self.assertNotIn("「夏季公演 臺北場」發到一半斷線，還有 2 首未發", self.words_on(window))
        self.assertIn("「夏季公演 臺北場」發好 2 首", self.words_on(window))
        self.assertEqual(self.huaxia.repeated_uploads, [])

    def test_leaving_it_be_does_not_ask_again(self):
        window = self.open_page()
        self.cut(window)
        window.go(Place.CATALOG)
        self.settle()
        self.click(window, t("window.notice.dismiss"))
        window.close()
        window = self.open_page()
        window.go(Place.CATALOG)
        self.app.processEvents()
        self.assertFalse(any("未發" in words for words in self.words_on(window)))

    def test_a_sign_in_that_ended_is_signed_in_again_and_goes_on(self):
        self.huaxia.expires_in = 0  # 每個請求都要續期，在別處登出馬上看得出來
        window = self.open_page()
        self.send_two(window)
        self.huaxia.sign_out_everywhere(self.officer.name)
        window.go(Place.CATALOG)
        self.settle()
        self.assertIn("華夏的登入過期了，「夏季公演 臺北場」還有 2 首未發", self.words_on(window))
        self.click(window, "登入並接著發")
        self.wait_for(lambda: not window._huaxia.waiting, "登入")
        self.settle()
        self.assertEqual(len(self.huaxia.folder("夏季公演 臺北場")), 4)
        self.assertIn("「夏季公演 臺北場」發好 2 首", self.words_on(window))

    def test_giving_up_the_sign_in_does_not_go_on_by_itself_later(self):
        """要別人看得到的一定是按了才發：沒登入成的，之後從設定登入時不會自己接著發"""
        self.huaxia.expires_in = 0  # 每個請求都要續期，在別處登出馬上看得出來
        window = self.open_page()
        self.send_two(window)
        self.huaxia.sign_out_everywhere(self.officer.name)
        window.go(Place.CATALOG)
        self.settle()
        self.officer.browser.stay_silent()
        self.click(window, "登入並接著發")
        self.app.processEvents()
        self.assertIn("在瀏覽器登入華夏", self.words_on(window))
        self.click(window, "取消")
        self.wait_for(lambda: not window._huaxia.waiting, "取消")
        self.officer.browser.approve()
        window.go(Place.SETTINGS)
        self.click(window, "以 Discord 登入")
        self.wait_for(lambda: self.catalogs.huaxia.is_known, "登入")
        self.settle()
        self.assertIsNone(self.catalogs.publishing.run)
        self.assertEqual(len(self.huaxia.tables["pieces"]), 2)

    def test_someone_no_longer_an_officer_is_shown_why(self):
        window = self.open_page()
        self.send_two(window)
        self.huaxia.remove_roles(self.officer.name)
        self.huaxia.fail_switch(self.third(), 403, "42501")
        window.go(Place.CATALOG)
        self.settle()
        self.assertIn("現在發不了譜，「夏季公演 臺北場」還有 2 首未發", self.words_on(window))
        self.click(window, "去看")
        self.settle()
        self.assertIn("「officer_amy」不是華夏的幹部，請管理員給幹部角色", self.words_on(window))
        self.assertEqual([row[-1] for row in self.rows(window)[1:]], ["已發", "已發", "未發", "未發"])

    def test_a_piece_huaxia_refuses_says_why_and_the_others_go_out(self):
        window = self.open_page()
        self.open_publishing(window)
        self.huaxia.fail_switch(self.third(), 400, "22023")
        self.click(window, "發 4 首")
        self.settle()
        self.assertIn("「夏季公演 臺北場」發好 3 首", self.words_on(window))
        self.assertEqual(self.ticked(window), ["神遊浯州醉金城"])
        self.assertTrue(any("沒發成" in words for words in self.rows(window)[3]))
        window.go(Place.CATALOG)
        self.app.processEvents()
        self.assertIn("「夏季公演 臺北場」有 1 首沒發成", self.words_on(window))
        self.huaxia.allow_switch(self.third())
        self.click(window, "去看")
        self.settle()
        self.click(window, "接著發 1 首")
        self.settle()
        self.assertEqual(len(self.huaxia.folder("夏季公演 臺北場")), 4)

    def test_a_folder_that_cannot_be_written_is_said_and_tried_again(self):
        window = self.open_page()
        self.open_publishing(window)
        self.huaxia.drop_requests("POST", "/rest/v1/piece_folder_items")
        self.click(window, "發 4 首")
        self.settle()
        self.assertEqual(self.program(window), ["已發"] * 4)
        self.assertIn("「夏季公演 臺北場」發好了，華夏上的資料夾還沒跟上", self.words_on(window))
        self.click(window, "再試一次")
        self.settle()
        self.assertEqual(len(self.huaxia.folder("夏季公演 臺北場")), 4)
        self.assertFalse(any("還沒跟上" in words for words in self.words_on(window)))

    def test_closing_before_the_folder_is_made_is_said_the_next_time(self):
        window = self.open_page()
        self.open_publishing(window)
        self.click(window, "發 4 首")
        for _step in range(5):  # 準備、四首
            self.step()
        window.close()
        window = self.open_page()
        self.assertEqual(self.program(window), ["已發"] * 4)
        said = "「夏季公演 臺北場」發好了，華夏上的資料夾還沒跟上"
        self.assertIn(said, self.words_on(window))
        self.click(window, "再試一次")
        self.settle()
        self.assertEqual(len(self.huaxia.folder("夏季公演 臺北場")), 4)
        self.assertNotIn(said, self.words_on(window))

    def test_nothing_is_sent_when_this_computer_is_full(self):
        window = self.open_page()
        self.open_publishing(window)
        with patch.object(FileService, "write_text_atomic", side_effect=OSError(28, "No space left on device")):
            self.click(window, "發 4 首")
            self.app.processEvents()
        self.assertTrue(any(words.startswith("沒有存到這台電腦") for words in self.words_on(window)))
        self.assertIsNone(self.catalogs.publishing.run)
        self.click(window, "發 4 首")
        self.settle()
        self.assertEqual(self.program(window), ["已發"] * 4)

    def test_another_concert_waits_and_says_what_is_going_out(self):
        window = self.open_page()
        self.cut(window)
        self.settle()
        core = self.catalogs.core
        other = core.add_concert("夏季公演 高雄場", "2027-07-24", "衛武營")
        core.add_to_program(other, [Pick(piece.id) for piece in core.view.pieces if piece.title == "望春風"])
        window._concerts.open_concert(other)
        self.open_publishing(window)
        self.click(window, "發 1 首")
        self.click(window, "接著發")  # 臺北場那一條的
        self.assertIn("正在發「夏季公演 高雄場」，發完再發別場", self.words_on(window))
        window._concerts.open_concert(self.concert_id)
        self.click(window, "發譜")
        self.assertIn("正在發「夏季公演 高雄場」", self.words_on(window))
        self.assertFalse(self.button(window, "接著發 2 首").isEnabled())
        self.settle()
        self.assertTrue(self.button(window, "接著發 2 首").isEnabled())
        self.assertEqual(self.huaxia.folder("夏季公演 高雄場"), ["望春風"])

    def test_the_buttons_on_top_stay_put_while_pieces_go_out(self):
        """按下與放開之間又發好一首：上方的按鈕沒有換過，照樣按得到"""
        window = self.open_page()
        self.cut(window)
        self.settle()
        core = self.catalogs.core
        other = core.add_concert("夏季公演 高雄場", "2027-07-24", "衛武營")
        core.add_to_program(other, [Pick(piece.id) for piece in core.view.pieces if not piece.movements])
        window._concerts.open_concert(other)
        self.open_publishing(window)
        self.click(window, "發 2 首")
        self.hold_button(self.button(window, "接著發"), self.step)
        self.assertIn("正在發「夏季公演 高雄場」，發完再發別場", self.words_on(window))
        self.assertFalse(window.close())
        self.hold_button(self.button(window, "發完再關"), self.step)
        self.assertIn("發完就關，還有 1 首", self.words_on(window))
        self.settle()
        self.assertFalse(window.isVisible())

    def test_closing_can_be_asked_again_after_staying(self):
        window = self.open_page()
        self.open_publishing(window)
        self.click(window, "發 4 首")
        for _time in range(2):
            self.assertFalse(window.close())
            self.assertIn("還在發譜，還有 4 首；現在關閉的話，下次打開接著發", self.words_on(window))
            self.click(window, "先不理")

    def test_closing_while_sending_asks_and_can_wait_until_it_is_done(self):
        window = self.open_page()
        self.open_publishing(window)
        self.click(window, "發 4 首")
        self.step()
        self.step()
        self.assertFalse(window.close())
        self.assertIn("還在發譜，還有 3 首；現在關閉的話，下次打開接著發", self.words_on(window))
        self.click(window, "發完再關")
        self.settle()
        self.assertFalse(window.isVisible())
        self.assertEqual(len(self.huaxia.folder("夏季公演 臺北場")), 4)


class TestSigningIn(PublishWindowCase):
    """登入華夏"""

    IS_SIGNED_IN = False

    def test_signing_in_from_the_page_goes_on_there(self):
        window = self.open_page()
        self.open_publishing(window)
        self.assertIn("還沒登入華夏", self.words_on(window))
        self.assertIn("平常用 Email 登入華夏的，先到「我的設定」連結 Discord，不然會多一個帳號", self.words_on(window))
        self.click(window, "以 Discord 登入")
        self.wait_for(lambda: not window._huaxia.waiting, "登入")
        self.settle()
        self.assertIn("臺北公演　07/17", self.words_on(window))
        self.assertTrue(self.button(window, "發 4 首").isEnabled())

    def test_someone_who_is_not_an_officer_is_told_why(self):
        self.huaxia.remove_roles(self.officer.name)
        window = self.open_page()
        self.open_publishing(window)
        self.click(window, "以 Discord 登入")
        self.wait_for(lambda: not window._huaxia.waiting, "登入")
        self.assertIn("「officer_amy」不是華夏的幹部，請管理員給幹部角色", self.words_on(window))
        self.assertFalse(self.button(window, "發 4 首").isEnabled())

    def test_a_discord_that_was_never_linked_is_told_what_to_do(self):
        self.huaxia.sign_in_as("someone_new")
        window = self.open_page()
        self.open_publishing(window)
        self.click(window, "以 Discord 登入")
        self.wait_for(lambda: not window._huaxia.waiting, "登入")
        self.assertTrue(any("連結 Discord" in words and "someone_new" in words for words in self.words_on(window)))

    def test_letting_go_of_a_button_that_became_another_does_nothing(self):
        """按著「取消」時登入剛好有了結果：放開不會變成再登入一次，也不會變成登出"""
        window = self.open_page()
        self.open_publishing(window)
        self.officer.browser.stay_silent()
        self.click(window, "以 Discord 登入")
        self.wait_for(lambda: self.officer.browser.opened, "打開瀏覽器")  # 在背後打開，還沒開就取消的不會開

        def finish():
            """不等了"""
            window._huaxia.cancel()
            self.wait_for(lambda: not window._huaxia.waiting, "取消")
        self.hold_button(window._concerts._publish.act, finish)
        self.assertFalse(window._huaxia.waiting)
        self.assertEqual(len(self.officer.browser.opened), 1)
        window.go(Place.SETTINGS)
        self.officer.browser.approve()
        self.click(window, "以 Discord 登入")
        self.hold_button(window._account._enter_there, lambda: self.wait_for(lambda: not window._huaxia.waiting, "登入"))
        self.assertTrue(self.catalogs.huaxia.is_known)

    def test_it_can_be_done_and_undone_in_settings(self):
        window = self.open_page()
        window.go(Place.SETTINGS)
        self.click(window, "以 Discord 登入")
        self.wait_for(lambda: not window._huaxia.waiting, "登入")
        self.assertIn("已登入：officer_amy", self.words_on(window))
        window.close()
        window = self.open_page()  # 關掉再開還登入著
        window.go(Place.SETTINGS)
        self.assertIn("已登入：officer_amy", self.words_on(window))
        self.click(window, "登出")
        self.wait_for(lambda: not self.catalogs.huaxia.is_known, "登出")
        self.app.processEvents()
        self.assertIn("還沒登入", self.words_on(window))

    def test_why_it_did_not_sign_in_stands_out_in_settings_too(self):
        self.huaxia.remove_roles(self.officer.name)
        window = self.open_page()
        window.go(Place.SETTINGS)

        def line(words: str) -> QLabel:
            """設定裡寫著這句的那一行"""
            return next(each for each in window.findChildren(QLabel) if each.isVisible() and words in each.text())
        self.assertEqual(line("平常用 Email 登入華夏的").property("role"), "muted")
        self.click(window, "以 Discord 登入")
        self.wait_for(lambda: not window._huaxia.waiting, "登入")
        self.app.processEvents()
        self.assertEqual(line("不是華夏的幹部").property("role"), "warn")

    def test_a_different_version_of_the_publish_function_says_so(self):
        self.huaxia.install_publish_function(2)
        self.officer.sign_in()
        window = self.open_page()
        self.open_publishing(window)
        self.assertTrue(any("第 2 版" in words for words in self.words_on(window)))
        self.assertFalse(self.button(window, "發 4 首").isEnabled())


class TestLayout(PublishWindowCase):
    """各種寬度下對齊、不截字、不重疊；鍵盤碰得到每一個能按的"""

    SIZES = {"揚琴": 20_000_001}

    def each_page(self):
        """每種語言：還沒登入、看差在哪、發到一半、停下來了，別人在華夏上改過、封存了"""
        for language in ("zh_TW", "en"):
            self.doCleanups()
            self.setUp()
            window = self.open_page()
            window.go(Place.SETTINGS)
            self.choose(window, "介面語言" if get_locale() == "zh_TW" else "Language", language)
            yield window, language, "設定"
            window.go(Place.PERFORMANCES)
            self.app.processEvents()
            self.officer.keyring.passwords.clear()
            self.open_publishing(window)
            yield window, language, "還沒登入"
            self.huaxia.sign_in_as("someone_new")
            self.sign_in_there(window)
            yield window, language, "多建了一個帳號"
            self.huaxia.sign_in_as(self.officer.name)
            self.sign_in_there(window)
            self.catalogs.publishing.look(self.concert_id)
            self.settle()
            yield window, language, "第一次發"
            self.huaxia.drop_requests("POST", "/rest/v1/rpc/lingling_publish", skip=2)
            self.click(window, t("distribute.send.count", count=3))
            self.step()
            self.step()
            yield window, language, "在發"
            self.settle()
            yield window, language, "停下來了"
            self.click(window, t("distribute.go_on.count", count=1))
            self.settle()
            for row in self.huaxia.tables["piece_parts"]:
                row.update(needed="9", needed_min=9)
            self.set_stage("望春風", "二胡 I", 8)
            self.set_stage("望春風", "梆笛", 0)
            self.catalogs.core.rename_voice(next(
                each.part_id for each in self.catalogs.core.view.piece(self.catalogs.core.view.pieces[2].id).voices if each.name == "二胡 II"
            ), "加鍵高音嗩吶 II 兼小嗩吶")
            self.open_publishing(window)
            self.choose(window, t("distribute.event"), "")
            yield window, language, "差在哪、人數要選"
            pieces = {row["title"]: row for row in self.huaxia.tables["pieces"]}
            self.huaxia.archive("pieces", next(row["id"] for title, row in pieces.items() if title != "望春風"))
            pieces["望春風"].update(title="望春風（合唱）", composer="李臨秋", duration_min=9)
            self.huaxia.remove_part(next(row["id"] for row in self.huaxia.tables["piece_parts"] if row["name"] == "二胡 II"))
            self.catalogs.publishing.look(self.concert_id)
            self.settle()
            yield window, language, "別人在華夏上改過、封存了"
            for row in self.huaxia.tables["piece_parts"]:
                row.update(needed="11", needed_min=11)
            self.click(window, t("distribute.send.count", count=1))
            self.settle()
            window.go(Place.SETTINGS)  # 這一頁上方沒有按鈕，只看提示那一條
            yield window, language, "先留著華夏的人數"
            window.go(Place.PERFORMANCES)
            self.huaxia.archive("piece_folders", self.huaxia.tables["piece_folders"][0]["id"])
            self.open_publishing(window)
            yield window, language, "資料夾封存了"
            window.close()

    def sign_in_there(self, window):
        """在發譜頁登入，等到有了結果"""
        self.click(window, t("distribute.login"))
        self.wait_for(lambda: not window._huaxia.waiting, "登入")
        self.settle()

    def test_the_menu_ends_where_the_buttons_above_it_end(self):
        """窄視窗時右緣要跟上面的按鈕一樣；字窄的電腦上選單已經到最寬的不算"""
        window = self.open_page(width=900)
        self.open_publishing(window)
        menu = next(each for each in window.findChildren(Choice) if each.accessibleName() == t("distribute.event"))
        send = self.button(window, t("distribute.send.count", count=3))

        def is_level() -> bool:
            """右緣一樣，或已經到最寬"""
            menu_end, send_end = (each.mapTo(window, each.rect().bottomRight()).x() for each in (menu, send))
            return menu_end == send_end or menu.width() == menu.maximumWidth()
        self.wait_for(is_level, "排好")

    def test_a_long_reason_goes_above_its_button_in_a_narrow_window(self):
        window = self.open_page(width=900)
        self.officer.keyring.passwords.clear()
        self.open_publishing(window)
        self.huaxia.sign_in_as("someone_new")
        self.sign_in_there(window)
        said = next(each for each in window.findChildren(QLabel) if each.isVisible() and "someone_new" in each.text())
        login = self.button(window, t("distribute.login"))

        def is_beside() -> bool:
            """原因與按鈕排在同一列"""
            return login.mapTo(window, login.rect().topLeft()).y() < said.mapTo(window, said.rect().bottomLeft()).y()
        self.assertFalse(is_beside())
        window.resize(1400, 880)
        self.app.processEvents()
        self.assertTrue(is_beside())

    def test_everything_lines_up_and_nothing_is_cut(self):
        for window, language, state in self.each_page():
            with self.subTest(language=language, state=state):
                self.assertEqual(layout_problems(window.centralWidget()), [])

    def test_everything_is_in_reach_of_the_keyboard(self):
        for window, language, state in self.each_page():
            with self.subTest(language=language, state=state):
                self.assertEqual(out_of_keyboard_reach(window), [])

    def test_the_keyboard_can_do_all_of_it(self):
        window = self.open_page()
        self.open_publishing(window)
        drawn = self.drawn_list(window, t("distribute.list"))
        drawn.setFocus()
        drawn.setCurrentRow(1)
        QTest.keyClick(drawn, Qt.Key_Space)
        self.assertEqual(self.ticked(window), ["春天 Ⅳ 水鄉綠野", "望春風"])
        drawn.setCurrentRow(3)
        QTest.keyClick(drawn, Qt.Key_Return)  # 太大的那一列，Enter 是去壓縮
        self.app.processEvents()
        self.assertTrue(self.drawn_list(window, t("library.pieces")).isVisible())


if __name__ == "__main__":
    unittest.main()
