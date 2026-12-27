# -*- coding: utf-8 -*-
"""
切譜跟換譜、刪除、拿回來交錯著做：都拿得回來，切出來的與換過的不會互相蓋掉，用得到的譜檔都留著

切譜自己在 tests/test_catalog_cut.py，換譜與刪除在 tests/test_catalog_thrown.py，混著亂做的在兩支亂序測試。
"""
import os
import sys
import unittest
from dataclasses import replace
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from core.catalog_constants import KEPT_DAYS, SHEET_PARTS
from core.catalog_status import StatusKind
from core.locale import LOCALE_ZH_TW
from core.voice_edits import NotThere
from services.catalog_core import CatalogCore
from services.file_service import FileService
from tests.catalog_core_case import GoogleCoreTestCase, read_as_one
from tests.synthetic_pdfs import numbered_pdf
from tests.test_catalog_cut import CutCase

NOW = datetime(2026, 3, 1, 9, 0, tzinfo=timezone(timedelta(hours=8)))
# 切好之後：梆笛 1、高音笙 2 3、柳琴 4 5、高胡 6 7 8，二胡缺譜
AS_CUT = {"總譜": "1 2", "梆笛": "1", "高音笙": "2 3", "柳琴": "4 5", "高胡": "6 7 8", "二胡": ""}


class BothCase(CutCase):
    """有一份合併譜的一首，切成四份"""

    def start(self, core: CatalogCore) -> None:
        """匯入，還沒切"""
        self.core, self.piece = core, self.with_combined(core)
        self.combined, = self.piece.combined

    def cut_up(self) -> None:
        """切成 AS_CUT 那樣"""
        self.take(self.combined.part_id, 2, 4, 6)

    def take(self, part_id: str, *starts: int, **chosen: str) -> None:
        """從一列打開切法，改這幾刀，收下"""
        self.core.take_cut(self.cut(self.core, part_id, *starts, **chosen))

    def row(self, name: str):
        """樂器表現在的一列"""
        return next(voice for voice in self.core.view.piece(self.piece.id).voices if voice.name == name)

    def now(self, **changed: str) -> dict:
        """AS_CUT 換掉幾個聲部"""
        return {**AS_CUT, **changed}

    def shown_pages(self) -> dict:
        """每個聲部的譜寫著哪幾頁"""
        return self.pages(self.core, self.piece.id)

    def new_score(self, words: str, pages: int = 1) -> str:
        """使用者電腦上的另一份譜"""
        return numbered_pdf(os.path.join(self.outside, f"{words}.pdf"), words, pages=pages)

    def put(self, name: str, path: str) -> None:
        """換一份譜"""
        self.core.put_score(self.piece.id, "", self.row(name).part_id, path)

    def old(self, name: str):
        """一個聲部最近一份以前的譜"""
        return self.core.old_scores(self.row(name).part_id)[0]

    def thrown(self) -> list:
        """「刪掉和換掉的」：（是不是合併譜，叫什麼，是不是只有一份譜、聲部還在）"""
        return [(entry.is_combined, entry.name, entry.is_score) for entry in self.core.thrown]


