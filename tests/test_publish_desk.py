# -*- coding: utf-8 -*-
"""
發譜到一場演出的資料夾：對譜庫核心與假 HuaXia，沒有畫面

看的都是外面看得到的：華夏上的資料夾、曲目、聲部、譜，這台電腦記的發了沒有，與送到 Google 的發譜紀錄。
"""
import json
import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from core.catalog_errors import CatalogErrorKind
from core.concerts import Pick
from core.constants import LOCALE_EN
from core.models import Headcount
from core.on_huaxia import OnHuaXia
from core.piece_info import InfoField
from core.publish_contents import Change, PublishState
from core.publish_log import PublishAction, PublishRecord
from core.publish_state import CountChoice, KeptCount
from core.score_moves import planned_moves
from core.score_turns import TURN_LEFT
from services.file_service import FileService
from services.huaxia_account import HuaXiaAccount
from services.huaxia_auth_service import AccountStanding
from services.preferences_service import PreferencesService
from services.huaxia_trouble import Halt, Trouble
from services.publish_desk import PublishDesk, Unnamed
from services.publish_plan import huaxia_piece_id
from services.publish_sheet import Problem
from tests.catalog_core_case import CoreTestCase, GoogleCoreTestCase, add_places
from tests.fake_officer import FakeOfficer
from tests.manual_jobs import ManualJobs
from tests.memory_keyring import MemoryKeyring


class PublishDeskCase(CoreTestCase):
    """譜庫有望春風與茉莉花；一位登入過的幹部"""

    def setUp(self):
        super().setUp()
        self.officer = FakeOfficer()
        self.officer.sign_in()
        self.addCleanup(self.officer.browser.finish)
        self.huaxia = self.officer.huaxia
        self.jobs = ManualJobs()
        self.core = self.open()
        self.chunfeng = self.import_into(self.core, self.folder(
            "望春風", "00-望春風-總譜.pdf", "01-望春風-梆笛.pdf", "02-望春風-二胡.pdf",
        ))
        self.moli = self.import_into(self.core, self.folder("茉莉花", "01-茉莉花-琵琶.pdf"))
        self.set_count(self.chunfeng, "梆笛", "2")
        self.set_count(self.chunfeng, "二胡", "6-8")
        self.desk = self.open_desk(self.core)

    def open_desk(self, core) -> PublishDesk:
        """打開程式時的工作檯；一次只傳一份，斷線才斷在說好的地方"""
        preferences = PreferencesService(os.path.join(self.temporary, "preferences.json"))
        return PublishDesk(core, HuaXiaAccount(self.officer.auth(), preferences), FileService(), self.jobs, workers=1)

    def reopen(self) -> None:
        """關掉泠靈再打開；背後排著的都不做了"""
        self.jobs = ManualJobs(self.jobs.now())
        self.core = self.open()
        self.desk = self.open_desk(self.core)

    def voice(self, piece_id: str, name: str):
        """樂器表的一列"""
        return next(voice for voice in self.core.view.piece(piece_id).voices if voice.name == name)

    def set_count(self, piece_id: str, name: str, count: str) -> None:
        """譜上一個聲部幾個人"""
        self.core.set_headcount(self.voice(piece_id, name).part_id, Headcount.parse(count))

    def put_new_score(self, name: str) -> None:
        """望春風的一個聲部換一份新的譜"""
        path = os.path.join(self.folder(f"新的{len(os.listdir(self.outside))}", f"{name}.pdf"), f"{name}.pdf")
        self.core.put_score(self.chunfeng, "", self.voice(self.chunfeng, name).part_id, path)

    def add_concert(self, name: str, day: str = "2027-07-17", *pieces: str) -> str:
        """開一場，排好曲目"""
        concert_id = self.core.add_concert(name, day, "中山堂")
        self.core.add_to_program(concert_id, [Pick(piece_id) for piece_id in pieces or (self.chunfeng, self.moli)])
        return concert_id

    def rows(self, concert_id: str) -> list:
        """曲目單的每一列（演出紀錄的編號）"""
        return list(self.core.view.concerts.concert(concert_id).ids)

    def publish(self, concert_id: str, *performance_ids: str, event_id: str = "", choices=None) -> None:
        """照發譜頁上看到的發：先勾好的，或這幾首，做到完為止；choices 是人改選的：分譜的編號，或（哪一列，分譜的編號）→ 照泠靈的"""
        rows, picked, choices = self.desk.sheet(concert_id).rows, {}, choices or {}
        for row, question in ((row, question) for row in rows for question in row.questions):
            part_id = question.part_ids[0]
            uses_ours = choices.get((row.performance_id, part_id), choices.get(part_id, question.uses_ours))
            picked.setdefault(row.performance_id, {}).update(question.chosen(uses_ours))
        lost = {row.performance_id: row.lost for row in rows}
        self.desk.start(concert_id, performance_ids or [row.performance_id for row in rows if row.is_due], event_id, picked, lost)
        self.jobs.finish()

    def states(self, concert_id: str) -> list:
        """曲目單每一列發了沒有"""
        return [row.state for row in self.core.view.concerts.concert(concert_id).rows]

    def there(self, title: str) -> list:
        """華夏上叫這個曲名的每一首：每個聲部的（名稱、人數、登記了幾份譜），總譜在最前面"""
        found = []
        for piece in self.huaxia.tables["pieces"]:
            if piece["title"] != title:
                continue
            parts = sorted((row for row in self.huaxia.tables["piece_parts"] if row["piece_id"] == piece["id"]), key=lambda row: row["sort"])
            scores = [row for row in self.huaxia.tables["scores"] if row["piece_id"] == piece["id"]]
            found.append([("總譜", "", sum(row["part_id"] is None for row in scores))] + [
                (part["name"], part["needed"], sum(row["part_id"] == part["id"] for row in scores)) for part in parts
            ])
        return found


class TestFirstTime(PublishDeskCase):
    """第一次發一場"""

    def test_each_piece_gets_its_own_place_in_a_folder_named_after_the_concert(self):
        concert_id = self.add_concert("夏季公演 臺北場")
        self.assertEqual(self.states(concert_id), [PublishState.UNSENT] * 2)
        self.publish(concert_id)
        self.assertEqual(self.huaxia.folder("夏季公演 臺北場"), ["望春風", "茉莉花"])
        self.assertEqual(self.there("望春風"), [[("總譜", "", 1), ("梆笛", "2", 1), ("二胡", "6-8", 1)]])
        self.assertEqual(self.states(concert_id), [PublishState.SENT] * 2)
        self.assertEqual(self.desk.take_ended().count, 2)

    def test_the_program_order_is_kept_even_for_what_is_not_sent_yet(self):
        concert_id = self.add_concert("夏季公演 臺北場")
        first, second = self.rows(concert_id)
        self.publish(concert_id, second)
        self.assertEqual(self.states(concert_id), [PublishState.UNSENT, PublishState.SENT])
        self.publish(concert_id, first)
        self.assertEqual(self.huaxia.folder("夏季公演 臺北場"), ["望春風", "茉莉花"])

    def test_a_piece_lacking_scores_goes_out_with_every_part_and_says_which_are_lacking(self):
        self.core.drop_score(self.voice(self.chunfeng, "二胡").part_id)
        concert_id = self.add_concert("夏季公演 臺北場")
        row = self.desk.sheet(concert_id).rows[0]
        self.assertEqual((row.copies, row.lacking, row.is_due), (2, ("二胡",), True))
        self.publish(concert_id)
        self.assertEqual(self.there("望春風"), [[("總譜", "", 1), ("梆笛", "2", 1), ("二胡", "6-8", 0)]])

    def test_voices_not_used_in_this_concert_are_not_created(self):
        concert_id = self.add_concert("夏季公演 臺北場")
        self.core.set_stage_headcount(self.rows(concert_id)[0], self.voice(self.chunfeng, "二胡").part_id, Headcount(0))
        self.publish(concert_id)
        self.assertEqual(self.there("望春風"), [[("總譜", "", 1), ("梆笛", "2", 1)]])

    def test_a_concert_without_a_name_cannot_be_sent(self):
        concert_id = self.add_concert("")
        with self.assertRaises(Unnamed):
            self.desk.start(concert_id, self.rows(concert_id))
        self.jobs.finish()
        self.assertEqual(self.huaxia.tables["piece_folders"], [])

    def test_the_concert_on_the_same_day_is_picked_and_every_piece_hangs_on_it(self):
        self.officer.add_concert("高雄公演", "2027-07-24")
        taipei = self.officer.add_concert("臺北公演", "2027-07-17")
        concert_id = self.add_concert("夏季公演 臺北場")
        self.desk.look(concert_id)
        self.jobs.finish()
        sheet = self.desk.sheet(concert_id)
        self.assertEqual(([event.title for event in sheet.events], sheet.event_id), (["臺北公演", "高雄公演"], taipei))
        self.publish(concert_id, event_id=taipei)
        self.assertEqual({row["event_id"] for row in self.huaxia.tables["event_pieces"]}, {taipei})
        self.assertEqual(len(self.huaxia.tables["event_pieces"]), 2)

    def test_no_concert_is_picked_when_none_is_on_the_same_day(self):
        self.officer.add_concert("高雄公演", "2027-07-24")
        concert_id = self.add_concert("夏季公演 臺北場")
        self.desk.look(concert_id)
        self.jobs.finish()
        self.assertEqual(self.desk.sheet(concert_id).event_id, "")

    def test_an_event_chosen_later_also_takes_what_was_sent_before(self):
        concert_id = self.add_concert("夏季公演 臺北場")
        self.publish(concert_id)
        taipei = self.officer.add_concert("臺北公演", "2027-07-17")
        self.desk.look(concert_id)
        self.jobs.finish()
        self.assertFalse(self.desk.is_attached(concert_id, taipei))
        self.desk.start(concert_id, [], taipei)
        self.jobs.finish()
        self.assertEqual(len(self.huaxia.tables["event_pieces"]), 2)
        self.assertTrue(self.desk.is_attached(concert_id, taipei))

    def test_a_score_over_the_limit_is_stopped_first_and_says_where_it_is(self):
        concert_id = self.add_concert("夏季公演 臺北場")
        self.desk = PublishDesk(self.core, self.desk.account, FileService(), self.jobs, size_limit=10)
        row = self.desk.sheet(concert_id).rows[0]
        self.assertEqual((row.problem, row.names, row.is_due), (Problem.TOO_LARGE, ("", "梆笛", "二胡"), False))
        self.assertEqual((row.place.piece_id, row.place.voice), (self.chunfeng, ""))

    def test_a_piece_with_two_voices_of_the_same_name_is_stopped(self):
        self.core.add_voice(self.chunfeng, "", "二胡")
        concert_id = self.add_concert("夏季公演 臺北場")
        row = self.desk.sheet(concert_id).rows[0]
        self.assertEqual((row.problem, row.names), (Problem.REPEATED, ("二胡",)))

    def test_a_piece_without_anything_to_send_is_stopped(self):
        empty = self.core.create_piece("還沒整理的")
        concert_id = self.add_concert("夏季公演 臺北場", "2027-07-17", empty)
        self.assertEqual(self.desk.sheet(concert_id).rows[0].problem, Problem.EMPTY)


