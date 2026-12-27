# -*- coding: utf-8 -*-
"""
譜庫核心的測試：不開畫面，把放著譜的資料夾匯入，看譜庫裡有什麼、這台電腦上的檔與關掉再開之後
"""
import json
import os
import shutil
import subprocess
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from core.catalog_import import PieceExists, PieceImport, VoiceImport
from core.catalog_namesakes import Asks, Wanted
from core.catalog_pages import CatalogContent, missing_text
from core.catalog_state import unpacked
from core.constants import LOCALE_ZH_TW
from core.import_draft import FileKind
from core.catalog_trouble import TroubleKind
from services.catalog_core import CatalogReadOnly
from services.watch import Progress, Stopped, Watch
from tests.catalog_core_case import CoreTestCase, read_as_one, score_folder
from tests.failing_writes import Crash, CrashingWrites, FailingWrites, FullDisk
from tests.stocked_catalog import Stocked, StockedMovement, stock
from tests.synthetic_pdfs import encrypted_pdf, file_digest


class TestLayers(unittest.TestCase):
    """核心沒有畫面"""

    def test_importing_the_core_does_not_load_qt(self):
        src = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src")
        code = (
            f"import sys; sys.path.insert(0, {src!r}); import services.catalog_core; "
            "print('PySide6' in sys.modules, 'ui' in sys.modules)"
        )
        result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
        self.assertEqual(result.stdout.strip(), "False False")