class TestNotCutYet(BothCase):
    """還沒切的合併譜：刪掉、拿回來之後照樣切得了"""

    def setUp(self):
        super().setUp()
        self.start(self.open())

    def test_a_combined_pdf_deleted_before_it_is_cut(self):
        self.core.remove_voice(self.combined.part_id)
        self.assertEqual(self.thrown(), [(True, "", False)])
        self.core.take_back(self.core.thrown[0].mark)
        self.cut_up()
        self.assertEqual(self.shown_pages(), AS_CUT)

    def test_voices_added_while_cutting_stay_when_the_combined_pdf_comes_back(self):
        draft = self.core.cuts.with_new_voice(self.core.cuts.open(self.combined.part_id, 8), "中胡", "")
        added = draft.added[0].part_id
        self.core.take_cut(replace(draft, cutting=draft.cutting.toggled(4).with_voice(4, added)))
        self.core.take_back(self.core.thrown[0].mark)
        self.assertEqual(self.shown_pages()["中胡"], "5 6 7 8")

    def test_a_piece_whose_combined_pdf_is_lost_comes_back_without_it(self):
        os.remove(self.core.score_path(self.combined.md5))
        self.core.remove_piece(self.piece.id)
        entry, found = self.core.thrown[0], []
        self.core.bring_scores(entry.scores, found.append)
        self.core.take_back(entry.mark, found[0].lost)
        self.assertEqual(self.core.view.piece(self.piece.id).combined, ())
        self.assertNotIn(self.combined.part_id, self.core._state.rows[SHEET_PARTS])

    def test_the_score_from_before_the_cut_comes_back(self):
        """切之前就有譜的聲部：切好換掉了，以前的那一份還在；拿回來之後再切別的地方，不會又蓋掉"""
        self.put("高音笙", self.new_score("before"))
        before = self.row("高音笙").md5
        draft = self.core.cuts.open(self.combined.part_id, 8)
        self.assertEqual(draft.cutting.absent, frozenset({self.row("高音笙").part_id}))
        cutting = draft.cutting.toggled(1).with_voice(1, self.row("高音笙").part_id).toggled(3)
        self.core.take_cut(replace(draft, cutting=cutting))
        self.assertEqual((self.shown_pages()["高音笙"], self.old("高音笙").scores[0].md5), ("2 3", before))
        self.core.take_back(self.old("高音笙").mark)
        self.assertEqual(self.row("高音笙").md5, before)
        self.take(self.row("梆笛").part_id, 6)
        self.assertEqual((self.row("高音笙").md5, self.shown_pages()["柳琴"]), (before, "4 5"))

    def test_half_done_goes_on_after_the_combined_pdf_was_deleted_and_taken_back(self):
        draft = self.cut(self.core, self.combined.part_id, 3)
        self.core.cuts.keep(draft)
        self.core.remove_voice(self.combined.part_id)
        self.assertIsNone(self.core.cuts.current(draft))
        self.core.take_back(self.core.thrown[0].mark)
        self.assertEqual(self.core.cuts.current(draft).cutting, draft.cutting)
        self.core.take_cut(self.core.cuts.open(self.combined.part_id, 8))
        self.assertEqual(self.shown_pages()["梆笛"], "1 2")


