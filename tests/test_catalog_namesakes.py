# -*- coding: utf-8 -*-
"""
匯入時譜庫已有同名的：什麼時候問、問什麼、照選的放好之後譜庫是什麼樣子；整套樂章與先建好的曲目
"""
import os
import sys
import unittest
from dataclasses import replace
from typing import Optional, Tuple

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from core.catalog_constants import SHEET_EDITIONS, SHEET_MOVEMENTS, SHEET_PARTS, SHEET_PIECES
from core.catalog_import import PieceExists, PieceImport, VoiceImport, changes_of
from core.catalog_namesakes import Answer, Asks, Choice, Lacks, Wanted, Way
from core.catalog_rows import numbered_records
from core.constants import LOCALE_EN
from core.import_draft import About, ImportBatch
from core.instrument_edits import InstrumentField
from core.models import Headcount
from core.piece_info import InfoField
from core.voice_edits import NotThere
from services.catalog_core import CatalogCore
from tests.catalog_core_case import CoreTestCase, GoogleCoreTestCase
from tests.synthetic_pdfs import numbered_pdf


class NamesakeCase(CoreTestCase):
    """匯入，照選的放好"""

    def setUp(self):
        super().setUp()
        self.core = self.open()

    def batch(self, name: str, *files: str) -> ImportBatch:
        """讀進一個資料夾：剛好一批"""
        batch, = self.core.read_batches([self.folder(name, *files)]).batches
        return batch

    def asked(self, batch: ImportBatch):
        """現在問什麼"""
        about = batch.drafts[0]
        return self.core.view.question(about.wanted, about.about.choice)

    def put(self, batch: ImportBatch, choice: Optional[Choice] = None, composer: str = "", arranger: str = ""):
        """選好之後放進去"""
        draft = batch.drafts[0]
        draft.composer, draft.about.arranger = composer or draft.composer, arranger
        draft.about.choice = choice or draft.about.choice
        return self.core.import_pieces([batch.chosen(self.asked(batch).answer)])[0]

    def sheet(self, piece_id: str, movement_id: str = "", core: Optional[CatalogCore] = None) -> list:
        """使用中版本的（聲部，譜在使用者的哪個資料夾）；總譜是空字串，缺譜是 None"""
        piece = (core or self.core).view.piece(piece_id, movement_id)
        rows = ([] if not piece.score.has_score else [piece.score]) + list(piece.voices)
        return [(row.name, self.source(row) if row.md5 else None) for row in rows]

    def source(self, row) -> str:
        """一份譜的內容跟使用者的哪一份一樣：「資料夾/檔名」"""
        content = self.content(self.core, row)
        for folder, _inside, names in os.walk(self.outside):
            for name in names:
                with open(os.path.join(folder, name), "rb") as f:
                    if f.read() == content:
                        return os.path.relpath(os.path.join(folder, name), self.outside).replace(os.sep, "/")
        return "?"