class TestImport(CoreTestCase):
    """匯入一首切好的譜"""

    def test_a_folder_becomes_a_piece_and_is_still_there_after_reopening(self):
        folder = self.folder("0312", "00-望春風-總譜.pdf", "01-望春風-梆笛.pdf", "02-望春風-高胡.pdf")
        core = self.open()
        self.assertEqual(self.shown(core), [])
        piece = self.import_into(core, folder)
        contents = []
        for name in sorted(os.listdir(folder)):
            with open(os.path.join(folder, name), "rb") as f:
                contents.append(f.read())
        expected = [("望春風", "", 0, [
            (0, "", "", contents[0]), (1, "梆笛", "吹管", contents[1]), (2, "高胡", "拉弦", contents[2]),
        ])]
        self.assertEqual(self.shown(core), expected)
        self.assertEqual(core.view.piece(piece).title, "望春風")
        self.assertEqual(self.shown(self.open()), expected)

    def test_a_folder_and_its_files_picked_one_by_one_are_read_the_same(self):
        folder = self.folder("望春風", "00-望春風-總譜.pdf", "01-望春風-梆笛.pdf", "筆記.txt")
        core = self.open()
        whole = read_as_one(core, [folder])
        picked = read_as_one(core, [os.path.join(folder, name) for name in os.listdir(folder)])
        self.assertEqual(whole.chosen(), picked.chosen())

    def test_what_is_not_a_pdf_is_counted(self):
        folder = self.folder(
            "望春風", "望春風-梆笛.PDF", "望春風-高胡.pdf", "望春風.sib", "封面.jpg", ".DS_Store", "._望春風-梆笛.pdf", "Thumbs.db",
        )
        found = self.open().read_batches([folder])
        self.assertEqual([file.name for file in found.batches[0].drafts[0].files], ["望春風-梆笛.PDF", "望春風-高胡.pdf"])
        self.assertEqual(found.skipped, 2)
        nothing = self.open().read_batches([self.folder("別的", "封面.jpg")])
        self.assertEqual((nothing.batches, nothing.skipped), ((), 1))

    def test_scores_in_folders_inside_belong_to_the_same_piece(self):
        folder = self.folder("望春風", "總譜/望春風總譜.pdf", "分譜/01 梆笛.pdf", "分譜/02 高胡.pdf")
        core = self.open()
        piece = self.imported(core, folder)
        self.assertEqual([voice.name for voice in piece.voices], ["梆笛", "高胡"])

    def test_a_folder_that_cannot_be_read_is_an_error(self):
        with self.assertRaises(OSError):
            read_as_one(self.open(), [os.path.join(self.outside, "沒有這個")]).chosen()

    def test_parts_follow_the_numbers_in_the_file_names(self):
        folder = self.folder("望春風", "1-高胡.pdf", "2-梆笛.pdf", "10-揚琴.pdf")
        core = self.open()
        piece = self.imported(core, folder)
        self.assertEqual([(voice.number, voice.name) for voice in piece.voices], [(1, "高胡"), (2, "梆笛"), (3, "揚琴")])

    def test_parts_without_numbers_follow_the_full_score(self):
        folder = self.folder("望春風", *(f"望春風-{name}.pdf" for name in (
            "低音提琴", "二胡 II", "二胡 I", "擊樂", "琵琶", "揚琴", "高音笙", "曲笛", "梆笛", "口白", "大提琴", "高胡",
        )))
        core = self.open()
        piece = self.imported(core, folder)
        self.assertEqual([(voice.section, voice.name) for voice in piece.voices], [
            ("吹管", "梆笛"), ("吹管", "曲笛"), ("吹管", "高音笙"), ("彈撥", "揚琴"), ("彈撥", "琵琶"), ("打擊", "擊樂"),
            ("拉弦", "高胡"), ("拉弦", "二胡 I"), ("拉弦", "二胡 II"), ("低音", "大提琴"), ("低音", "低音提琴"), ("", "口白"),
        ])

    def test_abbreviations_in_file_names_become_full_names(self):
        """英文、簡稱與拼音縮寫認得出是哪個聲部，寫成全名；認不得的照原樣"""
        folder = self.folder("秋決", *(f"秋決_{name}.pdf" for name in (
            "總譜", "b.di", "s.sheng", "高嗩1", "中嗩", "次中嗩", "箏", "erhu 2", "CELLO", "BASS", "TIMP", "打擊", "新笛1、2", "高笛", "口白",
        )))
        core = self.open()
        draft = read_as_one(core, [folder])
        self.assertEqual((draft.title, draft.unsure), ("秋決", 0))
        piece = self.imported(core, folder)
        self.assertEqual([voice.name for voice in piece.voices], [
            "梆笛", "新笛 I、II", "高笛", "高音笙", "高音嗩吶 I", "中音嗩吶", "次中音嗩吶", "古箏", "定音鼓", "擊樂", "二胡 II", "大提琴", "低音提琴", "口白",
        ])

    def test_file_names_that_are_only_abbreviations(self):
        """沒有曲名、只有縮寫的檔名：不當成曲名"""
        core = self.open()
        draft = read_as_one(core, [self.folder("望春風", "高嗩.pdf", "高笙.pdf", "b.di.pdf")])
        self.assertEqual((draft.title, [file.voice for file in draft.parts]), ("望春風", ["梆笛", "高音笙", "高音嗩吶"]))

    def test_a_western_orchestra_has_its_own_sections(self):
        folder = self.folder("Spring", *(f"Spring - {name}.pdf" for name in (
            "Violin II", "Violin I", "Cello", "Timpani", "Horn in F 1", "Clarinet in Bb", "Flute", "Harp",
        )))
        core = self.open()
        piece = self.imported(core, folder)
        self.assertEqual([(voice.section, voice.name) for voice in piece.voices], [
            ("木管", "長笛"), ("木管", "單簧管"), ("銅管", "法國號 I"), ("打擊", "定音鼓"), ("鍵盤", "豎琴"),
            ("弦樂", "小提琴 I"), ("弦樂", "小提琴 II"), ("弦樂", "大提琴"),
        ])

    def test_everything_guessed_wrong_can_be_changed(self):
        folder = self.folder("0312", "望春風-總譜.pdf", "望春風-總譜 修正.pdf", "望春風-高笙.pdf", "望春風-練習.pdf")
        core = self.open()
        draft = read_as_one(core, [folder])
        by_name = {file.name: file for file in draft.files}
        self.assertEqual(draft.score, by_name["望春風-總譜.pdf"])
        draft.set_kind(by_name["望春風-總譜 修正.pdf"], FileKind.SCORE)
        draft.set_kind(by_name["望春風-練習.pdf"], FileKind.SKIP)
        draft.rename(by_name["望春風-高笙.pdf"], " 高音笙 ")
        draft.title, draft.composer = " 望春風（新編） ", "鄧雨賢"
        core.import_piece(draft.chosen())
        with open(by_name["望春風-總譜 修正.pdf"].file.path, "rb") as score, open(by_name["望春風-高笙.pdf"].file.path, "rb") as part:
            rows = [(0, "", "", score.read()), (1, "高音笙", "吹管", part.read())]
        self.assertEqual(self.shown(self.open()), [("望春風（新編）", "鄧雨賢", 0, rows)])

    def test_a_part_whose_voice_is_unknown_is_imported_with_what_is_left_of_its_name(self):
        core = self.open()
        draft = read_as_one(core, [self.folder("望春風", "01.pdf", "02.pdf", "03 梆笛.pdf")])
        self.assertEqual([(file.voice, file.certain) for file in draft.parts], [("01", False), ("02", False), ("梆笛", True)])
        self.assertEqual((draft.unsure, draft.ready), (2, True))
        draft.rename(draft.parts[0], "曲笛")
        self.assertEqual(draft.unsure, 1)
        piece_id = core.import_piece(draft.chosen())
        self.assertEqual([voice.name for voice in core.view.piece(piece_id).voices], ["曲笛", "02", "梆笛"])

    def test_a_score_that_is_a_part_after_all_still_has_a_name(self):
        draft = read_as_one(self.open(), [self.folder("望春風", "望春風-總譜.pdf", "望春風-梆笛.pdf")])
        score = draft.score
        draft.set_kind(score, FileKind.PART)
        self.assertEqual((score.voice, draft.unsure, draft.score, draft.ready), ("總譜", 1, None, True))
        draft.title = "  "
        self.assertFalse(draft.ready)

    def test_the_same_voice_twice_is_pointed_out_and_both_are_kept(self):
        folder = self.folder("望春風", "1 二胡 I.pdf", "2 二胡1.pdf", "3 中胡.pdf")
        core = self.open()
        draft = read_as_one(core, [folder])
        self.assertEqual([file.name for file in draft.repeated], ["1 二胡 I.pdf", "2 二胡1.pdf"])
        piece_id = core.import_piece(draft.chosen())
        piece = core.view.piece(piece_id)
        self.assertEqual([voice.name for voice in piece.voices], ["二胡 I", "二胡 I", "中胡"])

    def broken(self, folder: str, *names: str):
        """放幾份打不開的 PDF"""
        for name in names:
            with open(os.path.join(folder, name), "wb") as f:
                f.write(b"not a pdf")

    def test_a_part_that_cannot_be_opened_is_missing_instead_of_forgotten(self):
        folder = self.folder("望春風", "01-望春風-梆笛.pdf")
        self.broken(folder, "00-望春風-總譜.pdf", "02-望春風-高胡.pdf", "03-望春風.pdf")
        encrypted_pdf(os.path.join(folder, "04-望春風-中胡.pdf"), 72)
        core = self.open()
        draft = read_as_one(core, [folder])
        self.assertEqual([(file.name, file.kind) for file in draft.files], [
            ("00-望春風-總譜.pdf", FileKind.SCORE), ("01-望春風-梆笛.pdf", FileKind.PART), ("02-望春風-高胡.pdf", FileKind.PART),
            ("04-望春風-中胡.pdf", FileKind.PART), ("03-望春風.pdf", FileKind.SKIP),
        ])
        self.assertEqual([file.file.defect and file.file.defect.value for file in draft.files], [
            "unreadable", None, "unreadable", "encrypted", "unreadable",
        ])
        self.assertEqual(draft.broken, 4)
        piece_id = core.import_piece(draft.chosen())
        piece = core.view.piece(piece_id)
        self.assertEqual([(voice.name, voice.missing) for voice in (piece.score, *piece.voices)], [
            ("", True), ("梆笛", False), ("高胡", True), ("中胡", True),
        ])

    def test_nothing_can_be_imported_when_no_file_can_be_opened(self):
        folder = self.folder("望春風")
        self.broken(folder, "望春風-梆笛.pdf")
        self.assertFalse(read_as_one(self.open(), [folder]).ready)

    def test_files_added_later_join_the_same_piece(self):
        core = self.open()
        folder = self.folder("望春風", "望春風-梆笛.pdf", "望春風-高笙.pdf", "望春風-二胡.pdf")
        draft = read_as_one(core, [folder])
        by_name = {file.name: file for file in draft.files}
        draft.title, draft.composer = "望春風（新編）", "鄧雨賢"
        draft.rename(by_name["望春風-高笙.pdf"], "高音笙")
        draft.set_kind(by_name["望春風-二胡.pdf"], FileKind.SKIP)
        added = draft.add(read_as_one(core, [folder, self.folder("總譜", "總譜.pdf", "望春風-中胡.pdf", "封面.jpg")]))
        self.assertEqual(added, 2)
        self.assertEqual((draft.title, draft.composer), ("望春風（新編）", "鄧雨賢"))
        self.assertEqual([(file.kind, file.voice) for file in draft.files], [
            (FileKind.SCORE, "總譜"), (FileKind.PART, "梆笛"), (FileKind.PART, "高音笙"), (FileKind.PART, "中胡"), (FileKind.SKIP, "二胡"),
        ])

    def test_a_second_score_does_not_replace_the_first(self):
        core = self.open()
        draft = read_as_one(core, [self.folder("望春風", "望春風-總譜.pdf", "望春風-梆笛.pdf")])
        first = draft.score
        draft.add(read_as_one(core, [self.folder("別處", "望春風-總譜修正.pdf")]))
        self.assertIs(draft.score, first)
        self.assertEqual([file.voice for file in draft.parts], ["梆笛", "總譜修正"])

    def test_a_good_copy_takes_the_place_of_the_one_that_cannot_be_opened(self):
        core = self.open()
        folder = self.folder("望春風", "望春風-梆笛.pdf")
        self.broken(folder, "望春風-總譜.pdf", "望春風-高胡.pdf", "望春風-中胡.pdf")
        draft = read_as_one(core, [folder])
        draft.rename(next(file for file in draft.files if file.voice == "中胡"), "二胡")
        score_folder(self.outside, "望春風", "望春風-中胡.pdf")  # 同一個位置換成好的
        draft.add(read_as_one(core, [
            os.path.join(folder, "望春風-中胡.pdf"), self.folder("重新匯出", "望春風-總譜.pdf", "望春風-高胡.pdf"),
        ]))
        self.assertEqual([(file.kind, file.voice, file.file.defect) for file in draft.files if file.kind is not FileKind.SKIP], [
            (FileKind.SCORE, "總譜", None), (FileKind.PART, "梆笛", None), (FileKind.PART, "高胡", None), (FileKind.PART, "二胡", None),
        ])

    @unittest.skipIf(os.path.normcase("A") == "a" or sys.platform == "darwin", "這個平台的檔名不分大小寫")
    def test_names_that_differ_only_in_case_are_different_files(self):
        folder = self.folder("Spring", "Flute.pdf", "flute.pdf")
        self.assertEqual(len(read_as_one(self.open(), [folder, os.path.join(folder, "flute.pdf")]).files), 2)

    def test_the_files_picked_are_not_touched(self):
        folder = self.folder("望春風", "00-望春風-總譜.pdf", "01-望春風-梆笛.pdf")
        for name in os.listdir(folder):
            os.utime(os.path.join(folder, name), (1_000_000_000, 1_000_000_000))
        before = {name: file_digest(os.path.join(folder, name)) for name in os.listdir(folder)}
        core = self.open()
        self.import_into(core, folder)
        self.assertEqual({name: file_digest(os.path.join(folder, name)) for name in os.listdir(folder)}, before)
        self.assertEqual({os.stat(os.path.join(folder, name)).st_mtime for name in before}, {1_000_000_000})
        kept = self.shown(core)
        shutil.rmtree(folder)
        self.assertEqual(self.shown(self.open()), kept)


