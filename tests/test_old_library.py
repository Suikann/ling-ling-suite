# -*- coding: utf-8 -*-
"""
搬舊的譜庫進來：讀一整個資料夾、分成三段、一次匯入幾十首；只在譜庫核心這一層，畫面在 tests/test_old_library_window.py
"""
import errno
import os
import shutil
import sys
import unittest
import zipfile
from dataclasses import replace
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'src'))

from core.catalog_import import PieceExists, PieceImport, Placed, VoiceImport
from core.catalog_namesakes import Answer, Choice, Way
from core.constants import LOCALE_EN
from core.import_draft import FileKind
from core.instrument_edits import InstrumentField
from core.old_library import OldLibrary, OldPiece, Reason, Section
from services.archives import NotUnpacked
from services.file_service import FileService
from services.import_actions import FileChanged
from services.old_library import FolderGone, Found, OldReading, Unread, UnreadKind
from services.watch import Stopped, Watch
from tests.catalog_core_case import CoreTestCase, score_folder
from tests.synthetic_pdfs import encrypted_pdf, numbered_pdf
from tests.test_catalog_undo import cut

READY, LOOK, PLACED = Section.READY, Section.LOOK, Section.PLACED


class OldCase(CoreTestCase):
    """一個空的譜庫，與使用者舊的譜庫"""

    def setUp(self):
        super().setUp()
        self.core = self.open()

    def old(self, *files: str) -> str:
        """使用者舊的譜庫，連同裡面的檔；每一份內容都不同"""
        return self.folder("舊譜庫", *files)

    def read(self, folder: str, core=None, watch: Watch = Watch()) -> OldLibrary:
        """讀完一個資料夾；沒有讀的在 self.unread，略過幾個在 self.skipped"""
        core = core or self.core
        library, self.unread, self.skipped = OldLibrary(), [], 0

        def take(step):
            """收下讀到的一樣"""
            if isinstance(step, Found):
                library.plan(step.plans)
                self.skipped = step.skipped
            elif isinstance(step, OldPiece):
                library.add(step)
            else:
                self.unread.append((step.place, step.kind))
        self.reading = core.read_old(folder)
        self.reading.read(watch, take)
        self.addCleanup(self.reading.close)
        return library

    def verdicts(self, library: OldLibrary, core=None):
        """每一首在哪一段"""
        core = core or self.core
        library.follow(core.view.book)
        return library.verdicts(core.view, core.known)

    def listed(self, library: OldLibrary, core=None) -> list:
        """每一首：（曲名，哪一段，為什麼）"""
        return [(each.piece.title, each.section, each.reason) for each in self.verdicts(library, core)]

    def only(self, library: OldLibrary, core=None):
        """只有一首的時候"""
        found, = self.verdicts(library, core)
        return found

    def take(self, library: OldLibrary, core=None) -> tuple:
        """按「匯入」：勾著的都放進去"""
        core = core or self.core
        chosen = library.chosen(self.verdicts(library, core))
        return core.import_each(
            [suite for each in chosen for suite in each.suites],
            passed=[content for each in chosen for content in each.piece.left_out],
            seen={path: content for each in chosen for path, content in each.piece.seen.items()},
        )

    def titles(self, core=None) -> list:
        """譜庫裡有哪幾首"""
        return sorted(piece.title for piece in (core or self.core).view.pieces)