class TestGone(PublishDeskCase):
    """排好之後，演的那個樂章、版本或曲目從譜庫刪掉了：不能拿別的樂章、別的版本去發"""

    def setUp(self):
        super().setUp()
        self.core._change(lambda edits: add_places(edits, self.chunfeng))  # 另一個版本「手抄譜」，與 Ⅰ 水鄉綠野、Ⅱ 春雨
        piece = self.core.view.piece(self.chunfeng)
        self.one, self.two = (each.id for each in piece.places if each.id)
        self.copy = next(each.id for each in piece.all_editions if each.id != piece.edition_id)
        self.concert_id = self.core.add_concert("夏季公演 臺北場", "2027-07-17", "中山堂")
        self.core.add_to_program(self.concert_id, [
            Pick(self.chunfeng, self.one), Pick(self.chunfeng, self.two), Pick(self.chunfeng, "", self.copy), Pick(self.moli),
        ])
        self.ids = self.rows(self.concert_id)

    def delete(self, what: str) -> None:
        """從譜庫刪掉一個"""
        {
            "movement": lambda: self.core.remove_movement(self.one), "edition": lambda: self.core.remove_edition(self.copy),
            "piece": lambda: self.core.remove_piece(self.moli),
        }[what]()

    def test_it_is_listed_with_the_reason_and_cannot_be_sent(self):
        for what, place, problem in (
            ("movement", 0, Problem.GONE_MOVEMENT), ("edition", 2, Problem.GONE_EDITION), ("piece", 3, Problem.GONE_PIECE),
        ):
            with self.subTest(what=what):
                self.doCleanups()
                self.setUp()
                self.delete(what)
                sheet = self.desk.sheet(self.concert_id)
                self.assertEqual([row.performance_id for row in sheet.rows], self.ids)
                self.assertEqual((sheet.rows[place].problem, sheet.rows[place].is_due), (problem, False))
                self.publish(self.concert_id, *self.ids)  # 硬要發也不發
                self.assertNotIn(huaxia_piece_id(self.ids[place]), {row["id"] for row in self.huaxia.tables["pieces"]})
                others = [row for row in sheet.rows if row.problem is None]
                self.assertEqual(len(self.huaxia.tables["pieces"]), len(others))
                self.assertEqual(self.states(self.concert_id)[place], PublishState.UNSENT)

    def test_what_is_deleted_while_sending_does_not_go_out(self):
        for what, place in (("movement", 0), ("edition", 2), ("piece", 3)):
            with self.subTest(what=what):
                self.doCleanups()
                self.setUp()
                self.desk.start(self.concert_id, self.ids)
                self.jobs.step()
                self.delete(what)
                self.jobs.finish()
                self.assertNotIn(huaxia_piece_id(self.ids[place]), {row["id"] for row in self.huaxia.tables["pieces"]})
                ended = self.desk.take_ended()
                self.assertEqual((ended.count, ended.trouble, ended.failures), (len(self.huaxia.tables["pieces"]), None, ()))

    def test_what_is_left_after_a_cut_does_not_count_what_was_deleted_since(self):
        self.huaxia.drop_requests("GET", "/rest/v1/pieces", skip=1)
        self.desk.start(self.concert_id, self.ids)
        self.jobs.finish()
        self.assertEqual(self.desk.unfinished[0].left, tuple(self.ids))
        self.delete("movement")
        self.assertEqual(self.desk.unfinished[0].left, tuple(self.ids[1:]))
        self.desk.go_on(self.concert_id)
        self.jobs.finish()
        self.assertNotIn(huaxia_piece_id(self.ids[0]), {row["id"] for row in self.huaxia.tables["pieces"]})
        self.assertEqual(self.desk.unfinished, ())


class TestTwoConcerts(PublishDeskCase):
    """臺北、高雄兩場有同一首"""

    def setUp(self):
        super().setUp()
        self.taipei, self.kaohsiung = self.add_concert("臺北場"), self.add_concert("高雄場", "2027-07-24")
        self.erhu = self.voice(self.chunfeng, "二胡").part_id
        self.core.set_stage_headcount(self.rows(self.kaohsiung)[0], self.erhu, Headcount(4))
        self.publish(self.taipei)
        self.publish(self.kaohsiung)

    def pieces_in(self, name: str) -> list:
        """一個資料夾裡的曲目編號"""
        folder = next(row["id"] for row in self.huaxia.tables["piece_folders"] if row["name"] == name)
        return [row["piece_id"] for row in self.huaxia.tables["piece_folder_items"] if row["folder_id"] == folder]

    def test_each_has_its_own_with_its_own_headcounts(self):
        self.assertEqual(self.there("望春風"), [
            [("總譜", "", 1), ("梆笛", "2", 1), ("二胡", "6-8", 1)], [("總譜", "", 1), ("梆笛", "2", 1), ("二胡", "4", 1)],
        ])
        self.assertFalse(set(self.pieces_in("臺北場")) & set(self.pieces_in("高雄場")))

    def test_sending_one_again_leaves_the_other_as_it_was(self):
        before = [self.there("望春風")[1], self.pieces_in("高雄場")]
        self.core.set_stage_headcount(self.rows(self.taipei)[0], self.erhu, Headcount(0))
        self.publish(self.taipei)
        self.assertEqual(self.there("望春風")[0], [("總譜", "", 1), ("梆笛", "2", 1), ("二胡", "0", 0)])
        self.assertEqual([self.there("望春風")[1], self.pieces_in("高雄場")], before)
        self.assertEqual(self.states(self.kaohsiung), [PublishState.SENT] * 2)