class TestTakingBack(BothCase):
    """切好之後再換、再刪、再拿回來"""

    def setUp(self):
        super().setUp()
        self.start(self.open())
        self.cut_up()

    def test_the_combined_pdf_comes_back_and_the_scores_stay(self):
        """拿回來的只有合併譜，不是整個復原；再切一次每一份都切得出來"""
        self.assertEqual((self.shown_pages(), self.thrown()), (AS_CUT, [(True, "", False)]))
        self.core.take_back(self.core.thrown[0].mark)
        self.assertEqual((self.shown_pages(), self.thrown()), (AS_CUT, []))
        combined, = self.core.view.piece(self.piece.id).combined
        self.assertEqual((combined.part_id, combined.md5), (self.combined.part_id, self.combined.md5))
        self.take(combined.part_id, 6, 7)  # 柳琴接到 6 頁，高胡從 7 頁起
        self.assertEqual(self.shown_pages(), self.now(柳琴="4 5 6", 高胡="7 8"))
        self.assertEqual(self.core.view.piece(self.piece.id).combined, ())
        for _step in range(2):
            self.core.undo()
        self.assertEqual((self.shown_pages(), self.core.view.piece(self.piece.id).combined), (AS_CUT, ()))

    def test_two_combined_pdfs_are_told_apart(self):
        chosen = read_as_one(self.core, [self.folder("月夜", "00-月夜-總譜.pdf")]).chosen()
        paths = tuple(self.new_score(words, pages=3) for words in ("woodwinds", "strings"))
        piece_id = self.core.import_piece(replace(chosen, combined=paths))
        for row in self.core.view.piece(piece_id).combined:
            self.core.remove_voice(row.part_id)
        found = [(entry.title, entry.name) for entry in self.core.thrown if entry.is_combined]
        self.assertEqual(found, [("月夜", "strings"), ("月夜", "woodwinds"), ("望春風", "")])

    def test_without_its_content_there_is_nothing_to_take_back(self):
        """合併譜只有一份譜：檔不見了時不會多一列空的"""
        entry, found = self.core.thrown[0], []
        os.remove(self.core.score_path(self.combined.md5))
        self.core.bring_scores(entry.scores, found.append)
        with self.assertRaises(NotThere):
            self.core.take_back(entry.mark, found[0].lost)
        self.core.remove_piece(self.piece.id)
        self.core.undo()
        self.assertEqual(self.shown_pages(), AS_CUT)

    def test_a_cut_score_that_was_replaced_and_is_cut_again(self):
        self.put("高音笙", self.new_score("corrected"))
        corrected = self.row("高音笙").md5
        self.take(self.row("梆笛").part_id, 7)  # 高胡只剩一頁，後面的到二胡；高音笙的頁沒有變
        self.assertEqual((self.row("高音笙").md5, self.shown_pages()["高胡"], self.shown_pages()["二胡"]), (corrected, "6", "7 8"))
        self.take(self.row("梆笛").part_id, 3)  # 高音笙的頁變了：換成切出來的，換過的那一份還找得回來
        self.assertEqual(self.shown_pages()["高音笙"], "2")
        self.assertEqual(self.old("高音笙").scores[0].md5, corrected)
        self.core.take_back(self.old("高音笙").mark)
        self.assertEqual(self.row("高音笙").md5, corrected)

    def test_one_dropped_by_cutting_again_comes_back_and_is_not_dropped_again(self):
        """改切法之後那個聲部缺譜；拿回來的不算這一次切出來的，再切別的地方時留著"""
        self.take(self.row("梆笛").part_id, 6)
        self.assertEqual(self.shown_pages(), self.now(柳琴="4 5 6 7 8", 高胡=""))
        self.core.take_back(self.old("高胡").mark)
        self.assertEqual(self.shown_pages(), self.now(柳琴="4 5 6 7 8"))
        self.take(self.row("梆笛").part_id, 7)
        self.assertEqual(self.shown_pages(), self.now(柳琴="4 5 6", 二胡="7 8"))

    def test_scores_that_changed_places_are_cut_from_themselves(self):
        self.core.swap_scores(self.row("高音笙").part_id, self.row("高胡").part_id)
        draft = self.core.cuts.open(self.row("高音笙").part_id, 3)
        self.assertEqual(draft.source, self.row("高音笙").md5)
        self.take(self.row("梆笛").part_id, 7)
        self.assertEqual((self.shown_pages()["高音笙"], self.shown_pages()["二胡"]), ("6 7 8", "7 8"))