class TestSections(OldCase):
    """哪些可以直接放，哪些要看一下、為什麼"""

    def test_what_is_understood_is_checked_and_comes_in_as_one_step(self):
        """總譜與分譜分開放的算一首，樂章的子資料夾是一套；一次匯入算一步復原"""
        library = self.read(self.old(
            "月夜/總譜/月夜.pdf", "月夜/分譜/梆笛.pdf", "月夜/分譜/二胡.pdf",
            "湖畔組曲/第一樂章 晨/梆笛.pdf", "湖畔組曲/第二樂章 午/梆笛.pdf", "漁舟唱晚/總譜.pdf", "漁舟唱晚/二胡.pdf",
        ))
        self.assertEqual(self.listed(library), [("月夜", READY, None), ("湖畔組曲", READY, None), ("漁舟唱晚", READY, None)])
        self.assertTrue(all(isinstance(each, Placed) for each in self.take(library)))
        self.assertEqual(self.titles(), ["月夜", "湖畔", "漁舟唱晚"])
        self.assertEqual({each[1] for each in self.listed(library)}, {PLACED})
        self.core.undo()
        self.assertEqual(self.titles(), [])
        self.assertFalse(self.core.can_undo)
        self.assertEqual({each[1] for each in self.listed(library)}, {READY})

    def test_the_catalog_already_has_one_with_the_same_title(self):
        """譜庫已經有同名而且有譜的；只有一首與不只一首分得出來"""
        for composer in ("盧亮輝", "彭修文"):
            path = os.path.join(self.folder(f"原本{composer}", "二胡.pdf"), "二胡.pdf")
            self.core.import_piece(PieceImport("四季", composer, "", (VoiceImport("二胡", path),)))
        self.import_into(self.core, self.folder("望春風", "高胡.pdf"))
        library = self.read(self.old("望春風/二胡.pdf", "四季/梆笛.pdf"))
        self.assertEqual(self.listed(library), [("四季", LOOK, Reason.SEVERAL), ("望春風", LOOK, Reason.SAME_TITLE)])

    def test_one_made_first_without_scores_is_filled(self):
        """先建好、還沒有譜的不必問，直接放進去"""
        self.core.create_piece("望春風", "關迺忠")
        library = self.read(self.old("望春風/二胡.pdf"))
        self.assertEqual(self.listed(library), [("望春風", READY, None)])
        self.take(library)
        piece, = self.core.view.pieces
        self.assertEqual((piece.title, piece.composer), ("望春風", "關迺忠"))

    def test_two_with_the_same_title_say_which_folder(self):
        """兩首同名的都要看，寫到分得出來的那一層；讀到後面才有的那一首，一開始就算進去"""
        folder = self.old("月光曲/曲笛.pdf", "舊倉庫/月光曲/梆笛.pdf", "月夜/梆笛.pdf")
        first = []
        library = OldLibrary()

        def take(step):
            """每讀到一樣就看一次清單"""
            if isinstance(step, Found):
                library.plan(step.plans)
            elif isinstance(step, OldPiece):
                library.add(step)
                first.append(self.listed(library))
        reading = self.core.read_old(folder)
        reading.read(Watch(), take)
        reading.close()
        self.assertEqual(first[0], [("月光曲", LOOK, Reason.SAME_HERE)])
        found = {each.name: each.count for each in self.verdicts(library) if each.reason is Reason.SAME_HERE}
        self.assertEqual(found, {"舊譜庫/月光曲": 2, "舊倉庫/月光曲": 2})

    def test_files_that_do_not_open_and_repeated_and_unknown_voices(self):
        """打不開、同一個聲部兩份、認不出聲部各說各的，與有幾份"""
        folder = self.old(
            "破浪/梆笛.pdf", "山歌/01-山歌-二胡.pdf", "山歌/02-山歌-二胡 .pdf", "採茶謠/採茶謠-梆笛.pdf", "採茶謠/採茶謠-神秘樂器.pdf", "漁歌/漁歌-二胡.pdf", "漁歌/漁歌-0312.pdf",
        )
        encrypted_pdf(os.path.join(folder, "破浪", "二胡.pdf"), 50)
        with open(os.path.join(folder, "破浪", "中胡.pdf"), "wb") as f:
            f.write(b"broken")
        found = {each.piece.title: (each.reason, each.count, each.name) for each in self.verdicts(self.read(folder))}
        self.assertEqual(found, {
            "破浪": (Reason.BROKEN, 2, ""), "山歌": (Reason.SAME_VOICE, 2, "二胡"), "採茶謠": (Reason.UNSURE, 1, ""),
            "漁歌": (Reason.UNSURE, 1, ""),
        })

    def test_an_instrument_lingling_does_not_know_but_the_club_uses(self):
        """泠靈的表上沒有的樂器：好幾首都用到的，或譜庫裡有過的，就是聲部，不必每一首都看；只有一首有的才看"""
        library = self.read(self.old(
            "月夜/方響.pdf", "月夜/二胡.pdf", "山歌/方響.pdf", "山歌/二胡.pdf", "漁歌/石磬.pdf", "漁歌/二胡.pdf",
            "湖畔組曲/第一樂章/編磬.pdf", "湖畔組曲/第一樂章/二胡.pdf", "湖畔組曲/第二樂章/編磬.pdf", "湖畔組曲/第二樂章/二胡.pdf",
        ))
        self.assertEqual({title: reason for title, _section, reason in self.listed(library)}, {
            "月夜": None, "山歌": None, "漁歌": Reason.UNSURE, "湖畔組曲": None,
        })
        self.core.import_piece(PieceImport("雅樂", "", "", (VoiceImport("石磬", ""),)))
        self.assertEqual({reason for _title, _section, reason in self.listed(library)}, {None})

    def test_a_file_that_does_not_open_stays_until_someone_says_no(self):
        """打不開的一直要看，單獨看過什麼都沒改也是；人說不要的那幾份才不再擋"""
        folder = self.old("破浪/梆笛.pdf", "破浪/二胡.pdf")
        for name in ("01.pdf", "琵琶.pdf"):
            with open(os.path.join(folder, "破浪", name), "wb") as f:
                f.write(b"broken")
        library = self.read(folder)
        piece, = library.pieces
        draft, = piece.batch.drafts
        self.assertEqual(self.only(library).count, 2)
        piece.gather(self.core.known)  # 單獨看過，回到清單
        self.assertEqual((self.only(library).reason, self.only(library).count), (Reason.BROKEN, 2), "先當成不要的那一份也算")
        for file in [file for file in draft.files if file.file.defect]:
            draft.set_kind(file, FileKind.SKIP)
        self.assertEqual(self.only(library).section, READY)

    def test_mixed_versions_and_titles_are_looked_at(self):
        """同一個資料夾混著新舊版本、混著別首的，不先勾；線譜與簡譜是兩個聲部"""
        found = {each.piece.title: (each.reason, each.name) for each in self.verdicts(self.read(self.old(
            "月夜/二胡.pdf", "月夜/二胡（新）.pdf", "山歌/00-山歌-總譜.pdf", "山歌/00-山歌-總譜（修正）.pdf", "山歌/01-山歌-梆笛.pdf",
            "漁歌/漁歌-揚琴（線譜）.pdf", "漁歌/漁歌-揚琴（簡譜）.pdf", "雜/花好月圓-二胡.pdf", "雜/步步高-梆笛.pdf",
            "流水/二胡.pdf", "流水/二胡 (1).pdf", "江河水/二胡 1.pdf", "江河水/二胡 2.pdf",
        )))}
        self.assertEqual(found["流水"], (Reason.VERSIONS, "二胡"))
        self.assertEqual(found["江河水"], (None, ""))
        self.assertEqual(found["月夜"], (Reason.VERSIONS, "二胡"))
        self.assertEqual(found["山歌"][0], Reason.VERSIONS)
        self.assertEqual(found["漁歌"], (None, ""))
        self.assertEqual(found["雜"][0], Reason.TITLES)

    def test_the_same_file_twice_needs_no_one(self):
        """資料夾旁邊還放著它的壓縮檔、又下載了一次的：內容一模一樣，只放一份，不必看；內容一樣但是不同聲部的都留著"""
        folder = self.old("月夜/總譜.pdf", "月夜/二胡.pdf", "月夜/梆笛.pdf")
        place = os.path.join(folder, "月夜")
        with zipfile.ZipFile(os.path.join(folder, "月夜.zip"), "w") as archive:
            for name in ("總譜.pdf", "二胡.pdf", "梆笛.pdf"):
                archive.write(os.path.join(place, name), f"月夜/{name}")
        shutil.copy(os.path.join(place, "二胡.pdf"), os.path.join(place, "二胡 (1).pdf"))
        shutil.copy(os.path.join(place, "二胡.pdf"), os.path.join(place, "高胡.pdf"))
        library = self.read(folder)
        self.assertEqual(self.listed(library), [("月夜", READY, None), ("月夜", LOOK, Reason.COPY)])
        placed, = self.take(library)
        self.assertEqual({section for _title, section, _reason in self.listed(library)}, {PLACED})
        self.assertEqual([voice.name for voice in self.core.view.piece(placed.piece_id).voices], ["梆笛", "高胡", "二胡"])

    def test_the_ways_the_club_writes_an_instrument_are_known(self):
        """樂器對照寫著的：檔名、裝譜的資料夾都照它認；讀好之後才加的也跟著換，存的是同一種樂器"""
        folder = self.old(
            "望春風/大喇叭/望春風-大喇叭1.pdf", "望春風/大喇叭/望春風-大喇叭2.pdf", "望春風/二胡/望春風-二胡.pdf",
            "漁歌/漁歌-神秘樂器.pdf", "漁歌/漁歌-二胡.pdf",
        )
        self.core.import_piece(PieceImport("月夜", "", "", (VoiceImport("嗩吶", ""), VoiceImport("琵琶", ""))))
        book = self.core.view.book
        self.core.set_instrument(book.instrument_of("嗩吶"), InstrumentField.ALIASES, "大喇叭")
        library = self.read(folder)
        self.assertEqual(self.listed(library), [("望春風", READY, None), ("漁歌", LOOK, Reason.UNSURE)])
        self.core.set_instrument(book.instrument_of("琵琶"), InstrumentField.ALIASES, "神秘樂器")
        self.assertEqual(self.listed(library), [("望春風", READY, None), ("漁歌", READY, None)])
        self.take(library)
        found = {piece.title: [voice.name for voice in self.core.view.piece(piece.id).voices] for piece in self.core.view.pieces}
        self.assertEqual(found, {"月夜": ["嗩吶", "琵琶"], "望春風": ["嗩吶 I", "嗩吶 II", "二胡"], "漁歌": ["琵琶", "二胡"]})

    def test_a_voice_is_named_in_the_language_of_the_library(self):
        """說哪個聲部有兩份、有兩版，照譜庫選的語言寫；換了語言跟著換"""
        library = self.read(self.old(
            "山歌/01-山歌-二胡1.pdf", "山歌/02-山歌-二胡 I.pdf", "月夜/高嗩.pdf", "月夜/高嗩（新）.pdf",
        ))
        self.assertEqual([each.name for each in self.verdicts(library)], ["二胡 I", "高音嗩吶"])
        self.core.set_voice_language(LOCALE_EN)
        self.assertEqual([each.name for each in self.verdicts(library)], ["Erhu I", "Soprano Suona"])

    def test_the_same_content_for_two_voices_is_kept(self):
        """兩部看同一份譜：內容一樣、聲部不同的都留著，不管怎麼寫；只有同一個聲部的才算又放了一次"""
        folder = self.old("月夜/總譜.pdf", "月夜/原本.pdf")
        place = os.path.join(folder, "月夜")
        names = ("二胡（一）", "二胡（二）", "高胡(I)", "高胡(II)", "笛(梆笛)", "笛(曲笛)", "揚琴", "揚琴 (1)", "揚琴（新）", "中胡 (1)", "中胡 (2)")
        for name in names:
            shutil.copy(os.path.join(place, "原本.pdf"), os.path.join(place, f"{name}.pdf"))
        os.remove(os.path.join(place, "原本.pdf"))
        placed, = self.core.import_each(self.only(self.read(folder)).suites)
        kept = {voice.name for voice in self.core.view.piece(placed.piece_id).voices}
        self.assertEqual(kept, {"二胡 I", "二胡 II", "高胡 I", "高胡 II", "梆笛", "曲笛", "揚琴", "中胡 I", "中胡 II"})

    def test_parts_of_one_piece_can_be_said_to_be_one(self):
        """「第一幕」「上集」不先當成曲名；人說是同一套就照第幾個放進去"""
        library = self.read(self.old("長城/上/二胡.pdf", "長城/中/二胡.pdf", "長城/下/二胡.pdf"))
        found = self.only(library)
        self.assertEqual((found.section, found.reason), (LOOK, Reason.SUITE))
        found.piece.batch.set_suite(True)
        found.piece.batch.is_decided = True
        placed, = self.take(library)
        piece = next(piece for piece in self.core.view.pieces if piece.id == placed.piece_id)
        self.assertEqual((piece.title, [movement.name for movement in piece.movements]), ("長城", ["上", "中", "下"]))

    def test_a_title_like_another_folder_is_a_hint(self):
        """資料夾裡曲名差一點的另一首：提示，照樣先勾好"""
        found = {each.piece.title: (each.section, each.near) for each in self.verdicts(self.read(self.old(
            "春天/梆笛.pdf", "春天的故事/梆笛.pdf", "月夜/二胡.pdf")))}
        self.assertEqual(found, {"春天": (READY, "春天的故事"), "春天的故事": (READY, "春天"), "月夜": (READY, "")})

    def test_a_version_of_one_in_the_catalog(self):
        """譜庫有「望春風」，資料夾是「望春風(修訂)」：不先勾成另一首，要人看；改成同名就問是哪一種，版本的名稱先填好"""
        self.import_into(self.core, self.folder("望春風", "二胡.pdf"))
        library = self.read(self.old("望春風(修訂)/梆笛.pdf"))
        found = self.only(library)
        self.assertEqual((found.section, found.reason, found.name), (LOOK, Reason.NEAR, "望春風"))

    def test_two_versions_go_in_as_two_editions(self):
        """「望春風/舊版」與「望春風/新版」：一首一首看，第二首選「另一個版本」時兩個版本叫什麼都填好了"""
        library = self.read(self.old("望春風/舊版/二胡.pdf", "望春風/新版/二胡.pdf"))
        self.assertEqual([each[1:] for each in self.listed(library)], [(LOOK, Reason.EDITIONS)] * 2)
        first, second = sorted(library.pieces, key=lambda piece: piece.plan.version, reverse=True)
        self.assertEqual((first.title, first.plan.version), ("望春風", "舊版"))
        self.core.import_pieces([first.batch.chosen()])
        library.name_editions(second, self.core.known)
        about = second.batch.drafts[0].about
        about.pick(replace(about.choice, piece_id=self.core.view.pieces[0].id, way=Way.EDITION))
        answer = self.core.view.question(second.wanted, about.choice).answer
        self.assertEqual((answer.way, answer.name, answer.old_name), (Way.EDITION, "新版", "舊版"))
        self.core.import_pieces([second.batch.chosen(answer)])
        piece, = self.core.view.pieces
        self.assertEqual([edition.name for edition in self.core.view.piece(piece.id).all_editions], ["舊版", "新版"])

    def test_loose_scores_beside_other_pieces_are_looked_at(self):
        """直接放在最上面、跟很多資料夾在一起的那幾份，多半不是同一首；別首照樣勾好。放在一首裡面的「參考」也要看"""
        library = self.read(self.old(
            "梆笛.pdf", "二胡.pdf", "漁歌/梆笛.pdf", "漁歌/參考/梆笛.pdf", "月夜/二胡.pdf", "山歌/二胡.pdf",
        ))
        found = {each.piece.title: (each.section, each.reason, each.name) for each in self.verdicts(library)}
        self.assertEqual(found["舊譜庫"][:2], (LOOK, Reason.ROUND))
        self.assertEqual(found["漁歌"], (LOOK, Reason.ROUND, "參考"))
        self.assertEqual(found["參考"], (LOOK, Reason.INSIDE, "漁歌"))
        self.assertEqual(found["月夜"][0], READY)

    def test_a_similar_title_is_only_a_hint(self):
        """曲名差一點的只提示，照樣是另一首，不改曲名、不放進別首"""
        self.import_into(self.core, self.folder("漁舟唱晚", "二胡.pdf"))
        library = self.read(self.old("漁舟唱晚新編/二胡.pdf"))
        found = self.only(library)
        self.assertEqual((found.section, found.alike), (READY, "漁舟唱晚"))
        self.take(library)
        self.assertEqual(self.titles(), ["漁舟唱晚", "漁舟唱晚新編"])

    def test_a_copy_of_another_folder_is_looked_at(self):
        """備份的那一份檔案都一樣：先勾好的只有一首，放好之後另一首就是已經在譜庫裡"""
        folder = self.old("望春風/二胡.pdf", "望春風/梆笛.pdf")
        shutil.copytree(os.path.join(folder, "望春風"), os.path.join(folder, "望春風備份"))
        library = self.read(folder)
        self.assertEqual([(each.section, each.reason, each.name) for each in self.verdicts(library)], [
            (READY, None, ""), (LOOK, Reason.COPY, "望春風"),
        ])
        self.take(library)
        self.assertEqual([each[1] for each in self.listed(library)], [PLACED, PLACED])


