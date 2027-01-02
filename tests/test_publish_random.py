# -*- coding: utf-8 -*-
"""
亂做一通時發譜：改譜庫與演出、發一半、斷線、沒收到回應、磁碟滿了、關掉、當掉、登入過期、不是幹部了，別人同時在華夏網頁上改

    - 一台電腦：每一步之後，華夏上泠靈的每一首都認得出是哪一場的哪一首（才收得回來），記著的「上次發的」就是華夏上的那幾份譜，
      別人放的譜、排的人、分部、另外放進資料夾的曲目一樣都沒動
    - 兩台電腦：接同一個 Google 上的譜庫，各自改、各自發，也剛好在對方的請求之前或之後發
      每一步之後，華夏上的每一首至少一台認得出是哪一列；兩台都同步之後，兩台都認得出
    - 別人在網頁上改的人數，沒有在發譜頁上選過照泠靈的就不會變；改的曲名一直留著
    - 最後都接得下去：全部再發一次，每場每首的譜、人數、先後與公演行程跟譜庫一樣，沒有第二個曲目或資料夾，發譜紀錄對得起來

每一輪的先後由編號決定，失敗的那一輪以同一個編號重來。平常只跑 ROUNDS 輪；改了發譜的規則之後在本機多跑一些：

    python tests/test_publish_random.py 0 1000

加一種做法：在 Alone 加一個 act_ 開頭的方法，列進 ACTIONS。
"""
import hashlib
import os
import random
import sys
import unittest
import uuid
from collections import Counter
from typing import Callable, Dict, List, Mapping, Sequence, Set, Tuple
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core.catalog_voices import larger
from core.concerts import Pick
from core.models import Headcount
from core.on_huaxia import OnHuaXia
from core.publish_contents import About, mark_of
from core.publish_log import PublishAction, PublishRecord
from core.publish_state import CountChoice
from services.file_service import FileService
from services.huaxia_account import HuaXiaAccount
from services.huaxia_auth_service import HuaXiaLoginFailed
from services.huaxia_client import is_lingling_path
from services.publish_desk import PublishDesk, Unnamed
from services.preferences_service import PreferencesService
from services.publish_plan import huaxia_folder_id, huaxia_piece_id
from services.publish_sheet import SheetRow
from tests.catalog_core_case import GoogleCoreTestCase
from tests.fake_huaxia import FakeHuaXia
from tests.fake_officer import FakeOfficer
from tests.manual_jobs import ManualJobs
from tests.memory_keyring import MemoryKeyring
from tests.random_cuts import RandomCuts
from tests.random_rounds import Stuck, run_rounds, time_limit
from tests.synthetic_pdfs import numbered_pdf
from tests.test_catalog_undo_random import _NEEDS_NO_VOICE, ACTIONS as EDITS, Turn
from tests.test_publish_desk import FailingFiles, PublishDeskCase

# 跑幾輪（第 0 輪起），一輪幾步
ROUNDS, STEPS = 20, 50
# 常做的改動：跟發譜有關的；其他的偶爾做
_OFTEN = (
    "set_stage_headcount", "set_stage_headcount", "set_stage_headcount", "set_headcount", "put_score", "put_score", "drop_score",
    "swap_scores", "rename_voice", "add_voice", "remove_voice", "set_concert", "move_in_program", "add_to_program", "remove_from_program",
    "rotating", "set_voice_language", "set_instrument", "remove_movement", "remove_edition", "set_info", "set_info", "move_scores",
)
# 做什麼、多常做
ACTIONS = {
    "edit": 10, "travel": 3, "send": 5, "work": 14, "finish": 2, "look": 2, "go_on": 3, "give_up": 0.3, "cut": 3, "crash": 1.5, "fill_disk": 1,
    "refuse": 0.7, "sign_out": 0.4, "demote": 0.4, "come_back": 2, "others": 6,
}