class TestKeptFiles(BothCase):
    """清譜檔時還用得到的：切的那一份、切出來的、復原還提到的"""

    def open_on(self, day: int) -> CatalogCore:
        """切好之後第幾天打開；之前每十天開過一次"""
        for before in range(10, day, 10):
            CatalogCore(self.catalog, FileService(), LOCALE_ZH_TW, now=lambda: NOW + timedelta(days=before))
        self.core = CatalogCore(self.catalog, FileService(), LOCALE_ZH_TW, now=lambda: NOW + timedelta(days=day))
        return self.core

    def open_for_weeks(self) -> list:
        """匯入之後關掉再開，之後一直開著；回傳的 [第幾天] 改了，就是過了幾天"""
        self.start(self.open_on(0))
        day = [0]
        self.core = CatalogCore(self.catalog, FileService(), LOCALE_ZH_TW, now=lambda: NOW + timedelta(days=day[0]))
        return day

    def here(self, *scores: str) -> list:
        """這幾份的譜檔還在不在"""
        return [self.core.score_path(md5) != "" for md5 in scores]

    def without(self, *fields: str) -> None:
        """存下來的這幾欄清空：只剩別的地方提到"""
        self.core._store.save(replace(self.core._state, **{name: () for name in fields}))

    def test_each_place_that_needs_one_keeps_it(self):
        """切的那一份、換掉了的切出來的一份：切過的、復原、重做、刪掉的，只要有一個提到就留著；都沒有了才清"""
        places = ("cuts", "steps", "undone", "thrown")
        for left in (*places, None):
            for day, is_kept in ((KEPT_DAYS - 1, left is not None), (KEPT_DAYS, left in ("steps", "undone"))):
                with self.subTest(left=left, day=day):
                    self.setUp()
                    self.start(self.open_on(0))
                    self.cut_up()
                    cut = self.row("高音笙").md5
                    self.put("高音笙", self.new_score("other"))
                    if left == "undone":
                        while self.core.undo() is not None:
                            pass
                        self.core._store.save(replace(
                            self.core._state, rows=CatalogCore(os.path.join(self.temporary, "空的"), FileService(), LOCALE_ZH_TW)._state.rows,
                        ))
                    self.without(*(place for place in places if place != left))
                    self.open_on(day)
                    self.assertEqual(self.here(self.combined.md5, cut), [is_kept] * 2)

    def test_after_thirty_days_undoing_still_brings_everything_back(self):
        self.start(self.open_on(0))
        self.cut_up()
        self.open_on(KEPT_DAYS * 2)
        self.assertEqual((self.core._state.cuts, self.core.thrown), ((), ()))
        self.core.undo()
        combined, = self.core.view.piece(self.piece.id).combined
        self.assertIsNotNone(self.content(self.core, combined))
        self.core.redo()
        self.assertEqual(self.shown_pages(), AS_CUT)

    def test_a_catalog_open_for_weeks_forgets_the_cut_too(self):
        day = self.open_for_weeks()
        self.cut_up()
        for day[0], name in ((10, "中胡"), (20, "高胡"), (KEPT_DAYS, "大胡")):
            self.core.add_voice(self.piece.id, "", name)
        self.assertEqual(self.core._state.cuts, ())

    def test_nothing_is_cleaned_while_a_cut_is_being_taken(self):
        """切出來的放好了、還沒寫進譜庫時，另一個執行緒改了別的，剛好也到了該清的時候"""
        day = self.open_for_weeks()
        core, voice = self.core, self.piece.voices[4].part_id
        put = core._store.put

        def put_and_rename(md5: str, content: bytes) -> None:
            """放好一份，再改一個名稱"""
            put(md5, content)
            day[0] += 2
            core.rename_voice(voice, f"二胡 {day[0]}")
        core._store.put = put_and_rename
        self.cut_up()
        self.assertGreater(day[0], 2)
        shown = self.shown_pages()
        self.assertEqual([shown[name] for name in ("梆笛", "高音笙", "柳琴", "高胡")], ["1", "2 3", "4 5", "6 7 8"])