class TestWhatChanged(PublishDeskCase):
    """跟上次發的差在哪裡"""

    def setUp(self):
        super().setUp()
        self.concert_id = self.add_concert("夏季公演 臺北場")
        self.publish(self.concert_id)
        self.first, self.second = self.rows(self.concert_id)

    def changes(self) -> dict:
        """第一首差在哪裡"""
        return dict(self.desk.sheet(self.concert_id).rows[0].difference.changes)

    def uploads(self) -> int:
        """傳過幾份"""
        return sum(each["method"] == "POST" and each["path"].startswith("/storage/v1/object/scores/") for each in self.huaxia.requests)

    def looked(self):
        """讀過華夏之後的發譜頁"""
        self.desk.look(self.concert_id)
        self.jobs.finish()
        return self.desk.sheet(self.concert_id)

    def test_nothing_is_ticked_when_nothing_changed(self):
        self.assertEqual([row.is_due for row in self.desk.sheet(self.concert_id).rows], [False, False])
        self.assertEqual(self.changes(), {})

    def test_headcounts_replaced_scores_and_unused_voices_are_named(self):
        erhu = self.voice(self.chunfeng, "二胡").part_id
        self.core.set_stage_headcount(self.first, erhu, Headcount(10))
        self.assertEqual(self.changes(), {Change.COUNT: ("二胡",)})
        self.put_new_score("梆笛")
        self.core.set_stage_headcount(self.first, erhu, Headcount(0))
        self.core.add_voice(self.chunfeng, "", "琵琶")
        self.assertEqual(self.changes(), {Change.REPLACED: ("梆笛",), Change.MORE: ("琵琶",), Change.UNUSED: ("二胡",)})
        self.assertEqual([row.is_due for row in self.desk.sheet(self.concert_id).rows], [True, False])
        self.assertEqual(self.states(self.concert_id), [PublishState.CHANGED, PublishState.SENT])


    def test_a_score_moved_to_another_piece_goes_there_when_sent_again(self):
        """發過之後把二胡的譜移到另一首：原本那首少了、那首多了，再發之後華夏上兩首都對；總譜與別的聲部不動"""
        view = self.core.view
        here, there = (view.piece(piece_id).place for piece_id in (self.chunfeng, self.moli))
        part_id = self.voice(self.chunfeng, "二胡").part_id
        self.core.move_scores(here, there, planned_moves(view.at(here), view.at(there), [part_id], view.book))
        differences = [dict(row.difference.changes) for row in self.desk.sheet(self.concert_id).rows]
        self.assertEqual(differences, [{Change.TAKEN: ("二胡",)}, {Change.MORE: ("二胡",)}])
        self.publish(self.concert_id)
        self.assertEqual(self.there("望春風"), [[("總譜", "", 1), ("梆笛", "2", 1), ("二胡", "6-8", 0)]])
        self.assertEqual(self.there("茉莉花"), [[("總譜", "", 0), ("琵琶", "1", 1), ("二胡", "6-8", 1)]])
        self.assertEqual(self.states(self.concert_id), [PublishState.SENT] * 2)

    def test_only_what_changed_is_sent(self):
        self.put_new_score("梆笛")
        before, uploads = {row["id"] for row in self.huaxia.tables["scores"]}, self.uploads()
        self.publish(self.concert_id)
        after = {row["id"] for row in self.huaxia.tables["scores"]}
        self.assertEqual((len(before - after), len(after - before), self.uploads() - uploads), (1, 1, 1))
        self.assertEqual(len(self.huaxia.objects), 4)  # 換掉的那一份也從 Storage 刪了
        self.assertEqual(self.states(self.concert_id), [PublishState.SENT] * 2)

    def about(self) -> tuple:
        """第一首在華夏上的曲名、作曲家與時長"""
        row = next(row for row in self.huaxia.tables["pieces"] if row["id"] == self.core.huaxia_piece(self.first))
        return row["title"], row["composer"], row["duration_min"]

    def set_info(self, field: InfoField, text: str) -> None:
        """改望春風的曲目資訊"""
        piece = self.core.view.piece(self.chunfeng)
        self.core.set_info(self.chunfeng, "", piece.edition_id, field, text)

    def test_title_composer_and_duration_follow_the_library(self):
        for field, text in ((InfoField.TITLE, "望春風（新編）"), (InfoField.COMPOSER, "鄧雨賢"), (InfoField.DURATION, "5:30")):
            self.set_info(field, text)
        self.assertEqual(self.states(self.concert_id)[0], PublishState.CHANGED)
        self.assertEqual(self.changes(), {Change.ABOUT: ("title", "composer", "minutes")})
        self.looked()
        self.publish(self.concert_id)
        self.assertEqual(self.about(), ("望春風（新編）", "鄧雨賢", 5.5))
        self.assertEqual(self.states(self.concert_id)[0], PublishState.SENT)
        self.assertEqual(self.huaxia.folder("夏季公演 臺北場"), ["望春風（新編）", "茉莉花"])
        self.assertTrue(self.looked().rows[0].difference.is_same)

    def test_a_title_others_changed_on_huaxia_is_left_and_told(self):
        row = next(row for row in self.huaxia.tables["pieces"] if row["title"] == "望春風")
        row.update(title="望春風（合唱）")
        sheet = self.looked()
        self.assertEqual((sheet.rows[0].about_there, sheet.rows[0].is_due), (("title",), False))
        self.set_info(InfoField.TITLE, "望春風（新編）")
        self.set_info(InfoField.COMPOSER, "鄧雨賢")
        self.publish(self.concert_id)
        self.assertEqual(self.about(), ("望春風（合唱）", "鄧雨賢", None))
        self.assertEqual(self.looked().rows[0].about_there, ("title",))

    def test_a_title_others_changed_just_now_is_left(self):
        self.set_info(InfoField.TITLE, "望春風（新編）")
        row = next(row for row in self.huaxia.tables["pieces"] if row["title"] == "望春風")
        self.huaxia.after("/rest/v1/event_pieces", lambda: self.huaxia.after("/rest/v1/scores", lambda: row.update(title="望春風（合唱）")))
        self.publish(self.concert_id)
        self.assertEqual(self.about()[0], "望春風（合唱）")

    def test_a_score_still_being_turned_goes_out_turned(self):
        """旋轉按過、還沒存的，發出去的是轉好的"""
        dizi = self.voice(self.chunfeng, "梆笛")
        self.core.rotating.turn(dizi.part_id, dizi.md5, [0], TURN_LEFT)
        self.desk.start(self.concert_id, [self.first])
        self.jobs.finish()
        turned = self.voice(self.chunfeng, "梆笛").md5
        self.assertNotEqual(turned, dizi.md5)
        with open(self.core.score_path(turned), "rb") as f:
            self.assertIn(f.read(), self.huaxia.objects.values())
        self.assertEqual(self.states(self.concert_id)[0], PublishState.SENT)

    def test_what_is_changed_while_sending_shows_as_changed_afterwards(self):
        erhu = self.voice(self.chunfeng, "二胡").part_id
        self.core.set_stage_headcount(self.first, erhu, Headcount(10))
        self.desk.start(self.concert_id, [self.first])
        self.core.set_stage_headcount(self.first, erhu, Headcount(12))
        self.jobs.finish()
        self.assertEqual(self.there("望春風")[0][2], ("二胡", "10", 1))
        self.assertEqual((self.states(self.concert_id)[0], self.changes()), (PublishState.CHANGED, {Change.COUNT: ("二胡",)}))

    def test_renaming_a_voice_is_not_a_change_and_does_not_make_a_second_part(self):
        self.core.rename_voice(self.voice(self.chunfeng, "二胡").part_id, "高胡")
        self.assertEqual(self.changes(), {})
        self.core.set_stage_headcount(self.first, self.voice(self.chunfeng, "高胡").part_id, Headcount(3))
        self.publish(self.concert_id)
        self.assertEqual(self.there("望春風")[0], [("總譜", "", 1), ("梆笛", "2", 1), ("二胡", "3", 1)])

    def test_the_language_of_voice_names_is_not_a_change_and_does_not_make_a_second_set(self):
        self.core.set_voice_language(LOCALE_EN)
        self.assertEqual(self.states(self.concert_id), [PublishState.SENT] * 2)
        self.assertEqual([row.is_due for row in self.looked().rows], [False, False])
        self.publish(self.concert_id, *self.rows(self.concert_id))
        there = [[("總譜", "", 1), ("梆笛", "2", 1), ("二胡", "6-8", 1)]]
        self.assertEqual((self.there("望春風"), self.uploads()), (there, 4))
        # 不記得對到哪一個時（人在試算表上改過、別台先發的）以名稱認，別種語言的也認得
        published = self.core.view.concerts.last_published(self.first).to_cell()
        self.core.note_published(self.first, self.core.huaxia_piece(self.first), published, "{}", "")
        self.core.set_stage_headcount(self.first, self.voice(self.chunfeng, "Erhu").part_id, Headcount(10))
        self.publish(self.concert_id)
        self.assertEqual(self.there("望春風"), [[("總譜", "", 1), ("梆笛", "2", 1), ("二胡", "10", 1)]])

    def test_new_voices_go_out_and_old_ones_are_told_in_the_language_chosen_now(self):
        self.core.set_voice_language(LOCALE_EN)
        self.core.remove_voice(self.voice(self.chunfeng, "Bangdi").part_id)
        self.core.add_voice(self.chunfeng, "", "琵琶")
        row = self.looked().rows[0]
        self.assertEqual(dict(row.difference.changes), {Change.MORE: ("Pipa",), Change.UNUSED: ("Bangdi",)})
        self.assertEqual(row.lacking, ("Pipa",))
        self.publish(self.concert_id)
        self.assertEqual([name for name, _count, _scores in self.there("望春風")[0]], ["總譜", "梆笛", "Pipa", "二胡"])

    def test_a_voice_deleted_and_added_again_by_the_same_name_is_the_same_one(self):
        md5 = self.voice(self.chunfeng, "二胡").md5
        part = next(row for row in self.huaxia.tables["piece_parts"] if row["name"] == "二胡")
        self.core.remove_voice(self.voice(self.chunfeng, "二胡").part_id)
        self.core.add_voice(self.chunfeng, "", "二胡")
        self.set_count(self.chunfeng, "二胡", "9")
        row = self.looked().rows[0]
        self.assertEqual((dict(row.difference.changes), row.questions), ({Change.TAKEN: ("二胡",), Change.COUNT: ("二胡",)}, ()))
        self.core.put_score(self.chunfeng, "", self.voice(self.chunfeng, "二胡").part_id, self.core.score_path(md5))
        self.assertEqual(self.changes(), {Change.COUNT: ("二胡",)})
        self.publish(self.concert_id)
        self.assertEqual(self.there("望春風"), [[("總譜", "", 1), ("梆笛", "2", 1), ("二胡", "9", 1)]])
        self.assertIn(part["id"], {row["id"] for row in self.huaxia.tables["piece_parts"]})
        self.assertTrue(self.looked().rows[0].difference.is_same)

    def test_a_voice_renamed_on_huaxia_then_deleted_and_added_again_is_the_same_one(self):
        """名稱在華夏上改過，分譜的編號在泠靈這邊也換了：譜留在原本那個聲部，不會再生一個"""
        md5 = self.voice(self.chunfeng, "二胡").md5
        part = next(row for row in self.huaxia.tables["piece_parts"] if row["name"] == "二胡")
        self.huaxia.rename_part(part["id"], "拉弦")
        self.core.remove_voice(self.voice(self.chunfeng, "二胡").part_id)
        self.core.add_voice(self.chunfeng, "", "二胡")
        self.set_count(self.chunfeng, "二胡", "6-8")
        self.core.put_score(self.chunfeng, "", self.voice(self.chunfeng, "二胡").part_id, self.core.score_path(md5))
        self.assertTrue(self.looked().rows[0].difference.is_same)
        self.publish(self.concert_id, self.first)
        self.assertEqual(self.there("望春風"), [[("總譜", "", 1), ("梆笛", "2", 1), ("拉弦", "6-8", 1)]])
        self.assertTrue(self.looked().rows[0].difference.is_same)

    def test_a_voice_deleted_and_added_again_then_not_used_gets_nobody_without_asking(self):
        """刪掉又加回來的發過一次，就有兩個編號記著同一個聲部；華夏上沒有人改過人數，不必問"""
        self.core.remove_voice(self.voice(self.chunfeng, "二胡").part_id)
        self.core.add_voice(self.chunfeng, "", "二胡")
        self.set_count(self.chunfeng, "二胡", "9")
        self.publish(self.concert_id)
        self.core.set_stage_headcount(self.first, self.voice(self.chunfeng, "二胡").part_id, Headcount(0))
        self.assertEqual(self.looked().rows[0].questions, ())
        self.publish(self.concert_id)
        self.assertEqual(self.there("望春風"), [[("總譜", "", 1), ("梆笛", "2", 1), ("二胡", "0", 0)]])

    def test_a_voice_deleted_from_the_library_is_not_needed_any_more(self):
        self.core.remove_voice(self.voice(self.chunfeng, "二胡").part_id)
        self.assertEqual(self.changes(), {Change.UNUSED: ("二胡",)})
        self.publish(self.concert_id)
        self.assertEqual(self.there("望春風")[0], [("總譜", "", 1), ("梆笛", "2", 1), ("二胡", "0", 0)])
        self.core.undo()
        self.publish(self.concert_id)
        self.assertEqual(self.there("望春風")[0], [("總譜", "", 1), ("梆笛", "2", 1), ("二胡", "6-8", 1)])

    def test_the_folder_follows_a_new_name_and_order(self):
        self.assertTrue(self.looked().is_placed)
        self.core.set_concert(self.concert_id, name="夏季公演 新北場")
        self.core.move_in_program([self.second], "")
        self.assertFalse(self.looked().is_placed)
        self.desk.start(self.concert_id, [])
        self.jobs.finish()
        self.assertEqual(self.huaxia.folder("夏季公演 新北場"), ["茉莉花", "望春風"])
        self.assertTrue(self.desk.sheet(self.concert_id).is_placed)

    def test_a_sent_piece_cannot_be_undone_off_the_program(self):
        other = self.core.add_concert("加演", "2027-08-01", "")
        self.core.add_to_program(other, [Pick(self.moli)])
        self.publish(other)
        self.core.undo()
        self.core.undo()
        self.assertEqual(self.states(other), [PublishState.SENT])