class Others:
    """別人在華夏網頁上做的，與它們該是什麼樣子"""

    def __init__(self, huaxia: FakeHuaXia, chance: random.Random):
        """
        Args:
            huaxia: 假華夏
            chance: 亂數
        """
        self._huaxia, self._chance, self._made = huaxia, chance, 0
        self.kept: Dict[str, List[dict]] = {}  # 資料表 → 他們放的每一列
        self.removed: Set[str] = set()         # 他們刪掉的曲目，還沒重新發
        self.titled: Dict[str, str] = {}       # 他們改過曲名的曲目 → 改成什麼
        self.firm: Dict[str, str] = {}         # 他們改過人數、泠靈的人還沒說要照泠靈的：聲部 → 幾個人
        self.unclear: Set[str] = set()         # 他們改了名稱、那時沒有泠靈的譜的聲部：還不知道成不成時改的就認不出來

    def _note(self, table: str, **values: str) -> None:
        """記下剛放的那一列"""
        row = next(row for row in self._huaxia.tables[table] if all(row[key] == value for key, value in values.items()))
        self.kept.setdefault(table, []).append(dict(row))

    def act(self) -> None:
        """隨便做一件；華夏上還沒有曲目時不做"""
        self._made += 1
        pieces = [row["id"] for row in self._huaxia.tables["pieces"] if row["title"] != "幹部另外放的"]
        if not pieces:
            return
        piece_id = self._chance.choice(pieces)
        parts = [row for row in self._huaxia.tables["piece_parts"] if row["piece_id"] == piece_id]
        parents = {row["parent_id"] for row in parts}
        single = [row for row in parts if row["id"] not in parents]
        tops = [row for row in parts if row["parent_id"] is None]
        assigned = {row["part_id"] for row in self._huaxia.tables["part_assignments"]}
        roll = self._chance.random()
        if roll < 0.15 and single:
            self._note("part_assignments", id=self._huaxia.assign(self._chance.choice(single)["id"], user_id=f"u{self._made}"))
        elif roll < 0.35 and tops:
            part_id = self._chance.choice([None, *(row["id"] for row in tops)])
            path = f"{piece_id}/{part_id}/{self._made}_弓法.pdf"
            self._huaxia.put_object(path)
            self._note("scores", id=self._huaxia.add_score(piece_id, part_id, path, "弓法"))
        elif roll < 0.43:
            self._note("piece_parts", id=self._huaxia.add_part(piece_id, f"三弦 {self._made}", sort=self._made))
        elif roll < 0.52 and [row for row in tops if row["id"] not in assigned]:
            parent = self._chance.choice([row["id"] for row in tops if row["id"] not in assigned])
            self._note("piece_parts", id=self._huaxia.add_part(piece_id, f"分部 {self._made}", parent_id=parent))
        elif roll < 0.58 and self._huaxia.tables["piece_folders"]:
            folder_id = self._chance.choice(self._huaxia.tables["piece_folders"])["id"]
            other = self._huaxia.add_piece("幹部另外放的")
            self._huaxia.put_in_folder(folder_id, other, sort=self._chance.randint(0, 9))
            self._note("piece_folder_items", folder_id=folder_id, piece_id=other)
        elif roll < 0.86 and tops:
            # 二十人以上的只有他們會填，看得出是誰寫的
            part, least, most = self._chance.choice(tops), *self._chance.choice(((0, 12), (20, 40), (20, 40)))
            count = self._chance.randint(least, most)
            self._change(part, needed=str(count), needed_min=count)
            self.firm.pop(part["id"], None)
            if count >= 20:
                self.firm[part["id"]] = str(count)
        elif roll < 0.91 and tops:
            part = self._chance.choice(tops)
            self._change(part, name=f"改名 {self._made}")
            if not any(row["part_id"] == part["id"] and is_lingling_path(row["file_path"]) for row in self._huaxia.tables["scores"]):
                self.unclear.add(part["id"])
        elif roll < 0.96:
            self.titled[piece_id] = f"網頁上改的 {self._made}"
            next(row for row in self._huaxia.tables["pieces"] if row["id"] == piece_id).update(title=self.titled[piece_id])
        elif roll > 0.97:
            self._huaxia.remove_piece(piece_id)
            self.removed.add(piece_id)
            self.titled.pop(piece_id, None)
            gone = {row["id"] for row in parts}
            for table, rows in self.kept.items():
                self.kept[table] = [row for row in rows if row.get("piece_id") != piece_id and row.get("part_id") not in gone]

    def _change(self, part: dict, **values) -> None:
        """改一個聲部的幾欄；是他們自己放的也跟著記"""
        part.update(values)
        for row in self.kept.get("piece_parts", ()):
            if row["id"] == part["id"]:
                row.update(values)

    def answer(self, core, rows: Sequence[SheetRow], choices: Mapping[str, Mapping[str, CountChoice]]) -> None:
        """泠靈的人在發譜頁上選了哪一邊：照泠靈的那幾個可以蓋掉了"""
        for row, question in ((row, question) for row in rows for question in row.questions):
            known = core.huaxia_parts(row.performance_id)
            there = {known[part_id] for part_id in question.part_ids if part_id in known} or {
                part["id"] for part in self._huaxia.tables["piece_parts"] if part["piece_id"] == huaxia_piece_id(row.performance_id)
            }
            for part_id in there if choices[row.performance_id][question.part_ids[0]].uses_ours else ():
                if self.firm.get(part_id) == question.theirs:
                    del self.firm[part_id]

    def overruled(self) -> List[tuple]:
        """沒有問過人就被蓋掉的人數，與被蓋掉的曲名：（聲部或曲目，他們填的，現在的）"""
        counts = {row["id"]: row["needed"] for row in self._huaxia.tables["piece_parts"]}
        titles = {row["id"]: row["title"] for row in self._huaxia.tables["pieces"]}
        return [
            (row_id, theirs, now[row_id]) for told, now in ((self.firm, counts), (self.titled, titles))
            for row_id, theirs in told.items() if now.get(row_id, theirs) != theirs
        ]

    def lost(self) -> List[tuple]:
        """他們放的有哪些不見了、被改了；先後與聲部組跟著別的聲部走的不算"""
        moves = ("sort", "section")
        there = {
            table: [{key: value for key, value in row.items() if key not in moves} for row in self._huaxia.tables[table]] for table in self.kept
        }
        return [
            (table, row) for table, rows in self.kept.items() for row in rows
            if {key: value for key, value in row.items() if key not in moves} not in there[table]
        ]