class TestMissing(CoreTestCase):
    """缺譜：樂器表裡有、還沒有譜的聲部與總譜"""

    def test_voices_and_the_score_without_a_file_are_missing(self):
        folder = self.folder("望春風", "梆笛.pdf", "高胡.pdf")
        core = self.open()
        wind, string = (os.path.join(folder, name) for name in ("梆笛.pdf", "高胡.pdf"))
        whole = core.import_piece(PieceImport("望春風", "", "", (VoiceImport("梆笛", wind), VoiceImport("低音笙", ""), VoiceImport("高胡", string))))
        scored = core.import_piece(PieceImport("四季", "", wind, (VoiceImport("高胡", string),)))
        alone = core.import_piece(PieceImport("月兒高", "", wind, ()))
        for core in (core, self.open()):
            self.assertEqual([(entry.title, entry.missing) for entry in core.view.pieces], [("望春風", 2), ("四季", 0), ("月兒高", 0)])
            piece = core.view.piece(whole)
            self.assertTrue(piece.score.missing)
            self.assertEqual([(voice.number, voice.name, voice.missing) for voice in piece.voices], [
                (1, "梆笛", False), (2, "低音笙", True), (3, "高胡", False),
            ])
            self.assertEqual([core.view.piece(each).missing for each in (whole, scored, alone)], [2, 0, 0])


    def test_the_overview_page_counts_the_same_missing_scores(self):
        """重名的兩列都看：後面那一列缺譜也不漏報"""
        wind = os.path.join(self.folder("望春風", "梆笛.pdf"), "梆笛.pdf")
        core = self.open()
        core.import_piece(PieceImport("望春風", "", wind, (VoiceImport("二胡 I", wind), VoiceImport("二胡1", ""), VoiceImport("中胡", ""))))
        self.assertEqual(core.view.pieces[0].missing, 2)
        with open(os.path.join(self.catalog, "catalog.json"), encoding="utf-8") as f:
            content = CatalogContent(unpacked(json.load(f)).tables(), LOCALE_ZH_TW)
        edition = content.editions_of[content.pieces[0].id][0]
        self.assertEqual(missing_text(content.voices.places(edition.id), LOCALE_ZH_TW), "缺 2：二胡 I、中胡")


