# -*- coding: utf-8 -*-
"""
兩台電腦一起動的時候，把譜移到別首、復原、重做、改回去：固定先後的

每一種做完都用同一套核對（tests/two_movers.py）：每一份在對的那一首、至少有一處，狀態說傳好了就真的傳好了。亂做一通的在
tests/test_catalog_moved_random.py。
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from core.catalog_constants import SHEET_PARTS
from core.catalog_cuts import add_combined
from core.catalog_errors import CatalogErrorKind
from core.models import Headcount
from core.score_moves import movable
from tests.synthetic_pdfs import numbered_pdf
from tests.two_movers import TwoMovers


class TestUndoAfterTheOther(TwoMovers):
    """這台移過去、兩台都看到了；另一台動過之後，這台復原或重做"""

    def test_what_was_moved_is_replaced_over_there(self):
        """多的聲部、補上缺的各一次：原本那一份回到原本那首，也傳得上去；換上的留在那首"""
        for voice, there in (("琵琶", "琵琶"), ("二胡 II", "二胡 II")):
            with self.subTest(voice):
                self.setUp()
                self.begin()
                self.move(self.here, self.source, self.target, voice)
                self.sync()
                new = self.labels[self.put(self.there, self.target, there)]
                self.sync()
                self.assertEqual(self.here.undo().skipped, 1)
                self.sync()
                self.reopen()
                for core in (self.here, self.there):
                    self.assertEqual((self.at(core, self.source, voice), self.at(core, self.target, there)), (f"春江花月夜/{voice}", new))
                self.check()

    def test_redone_after_the_old_place_was_replaced(self):
        for voice, there in (("琵琶", "琵琶"), ("二胡 II", "二胡 II")):
            with self.subTest(voice):
                self.setUp()
                self.begin()
                self.move(self.here, self.source, self.target, voice)
                self.sync()
                self.here.undo()
                self.sync()
                self.put(self.there, self.source, voice)
                self.sync()
                self.here.redo()
                self.sync()
                self.reopen()
                self.check()

    def test_a_voice_removed_at_the_same_time_does_not_change_what_was_moved(self):
        """這台移過去、寫進試算表了；另一台還沒看到，在原本那裡換了一份、傳上去，又刪掉聲部、那份譜或整首"""
        for voice, there in (("琵琶", "琵琶"), ("二胡 II", "二胡 II")):
            for how in ("聲部", "譜", "整首"):
                for wait in (0, 1, 2, 4, 8, 20):
                    with self.subTest(voice=voice, how=how, wait=wait):
                        self.setUp()
                        self.begin()
                        self.move(self.here, self.source, self.target, voice)
                        while not any(
                            row["edition_id"] == self.target.edition_id and row["instrument_name"] == there and row["md5"]
                            for row in self.rows_of(SHEET_PARTS)
                        ):
                            self.assertTrue(self.jobs.one_more())
                        self.put(self.there, self.source, voice)
                        for _step in range(wait):
                            self.jobs.one_more()
                        if self.there.view.at(self.source) is None or not self.row(self.there, self.source, voice).has_score:
                            continue  # 等的時候已經看到移走了
                        self.take_out(self.there, self.source, "" if how == "整首" else voice, keep_voice=how == "譜")
                        self.sync()
                        self.choose_all()
                        for core in (self.here, self.there):
                            self.assertEqual(self.at(core, self.target, there), f"春江花月夜/{voice}")
                        self.check()

    def test_replaced_over_there_while_the_piece_it_went_to_is_deleted_there(self):
        """另一台刪掉了移去的那首、又把原本那一份換掉，內容已經放進同一個檔，才看到移走：選了留著那首，移過去的還是原本那一份。中間有一陣子
        傳不上去也一樣"""
        for voice, there, wait, is_failing in (
            *(("琵琶", "琵琶", wait, is_failing) for wait in (0, 1, 2, 3, 4, 6, 8, 12, 20) for is_failing in (False, True)),
            *(("二胡 II", "二胡 II", wait, False) for wait in (0, 2, 4, 8, 20)),
        ):
            with self.subTest(voice=voice, wait=wait, is_failing=is_failing):
                self.setUp()
                self.begin()
                self.move(self.here, self.source, self.target, voice)
                while not any(
                    row["edition_id"] == self.target.edition_id and row["instrument_name"] == there and row["md5"]
                    for row in self.rows_of(SHEET_PARTS)
                ):
                    self.assertTrue(self.jobs.one_more())
                if self.there.view.at(self.source) is None or not self.row(self.there, self.source, voice).has_score:
                    continue
                self.take_out(self.there, self.target)
                self.put(self.there, self.source, voice)
                for _step in range(wait):
                    self.jobs.one_more()
                if is_failing:
                    self.google.drive.fail_contents = CatalogErrorKind.OTHER
                    self.sync()
                    self.google.drive.fail_contents = None
                self.sync()
                self.keep_the_piece()
                for core in (self.here, self.there):
                    self.assertEqual(self.at(core, self.target, there), f"春江花月夜/{voice}")
                self.check()

    def keep_the_piece(self) -> None:
        """要人選的：留著移去的那首；其他的照第一個"""
        for _time in range(20):
            asked = [(core, item) for core in (self.here, self.there) for item in core.elsewhere.to_choose]
            if not asked:
                return
            core, item = asked[0]
            is_deleted_here = core.view.at(self.target) is None and item.piece_id == self.target.piece_id
            core.choose(item, 1 if is_deleted_here else 0)
            self.is_chosen = True
            self.sync()
        self.fail("選不完")


class TestAlwaysSomewhere(TwoMovers):
    """每一份譜至少有一處看得到：放不回原本那一列的，留在移去的那首"""

    def test_the_old_piece_was_deleted(self):
        """5 份全移走，另一台把空的那首刪了，這台復原：留在移去的那首，說有幾份沒有動"""
        self.begin()
        self.move(self.here, self.source, self.target)
        self.sync()
        before = self.where(self.here)
        self.take_out(self.there, self.source)
        self.sync()
        done = self.here.undo()
        self.sync()
        self.assertEqual(self.where(self.here), before)
        self.assertEqual((done.is_changed, done.skipped, self.stayed(done)), (False, 0, [
            ("將進酒", voice) for voice in ("", "梆笛", "琵琶", "二胡 I", "二胡 II")
        ]))
        self.check()

    def test_only_the_voice_was_deleted(self):
        self.begin()
        self.move(self.here, self.source, self.target, "琵琶", "二胡 II", "梆笛")
        self.sync()
        self.take_out(self.there, self.source, "琵琶")
        self.sync()
        done = self.here.undo()
        self.sync()
        for core in (self.here, self.there):
            self.assertEqual([self.at(core, self.target, voice) for voice in ("琵琶", "二胡 II", "梆笛")], [
                "春江花月夜/琵琶", "缺", "將進酒/梆笛",
            ])
            self.assertEqual([self.at(core, self.source, voice) for voice in ("二胡 II", "梆笛")], ["春江花月夜/二胡 II", "春江花月夜/梆笛"])
        self.assertEqual((done.is_changed, done.skipped, self.stayed(done)), (True, 0, [("將進酒", "琵琶")]))
        self.check()

    def test_the_old_place_was_filled_again(self):
        for voice, there in (("琵琶", "琵琶"), ("二胡 II", "二胡 II")):
            with self.subTest(voice):
                self.setUp()
                self.begin()
                self.move(self.here, self.source, self.target, voice)
                self.sync()
                new = self.labels[self.put(self.there, self.source, voice)]
                self.sync()
                self.assertEqual(self.stayed(self.here.undo()), [("將進酒", there)])
                self.sync()
                for core in (self.here, self.there):
                    self.assertEqual((self.at(core, self.source, voice), self.at(core, self.target, there)), (new, f"春江花月夜/{voice}"))
                self.check()

    def test_a_voice_renamed_over_there_stays_without_the_score(self):
        """多的聲部另一台改了名：譜回到原本那首，聲部留著，變成缺譜"""
        self.begin()
        self.move(self.here, self.source, self.target, "琵琶")
        self.sync()
        self.there.rename_voice(self.row(self.there, self.target, "琵琶").part_id, "柳琴")
        self.sync()
        self.here.undo()
        self.sync()
        for core in (self.here, self.there):
            self.assertEqual((self.at(core, self.source, "琵琶"), self.at(core, self.target, "柳琴")), ("春江花月夜/琵琶", "缺"))
        self.check()

    def test_giving_a_score_to_another_voice_of_the_same_piece(self):
        """同一首裡把譜給缺譜的聲部：原本那個聲部另一台補上了、刪掉了，復原時那一份也不會不見"""
        for how in ("補上", "刪掉"):
            with self.subTest(how):
                self.setUp()
                self.begin()
                given, taker = (self.row(self.here, self.target, voice).part_id for voice in ("二胡 I", "二胡 II"))
                self.here.swap_scores(given, taker)
                self.sync()
                if how == "補上":
                    self.put(self.there, self.target, "二胡 I")
                else:
                    self.take_out(self.there, self.target, "二胡 I")
                self.sync()
                self.assertEqual(self.stayed(self.here.undo()), [("將進酒", "二胡 II")])
                self.sync()
                for core in (self.here, self.there):
                    self.assertEqual(self.at(core, self.target, "二胡 II"), "將進酒/二胡 I")
                self.check()

    def test_closed_before_it_went_up(self):
        """換掉那首的要先把內容傳上去才寫得進試算表，這之前就關掉了：試算表上原本那一列還是它，別台照樣看得到；再打開就接著傳"""
        for again in ("移過去", "復原", "重做"):
            with self.subTest(again):
                self.setUp()
                self.begin()
                plan = self.move(self.here, self.source, self.target)
                for step in {"移過去": (), "復原": (self.here.undo,), "重做": (self.here.undo, self.here.redo)}[again]:
                    self.sync()
                    step()
                self.google.drive.fail_contents = CatalogErrorKind.OTHER
                self.jobs.advance(60)
                self.here.stop()
                self.there.look()
                self.jobs.advance(60)
                self.assertLessEqual({move.md5 for move in plan.moves}, self.where(self.there).keys())
                self.google.drive.fail_contents = None
                self.here = self.computer("這台")
                self.sync()
                self.check()

    def test_only_the_new_place_was_seen_yet(self):
        """內容先到 Drive、試算表還沒寫：另一台只看到那首的換了一份，這時換掉它、改回去；接著才知道原本那一列空了，那一份回到原本那一列"""
        for how in ("換掉", "改回去"):
            with self.subTest(how):
                self.setUp()
                self.begin()
                self.move(self.here, self.source, self.target, "梆笛")
                self.there.look()
                while self.at(self.there, self.target, "梆笛") != "春江花月夜/梆笛":
                    self.assertTrue(self.jobs.one_more())
                self.assertEqual(self.at(self.there, self.source, "梆笛"), "春江花月夜/梆笛", "還沒看到移走")
                if how == "換掉":
                    new = self.labels[self.put(self.there, self.target, "梆笛")]
                else:
                    item, = self.there.elsewhere.on_computer
                    self.there.put_back(item)
                    new = "將進酒/梆笛"
                self.sync()
                for core in (self.here, self.there):
                    self.assertEqual((self.at(core, self.source, "梆笛"), self.at(core, self.target, "梆笛")), ("春江花月夜/梆笛", new))
                self.check()


class TestChangedBack(TwoMovers):
    """「別處改的」改回去：一次移動是整件一起"""

    def moves(self, core=None) -> list:
        """別台電腦改的、動到譜的每一項"""
        items = (core or self.there).elsewhere.on_computer
        return [item for item in items if any(change.sheet == SHEET_PARTS for change in item.changes)]

    def assert_as_before(self, before: dict) -> None:
        """兩台都看到每一份回到原本的地方"""
        self.sync()
        for core in (self.here, self.there):
            self.assertEqual({md5: sorted(places) for md5, places in self.where(core).items()}, {
                md5: sorted(places) for md5, places in before.items()
            })
        self.check()

    def test_one_move_is_one_and_both_pieces_are_as_they_were(self):
        """「別處改的」裡一次移動是一項：在另一台改回去，兩首都回到原樣"""
        for voices in (("琵琶",), ("二胡 II",), ("梆笛",), ()):
            with self.subTest(voices):
                self.setUp()
                self.begin()
                before = self.where(self.here)
                self.move(self.here, self.source, self.target, *voices)
                self.sync()
                item, = self.moves()
                self.assertEqual(self.there.put_back(item).skipped, 0)
                self.assertEqual(self.moves(), [])
                self.assert_as_before(before)

    def test_giving_and_swapping_in_one_piece(self):
        """給缺譜的聲部、兩個聲部對調也是一項"""
        for pair in (("二胡 I", "二胡 II"), ("梆笛", "二胡 I")):
            with self.subTest(pair):
                self.setUp()
                self.begin()
                before = self.where(self.here)
                self.here.swap_scores(*(self.row(self.here, self.target, voice).part_id for voice in pair))
                self.sync()
                item, = self.moves()
                self.assertEqual(self.there.put_back(item).skipped, 0)
                self.assert_as_before(before)

    def test_what_was_deleted_or_added_along_with_it(self):
        """移走之後刪掉聲部、刪掉空的那首，先建一首再移過去：列成兩項，改回哪一項都整件一起"""
        def everything(core) -> None:
            """整首移走，再刪掉它"""
            self.move(core, self.source, self.target)
            self.take_out(core, self.source)

        def voice(core) -> None:
            """移走一份，再刪掉那個聲部"""
            self.move(core, self.source, self.target, "二胡 II")
            self.take_out(core, self.source, "二胡 II")

        def new_piece(core) -> None:
            """移到剛建好的一首"""
            created = core.create_piece("新的一首")
            self.move(core, self.source, core.view.piece(created).place, "琵琶", "梆笛")
        for how in (everything, voice, new_piece):
            for number in (0, 1):
                with self.subTest(how=how.__doc__, number=number):
                    self.setUp()
                    self.begin()
                    before = self.where(self.here)
                    how(self.here)
                    self.sync()
                    items = self.moves()
                    self.assertEqual(len(items), 2, [str(item.what) for item in items])
                    self.assertEqual(self.there.put_back(items[number]).skipped, 0)
                    self.assertEqual(self.moves(), [])
                    self.assert_as_before(before)

    def test_only_one_half_is_still_as_it_came(self):
        """原本那個聲部這台又放上別的了：移過去的留著，不會從那首拿掉"""
        for voice, there in (("琵琶", "琵琶"), ("二胡 II", "二胡 II"), ("梆笛", "梆笛")):
            with self.subTest(voice):
                self.setUp()
                self.begin()
                self.move(self.here, self.source, self.target, voice)
                self.sync()
                new = self.labels[self.put(self.there, self.source, voice)]
                item, = self.moves()
                done = self.there.put_back(item)
                self.assertEqual((done.is_changed, self.stayed(done)), (False, [("將進酒", there)]))
                self.sync()
                for core in (self.here, self.there):
                    self.assertEqual((self.at(core, self.source, voice), self.at(core, self.target, there)), (new, f"春江花月夜/{voice}"))
                self.check()


class TestBothMoveTheSame(TwoMovers):
    """兩台同時把同樣幾份移到同一首"""

    def both_move(self, place, *voices: str) -> None:
        """兩台都還沒看到另一台的，各移一次"""
        for core in (self.here, self.there):
            self.move(core, self.source, place, *voices)

    def test_only_one_is_left(self):
        """同樣的內容、同樣的聲部、同一個來源：合出來只有一個，不會多出兩個琵琶；在哪一台復原都回得來，重做也是"""
        for name in ("target", "third"):
            for number in (0, 1):
                with self.subTest(place=name, number=number):
                    self.setUp()
                    self.begin()
                    where, before = getattr(self, name), self.where(self.here)
                    self.both_move(where)
                    self.sync()
                    moved = self.where(self.here)
                    for core in (self.here, self.there):
                        self.assertEqual([row.name for row in core.view.at(where).voices if row.name == "琵琶"], ["琵琶"])
                        self.assertEqual(len(movable(core.view.at(where))), 6 if name == "target" else 5)
                        self.assertEqual(movable(core.view.at(self.source)), [])
                    self.check()
                    core = (self.here, self.there)[number]
                    core.undo()
                    self.sync()
                    self.assertEqual({key: sorted(each) for key, each in self.where(self.here).items()}, {key: sorted(each) for key, each in before.items()})
                    self.check()
                    core.redo()
                    self.sync()
                    self.assertEqual(self.where(self.there), moved)
                    self.check()

    def test_a_combined_score_too(self):
        """還沒切的合併譜也只留一份"""
        md5 = self.here_combined()
        self.both_move(self.target)
        self.sync()
        for core in (self.here, self.there):
            self.assertEqual([row.md5 for row in core.view.at(self.target).combined], [md5])
            self.assertEqual(core.view.at(self.source).combined, ())
        self.check()

    def here_combined(self) -> str:
        """「春江花月夜」裡還有一份還沒切的合併譜，兩台都看到了；回傳它的內容"""
        self.begin()
        path = numbered_pdf(os.path.join(self.outside, "合奏譜.pdf"), "ALL", pages=3)
        md5 = self.here._store.keep(path).md5
        self.here._change(lambda edits: add_combined(edits, self.source.edition_id, "", md5, "合奏譜.pdf"))
        self.labels[md5], self.belongs[md5] = "春江花月夜/合奏譜", {self.source.piece_id}
        self.originals.add(md5)
        self.sync()
        return md5

    def test_what_was_typed_on_it_meanwhile_stays(self):
        """移過去之後這台又改了人數：還是只有一個，人數留著"""
        self.begin()
        self.both_move(self.target, "琵琶")
        self.here.set_headcount(self.row(self.here, self.target, "琵琶").part_id, Headcount(2, 4))
        self.sync()
        for core in (self.here, self.there):
            self.assertEqual([row.headcount for row in core.view.at(self.target).voices if row.name == "琵琶"], [Headcount(2, 4)])
        self.check()

    def test_only_one_is_left_in_the_middle_of_several_things(self):
        """這台一次做好幾件，做到一半讀到別台也移了同一份：照樣只留一個，算一步，復原一次兩首都回到原樣"""
        self.begin()
        before = self.where(self.here)
        self.move(self.there, self.source, self.third, "琵琶")
        with self.here.one_step():
            self.move(self.here, self.source, self.third, "琵琶")
            self.sync()
            row = self.row(self.here, self.third, "琵琶")
            self.here.set_headcount(row.part_id, Headcount(2))
        self.sync()
        for core in (self.here, self.there):
            self.assertEqual([voice.name for voice in core.view.at(self.third).voices], ["琵琶"])
        self.check()
        self.here.undo()
        self.sync()
        self.assertEqual(self.where(self.here), before)
        self.check()

    def test_undone_here_while_the_old_place_was_filled_there(self):
        """兩台移了同一份，另一台接著在原本那裡放了新的，這台復原：原本那裡是新的，移走的那一份還在移去的那首"""
        for wait in range(0, 44, 2):
            with self.subTest(wait=wait):
                self.setUp()
                self.begin()
                self.both_move(self.third, "琵琶")
                new = self.labels[self.put(self.there, self.source, "琵琶")]
                for _step in range(wait):
                    self.jobs.one_more()
                self.here.undo()
                self.sync()
                self.choose_all()
                for core in (self.here, self.there):
                    self.assertIn(self.originals_at(core, "春江花月夜/琵琶"), ([("雨夜花", "琵琶")], [("春江花月夜", "琵琶")]))
                    self.assertIn(new, [self.labels[md5] for md5 in self.where(core)] if not self.is_chosen else [new])
                self.check()

    def test_what_this_computer_sent_itself_is_not_the_other_one(self):
        """移過去、寫進去了卻沒收到回應，復原之後又移一次：先前那一列是自己寫的，跟著刪掉，留下的是後來的那一列"""
        self.begin()
        self.move(self.here, self.source, self.target, "琵琶")
        self.sheets.fail_write(1, CatalogErrorKind.OFFLINE, applied=True)
        while not any(row["edition_id"] == self.target.edition_id and row["instrument_name"] == "琵琶" for row in self.rows_of(SHEET_PARTS)):
            self.assertTrue(self.jobs.one_more())
        self.here.undo()
        self.move(self.here, self.source, self.target, "琵琶")
        part_id = self.row(self.here, self.target, "琵琶").part_id
        self.sync()
        for core in (self.here, self.there):
            self.assertEqual([row.part_id for row in core.view.at(self.target).voices if row.name == "琵琶"], [part_id])
        self.check()

    def test_one_that_was_put_up_there_stays(self):
        """別台不是移過去，是自己放上一樣的 PDF、另外有一個檔：兩個都留著"""
        self.begin()
        self.move(self.here, self.source, self.target, "琵琶")
        self.here.stop()
        added = self.there.add_voice(self.target.piece_id, "", "琵琶")
        path = self.there.score_path(self.row(self.there, self.source, "琵琶").md5)
        self.there.put_score(self.target.piece_id, "", added, path)
        self.jobs.advance(120)
        self.here = self.computer("這台")
        self.sync()
        for core in (self.here, self.there):
            self.assertEqual([row.name for row in core.view.at(self.target).voices].count("琵琶"), 2)
        self.check()


class TestMovedOn(TwoMovers):
    """這台移過去的，別台接著移到第三首"""

    def test_undoing_the_first_move_leaves_it_where_it_is_now(self):
        """這台復原時它已經在第三首了：不會兩首各有一份，說得出它在哪裡；別台再復原、這台再復原，一步一步回到原本那首"""
        for voice, there in (("琵琶", "琵琶"), ("二胡 II", "二胡 II"), ("梆笛", "梆笛")):
            with self.subTest(voice=voice):
                self.setUp()
                self.begin()
                self.move(self.here, self.source, self.target, voice)
                self.sync()
                self.move(self.there, self.target, self.third, there)
                self.sync()
                self.assertEqual(self.stayed(self.here.undo()), [("雨夜花", there)])
                self.sync()
                for core in (self.here, self.there):
                    self.assertEqual(self.originals_at(core, f"春江花月夜/{voice}"), [("雨夜花", there)])
                self.check()

    def test_redoing_it_after_it_went_somewhere_else_changes_nothing(self):
        """這台移過去又復原，別台接著把它移到第三首，這台重做：還是在第三首"""
        for voice in ("琵琶", "二胡 II"):
            with self.subTest(voice=voice):
                self.setUp()
                self.begin()
                self.move(self.here, self.source, self.target, voice)
                self.here.undo()
                self.sync()
                self.move(self.there, self.source, self.third, voice)
                self.sync()
                self.assertEqual(self.stayed(self.here.redo()), [("雨夜花", voice)])
                self.sync()
                for core in (self.here, self.there):
                    self.assertEqual(self.originals_at(core, f"春江花月夜/{voice}"), [("雨夜花", voice)])
                self.check()

    def test_the_same_pages_somewhere_else_do_not_count(self):
        """第三首本來就有一份一樣的，別台只是換掉移過去的那一份：復原照樣放回原本那首"""
        self.begin()
        path = self.here.score_path(self.row(self.here, self.source, "琵琶").md5)
        added = self.here.add_voice(self.third.piece_id, "", "琵琶")
        self.here.put_score(self.third.piece_id, "", added, path)
        self.belongs[self.here._state.rows[SHEET_PARTS][added]["md5"]].add(self.third.piece_id)
        self.jobs.advance(120)
        self.move(self.here, self.source, self.target, "琵琶")
        self.sync()
        self.put(self.there, self.target, "琵琶")
        self.sync()
        self.here.undo()
        self.sync()
        self.assertEqual(self.at(self.here, self.source, "琵琶"), "春江花月夜/琵琶")
        self.check()


class TestTheFileMeanwhile(TwoMovers):
    """檔跟著譜移走的時候，別台剛往那個檔裡放了別的；兩台同時動到那首的同一個聲部"""

    def work(self, count: int) -> None:
        """背後往下做幾件"""
        for _step in range(count):
            self.jobs.one_more()

    def in_drive(self, core, place, voice: str) -> str:
        """一個聲部登記的檔裡真的是哪一份"""
        return self.labels[self.google.drive.file(core._state.rows[SHEET_PARTS][self.row(core, place, voice).part_id]["drive_file_id"]).md5]

    def test_put_right_even_while_someone_has_to_choose(self):
        """這台把二胡 II 移到那首缺的地方，檔跟著走；別台還沒看到，在原本那首對調（內容放進那個檔），也在那首的二胡 II 放了新的：等人選的
        時候，移過去的就要是原本那一份"""
        for moved, swapped in ((2, 4), (4, 2), (6, 2), (8, 4)):
            with self.subTest(moved=moved, swapped=swapped):
                self.setUp()
                self.begin()
                self.move(self.here, self.source, self.target, "二胡 II")
                self.work(moved)
                self.there.swap_scores(*(self.row(self.there, self.source, voice).part_id for voice in ("琵琶", "二胡 II")))
                self.work(swapped)
                self.put(self.there, self.target, "二胡 II")
                self.sync()
                self.assertTrue(self.there.elsewhere.to_choose)
                self.assertEqual(self.at(self.here, self.target, "二胡 II"), "春江花月夜/二胡 II")
                self.assertEqual(self.in_drive(self.here, self.target, "二胡 II"), "春江花月夜/二胡 II")
                self.choose_all()
                self.check()

    def test_it_stays_where_it_was_until_the_other_piece_is_kept(self):
        """移去的那首別台剛刪掉、還在等人選留不留：原本那一列在試算表上還是它，別台不會以為那個檔空著；別台之後在原本那裡放了新的，移過去的
        也還是原本那一份"""
        self.begin()
        self.here.stop()
        self.take_out(self.there, self.target)
        self.jobs.advance(120)
        self.here = self.computer("這台")
        self.move(self.here, self.source, self.target, "琵琶")
        self.sync()
        self.assertTrue(self.here.elsewhere.to_choose)
        self.assertEqual(self.at(self.there, self.source, "琵琶"), "春江花月夜/琵琶")
        self.put(self.there, self.source, "琵琶")
        self.sync()
        self.assertEqual(self.at(self.here, self.target, "琵琶"), "春江花月夜/琵琶")
        self.choose_all()
        self.check()

    def test_what_the_other_one_put_back_is_not_covered_again(self):
        """那首的二胡 I：別台換上移過去的、內容到了 Drive 才復原；這台剛好把它移走又移回來，以為自己還要傳：最後是別台復原的那一份，不會被這台
        蓋掉"""
        for moved, filled in ((0, 0), (0, 1), (1, 0), (1, 1), (2, 0), (0, 4)):
            with self.subTest(moved=moved, filled=filled):
                self.setUp()
                self.begin()
                self.move(self.there, self.source, self.target, "二胡 I")
                self.work(moved)
                self.move(self.here, self.target, self.source, "二胡 I")
                self.move(self.here, self.source, self.target, "二胡 I")
                while self.in_drive(self.there, self.target, "二胡 I") != "春江花月夜/二胡 I":
                    self.assertTrue(self.jobs.one_more())
                self.work(filled)
                self.there.undo()
                self.sync()
                self.choose_all()
                self.check()

    def test_put_back_from_elsewhere_the_names_follow(self):
        """移過去多了一個聲部，後面的檔名跟著往後；別台「改回去」之後檔名也要改回來，登記的與 Drive 上叫的一樣"""
        self.begin()
        self.move(self.here, self.source, self.target, "琵琶", "二胡 I")
        self.sync()
        part_id = self.row(self.there, self.target, "二胡 I").part_id
        file_id = self.there._state.rows[SHEET_PARTS][part_id]["drive_file_id"]
        self.assertEqual(self.google.drive.file(file_id).name, "03-將進酒-二胡 I.pdf")
        item, = self.there.elsewhere.on_computer
        self.there.put_back(item)
        self.reopen()  # 這次打開之後取過哪些名稱不記得了
        self.assertEqual(self.google.drive.file(file_id).name, "02-將進酒-二胡 I.pdf")
        self.check()


del TwoMovers  # 只有子類別是測試


if __name__ == "__main__":
    unittest.main()