def answers(rows: Sequence[SheetRow], uses_ours: Callable[[], bool]) -> Dict[str, Dict[str, CountChoice]]:
    """發譜頁上問的每一題都選一邊：演出紀錄的編號 → 選了什麼"""
    chosen: Dict[str, Dict[str, CountChoice]] = {}
    for row, question in ((row, question) for row in rows for question in row.questions):
        chosen.setdefault(row.performance_id, {}).update(question.chosen(uses_ours()))
    return chosen


def lost_on(rows: Sequence[SheetRow]) -> Dict[str, Tuple[str, ...]]:
    """發譜頁上寫著華夏上不見了的，人都看過"""
    return {row.performance_id: row.lost for row in rows if row.lost}


class Checks:
    """華夏上的跟泠靈記著的、譜庫裡的對不對得起來；一台與兩台共用。huaxia、others 由用的人準備"""

    huaxia: FakeHuaXia
    others: Others

    def scores_there(self, piece_id: str) -> List[dict]:
        """華夏上這一首泠靈發的譜"""
        return [row for row in self.huaxia.tables["scores"] if row["piece_id"] == piece_id and is_lingling_path(row["file_path"])]

    def md5_of(self, score: Mapping[str, str]) -> str:
        """登記的一份譜，Storage 上的內容"""
        return hashlib.md5(self.huaxia.objects[score["file_path"]]).hexdigest()

    def pieces_there(self) -> Set[str]:
        """華夏上泠靈建的曲目"""
        return {row["id"] for row in self.huaxia.tables["pieces"] if row["title"] != "幹部另外放的"}

    def check_as_published(self, core, rows: Mapping[str, str]) -> None:
        """記著的「上次發的」就是華夏上的那幾份譜；開始了還不知道成不成的、曲目被別人刪掉的、有聲部認不出來的說不準"""
        for row_id in rows:
            piece_id, last = core.huaxia_piece(row_id), core.view.concerts.last_published(row_id)
            if not piece_id or row_id in core.publishing.started or piece_id in self.others.removed or last is None:
                continue
            there = {row["id"] for row in self.huaxia.tables["piece_parts"] if row["piece_id"] == piece_id}
            if there & self.others.unclear - set(core.huaxia_parts(row_id).values()):
                continue
            self.assertEqual(
                Counter(mark_of(self.md5_of(score)) for score in self.scores_there(piece_id)),
                Counter(filter(None, (*(each.mark for each in last.voices.values()), *last.scores.values()))), row_id,
            )

    def check_sent(self, core, concert_id: str, event_id: str) -> None:
        """一場剛全部發過：每一首的譜與人數、資料夾、公演行程都跟譜庫一樣"""
        concert, concerts = core.view.concerts.concert(concert_id), core.view.concerts
        out = [row_id for row_id in concert.ids if core.huaxia_piece(row_id)]
        for row_id in out:
            self.assertEqual(core.huaxia_piece(row_id), huaxia_piece_id(row_id))
        if not out:
            return
        folder, = [row for row in self.huaxia.tables["piece_folders"] if row["id"] == huaxia_folder_id(concert_id)]
        self.assertEqual(folder["name"], concert.entry.name)
        items = {row["piece_id"]: row["sort"] for row in self.huaxia.tables["piece_folder_items"] if row["folder_id"] == folder["id"]}
        places = [items[huaxia_piece_id(row_id)] for row_id in out]
        self.assertEqual(places, sorted(set(places)), "資料夾裡的先後")
        for row_id in out:
            contents = concerts.to_publish(row_id)
            self.check_piece(core, contents, huaxia_piece_id(row_id))
            attached = {row["event_id"] for row in self.huaxia.tables["event_pieces"] if row["piece_id"] == huaxia_piece_id(row_id)}
            self.assertTrue(not event_id or event_id in attached, "公演行程")

    def check_piece(self, core, contents, piece_id: str) -> None:
        """一首的譜與人數"""
        parts = {row["id"]: row for row in self.huaxia.tables["piece_parts"] if row["piece_id"] == piece_id}
        known, counts = core.huaxia_parts(contents.performance_id), {}
        last = core.view.concerts.last_published(contents.performance_id)
        kept = {known[part_id]: each.kept for part_id, each in last.voices.items() if each.kept}  # 人選了留華夏上的，沒有再變就不再問
        for voice in contents.voices:
            self.assertIn(known.get(voice.part_id), parts, voice)
            counts[known[voice.part_id]] = larger(counts.get(known[voice.part_id], Headcount()), voice.headcount)
        self.assertEqual(
            Counter((score["part_id"], self.md5_of(score)) for score in self.scores_there(piece_id)),
            Counter((known[voice.part_id], voice.md5) for voice in contents.voices if voice.md5)
            + Counter((None, score.md5) for score in contents.scores if score.md5), contents.title,
        )
        for part_id, count in counts.items():
            if part_id in kept:
                self.assertEqual(parts[part_id]["needed"], kept[part_id])
            elif count.filled:
                self.assertEqual((parts[part_id]["needed"], parts[part_id]["needed_min"]), (count.text(), count.minimum), contents.title)
        left = {known[part_id]: count for part_id, count in last.unused.items() if part_id in known}
        for part_id in {each for each in known.values() if each in parts} - counts.keys():
            self.assertEqual(parts[part_id]["needed"], left.get(part_id, "0"), "這場不用的")

    def check_every_part_is_known(self, core, piece_ids: Mapping[str, str]) -> None:
        """華夏上泠靈建的每個聲部都記著是哪一個分譜的：沒有多生一個，也沒有留下認不出來的。兩台電腦同時新建時會多出同名的，不看

        Args:
            core: 哪一台
            piece_ids: 演出紀錄的編號 → 曲目
        """
        others = {row["id"] for row in self.others.kept.get("piece_parts", ())} | self.others.unclear
        for row_id, piece_id in piece_ids.items():
            there = {row["id"]: row["name"] for row in self.huaxia.tables["piece_parts"] if row["piece_id"] == piece_id}
            known = core.huaxia_parts(row_id).values()
            self.assertEqual({part_id: name for part_id, name in there.items() if part_id not in known and part_id not in others}, {})

    def check_about(self, core, rows: Sequence[SheetRow], only_others: bool) -> None:
        """剛發過的每一首，曲名、作曲家與時長跟譜庫一樣；不一樣的發譜頁都說是別人改的

        Args:
            core: 哪一台
            rows: 發過之後的發譜頁
            only_others: 說是別人改的，一定是 others 改過的；兩台電腦的另一台還沒同步時也會像別人改的
        """
        there = {row["id"]: row for row in self.huaxia.tables["pieces"]}
        for row in (row for row in rows if row.problem is None):
            piece, about = there[huaxia_piece_id(row.performance_id)], core.view.concerts.to_publish(row.performance_id).about
            unlike = about.unlike(About(piece["title"], piece["composer"], piece["duration_min"]))
            self.assertEqual(unlike, row.about_there, about.title)
            self.assertTrue(not unlike or not only_others or unlike == ("title",) and piece["id"] in self.others.titled)

    def check_nothing_twice(self, rows: Set[str], concerts: Set[str]) -> None:
        """每場每首只有一個曲目，每場只有一個資料夾"""
        self.assertLessEqual(self.pieces_there(), {huaxia_piece_id(row_id) for row_id in rows})
        folders = [row["id"] for row in self.huaxia.tables["piece_folders"]]
        self.assertEqual(len(folders), len(set(folders)))
        self.assertLessEqual(set(folders), {huaxia_folder_id(concert_id) for concert_id in concerts})

    def check_log(self, rows: List[Mapping[str, str]], removed_pieces: bool) -> None:
        """發譜紀錄加起來就是華夏上泠靈的譜：撤回、收回照它做。別人刪過曲目的對不起來"""
        records = [record for record in map(PublishRecord.from_cells, rows) if record and record.action is PublishAction.RESULT]
        added = Counter(score["id"] for each in records for score in each.scores_added)
        self.assertEqual(max(added.values(), default=1), 1, "登記過的只記一次")
        taken = {score["id"] for each in records for score in each.scores_removed}
        there = {score["id"] for piece_id in self.pieces_there() for score in self.scores_there(piece_id)}
        self.assertLessEqual(there, set(added) - taken)
        if not removed_pieces:
            self.assertEqual(there, set(added) - taken)


