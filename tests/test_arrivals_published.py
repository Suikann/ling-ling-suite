# -*- coding: utf-8 -*-
"""
沒登入 Google 時發過譜，再併進譜庫：譜已經在華夏上了，發了什麼、發到哪裡都要跟著，不然收不回來、又當成沒發過
"""
import os
import sys
import unittest
from typing import List

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from core.catalog_constants import SHEET_CONCERTS, SHEET_HEADERS, SHEET_LOANS, SHEET_PERFORMANCES, SHEET_PIECES, SHEET_PUBLISH_LOG
from core.catalog_namesakes import Choice, Way
from core.publish_contents import LastPublished, SentVoice
from core.publish_state import Finished, Publishing, Started, Unfinished, parts_cell
from services.catalog_arrivals import Counted
from tests.catalog_core_case import read_as_one, score_folder
from tests.test_arrivals import RELEASED, NamesakesTestCase


class TestPublished(NamesakesTestCase):
    """一場發過兩首：將進酒沒有同名的，望春風要問"""

    def setUp(self):
        super().setUp()
        self.plain = self.import_files("將進酒", "01-將進酒-梆笛.pdf")
        self.asked = self.add_mine()
        self.concert = self.core.add_concert("夏季公演", "2027-07-17", "中山堂")
        self.rows = self.core.add_to_program(self.concert, [(self.plain, ""), (self.asked, "")])
        self.core.note_folder(self.concert, huaxia_folder_id="資料夾")

    def publish(self, number: int, is_published: bool = True) -> None:
        """第幾首發過了；沒發完的是當掉、沒收到回應"""
        performance, piece = self.rows[number], self.core.view.piece((self.plain, self.asked)[number])
        cell = LastPublished(
            "2027-07-01T10:00:00+08:00", {voice.part_id: SentVoice(voice.name) for voice in piece.voices}, {"": "總譜"},
        ).to_cell()
        row = {
            **dict.fromkeys(SHEET_HEADERS[SHEET_PUBLISH_LOG], ""), "id": f"log{number}a", "publish_id": "第一次", "group_id": performance,
            "piece_id": f"華夏{number}", "action": "start",
        }
        self.core.note_started(performance, Started(row, cell), f"華夏{number}", piece.edition_id)
        if is_published:
            parts = parts_cell({voice.part_id: f"聲部{voice.name}" for voice in piece.voices})
            self.core.note_finished(Finished(performance, ({**row, "id": f"log{number}b", "action": "result"},), True, parts))

    def log_on_google(self) -> List[str]:
        """試算表上的發譜紀錄"""
        self.jobs.advance(60)
        return [row[0] for row in self.google.spreadsheets[self.catalogs.spreadsheet_id].rows(SHEET_PUBLISH_LOG)[1:] if any(row)]

    def test_the_log_goes_to_google_with_the_pieces(self):
        """那一首放進來時，它的發譜紀錄一起送上去；要問的那一首等選好"""
        self.publish(0)
        self.publish(1)
        before = self.log_on_google_of_released()
        self.use_released()
        self.assertEqual(self.log_on_google(), [*before, "log0a", "log0b"])
        played = self.rows_of(SHEET_PERFORMANCES)[self.rows[0]]
        self.assertEqual((played["huaxia_piece_id"], self.core.huaxia_parts(self.rows[0])), (
            "華夏0", {self.core.view.piece(self.plain).voices[0].part_id: "聲部梆笛"},
        ))
        self.assertEqual(self.rows_of(SHEET_CONCERTS)[self.concert]["huaxia_folder_id"], "資料夾")
        self.settle(Choice(way=Way.NAMESAKE), composer="某人")
        self.assertEqual(self.log_on_google(), [*before, "log0a", "log0b", "log1a", "log1b"])
        self.assertEqual(self.core.publishing, Publishing())

    def log_on_google_of_released(self) -> List[str]:
        """那個譜庫原本的發譜紀錄"""
        rows = self.google.spreadsheets[self.released.spreadsheet].rows(SHEET_PUBLISH_LOG)
        return [row[0] for row in rows[1:] if any(row)]

    def test_what_was_not_finished_goes_on_in_the_catalog(self):
        """發到一半的一場，與不知道成不成的一首"""
        self.publish(0, is_published=False)
        self.core.note_unfinished(self.concert, Unfinished(self.concert, tuple(self.rows), 2))
        started = dict(self.core.publishing.started)
        self.use_released()
        self.assertEqual(self.core.publishing.started, started)
        self.assertEqual(self.core.publishing.unfinished, (Unfinished(self.concert, (self.rows[0],), 2),), "還不在曲目單上的發不了")
        self.reopen()
        self.assertEqual(self.core.publishing.started, started)

    def test_undoing_takes_it_back_and_doing_it_again_does_not_double_it(self):
        self.publish(0)
        self.catalogs.sign_in()
        self.catalogs.use(self.found()[0])
        while not self.core.can_undo:  # 放好了，還沒送
            self.jobs.step()
        self.assertEqual([row["id"] for row in self.core.publishing.log], ["log0a", "log0b"])
        self.core.undo()
        self.assertEqual((self.titles(), self.core.publishing), (RELEASED, Publishing()))
        self.core.redo()
        self.assertEqual([row["id"] for row in self.core.publishing.log], ["log0a", "log0b"])
        self.log_on_google()
        self.core.undo()
        self.core.bring_waiting()
        found = self.log_on_google()
        self.assertEqual((found.count("log0a"), found.count("log0b"), self.core.publishing), (1, 1, Publishing()))

    def test_a_piece_joined_into_the_catalogs_keeps_what_is_on_huaxia(self):
        """望春風跟譜庫的合成一首：華夏上的聲部認得出是譜庫那一首的哪個聲部，已經發的不當成沒發過"""
        self.publish(1)
        self.use_released()
        self.settle(Choice(way=Way.REPLACE, edition_id="e0000003"))
        voices = {voice.name: voice.part_id for voice in self.theirs().voices}
        self.assertEqual(self.rows_of(SHEET_PERFORMANCES)[self.rows[1]]["piece_id"], "b0000002")
        self.assertEqual(self.core.huaxia_parts(self.rows[1]), {voices["梆笛"]: "聲部梆笛", voices["曲笛"]: "聲部曲笛"})
        last = LastPublished.from_cell(self.rows_of(SHEET_PERFORMANCES)[self.rows[1]]["published"])
        self.assertEqual((set(last.voices), last.scores), ({voices["梆笛"], voices["曲笛"]}, {"": "總譜"}))
        self.assertIn("log1b", self.log_on_google())

    def test_the_second_edition_that_was_published_is_joined_as_well(self):
        """自己有兩個版本、發的是不在使用中的那一個（使用中的刪掉過又拿回來）：一個版本一個版本放好之後，華夏上的聲部也認得出是哪一個"""
        path = score_folder(os.path.join(self.folder, "使用者的檔案"), "大字", "01-望春風-梆笛.pdf")
        draft = read_as_one(self.core, [path])
        answer = self.core.view.question(draft.wanted, Choice(way=Way.EDITION, name="大字版", old_name="手抄本")).answer
        self.core.import_pieces([[draft.chosen(answer)]])
        self.core.remove_edition(self.core.view.piece(self.asked).edition_id)
        self.rows = (*self.rows[:1], *self.core.add_to_program(self.concert, [(self.asked, "")]))
        self.publish(1)
        self.core.take_back(self.core.thrown[0].mark)
        self.use_released()
        twin, = self.core.twins
        first = self.core.twin_question(twin, Choice(way=Way.EDITION, name="使用中的", old_name="譜庫的")).answer
        other = self.core.twin_question(twin, Choice(way=Way.EDITION, name="另一個"), answers=[first]).answer
        self.core.settle_twin(twin.piece_id, first, others=[other])
        played = self.rows_of(SHEET_PERFORMANCES)[self.rows[1]]
        voices = {voice.part_id for voice in self.core.view.piece(played["piece_id"], edition_id=played["edition_id"]).voices}
        self.assertEqual(self.core.view.piece(played["piece_id"], edition_id=played["edition_id"]).edition, "另一個")
        self.assertEqual(set(self.core.huaxia_parts(self.rows[1])), voices)
        self.assertEqual(set(LastPublished.from_cell(played["published"]).voices), voices)

    def test_one_published_after_it_arrived_stays_when_it_is_undone(self):
        """放進來之後才發的：譜在華夏上了，復原不會把那一首帶走，它借給過誰也留著；其他的照樣拿回去"""
        self.import_files("夜來香", "01-夜來香-梆笛.pdf")
        loan = self.core.lend(self.plain, self.core.view.piece(self.plain).edition_id, "市立國樂團", "2026-09-03", "1 份")
        self.use_released()
        self.publish(0)
        self.core.undo()
        self.assertIn(self.rows[0], self.rows_of(SHEET_PERFORMANCES))
        self.assertIn(self.plain, self.rows_of(SHEET_PIECES))
        self.assertIn(loan, self.rows_of(SHEET_LOANS))
        self.assertNotIn("夜來香", self.titles())
        self.assertEqual(self.core.arrivals.waiting.pieces, 1)
        self.core.bring_waiting()
        self.assertEqual(self.core.arrivals.waiting, Counted())
        self.assertEqual(self.titles().count("將進酒"), 1)


if __name__ == "__main__":
    unittest.main()