class TestWhatIsAsked(NamesakeCase):
    """什麼時候問、問什麼"""

    def test_nothing_is_asked_about_a_new_title(self):
        self.put(self.batch("漁舟唱晚", "漁舟唱晚-高胡.pdf"))
        batch = self.batch("漁舟唱晚新編", "漁舟唱晚新編-高胡.pdf")
        asked = self.asked(batch)
        self.assertEqual((asked.asks, asked.pieces, asked.answer), (Asks.NOTHING, (), None))
        alike, = self.core.view.alike_pieces(Wanted("漁舟唱晚新編"))
        self.assertEqual((alike.piece.piece.title, alike.is_same_title), ("漁舟唱晚", False), "差一點的只提示")
        self.put(batch)
        self.assertEqual([entry.title for entry in self.core.view.pieces], ["漁舟唱晚", "漁舟唱晚新編"])

    def test_the_same_title_with_scores_is_always_asked_and_nothing_is_picked(self):
        self.put(self.batch("望春風", "望春風-梆笛.pdf"), composer="鄧雨賢")
        batch = self.batch("新的", "望春風-梆笛.pdf")
        for composer in ("", "鄧雨賢", "別人"):
            batch.drafts[0].composer = composer
            asked = self.asked(batch)
            self.assertEqual((asked.asks, asked.answer, asked.lacks), (Asks.WAY, None, Lacks.CHOICE), composer)
        batch.drafts[0].composer = ""
        with self.assertRaises(PieceExists):
            self.core.import_pieces([batch.chosen()])

    def test_two_composers_which_one_is_asked_first(self):
        """盧亮輝與彭修文的《四季》"""
        for number, composer in enumerate(("盧亮輝", "彭修文")):
            self.core.import_piece(replace(self.batch(f"四季{number}", "四季-梆笛.pdf").drafts[0].chosen(), title="四季", composer=composer))
        batch = self.batch("四季", "春/梆笛.pdf")
        batch.drafts[0].title, batch.drafts[0].movement = "四季", "春"
        asked = self.asked(batch)
        self.assertEqual((asked.asks, [each.composer for each in asked.pieces], asked.answer), (Asks.WHICH, ["盧亮輝", "彭修文"], None))
        batch.drafts[0].about.pick(Choice(piece_id=asked.pieces[1].piece.id), "彭修文")
        asked = self.asked(batch)
        self.assertEqual((asked.asks, [each.composer for each in asked.pieces], asked.answer), (Asks.WAY, ["彭修文"], None))
        batch.drafts[0].composer = "盧亮輝"
        self.assertEqual([each.composer for each in self.asked(batch).pieces], ["盧亮輝"], "寫了作曲家就知道是哪一位的，選過的不算")
        batch.drafts[0].composer = ""
        batch.drafts[0].about.choice = Choice(piece_id="")
        self.assertEqual((self.asked(batch).asks, self.asked(batch).lacks), (Asks.WHICH, Lacks.WHOSE))
        batch.drafts[0].composer = "維瓦第"
        batch.drafts[0].about.choice = Choice(piece_id="", way=Way.NAMESAKE)
        self.assertEqual(self.asked(batch).answer.way, Way.NAMESAKE)

    def test_a_choice_is_kept_while_it_is_still_the_same_piece(self):
        """先選再填作曲家：打完是那一位就還算數，版本的名稱一直留著；變成別首的不算"""
        for composer in ("鄧雨賢", "別人"):
            self.core.import_piece(replace(self.batch(composer, "望春風-梆笛.pdf").drafts[0].chosen(), composer=composer))
        batch = self.batch("新的", "望春風-梆笛.pdf")
        about, first = batch.drafts[0].about, self.asked(batch).pieces[0].piece.id
        about.pick(Choice(piece_id=first), "鄧雨賢")
        about.pick(Choice(first, Way.EDITION))
        about.choice = replace(about.choice, name="社團打的", old_name="手抄譜")
        for typed, is_kept in (("鄧", False), ("鄧雨", False), ("鄧雨賢", True), ("別人", False), ("鄧雨賢", True)):
            batch.drafts[0].composer = typed
            with self.subTest(typed=typed):
                self.assertEqual(self.asked(batch).answer is not None, is_kept)
                self.assertEqual((about.choice.name, about.choice.old_name), ("社團打的", "手抄譜"))

    def test_what_was_typed_for_another_choice_is_not_written(self):
        """選了「只是同名」打過編曲者與作曲家，反悔選「換成修正過的」：都不寫進譜庫原本那一首"""
        first = self.core.import_piece(self.batch("舊的", "望春風-梆笛.pdf").drafts[0].chosen())
        batch = self.batch("新的", "望春風-梆笛.pdf")
        about = batch.drafts[0].about
        about.pick(Choice("", Way.NAMESAKE))
        about.write_composer("別人")
        about.arranger = "關迺忠"
        about.pick(Choice(first, Way.REPLACE, self.core.view.piece(first).edition_id))
        self.assertEqual((about.composer, about.arranger), ("", ""), "看不到的格收起來")
        self.put(batch)
        row, = self.core._state.rows[SHEET_PIECES].values()
        self.assertEqual((row["composer_id"], row["arranger"]), ("", ""))
        about.pick(Choice("", Way.NAMESAKE))
        self.assertEqual((about.composer, about.arranger), ("別人", "關迺忠"), "選回來還在")

    def test_a_composer_filled_in_by_choosing_goes_away_with_the_title(self):
        about = About("四季")
        about.pick(Choice("p2"), "彭修文")
        self.assertEqual(about.composer, "彭修文")
        about.rename("春天")
        self.assertEqual((about.composer, about.choice), ("", Choice()))
        about.write_composer("盧亮輝")
        about.pick(Choice("p3"), "別人")
        about.rename("夏天")
        self.assertEqual(about.composer, "盧亮輝", "人自己打的留著")

    def test_a_chosen_piece_is_known_by_its_number(self):
        """選好之後別處改了它的曲名：還是它；刪掉了就要再選一次，不會變成匯入新的一首"""
        first = self.core.import_piece(self.batch("舊的", "望春風-梆笛.pdf").drafts[0].chosen())
        batch = self.batch("新的", "望春風-梆笛.pdf")
        batch.drafts[0].about.pick(Choice(first, Way.REPLACE, self.core.view.piece(first).edition_id))
        self.core.set_info(first, "", "", InfoField.TITLE, "望春風（新編）")
        asked = self.asked(batch)
        self.assertEqual((asked.asks, asked.pieces[0].piece.title, asked.answer.piece_id), (Asks.WAY, "望春風（新編）", first))
        self.assertEqual(self.put(batch).piece_id, first)
        self.core.remove_piece(first)
        asked = self.asked(batch)
        self.assertEqual((asked.asks, asked.lacks, asked.answer), (Asks.GONE, Lacks.GONE, None))
        batch.drafts[0].about.pick(Choice(""))
        self.assertEqual((self.asked(batch).asks, self.asked(batch).answer), (Asks.NOTHING, None), "說了當成新的一首")

    def test_the_form_belongs_to_the_title(self):
        """「春天組曲」與《春天》組曲是同一首，兩邊怎麼寫都要問"""
        whole = self.core.import_piece(replace(self.batch("甲", "春天組曲-梆笛.pdf").drafts[0].chosen(), title="春天組曲"))
        for title, form in (("春天", "組曲"), ("春天組曲", "")):
            asked = self.core.view.question(Wanted(title, form=form))
            self.assertEqual((asked.asks, [each.piece.id for each in asked.pieces]), (Asks.WAY, [whole]))
        self.assertIs(self.core.view.question(Wanted("春天")).asks, Asks.NOTHING)
        suite = self.batch("春天組曲", "Ⅰ 杜鵑花開/梆笛.pdf", "Ⅱ 採茶/梆笛.pdf")
        self.put(suite, Choice(whole, Way.EDITION, "", "整套的", "合起來的"))
        row, = self.core._state.rows[SHEET_PIECES].values()
        self.assertEqual((row["title"], row["form"]), ("春天組曲", ""), "已經連著寫了，體裁不再補一次")

    def test_a_suite_written_with_its_form_is_the_same_piece(self):
        """「春天組曲」就是《春天》組曲"""
        batch = self.batch("春天組曲", "Ⅰ 杜鵑花開/梆笛.pdf", "Ⅱ 採茶/梆笛.pdf")
        self.assertEqual((batch.drafts[0].title, batch.is_suite), ("春天", True))
        self.put(batch)
        self.assertEqual(self.core._state.rows[SHEET_PIECES][self.core.view.pieces[0].id]["form"], "組曲")
        again = self.batch("新的", "春天組曲-梆笛.pdf")
        self.assertEqual((again.drafts[0].title, self.asked(again).asks), ("春天組曲", Asks.WAY))