class TestWhatOthersDid(PublishDeskCase):
    """別人在華夏網頁上做的不刪也不蓋"""

    def setUp(self):
        super().setUp()
        self.concert_id = self.add_concert("夏季公演 臺北場")
        self.publish(self.concert_id)
        self.first = self.rows(self.concert_id)[0]
        self.piece = self.core.huaxia_piece(self.first)
        self.parts = {row["name"]: row["id"] for row in self.huaxia.tables["piece_parts"] if row["piece_id"] == self.piece}

    def look(self):
        """讀過華夏之後，第一首那一列"""
        self.desk.look(self.concert_id)
        self.jobs.finish()
        return self.desk.sheet(self.concert_id).rows[0]

    def huaxia_count(self, name: str, needed: str) -> None:
        """幹部在網頁上改了人數"""
        part = next(row for row in self.huaxia.tables["piece_parts"] if row["id"] == self.parts[name])
        part.update(needed=needed, needed_min=int(needed))

    def test_divisi_assignments_and_scores_put_by_others_stay(self):
        one, two = (self.huaxia.add_part(self.piece, name, parent_id=self.parts["二胡"]) for name in ("二胡 I", "二胡 II"))
        self.huaxia.assign(one, user_id="u1")
        self.huaxia.assign(two, ringer_id="r1")
        bowing = self.huaxia.add_score(self.piece, self.parts["二胡"], f"{self.piece}/{self.parts['二胡']}/17_弓法.pdf", "弓法")
        extra = self.huaxia.add_part(self.piece, "三弦")
        self.core.set_stage_headcount(self.first, self.voice(self.chunfeng, "二胡").part_id, Headcount(10))
        self.put_new_score("二胡")
        before = [dict(row) for row in self.huaxia.tables["part_assignments"]]
        self.publish(self.concert_id)
        rows = {row["id"]: row for row in self.huaxia.tables["piece_parts"]}
        self.assertEqual((rows[one]["parent_id"], rows[two]["parent_id"], extra in rows), (self.parts["二胡"], self.parts["二胡"], True))
        self.assertEqual(self.huaxia.tables["part_assignments"], before)
        self.assertIn(bowing, {row["id"] for row in self.huaxia.tables["scores"]})
        self.assertEqual(rows[self.parts["二胡"]]["needed"], "10")

    def test_unused_voices_keep_their_people_and_what_others_put_there(self):
        self.huaxia.assign(self.parts["二胡"], user_id="u1")
        bowing = self.huaxia.add_score(self.piece, self.parts["二胡"], f"{self.piece}/{self.parts['二胡']}/17_弓法.pdf", "弓法")
        self.core.set_stage_headcount(self.first, self.voice(self.chunfeng, "二胡").part_id, Headcount(0))
        self.publish(self.concert_id)
        self.assertEqual([row["id"] for row in self.huaxia.tables["scores"] if row["part_id"] == self.parts["二胡"]], [bowing])
        self.assertEqual(len(self.huaxia.tables["part_assignments"]), 1)

    def test_a_headcount_changed_on_huaxia_is_asked_about(self):
        self.huaxia_count("二胡", "12")
        question, = self.look().questions
        self.assertEqual((question.name, question.ours, question.theirs, question.uses_ours), ("二胡", "6-8", "12", False))
        self.assertFalse(self.desk.sheet(self.concert_id).rows[0].is_due)
        self.publish(self.concert_id, self.first)
        self.assertEqual(self.there("望春風")[0][2], ("二胡", "12", 1))
        self.assertEqual(self.look().questions, ())  # 留了就不再問
        self.core.set_stage_headcount(self.first, self.voice(self.chunfeng, "二胡").part_id, Headcount(10))
        question, = self.look().questions
        self.assertTrue(question.uses_ours)
        self.publish(self.concert_id)
        self.assertEqual(self.there("望春風")[0][2], ("二胡", "10", 1))

    def test_a_headcount_changed_after_looking_is_kept_and_told(self):
        """發譜頁上沒有要問的，按「發」之前別人剛好改了：先留他們的，做完說，發譜頁上照樣可以選"""
        voice = self.voice(self.chunfeng, "二胡").part_id
        self.core.set_stage_headcount(self.first, voice, Headcount(10))
        self.assertEqual(self.look().questions, ())
        self.huaxia_count("二胡", "12")
        self.publish(self.concert_id)
        self.assertEqual(self.there("望春風")[0][2], ("二胡", "12", 1))
        self.assertEqual(self.desk.take_ended().kept, (KeptCount("望春風", "二胡", "12"),))
        question, = self.desk.sheet(self.concert_id).rows[0].questions
        self.assertEqual((question.ours, question.theirs), ("10", "12"))
        self.publish(self.concert_id, self.first, choices={voice: True})
        self.assertEqual(self.there("望春風")[0][2], ("二胡", "10", 1))
        self.assertEqual(self.desk.take_ended().kept, ())

    def test_a_headcount_changed_again_after_choosing_is_kept_and_told(self):
        """選的時候看到的是 12 人，發的時候已經是 14 人：沒有問過的是 14"""
        voice = self.voice(self.chunfeng, "二胡").part_id
        self.huaxia_count("二胡", "12")
        self.look()
        self.huaxia_count("二胡", "14")
        self.publish(self.concert_id, self.first, choices={voice: True})
        self.assertEqual(self.there("望春風")[0][2], ("二胡", "14", 1))
        self.assertEqual(self.desk.take_ended().kept, (KeptCount("望春風", "二胡", "14"),))

    def test_what_others_changed_before_going_on_is_kept_and_told(self):
        self.core.set_stage_headcount(self.first, self.voice(self.chunfeng, "二胡").part_id, Headcount(10))
        self.look()
        self.huaxia.drop_requests("POST", "/rest/v1/rpc/lingling_publish")
        self.publish(self.concert_id)
        self.huaxia_count("二胡", "12")
        self.reopen()
        self.desk.go_on(self.concert_id)
        self.jobs.finish()
        self.assertEqual(self.there("望春風")[0][2], ("二胡", "12", 1))
        self.assertEqual(self.desk.take_ended().kept, (KeptCount("望春風", "二胡", "12"),))

    def test_what_was_chosen_still_counts_when_going_on(self):
        voice = self.voice(self.chunfeng, "二胡").part_id
        self.huaxia_count("二胡", "12")
        self.look()
        self.huaxia.drop_requests("POST", "/rest/v1/rpc/lingling_publish")
        self.publish(self.concert_id, self.first, choices={voice: True})
        self.reopen()
        self.desk.go_on(self.concert_id)
        self.jobs.finish()
        self.assertEqual(self.there("望春風")[0][2], ("二胡", "6-8", 1))

    def test_a_voice_not_used_here_is_asked_about_when_others_changed_its_headcount(self):
        voice = self.voice(self.chunfeng, "二胡").part_id
        self.huaxia_count("二胡", "12")
        self.core.set_stage_headcount(self.first, voice, Headcount(0))
        question, = self.look().questions
        self.assertEqual((question.part_ids, question.name, question.ours, question.theirs), ((voice,), "二胡", "0", "12"))
        self.publish(self.concert_id, choices={voice: False})
        self.assertEqual(self.there("望春風")[0][2], ("二胡", "12", 0))
        self.assertEqual(self.look().questions, ())  # 留了就不再問
        self.huaxia_count("二胡", "13")
        self.assertEqual([each.theirs for each in self.look().questions], ["13"])
        self.publish(self.concert_id, self.first, choices={voice: True})
        self.assertEqual(self.there("望春風")[0][2], ("二胡", "0", 0))

    def test_a_piece_deleted_on_huaxia_is_made_again(self):
        self.huaxia.remove_piece(self.piece)
        self.assertTrue(self.look().is_due)
        self.assertTrue(self.desk.sheet(self.concert_id).is_placed)  # 沒有的不算沒排好
        self.publish(self.concert_id)
        self.assertEqual(self.there("望春風"), [[("總譜", "", 1), ("梆笛", "2", 1), ("二胡", "6-8", 1)]])
        self.assertEqual(self.huaxia.folder("夏季公演 臺北場"), ["望春風", "茉莉花"])

    def test_scores_and_voices_deleted_on_huaxia_are_named_and_put_back(self):
        """可能是幹部刻意拿掉的：寫出來、不先勾，人勾了才補"""
        self.take_off("二胡")
        self.huaxia.remove_part(self.parts["梆笛"])
        row = self.look()
        self.assertEqual((dict(row.difference.changes), row.is_due), ({Change.LOST: ("梆笛", "二胡")}, False))
        self.publish(self.concert_id, self.first)
        self.assertEqual(self.there("望春風"), [[("總譜", "", 1), ("梆笛", "2", 1), ("二胡", "6-8", 1)]])
        self.assertTrue(self.look().difference.is_same)

    def take_off(self, name: str) -> None:
        """幹部在網頁上刪掉泠靈的一份譜"""
        score = next(row for row in self.huaxia.tables["scores"] if row["part_id"] == self.parts[name])
        self.huaxia.tables["scores"].remove(score)
        del self.huaxia.objects[score["file_path"]]

    def test_what_is_gone_goes_back_along_with_other_changes_when_it_was_on_the_page(self):
        self.take_off("二胡")
        self.core.set_stage_headcount(self.first, self.voice(self.chunfeng, "梆笛").part_id, Headcount(3))
        row = self.look()
        self.assertEqual((list(row.difference.changes), row.is_due), ([Change.LOST, Change.COUNT], True))  # 不見了的寫在最前面
        self.publish(self.concert_id)
        self.assertEqual(self.there("望春風"), [[("總譜", "", 1), ("梆笛", "3", 1), ("二胡", "6-8", 1)]])

    def test_what_others_took_off_after_looking_stays_off(self):
        """按「發」之後才看到不見了的：人沒有看過，不補回去，之後發譜頁寫出來"""
        self.core.set_stage_headcount(self.first, self.voice(self.chunfeng, "梆笛").part_id, Headcount(3))
        self.look()
        self.take_off("二胡")
        self.publish(self.concert_id)
        self.assertEqual(self.there("望春風"), [[("總譜", "", 1), ("梆笛", "3", 1), ("二胡", "6-8", 0)]])
        row = self.look()
        self.assertEqual((dict(row.difference.changes), row.is_due), ({Change.LOST: ("二胡",)}, False))
        self.core.set_stage_headcount(self.first, self.voice(self.chunfeng, "梆笛").part_id, Headcount(4))
        self.look()
        self.huaxia.remove_part(self.parts["二胡"])  # 看過的是少了譜，按下去之後整個聲部都拿掉了；要補的是同一份
        self.publish(self.concert_id)
        self.assertEqual(self.there("望春風"), [[("總譜", "", 1), ("梆笛", "4", 1), ("二胡", "6-8", 1)]])

    def test_going_on_puts_back_only_what_was_on_the_page(self):
        self.take_off("二胡")
        self.core.set_stage_headcount(self.first, self.voice(self.chunfeng, "二胡").part_id, Headcount(9))
        self.look()
        self.huaxia.drop_requests("POST", "/rest/v1/rpc/lingling_publish")
        self.publish(self.concert_id)
        self.huaxia.remove_part(self.parts["梆笛"])
        self.reopen()
        self.desk.go_on(self.concert_id)
        self.jobs.finish()
        self.assertEqual(self.there("望春風"), [[("總譜", "", 1), ("二胡", "9", 1)]])
        self.assertEqual(self.look().difference.changes, {Change.LOST: ("梆笛",)})

    def test_a_registered_score_whose_file_is_gone_is_named_and_sent_again(self):
        scores = [dict(row) for row in self.huaxia.tables["scores"]]
        path = next(row["file_path"] for row in scores if row["piece_id"] == self.piece and row["part_id"] is None)
        del self.huaxia.objects[path]
        row = self.look()
        self.assertEqual((dict(row.difference.changes), row.is_due), ({Change.LOST: ("",)}, False))
        self.publish(self.concert_id, self.first)
        self.assertIn(path, self.huaxia.objects)
        self.assertEqual(self.huaxia.tables["scores"], scores)  # 登記的還是原本那一筆
        self.assertTrue(self.look().difference.is_same)

    def test_a_file_taken_away_while_sending_is_put_back(self):
        """別台同時清舊檔，把剛登記的一起刪了"""
        self.put_new_score("二胡")
        self.huaxia.after("/rest/v1/rpc/lingling_publish", self.huaxia.objects.clear)
        self.publish(self.concert_id)
        ours = {row["file_path"] for row in self.huaxia.tables["scores"] if row["piece_id"] == self.piece}
        self.assertLessEqual(ours, self.huaxia.objects.keys())

    def test_a_folder_deleted_on_huaxia_is_made_again_and_others_pieces_stay(self):
        folder = self.huaxia.tables["piece_folders"][0]["id"]
        other = self.huaxia.add_piece("幹部另外放的")
        self.huaxia.put_in_folder(folder, other, sort=9)
        self.publish(self.concert_id, self.first)
        self.assertEqual(self.huaxia.folder("夏季公演 臺北場"), ["望春風", "茉莉花", "幹部另外放的"])
        self.huaxia.remove_folder(folder)
        self.publish(self.concert_id, self.first)
        self.assertEqual(self.huaxia.folder("夏季公演 臺北場"), ["望春風", "茉莉花"])

    def test_a_piece_archived_on_huaxia_is_said_and_not_called_sent(self):
        """封存了的團員看不到：寫出來、不能勾；看過之後才封存的也不說發好了"""
        voice = self.voice(self.chunfeng, "二胡").part_id
        self.core.set_stage_headcount(self.first, voice, Headcount(10))
        self.look()
        self.huaxia.archive("pieces", self.piece)
        self.publish(self.concert_id)
        ended = self.desk.take_ended()
        self.assertEqual((ended.count, [title for title, _why in ended.failures]), (0, ["望春風"]))
        self.assertEqual(self.there("望春風")[0][2], ("二胡", "6-8", 1))
        row = self.look()
        self.assertEqual((row.problem, row.is_due), (Problem.ARCHIVED, False))
        self.huaxia.archive("pieces", self.piece, False)
        self.desk.go_on(self.concert_id)  # 在華夏上取消封存了，不必先回發譜頁
        self.jobs.finish()
        self.assertEqual(self.desk.take_ended().count, 1)
        self.assertEqual(self.there("望春風")[0][2], ("二胡", "10", 1))

    def test_a_folder_archived_on_huaxia_stops_the_whole_concert(self):
        voice = self.voice(self.chunfeng, "二胡").part_id
        self.core.set_stage_headcount(self.first, voice, Headcount(10))
        self.look()
        folder = self.huaxia.tables["piece_folders"][0]["id"]
        self.huaxia.archive("piece_folders", folder)
        self.publish(self.concert_id)
        self.assertEqual(self.desk.take_ended().trouble.halt, Halt.ARCHIVED)
        self.assertEqual(self.there("望春風")[0][2], ("二胡", "6-8", 1))
        self.assertEqual([each.why for each in self.desk.unfinished], [Halt.ARCHIVED.value])
        self.look()
        self.assertEqual(self.desk.trouble.halt, Halt.ARCHIVED)
        self.huaxia.archive("piece_folders", folder, False)
        self.look()
        self.assertIsNone(self.desk.trouble)
        self.desk.go_on(self.concert_id)
        self.jobs.finish()
        self.assertEqual(self.there("望春風")[0][2], ("二胡", "10", 1))

    def test_a_folder_archived_while_sending_is_not_called_sent(self):
        self.core.set_stage_headcount(self.first, self.voice(self.chunfeng, "二胡").part_id, Headcount(10))
        folder = self.huaxia.tables["piece_folders"][0]["id"]
        self.huaxia.after("/rest/v1/rpc/lingling_publish", lambda: self.huaxia.archive("piece_folders", folder))
        self.publish(self.concert_id)
        self.assertEqual(self.desk.take_ended().trouble.halt, Halt.ARCHIVED)
        self.assertEqual([(each.left, each.why) for each in self.desk.unfinished], [((), Halt.ARCHIVED.value)])

    def test_where_others_put_their_pieces_in_the_folder_is_kept(self):
        """幹部把另外放的排在中間，網頁寫成 1、2、3：泠靈的先後沒有變就不動，要動也不跟別人的同號"""
        folder = self.huaxia.tables["piece_folders"][0]["id"]
        other = self.huaxia.add_piece("幹部另外放的")
        self.huaxia.put_in_folder(folder, other, sort=2)
        moli = self.core.huaxia_piece(self.rows(self.concert_id)[1])
        next(row for row in self.huaxia.tables["piece_folder_items"] if row["piece_id"] == moli).update(sort=3)
        self.look()
        self.assertTrue(self.desk.sheet(self.concert_id).is_placed)
        self.publish(self.concert_id, self.first)
        self.assertEqual(self.huaxia.folder("夏季公演 臺北場"), ["望春風", "幹部另外放的", "茉莉花"])
        tiger = self.import_into(self.core, self.folder("將軍令", "01-將軍令-琵琶.pdf"))
        added, = self.core.add_to_program(self.concert_id, [Pick(tiger)])
        self.core.move_in_program([added], self.first)
        self.look()
        self.publish(self.concert_id)
        self.assertEqual(self.huaxia.folder("夏季公演 臺北場"), ["望春風", "幹部另外放的", "將軍令", "茉莉花"])
        self.core.move_in_program([self.first], self.rows(self.concert_id)[2])
        self.desk.start(self.concert_id, [])
        self.jobs.finish()
        self.assertEqual(self.huaxia.folder("夏季公演 臺北場"), ["將軍令", "幹部另外放的", "茉莉花", "望春風"])
        sorts = [row["sort"] for row in self.huaxia.tables["piece_folder_items"]]
        self.assertEqual(len(sorts), len(set(sorts)))
        self.assertTrue(self.desk.sheet(self.concert_id).is_placed)

    def test_a_piece_taken_out_of_the_folder_and_put_back_is_ordered_again(self):
        """網頁上移出資料夾再放回去的沒有寫排第幾（0），網頁把它排在最後"""
        item = next(row for row in self.huaxia.tables["piece_folder_items"] if row["piece_id"] == self.piece)
        item.update(sort=0)
        self.assertEqual(self.huaxia.folder("夏季公演 臺北場"), ["茉莉花", "望春風"])
        self.look()
        self.assertFalse(self.desk.sheet(self.concert_id).is_placed)
        self.desk.start(self.concert_id, [])
        self.jobs.finish()
        self.assertEqual(self.huaxia.folder("夏季公演 臺北場"), ["望春風", "茉莉花"])
        self.assertTrue(self.desk.sheet(self.concert_id).is_placed)

    def test_a_voice_made_a_divisi_on_huaxia_is_left_alone_or_stopped(self):
        self.core.drop_score(self.voice(self.chunfeng, "二胡").part_id)
        self.publish(self.concert_id)
        self.huaxia.set_parent(self.parts["二胡"], self.parts["梆笛"])
        self.assertIsNone(self.look().problem)
        self.publish(self.concert_id, self.first)
        self.assertEqual(len(self.there("望春風")[0]), 3)
        self.put_new_score("二胡")
        row = self.look()
        self.assertEqual((row.problem, row.names), (Problem.DIVIDED, ("二胡",)))

    def test_how_many_are_assigned_counts_each_person_once(self):
        one, two = (self.huaxia.add_part(self.piece, name, parent_id=self.parts["二胡"]) for name in ("二胡 I", "二胡 II"))
        for part_id, person in ((one, "u1"), (two, "u1"), (two, "u2"), (self.parts["梆笛"], "u3")):
            self.huaxia.assign(part_id, user_id=person)
        self.look()
        self.assertEqual([self.desk.assigned([row_id]) for row_id in self.rows(self.concert_id)], [3, 0])
        self.assertEqual(self.desk.assigned(self.rows(self.concert_id)), 3)