class TestPlacedAlready(OldCase):
    """分幾次搬：放過的認得出來"""

    def test_the_folder_moved_and_renamed_is_still_known(self):
        """關掉再開、資料夾搬了位置又改了名、檔名也改了：看內容認得出來；沒有放的那一首還在"""
        folder = self.old("月夜/總譜.pdf", "月夜/二胡.pdf", "山歌/二胡.pdf")
        library = self.read(folder)
        library.check(library.verdicts(self.core.view, self.core.known)[0].piece.key, False)
        self.take(library)
        first, second = [title for title, section, _reason in self.listed(library) if section is READY], self.titles()
        moved = os.path.join(self.temporary, "別的磁碟", "以前的")
        shutil.move(folder, moved)
        os.rename(os.path.join(moved, second[0]), os.path.join(moved, "0312"))
        for name in os.listdir(os.path.join(moved, "0312")):
            os.rename(os.path.join(moved, "0312", name), os.path.join(moved, "0312", f"舊的{name}"))
        core = self.open()
        found = {each.piece.title: each.section for each in self.verdicts(self.read(moved, core), core)}
        self.assertEqual(found.pop(first[0]), READY)
        self.assertEqual(list(found.values()), [PLACED])

    def test_replaced_later_still_counts_but_removed_does_not(self):
        """放好之後換成修正過的、還認得；從譜庫刪掉的又可以放一次"""
        folder = self.old("月夜/二胡.pdf")
        library = self.read(folder)
        placed, = self.take(library)
        part = self.core.view.piece(placed.piece_id).voices[0].part_id
        self.core.put_score(placed.piece_id, "", part, numbered_pdf(os.path.join(self.outside, "新的.pdf"), "new"))
        self.assertEqual(self.listed(library), [("月夜", PLACED, None)])
        self.core.remove_piece(placed.piece_id)
        self.assertEqual(self.listed(library), [("月夜", READY, None)])

    def test_a_combined_file_that_was_cut_still_counts(self):
        """只有一份合併譜的，放好之後切開了：合併譜已經不在樂器表上，還是認得放過了"""
        folder = self.old("春江花月夜/二胡.pdf")
        os.remove(os.path.join(folder, "春江花月夜", "二胡.pdf"))
        numbered_pdf(os.path.join(folder, "春江花月夜", "春江花月夜(分譜全).pdf"), "whole", 4)
        library = self.read(folder)
        self.assertEqual(self.listed(library), [("春江花月夜", READY, None)])
        placed, = self.take(library)
        combined, = self.core.view.piece(placed.piece_id).combined
        names = [self.core.add_voice(placed.piece_id, "", name) for name in ("梆笛", "二胡")]
        cut(self.core, combined, *names)
        self.assertEqual(self.core.view.piece(placed.piece_id).combined, ())
        self.assertEqual(self.listed(library), [("春江花月夜", PLACED, None)])

    def test_some_already_there_under_another_title(self):
        """只有幾份在譜庫裡、曲名又不同的，不會無聲變成另一首"""
        folder = self.old("0312/二胡.pdf", "0312/梆笛.pdf")
        chosen, = self.only(self.read(folder)).suites
        self.core.import_piece(PieceImport("望春風", "", "", chosen[0].voices))
        numbered_pdf(os.path.join(folder, "0312", "琵琶.pdf"), "more")
        found = self.only(self.read(folder))
        self.assertEqual((found.section, found.reason, found.count, found.name), (LOOK, Reason.PARTLY, 2, "望春風"))

    def test_one_shared_file_is_not_the_same_piece(self):
        """只有一份一樣的（每一首都放著的說明頁）不算放過一部分，不必每一首都看"""
        folder = self.old(
            "月夜/二胡.pdf", "月夜/梆笛.pdf", "月夜/定音鼓.pdf", "山歌/高胡.pdf", "山歌/琵琶.pdf", "山歌/定音鼓.pdf",
        )
        shutil.copy(os.path.join(folder, "月夜", "定音鼓.pdf"), os.path.join(folder, "山歌", "定音鼓.pdf"))
        library = self.read(folder)
        library.check(next(piece.key for piece in library.pieces if piece.title == "山歌"), False)
        self.take(library)
        found = {title: section for title, section, _reason in self.listed(library)}
        self.assertEqual(found, {"月夜": PLACED, "山歌": READY})

    def test_files_left_out_are_remembered(self):
        """匯入時說不要的那一份不會讓整首又冒出來；關掉再開也記得"""
        folder = self.old("山歌/二胡.pdf", "山歌/二胡 .pdf")
        library = self.read(folder)
        piece = library.pieces[0]
        draft, = piece.batch.drafts
        draft.set_kind(draft.repeated[0], FileKind.SKIP)
        self.assertEqual(self.listed(library), [("山歌", READY, None)])
        self.take(library)
        self.assertEqual(self.listed(library), [("山歌", PLACED, None)])
        core = self.open()
        self.assertEqual(self.listed(self.read(folder, core), core), [("山歌", PLACED, None)])