class TestFillingAPieceWithoutScores(NamesakeCase):
    """先建好、還沒有譜的"""

    def test_scores_go_straight_in(self):
        piece_id = self.core.create_piece("彝族舞曲", "王惠然")
        self.core.use_preset(piece_id, "", ("梆笛", "琵琶", "二胡 I"))
        batch = self.batch("彝族舞曲", "00-彝族舞曲-總譜.pdf", "01-彝族舞曲-琵琶.pdf", "02-彝族舞曲-二胡I.pdf", "03-彝族舞曲-中胡.pdf")
        self.assertEqual((self.asked(batch).asks, self.asked(batch).answer.way), (Asks.NOTHING, Way.FILL))
        self.assertEqual(self.put(batch).piece_id, piece_id)
        self.assertEqual([entry.composer for entry in self.core.view.pieces], ["王惠然"])
        self.assertEqual(self.sheet(piece_id), [
            ("", "彝族舞曲/00-彝族舞曲-總譜.pdf"), ("梆笛", None), ("琵琶", "彝族舞曲/01-彝族舞曲-琵琶.pdf"),
            ("二胡 I", "彝族舞曲/02-彝族舞曲-二胡I.pdf"), ("中胡", "彝族舞曲/03-彝族舞曲-中胡.pdf"),
        ])

    def test_another_composers_piece_is_not_filled(self):
        self.core.create_piece("四季", "彭修文")
        self.put(self.batch("四季", "四季-梆笛.pdf"), composer="盧亮輝")
        self.assertEqual([(entry.composer, entry.missing) for entry in self.core.view.pieces], [("彭修文", 0), ("盧亮輝", 1)])

    def test_what_was_unknown_is_written_down(self):
        piece_id = self.core.create_piece("望春風")
        self.put(self.batch("望春風", "望春風-梆笛.pdf"), composer="鄧雨賢")
        self.assertEqual([(entry.id, entry.composer) for entry in self.core.view.pieces], [(piece_id, "鄧雨賢")])

    def test_creating_one_that_cannot_be_told_apart_is_refused(self):
        self.core.create_piece("四季", "彭修文")
        for title, composer in (("四季", ""), (" 四季 ", "彭修文")):
            with self.assertRaises(PieceExists):
                self.core.create_piece(title, composer)
        self.core.create_piece("四季", "盧亮輝")
        self.core.create_piece("四季", "彭修文", "關迺忠")
        self.assertEqual(len(self.core.view.pieces), 3)
        with self.assertRaises(ValueError):
            self.core.create_piece(" ")

    def test_scores_arriving_after_it_was_decided_are_not_covered(self):
        """決定直接放進去之後，別處先放了譜"""
        self.core.create_piece("望春風")
        batch = self.batch("新的", "望春風-梆笛.pdf")
        answer = self.asked(batch).answer
        self.put(self.batch("先來的", "望春風-梆笛.pdf"))
        with self.assertRaises(PieceExists):
            self.core.import_pieces([batch.chosen(answer)])