class TestSamePieceTwice(PublishDeskCase):
    """同一首在一場排了兩次（安可再演一次）：在華夏上是兩個曲目，人數各問各的"""

    def setUp(self):
        super().setUp()
        self.concert_id = self.add_concert("夏季公演 臺北場", "2027-07-17", self.chunfeng, self.chunfeng)
        self.publish(self.concert_id)
        self.first, self.second = self.rows(self.concert_id)
        self.erhu = self.voice(self.chunfeng, "二胡").part_id

    def huaxia_counts(self, first: str, second: str) -> None:
        """幹部在網頁上改了兩邊的二胡，人在發譜頁上看到了"""
        for row_id, needed in ((self.first, first), (self.second, second)):
            part, = [
                row for row in self.huaxia.tables["piece_parts"]
                if (row["piece_id"], row["name"]) == (self.core.huaxia_piece(row_id), "二胡")
            ]
            part.update(needed=needed, needed_min=int(needed))
        self.desk.look(self.concert_id)
        self.jobs.finish()

    def counts(self) -> list:
        """兩邊的二胡在華夏上各幾個人"""
        return [piece[2][1] for piece in self.there("望春風")]

    def test_what_was_chosen_for_one_is_not_taken_for_the_other(self):
        self.huaxia_counts("12", "12")
        self.publish(self.concert_id, self.first, self.second, choices={(self.first, self.erhu): True, (self.second, self.erhu): False})
        self.assertEqual(self.counts(), ["6-8", "12"])
        self.huaxia_counts("14", "14")
        self.publish(self.concert_id, self.first, self.second, choices={(self.first, self.erhu): False, (self.second, self.erhu): True})
        self.assertEqual(self.counts(), ["14", "6-8"])

    def test_both_are_written_when_huaxia_has_different_numbers(self):
        self.huaxia_counts("12", "14")
        self.publish(self.concert_id, self.first, self.second, choices={self.erhu: True})
        self.assertEqual((self.counts(), self.desk.take_ended().kept), (["6-8", "6-8"], ()))

    def test_what_was_chosen_for_each_still_counts_when_going_on(self):
        self.huaxia_counts("12", "12")
        self.huaxia.drop_requests("POST", "/rest/v1/rpc/lingling_publish")
        self.publish(self.concert_id, self.first, self.second, choices={(self.first, self.erhu): False, (self.second, self.erhu): True})
        self.reopen()
        self.desk.go_on(self.concert_id)
        self.jobs.finish()
        self.assertEqual(self.counts(), ["12", "6-8"])

    def test_what_was_chosen_before_rows_were_told_apart_counts_as_not_asked(self):
        """以前的泠靈發到一半，只記了是哪個聲部：打得開、接得下去，人數先留華夏的"""
        self.huaxia_counts("12", "14")
        self.huaxia.drop_requests("POST", "/rest/v1/rpc/lingling_publish")
        self.publish(self.concert_id, self.first, self.second, choices={self.erhu: True})
        stored, = [path for path in Path(self.temporary).rglob("*.json") if '"choices"' in path.read_text(encoding="utf-8")]
        data = json.loads(stored.read_text(encoding="utf-8"))
        data["publishing"]["unfinished"][0]["choices"] = {self.erhu: [True, "14"]}
        stored.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        self.reopen()
        self.desk.go_on(self.concert_id)
        self.jobs.finish()
        self.assertEqual((self.counts(), len(self.desk.take_ended().kept)), (["12", "14"], 2))


