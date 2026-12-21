# -*- coding: utf-8 -*-
"""
整理譜庫的測試：對假 Google 驗證整理的計畫只讀不寫，已登記的曲目資料夾搬進「樂譜」並照規則改名
（多版本的收進同一個曲目資料夾），人取的名稱預設不改，還沒登記的資料夾可以登記、移到「雜項」或不動，
混在一起的樂章依分譜登記分進樂章資料夾，中途失敗後再按一次補齊，整理完再跑一次沒有預設勾選的項目
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from core.catalog_constants import SHEET_COMPOSERS, SHEET_EDITIONS, SHEET_MOVEMENTS, SHEET_PARTS, SHEET_PIECES
from core.catalog_errors import CatalogError, CatalogErrorKind
from core.catalog_reorganize import (
    FolderNote, FolderTarget, NewPiece, ReorganizeChoices, ReorganizePlan, reorganize_summary,
)
from fake_google_catalog import ROOT
from services.catalog_service import PendingReorganize
from test_catalog_folders import MISC_KEY, FoldersTestCase
from test_catalog_link import records
from test_catalog_service import add_row


class ReorganizeTestCase(FoldersTestCase):
    """中文標題的譜庫目錄，根目錄已有「樂譜」，作曲家有黃貽鈞、穆索斯基"""

    def setUp(self):
        super().setUp()
        self.scores = self.catalog.scores_folder(self.root)
        add_row(self.google, SHEET_COMPOSERS, id="c1", name="黃貽鈞")
        add_row(self.google, SHEET_COMPOSERS, id="c2", name="穆索斯基")
        self._pieces = 0

    def piece(self, title: str, composer_id: str = "c1", arranger: str = "", folders=None, **values: str) -> str:
        """在譜庫目錄加一首曲目，folders 是它各版本的（資料夾名稱，上層資料夾 ID，版本名稱）；回傳曲目 ID"""
        self._pieces += 1
        piece_id = f"p{self._pieces}"
        add_row(self.google, SHEET_PIECES, id=piece_id, title=title, composer_id=composer_id, arranger=arranger,
                **values)
        for number, (name, parent, label) in enumerate(folders or [], 1):
            folder = self.google.drive.add_folder(name, parent)
            self.google.drive.add_file("總譜.pdf", folder)
            add_row(self.google, SHEET_EDITIONS, id=f"{piece_id}-e{number}", piece_id=piece_id,
                    edition_label=label, drive_folder_id=folder)
        return piece_id

    def folder_of(self, edition_id: str):
        """版本記的資料夾現在的樣子"""
        return self.edition_folder(edition_id)

    def plan(self) -> ReorganizePlan:
        """以另一台電腦算出整理的計畫"""
        return self.another_computer().reorganize_plan(self.root)

    def run_plan(self, plan: ReorganizePlan, choices: ReorganizeChoices = None) -> None:
        """照計畫整理（省略 choices 時照預設的勾選）"""
        self.catalog.reorganize(PendingReorganize(plan, choices or plan.default_choices()))

    def steps(self, plan: ReorganizePlan) -> dict:
        """計畫裡每個要動的資料夾，依目前的名稱"""
        return {step.current_name: step for card in plan.cards for step in card.folders}

    def drive_state(self) -> dict:
        """Drive 上每個檔與資料夾的名稱、所在資料夾與在不在垃圾桶"""
        return {f.id: (f.name, f.parents, f.trashed) for f in self.google.drive.everything()}


class TestPlanIsReadOnly(ReorganizeTestCase):
    """算計畫只讀譜庫目錄與 Drive"""

    def test_planning_changes_nothing_on_drive_or_in_the_sheets(self):
        self.piece("花好月圓", arranger="彭修文", folders=[("花好月圓", self.root, "")])
        self.google.drive.add_folder("交接文件", self.root)
        drive, writes = self.drive_state(), len(self.google.sheets.writes)
        self.plan()
        self.assertEqual(self.drive_state(), drive)
        self.assertEqual(len(self.google.sheets.writes), writes)

    def test_planning_without_a_scores_folder_does_not_create_it(self):
        self.google.drive.trash(self.scores)
        self.piece("花好月圓", arranger="彭修文", folders=[("花好月圓", self.root, "")])
        drive = self.drive_state()
        plan = self.plan()
        self.assertEqual(self.drive_state(), drive)
        self.assertEqual(self.steps(plan)["花好月圓"].target, FolderTarget.SCORES)


class TestPieceFolders(ReorganizeTestCase):
    """只有一個版本的曲目：資料夾搬進「樂譜」，名稱照規則"""

    def test_a_folder_in_the_root_moves_into_scores_under_the_rule_name(self):
        piece_id = self.piece("花好月圓", arranger="彭修文", folders=[("花好月圓", self.root, "")])
        folder = self.folder_of(f"{piece_id}-e1")
        plan = self.plan()
        step = self.steps(plan)["花好月圓"]
        self.assertEqual((step.name, step.checked, step.note), ("花好月圓（彭修文 編曲）", True, FolderNote.TO_SCORES))
        self.assertEqual(step.path, ("", "花好月圓"))
        self.assertEqual(step.files, 1)
        self.run_plan(plan)
        moved = self.folder_of(f"{piece_id}-e1")
        self.assertEqual((moved.id, moved.name, moved.parents), (folder.id, "花好月圓（彭修文 編曲）", (self.scores,)))
        self.assertEqual(self.names_in(moved.id), ["總譜.pdf"])

    def test_a_folder_nested_elsewhere_shows_its_whole_path(self):
        concert = self.google.drive.add_folder("112-2 春季公演", self.root)
        self.piece("喜洋洋", folders=[("喜洋洋", concert, "")])
        step = self.steps(self.plan())["喜洋洋"]
        self.assertEqual(step.path, ("", "112-2 春季公演", "喜洋洋"))
        self.assertEqual(step.name, "喜洋洋（黃貽鈞）")

    def test_a_folder_already_following_the_rule_is_not_listed(self):
        self.piece("花好月圓", arranger="彭修文", folders=[("花好月圓（彭修文 編曲）", self.scores, "")])
        self.assertEqual(self.plan().cards, ())

    def test_a_hand_named_folder_in_scores_is_listed_but_not_checked(self):
        piece_id = self.piece("花好月圓", arranger="彭修文", folders=[("花好月圓 給新生", self.scores, "")])
        plan = self.plan()
        step = self.steps(plan)["花好月圓 給新生"]
        self.assertEqual((step.checked, step.note, step.name), (False, FolderNote.NAMED_BY_HAND, "花好月圓（彭修文 編曲）"))
        self.run_plan(plan)
        self.assertEqual(self.folder_of(f"{piece_id}-e1").name, "花好月圓 給新生")
        again = self.plan()
        self.assertEqual(self.steps(again)["花好月圓 給新生"].checked, False)
        self.assertEqual(again.default_choices(), ReorganizeChoices())

    def test_a_checked_hand_named_folder_is_renamed(self):
        piece_id = self.piece("花好月圓", arranger="彭修文", folders=[("花好月圓 給新生", self.scores, "")])
        plan = self.plan()
        step = self.steps(plan)["花好月圓 給新生"]
        self.run_plan(plan, ReorganizeChoices(names={step.folder_id: step.name}))
        self.assertEqual(self.folder_of(f"{piece_id}-e1").name, "花好月圓（彭修文 編曲）")

    def test_unchecked_rows_stay_and_edited_names_are_used(self):
        first = self.piece("花好月圓", arranger="彭修文", folders=[("花好月圓", self.root, "")])
        second = self.piece("喜洋洋", folders=[("喜洋洋", self.root, "")])
        plan = self.plan()
        steps = self.steps(plan)
        self.run_plan(plan, ReorganizeChoices(names={steps["喜洋洋"].folder_id: "喜洋洋 113 迎新"}))
        self.assertEqual(self.folder_of(f"{first}-e1").parents, (self.root,))
        self.assertEqual(self.folder_of(f"{first}-e1").name, "花好月圓")
        moved = self.folder_of(f"{second}-e1")
        self.assertEqual((moved.name, moved.parents), ("喜洋洋 113 迎新", (self.scores,)))
        # 改過的名稱是人取的：下次整理預設不改回來
        self.assertFalse(self.steps(self.plan())["喜洋洋 113 迎新"].checked)

    def test_the_scores_folder_is_created_when_it_is_missing(self):
        self.google.drive.trash(self.scores)
        piece_id = self.piece("花好月圓", arranger="彭修文", folders=[("花好月圓", self.root, "")])
        self.run_plan(self.plan())
        scores = self.settings()["樂譜資料夾"]
        self.assertNotEqual(scores, self.scores)
        self.assertEqual(self.folder_of(f"{piece_id}-e1").parents, (scores,))

    def test_ids_and_registrations_do_not_change(self):
        self.piece("花好月圓", arranger="彭修文", folders=[("花好月圓", self.root, "")])
        before = (records(self.google, SHEET_PIECES), records(self.google, SHEET_EDITIONS))
        self.run_plan(self.plan())
        self.assertEqual((records(self.google, SHEET_PIECES), records(self.google, SHEET_EDITIONS)), before)


class TestSeveralEditions(ReorganizeTestCase):
    """有兩個以上版本的曲目：各版本收進同一個曲目資料夾，各用版本名稱"""

    def test_editions_in_the_root_go_into_a_new_piece_folder(self):
        piece_id = self.piece("展覽會之畫", composer_id="c2", arranger="拉威爾", folders=[
            ("展覽會之畫-拉威爾", self.root, "甲出版社版"), ("展覽會之畫 乙版", self.root, "乙出版社版"),
        ])
        plan = self.plan()
        (card,) = plan.cards
        self.assertEqual(card.piece_folder_name, "展覽會之畫（拉威爾 編曲）")
        self.assertEqual([(s.name, s.target, s.checked, s.note) for s in card.folders], [
            ("甲出版社版", FolderTarget.PIECE_FOLDER, True, FolderNote.INTO_PIECE_FOLDER),
            ("乙出版社版", FolderTarget.PIECE_FOLDER, True, FolderNote.INTO_PIECE_FOLDER),
        ])
        self.run_plan(plan)
        (piece_folder,) = self.google.drive.children(self.scores)
        self.assertEqual(piece_folder.name, "展覽會之畫（拉威爾 編曲）")
        self.assertEqual(self.names_in(piece_folder.id), ["乙出版社版", "甲出版社版"])
        self.assertEqual(self.folder_of(f"{piece_id}-e1").parents, (piece_folder.id,))
        self.assertEqual(self.plan().cards, ())

    def test_editions_join_the_existing_piece_folder(self):
        piece_folder = self.google.drive.add_folder("展覽會之畫（拉威爾 編曲）", self.scores)
        piece_id = self.piece("展覽會之畫", composer_id="c2", arranger="拉威爾", folders=[
            ("甲出版社版", piece_folder, "甲出版社版"), ("乙版", self.root, "乙出版社版"),
        ])
        plan = self.plan()
        self.assertEqual(list(self.steps(plan)), ["乙版"])
        self.run_plan(plan)
        moved = self.folder_of(f"{piece_id}-e2")
        self.assertEqual((moved.name, moved.parents), ("乙出版社版", (piece_folder,)))
        self.assertEqual(self.names_in(self.scores), ["展覽會之畫（拉威爾 編曲）"])

    def test_an_edition_misplaced_inside_another_piece_folder_is_not_taken_for_its_piece_folder(self):
        moon = self.piece("花好月圓", arranger="彭修文", folders=[("花好月圓（彭修文 編曲）", self.scores, "")])
        moon_folder = self.folder_of(f"{moon}-e1").id
        ravel = self.piece("展覽會之畫", composer_id="c2", arranger="拉威爾", folders=[
            ("甲出版社版", moon_folder, "甲出版社版"), ("乙版", self.root, "乙出版社版"),
        ])
        (card,) = self.plan().cards
        self.assertEqual((card.piece_id, card.piece_folder_id), (ravel, ""))
        self.run_plan(self.plan())
        self.assertEqual(self.names_in(moon_folder), ["總譜.pdf"])
        self.assertEqual(self.names_in(self.scores), ["展覽會之畫（拉威爾 編曲）", "花好月圓（彭修文 編曲）"])

    def test_an_empty_folder_named_like_the_piece_folder_is_used_as_it(self):
        left = self.google.drive.add_folder("展覽會之畫（拉威爾 編曲）", self.scores)
        piece_id = self.piece("展覽會之畫", composer_id="c2", arranger="拉威爾", folders=[
            ("甲版", self.root, "甲出版社版"), ("乙版", self.root, "乙出版社版"),
        ])
        plan = self.plan()
        (card,) = plan.cards
        self.assertEqual(card.piece_folder_id, left)
        self.assertEqual(plan.loose, ())
        self.run_plan(plan)
        self.assertEqual(self.names_in(self.scores), ["展覽會之畫（拉威爾 編曲）"])
        self.assertEqual(self.folder_of(f"{piece_id}-e1").parents, (left,))

    def test_a_folder_with_contents_named_like_the_piece_folder_is_not_used_and_stays_unregistered(self):
        own = self.google.drive.add_folder("展覽會之畫（拉威爾 編曲）", self.scores)
        self.google.drive.add_file("排練筆記.docx", own)
        piece_id = self.piece("展覽會之畫", composer_id="c2", arranger="拉威爾", folders=[
            ("甲版", self.root, "甲出版社版"), ("乙版", self.root, "乙出版社版"),
        ])
        plan = self.plan()
        (card,) = plan.cards
        self.assertEqual(card.piece_folder_id, "")
        self.assertEqual([folder.folder_id for folder in plan.loose], [own])
        self.run_plan(plan)
        self.assertEqual(self.names_in(own), ["排練筆記.docx"])
        piece_folder = self.folder_of(f"{piece_id}-e1").parents[0]
        self.assertNotEqual(piece_folder, own)
        self.assertEqual(self.google.drive.file(piece_folder).parents, (self.scores,))
        self.assertIn(own, [folder.folder_id for folder in self.plan().loose])

    def test_hand_named_piece_and_edition_folders_are_listed_but_not_checked(self):
        piece_folder = self.google.drive.add_folder("展覽會之畫 拉威爾", self.scores)
        self.piece("展覽會之畫", composer_id="c2", arranger="拉威爾", folders=[
            ("甲出版社版", piece_folder, "甲出版社版"), ("乙版（手改）", piece_folder, "乙出版社版"),
        ])
        plan = self.plan()
        steps = self.steps(plan)
        self.assertEqual(
            [(name, s.name, s.checked, s.note) for name, s in steps.items()],
            [("展覽會之畫 拉威爾", "展覽會之畫（拉威爾 編曲）", False, FolderNote.NAMED_BY_HAND),
             ("乙版（手改）", "乙出版社版", False, FolderNote.NAMED_BY_HAND_IN_PIECE_FOLDER)],
        )
        self.assertEqual(plan.default_choices(), ReorganizeChoices())


class TestLooseFolders(ReorganizeTestCase):
    """還沒登記的資料夾：預設不動，可以登記為曲目或移到「雜項」"""

    def setUp(self):
        super().setUp()
        self.handover = self.google.drive.add_folder("交接文件", self.root)
        self.google.drive.add_file("交接.pdf", self.handover)
        self.jianghe = self.google.drive.add_folder("江河水", self.scores)

    def loose(self, plan: ReorganizePlan) -> dict:
        """計畫裡還沒登記的資料夾，依名稱"""
        return {folder.name: folder for folder in plan.loose}

    def test_unregistered_folders_in_the_root_and_scores_are_listed_and_left_by_default(self):
        misc = self.catalog.misc_folder(self.root)
        self.google.drive.add_folder("舊東西", misc)
        plan = self.plan()
        loose = self.loose(plan)
        self.assertEqual(sorted(loose), ["交接文件", "江河水"])
        self.assertEqual((loose["交接文件"].path, loose["交接文件"].files), (("", "交接文件"), 1))
        self.assertEqual(loose["江河水"].path, ("", "樂譜", "江河水"))
        drive = self.drive_state()
        self.run_plan(plan)
        self.assertEqual(self.drive_state(), drive)

    def test_a_folder_holding_registered_folders_is_not_unregistered(self):
        concert = self.google.drive.add_folder("112-2 春季公演", self.root)
        self.piece("喜洋洋", folders=[("喜洋洋", concert, "")])
        self.assertNotIn("112-2 春季公演", self.loose(self.plan()))

    def test_moving_to_misc_creates_it_when_missing(self):
        plan = self.plan()
        self.run_plan(plan, ReorganizeChoices(misc=(self.handover,)))
        misc = self.settings()[MISC_KEY]
        self.assertEqual(self.google.drive.file(self.handover).parents, (misc,))
        self.assertEqual(self.names_in(misc), ["交接文件"])
        self.assertNotIn("交接文件", self.loose(self.plan()))

    def test_registering_makes_a_piece_and_puts_its_folder_in_scores_under_the_rule_name(self):
        plan = self.plan()
        self.run_plan(plan, ReorganizeChoices(register={
            self.handover: NewPiece("江河水", composer="穆索斯基"),
            self.jianghe: NewPiece("江河水", composer="劉文金", arranger="彭修文"),
        }))
        pieces = {(p["title"], p["arranger"]): p for p in records(self.google, SHEET_PIECES)}
        self.assertEqual(sorted(pieces), [("江河水", ""), ("江河水", "彭修文")])
        editions = {e["drive_folder_id"]: e for e in records(self.google, SHEET_EDITIONS)}
        self.assertEqual(editions[self.handover]["piece_id"], pieces[("江河水", "")]["id"])
        self.assertEqual(self.google.drive.file(self.handover).parents, (self.scores,))
        self.assertEqual(self.names_in(self.scores), ["江河水（彭修文 編曲）", "江河水（穆索斯基）"])
        again = self.plan()
        self.assertEqual((again.cards, again.loose), ((), ()))

    def test_misc_itself_never_appears(self):
        self.catalog.misc_folder(self.root)
        plan = self.another_computer().reorganize_plan(self.root)
        self.assertNotIn("雜項", self.loose(plan))


class MixedMovementsTestCase(ReorganizeTestCase):
    """「春江花月夜（黃貽鈞）」唯一的版本，資料夾已在「樂譜」、名稱照規則；兩個樂章存入時混在一起：
    版本資料夾裡兩份「總譜.pdf」、「分譜」裡兩份「二胡 I.pdf」，各登記到自己的樂章，另有一份沒登記的「指揮筆記.pdf」"""

    def setUp(self):
        super().setUp()
        self.piece_id = self.piece("春江花月夜", folders=[("春江花月夜（黃貽鈞）", self.scores, "")])
        self.edition = f"{self.piece_id}-e1"
        self.folder = self.folder_of(self.edition).id
        for item in self.google.drive.children(self.folder):
            self.google.drive.trash(item.id)
        add_row(self.google, SHEET_MOVEMENTS, id="m1", piece_id=self.piece_id, movement_number="1", name="江樓鐘鼓",
                sort_order="1")
        add_row(self.google, SHEET_MOVEMENTS, id="m2", piece_id=self.piece_id, movement_number="2", name="花影層疊",
                sort_order="2")
        self.parts_folder = self.google.drive.add_folder("分譜", self.folder)
        self.files = {}
        for movement in ("m1", "m2"):
            self.files[(movement, "總譜")] = self.register(movement, "總譜.pdf", self.folder, is_score="TRUE")
            self.files[(movement, "二胡 I")] = self.register(movement, "二胡 I.pdf", self.parts_folder,
                                                             instrument_name="二胡 I")
        self.notes = self.google.drive.add_file("指揮筆記.pdf", self.folder)

    def register(self, movement_id: str, name: str, parent: str, **values: str) -> str:
        """在 parent 放一份檔並登記到這個版本的 movement_id（整首為空字串），回傳檔案 ID"""
        file_id = self.google.drive.add_file(name, parent, f"{movement_id} {name}".encode())
        add_row(self.google, SHEET_PARTS, id=f"{movement_id or 'whole'}-{name}", edition_id=self.edition,
                movement_id=movement_id, drive_file_id=file_id, file_name=name, **values)
        return file_id

    def path_of(self, file_id: str) -> str:
        """Drive 上的檔在版本資料夾下的路徑（以 / 分隔）"""
        names = []
        item = self.google.drive.file(file_id)
        while item.id != self.folder:
            names.insert(0, item.name)
            item = self.google.drive.file(item.parents[0])
        return "/".join(names)

    def paths(self) -> dict:
        """各登記的檔與沒登記的檔現在在版本資料夾下的路徑"""
        return {**{key: self.path_of(file_id) for key, file_id in self.files.items()}, "notes": self.path_of(self.notes)}

    def split(self, plan: ReorganizePlan) -> dict:
        """計畫裡這首曲目各樂章要搬的：樂章資料夾名稱 → （勾不勾，各檔的檔名與整理後的子資料夾）"""
        (card,) = plan.cards
        return {s.name: (s.checked, sorted((f.name, f.folders) for f in s.files)) for s in card.movements}


class TestMixedMovements(MixedMovementsTestCase):
    """混在一起的樂章依分譜登記的樂章分進樂章資料夾，保留分譜、聲部組子資料夾；沒登記的檔不猜樂章"""

    def test_each_mixed_movement_is_listed_checked_and_unregistered_files_are_listed_as_staying(self):
        drive = self.drive_state()
        plan = self.plan()
        self.assertEqual(self.drive_state(), drive)
        (card,) = plan.cards
        self.assertEqual(card.folders, ())
        self.assertEqual(self.split(plan), {
            "1 江樓鐘鼓": (True, [("二胡 I.pdf", ("1 江樓鐘鼓", "分譜")), ("總譜.pdf", ("1 江樓鐘鼓",))]),
            "2 花影層疊": (True, [("二胡 I.pdf", ("2 花影層疊", "分譜")), ("總譜.pdf", ("2 花影層疊",))]),
        })
        self.assertEqual([u.names for u in card.unsorted], [("指揮筆記.pdf",)])
        self.assertEqual(sorted(plan.default_choices().movements), [(self.edition, "m1"), (self.edition, "m2")])


    def test_splitting_moves_each_file_into_its_movement_folder_keeping_parts_folders_ids_and_registration(self):
        parts = records(self.google, SHEET_PARTS)
        self.run_plan(self.plan())
        self.assertEqual(self.paths(), {
            ("m1", "總譜"): "1 江樓鐘鼓/總譜.pdf", ("m1", "二胡 I"): "1 江樓鐘鼓/分譜/二胡 I.pdf",
            ("m2", "總譜"): "2 花影層疊/總譜.pdf", ("m2", "二胡 I"): "2 花影層疊/分譜/二胡 I.pdf",
            "notes": "指揮筆記.pdf",
        })
        self.assertEqual(records(self.google, SHEET_PARTS), parts)
        again = self.plan()
        self.assertEqual(again.cards, ())
        self.assertEqual(again.default_choices(), ReorganizeChoices())

    def test_an_unchecked_movement_stays_and_is_listed_again(self):
        plan = self.plan()
        self.run_plan(plan, ReorganizeChoices(movements=((self.edition, "m1"),)))
        paths = self.paths()
        self.assertEqual((paths[("m1", "總譜")], paths[("m2", "總譜")]), ("1 江樓鐘鼓/總譜.pdf", "總譜.pdf"))
        self.assertEqual(paths[("m2", "二胡 I")], "分譜/二胡 I.pdf")
        self.assertEqual(list(self.split(self.plan())), ["2 花影層疊"])

    def test_an_existing_movement_folder_is_used_and_files_already_inside_are_not_listed(self):
        movement = self.google.drive.add_folder("1 江樓鐘鼓", self.folder)
        deposited = self.register("m1", "琵琶.pdf", movement, instrument_name="琵琶")
        self.run_plan(self.plan())
        self.assertEqual(self.names_in(self.folder), ["1 江樓鐘鼓", "2 花影層疊", "分譜", "指揮筆記.pdf"])
        self.assertEqual(self.names_in(movement), ["分譜", "琵琶.pdf", "總譜.pdf"])
        self.assertEqual(self.path_of(deposited), "1 江樓鐘鼓/琵琶.pdf")

    def test_files_registered_to_the_whole_piece_stay_in_the_edition_folder_and_are_not_listed(self):
        whole = self.register("", "樂隊總譜.pdf", self.folder, is_score="TRUE")
        plan = self.plan()
        (card,) = plan.cards
        self.assertEqual([u.names for u in card.unsorted], [("指揮筆記.pdf",)])
        self.assertNotIn(whole, [f.file_id for s in card.movements for f in s.files])
        self.run_plan(plan)
        self.assertEqual(self.path_of(whole), "樂隊總譜.pdf")

    def test_an_edition_folder_moving_into_scores_is_split_as_well(self):
        self.google.drive.rename_or_move(self.folder, name="春江花月夜", add_parent=self.root,
                                         remove_parents=[self.scores])
        plan = self.plan()
        (card,) = plan.cards
        self.assertEqual([step.current_name for step in card.folders], ["春江花月夜"])
        self.assertEqual(len(card.movements), 2)
        self.run_plan(plan)
        folder = self.google.drive.file(self.folder)
        self.assertEqual((folder.name, folder.parents), ("春江花月夜（黃貽鈞）", (self.scores,)))
        self.assertEqual(self.paths()[("m2", "二胡 I")], "2 花影層疊/分譜/二胡 I.pdf")

    def test_nothing_is_listed_when_no_registered_file_is_mixed(self):
        whole_piece = self.piece("喜洋洋", folders=[("喜洋洋（黃貽鈞）", self.scores, "")])
        add_row(self.google, SHEET_MOVEMENTS, id="j1", piece_id=whole_piece, movement_number="1", name="一")
        self.assertEqual([card.piece_id for card in self.plan().cards], [self.piece_id])


    def test_the_summary_counts_movement_folders_and_their_files(self):
        plan = self.plan()
        summary = reorganize_summary(plan, plan.default_choices())
        self.assertEqual(
            (summary.moves, summary.renames, summary.movement_folders, summary.movement_files), (0, 0, 2, 4),
        )
        one = reorganize_summary(plan, ReorganizeChoices(movements=((self.edition, "m2"),)))
        self.assertEqual((one.movement_folders, one.movement_files), (1, 2))


class TestMixedMovementsAgain(MixedMovementsTestCase):
    """分樂章中途失敗後，以同一批重送或重新算計畫再整理都補齊，不多出資料夾"""

    TIDY = {
        ("m1", "總譜"): "1 江樓鐘鼓/總譜.pdf", ("m1", "二胡 I"): "1 江樓鐘鼓/分譜/二胡 I.pdf",
        ("m2", "總譜"): "2 花影層疊/總譜.pdf", ("m2", "二胡 I"): "2 花影層疊/分譜/二胡 I.pdf",
        "notes": "指揮筆記.pdf",
    }

    def assert_tidy(self) -> None:
        """每份檔都在該在的地方，每個樂章資料夾只有一個"""
        self.assertEqual(self.paths(), self.TIDY)
        self.assertEqual(self.names_in(self.folder), ["1 江樓鐘鼓", "2 花影層疊", "分譜", "指揮筆記.pdf"])
        for movement in self.google.drive.children(self.folder):
            if movement.name[0].isdigit():
                self.assertEqual(self.names_in(movement.id), ["分譜", "總譜.pdf"])

    def test_sending_the_same_pending_again_after_any_failed_request_finishes_the_rest(self):
        for applied in (False, True):
            for number in range(1, 16):
                with self.subTest(applied=applied, number=number):
                    self.setUp()
                    pending = PendingReorganize(self.plan(), self.plan().default_choices())
                    self.google.fail_at(self.google.requests + number, CatalogErrorKind.OFFLINE, applied=applied)
                    try:
                        self.catalog.reorganize(pending)
                    except CatalogError:
                        self.catalog.reorganize(pending)
                    self.assert_tidy()

    def test_planning_again_after_a_failure_finishes_the_rest_and_then_lists_nothing(self):
        for applied in (False, True):
            for number in range(1, 17):
                with self.subTest(applied=applied, number=number):
                    self.setUp()
                    self.google.fail_at(self.google.requests + number, CatalogErrorKind.OFFLINE, applied=applied)
                    try:
                        self.run_plan(self.plan())
                    except CatalogError:
                        self.run_plan(self.plan())
                    self.assert_tidy()
                    again = self.plan()
                    self.assertEqual((again.cards, again.default_choices()), ((), ReorganizeChoices()))


class TestRunAgain(ReorganizeTestCase):
    """中途失敗或取消後再按一次只剩還沒做的；整理完再跑一次沒有預設勾選的項目"""

    def setUp(self):
        super().setUp()
        self.piece("花好月圓", arranger="彭修文", folders=[("花好月圓", self.root, "")])
        self.ravel = self.piece("展覽會之畫", composer_id="c2", arranger="拉威爾", folders=[
            ("展覽會之畫-拉威爾", self.root, "甲出版社版"), ("展覽會之畫 乙版", self.root, "乙出版社版"),
        ])
        self.google.drive.add_folder("交接文件", self.root)

    def tidy(self) -> dict:
        """整理好的樣子：「樂譜」與曲目資料夾裡的名稱"""
        piece_folder = next(f for f in self.google.drive.children(self.scores) if f.name.startswith("展覽會"))
        return {"scores": self.names_in(self.scores), "piece": self.names_in(piece_folder.id)}

    def test_sending_the_same_pending_again_after_any_failed_request_finishes_the_rest(self):
        for applied in (False, True):
            for number in range(1, 17):
                with self.subTest(applied=applied, number=number):
                    self.setUp()
                    pending = PendingReorganize(self.plan(), self.plan().default_choices())
                    self.google.fail_at(self.google.requests + number, CatalogErrorKind.OFFLINE, applied=applied)
                    try:
                        self.catalog.reorganize(pending)
                    except CatalogError:
                        self.catalog.reorganize(pending)
                    self.assertEqual(self.tidy(), {
                        "scores": ["展覽會之畫（拉威爾 編曲）", "花好月圓（彭修文 編曲）"],
                        "piece": ["乙出版社版", "甲出版社版"],
                    })

    def test_planning_again_after_a_failure_lists_only_what_is_left(self):
        for applied in (False, True):
            for number in range(1, 17):
                with self.subTest(applied=applied, number=number):
                    self.setUp()
                    self.google.fail_at(self.google.requests + number, CatalogErrorKind.OFFLINE, applied=applied)
                    try:
                        self.run_plan(self.plan())
                    except CatalogError:
                        self.run_plan(self.plan())
                    self.assertEqual(self.tidy(), {
                        "scores": ["展覽會之畫（拉威爾 編曲）", "花好月圓（彭修文 編曲）"],
                        "piece": ["乙出版社版", "甲出版社版"],
                    })
                    again = self.plan()
                    self.assertEqual(again.cards, ())
                    self.assertEqual(again.default_choices(), ReorganizeChoices())

    def test_the_summary_counts_what_the_choices_will_do(self):
        plan = self.plan()
        handover = plan.loose[0].folder_id
        choices = plan.default_choices()
        summary = reorganize_summary(plan, ReorganizeChoices(choices.names, misc=(handover,)))
        self.assertEqual((summary.moves, summary.renames, summary.registers, summary.misc), (3, 3, 0, 1))


if __name__ == "__main__":
    unittest.main()
