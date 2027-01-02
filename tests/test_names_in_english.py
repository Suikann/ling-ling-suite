# -*- coding: utf-8 -*-
"""
聲部名稱選英文時，每一個寫聲部名稱的地方都要跟著換：走過每一頁、試算表與 Drive 上的檔名，看不到有英文名稱的樂器的中文全名

新的畫面、匯出或頁漏了經 InstrumentBook.writer（VoiceWords），在這裡擋下：新的一頁加進 test_every_page 走一遍；直接讀分譜的
instrument_name 的新模組，看過寫給人看的都經它們，再加進 READERS。
"""
import os
import re
import sys
import unittest
from dataclasses import replace
from typing import Iterator, List

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
SRC = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src")
sys.path.insert(0, SRC)

from PySide6.QtTest import QTest
from PySide6.QtWidgets import QLabel, QLineEdit, QWidget

from core.catalog_constants import (
    SHEET_EDITIONS, SHEET_LOANS_PAGE, SHEET_OVERVIEW, SHEET_PARTS, SHEET_PARTS_PAGE, SHEET_PERFORMANCES_PAGE, SHEET_PIECES,
)
from core.catalog_drive_names import drive_names
from core.catalog_import import PieceImport, VoiceImport
from core.catalog_scores import score_place, wanted_scores
from core.catalog_steps import Spot
from core.catalog_view import CatalogView
from core.constants import LOCALE_EN, LOCALE_ZH_TW
from core.instrument_table import KNOWN_INSTRUMENTS
from core.loans import given_from
from core.locale import written
from core.models import Headcount
from core.publish_contents import PublishState
from core.score_export import concert_export
from core.score_moves import planned_moves
from services.catalog_core import Travelled
from services.handover import Handover
from tests.catalog_core_case import read_as_one
from tests.synthetic_pdfs import numbered_pdf
from tests.test_elsewhere_window import ElsewhereWindowTestCase
from ui.app.instrument_card import InstrumentCard
from ui.app.messages import left_words
from ui.app.rows import DrawnList
from ui.app.voice_rows import score_words
from ui.app.window import Place

VOICES = ("梆笛", "高音嗩吶 I", "加鍵高音嗩吶", "中音嗩吶", "傳統中音嗩吶", "琵琶", "二胡 I", "二胡 II", "低音提琴")
# 有英文名稱的中文全名
CHINESE = [known.name for known in KNOWN_INSTRUMENTS if known.english]
# 讀分譜存的名稱（instrument_name）的模組。存的一直是中文全名，寫給人看的要經 writer 或 VoiceWords
READERS = {
    "core/bulk_register.py", "core/catalog_arrivals.py", "core/catalog_constants.py", "core/catalog_cuts.py",
    "core/catalog_drive_names.py", "core/catalog_import.py",
    "core/catalog_pages.py", "core/catalog_removal.py", "core/catalog_renames.py", "core/catalog_scores.py",
    "core/catalog_same_moves.py", "core/catalog_steps.py", "core/catalog_take_in_voices.py", "core/catalog_twins.py", "core/catalog_view.py", "core/catalog_voices.py",
    "core/catalog_words.py", "core/instrument_book.py", "core/instrument_edits.py", "core/instrument_groups.py", "core/old_library.py",
    "core/score_moves.py", "core/stage_headcounts.py", "core/voice_edits.py", "services/catalog_service.py",
}