class TestTakingWhatItCan(OldCase):
    """一首放不進去不擋其他的"""

    def test_one_that_cannot_be_read_does_not_stop_the_others(self):
        """讀完之後檔不見了的那一首沒有放，其他的放好、算一步；那一首抄好的前幾份也不留"""
        folder = self.old("月夜/二胡.pdf", "山歌/梆笛.pdf", "山歌/二胡.pdf", "漁歌/二胡.pdf")
        library = self.read(folder)
        titles = [each.piece.title for each in self.verdicts(library)]
        os.remove(os.path.join(folder, "山歌", "二胡.pdf"))  # 照樂器表的先後抄，前面的「梆笛」已經抄好了
        found = dict(zip(titles, self.take(library)))
        self.assertIsInstance(found["山歌"], OSError)
        self.assertEqual(self.titles(), ["月夜", "漁歌"])
        self.assertEqual(self.core.unfinished, ())
        kept = [name for _place, _inside, names in os.walk(self.catalog) for name in names if name.endswith(".pdf")]
        self.assertEqual(len(kept), 2)
        self.core.undo()
        self.assertEqual(self.titles(), [])

    def test_read_again_keeps_what_was_changed(self):
        """同一個資料夾再讀一次：拿掉的勾、改過的曲名與聲部、說過不要的都照舊；新的檔照樣讀進來"""
        folder = self.old(
            "月夜/二胡.pdf", "漁歌/二胡.pdf", "破浪/二胡.pdf", "破浪/0312.pdf", "湖畔組曲/第一樂章/梆笛.pdf", "湖畔組曲/第二樂章/梆笛.pdf",
        )
        library = self.read(folder)
        pieces = {piece.title: piece for piece in library.pieces}
        library.check(pieces["漁歌"].key, False)
        draft, = pieces["破浪"].batch.drafts
        draft.title, draft.composer = "乘風破浪", "某人"
        draft.rename(next(file for file in draft.files if file.voice == "0312"), "高胡")
        suite = pieces["湖畔組曲"]
        suite.put_aside(suite.drafts[1:])
        suite.batch.drafts[0].movement = "第一樂章 晨"
        numbered_pdf(os.path.join(folder, "月夜", "梆笛.pdf"), "more")
        again = OldLibrary(before=library)
        reading = self.core.read_old(folder)
        reading.read(Watch(), lambda step: again.plan(step.plans) if isinstance(step, Found) else again.add(step))
        reading.close()
        for piece in again.pieces:
            piece.gather(self.core.known)
        found = {each.piece.title: each for each in self.verdicts(again)}
        self.assertEqual({title: (each.section, again.is_checked(each.piece.key)) for title, each in found.items()}, {
            "月夜": (READY, True), "漁歌": (READY, False), "乘風破浪": (READY, True), "湖畔組曲": (READY, True),
        })
        draft, = found["乘風破浪"].piece.batch.drafts
        self.assertEqual((draft.composer, [file.voice for file in draft.parts]), ("某人", ["高胡", "二胡"]))
        self.assertEqual([each.movement for each in found["湖畔組曲"].piece.batch.drafts], ["第一樂章 晨"])
        self.assertEqual(len(found["月夜"].piece.files), 2)

    def test_what_was_changed_waits_until_it_can_be_read_again(self):
        """中間幾次整個資料夾不在、少了一首、少了一份檔、少了一個樂章，之後讀到了照舊：拿掉的勾、曲名、版本、不要的檔與樂章"""
        folder = self.old(
            "月夜/二胡.pdf", "漁歌/二胡.pdf", "漁歌/梆笛.pdf", "破浪/二胡.pdf", "破浪/高胡.pdf", "山歌/舊版/二胡.pdf", "山歌/新版/二胡.pdf",
            "湖畔組曲/第一樂章/梆笛.pdf", "湖畔組曲/第二樂章/梆笛.pdf", "湖畔組曲/第三樂章/梆笛.pdf",
        )

        def again(before: OldLibrary) -> OldLibrary:
            """再讀一次；資料夾可能不在"""
            library, reading = OldLibrary(before=before), self.core.read_old(folder)
            self.addCleanup(reading.close)
            try:
                reading.read(Watch(), lambda step: library.plan(step.plans) if isinstance(step, Found) else library.add(step))
            except FolderGone:
                self.assertEqual(library.pieces, [])
            for piece in library.pieces:
                piece.gather(self.core.known)
            return library

        def without(names, before: OldLibrary) -> OldLibrary:
            """這幾樣讀不到的時候再讀一次，讀完放回來"""
            aside = [(os.path.normpath(os.path.join(folder, name)), os.path.join(self.outside, f"拿開{place}")) for place, name in enumerate(names)]
            for path, away in aside:
                os.rename(path, away)
            library = again(before)
            for path, away in aside:
                os.rename(away, path)
            return library
        library = self.read(folder)
        pieces = {piece.plan.place[-1]: piece for piece in library.pieces}
        library.check(pieces["漁歌"].key, False)
        draft, = pieces["破浪"].batch.drafts
        draft.title = "乘風破浪"
        draft.set_kind(next(file for file in draft.files if file.voice == "二胡"), FileKind.SKIP)
        pieces["舊版"].batch.drafts[0].about.choice = Choice(name="手抄")
        suite = pieces["湖畔組曲"]
        suite.put_aside([suite.drafts[0]])
        suite.batch.drafts[-1].movement = "第三樂章 夜"
        library = without([""], library)
        library = without(["漁歌/二胡.pdf", "破浪/二胡.pdf", "湖畔組曲/第一樂章", "山歌"], library)
        shown = {piece.plan.place[-1]: library.is_checked(piece.key) for piece in library.pieces}
        self.assertEqual(shown, {"月夜": True, "漁歌": False, "破浪": True, "湖畔組曲": True})
        library = without(["漁歌", "破浪", "湖畔組曲"], library)
        library = again(library)
        pieces = {piece.plan.place[-1]: piece for piece in library.pieces}
        self.assertEqual({name: library.is_checked(piece.key) for name, piece in pieces.items()}, {
            "月夜": True, "漁歌": False, "破浪": True, "舊版": True, "新版": True, "湖畔組曲": True})
        self.assertEqual(pieces["破浪"].title, "乘風破浪")
        self.assertEqual({file.name: file.kind for file in pieces["破浪"].files}, {"二胡.pdf": FileKind.SKIP, "高胡.pdf": FileKind.PART})
        self.assertEqual([pieces[name].batch.drafts[0].about.choice.name for name in ("舊版", "新版")], ["手抄", "新版"])
        self.assertEqual([draft.movement for draft in pieces["湖畔組曲"].batch.drafts], ["Ⅱ", "第三樂章 夜"])

    def test_unchecking_everything_counts_for_what_comes_back(self):
        """有一首這次讀不到的時候按了全不勾：它回來時也沒有勾；沒有拿掉過的才照樣勾好"""
        folder = self.old("月夜/二胡.pdf", "漁歌/二胡.pdf")
        library = self.read(folder)
        away = os.path.join(self.outside, "拿開")
        os.rename(os.path.join(folder, "漁歌"), away)
        for on in (True, False):
            with self.subTest(on=on):
                now = OldLibrary(before=library)
                reading = self.core.read_old(folder)
                reading.read(Watch(), lambda step: now.plan(step.plans) if isinstance(step, Found) else now.add(step))
                now.check_all(on)
                back = OldLibrary(before=now)
                os.rename(away, os.path.join(folder, "漁歌"))
                reading.read(Watch(), lambda step: back.plan(step.plans) if isinstance(step, Found) else back.add(step))
                reading.close()
                os.rename(os.path.join(folder, "漁歌"), away)
                self.assertEqual({piece.title: back.is_checked(piece.key) for piece in back.pieces}, {"月夜": on, "漁歌": on})

    def test_one_the_catalog_got_meanwhile_does_not_stop_the_others(self):
        """按下匯入的時候譜庫剛好多了同名的一首：那一首沒有放，也沒有改到它"""
        library = self.read(self.old("月夜/二胡.pdf", "山歌/二胡.pdf"))
        suites = [suite for each in self.verdicts(library) for suite in each.suites]
        self.import_into(self.core, self.folder("山歌", "高胡.pdf"))
        before = self.core.view.piece(next(piece.id for piece in self.core.view.pieces if piece.title == "山歌"))
        found = {suite[0].title: each for suite, each in zip(suites, self.core.import_each(suites))}
        self.assertIsInstance(found["山歌"], PieceExists)
        self.assertIsInstance(found["月夜"], Placed)
        self.assertEqual(self.titles(), ["山歌", "月夜"])
        self.assertEqual(self.core.view.piece(before.id).voices, before.voices)

    def test_a_choice_that_no_longer_works_leaves_nothing_behind(self):
        """選好的版本不在了、版本名稱被用走了：什麼都沒改，補上的作曲家也沒有"""
        piece_id = self.import_into(self.core, self.folder("山歌", "高胡.pdf"))
        path = os.path.join(self.folder("又一份", "二胡.pdf"), "二胡.pdf")
        for answer in (Answer(Way.REPLACE, piece_id, "gone"), Answer(Way.EDITION, piece_id, name="新版")):
            with self.subTest(way=answer.way):
                turns = self.core.turns
                found, = self.core.import_each([[PieceImport("山歌", "黃自", "", (VoiceImport("二胡", path),), answer=answer)]])
                self.assertIsInstance(found, Exception)
                self.assertEqual(self.core.turns, turns)
                self.assertEqual(self.core.view.piece(piece_id).composer, "")

    def test_stopping_puts_nothing_in(self):
        """匯入到一半停下來，一首都沒有放"""
        library = self.read(self.old("月夜/二胡.pdf", "山歌/二胡.pdf"))
        suites = [suite for each in self.verdicts(library) for suite in each.suites]
        asked = iter([False, True])
        with self.assertRaises(Stopped):
            self.core.import_each(suites, Watch(lambda: next(asked)))
        self.assertEqual((self.titles(), self.core.unfinished, self.core.can_undo), ([], (), False))


