# -*- coding: utf-8 -*-
"""
好幾台電腦各走各的：一台的背景工作做到一半，另一台已經讀到、又改了

其他的測試兩台共用一個時鐘（tests/manual_jobs.py），一台到 Drive 了、試算表還沒寫的那幾秒別台都還沒讀到。這裡每台各有自己的
（tests/catalog_core_case.py 的 OwnClocksCase），亂做一通的在 tests/test_catalog_own_clocks_random.py。
"""
import itertools
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core.catalog_constants import SHEET_PARTS
from core.catalog_status import StatusKind
from core.models import Headcount
from core.piece_info import InfoField
from core.score_moves import planned_moves
from tests.catalog_core_case import OwnClocksCase


class TestPutBackOnDrive(OwnClocksCase):
    """譜換到了 Drive、試算表還沒寫，又換回試算表寫的那一份：那段時間讀到的電腦也要跟著換回去"""

    def setUp(self):
        super().setUp()
        self.here = self.started("這台")
        self.piece = self.imported(self.here, self.folder("春江花月夜", "梆笛.pdf", "高胡.pdf"))
        self.voice = self.piece.voices[1]
        self.sync(self.here)
        self.there = self.started("那台")
        for core in (self.here, self.there):
            core.watch()
            self.later(core, 1800)

    def scores(self) -> list:
        """高胡的內容：兩台看到的、試算表寫的、Drive 上的"""
        row = self.row_of(SHEET_PARTS, id=self.voice.part_id)
        seen = [self.kept(core).rows[SHEET_PARTS].get(self.voice.part_id, {}).get("md5") for core in (self.here, self.there)]
        return [*seen, row["md5"], self.google.drive.file(row["drive_file_id"]).md5]

    def test_undoing_it_is_seen_by_one_that_opened_meanwhile(self):
        theirs = self.replace_score(self.there, self.voice.part_id, self.score("那台的"))
        self.clock(self.there).finish()
        self.here = self.reopened(self.here)
        self.here.watch()
        self.assertEqual(self.scores()[0], theirs)
        self.there.undo()
        for core in (self.there, self.here, self.there):
            self.later(core, 120)
        self.assertEqual(self.scores(), [self.voice.md5] * 4)
        self.assertEqual([core.status.kind for core in (self.here, self.there)], [StatusKind.COMPLETE] * 2)

    def test_choosing_the_one_on_google_is_seen_by_the_others(self):
        """那台換了譜、馬上刪掉整首，這台剛好改了曲名：那台選了照 Google 的，這台看過那台換上去的也換回來"""
        self.here.set_info(self.piece.id, "", self.piece.edition_id, InfoField.TITLE, "春江")
        self.clock(self.here).finish()
        theirs = self.replace_score(self.there, self.voice.part_id, self.score("那台的"))
        self.clock(self.there).finish()
        self.there.remove_piece(self.piece.id)
        self.later(self.here, 60)
        self.later(self.there, 60)
        self.later(self.here, 900)
        self.assertEqual(self.scores()[0], theirs)
        asked, = self.there.elsewhere.to_choose
        self.there.choose(asked, 1)
        for core in (self.there, self.here, self.there):
            self.later(core, 120)
        self.assertEqual(self.scores(), [self.voice.md5] * 4)
        requests = self.google.sheets_requests
        for core in (self.there, self.here) * 3:
            self.later(core, 3600)
        self.assertLessEqual(self.google.sheets_requests - requests, 4, "寫過一次就好，不會一直你寫我讀")

    def test_the_sheet_says_what_is_on_drive_after_both_chose_the_one_on_google(self):
        """第三台換到了 Drive、試算表還沒寫就刪掉整首，那台離線也換過：兩台先後都選照 Google 的，後選的把第三台那一份又放回 Drive。
        沒有哪一台記得試算表那一格是自己蓋掉的，由放回去的那一台寫"""
        third = self.started("第三台")
        self.replace_score(self.there, self.voice.part_id, self.score("那台的"))
        self.there.add_voice(self.piece.id, "", "中胡")  # 所以第三台刪整首時要先問
        theirs = self.replace_score(third, self.voice.part_id, self.score("第三台的"))
        self.clock(third).finish()
        third.remove_piece(self.piece.id)
        everyone = (self.here, self.there, third)
        for core in everyone:
            core.start()
        self.sync(*everyone, *everyone, seconds=30)
        for core in (third, self.there):  # 那台還沒讀到第三台換回去了
            for asked in core.elsewhere.to_choose:
                core.choose(asked, 1)
                self.later(core, 30)
        for core in everyone:
            core.start()
            self.later(core, 700)
        self.assertEqual([core.status.kind for core in everyone], [StatusKind.COMPLETE] * 3)
        self.assertEqual(self.scores(), [theirs] * 4)
        for core in everyone:
            self.assert_same_as_google(core)

    def test_one_put_back_over_this_one_is_asked_about(self):
        """這台連換兩次、都還沒寫進試算表，那台看到之後把第一次的拿了回來、寫好了：不是試算表寫得慢，是之後又換過，兩份都留著讓人選"""
        for use_theirs in (True, False):
            with self.subTest(use_theirs=use_theirs):
                self.doCleanups()
                self.setUp()
                first, second = self.replace_score(self.here, self.voice.part_id, self.score("第一份")), ""
                for _time in range(2):  # 那台每一份都看到了
                    self.clock(self.here).finish()
                    self.there = self.reopened(self.there)
                    second = second or self.replace_score(self.here, self.voice.part_id, self.score("第二份"))
                self.assertEqual(self.scores()[1], second)
                self.there.take_back(next(each.mark for each in self.there.thrown if each.scores[0].md5 == first))
                self.later(self.there, 60)
                self.assertEqual(self.scores()[2:], [first] * 2)
                self.later(self.here, 60)
                asked, = self.here.elsewhere.to_choose
                self.here.choose(asked, 1 if use_theirs else 0)
                for core in (self.here, self.there, self.here):
                    self.sync(core, seconds=120)
                self.assertEqual(self.scores(), [first if use_theirs else second] * 4)

    def test_the_sheet_is_right_even_if_both_are_closed_right_after_choosing(self):
        """同上，兩台接著選好、送完就關掉，沒有再開：後選的那台還當 Drive 上一直是那一份，送的那一次照樣把試算表寫對"""
        third = self.started("第三台")
        self.replace_score(self.there, self.voice.part_id, self.score("那台的"))
        self.there.add_voice(self.piece.id, "", "中胡")
        theirs = self.replace_score(third, self.voice.part_id, self.score("第三台的"))
        self.clock(third).finish()
        third.remove_piece(self.piece.id)
        everyone = (self.here, self.there, third)
        for core in everyone:
            core.start()
        self.sync(*everyone, *everyone, seconds=12)
        for core in (third, self.there):
            for asked in core.elsewhere.to_choose:
                core.choose(asked, 1)
                self.later(core, 5)  # 送完了，還沒到再看一次的時候
            core.stop()
        self.assertEqual(self.scores()[1:], [theirs] * 3)
        self.sync(self.here)
        self.assertEqual(self.scores()[0], theirs)