class TestInterrupted(PublishDeskCase):
    """斷線、當掉、登入過期、不再是幹部，都接得下去"""

    def setUp(self):
        super().setUp()
        self.tiger = self.import_into(self.core, self.folder("將軍令", "01-將軍令-琵琶.pdf", "02-將軍令-揚琴.pdf"))
        self.concert_id = self.add_concert("夏季公演 臺北場", "2027-07-17", self.chunfeng, self.moli, self.tiger)
        self.event = self.officer.add_concert("臺北公演", "2027-07-17")

    def everything(self) -> tuple:
        """華夏上看得到的全部，不含編號"""
        return (
            [self.there(title) for title in ("望春風", "茉莉花", "將軍令")], self.huaxia.folder("夏季公演 臺北場"),
            len(self.huaxia.tables["pieces"]), len(self.huaxia.tables["event_pieces"]), len(self.huaxia.objects),
        )

    def log(self) -> list:
        """發譜紀錄，依先後"""
        return [PublishRecord.from_cells(row) for row in self.core.publishing.log]

    def go_on(self) -> None:
        """接著發，做到完為止"""
        self.desk.go_on(self.concert_id)
        self.jobs.finish()

    def test_a_line_cut_on_the_third_piece_leaves_two_sent_and_goes_on_with_the_rest(self):
        self.huaxia.drop_requests("POST", "/storage/v1/object/scores", skip=5)  # 前兩首四份，第三首傳了一份
        self.publish(self.concert_id, event_id=self.event)
        self.assertEqual(self.states(self.concert_id), [PublishState.SENT, PublishState.SENT, PublishState.UNSENT])
        ended, unfinished = self.desk.take_ended(), self.desk.unfinished[0]
        self.assertEqual((ended.count, ended.trouble.halt, len(unfinished.left)), (2, Halt.OFFLINE, 1))
        self.go_on()
        self.assertEqual(self.states(self.concert_id), [PublishState.SENT] * 3)
        self.assertEqual((self.desk.unfinished, self.huaxia.repeated_uploads), ((), []))
        self.assertEqual(self.huaxia.folder("夏季公演 臺北場"), ["望春風", "茉莉花", "將軍令"])
        self.assertEqual(len(self.huaxia.tables["event_pieces"]), 3)

    def test_every_request_can_fail_once_and_it_ends_the_same(self):
        """每一個請求輪流連不上、沒收到回應，之後接著發或關掉再開接著發"""
        self.publish(self.concert_id, event_id=self.event)
        wanted, count = self.everything(), len(self.huaxia.requests)
        self.assertEqual(wanted[2:], (3, 3, 6))
        for applied in (False, True):
            for is_reopened in (False, True):
                for number in range(count + 1):
                    with self.subTest(applied=applied, is_reopened=is_reopened, number=number):
                        self.doCleanups()
                        self.setUp()
                        self.huaxia.drop_requests("*", "", skip=number, applied=applied)
                        self.publish(self.concert_id, event_id=self.event)
                        self.finish_it(is_reopened)
                        self.assertEqual(self.everything(), wanted)
                        self.assertEqual(self.states(self.concert_id), [PublishState.SENT] * 3)
                        self.assertEqual((self.desk.unfinished, dict(self.core.publishing.started)), ((), {}))
                        self.assertEqual(self.huaxia.repeated_uploads, [])
                        self.assert_log_is_right()

    def finish_it(self, is_reopened: bool) -> None:
        """接著發到好；登入失效的重新登入"""
        for _time in range(3):
            if is_reopened:
                self.reopen()
            if not self.desk.unfinished:
                break
            if self.desk.unfinished[0].why in (Halt.EXPIRED.value, Halt.SIGNED_OUT.value):
                self.desk.account.sign_in()
            self.go_on()

    def assert_log_is_right(self) -> None:
        """每一次「開始發譜」都有結果，登記過的每一份譜都在紀錄裡、只有一次"""
        results = [each for each in self.log() if each.action is PublishAction.RESULT]
        added = [score["id"] for each in results for score in each.scores_added]
        self.assertEqual(sorted(added), sorted(row["id"] for row in self.huaxia.tables["scores"]))
        made = [part["id"] for each in results for part in each.parts_created]
        self.assertEqual(sorted(made), sorted(row["id"] for row in self.huaxia.tables["piece_parts"]))
        self.assertEqual({each.concert_id for each in self.log()}, {self.concert_id})

    def test_closing_in_the_middle_goes_on_the_next_time(self):
        self.desk.start(self.concert_id, self.rows(self.concert_id), self.event)
        for _step in range(3):  # 準備、第一首、第二首
            self.jobs.step()
        self.reopen()
        self.assertEqual(self.states(self.concert_id), [PublishState.SENT, PublishState.SENT, PublishState.UNSENT])
        self.assertEqual([len(each.left) for each in self.desk.unfinished], [1])
        self.go_on()
        self.assertEqual(self.states(self.concert_id), [PublishState.SENT] * 3)
        self.assertEqual(len(self.huaxia.tables["event_pieces"]), 3)

    def test_an_answer_that_never_came_counts_as_on_huaxia_until_it_is_known(self):
        self.huaxia.drop_requests("POST", "/rest/v1/rpc/lingling_publish", applied=True)
        self.publish(self.concert_id)
        first = self.rows(self.concert_id)[0]
        self.assertEqual(self.states(self.concert_id)[0], PublishState.UNSENT)
        with self.assertRaises(OnHuaXia):
            self.core.remove_from_program([first])
        self.desk.look(self.concert_id)  # 打開發譜頁就看得出其實發成了
        self.jobs.finish()
        self.assertEqual(self.states(self.concert_id)[0], PublishState.SENT)
        self.assertEqual(len(self.desk.unfinished[0].left), 2)

    def rename_before_the_answer_is_known(self) -> None:
        """第一首做成了、沒收到回應；還沒認出來，幹部就在網頁上改了一個聲部的名稱"""
        self.huaxia.drop_requests("POST", "/rest/v1/rpc/lingling_publish", applied=True)
        self.publish(self.concert_id)
        self.huaxia.rename_part(next(row["id"] for row in self.huaxia.tables["piece_parts"] if row["name"] == "梆笛"), "新笛")

    def test_a_voice_renamed_before_the_answer_is_known_keeps_its_score(self):
        self.rename_before_the_answer_is_known()
        self.reopen()
        self.go_on()
        self.assertEqual(self.there("望春風"), [[("總譜", "", 1), ("新笛", "2", 1), ("二胡", "6-8", 1)]])
        self.assertEqual(self.states(self.concert_id), [PublishState.SENT] * 3)
        self.assertEqual([dict(row.difference.changes) for row in self.desk.sheet(self.concert_id).rows], [{}] * 3)
        self.assert_log_is_right()
        made = next(each for each in self.log() if each.action is PublishAction.RESULT).parts_created
        self.assertEqual([part["name"] for part in made], ["梆笛", "二胡"])  # 撤回照它看名稱有沒有被改過

    def test_a_voice_renamed_before_the_answer_is_known_and_not_used_any_more_gets_nobody(self):
        self.rename_before_the_answer_is_known()
        self.core.set_stage_headcount(self.rows(self.concert_id)[0], self.voice(self.chunfeng, "梆笛").part_id, Headcount(0))
        self.reopen()
        self.go_on()
        self.assertEqual(self.there("望春風"), [[("總譜", "", 1), ("新笛", "0", 0), ("二胡", "6-8", 1)]])

    def test_what_is_taken_off_after_pressing_send_does_not_go_out(self):
        """還沒輪到就從曲目單、從譜庫刪掉的：發了的話沒有地方記它在華夏上，再也收不回來"""
        rows = self.rows(self.concert_id)
        self.desk.start(self.concert_id, rows)
        self.jobs.step()
        self.jobs.step()  # 第一首
        self.core.remove_from_program(rows[1:2])
        self.core.remove_piece(self.tiger)
        self.jobs.step()
        self.assertEqual((len(self.desk.run.done), len(self.desk.run.ids)), (1, 2))
        self.jobs.finish()
        self.assertEqual([row["title"] for row in self.huaxia.tables["pieces"]], ["望春風"])
        ended = self.desk.take_ended()
        self.assertEqual((ended.count, ended.trouble, ended.failures, self.desk.unfinished), (1, None, (), ()))

    def test_what_never_reached_huaxia_can_be_taken_off_again(self):
        self.huaxia.drop_requests("POST", "/rest/v1/rpc/lingling_publish")
        self.publish(self.concert_id)
        self.desk.look(self.concert_id)
        self.jobs.finish()
        self.core.remove_from_program(self.rows(self.concert_id)[:1])
        self.assertEqual(len(self.rows(self.concert_id)), 2)

    def test_an_answer_that_cannot_be_read_counts_as_not_knowing(self):
        """切換做成了，回來的內容卻看不懂（中間的機器換成一頁網頁）：不能當成沒發成"""
        self.huaxia.garble("/rest/v1/rpc/lingling_publish")
        self.publish(self.concert_id)
        first = self.rows(self.concert_id)[0]
        with self.assertRaises(OnHuaXia):
            self.core.remove_from_program([first])
        self.go_on()
        self.assertEqual(self.states(self.concert_id), [PublishState.SENT] * 3)
        self.assertEqual(len(self.huaxia.tables["pieces"]), 3)
        self.assert_log_is_right()

    def test_an_unreadable_answer_is_told_without_the_programs_own_words(self):
        self.huaxia.garble("/rest/v1/rpc/lingling_publish")
        self.publish(self.concert_id)
        self.assertEqual(self.desk.take_ended().trouble, Trouble(Halt.UNREADABLE))

    def test_a_line_cut_right_after_a_piece_went_out_counts_it_as_sent(self):
        """切換成功、接著看檔在不在時斷線：那一首已經發好了，只剩別首"""
        self.huaxia.after("/rest/v1/rpc/lingling_publish", lambda: self.huaxia.drop_requests("*", "", times=1000))
        self.publish(self.concert_id)
        ended, unfinished = self.desk.take_ended(), self.desk.unfinished[0]
        self.assertEqual(self.states(self.concert_id), [PublishState.SENT, PublishState.UNSENT, PublishState.UNSENT])
        self.assertEqual((ended.count, ended.trouble.halt, unfinished.left), (1, Halt.OFFLINE, tuple(self.rows(self.concert_id)[1:])))
        self.huaxia.stop_meddling()
        self.go_on()
        self.assertEqual(self.states(self.concert_id), [PublishState.SENT] * 3)

    def test_a_token_huaxia_no_longer_takes_is_renewed_or_said_to_have_expired(self):
        """電腦睡過一覺，泠靈以為還有效的登入華夏已經不收"""
        self.publish(self.concert_id, self.rows(self.concert_id)[0])
        self.huaxia.expire_access_tokens()
        self.desk.look(self.concert_id)  # 換得到新的就不必問人
        self.jobs.finish()
        self.assertIsNone(self.desk.trouble)
        self.desk.start(self.concert_id, self.rows(self.concert_id))
        self.jobs.step()
        self.huaxia.expire_access_tokens()
        self.jobs.finish()
        self.assertEqual(self.desk.take_ended().trouble.halt, Halt.EXPIRED)
        self.assertEqual([each.why for each in self.desk.unfinished], [Halt.EXPIRED.value])
        self.assertTrue(self.desk.account.is_known)
        self.go_on()
        self.assertEqual(self.states(self.concert_id), [PublishState.SENT] * 3)

    def test_someone_no_longer_an_officer_stops_with_the_reason_and_goes_on_later(self):
        self.desk.start(self.concert_id, self.rows(self.concert_id))
        for _step in range(2):
            self.jobs.step()
        self.huaxia.remove_roles(self.officer.name)
        self.jobs.finish()
        trouble = self.desk.take_ended().trouble
        self.assertEqual((trouble.halt, trouble.not_officer.standing), (Halt.NOT_OFFICER, AccountStanding.NOT_OFFICER))
        self.assertFalse(self.desk.account.is_known)
        self.desk.look(self.concert_id)
        self.jobs.finish()
        self.assertEqual(self.desk.trouble, trouble)  # 因此被登出了，原因還是不是幹部
        self.assertEqual(self.states(self.concert_id)[0], PublishState.SENT)
        user_id = next(row["id"] for row in self.huaxia.tables["profiles"])
        self.huaxia.tables["user_roles"].append({"user_id": user_id, "role": "officer"})
        self.desk.account.sign_in()
        self.go_on()
        self.assertEqual(self.states(self.concert_id), [PublishState.SENT] * 3)

    def test_opening_the_concert_when_no_longer_an_officer_does_not_forget_what_may_be_out(self):
        """沒收到回應就關掉，再打開時已經不是幹部：演出頁讀到的少了看不到的，不能當成沒發成"""
        row_id = self.rows(self.concert_id)[2]  # 沒有總譜的
        for roles in (("member",), ()):
            with self.subTest(roles=roles):
                self.huaxia.drop_requests("POST", "/rest/v1/rpc/lingling_publish", applied=True)
                self.publish(self.concert_id, row_id)
                self.huaxia.remove_roles(self.officer.name)
                self.huaxia.add_roles(self.officer.name, *roles)
                self.reopen()
                self.desk.account.look()
                for look in (self.desk.look_if_new, self.desk.look):
                    look(self.concert_id)
                    self.jobs.finish()
                    with self.assertRaises(OnHuaXia):
                        self.core.remove_from_program([row_id])
                self.huaxia.add_roles(self.officer.name, "member", "officer")
                self.desk.account.sign_in()
                self.desk.look(self.concert_id)
                self.jobs.finish()
                self.assertEqual(self.states(self.concert_id)[2], PublishState.SENT)
                self.core.set_stage_headcount(row_id, self.core.view.concerts.to_publish(row_id).voices[0].part_id, Headcount(7))

    def test_what_was_refused_is_not_taken_for_sent_because_it_was_there_before(self):
        """發到一半不是幹部了，看不到華夏上已經有的；再登入時看到的是上次發的那幾份，這次的人數沒有進去"""
        first = self.rows(self.concert_id)[0]
        self.publish(self.concert_id, first)
        voice = self.voice(self.chunfeng, "二胡").part_id
        self.core.set_stage_headcount(first, voice, Headcount(10))
        self.desk.start(self.concert_id, [first])
        self.jobs.step()
        self.huaxia.remove_roles(self.officer.name)
        self.jobs.finish()
        self.huaxia.add_roles(self.officer.name, "member", "officer")
        self.desk.account.sign_in()
        self.desk.look(self.concert_id)
        self.jobs.finish()
        self.assertEqual(self.states(self.concert_id)[0], PublishState.CHANGED)
        self.assertEqual(self.there("望春風")[0][2], ("二胡", "6-8", 1))

    def test_what_cannot_be_seen_any_more_stops_before_anything_is_begun(self):
        """發過的那一首看不到譜了，是因為不是幹部了：不當成要整首重發，連「開始發譜」都不寫"""
        first = self.rows(self.concert_id)[0]
        self.publish(self.concert_id, first)
        logged = len(self.log())
        self.core.set_stage_headcount(first, self.voice(self.chunfeng, "二胡").part_id, Headcount(10))
        self.desk.start(self.concert_id, [first])
        self.jobs.step()
        self.huaxia.remove_roles(self.officer.name)
        self.jobs.finish()
        self.assertEqual(self.desk.take_ended().trouble.halt, Halt.NOT_OFFICER)
        self.assertEqual((len(self.log()), dict(self.core.publishing.started)), (logged, {}))

    def test_what_a_member_sees_is_not_compared_with_what_was_sent(self):
        """不是幹部了還打開演出頁：看不到的譜不能說成華夏上不見了"""
        self.publish(self.concert_id)
        self.huaxia.remove_roles(self.officer.name)
        self.huaxia.add_roles(self.officer.name, "member")
        self.reopen()
        self.desk.account.look()
        self.desk.look_if_new(self.concert_id)
        self.jobs.finish()
        self.assertIsNotNone(self.desk.assigned(self.rows(self.concert_id)[:1]))  # 讀到了
        sheet = self.desk.sheet(self.concert_id)
        self.assertEqual([dict(row.difference.changes) for row in sheet.rows], [{}, {}, {}])
        self.assertFalse(sheet.is_known)

    def test_a_cut_while_uploading_is_not_taken_for_sent(self):
        """傳到一半斷線，連華夏上有沒有都看不到：還不能拿掉，看得到了才知道沒發成"""
        first = self.rows(self.concert_id)[0]
        self.huaxia.drop_requests("*", "/storage/v1/object/scores", times=100)
        self.huaxia.after("/storage/v1/object/list", lambda: self.huaxia.drop_requests("GET", "/rest/v1/pieces", times=100))
        self.publish(self.concert_id, first)
        self.huaxia.stop_meddling()
        with self.assertRaises(OnHuaXia):
            self.core.remove_from_program([first])
        self.desk.look(self.concert_id)
        self.jobs.finish()
        self.core.remove_from_program([first])
        self.assertEqual([record.action for record in self.log()], [PublishAction.START, PublishAction.RESULT])

    def test_a_sign_in_that_ended_elsewhere_stops_with_the_reason(self):
        self.huaxia.sign_out_everywhere(self.officer.name)
        self.publish(self.concert_id)
        self.assertEqual(self.desk.take_ended().trouble.halt, Halt.EXPIRED)
        self.desk.account.sign_in()
        self.go_on()
        self.assertEqual(self.states(self.concert_id), [PublishState.SENT] * 3)

    def test_without_the_publish_function_nothing_is_sent(self):
        for version, halt in ((None, Halt.NO_FUNCTION), (2, Halt.WRONG_VERSION)):
            with self.subTest(version=version):
                self.huaxia.install_publish_function(version)
                self.desk.look(self.concert_id)
                self.jobs.finish()
                self.assertEqual((self.desk.trouble.halt, self.desk.trouble.version), (halt, version))
        self.publish(self.concert_id)
        self.assertEqual(self.huaxia.tables["pieces"], [])

    def test_a_piece_huaxia_refuses_does_not_stop_the_others(self):
        second = huaxia_piece_id(self.rows(self.concert_id)[1])
        self.huaxia.fail_switch(second, 400, "22023")
        self.publish(self.concert_id)
        self.assertEqual(self.states(self.concert_id), [PublishState.SENT, PublishState.UNSENT, PublishState.SENT])
        ended = self.desk.take_ended()
        self.assertEqual((ended.count, [title for title, _why in ended.failures]), (2, ["茉莉花"]))
        self.assertEqual(self.huaxia.folder("夏季公演 臺北場"), ["望春風", "將軍令"])
        self.core.remove_from_program(self.rows(self.concert_id)[1:2])  # 華夏上沒有，拿得掉

    def test_a_folder_that_cannot_be_written_does_not_stop_the_scores(self):
        self.huaxia.drop_requests("POST", "/rest/v1/piece_folder_items")
        self.publish(self.concert_id)
        ended = self.desk.take_ended()
        self.assertEqual((ended.count, ended.is_placed, [each.left for each in self.desk.unfinished]), (3, False, [()]))
        self.assertEqual(self.states(self.concert_id), [PublishState.SENT] * 3)
        self.assertFalse(self.desk.sheet(self.concert_id).is_placed)
        self.reopen()
        self.go_on()
        self.assertEqual(self.huaxia.folder("夏季公演 臺北場"), ["望春風", "茉莉花", "將軍令"])
        self.assertEqual(self.desk.unfinished, ())

    def test_closing_after_the_last_piece_still_says_the_folder_is_missing(self):
        """每一首都發好了、資料夾還沒建就關了，或當掉：再打開時說得出來，按一下就補上"""
        for is_crash in (True, False):
            with self.subTest(is_crash=is_crash):
                self.doCleanups()
                self.setUp()
                self.desk.start(self.concert_id, self.rows(self.concert_id), self.event)
                for _step in range(4 if is_crash else 3):  # 準備、三首；要關閉的在第三首之前按
                    self.jobs.step()
                if not is_crash:
                    self.desk.stop()
                    self.jobs.finish()
                self.reopen()
                self.assertEqual(self.states(self.concert_id), [PublishState.SENT] * 3)
                self.assertEqual(self.huaxia.tables["piece_folders"], [])
                self.assertEqual([each.left for each in self.desk.unfinished], [()])
                self.go_on()
                self.assertEqual(self.huaxia.folder("夏季公演 臺北場"), ["望春風", "茉莉花", "將軍令"])
                self.assertEqual(len(self.huaxia.tables["event_pieces"]), 3)
                self.assertEqual(self.desk.unfinished, ())

    def test_sending_something_else_does_not_forget_what_was_left(self):
        rows = self.rows(self.concert_id)
        self.huaxia.drop_requests("POST", "/storage/v1/object/scores", skip=3)
        self.publish(self.concert_id, event_id=self.event)
        self.assertEqual([each.left for each in self.desk.unfinished], [(rows[1], rows[2])])
        self.desk.start(self.concert_id, (), self.event)  # 只更新資料夾
        self.jobs.finish()
        self.assertEqual([each.left for each in self.desk.unfinished], [(rows[1], rows[2])])
        self.publish(self.concert_id, rows[2], event_id=self.event)
        self.assertEqual([each.left for each in self.desk.unfinished], [(rows[1],)])
        self.go_on()
        self.assertEqual(self.states(self.concert_id), [PublishState.SENT] * 3)
        self.assertEqual(len(self.huaxia.tables["event_pieces"]), 3)
        self.assertEqual(self.desk.unfinished, ())

    def test_going_on_stops_what_cannot_be_sent_any_more(self):
        """斷線之後聲部重名了、換了一份太大的譜：接著發跟發譜頁一樣擋下，別首照發"""
        rows = self.rows(self.concert_id)
        self.huaxia.drop_requests("POST", "/storage/v1/object/scores")
        self.publish(self.concert_id)
        self.core.add_voice(self.chunfeng, "", "二胡")
        self.desk = PublishDesk(self.core, self.desk.account, FileService(), self.jobs, size_limit=1000, workers=1)
        path = os.path.join(self.folder("很大的", "琵琶.pdf"), "琵琶.pdf")
        with open(path, "ab") as file:
            file.write(b" " * 2000)
        self.core.put_score(self.moli, "", self.voice(self.moli, "琵琶").part_id, path)
        self.go_on()
        self.assertEqual(
            [row.problem for row in self.desk.sheet(self.concert_id).rows], [Problem.REPEATED, Problem.TOO_LARGE, None],
        )
        self.assertEqual(self.states(self.concert_id), [PublishState.UNSENT, PublishState.UNSENT, PublishState.SENT])
        self.assertEqual([row["title"] for row in self.huaxia.tables["pieces"]], ["將軍令"])
        ended, unfinished = self.desk.take_ended(), self.desk.unfinished[0]
        self.assertEqual((ended.count, [title for title, _why in ended.failures]), (1, ["望春風", "茉莉花"]))
        self.assertEqual((unfinished.left, unfinished.why), ((rows[0], rows[1]), Halt.REJECTED.value))

    def test_a_full_disk_stops_before_touching_huaxia(self):
        files = FailingFiles()
        self.core, self.jobs = self.open(files), ManualJobs()
        self.desk = self.open_desk(self.core)
        self.desk.start(self.concert_id, self.rows(self.concert_id))
        self.jobs.step()
        files.is_full = True
        self.jobs.finish()
        self.assertEqual((self.desk.take_ended().trouble.halt, self.huaxia.tables["pieces"]), (Halt.NOT_STORED, []))
        files.is_full = False
        self.go_on()
        self.assertEqual(self.states(self.concert_id), [PublishState.SENT] * 3)

    def test_a_disk_that_fills_up_right_after_huaxia_changed_is_put_right(self):
        files = FailingFiles()
        self.core, self.jobs = self.open(files), ManualJobs()
        self.desk = self.open_desk(self.core)
        self.huaxia.after("/rest/v1/rpc/lingling_publish", lambda: setattr(files, "is_full", True))
        self.publish(self.concert_id)
        self.assertEqual(self.desk.take_ended().trouble.halt, Halt.NOT_STORED)
        files.is_full = False
        self.reopen()
        self.go_on()
        self.assertEqual(self.states(self.concert_id), [PublishState.SENT] * 3)
        self.assertEqual(len(self.huaxia.tables["pieces"]), 3)
        self.assert_log_is_right()