class TestOnDrive(GoogleCoreTestCase, BothCase):
    """Drive 上：切掉的合併譜、再切時不是它的那一份都進垃圾桶，拿回來是同一個檔"""

    title = "月夜"

    def setUp(self):
        super().setUp()
        self.core = self.started("甲")
        self.piece = self.with_combined(self.core)
        self.combined, = self.piece.combined
        self.settled()

    def settled(self) -> None:
        """做完，兩邊一樣，垃圾桶也對"""
        self.jobs.advance(120)
        self.assertEqual((self.core.status.kind, self.core.status.unsent), (StatusKind.COMPLETE, 0), self.core.status)
        self.assert_same_as_google(self.core)
        self.assert_trash_is_right()

    def file_of(self, part_id: str) -> str:
        """試算表上這個分譜登記的 Drive 檔"""
        return self.row_of(SHEET_PARTS, id=part_id)["drive_file_id"]

    def test_the_combined_pdf_goes_to_the_trash_and_comes_back_as_the_same_file(self):
        file_id = self.file_of(self.combined.part_id)
        self.cut_up()
        self.settled()
        self.assertTrue(self.google.drive.file(file_id).trashed)
        self.core.take_back(self.core.thrown[0].mark)
        self.settled()
        self.assertEqual((self.file_of(self.combined.part_id), self.google.drive.file(file_id).trashed), (file_id, False))
        self.cut_up()
        self.settled()

    def test_a_score_it_no_longer_goes_to_is_in_the_trash_and_comes_back(self):
        self.cut_up()
        self.settled()
        voice = self.row("高胡").part_id
        file_id = self.file_of(voice)
        self.take(self.row("梆笛").part_id, 6)
        self.settled()
        self.assertTrue(self.google.drive.file(file_id).trashed)
        self.core.take_back(self.old("高胡").mark)
        self.settled()
        self.assertEqual((self.file_of(voice), self.shown_pages()["高胡"]), (file_id, "6 7 8"))

    def test_taken_off_and_filled_again_before_anything_is_sent(self):
        """再切時不是它的、馬上又放上別的：還是原本那個檔，連結不變"""
        self.cut_up()
        self.settled()
        voice = self.row("高胡").part_id
        file_id = self.file_of(voice)
        self.take(self.row("梆笛").part_id, p6="二胡")
        self.put("高胡", self.new_score("new"))
        self.settled()
        self.assertEqual(self.file_of(voice), file_id)

    def test_a_score_given_to_another_voice_is_not_overwritten(self):
        """譜給了缺譜的那一個、原本的又放上新的：兩個聲部不會用同一個檔，原本的連結不變"""
        self.cut_up()
        self.settled()
        given, taker = self.row("高胡").part_id, self.row("二胡").part_id
        file_id = self.file_of(given)
        for wait in (0, 120):
            with self.subTest(wait=wait):
                self.core.swap_scores(given, taker)
                self.jobs.advance(wait)
                self.put("高胡", self.new_score(f"new {wait}"))
                self.settled()
                self.assertEqual((self.shown_pages()["二胡"], self.shown_pages()["高胡"]), ("6 7 8", "1"))
                self.assertEqual(self.file_of(given), file_id)
                self.assertNotEqual(self.file_of(taker), file_id)
                for _step in range(2):
                    self.core.undo()
                self.settled()
                self.assertEqual((self.shown_pages()["高胡"], self.shown_pages()["二胡"]), ("6 7 8", ""))

    def test_another_computer_takes_the_combined_pdf_back(self):
        self.cut_up()
        self.settled()
        other = self.started("乙")
        other.look()
        self.jobs.advance(60)
        self.assertEqual(self.pages(other, self.piece.id), self.shown_pages())
        self.core.take_back(self.core.thrown[0].mark)
        self.settled()
        other.look()
        self.jobs.advance(120)
        combined, = other.view.piece(self.piece.id).combined
        self.assertEqual(self.content(other, combined), self.content(self.core, combined))

    def test_lost_everywhere_it_is_missing_on_the_screen_too(self):
        """刪掉的馬上復原，Drive 上卻已經清掉、這台電腦也沒有：畫面跟著變成缺譜，合併譜整列不見"""
        self.take(self.combined.part_id, 2, 4)
        self.settled()
        self.core.take_back(self.core.thrown[0].mark)
        self.settled()
        for part_id, md5 in ((self.row("梆笛").part_id, self.row("梆笛").md5), (self.combined.part_id, self.combined.md5)):
            with self.subTest(part_id=part_id):
                file_id = self.file_of(part_id)
                self.core.remove_voice(part_id)
                self.settled()
                self.google.drive.delete_forever(file_id)
                os.remove(self.core.score_path(md5))
                told = []
                self.core.undo()
                stop = self.core.subscribe(lambda: told.append(1))
                self.settled()
                stop()
                self.assertTrue(told)
        piece = self.core.view.piece(self.piece.id)
        self.assertEqual((piece.voices[0].name, piece.voices[0].missing, piece.combined), ("梆笛", True, ()))


if __name__ == "__main__":
    unittest.main()