class TestTakenOutAgain(OwnClocksCase):
    """那台丟掉的檔，這台還不知道就從垃圾桶拿回來：之後沒有人要了，也還有人丟"""

    def test_a_file_taken_out_by_one_that_did_not_know_is_thrown_away_again(self):
        for mine, last in itertools.product(("drop_score", "remove_voice"), ("drop_score", "remove_voice", "swap")):
            with self.subTest(mine=mine, last=last):
                self.doCleanups()
                self.setUp()
                here, there = self.started("這台"), self.started("那台")
                piece = self.imported(here, self.folder("春江花月夜", "梆笛.pdf", "高胡.pdf"))
                voice = piece.voices[1].part_id
                self.sync(here, there)
                file_id = self.row_of(SHEET_PARTS, id=voice)["drive_file_id"]
                getattr(here, mine)(voice)
                here.undo()
                here.set_headcount(piece.voices[0].part_id, Headcount(3, 3))
                there.remove_piece(piece.id)
                self.sync(there)
                there.undo()
                if last == "swap":
                    there.swap_scores(voice, there.add_voice(piece.id, "", "琵琶"))
                else:
                    getattr(there, last)(voice)
                self.clock(there).finish()
                here.start()
                self.clock(here).finish()
                for core in (there, here) * 3:
                    self.sync(core, seconds=120)
                self.assertEqual([core.status.kind for core in (here, there)], [StatusKind.COMPLETE] * 2)
                self.assert_trash_is_right()
                registered = [row["drive_file_id"] for row in self.rows_of(SHEET_PARTS)]
                self.assertEqual(self.google.drive.is_trashed(file_id), file_id not in registered)
                for core in (here, there):
                    self.assert_same_as_google(core)

    def test_the_folders_of_a_deleted_piece_go_when_the_last_file_in_them_was_from_here(self):
        """這台刪掉整首時，那台剛放的一份還在裡面，資料夾先留著；那台丟掉那一份之後，空的資料夾由那台收"""
        for movement, undone in itertools.product(("", "甲段"), (True, False)):
            with self.subTest(movement=movement, undone=undone):
                self.doCleanups()
                self.setUp()
                here, there = self.started("這台"), self.started("那台")
                piece = self.imported(here, self.folder("春江花月夜", "梆笛.pdf", "高胡.pdf"))
                if movement:
                    here.set_info(piece.id, "", piece.edition_id, InfoField.MOVEMENT, movement)
                self.sync(here, there)
                places = [place.id for place in here.view.piece(piece.id).places] or [""]
                there.put_score(piece.id, places[0], "", self.score("總譜"))
                self.clock(there).finish()
                here.remove_piece(piece.id)
                if undone:
                    there.undo()
                self.sync(here, there, here, there, seconds=120)
                for asked in there.elsewhere.to_choose:
                    there.choose(asked, 1)
                self.sync(there, here, there, seconds=120)
                left = [self.drive_path(each.id) for each in self.google.drive.everything() if not each.trashed]
                self.assertEqual([path for path in left if "春江" in path], [])

    def test_a_folder_taken_out_by_one_that_never_knew_it_goes_again(self):
        """那台改成樂章、譜搬進子資料夾之後刪掉整首；這台還不知道有樂章，剛拿掉又復原一份、改了曲名，把檔連同那個子資料夾拿回來。
        選了照那台的刪掉，不留下空的子資料夾"""
        here, there = self.started("這台"), self.started("那台")
        piece = self.imported(here, self.folder("春江花月夜", "梆笛.pdf", "高胡.pdf"))
        self.sync(here, there)
        there.set_info(piece.id, "", piece.edition_id, InfoField.MOVEMENT, "甲段")
        self.sync(there)
        here.remove_voice(piece.voices[0].part_id)
        here.undo()
        here.set_info(piece.id, "", piece.edition_id, InfoField.TITLE, "春江")
        there.remove_piece(piece.id)
        self.sync(there, here)
        asked, = here.elsewhere.to_choose
        here.choose(asked, 1)
        self.sync(here, there, here, seconds=120)
        left = [self.drive_path(each.id) for each in self.google.drive.everything() if not each.trashed]
        self.assertEqual([path for path in left if "春江" in path], [])