class TestMessyFolders(OldCase):
    """舊的資料夾什麼樣子都有：只讀，而且都停得下來"""

    def test_the_old_folder_is_never_written(self):
        """讀、匯入、復原、再讀：每一個檔的內容、大小與修改時間，與每一層資料夾的修改時間都沒有變，也沒有多東西"""
        folder = self.old("月夜/二胡.pdf", "月夜/說明.txt", "山歌/二胡.pdf", "山歌/二胡 .pdf")
        with zipfile.ZipFile(os.path.join(folder, "漁歌.zip"), "w") as archive:
            archive.write(os.path.join(folder, "月夜", "二胡.pdf"), "漁歌/二胡.pdf")

        def seen():
            """資料夾現在的樣子"""
            found = {}
            for place, _inside, names in os.walk(folder):
                found[place] = os.stat(place).st_mtime_ns
                for name in names:
                    path = os.path.join(place, name)
                    with open(path, "rb") as f:
                        found[path] = f.read(), os.stat(path).st_mtime_ns, os.stat(path).st_mode
            return found
        before = seen()
        library = self.read(folder)
        self.take(library)
        self.core.undo()
        self.read(folder)
        self.assertEqual(seen(), before)
        self.assertEqual(self.skipped, 1)

    def zipped(self, folder: str, name: str, *files: str) -> str:
        """舊的譜庫裡的一份壓縮檔，每一份內容都不同；回傳它在哪裡"""
        path = os.path.join(folder, name)
        with zipfile.ZipFile(path, "w") as archive:
            for file in files:
                source = numbered_pdf(os.path.join(self.outside, "壓縮用.pdf"), f"{len(name)}{abs(hash((name, file)))}", 3)
                archive.write(source, file)
        return path

    def unpacked(self, core=None) -> list:
        """現在解開著哪些檔"""
        return [name for _place, _in, names in os.walk((core or self.core)._archives._folder) for name in names]

    def test_archives_are_folders_and_open_one_by_one(self):
        """壓縮檔等於資料夾：讀到那一首才解開，看完就刪，匯入時再解；用不了的壓縮檔記下來，其他的照讀"""
        class Counting(FileService):
            """數解開了幾份"""
            count = 0

            def write_stream(self, path, source):
                """解開一份"""
                self.count += 1
                super().write_stream(path, source)
        files = Counting()
        core = self.open(files)
        folder = self.old("月夜/二胡.pdf")
        self.zipped(folder, "山歌.zip", "山歌/二胡.pdf")
        self.zipped(folder, "漁歌.zip", "漁歌/二胡.pdf")
        with open(os.path.join(folder, "壞掉的.zip"), "wb") as f:
            f.write(b"PK\x03\x04 not really")
        opened, library = [], OldLibrary()
        reading = core.read_old(folder)

        def take(step):
            """每收到一首，看解開過幾份、還留著幾份"""
            if isinstance(step, OldPiece):
                library.add(step)
                opened.append((files.count, len(self.unpacked(core))))
            elif isinstance(step, Found):
                library.plan(step.plans)
            else:
                self.unread = [step]
        reading.read(Watch(), take)
        self.assertEqual(opened, [(1, 0), (1, 0), (2, 0)])
        self.assertEqual([(each.place, each.kind) for each in self.unread], [(("舊譜庫", "壞掉的.zip"), UnreadKind.BROKEN)])
        reading.close()
        core.keep_unpacked([])
        self.assertTrue(all(isinstance(each, Placed) for each in self.take(library, core)))
        self.assertEqual((self.titles(core), self.unpacked(core)), (["山歌", "月夜", "漁歌"], []))

    def test_reading_an_archive_fails_halfway(self):
        """解開到一半讀取出錯（隨身碟閃一下）：那一份當成打不開、不先勾好，也不留著解到一半的；再讀一次就好了"""
        class Flaky(FileService):
            """解開時寫了一點就讀不到"""
            is_bad = True

            def write_stream(self, path, source):
                """丟一次 EIO"""
                class Half:
                    """讀得到前面一點"""
                    reads = 0

                    def read(self, size=-1):
                        """第二次讀不到"""
                        self.reads += 1
                        if self.reads > 1:
                            raise OSError(errno.EIO, "Input/output error")
                        return source.read(1000)
                super().write_stream(path, Half() if self.is_bad else source)
        files = Flaky()
        core = self.open(files)
        folder = self.old("月夜/二胡.pdf")
        self.zipped(folder, "山歌.zip", "山歌/二胡.pdf")
        library = self.read(folder, core)
        self.assertIn(("山歌", LOOK, Reason.BROKEN), self.listed(library, core))
        self.assertEqual(self.unpacked(core), [])
        files.is_bad = False
        self.assertIn(("山歌", READY, None), self.listed(self.read(folder, core), core))
        with self.assertRaises(OSError):  # 平常匯入壓縮檔也是：讀不全就是讀不到
            files.is_bad = True
            core.read_batches([os.path.join(folder, "山歌.zip")])
        self.assertEqual(self.unpacked(core), [])

    def test_a_file_that_cannot_be_read_whole_is_not_taken_as_good(self):
        """算內容的時候讀不到、之後又打得開：不能當成好的"""
        class Flaky(FileService):
            """算內容時讀不到"""
            def md5(self, path):
                """丟 EIO"""
                raise OSError(errno.EIO, "Input/output error")
        core = self.open(Flaky())
        self.assertEqual(self.listed(self.read(self.old("月夜/二胡.pdf"), core), core), [("月夜", LOOK, Reason.BROKEN)])

    def test_the_archive_or_the_file_was_changed_after_reading(self):
        """讀完之後壓縮檔換過、檔案改過：不是看到的那一份，不放進去，說是哪一首；其他的照樣放"""
        folder = self.old("月夜/二胡.pdf", "漁歌/二胡.pdf")
        self.zipped(folder, "山歌.zip", "山歌/二胡.pdf")
        library = self.read(folder)
        titles = [each.piece.title for each in self.verdicts(library)]
        self.zipped(folder, "山歌.zip", "山歌/另一份.pdf")
        numbered_pdf(os.path.join(folder, "漁歌", "二胡.pdf"), "changed")
        found = dict(zip(titles, self.take(library)))
        self.assertIsInstance(found["山歌"], NotUnpacked)
        self.assertIsInstance(found["漁歌"], FileChanged)
        self.assertEqual(self.titles(), ["月夜"])
        kept = [name for _place, _inside, names in os.walk(self.catalog) for name in names if name.endswith(".pdf")]
        self.assertEqual(len(kept), 1)

    def test_a_small_disk_still_gets_everything_in(self):
        """都是壓縮檔、磁碟只比譜多一點：讀得完也放得進去；放到一半滿了，前面的照樣放好，下次接著放"""
        class Small(FileService):
            """只放得下幾份的磁碟"""
            room, places = 0, ()

            def check(self):
                """再放一份還放得下嗎"""
                there = [name for place in self.places for _p, _i, names in os.walk(place) for name in names if name.endswith(".pdf")]
                if len(there) >= self.room:
                    raise OSError(errno.ENOSPC, "No space left on device")

            def write_stream(self, path, source):
                """解開一份"""
                self.check()
                super().write_stream(path, source)

            def copy_counting_md5(self, source, target):
                """抄進一份"""
                self.check()
                return super().copy_counting_md5(source, target)
        files = Small()
        core = self.open(files)
        files.places, files.room = (self.catalog, core._archives._folder), 5
        folder = self.old()
        for number in range(6):
            self.zipped(folder, f"曲目{'甲乙丙丁戊己'[number]}.zip", "二胡.pdf")
        library = self.read(folder, core)
        found = self.take(library, core)
        self.assertEqual([type(each) for each in found], [Placed] * 4 + [OSError] * 2)
        files.room = 8
        for piece in library.pieces:
            piece.failure = None
        self.take(library, core)
        self.assertEqual(len(core.view.pieces), 6)

    def test_archives_inside_archives_and_other_kinds_are_told(self):
        """壓縮檔裡只有壓縮檔、不是 zip 的：裡面可能就是譜，寫在沒有讀的，不算在略過幾個裡"""
        folder = self.old("月夜/二胡.pdf", "月夜/說明.txt", "漁歌.rar", "山歌/山歌.7z")
        inner = self.zipped(self.outside, "望春風.zip", "望春風/二胡.pdf")
        with zipfile.ZipFile(os.path.join(folder, "2018公演.zip"), "w") as archive:
            archive.write(inner, "公演/望春風.zip")
        library = self.read(folder)
        self.assertEqual(self.listed(library), [("月夜", READY, None)])
        self.assertEqual(sorted(self.unread, key=lambda each: each[1].value), [
            (("舊譜庫", "2018公演.zip", "公演", "望春風.zip"), UnreadKind.NESTED),
            (("舊譜庫", "漁歌.rar"), UnreadKind.OTHER_ARCHIVE), (("舊譜庫", "山歌", "山歌.7z"), UnreadKind.OTHER_ARCHIVE),
        ])
        self.assertEqual(self.skipped, 1)

    def test_links_do_not_go_round_and_very_deep_folders_stop(self):
        """連到上層的連結不跟著進去，很深的停在一層；都記下來"""
        folder = self.old("月夜/二胡.pdf")
        try:
            os.symlink(folder, os.path.join(folder, "月夜", "回到上面"), target_is_directory=True)
        except (OSError, NotImplementedError):
            self.skipTest("這台電腦建不了連結")
        deep = os.path.join(folder, *["深"] * 60)
        os.makedirs(deep)
        numbered_pdf(os.path.join(deep, "二胡.pdf"), "deep")
        library = self.read(folder)
        self.assertEqual(self.listed(library), [("月夜", READY, None)])
        self.assertEqual(sorted(kind.value for _place, kind in self.unread), ["link", "too_deep"])

    @unittest.skipIf(os.name == "nt" or not hasattr(os, "geteuid") or os.geteuid() == 0, "擋不住自己讀")
    def test_a_folder_without_permission_is_told(self):
        """沒有權限的子資料夾記下來，別的照讀"""
        folder = self.old("月夜/二胡.pdf", "私人的/山歌/二胡.pdf")
        closed = os.path.join(folder, "私人的")
        os.chmod(closed, 0)
        self.addCleanup(os.chmod, closed, 0o700)
        library = self.read(folder)
        self.assertEqual(self.listed(library), [("月夜", READY, None)])
        self.assertEqual(self.unread, [(("舊譜庫", "私人的"), UnreadKind.NO_PERMISSION)])

    @unittest.skipUnless(hasattr(os, "mkfifo"), "這台電腦沒有管線")
    def test_a_pipe_named_like_a_score_does_not_hang(self):
        """叫 .pdf 的管線讀了會一直等：不讀，記下來"""
        folder = self.old("月夜/二胡.pdf")
        os.mkfifo(os.path.join(folder, "月夜", "梆笛.pdf"))
        self.assertEqual(self.listed(self.read(folder)), [("月夜", READY, None)])
        self.assertEqual(self.unread, [(("舊譜庫", "月夜", "梆笛.pdf"), UnreadKind.FAILED)])

    def test_the_drive_is_pulled_out_halfway(self):
        """讀到一半整個資料夾不見了：讀好的還在，說得出是不見了，不把剩下的都說成打不開"""
        folder = self.old("月夜/二胡.pdf", "山歌/二胡.pdf", "漁歌/二胡.pdf")
        library = OldLibrary()

        def take(step):
            """讀好第一首就拔掉"""
            if isinstance(step, Found):
                library.plan(step.plans)
            else:
                library.add(step)
                if os.path.exists(folder):
                    os.rename(folder, folder + "拔掉了")
        reading = self.core.read_old(folder)
        with self.assertRaises(FolderGone):
            reading.read(Watch(), take)
        self.assertEqual(len(library.pieces), 1)
        self.assertIsInstance(self.take(library)[0], OSError)
        reading.close()

    def test_stopping_keeps_what_was_read(self):
        """停下來：讀好的留著，也放得進去"""
        folder = self.old("月夜/二胡.pdf", "山歌/二胡.pdf", "漁歌/二胡.pdf")
        library = OldLibrary()

        def take(step):
            """收下讀到的"""
            library.plan(step.plans) if isinstance(step, Found) else library.add(step)
        reading = self.core.read_old(folder)
        with self.assertRaises(Stopped):
            reading.read(Watch(lambda: len(library.pieces) == 2), take)
        self.assertEqual([type(each) for each in self.take(library)], [Placed, Placed])
        reading.close()


if __name__ == "__main__":
    unittest.main()