class TestEnglishEverywhere(ElsewhereWindowTestCase):
    """聲部名稱選了英文，介面還是中文"""

    def setUp(self):
        super().setUp()
        self.start()
        self.other = self.other_computer()
        files = [numbered_pdf(self.path("匯入", f"春江-{number}-{voice}.pdf"), "P") for number, voice in enumerate(VOICES, start=1)]
        self.opened = self.core.import_piece(read_as_one(self.core, files).chosen())
        self.combined = self.core.import_piece(
            read_as_one(self.core, [numbered_pdf(self.path("合併", "月夜-分譜.pdf"), "P", pages=6)]).chosen(),
        )
        self.core.use_preset(self.combined, "", VOICES)
        self.core.set_voice_language(LOCALE_EN)
        self.pass_time(200)

    def path(self, folder: str, name: str) -> str:
        """使用者的電腦上的一個檔"""
        os.makedirs(os.path.join(self.outside, folder), exist_ok=True)
        return os.path.join(self.outside, folder, name)

    def written(self, page: QWidget) -> Iterator[str]:
        """看得到的每一段字，連同停留時的提示；「樂器」那張卡片本來就列中文全名，不看"""
        def is_shown(widget: QWidget) -> bool:
            """看得到，而且不在「樂器」那張卡片裡"""
            return widget.isVisible() and not any(card.isAncestorOf(widget) for card in page.findChildren(InstrumentCard))
        yield from self.words_on(page) if not page.findChildren(InstrumentCard) else ()
        for widget in filter(is_shown, page.findChildren(QWidget)):
            yield widget.toolTip()
            if isinstance(widget, (QLabel, QLineEdit)):
                yield widget.text()
            if isinstance(widget, DrawnList):
                for row in range(widget.count()):
                    yield from (text.words for text in widget.texts_in(row))

    def assert_english(self, words, where: str) -> List[str]:
        """沒有有英文名稱的中文全名；交出看到的每一段字"""
        found = [each for each in words if each]
        self.assertEqual([each for each in found if any(name in each for name in CHINESE)], [], where)
        return found

    def look_at(self, where: str, *expected: str) -> None:
        """現在這一頁：沒有中文全名，而且真的寫了 expected（不是還沒打開）"""
        QTest.qWait(20)
        words = " ".join(self.assert_english(self.written(self.window), where))
        for each in expected:
            self.assertIn(each, words, where)

    def test_every_page(self):
        window, core = self.window, self.core
        self.activate(window)
        window._catalog.open_piece(self.opened)
        self.look_at("樂器表", "Bangdi", "Keyed Alto Suona", "Traditional Alto Suona", "Double Bass")
        voices = core.view.piece(self.opened).voices
        window._catalog._voices.pick(voices[1].part_id)
        self.look_at("看譜上方", "Soprano Suona I")
        self.click(window, "曲目資訊")
        self.look_at("曲目資訊與檔名的例子", ".pdf")
        self.click(window, "完成")
        window.go(Place.SETTINGS)
        self.look_at("設定的檔名例子", "Qudi.pdf")
        window.go(Place.CATALOG)
        window._catalog.open_piece(self.combined)
        self.click_words(window, "樂器表", "合併譜")
        self.click(window, "切譜")
        self.wait_for(lambda: window._catalog.is_cutting and "Pipa" in " ".join(self.written(window)), "切譜")
        self.look_at("切譜", "Pipa")
        window._catalog._cut._draft = None
        window._catalog.leave_cut()

    def test_what_is_told(self):
        """狀態那一塊、最近刪除、別處改的"""
        core, other = self.core, self.other
        other.look()
        self.pass_time(200)
        ids = {voice.name: voice.part_id for voice in core.view.piece(self.opened).voices}
        other.set_headcount(ids["Pipa"], Headcount(3))
        other.remove_voice(ids["Erhu II"])
        other.set_headcount(ids["Bangdi"], Headcount(4))
        self.jobs.connected = True
        core.set_headcount(ids["Bangdi"], Headcount(5))
        other.add_voice(self.opened, "", "大阮")
        self.pass_time(70)
        core.look()
        self.pass_time(200)
        core.remove_voice(ids["Double Bass"])
        self.window._open_elsewhere()
        self.look_at("別處改的", "Pipa", "Erhu II", "Daruan")
        self.window.go(Place.SETTINGS)
        self.look_at("刪掉和換掉的", "Double Bass")
        rows, locale = core._state.rows, core._state.locale
        self.assert_english([score_place(rows, locale, part_id).voice for part_id in rows[SHEET_PARTS]], "狀態那一塊與下載的先後")

    def test_what_is_being_imported(self):
        window = self.window
        window._catalog.take([numbered_pdf(self.path("另一首", f"四季-{voice}.pdf"), "P") for voice in ("b.di", "高嗩 1", "中嗩", "口白")])
        self.wait_for(lambda: window._catalog._on_import_page(), "匯入頁")
        self.look_at("匯入頁", "Bangdi", "Soprano Suona I", "口白")
        self.click(window, "取消")  # 取消之後別台換了寫法，再復原的也照現在的寫
        self.other.look()
        self.pass_time(70)
        self.other.set_voice_language(LOCALE_ZH_TW)
        self.pass_time(70)
        self.core.look()
        self.pass_time(70)
        self.assertEqual(self.core.view.book.language, LOCALE_ZH_TW)
        self.click(window._toast, "復原")
        self.assertEqual([row[1] for row in self.rows_of(window, "譜")], ["梆笛", "高音嗩吶 I", "中音嗩吶", "口白"])

    def test_what_is_told_about_the_old_library(self):
        """搬舊的譜庫：哪個聲部有兩份；開著清單時換語言，跟著換"""
        window = self.window
        for name in ("高嗩1", "高嗩 I", "梆笛"):
            numbered_pdf(self.path("舊譜庫/漁歌", f"{name}.pdf"), name)
        window._old.read(os.path.join(self.outside, "舊譜庫"))
        window._open_old()
        self.wait_for(lambda: "有兩份是同一個聲部" in " ".join(self.written(window)), "搬舊的譜庫")
        self.look_at("搬舊的譜庫", "Soprano Suona I")
        self.core.set_voice_language(LOCALE_ZH_TW)
        QTest.qWait(20)
        self.assertIn("有兩份是同一個聲部：高音嗩吶 I", " ".join(self.written(window)))

    def test_what_is_asked_about_a_piece_already_there(self):
        """譜庫已經有同名的：留著原本的譜的是哪幾個"""
        window, voices = self.window, [voice.name for voice in self.core.view.piece(self.opened).voices]
        window._catalog.take([numbered_pdf(self.path("再一次", f"春江-{voice}.pdf"), "P") for voice in voices[:-2]])
        self.wait_for(lambda: window._catalog._on_import_page(), "匯入頁")
        self.look_at("匯入時問的", "Erhu II", "Double Bass")

    def test_what_is_asked_when_both_added_the_same_piece(self):
        """兩台都加了同一首，兩邊不同的要選"""
        window, chosen = self.window, PieceImport("陽關三疊", "", "", ())
        for core, folder, people in ((self.other, "那台", 2), (self.core, "這台", 3)):
            voice = VoiceImport("琵琶", numbered_pdf(self.path(folder, "a.pdf"), folder), Headcount(people))
            core.import_piece(replace(chosen, voices=(voice,)))
        self.other.send_now()
        self.jobs.advance(1)
        self.pass_time(70)
        self.click(window, "選是哪一種")
        self.click_words(window, "譜庫已經有同名的", "用這台電腦的譜")
        self.look_at("兩首同名的", "Pipa")

    def test_the_headcount_of_a_concert(self):
        """演出：一首在這場的每個聲部；試算表的「演出」頁上寫的，與人照中文、縮寫打的；別台電腦改的"""
        window, core = self.window, self.core
        concert = core.add_concert("夏季公演", "2027-07-17", "中山堂")
        core.add_to_program(concert, [(self.opened, "")])
        row, = core.view.concerts.concert(concert).rows
        window.go(Place.PERFORMANCES)
        self.click_words(window, "場次清單", "夏季公演")
        self.look_at("這場人數", "Bangdi", "Soprano Suona I", "Keyed Alto Suona", "Traditional Alto Suona", "Double Bass")
        ids = {voice.name: voice.part_id for voice in core.view.concerts.stage(row.id).voices}
        core.set_stage_headcount(row.id, ids["Bangdi"], Headcount(0))
        core.set_stage_headcount(row.id, ids["Erhu II"], Headcount(8))
        self.pass_time(70)

        def counted() -> str:
            """頁上這一場的這場人數"""
            header, *rows = self.sheets.rows(SHEET_PERFORMANCES_PAGE)
            return next(each for each in rows if row.id in each)[header.index("這場人數")]
        self.assertEqual(counted(), "Bangdi 不用、Erhu II 8")
        number = next(number for number, each in enumerate(self.sheets.rows(SHEET_PERFORMANCES_PAGE), start=1) if row.id in each)
        self.sheets.set_cell(
            SHEET_PERFORMANCES_PAGE, self.sheets.cell_of(SHEET_PERFORMANCES_PAGE, "這場人數", number), "梆笛 3、高嗩1 不用、中音嗩吶 2",
        )
        self.sheets.touch()
        core.look()
        self.pass_time(70)
        self.assertEqual(counted(), "Bangdi 3、Soprano Suona I 不用、Keyed Alto Suona 2")
        self.other.look()
        self.pass_time(70)
        self.other.set_stage_headcount(row.id, ids["Pipa"], Headcount(4))
        self.pass_time(70)
        core.look()
        self.pass_time(70)
        window._open_elsewhere()
        self.look_at("別處改的這場人數", "Bangdi", "Pipa")

    def test_what_is_exported(self):
        """匯出一首：清單上缺譜的聲部、會存成的檔名；整場的每一份與缺了誰的"""
        window, core = self.window, self.core
        core.add_voice(self.opened, "", "大阮")
        window._catalog.open_piece(self.opened)
        window._catalog._voices.pick(core.view.piece(self.opened).voices[1].part_id)
        self.click(window, "匯出")
        self.look_at("匯出一首", "02-春江-Soprano Suona I.pdf", "Daruan")
        concert = core.add_concert("夏季公演", "2027-07-17", "中山堂")
        core.add_to_program(concert, [(self.opened, "")])
        item, = concert_export(core.view, concert).items
        self.assertIn("02-春江-Soprano Suona I.pdf", self.assert_english([score.name for score in item.scores], "整場的檔名"))
        self.assertEqual(self.assert_english([score.voice for score in item.scores], "整場的聲部")[0], "Bangdi")
        self.assertEqual(item.missing, ("", "Daruan"))

    def test_what_is_moved_to_another_piece(self):
        """挑另一首：要移的每一份、要抄的每個聲部；別處看到的那一項、復原時放不回去的"""
        window, core, other = self.window, self.core, self.other
        self.activate(window)
        window._catalog.open_piece(self.opened)
        voices = {voice.name: voice for voice in core.view.piece(self.opened).voices}
        window._catalog._open_move(voices["Pipa"].part_id)
        self.click_words(window, "曲目", "月夜")
        for name in ("Keyed Alto Suona", "Traditional Alto Suona"):
            self.click_words(window, "要移的譜", name)
        self.look_at("移到別首", "Pipa", "Keyed Alto Suona", "Double Bass", "補上那首缺的")
        self.click(window, "移 3 份")
        self.look_at("移過去之後", "Pipa", "3 份移到「月夜」了")
        copied = core.create_piece("雨夜花")
        window._catalog.open_piece(copied)
        window._catalog._open_copy()
        self.click_words(window, "曲目", "春江")
        self.look_at("從別首複製", "Keyed Alto Suona", "Traditional Alto Suona", "Erhu II")
        self.click(window, "複製 9 個聲部")
        stored = core._state.rows[SHEET_PARTS]
        for piece_id in (copied, self.combined):
            self.assertEqual(
                tuple(stored[row.part_id]["instrument_name"] for row in core.view.piece(piece_id).voices), VOICES, "存的是中文全名，沒有多出來的",
            )
        self.pass_time(200)
        other.look()
        self.pass_time(200)
        moved = next(voice for voice in other.view.piece(self.opened).voices if voice.name == "Bangdi")
        plan = planned_moves(
            other.view.piece(self.opened), other.view.piece(self.combined), [moved.part_id], other.view.book,
        )
        other.move_scores(other.view.piece(self.opened).place, other.view.piece(self.combined).place, plan)
        self.pass_time(70)
        core.look()
        self.pass_time(200)
        window._open_elsewhere()
        self.look_at("別處移到別首", "譜移到「月夜」：Bangdi")
        place = score_place(core._state.rows, core._state.locale, moved.part_id)
        self.assertIn("Bangdi", " ".join(self.assert_english([written(left_words(Travelled(Spot(), 0, stayed=(place,))))], "放不回去的")))

    def test_what_is_distributed(self):
        """發譜頁寫的差在哪、缺哪些、發不了的原因、人數要選的，與發到華夏的聲部；發好了再換回中文，不算有更動"""
        window, core, huaxia = self.window, self.core, self.officer.huaxia
        self.officer.sign_in()
        core.add_voice(self.opened, "", "大阮")
        concert = core.add_concert("夏季公演", "2027-07-17", "中山堂")
        core.add_to_program(concert, [(self.opened, "")])
        row, = core.view.concerts.concert(concert).ids

        def send(words: str = "") -> None:
            """打開發譜頁；給了 words 時按它，等背後做完"""
            window._open_publishing(concert)
            self.pass_time(0)
            if words:
                self.click(window, words)
                self.pass_time(0)
        send()
        self.look_at("第一次發", "缺 總譜、Daruan")
        send("發 1 首")
        names = [part["name"] for part in huaxia.tables["piece_parts"]]
        self.assertIn("Soprano Suona I", self.assert_english(names, "華夏上的聲部"))
        self.assertIn("Keyed Alto Suona", self.assert_english([score["title"] for score in huaxia.tables["scores"]], "華夏上的譜"))
        ids = {voice.name: voice.part_id for voice in core.view.concerts.stage(row).voices}
        for name, count in (("Pipa", 4), ("Double Bass", 0)):
            core.set_stage_headcount(row, ids[name], Headcount(count))
        core.remove_voice(ids["Keyed Alto Suona"])
        next(part for part in huaxia.tables["piece_parts"] if part["name"] == "Pipa").update(needed="9", needed_min=9)
        send()
        self.look_at("差在哪裡", "改人數：Pipa", "不用了：Keyed Alto Suona、Double Bass", "Pipa 改成 4 人")
        send("發 1 首")
        self.assertEqual([entry.state for entry in core.view.concerts.concert(concert).rows], [PublishState.SENT])
        core.set_voice_language(LOCALE_ZH_TW)
        self.assertEqual([entry.state for entry in core.view.concerts.concert(concert).rows], [PublishState.SENT])
        self.assertEqual([part["name"] for part in huaxia.tables["piece_parts"]], names)

    def test_what_is_lent(self):
        """曲目資訊的「外借」、匯出時填借給誰、匯出時順便記的，與試算表的外借頁"""
        window, core = self.window, self.core
        core.add_voice(self.opened, "", "大阮")
        edition = core.view.piece(self.opened).edition_id
        core.lend(self.opened, edition, "校友團", "2025-09-03", "Bangdi")
        parts = [voice.part_id for voice in core.view.piece(self.opened).voices if voice.has_score]
        self.assertTrue(Handover(core).give("甲團", list(given_from(core.view, parts).values())))
        window._catalog.open_piece(self.opened)
        self.click(window, "曲目資訊")
        self.look_at("外借", "校友團", "甲團", f"{len(parts)} 份")
        self.click(window, "完成")
        window._catalog._voices.pick(parts[1])
        self.click(window, "匯出")
        self.look_at("匯出時的借給誰", "借過 2 次，上次甲團", "Daruan")
        self.pass_time(70)
        self.assert_english([str(cell) for row in self.sheets.rows(SHEET_LOANS_PAGE) for cell in row], "試算表的外借頁")

    def test_a_name_changed_elsewhere(self):
        """別處改的：聲部原本叫什麼、現在叫什麼"""
        core, other = self.core, self.other
        other.look()
        self.pass_time(200)
        ids = {voice.name: voice.part_id for voice in core.view.piece(self.opened).voices}
        other.rename_voice(ids["Pipa"], "柳琴")
        self.pass_time(70)
        core.look()
        self.pass_time(200)
        self.window._open_elsewhere()
        self.look_at("別處改的聲部名稱", "Pipa", "Liuqin")

    def test_what_is_going_up_and_down(self):
        """下載的先後、還沒傳的是哪一份、轉了存不下來的是哪一份；曲目不在了、版本還在的一份譜叫什麼"""
        state = self.core._state
        self.assertIn("Soprano Suona I", self.assert_english([each.place.voice for each in wanted_scores(state)], "要抄下來的"))
        part_id = next(part_id for part_id, row in state.rows[SHEET_PARTS].items() if row["instrument_name"] == "琵琶" and row["md5"])
        self.assertEqual(written(score_words(self.core.view, part_id)), "「花好月圓」的「Pipa」")
        alone = replace(state, rows={**state.rows, SHEET_PIECES: {}})
        self.assertEqual(drive_names(alone, [part_id]), {part_id: "Pipa.pdf"})

    def test_an_empty_library_shows_an_example(self):
        """還沒有曲目的譜庫，設定的檔名例子"""
        rows = {**self.core._state.rows, **dict.fromkeys((SHEET_PIECES, SHEET_EDITIONS, SHEET_PARTS), {})}
        self.assertEqual(CatalogView(replace(self.core._state, rows=rows)).example_naming.voice, "Bangdi")

    def test_on_google(self):
        """給人看的頁與 Drive 上的檔名"""
        for page in (SHEET_PARTS_PAGE, SHEET_OVERVIEW):
            self.assert_english((cell for row in self.sheets.rows(page) for cell in row), page)
        named = [row["file_name"] for row in self.core._state.rows[SHEET_PARTS].values()]
        self.assertIn("02-春江-Soprano Suona I.pdf", named)
        names = [each for each in named if "春江" in each or "月夜" in each]
        self.assert_english(names, "檔名")
        self.assertEqual({self.google.drive.file(row["drive_file_id"]).name for row in self.core._state.rows[SHEET_PARTS].values()
                          if row["file_name"] in names}, set(names))


class TestNobodyWritesWhatIsStored(unittest.TestCase):
    """新的模組直接讀存著的名稱時，要有人看過"""

    def test_who_reads_it(self):
        found = set()
        for folder, _folders, files in os.walk(SRC):
            for name in files:
                path = os.path.join(folder, name)
                if not name.endswith(".py") or "ui" in os.path.relpath(path, SRC).split(os.sep)[:1] and "app" not in path.split(os.sep):
                    continue  # 舊視窗寫它自己存的
                with open(path, encoding="utf-8") as f:
                    if re.search(r"[\"'.]instrument_name\b", f.read()):
                        found.add(os.path.relpath(path, SRC).replace(os.sep, "/"))
        self.assertEqual(found - READERS, set(), "寫給人看的要經 InstrumentBook.writer 或 VoiceWords；看過之後加進 READERS")
        self.assertEqual(READERS - found, set(), "已經不讀了，從 READERS 拿掉")


if __name__ == "__main__":
    unittest.main()