class TestNameOnDrive(OwnClocksCase):
    """Drive 上的檔名跟著曲名改"""

    def test_a_name_given_just_before_choosing_the_other_one_still_follows_the_title(self):
        """那台刪掉前一個聲部、換了譜，Drive 上的檔名改成 01；要先選用哪一份，所以試算表還寫著 02。選了照 Google 的馬上關掉再開，這台這時
        改了曲名：那個 01 是泠靈取的，不是人取的，照樣跟著改"""
        here, there = self.started("這台"), self.started("那台")
        piece = self.imported(here, self.folder("春江花月夜", "梆笛.pdf", "高胡.pdf"))
        voice = piece.voices[1].part_id
        self.sync(here, there)
        there.remove_voice(piece.voices[0].part_id)
        self.replace_score(here, voice, self.score("這台的"))
        self.sync(here)
        self.replace_score(there, voice, self.score("那台的"))
        self.sync(there)
        asked, = there.elsewhere.to_choose
        there.choose(asked, 1)
        here.set_info(piece.id, "", piece.edition_id, InfoField.TITLE, "春江")
        there.stop()
        self.sync(here)
        there = self.reopened(there)
        for core in (here, there, here, there):
            self.sync(core, seconds=120)
        row = self.row_of(SHEET_PARTS, id=voice)
        self.assertEqual((row["file_name"], self.google.drive.file(row["drive_file_id"]).name), ("01-春江-高胡.pdf",) * 2)