class Alone(Checks, PublishDeskCase):
    """一台電腦"""

    __test__ = False  # 由 play 一輪一輪做，不是一個測試

    def runTest(self):
        """unittest 要有這個才建得起來；真的做的是 go"""

    def setUp(self):
        self.files = FailingFiles()
        super().setUp()

    def open(self, files=None):
        """打開譜庫；磁碟滿不滿由 self.files 決定"""
        return super().open(files or self.files)

    def go(self, seed: int):
        """亂做一輪，最後接著發到好、全部再發一次

        Args:
            seed: 這一輪的編號
        """
        self.chance, self.made = random.Random(seed), 0
        self.others, self.rows_seen, self.concerts_seen, self.is_ever_removed = Others(self.huaxia, self.chance), set(), set(), False
        self.combined = [numbered_pdf(os.path.join(self.outside, "合併譜5.pdf"), "ALL5", pages=5)]
        self.cuts = RandomCuts(self.chance)
        self.events = [self.officer.add_concert("臺北公演", "2027-07-17"), self.officer.add_concert("高雄公演", "2027-07-24")]
        self.add_concert("臺北場")
        self.add_concert("高雄場", "2027-07-24")
        if self.chance.random() < 0.3:
            self.huaxia.expires_in = 0  # 每個請求都續期：在別處登出、續期沒收到回應，馬上看得出來
        self.check()
        names, weights = list(ACTIONS), list(ACTIONS.values())
        for _step in range(STEPS):
            self.did = self.chance.choices(names, weights)[0]
            getattr(self, f"act_{self.did}")()
            self.check()
        self.come_to_rest()
        for concert_id in [entry.id for entry in self.core.view.concerts.entries]:
            self.send_all(concert_id)
        self.check()
        self.check_log(list(self.core.publishing.log), self.is_ever_removed)

    # --- 每一步之後 ---

    def check(self) -> None:
        """隨時都要對的"""
        concerts = [self.core.view.concerts.concert(entry.id) for entry in self.core.view.concerts.entries]
        rows = {row_id: concert.entry.id for concert in concerts for row_id in concert.ids}
        self.rows_seen |= rows.keys()
        self.concerts_seen |= {concert.entry.id for concert in concerts}
        self.check_nothing_twice(self.rows_seen, self.concerts_seen)
        out = {self.core.huaxia_piece(row_id) for row_id in rows}
        self.assertLessEqual(self.pieces_there(), out, f"{self.did if self.made else ''} 之後，華夏上有一首認不出是哪一場的哪一首")
        self.others.removed -= {row["id"] for row in self.huaxia.tables["pieces"]}
        self.check_as_published(self.core, rows)
        self.assertEqual((self.others.lost(), self.others.overruled()), ([], []))

    # --- 做什麼 ---

    def act_edit(self) -> None:
        """改譜庫或演出；譜還在華夏上的刪不掉"""
        self.made += 1
        turn = Turn(self.core, self.chance, self.made, self.outside, self.combined, self.cuts)
        often = _OFTEN if self.chance.random() < 0.8 else tuple(EDITS)
        names = [name for name in often if turn.voice or turn.piece and name in _NEEDS_NO_VOICE] or ["import_piece"]
        try:
            EDITS[self.chance.choice(names)](turn)
        except OnHuaXia:
            self.assertTrue(any(self.core.huaxia_piece(row_id) for row_id in self.rows_seen))
        except OSError:
            self.assertTrue(self.files.is_full)

    def act_travel(self) -> None:
        """復原或重做：不能把已經在華夏上的帶走（check 會看）"""
        try:
            self.core.undo() if self.chance.random() < 0.7 else self.core.redo()
        except OSError:
            self.assertTrue(self.files.is_full)

    def act_send(self) -> None:
        """按「發」：先勾好的，或隨便幾首"""
        concert = self.any_concert()
        if concert is None:
            return
        sheet = self.desk.sheet(concert.entry.id)
        free = [row for row in sheet.rows if row.problem is None]
        chosen = [row.performance_id for row in free if row.is_due or self.chance.random() < 0.2]
        choices = answers(free, lambda: self.chance.random() < 0.5)
        self.others.answer(self.core, free, choices)
        self.start(concert.entry.id, chosen, self.chance.choice(("", *self.events)), choices)

    def start(self, concert_id: str, chosen: List[str], event_id: str, choices: Mapping[str, Mapping[str, CountChoice]]) -> None:
        """開始發；沒取名、磁碟滿了的不發"""
        try:
            self.desk.start(concert_id, chosen, event_id, choices, lost_on(self.desk.sheet(concert_id).rows))
        except Unnamed:
            self.assertEqual(self.desk.name_of(concert_id), "")
        except OSError:
            self.assertTrue(self.files.is_full)

    def act_work(self) -> None:
        """背後做一兩件"""
        for _time in range(self.chance.randint(1, 2)):
            if self.jobs.queued:
                self.jobs.step()

    def act_finish(self) -> None:
        """背後的都做完"""
        self.jobs.finish()

    def act_look(self) -> None:
        """打開發譜頁"""
        concert = self.any_concert()
        if concert is not None:
            self.desk.look(concert.entry.id)

    def act_go_on(self) -> None:
        """按「接著發」"""
        if self.desk.unfinished:
            try:
                self.desk.go_on(self.chance.choice(self.desk.unfinished).concert_id)
            except Unnamed:
                pass
            except OSError:
                self.assertTrue(self.files.is_full)

    def act_give_up(self) -> None:
        """按「先不理」"""
        if self.desk.unfinished:
            self.desk.give_up(self.chance.choice(self.desk.unfinished).concert_id)

    def act_cut(self) -> None:
        """再過幾個請求就斷一下，華夏有時收到了"""
        self.huaxia.drop_requests("*", "", skip=self.chance.randint(0, 12), applied=self.chance.random() < 0.6)

    def act_crash(self) -> None:
        """關掉或當掉，再打開"""
        self.files.is_full = False
        self.reopen()

    def act_fill_disk(self) -> None:
        """磁碟滿了，或又有空間了；也在華夏剛做完的那一刻滿"""
        if self.files.is_full or self.chance.random() < 0.3:
            self.files.is_full = not self.files.is_full
        else:
            self.huaxia.after("/rest/v1/rpc/lingling_publish", lambda: setattr(self.files, "is_full", True))

    def act_refuse(self) -> None:
        """華夏不收某一首"""
        if self.rows_seen:
            piece_id = huaxia_piece_id(self.chance.choice(sorted(self.rows_seen)))
            self.huaxia.fail_switch(piece_id, *self.chance.choice(((404, "PT404"), (400, "22023"), (409, "23505"))))

    def act_sign_out(self) -> None:
        """在別處按了登出全部"""
        self.huaxia.sign_out_everywhere(self.officer.name)

    def act_demote(self) -> None:
        """不再是幹部"""
        self.huaxia.remove_roles(self.officer.name)

    def act_come_back(self) -> None:
        """壞掉的好了一樣：磁碟有空間了、又是幹部了、重新登入"""
        self.chance.choice((self.free_disk, self.promote, self.sign_in))()

    def free_disk(self) -> None:
        """磁碟有空間了"""
        self.files.is_full = False

    def promote(self) -> None:
        """又是幹部了"""
        user_id = next(row["id"] for row in self.huaxia.tables["profiles"])
        for role in ("member", "officer"):
            if not any(row["role"] == role for row in self.huaxia.tables["user_roles"]):
                self.huaxia.tables["user_roles"].append({"user_id": user_id, "role": role})

    def sign_in(self) -> None:
        """登入；不是幹部、剛好斷線的登不進去"""
        try:
            self.desk.account.sign_in()
        except HuaXiaLoginFailed:
            pass

    def act_others(self) -> None:
        """別人在華夏網頁上做了什麼"""
        before = len(self.others.removed)
        self.others.act()
        self.is_ever_removed |= len(self.others.removed) > before

    def any_concert(self):
        """隨便一場；都刪掉了時為 None"""
        entries = self.core.view.concerts.entries
        return self.core.view.concerts.concert(self.chance.choice(entries).id) if entries else None

    # --- 最後 ---

    def come_to_rest(self) -> None:
        """都好了：網路、磁碟、幹部、登入"""
        self.huaxia.stop_meddling()
        for row_id in self.rows_seen:
            self.huaxia.allow_switch(huaxia_piece_id(row_id))
        self.huaxia.expires_in = 3600
        self.free_disk()
        self.promote()
        if self.chance.random() < 0.5:
            self.reopen()
        self.jobs.finish()
        self.sign_in()

    def send_all(self, concert_id: str) -> None:
        """一場全部再發一次，人數照泠靈的：先接著發到好，再發每一首發得了的"""
        self.come_to_rest()
        if not self.desk.name_of(concert_id):
            self.core.set_concert(concert_id, name=f"補上名稱 {concert_id}")
        self.desk.look(concert_id)
        self.jobs.finish()
        self.assertIsNone(self.desk.trouble)
        self.desk.go_on(concert_id)
        self.jobs.finish()
        free = [row for row in self.desk.sheet(concert_id).rows if row.problem is None]
        event_id, choices = self.chance.choice(self.events), answers(free, lambda: True)
        self.others.answer(self.core, free, choices)
        self.desk.start(concert_id, [row.performance_id for row in free], event_id, choices, lost_on(free))
        self.jobs.finish()
        ended = self.desk.take_ended()
        self.assertEqual((ended.trouble, ended.failures, ended.is_placed), (None, (), True))
        sheet = self.desk.sheet(concert_id)
        left = {row_id for each in self.desk.unfinished if each.concert_id == concert_id for row_id in each.left}
        self.assertLessEqual(left, {row.performance_id for row in sheet.rows if row.problem is not None}, "只剩發不了的")
        self.assertEqual([row.title for row in sheet.rows if row.problem is None and not row.difference.is_same], [])
        self.assertTrue(sheet.is_placed)
        self.check_about(self.core, sheet.rows, only_others=True)
        sent = {row.performance_id for row in free}
        self.check_every_part_is_known(self.core, {row_id: huaxia_piece_id(row_id) for row_id in sent})
        self.assertFalse(sent & self.core.publishing.started.keys())
        if all(row.problem is None for row in sheet.rows):
            self.check_sent(self.core, concert_id, event_id)