class TestReplacing(NamesakeCase):
    """就是它，換成修正過的"""

    def setUp(self):
        super().setUp()
        self.piece_id = self.put(self.batch("舊的", "望春風-總譜.pdf", "望春風-梆笛.pdf", "望春風-二胡 I.pdf", "望春風-二胡 II.pdf")).piece_id
        self.edition = self.core.view.piece(self.piece_id).edition_id

    def test_new_scores_replace_and_the_rest_stays(self):
        """換掉的在以前的譜，多的加進樂器表，這次沒有的留著，都先說清楚"""
        before = self.core.view.piece(self.piece_id)
        batch = self.batch("新的", "望春風-二胡1.pdf", "望春風-梆笛.pdf", "望春風-琵琶.pdf")
        choice = Choice(way=Way.REPLACE, edition_id=self.edition)
        changes = changes_of(self.asked(batch).pieces[0], self.edition, batch.chosen(), self.core.view.book)
        self.assertEqual((changes.replaced, changes.added, changes.kept), (2, 1, ("", "二胡 II")))
        self.assertEqual(self.put(batch, choice).piece_id, self.piece_id)
        self.assertEqual(self.sheet(self.piece_id), [
            ("", "舊的/望春風-總譜.pdf"), ("梆笛", "新的/望春風-梆笛.pdf"), ("琵琶", "新的/望春風-琵琶.pdf"),
            ("二胡 I", "新的/望春風-二胡1.pdf"), ("二胡 II", "舊的/望春風-二胡 II.pdf"),
        ])
        self.assertEqual({entry.name for entry in self.core.thrown}, {"梆笛", "二胡 I"})
        old, = self.core.old_scores(before.voices[0].part_id)
        self.assertEqual(self.source(replace(before.voices[0], md5=old.scores[0].md5)), "舊的/望春風-梆笛.pdf")
        self.core.undo()
        self.assertEqual(self.core.view.piece(self.piece_id), before)

    def test_the_same_instrument_written_another_way_is_the_same_voice(self):
        """譜庫裡是以前的寫法、檔名是社團自己加的寫法，都是同一種樂器：換掉那一列，不多出一列；留著的寫成現在選的語言"""
        def as_before(edits):
            """這一版之前就在譜庫裡的寫法"""
            for row, record in numbered_records(edits.tables[SHEET_PARTS], SHEET_PARTS):
                if record["instrument_name"] == "二胡 I":
                    edits.set(SHEET_PARTS, row, "instrument_name", "erhu1")
        self.core._change(as_before)
        self.core.set_instrument(self.core.view.book.instrument_of("梆笛"), InstrumentField.ALIASES, "小笛")
        self.core.set_voice_language(LOCALE_EN)
        batch = self.batch("新的", "望春風-小笛.pdf", "望春風-二胡 I.pdf")
        changes = changes_of(self.asked(batch).pieces[0], self.edition, batch.chosen(), self.core.view.book)
        self.assertEqual((changes.replaced, changes.added, changes.kept), (2, 0, ("", "Erhu II")))
        self.put(batch, Choice(way=Way.REPLACE, edition_id=self.edition))
        self.assertEqual(self.sheet(self.piece_id)[1:], [
            ("Bangdi", "新的/望春風-小笛.pdf"), ("Erhu I", "新的/望春風-二胡 I.pdf"), ("Erhu II", "舊的/望春風-二胡 II.pdf"),
        ])

    def test_a_missing_score_is_added_not_replaced(self):
        """缺譜的、沒有總譜的算多的"""
        self.core.drop_score(self.core.view.piece(self.piece_id).voices[0].part_id)
        self.core.drop_score(self.core.view.piece(self.piece_id).score.part_id)
        batch = self.batch("新的", "望春風-總譜.pdf", "望春風-梆笛.pdf", "望春風-二胡 I.pdf")
        changes = changes_of(self.asked(batch).pieces[0], self.edition, batch.chosen(), self.core.view.book)
        self.assertEqual((changes.replaced, changes.added, changes.kept), (1, 2, ("二胡 II",)))

    def test_a_broken_file_does_not_take_the_old_score_away(self):
        batch = self.batch("新的", "望春風-梆笛.pdf", "望春風-二胡 I.pdf")
        with open(os.path.join(self.outside, "新的", "望春風-梆笛.pdf"), "wb") as f:
            f.write(b"broken")
        batch, = self.core.read_batches([os.path.join(self.outside, "新的")]).batches
        self.put(batch, Choice(way=Way.REPLACE, edition_id=self.edition))
        self.assertEqual(self.sheet(self.piece_id)[1:3], [("梆笛", "舊的/望春風-梆笛.pdf"), ("二胡 I", "新的/望春風-二胡 I.pdf")])

    def test_repeated_voices_are_paired_in_order(self):
        """兩份「二胡 I」換兩份「二胡 I」，不會都換到同一列"""
        voices = [VoiceImport("琵琶", os.path.join(self.folder(name, "琵琶.pdf"), "琵琶.pdf")) for name in ("甲", "乙", "丙", "丁")]
        self.core.import_piece(PieceImport("月兒高", "", "", tuple(voices[:2])))
        piece = self.core.view.pieces[1]
        chosen = PieceImport("月兒高", "", "", tuple(voices[2:]))
        answer = replace(self.core.view.question(self.batch("月兒高", "月兒高-琵琶.pdf").drafts[0].wanted, Choice(
            way=Way.REPLACE, edition_id=self.core.view.piece(piece.id).edition_id)).answer)
        self.core.import_piece(replace(chosen, answer=answer))
        self.assertEqual(self.sheet(piece.id), [("琵琶", "丙/琵琶.pdf"), ("琵琶", "丁/琵琶.pdf")])

    def test_a_combined_score_replaces_the_one_with_the_same_name(self):
        """分成上下兩份的合併譜，只補下半：換掉的是下半，檔名對不上的當成多的，不會換掉別份"""
        halves = PieceImport("春江花月夜", "", "", (), combined=self.halves("舊", "上半.pdf", "下半.pdf"))
        piece_id = self.core.import_piece(halves)
        edition = self.core.view.piece(piece_id).edition_id
        answer = Answer(Way.REPLACE, piece_id, edition)
        new = PieceImport("春江花月夜", "", "", (), combined=self.halves("新", "下半.PDF", "附錄.pdf"), answer=answer)
        changes = changes_of(self.core.view.question(Wanted("春江花月夜")).pieces[0], edition, [new], self.core.view.book)
        self.assertEqual((changes.combined, changes.more_combined, changes.is_cut_first), (("下半.PDF",), 1, False))
        self.core.import_piece(new)
        shown = self.core.view.piece(piece_id).combined
        self.assertEqual(sorted(self.source(each) for each in shown), ["新/下半.PDF", "新/附錄.pdf", "舊/上半.pdf"])

    def test_a_combined_score_for_a_piece_already_cut(self):
        """已經切好的：原本的每一份都留著，切好才換"""
        batch = PieceImport("望春風", "", "", (), combined=self.halves("新", "分譜.pdf"))
        changes = changes_of(self.core.view.question(Wanted("望春風")).pieces[0], self.edition, [batch], self.core.view.book)
        self.assertEqual((changes.replaced, changes.combined, changes.more_combined, changes.is_cut_first), (0, (), 1, True))

    def halves(self, folder: str, *files: str) -> Tuple[str, ...]:
        """一個資料夾裡的幾份 PDF 各在哪裡"""
        inside = self.folder(folder, *files)
        return tuple(os.path.join(inside, file) for file in files)

    def test_the_piece_is_gone(self):
        batch = self.batch("新的", "望春風-梆笛.pdf")
        batch.drafts[0].about.pick(Choice(self.piece_id, Way.REPLACE, self.edition))
        answer = self.asked(batch).answer
        self.core.remove_piece(self.piece_id)
        with self.assertRaises(NotThere):
            self.core.import_pieces([batch.chosen(answer)])
        self.assertEqual((self.asked(batch).asks, self.asked(batch).answer), (Asks.GONE, None), "要再選一次")