class TestMovements(CoreTestCase):
    """分樂章的曲目：清單上有每個樂章，打得開其中一個"""

    def setUp(self):
        super().setUp()
        stock(
            self.catalog, Stocked("望春風", "鄧雨賢", ("梆笛",)),
            Stocked("四季", "彭修文", movements=(
                StockedMovement("一", "春之晨", ("梆笛", "二胡"), ("二胡",)),
                StockedMovement("2", "夏之夜——太平山下不夜城", ("新笛", "琵琶", "高胡"), ("琵琶", "高胡")),
                StockedMovement("", "秋之歌"),
            ), composer_short="彭"),
        )
        self.view = self.open().view

    def test_the_list_knows_every_movement(self):
        whole, seasons = self.view.pieces
        self.assertEqual(whole.movements, ())
        self.assertEqual([(each.number, each.name) for each in seasons.movements], [
            ("Ⅰ", "春之晨"), ("Ⅱ", "夏之夜——太平山下不夜城"), ("", "秋之歌"),
        ])
        self.assertEqual((seasons.composer, seasons.composer_full, seasons.missing), ("彭", "彭修文", 3))
        self.assertEqual([each.missing for each in seasons.movements], [1, 2, 0])

    def test_opening_a_movement_shows_its_own_sheet(self):
        piece = self.view.pieces[1]
        first, second, third = (self.view.piece(piece.id, each.id) for each in piece.movements)
        self.assertEqual([voice.name for voice in first.voices], ["梆笛", "二胡"])
        self.assertEqual([voice.name for voice in second.voices], ["新笛", "琵琶", "高胡"])
        self.assertEqual((second.movement, second.missing), (piece.movements[1], 2))
        self.assertEqual((third.movement, third.voices, third.missing), (piece.movements[2], (), 0))

    def test_without_saying_which_the_first_movement_with_a_sheet_is_opened(self):
        whole, seasons = self.view.pieces
        self.assertIsNone(self.view.piece(whole.id).movement)
        self.assertEqual(self.view.piece(seasons.id).movement, seasons.movements[0])
        self.assertEqual(self.view.piece(seasons.id, "gone").movement, seasons.movements[0])