class FailingFiles(FileService):
    """磁碟滿了的時候寫不進去"""

    def __init__(self):
        """一開始寫得進去"""
        super().__init__()
        self.is_full = False

    def write_text_atomic(self, path: str, text: str) -> None:
        """滿了就丟 OSError"""
        if self.is_full:
            raise OSError(28, "No space left on device")
        super().write_text_atomic(path, text)


class TestTwoComputers(GoogleCoreTestCase):
    """兩台電腦接同一個 Google 上的譜庫，各自發譜"""

    def setUp(self):
        super().setUp()
        self.officer = FakeOfficer()
        self.officer.sign_in()
        self.addCleanup(self.officer.browser.finish)
        self.huaxia = self.officer.huaxia
        self.here = self.started("這台")
        self.piece = self.import_into(self.here, self.folder("將軍令", "00-將軍令-總譜.pdf", "01-將軍令-琵琶.pdf", "02-將軍令-揚琴.pdf"))
        self.concert_id = self.here.add_concert("夏季公演 臺北場", "2027-07-17", "中山堂")
        self.row, = self.here.add_to_program(self.concert_id, [Pick(self.piece)])
        self.jobs.advance(60)
        self.other = self.started("另一台")
        self.desks = {core: self.open_desk(core, name) for core, name in ((self.here, "這台"), (self.other, "另一台"))}

    def open_desk(self, core, name: str) -> PublishDesk:
        """一台電腦的工作檯，各自登入過華夏；背後的事分開排，才排得出先後"""
        keyring = MemoryKeyring()
        self.officer.auth(keyring).authenticate()
        preferences = PreferencesService(os.path.join(self.temporary, name, "preferences.json"))
        return PublishDesk(core, HuaXiaAccount(self.officer.auth(keyring), preferences), FileService(), ManualJobs(), workers=1)

    def publish(self, core) -> None:
        """一台電腦把這一首發到底"""
        desk = self.desks[core]
        desk.start(self.concert_id, [self.row])
        desk._jobs.finish()

    def sync(self) -> None:
        """兩台都送完、也都看過別處改的"""
        for core in (self.here, self.other) * 2:
            core.look()
            self.jobs.advance(60)

    def state(self, core) -> PublishState:
        """一台電腦看到這一首發了沒有"""
        return core.view.concerts.concert(self.concert_id).rows[0].state

    def logged(self) -> list:
        """Google 上的發譜紀錄"""
        return self.connect().publish_log()

    def look(self, core) -> None:
        """一台電腦打開發譜頁"""
        self.desks[core].look(self.concert_id)
        self.desks[core]._jobs.finish()

    def replace_scores(self, core) -> None:
        """一台電腦把每個聲部的譜都換成別份，總譜拿掉"""
        piece = core.view.piece(self.piece)
        for voice in piece.voices:
            path = os.path.join(self.folder(f"重打的 {voice.part_id}", "譜.pdf"), "譜.pdf")
            core.put_score(self.piece, "", voice.part_id, path)
        core.drop_score(piece.score.part_id)

    def assert_both_can_recall_it(self) -> None:
        """華夏上的那一首，兩台都認得出是哪一列、都刪不掉，也都看得到發過了"""
        there, = self.huaxia.tables["pieces"]
        for core in (self.here, self.other):
            self.assertEqual(core.huaxia_piece(self.row), there["id"], core._device)
            self.assertNotEqual(self.state(core), PublishState.UNSENT, core._device)
            with self.assertRaises(OnHuaXia):
                core.remove_from_program([self.row])

    def test_not_getting_through_here_does_not_forget_what_the_other_sent_since(self):
        for synced_first in (True, False):
            with self.subTest(synced_first=synced_first):
                self.doCleanups()
                self.setUp()
                self.huaxia.drop_requests("POST", "/rest/v1/rpc/lingling_publish")
                self.publish(self.here)  # 送出切換時斷線，不知道成不成
                self.sync()
                self.replace_scores(self.other)
                self.desks[self.other]._jobs.advance(60)
                self.publish(self.other)
                if synced_first:
                    self.sync()
                self.look(self.here)
                self.sync()
                self.assert_both_can_recall_it()
                self.assertEqual(self.here.publishing.started, {})

    def test_what_one_does_not_know_it_sent_is_gone_on_with_by_the_other(self):
        """這台做成了還不知道，幹部改了一個聲部的名稱，另一台接著發：還是那幾個聲部，譜沒有換地方"""
        self.huaxia.drop_requests("POST", "/rest/v1/rpc/lingling_publish", applied=True)
        self.publish(self.here)
        self.sync()
        part = next(row for row in self.huaxia.tables["piece_parts"] if row["name"] == "琵琶")
        self.huaxia.rename_part(part["id"], "彈撥")
        scores = [dict(row) for row in self.huaxia.tables["scores"]]
        self.publish(self.other)
        self.assertEqual(sorted(row["name"] for row in self.huaxia.tables["piece_parts"]), ["彈撥", "揚琴"])
        self.assertEqual(self.huaxia.tables["scores"], scores)
        self.look(self.here)
        self.sync()
        self.assert_both_can_recall_it()

    def test_a_cut_while_uploading_does_not_forget_what_the_other_sent_meanwhile(self):
        def meanwhile() -> None:
            """這一台還在傳檔，另一台已經發成，也同步過了"""
            self.desks[self.other]._jobs.advance(60)
            self.publish(self.other)
            self.sync()
        self.replace_scores(self.other)
        self.huaxia.after("/storage/v1/object/list", meanwhile)
        self.huaxia.drop_requests("POST", "/storage/v1/object/scores", skip=4)
        self.publish(self.here)
        self.assertEqual(self.desks[self.here].take_ended().trouble.halt, Halt.OFFLINE)
        self.sync()
        self.assert_both_can_recall_it()

    def test_what_was_sent_earlier_here_does_not_replace_what_the_other_sent_later(self):
        voice = self.here.view.piece(self.piece).voices[0].part_id
        self.huaxia.drop_requests("POST", "/rest/v1/rpc/lingling_publish", applied=True)
        self.publish(self.here)  # 其實發成了，還不知道
        self.sync()
        self.other.set_stage_headcount(self.row, voice, Headcount(8))
        self.desks[self.other]._jobs.advance(3600)
        self.publish(self.other)
        self.sync()
        self.look(self.here)
        self.sync()
        for core in (self.here, self.other):
            self.assertEqual(core.view.concerts.last_published(self.row).voices[voice].count, "8", core._device)
            self.assertEqual(self.state(core), PublishState.SENT, core._device)

    def test_one_that_just_gave_up_does_not_take_the_others_off_the_record(self):
        """這一台剛看過、華夏上沒有，清掉了；還沒同步，另一台就發成了"""
        self.huaxia.drop_requests("POST", "/rest/v1/rpc/lingling_publish")
        self.publish(self.here)
        self.sync()
        self.look(self.here)
        self.assertEqual(self.here.huaxia_piece(self.row), "")
        self.publish(self.other)
        self.sync()
        self.assert_both_can_recall_it()

    def test_what_one_sends_is_sent_on_the_other_too(self):
        self.publish(self.here)
        self.sync()
        self.assertEqual(self.state(self.other), PublishState.SENT)
        self.assertEqual([each.action for each in self.logged()], [PublishAction.START, PublishAction.RESULT])
        self.assertEqual({(each.concert_id, each.group_id) for each in self.logged()}, {(self.concert_id, self.row)})
        self.assertEqual((self.here.publishing.log, self.here.status.unsent), ((), 0))
        self.other.set_stage_headcount(self.row, self.other.view.piece(self.piece).voices[0].part_id, Headcount(3))
        self.publish(self.other)
        self.assertEqual(len(self.huaxia.tables["pieces"]), 1)
        self.assertEqual(sorted(row["needed"] for row in self.huaxia.tables["piece_parts"]), ["1", "3"])

    def test_sending_the_same_concert_at_the_same_moment_makes_one_of_everything(self):
        self.huaxia.before("/rest/v1/rpc/lingling_publish", lambda: self.publish(self.other))
        self.publish(self.here)
        self.assertEqual([self.state(core) for core in (self.here, self.other)], [PublishState.SENT] * 2)
        self.assertEqual({table: len(self.huaxia.tables[table]) for table in ("pieces", "piece_parts", "scores", "piece_folders")},
                         {"pieces": 1, "piece_parts": 2, "scores": 3, "piece_folders": 1})
        self.sync()
        self.assertEqual([self.state(core) for core in (self.here, self.other)], [PublishState.SENT] * 2)
        self.assertEqual(self.here.publishing.started, {})

    def test_the_one_sent_last_is_what_both_remember(self):
        voice = self.here.view.piece(self.piece).voices[0].part_id
        self.here.set_stage_headcount(self.row, voice, Headcount(3))
        self.publish(self.here)
        self.other.set_stage_headcount(self.row, voice, Headcount(5))
        self.desks[self.other]._jobs.advance(60)  # 晚一分鐘才發
        self.desks[self.other].start(self.concert_id, [self.row], "", {self.row: {voice: CountChoice(True, "3")}})
        self.desks[self.other]._jobs.finish()
        self.sync()
        last = [core.view.concerts.last_published(self.row).voices[voice].count for core in (self.here, self.other)]
        self.assertEqual(last, ["5", "5"])

    def test_clearing_old_files_does_not_take_what_the_other_is_about_to_register(self):
        """這台傳好了還沒登記，另一台剛好在清沒有登記的檔：查過登記之後、刪掉之前，這台登記了"""
        self.publish(self.here)
        self.sync()
        voices = self.here.view.piece(self.piece).voices
        path = os.path.join(self.folder("新的", "琵琶.pdf"), "琵琶.pdf")
        self.here.put_score(self.piece, "", voices[0].part_id, path)
        self.huaxia.drop_requests("POST", "/rest/v1/rpc/lingling_publish")
        self.publish(self.here)

        def go_on() -> None:
            """這一台接著發"""
            self.desks[self.here].go_on(self.concert_id)
            self.desks[self.here]._jobs.finish()
        self.huaxia.before("/storage/v1/object/scores", go_on)
        self.other.set_stage_headcount(self.row, voices[1].part_id, Headcount(3))
        self.publish(self.other)
        go_on()
        self.assertEqual({row["file_path"] for row in self.huaxia.tables["scores"]} - self.huaxia.objects.keys(), set())

    def test_files_nobody_registered_for_a_day_are_cleared(self):
        self.huaxia.drop_requests("POST", "/rest/v1/rpc/lingling_publish")
        self.publish(self.here)
        self.replace_scores(self.here)
        self.publish(self.here)
        self.assertEqual(len(self.huaxia.objects), 5)  # 沒登記成的三份還在
        self.huaxia.age_objects(days=2)
        self.here.set_stage_headcount(self.row, self.here.view.piece(self.piece).voices[1].part_id, Headcount(3))
        self.publish(self.here)
        self.assertEqual(self.huaxia.objects.keys(), {row["file_path"] for row in self.huaxia.tables["scores"]})

    def test_one_giving_up_while_the_other_does_not_know_yet_leaves_it_on_the_record(self):
        """這台當作沒發過；另一台剛好做成了，卻沒收到回應：同步之後兩台都還認得出，刪不掉"""
        self.huaxia.drop_requests("POST", "/rest/v1/rpc/lingling_publish")
        self.publish(self.here)
        self.sync()
        self.look(self.here)
        self.assertEqual(self.here.huaxia_piece(self.row), "")
        self.huaxia.drop_requests("POST", "/rest/v1/rpc/lingling_publish", applied=True)
        self.publish(self.other)
        self.assertEqual(list(self.other.publishing.started), [self.row])
        self.sync()
        for core in (self.here, self.other):
            with self.assertRaises(OnHuaXia):
                core.remove_from_program([self.row])
        self.look(self.other)
        self.sync()
        self.assert_both_can_recall_it()

    def test_a_log_whose_answer_never_came_is_not_written_twice(self):
        self.publish(self.here)
        self.sheets.fail_write(1, CatalogErrorKind.OFFLINE, applied=True)
        self.sync()
        self.assertEqual(len(self.logged()), 2)

    def test_deleting_the_concert_on_the_other_computer_asks_instead_of_losing_what_is_out_there(self):
        for first, second in ((self.here, self.other), (self.other, self.here)):
            with self.subTest(first=first._device):
                self.doCleanups()
                self.setUp()
                first, second = (self.here, self.other) if first._device == "這台" else (self.other, self.here)
                self.publish(self.here)
                self.other.remove_concert(self.concert_id)
                for core in (first, second, first, second):
                    core.send_now()
                    core.look()
                    self.jobs.finish()
                self.jobs.advance(60)
                self.assertIn(self.row, self.here.view.concerts.concert(self.concert_id).ids)
                asked = next(core for core in (self.here, self.other) if core.elsewhere.to_choose)
                item, = asked.elsewhere.to_choose
                concert = asked.view.concerts.concert(self.concert_id)
                keeping = 0 if concert and self.row in concert.ids else 1  # 第 0 個是留著這台的
                with self.assertRaises(OnHuaXia) as refused:  # 刪掉的那一邊不能選，要先收回
                    asked.choose(item, 1 - keeping)
                self.assertEqual(refused.exception.concerts, ["夏季公演 臺北場"])
                asked.choose(item, keeping)
                self.sync()
                self.assertEqual([self.row in core.view.concerts.concert(self.concert_id).ids for core in (self.here, self.other)], [True] * 2)

    def test_without_google_the_log_waits_on_this_computer(self):
        self.google.fail_next(CatalogErrorKind.OFFLINE, times=100)
        self.publish(self.here)
        self.jobs.advance(60)
        self.assertEqual((len(self.here.publishing.log), self.here.status.unsent), (2, 2))  # 那一首與那一場
        self.google.stop_failing()
        self.sync()
        self.assertEqual((len(self.logged()), self.state(self.other)), (2, PublishState.SENT))


if __name__ == "__main__":
    unittest.main()