class TestAnotherEditionOrPiece(NamesakeCase):
    """另一個版本、只是同名"""

    def setUp(self):
        super().setUp()
        self.piece_id = self.put(self.batch("舊的", "望春風-梆笛.pdf"), composer="鄧雨賢").piece_id
        self.new = self.batch("新的", "望春風-梆笛.pdf", "望春風-二胡.pdf")

    def editions(self) -> list:
        """這一首的（版本名稱，有幾份譜）"""
        return [
            (edition["edition_label"], sum(part["edition_id"] == edition_id for part in self.core._state.rows["分譜"].values()))
            for edition_id, edition in self.core._state.rows[SHEET_EDITIONS].items() if edition["piece_id"] == self.piece_id
        ]

    def test_both_editions_need_a_name(self):
        for name, old_name, lacks in (
            ("", "", Lacks.NAME), ("社團打的", "", Lacks.NAME), ("", "手抄譜", Lacks.NAME), ("手抄譜", " 手抄譜", Lacks.SAME_NAME),
            ("社團打的", "手抄譜", Lacks.NOTHING),
        ):
            self.new.drafts[0].about.choice = Choice(way=Way.EDITION, name=name, old_name=old_name)
            asked = self.asked(self.new)
            self.assertEqual((asked.lacks, asked.answer is None), (lacks, lacks is not Lacks.NOTHING), (name, old_name))
        self.put(self.new)
        self.assertEqual(self.editions(), [("手抄譜", 1), ("社團打的", 2)])
        self.assertEqual(self.sheet(self.piece_id), [("梆笛", "舊的/望春風-梆笛.pdf")], "使用中的仍是原本的")

    def test_the_old_name_is_asked_only_once(self):
        self.put(self.new, Choice(way=Way.EDITION, name="社團打的", old_name="手抄譜"))
        third = self.batch("第三份", "望春風-梆笛.pdf")
        third.drafts[0].about.choice = Choice(way=Way.EDITION, name="社團打的")
        self.assertEqual(self.asked(third).lacks, Lacks.SAME_NAME)
        self.assertIsNone(self.asked(third).pieces[0].unnamed)
        self.put(third, Choice(way=Way.EDITION, name="出版的"))
        self.assertEqual([name for name, _count in self.editions()], ["手抄譜", "社團打的", "出版的"])

    def test_only_the_same_title(self):
        """作曲家或編曲者至少寫一個，而且分得出來"""
        draft = self.new.drafts[0]
        for composer, arranger, lacks in (
            ("", "", Lacks.WHOSE), ("鄧雨賢", "", Lacks.SAME_PIECE), ("鄧雨賢", "關迺忠", Lacks.NOTHING), ("別人", "", Lacks.NOTHING),
            ("", "關迺忠", Lacks.NOTHING),
        ):
            draft.about.choice = Choice(way=Way.NAMESAKE)
            draft.composer, draft.about.arranger = composer, arranger
            self.assertEqual(self.asked(self.new).lacks, lacks, (composer, arranger))
        self.put(self.new, composer="鄧雨賢", arranger="關迺忠")
        self.assertEqual([(entry.title, entry.composer) for entry in self.core.view.pieces], [("望春風", "鄧雨賢")] * 2)
        self.assertEqual(self.sheet(self.piece_id), [("梆笛", "舊的/望春風-梆笛.pdf")])