class TestStoppedRightAfter(OwnClocksCase):
    """這台剛換好一份譜在哪一列（移到別首、給缺譜的聲部、對調、拿回來），試算表還沒寫就關掉或睡著；那台還看到它在原本那裡，往那個檔放了
    別的、又拿掉。這台再打開，那一份不能無聲變成那台的：要嘛還是它，要嘛問過"""

    # 這台做什麼
    DONE = ("移過去多一個聲部", "移過去補上缺的", "移過去換掉", "給缺譜的聲部", "對調", "拿回來")
    # 那台之後在原本那裡做什麼
    AFTER = ("刪譜", "刪聲部", "復原", "留著", "給別的聲部")

    def test_what_was_placed_here_never_turns_into_theirs(self):
        for done, after, seconds, is_asleep in itertools.product(self.DONE, self.AFTER, (1, 30), (False, True)):
            with self.subTest(done=done, after=after, seconds=seconds, is_asleep=is_asleep):
                self.doCleanups()
                self.setUp()
                self.play(done, after, seconds, is_asleep)

    def test_one_moved_away_while_it_was_being_replaced_there_is_still_it(self):
        """那台把將進酒的梆笛換掉，還沒寫進試算表就移走、給別的聲部或刪掉；這台同時把原本那一份移到別首：移過去的還是原本那一份，或問過"""
        for after, order in itertools.product(("移走", "給別的聲部", "刪譜"), ("這台先", "那台先")):
            with self.subTest(after=after, order=order):
                self.doCleanups()
                self.setUp()
                here = self.started("這台")
                target = self.imported(here, self.folder("將進酒", "梆笛.pdf", "高胡.pdf"))
                other, added = here.create_piece("雨夜花"), here.add_voice(target.id, "", "大提琴")
                self.later(here, 120)
                there, flute = self.started("那台"), target.voices[0]
                away = here.view.piece(other).place
                self.replace_score(there, flute.part_id, self.score("那台放的"))
                moved = self.moved(here, target.place, away, flute.part_id)
                self.clock(here).finish()
                self.clock(there).finish()
                {
                    "移走": lambda: self.moved(there, target.place, away, flute.part_id), "刪譜": lambda: there.drop_score(flute.part_id),
                    "給別的聲部": lambda: there.swap_scores(flute.part_id, added),
                }[after]()
                for core in (here, there) if order == "這台先" else (there, here):
                    self.sync(core)
                self.assertTrue(here.elsewhere.to_choose or self.contents(here)[moved] == flute.md5, "無聲變掉了")
                self.settle(here, there)

    @staticmethod
    def moved(core, source, target, part_id: str) -> str:
        """移一份到另一處，回傳到了哪一列"""
        view = core.view
        return core.move_scores(source, target, planned_moves(view.at(source), view.at(target), [part_id], view.book))[part_id]

    def play(self, done: str, after: str, seconds: float, is_asleep: bool) -> None:
        """一種情況

        Args:
            done: 這台做什麼（DONE）
            after: 那台做什麼（AFTER）
            seconds: 那台放了別的之後過幾秒才拿掉：1 秒時試算表還沒寫
            is_asleep: 這台只是睡著，再醒來；False 是關掉再開
        """
        here = self.started("這台")
        source = self.imported(here, self.folder("春江花月夜", "梆笛.pdf", "琵琶.pdf", "高胡.pdf"))
        target = self.imported(here, self.folder("將進酒", "梆笛.pdf", "大提琴.pdf"))
        here.add_voice(source.id, "", "中胡")
        here.add_voice(target.id, "", "高胡")
        self.later(here, 120)
        there, source = self.started("那台"), here.view.piece(source.id)
        if done == "拿回來":
            here.drop_score(source.voices[1].part_id)
            self.sync(here, there)
        part_id, md5 = self.place(here, done, source, target)
        self.clock(here).finish()  # 看過 Drive 了，試算表還沒寫
        self.take_over(there, done, after, source, seconds)
        if is_asleep:
            here.start()
        else:
            here = self.reopened(here)
        self.later(here, 60)
        asked = [conflict for conflict in here.elsewhere.to_choose if md5 == self.contents(here).get(part_id)]
        self.assertTrue(asked or self.contents(here).get(part_id) == md5, "無聲變掉了")
        self.settle(here, there)

    def settle(self, here, there) -> None:
        """要選的都留這台的，都送完：兩台、試算表與 Drive 一樣"""
        for _time in range(6):
            for core in (here, there):
                for conflict in core.elsewhere.to_choose[:1]:
                    core.choose(conflict, 0)
                self.sync(core, seconds=120)
        for core in (here, there):
            self.assertEqual((core.status.kind, core.status.to_choose), (StatusKind.COMPLETE, 0))
            self.assertEqual(self.contents(core), self.contents(here))
        for row in self.rows_of(SHEET_PARTS):
            if row["drive_file_id"].startswith("gen-"):
                self.assertEqual(self.google.drive.file(row["drive_file_id"]).md5, row["md5"], row["instrument_name"])

    def contents(self, core) -> dict:
        """分譜 → 內容"""
        return {part_id: row["md5"] for part_id, row in self.kept(core).rows[SHEET_PARTS].items()}

    def place(self, here, done: str, source, target) -> tuple:
        """這台做的；回傳（那一份到了哪一列，是哪一份）"""
        name = {"移過去多一個聲部": "琵琶", "移過去補上缺的": "高胡", "移過去換掉": "梆笛"}.get(done)
        voices = {row.name: row for row in source.voices}
        if name is not None:
            return self.moved(here, source.place, target.place, voices[name].part_id), voices[name].md5
        pipa = voices["琵琶"]
        if done == "拿回來":
            here.take_back(next(each.mark for each in here.thrown if each.part_id == pipa.part_id))
            return pipa.part_id, pipa.md5
        other = voices["中胡" if done == "給缺譜的聲部" else "高胡"]
        here.swap_scores(pipa.part_id, other.part_id)
        return other.part_id, pipa.md5

    def take_over(self, there, done: str, after: str, source, seconds: float) -> None:
        """那台還沒看到，在原本那裡放了別的，接著拿掉、移走、復原，或留著"""
        voices = {row.name: row.part_id for row in source.voices}
        part_id = voices[{"移過去補上缺的": "高胡", "移過去換掉": "梆笛"}.get(done, "琵琶")]
        self.replace_score(there, part_id, self.score("那台放的"))
        self.clock(there).finish()
        self.later(there, seconds)
        {
            "刪譜": lambda: there.drop_score(part_id), "刪聲部": lambda: there.remove_voice(part_id), "復原": there.undo, "留著": lambda: None,
            "給別的聲部": lambda: there.swap_scores(part_id, voices["中胡"]),
        }[after]()
        self.later(there, 30)


if __name__ == "__main__":
    unittest.main()