class TestSameTitle(CoreTestCase):
    """譜庫已經有同名的"""

    def test_a_piece_that_might_be_the_same_is_refused(self):
        core = self.open()
        folder = self.folder("四季", "四季-梆笛.pdf")
        draft = read_as_one(core, [folder])
        draft.composer = "盧亮輝"
        core.import_piece(draft.chosen())
        for composer in ("", "盧亮輝", " 盧亮輝"):
            with self.subTest(composer=composer):
                draft.composer = composer
                self.assertIs(core.view.question(Wanted(" 四季", composer)).asks, Asks.WAY)
                with self.assertRaises(PieceExists):
                    core.import_piece(draft.chosen())
        draft.composer = "彭修文"
        core.import_piece(draft.chosen())
        self.assertEqual([(entry.title, entry.composer) for entry in self.open().view.pieces], [("四季", "盧亮輝"), ("四季", "彭修文")])

    def test_pieces_by_the_same_composer_share_one_composer(self):
        core = self.open()
        for title in ("四季", "宮商角徵羽"):
            draft = read_as_one(core, [self.folder(title, f"{title}-梆笛.pdf")])
            draft.composer = "盧亮輝"
            core.import_piece(draft.chosen())
        with open(os.path.join(self.catalog, "catalog.json"), encoding="utf-8") as f:
            self.assertEqual(len(json.load(f)["rows"]["作曲家"]), 1)