class TestSuites(NamesakeCase):
    """整套樂章"""

    SEASONS = ("冬/梆笛.pdf", "春/梆笛.pdf", "春/二胡.pdf", "秋/梆笛.pdf", "夏/梆笛.pdf")

    def names(self, piece_id: str) -> list:
        """樂章的（編號，名稱）"""
        entry = next(entry for entry in self.core.view.pieces if entry.id == piece_id)
        return [(each.number, each.name) for each in entry.movements]

    def test_a_new_suite_is_one_piece_and_one_step(self):
        self.put(self.batch("望春風", "望春風-梆笛.pdf"))
        before = self.core.view.pieces
        batch = self.batch("四季", *self.SEASONS, "四季-總譜.pdf")
        self.assertEqual([draft.full_title for draft in batch.drafts], ["四季", "四季 Ⅰ 春", "四季 Ⅱ 夏", "四季 Ⅲ 秋", "四季 Ⅳ 冬"])
        batch.drafts[2].composer = "盧亮輝"
        self.assertEqual({draft.composer for draft in batch.drafts}, {"盧亮輝"}, "作曲家填一次整套都填")
        placed = self.put(batch)
        self.assertEqual(self.names(placed.piece_id), [("Ⅰ", "春"), ("Ⅱ", "夏"), ("Ⅲ", "秋"), ("Ⅳ", "冬")])
        self.assertEqual(self.sheet(placed.piece_id, placed.movement_ids[1]), [("梆笛", "四季/春/梆笛.pdf"), ("二胡", "四季/春/二胡.pdf")])
        self.assertEqual(self.sheet(placed.piece_id, placed.movement_ids[4]), [("梆笛", "四季/冬/梆笛.pdf")])
        self.core.undo()
        self.assertEqual(self.core.view.pieces, before)
        self.core.redo()
        self.assertEqual(len(self.names(placed.piece_id)), 4)
        self.assertEqual(self.shown(self.open()), self.shown(self.core))

    def test_one_answer_for_the_whole_suite(self):
        """譜庫裡彭修文的《四季》有三個樂章，樂章取了自己的名字：選一次換成修正過的，對得上的換，沒有的加"""
        first = self.batch("彭修文", "夏之夜/梆笛.pdf", "春之晨/梆笛.pdf", "春之晨/琵琶.pdf")
        first.drafts[0].title = "四季"
        piece_id = self.put(first, composer="彭修文").piece_id
        batch = self.batch("四季", *self.SEASONS)
        edition = self.core.view.piece(piece_id).edition_id
        changes = changes_of(self.asked(batch).pieces[0], edition, batch.chosen(), self.core.view.book)
        self.assertEqual((changes.replaced, changes.added, changes.kept), (2, 3, ("琵琶",)))
        steps = len(self.core._state.steps)
        placed = self.put(batch, Choice(way=Way.REPLACE, edition_id=edition))
        self.assertEqual(len(self.core._state.steps), steps + 1)
        self.assertEqual(self.names(piece_id), [("Ⅰ", "春之晨"), ("Ⅱ", "夏之夜"), ("Ⅲ", "秋"), ("Ⅳ", "冬")])
        self.assertEqual(self.sheet(piece_id, placed.movement_ids[0]), [
            ("梆笛", "四季/春/梆笛.pdf"), ("琵琶", "彭修文/春之晨/琵琶.pdf"), ("二胡", "四季/春/二胡.pdf"),
        ])

    def test_a_suite_as_another_edition_shares_the_movements(self):
        piece_id = self.put(self.batch("四季", *self.SEASONS)).piece_id
        placed = self.put(self.batch("四季", *self.SEASONS), Choice(way=Way.EDITION, name="新打的", old_name="手抄譜"))
        self.assertEqual((placed.piece_id, len(self.names(piece_id))), (piece_id, 4))
        parts = self.core._state.rows["分譜"].values()
        self.assertEqual(sum(part["edition_id"] == placed.edition_id for part in parts), 5)

    def test_taken_as_separate_pieces(self):
        """不是同一套：各自一首，樂章空著；再當成一套就回來"""
        batch = self.batch("四季", *self.SEASONS)
        batch.drafts[0].composer = "盧亮輝"
        batch.set_suite(False)
        self.assertEqual([(draft.title, draft.movement, draft.composer) for draft in batch.drafts][:2], [("春", "", "盧亮輝"), ("夏", "", "盧亮輝")])
        batch.set_suite(True)
        self.assertEqual([draft.full_title for draft in batch.drafts][:2], ["四季 Ⅰ 春", "四季 Ⅱ 夏"])

    def test_numbered_folders_are_a_suite_only_when_told_or_when_the_files_agree(self):
        """「01 望春風」「02 月兒高」是節目單的先後；每個資料夾的檔名都寫同一首的才是一套"""
        apart = self.batch("音樂會", "01 望春風/望春風-梆笛.pdf", "02 月兒高/月兒高-梆笛.pdf")
        self.assertEqual((apart.is_suite, [draft.title for draft in apart.drafts]), (False, ["望春風", "月兒高"]))
        suite = self.batch("下載", "1 杜鵑花開/春天-梆笛.pdf", "1 杜鵑花開/春天-二胡.pdf", "2 採茶/春天-梆笛.pdf", "2 採茶/春天-二胡.pdf")
        self.assertEqual((suite.is_suite, [draft.full_title for draft in suite.drafts]), (True, ["春天 Ⅰ 杜鵑花開", "春天 Ⅱ 採茶"]))

    def test_two_movements_with_the_same_number_are_only_mentioned(self):
        """編號一樣、名稱不同的照樣放得進去"""
        batch = self.batch("四季", "春/梆笛.pdf", "夏/梆笛.pdf")
        batch.drafts[1].movement = "Ⅰ 夏之夜"
        self.assertEqual((batch.ready, batch.repeats_a_movement, batch.repeated_number), (True, False, "Ⅰ"))
        placed = self.put(batch)
        self.assertEqual(len(set(placed.movement_ids)), 2)

    def test_two_drafts_for_one_movement_are_not_ready(self):
        batch = self.batch("四季", *self.SEASONS)
        self.assertTrue(batch.ready)
        batch.drafts[1].movement = "第一樂章 春"
        self.assertTrue(batch.repeats_a_movement)
        self.assertFalse(batch.ready)

    def test_a_movement_added_between_others_lands_in_its_place(self):
        """原本照編號排的，新的插在該在的地方；人排過先後的，接在最後"""
        first = self.batch("四季", "春/梆笛.pdf", "秋/梆笛.pdf")
        piece_id = self.put(first).piece_id
        later = self.batch("補", "第二樂章/梆笛.pdf")
        later.drafts[0].title = "四季"
        self.put(later, Choice(way=Way.REPLACE, edition_id=self.core.view.piece(piece_id).edition_id))
        self.assertEqual([number for number, _name in self.names(piece_id)], ["Ⅰ", "Ⅱ", "Ⅲ"])