class Computer:
    """兩台電腦裡的一台：接著同一個 Google 上的譜庫，自己登入過華夏"""

    def __init__(self, case: "Together", name: str):
        """
        Args:
            case: 這一輪
            name: 哪一台
        """
        self.name, self.core, self.jobs, self._is_working = name, case.started(name), ManualJobs(), False
        keyring = MemoryKeyring()
        case.officer.auth(keyring).authenticate()
        preferences = PreferencesService(os.path.join(case.temporary, name, "preferences.json"))
        self.desk = PublishDesk(self.core, HuaXiaAccount(case.officer.auth(keyring), preferences), FileService(), self.jobs, workers=1)

    def work(self, times: int) -> None:
        """背後做幾件；正在做一件時（別人剛好在它的請求前後插進來）不疊著做"""
        if self._is_working:
            return
        self._is_working = True
        try:
            for _time in range(times):
                if self.jobs.queued:
                    self.jobs.step()
        finally:
            self._is_working = False


class Together(Checks, GoogleCoreTestCase):
    """兩台電腦"""

    __test__ = False

    def runTest(self):
        """同 Alone"""

    def setUp(self):
        super().setUp()
        self.officer = FakeOfficer()
        self.addCleanup(self.officer.browser.finish)
        self.huaxia = self.officer.huaxia

    def go(self, seed: int):
        """亂做一輪，最後兩台都送完、選完，由一台全部再發一次，另一台看到的也一樣

        Args:
            seed: 這一輪的編號
        """
        self.chance, self.made, self.rows_seen, self.concerts_seen = random.Random(seed), 0, set(), set()
        self.others, self.cuts = Others(self.huaxia, self.chance), RandomCuts(self.chance)
        self.combined = [numbered_pdf(os.path.join(self.outside, "合併譜5.pdf"), "ALL5", pages=5)]
        self.events = [self.officer.add_concert("臺北公演", "2027-07-17"), self.officer.add_concert("高雄公演", "2027-07-24")]
        here = Computer(self, "這台")
        pieces = [
            self.import_into(here.core, self.folder(title, *(f"0{number}-{title}-{name}.pdf" for number, name in enumerate(voices))))
            for title, voices in (("神遊浯州醉金城", ("總譜", "梆笛", "二胡")), ("水鄉綠野", ("總譜", "琵琶")))
        ]
        for name, day in (("臺北場", "2027-07-17"), ("高雄場", "2027-07-24")):
            here.core.add_to_program(here.core.add_concert(name, day, "中山堂"), [Pick(piece_id) for piece_id in pieces])
        self.jobs.advance(60)
        self.computers = [here, Computer(self, "另一台")]
        weights = {"edit": 6, "send": 5, "work": 12, "between": 4, "sync": 3, "wait": 3, "cut": 2.5, "others": 3, "go_on": 2, "choose": 1, "look": 3}
        for _step in range(STEPS):
            getattr(self, f"act_{self.chance.choices(list(weights), list(weights.values()))[0]}")(self.chance.choice(self.computers))
            self.check()
        self.come_to_rest()
        for each in self.computers:
            self.check_findable([each])
        last = self.chance.choice(self.computers)
        for concert_id in [entry.id for entry in last.core.view.concerts.entries]:
            event_id = self.send_all(last, concert_id)
            self.agree()
            if all(row.problem is None for row in last.desk.sheet(concert_id).rows):
                for each in self.computers:
                    self.check_sent(each.core, concert_id, event_id)
        self.check()
        for each in self.computers:
            self.check_findable([each])
        self.assertEqual([each.core.publishing.log for each in self.computers], [(), ()])

    def check(self) -> None:
        """隨時都要對的：沒有第二個，至少一台認得出是哪一列，別人的沒動"""
        for each in self.computers:
            for entry in each.core.view.concerts.entries:
                self.concerts_seen.add(entry.id)
                self.rows_seen |= set(each.core.view.concerts.concert(entry.id).ids)
        self.check_nothing_twice(self.rows_seen, self.concerts_seen)
        self.check_findable(self.computers)
        self.assertEqual((self.others.lost(), self.others.overruled()), ([], []))

    def check_findable(self, computers: List[Computer]) -> None:
        """華夏上的每一首，這幾台裡有一台的曲目單認得出是哪一列：那一列刪不掉，也收得回來"""
        found = set()
        for each in computers:
            concerts = each.core.view.concerts
            found |= {each.core.huaxia_piece(row_id) for entry in concerts.entries for row_id in concerts.concert(entry.id).ids}
        self.assertLessEqual(self.pieces_there(), found, "華夏上有一首認不出是哪一場的哪一首")

    def act_look(self, computer: Computer) -> None:
        """打開發譜頁：在背後讀，順便認出上次沒收到回應的成了沒有"""
        entries = computer.core.view.concerts.entries
        if entries:
            computer.desk.look(self.chance.choice(entries).id)

    def act_edit(self, computer: Computer) -> None:
        """改譜庫或演出"""
        self.made += 1
        turn = Turn(computer.core, self.chance, self.made, self.outside, self.combined, self.cuts)
        often = [name for name in _OFTEN if name != "rotating"]  # 以前的泠靈建的那幾首，譜不是真的 PDF
        names = [name for name in often if turn.voice or turn.piece and name in _NEEDS_NO_VOICE] or ["import_piece"]
        try:
            EDITS[self.chance.choice(names)](turn)
        except OnHuaXia:
            self.assertTrue(any(computer.core.huaxia_piece(row_id) for row_id in self.rows_seen))

    def act_send(self, computer: Computer) -> None:
        """按「發」"""
        entries = [entry for entry in computer.core.view.concerts.entries if entry.name]
        if not entries:
            return
        concert_id = self.chance.choice(entries).id
        free = [row for row in computer.desk.sheet(concert_id).rows if row.problem is None]
        chosen = [row.performance_id for row in free if row.is_due or self.chance.random() < 0.3]
        choices = answers(free, lambda: self.chance.random() < 0.7)
        self.others.answer(computer.core, free, choices)
        computer.desk.start(concert_id, chosen, self.chance.choice(("", *self.events)), choices, lost_on(free))

    def act_work(self, computer: Computer) -> None:
        """背後做一兩件"""
        computer.work(self.chance.randint(1, 2))

    def act_between(self, computer: Computer) -> None:
        """剛好在別的請求之前或之後，這一台也做到"""
        plan = self.chance.choice((self.huaxia.before, self.huaxia.after))
        path = self.chance.choice(("/rest/v1/rpc/lingling_publish", "/rest/v1/piece_parts", "/storage/v1/object/scores", "/rest/v1/piece_folders"))
        times = self.chance.randint(1, 3)
        plan(path, lambda: computer.work(times))

    def act_sync(self, computer: Computer) -> None:
        """送出去、看別處改的"""
        computer.core.look()
        self.jobs.advance(self.chance.choice((1, 60)))

    def act_wait(self, _computer: Computer) -> None:
        """背後跟 Google 的做一兩件"""
        for _time in range(self.chance.randint(1, 3)):
            if self.jobs.queued:
                self.jobs.step()

    def act_cut(self, _computer: Computer) -> None:
        """再過幾個請求就斷一下；常常斷在送出切換的那一刻，才不知道成了沒有"""
        if self.chance.random() < 0.5:
            self.huaxia.drop_requests("POST", "/rest/v1/rpc/lingling_publish", applied=self.chance.random() < 0.3)
            return
        self.huaxia.drop_requests("*", "", skip=self.chance.randint(0, 12), applied=self.chance.random() < 0.6)

    def act_go_on(self, computer: Computer) -> None:
        """按「接著發」"""
        if computer.desk.unfinished:
            try:
                computer.desk.go_on(self.chance.choice(computer.desk.unfinished).concert_id)
            except Unnamed:
                pass

    def act_others(self, _computer: Computer) -> None:
        """別人在華夏網頁上做了什麼"""
        self.others.act()

    def act_choose(self, computer: Computer) -> bool:
        """兩邊改到同一處的隨便選一邊"""
        asked = [
            (each, number) for each in computer.core.elsewhere.to_choose for number, option in enumerate(each.options) if not option.fields
        ]
        if asked:
            try:
                computer.core.choose(*self.chance.choice(asked))
            except OnHuaXia:  # 刪掉的那一邊不能選，下次選另一邊
                pass
        return bool(asked)

    def come_to_rest(self) -> None:
        """都好了：沒有斷線，手上的做完、該登入的登入，兩台的譜庫也合好"""
        self.huaxia.stop_meddling()
        for each in self.computers:
            each.jobs.finish()
            each.desk.account.sign_in()
        self.agree()

    def agree(self) -> None:
        """兩台都送完、看過別處改的，要選的都選完"""
        for _round in range(30):
            for each in self.computers * 2:
                each.core.look()
                self.jobs.advance(120)
            if not any([self.act_choose(each) for each in self.computers]):
                return
        self.fail("選不完")

    def send_all(self, computer: Computer, concert_id: str) -> str:
        """一台把一場全部再發一次，回傳掛在哪個公演行程"""
        desk = computer.desk
        if not desk.name_of(concert_id):
            computer.core.set_concert(concert_id, name=f"補上名稱 {concert_id}")
        desk.give_up(concert_id)
        desk.look(concert_id)
        computer.jobs.finish()
        free = [row for row in desk.sheet(concert_id).rows if row.problem is None]
        event_id, choices = self.chance.choice(self.events), answers(free, lambda: True)
        self.others.answer(computer.core, free, choices)
        desk.start(concert_id, [row.performance_id for row in free], event_id, choices, lost_on(free))
        computer.jobs.finish()
        ended = desk.take_ended()
        self.assertEqual((ended.trouble, ended.failures, ended.is_placed), (None, (), True))
        self.check_about(computer.core, desk.sheet(concert_id).rows, only_others=False)
        return event_id


# 哪一種 → 做一輪的
WAYS = {"alone": Alone, "together": Together}


def play(seed: int, how: str) -> None:
    """做一輪；不對時丟出 AssertionError。抽的編號也由這一輪的編號決定：先後照編號排的才會每次一樣"""
    case, numbers = WAYS[how](), random.Random(seed)
    with mock.patch("uuid.uuid4", lambda: uuid.UUID(int=numbers.getrandbits(128), version=4)):
        case.setUp()
        try:
            with time_limit(f"{how} 第 {seed} 輪"):
                case.go(seed)
        finally:
            case.doCleanups()


def played(seed: int, how: str) -> str:
    """做一輪，回傳哪裡不對；都對時是空字串"""
    try:
        play(seed, how)
    except (Exception, Stuck) as error:
        return f"{how} 第 {seed} 輪 {type(error).__name__}：{str(error)[:1500]}"
    return ""


class TestAtRandom(unittest.TestCase):
    """平常跑的那幾輪"""

    def test_whatever_happens_huaxia_ends_up_as_the_library(self):
        for how in WAYS:
            for seed in range(ROUNDS):
                with self.subTest(how=how, seed=seed):
                    play(seed, how)


if __name__ == "__main__":
    run_rounds(played, tuple(WAYS))
