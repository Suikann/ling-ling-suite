# -*- coding: utf-8 -*-
"""
譜庫核心的測試：不開畫面，把放著譜的資料夾匯入，看譜庫裡有什麼、這台電腦上的檔與關掉再開之後
"""
import json
import os
import shutil
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from core.catalog_import import PieceExists, PieceImport, VoiceImport
from core.import_draft import FileKind
from services.catalog_core import CatalogReadOnly
from services.local_catalog import TroubleKind
from tests.catalog_core_case import CoreTestCase
from tests.failing_writes import Crash, CrashingWrites, FailingWrites
from tests.synthetic_pdfs import encrypted_pdf, file_digest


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
        whole = core.read_scores([folder])
        picked = core.read_scores([os.path.join(folder, name) for name in os.listdir(folder)])
        self.assertEqual(whole.chosen(), picked.chosen())
        self.assertEqual((whole.skipped, picked.skipped), (1, 1))

    def test_what_is_not_a_pdf_is_counted(self):
        folder = self.folder(
            "望春風", "望春風-梆笛.PDF", "望春風-高胡.pdf", "望春風.sib", "封面.jpg", ".DS_Store", "._望春風-梆笛.pdf", "Thumbs.db",
        )
        draft = self.open().read_scores([folder])
        self.assertEqual([file.name for file in draft.files], ["望春風-梆笛.PDF", "望春風-高胡.pdf"])
        self.assertEqual(draft.skipped, 2)
        nothing = self.open().read_scores([self.folder("別的", "封面.jpg")])
        self.assertEqual((nothing.files, nothing.skipped, nothing.ready), ([], 1, False))

    def test_scores_in_folders_inside_belong_to_the_same_piece(self):
        folder = self.folder("望春風", "總譜/望春風總譜.pdf", "分譜/01 梆笛.pdf", "分譜/02 高胡.pdf")
        core = self.open()
        piece = self.imported(core, folder)
        self.assertEqual([voice.name for voice in piece.voices], ["梆笛", "高胡"])

    def test_a_folder_that_cannot_be_read_is_an_error(self):
        with self.assertRaises(OSError):
            self.open().read_scores([os.path.join(self.outside, "沒有這個")]).chosen()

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

    def test_a_western_orchestra_has_its_own_sections(self):
        folder = self.folder("Spring", *(f"Spring - {name}.pdf" for name in (
            "Violin II", "Violin I", "Cello", "Timpani", "Horn in F 1", "Clarinet in Bb", "Flute", "Harp",
        )))
        core = self.open()
        piece = self.imported(core, folder)
        self.assertEqual([(voice.section, voice.name) for voice in piece.voices], [
            ("木管", "Flute"), ("木管", "Clarinet in Bb"), ("銅管", "Horn in F 1"), ("打擊", "Timpani"), ("鍵盤", "Harp"),
            ("弦樂", "Violin I"), ("弦樂", "Violin II"), ("弦樂", "Cello"),
        ])

    def test_everything_guessed_wrong_can_be_changed(self):
        folder = self.folder("0312", "望春風-總譜.pdf", "望春風-總譜 修正.pdf", "望春風-高笙.pdf", "望春風-練習.pdf")
        core = self.open()
        draft = core.read_scores([folder])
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

    def test_a_part_changed_from_the_score_needs_a_name_first(self):
        draft = self.open().read_scores([self.folder("望春風", "望春風-總譜.pdf", "望春風-梆笛.pdf")])
        self.assertTrue(draft.ready)
        score = draft.score
        draft.set_kind(score, FileKind.PART)
        self.assertEqual((draft.ready, draft.unnamed, draft.score), (False, 1, None))
        draft.rename(score, "曲笛")
        self.assertTrue(draft.ready)
        draft.title = "  "
        self.assertFalse(draft.ready)

    def test_the_same_voice_twice_is_pointed_out_and_both_are_kept(self):
        folder = self.folder("望春風", "1 二胡 I.pdf", "2 二胡1.pdf", "3 中胡.pdf")
        core = self.open()
        draft = core.read_scores([folder])
        self.assertEqual([file.name for file in draft.repeated], ["1 二胡 I.pdf", "2 二胡1.pdf"])
        piece_id = core.import_piece(draft.chosen())
        piece = core.view.piece(piece_id)
        self.assertEqual([voice.name for voice in piece.voices], ["二胡 I", "二胡1", "中胡"])

    def test_files_that_cannot_be_opened_are_left_out(self):
        folder = self.folder("望春風", "01-望春風-梆笛.pdf", "02-望春風-高胡.pdf")
        with open(os.path.join(folder, "02-望春風-高胡.pdf"), "wb") as f:
            f.write(b"not a pdf")
        encrypted_pdf(os.path.join(folder, "03-望春風-中胡.pdf"), 72)
        draft = self.open().read_scores([folder])
        self.assertEqual([(file.voice, file.kind, file.file.pages) for file in draft.files], [
            ("梆笛", FileKind.PART, 1), ("高胡", FileKind.SKIP, 0), ("中胡", FileKind.SKIP, 0),
        ])
        self.assertEqual([file.file.defect.value for file in draft.files[1:]], ["unreadable", "encrypted"])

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