class TestSaving(CoreTestCase):
    """寫進這台電腦：寫不進去、當掉、讀不出來"""

    def test_a_crash_at_any_point_leaves_the_old_catalog_or_the_new_one(self):
        first = self.folder("望春風", "00-望春風-總譜.pdf", "01-望春風-梆笛.pdf")
        second = self.folder("四季", "00-四季-總譜.pdf", "01-四季-高胡.pdf")
        core = self.open()
        self.import_into(core, first)
        old = self.shown(core)
        outcomes = []
        for step in range(1, 100):
            shutil.rmtree(self.catalog)
            self.import_into(self.open(), first)
            files = CrashingWrites(step)
            crashing = self.open(files)
            try:
                self.import_into(crashing, second)
            except Crash:
                pass
            again = self.open()
            reopened = self.shown(again)
            if not files.crashed:
                self.assertEqual(again.unfinished, ())
                break
            outcomes.append(len(reopened))
            with self.subTest(step=step):
                self.assertEqual(reopened[:1], old)
                self.assertEqual(again.unfinished, () if len(reopened) > 1 or step < 2 else ("四季",))
                self.assertEqual(self.open().unfinished, (), "說過一次就好")
                if len(reopened) > 1:
                    self.assertEqual([row[1:3] for row in reopened[1][3]], [("", ""), ("高胡", "拉弦")])
                    self.assertTrue(all(row[3] for row in reopened[1][3]))
                self.import_into(self.open(), self.folder("月兒高", "月兒高-琵琶.pdf"))
        self.assertEqual(len(reopened), 2)
        self.assertEqual(outcomes, sorted(outcomes))
        self.assertGreater(outcomes.count(1), 5)
        self.assertGreater(outcomes.count(2), 0)

    def test_a_crash_while_importing_several_names_each_of_them(self):
        """一次放好幾首時當掉：下次打開說得出是哪幾首"""
        core = self.open(CrashingWrites(4))
        suites = [[draft.chosen()] for title in ("四季", "月兒高", "彝族舞曲") for batch in core.read_batches(
            [self.folder(title, f"{title}-琵琶.pdf")]).batches for draft in batch.drafts]
        with self.assertRaises(Crash):
            core.import_pieces(suites)
        again = self.open()
        self.assertEqual((again.unfinished, self.shown(again)), (("四季", "月兒高", "彝族舞曲"), []))

    def test_stopping_an_import_puts_nothing_in(self):
        core, told = self.open(), []
        batch, = core.read_batches([self.folder("望春風", *(f"望春風-二胡 {number}.pdf" for number in range(1, 5)))]).batches
        with self.assertRaises(Stopped):
            core.import_pieces([batch.chosen()], Watch(lambda: len(told) == 2, told.append))
        self.assertEqual(told, [Progress(1, 4), Progress(2, 4)])
        self.assertEqual((self.shown(core), self.files_kept()), ([], []))
        self.assertEqual(self.open().unfinished, ())
        core.import_pieces([batch.chosen()])
        self.assertEqual(len(self.shown(core)), 1, "停下來之後照樣放得進去")

    def test_leftovers_of_a_crash_are_cleared(self):
        folder = self.folder("望春風", "00-望春風-總譜.pdf", "01-望春風-梆笛.pdf")
        with self.assertRaises(Crash):
            self.import_into(self.open(CrashingWrites(1)), folder)
        self.assertEqual(len(self.files_kept()), 1)
        self.open()
        self.assertEqual(self.files_kept(), [])

    def files_kept(self) -> list:
        """譜庫資料夾裡現在的檔"""
        return [name for _folder, _inside, names in os.walk(self.catalog) for name in names]

    def test_when_it_cannot_be_written_nothing_changes(self):
        folder = self.folder("望春風", "望春風-梆笛.pdf")
        core = self.open(FailingWrites(os.path.join(self.catalog, "catalog.json")))
        with self.assertRaises(OSError):
            self.import_into(core, folder)
        self.assertEqual(self.shown(core), [])
        self.assertEqual(self.shown(self.open()), [])

    def test_a_failed_import_leaves_no_scores_behind(self):
        first = self.folder("望春風", "望春風-梆笛.pdf")
        shared = os.path.join(first, "望春風-梆笛.pdf")
        core = self.open()
        self.import_into(core, first)
        kept = self.files_kept()
        new = os.path.join(self.folder("四季", "四季-高胡.pdf"), "四季-高胡.pdf")
        gone = os.path.join(self.outside, "沒有這份.pdf")
        for chosen, error in (
            (PieceImport("四季", "", new, (VoiceImport("梆笛", shared), VoiceImport("高胡", gone))), OSError),
            (PieceImport("望春風", "", new, (VoiceImport("梆笛", shared),)), PieceExists),
        ):
            with self.subTest(error=error):
                with self.assertRaises(error):
                    core.import_piece(chosen)
                self.assertEqual(self.files_kept(), kept)
                self.assertEqual((self.open().unfinished, len(self.shown(self.open()))), ((), 1))

    def test_after_the_disk_was_full_smaller_changes_still_fit(self):
        folder = self.folder("望春風", *(f"{number:02d}-望春風-二胡 {number}.pdf" for number in range(1, 11)))
        size = sum(os.path.getsize(os.path.join(folder, name)) for name in os.listdir(folder))
        core = self.open(FullDisk(self.catalog, size // 2))
        with self.assertRaises(OSError):
            self.import_into(core, folder)
        self.assertEqual(self.files_kept(), [])
        core.import_piece(PieceImport("四季", "盧亮輝", "", (VoiceImport("梆笛", ""),)))
        self.assertEqual([entry.title for entry in self.open().view.pieces], ["四季"])

    def test_a_damaged_copy_is_replaced_when_the_same_score_comes_again(self):
        folder = self.folder("望春風", "望春風-梆笛.pdf")
        source = os.path.join(folder, "望春風-梆笛.pdf")
        with open(source, "rb") as f:
            good = f.read()
        core = self.open()
        path = core.score_path(self.imported(core, folder).voices[0].md5)
        for damaged in (good[:100], bytes(len(good))):
            with self.subTest(size=len(damaged)):
                with open(path, "wb") as f:
                    f.write(damaged)
                core.import_piece(PieceImport(f"四季 {len(damaged)}", "", source, ()))
                with open(path, "rb") as f:
                    self.assertEqual(f.read(), good)

    def test_when_a_file_is_gone_nothing_is_imported(self):
        folder = self.folder("望春風", "00-望春風-總譜.pdf", "01-望春風-梆笛.pdf")
        core = self.open()
        draft = read_as_one(core, [folder])
        os.remove(os.path.join(folder, "01-望春風-梆笛.pdf"))
        with self.assertRaises(OSError):
            core.import_piece(draft.chosen())
        self.assertEqual(self.shown(core), [])
        self.assertEqual(self.shown(self.open()), [])

    def test_the_same_content_is_kept_once(self):
        folder = self.folder("望春風", "望春風-梆笛.pdf")
        shutil.copy(os.path.join(folder, "望春風-梆笛.pdf"), os.path.join(folder, "望春風-曲笛.pdf"))
        core = self.open()
        piece = self.imported(core, folder)
        self.assertEqual([voice.name for voice in piece.voices], ["梆笛", "曲笛"])
        self.assertEqual(sum(name.endswith(".pdf") for name in self.files_kept()), 1)

    def written(self, content: bytes) -> str:
        """先放好一份 catalog.json"""
        path = os.path.join(self.catalog, "catalog.json")
        os.makedirs(self.catalog, exist_ok=True)
        with open(path, "wb") as f:
            f.write(content)
        return path

    def test_a_catalog_that_makes_no_sense_is_set_aside(self):
        folder = self.folder("望春風", "望春風-梆笛.pdf")
        broken = (b"", b"{", b"\xff\xfe", b"[]", b'{"format": 1}', b'{"format": 1, "locale": "zh_TW", "rows": {"\xe6\x9b\xb2\xe7\x9b\xae": 3}}')
        for number, content in enumerate(broken):
            with self.subTest(content=content):
                path = self.written(content)
                core = self.open()
                self.assertEqual(core.trouble.kind, TroubleKind.SET_ASIDE)
                self.assertFalse(os.path.exists(path))
                with open(core.trouble.path, "rb") as f:
                    self.assertEqual(f.read(), content)
                self.import_into(core, folder)
                reopened = self.open()
                self.assertEqual((reopened.trouble, len(self.shown(reopened))), (None, 1))
        kept = [name for name in os.listdir(self.catalog) if name.startswith("catalog-unreadable")]
        self.assertEqual(len(kept), len(broken))

    def test_a_catalog_set_aside_is_mentioned_until_there_is_a_new_one(self):
        self.written(b"{")
        first = self.open().trouble
        again = self.open()
        self.assertEqual((again.trouble.kind, again.trouble.path), (TroubleKind.SET_ASIDE, first.path))
        self.import_into(again, self.folder("望春風", "望春風-梆笛.pdf"))
        self.assertIsNone(self.open().trouble)

    def test_a_catalog_from_a_newer_version_is_left_alone(self):
        """格式比較新，或有這一版不認得的東西：存回去就會少掉"""
        folder = self.folder("望春風", "望春風-梆笛.pdf")
        for content in (
            {"format": 999}, {"format": 1, "locale": "zh_TW", "rows": {}, "shelves": []},
            {"format": 1, "locale": "zh_TW", "rows": {"樂譜櫃": {}}},
            {"format": 1, "locale": "zh_TW", "rows": {"曲目": {"p1": {"id": "p1", "shelf": "左邊第三格"}}}},
        ):
            with self.subTest(content=content):
                written = json.dumps(content).encode()
                path = self.written(written)
                core = self.open()
                self.assertEqual((core.trouble.kind, core.trouble.path), (TroubleKind.NEWER, path))
                with self.assertRaises(CatalogReadOnly):
                    self.import_into(core, folder)
                with open(path, "rb") as f:
                    self.assertEqual(f.read(), written)

    def test_a_catalog_that_cannot_be_read_is_left_alone(self):
        os.makedirs(os.path.join(self.catalog, "catalog.json"))
        core = self.open()
        self.assertEqual(core.trouble.kind, TroubleKind.UNREADABLE)
        with self.assertRaises(CatalogReadOnly):
            self.import_into(core, self.folder("望春風", "望春風-梆笛.pdf"))
        self.assertTrue(os.path.isdir(os.path.join(self.catalog, "catalog.json")))


class TestListening(CoreTestCase):
    """改了之後通知"""

    def test_listeners_hear_about_a_change_after_it_is_there(self):
        core, heard = self.open(), []
        core.subscribe(lambda: heard.append([entry.title for entry in core.view.pieces]))
        self.import_into(core, self.folder("望春風", "望春風-梆笛.pdf"))
        self.assertEqual(heard, [["望春風"]])
        with self.assertRaises(PieceExists):
            self.import_into(core, self.folder("望春風", "望春風-梆笛.pdf"))
        self.assertEqual(len(heard), 1)


if __name__ == "__main__":
    unittest.main()