class TestKeptValues(NamesakeCase):
    """放進去的其他東西"""

    def test_headcounts_come_along_and_do_not_overwrite(self):
        """給轉入專案檔、併進別的譜庫用"""
        chosen = PieceImport("望春風", "", "", (VoiceImport("梆笛", "", Headcount(1, 2)), VoiceImport("二胡", "", Headcount(4))))
        piece_id = self.core.create_piece("望春風")
        self.core.use_preset(piece_id, "", ("梆笛", "二胡"))
        self.core.set_headcount(self.core.view.piece(piece_id).voices[0].part_id, Headcount(3))
        self.core.import_piece(chosen)
        self.assertEqual([voice.headcount for voice in self.core.view.piece(piece_id).voices], [Headcount(3), Headcount(4)])


class TestOnDrive(GoogleCoreTestCase):
    """換成修正過的，在 Drive 上是同一個檔的新版本"""

    def test_the_same_movement_added_on_two_computers_has_a_folder_each(self):
        """兩台離線各加了一個同名的樂章：後傳的那一台照名稱找得到前一台剛建好的資料夾，不能兩個樂章放在一起"""
        here, there = self.started("這台"), self.started("那台")
        piece_id = next(entry.id for entry in here.view.pieces if entry.title == "望春風")
        added = []
        for number, core in enumerate((here, there)):
            core._change(lambda edits: added.append(edits.add(SHEET_MOVEMENTS, {"piece_id": piece_id, "name": "春雨"})))
            core.put_score(piece_id, added[-1], "", numbered_pdf(os.path.join(self.temporary, f"{number}.pdf"), f"S{number}"))
        for _round in range(3):
            here.look()
            there.look()
            self.jobs.advance(120)
        folders = [
            self.google.drive.file(row["drive_file_id"]).parents for row in self.rows_of("分譜") if row["movement_id"] in added
        ]
        self.assertEqual(len(folders), 2)
        self.assertNotEqual(*folders)
        for core in (here, there):
            self.assert_same_as_google(core)

    def test_replacing_keeps_every_link(self):
        core = self.started()
        folder = self.folder("十二月", "正月/十二月-梆笛.pdf", "正月/十二月-總譜.pdf", "二月/十二月-梆笛.pdf")
        batch, = core.read_batches([folder]).batches
        placed, = core.import_pieces([batch.chosen()])
        self.jobs.advance(60)
        before = {row["id"]: (row["drive_file_id"], row["md5"]) for row in self.rows_of("分譜") if row["edition_id"] == placed.edition_id}
        self.assertTrue(all(file_id for file_id, _md5 in before.values()))
        batch, = core.read_batches([self.folder("十二月", "正月/十二月-梆笛.pdf", "正月/十二月-總譜.pdf", "二月/十二月-梆笛.pdf")]).batches
        batch.drafts[0].about.choice = Choice(way=Way.REPLACE, edition_id=placed.edition_id)
        answer = core.view.question(batch.drafts[0].wanted, batch.drafts[0].about.choice).answer
        core.import_pieces([batch.chosen(answer)])
        self.jobs.advance(60)
        after = {row["id"]: (row["drive_file_id"], row["md5"]) for row in self.rows_of("分譜") if row["edition_id"] == placed.edition_id}
        self.assertEqual({key: file_id for key, (file_id, _md5) in after.items()}, {key: file_id for key, (file_id, _md5) in before.items()})
        for key, (file_id, md5) in after.items():
            self.assertEqual(self.google.drive.file(file_id).md5, md5)
        self.assertEqual(core.status.unsent, 0)
        self.assert_trash_is_right()


if __name__ == "__main__":
    unittest.main()