class TestSameTitle(CoreTestCase):
    """譜庫已經有同名的"""

    def test_a_piece_that_might_be_the_same_is_refused(self):
        core = self.open()
        folder = self.folder("四季", "四季-梆笛.pdf")
        draft = core.read_scores([folder])
        draft.composer = "盧亮輝"
        core.import_piece(draft.chosen())
        for composer in ("", "盧亮輝", " 盧亮輝"):
            with self.subTest(composer=composer):
                draft.composer = composer
                self.assertTrue(core.view.has(" 四季", composer))
                with self.assertRaises(PieceExists):
                    core.import_piece(draft.chosen())
        draft.composer = "彭修文"
        self.assertFalse(core.view.has("四季", "彭修文"))
        core.import_piece(draft.chosen())
        self.assertEqual([(entry.title, entry.composer) for entry in self.open().view.pieces], [("四季", "盧亮輝"), ("四季", "彭修文")])

    def test_pieces_by_the_same_composer_share_one_composer(self):
        core = self.open()
        for title in ("四季", "宮商角徵羽"):
            draft = core.read_scores([self.folder(title, f"{title}-梆笛.pdf")])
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
            reopened = self.shown(self.open())
            if not files.crashed:
                break
            outcomes.append(len(reopened))
            with self.subTest(step=step):
                self.assertEqual(reopened[:1], old)
                if len(reopened) > 1:
                    self.assertEqual([row[1:3] for row in reopened[1][3]], [("", ""), ("高胡", "拉弦")])
                    self.assertTrue(all(row[3] for row in reopened[1][3]))
                self.import_into(self.open(), self.folder("月兒高", "月兒高-琵琶.pdf"))
        self.assertEqual(len(reopened), 2)
        self.assertEqual(outcomes, sorted(outcomes))
        self.assertGreater(outcomes.count(1), 5)
        self.assertGreater(outcomes.count(2), 0)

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

    def test_when_a_file_is_gone_nothing_is_imported(self):
        folder = self.folder("望春風", "00-望春風-總譜.pdf", "01-望春風-梆笛.pdf")
        core = self.open()
        draft = core.read_scores([folder])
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

    def test_a_catalog_from_a_newer_version_is_left_alone(self):
        """格式比較新，或有這一版不認得的東西：存回去就會少掉"""
        folder = self.folder("望春風", "望春風-梆笛.pdf")
        for content in (
            {"format": 999}, {"format": 1, "locale": "zh_TW", "rows": {}, "steps": []},
            {"format": 1, "locale": "zh_TW", "rows": {"場次": {}}},
            {"format": 1, "locale": "zh_TW", "rows": {"曲目": {"p1": {"id": "p1", "form": "組曲"}}}},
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


if __name__ == "__main__":
    unittest.main()
