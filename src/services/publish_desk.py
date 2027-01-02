# -*- coding: utf-8 -*-
"""
發譜的工作檯：一場的每一首跟上次發的差在哪、能不能發，在背後一首一首發，斷線、當掉、關掉再開都接得下去（規格 #155、ADR 0010）

一首一首來：讀華夏上那一首現在的樣子 → 比出要改什麼（services/publish_plan.py）→ 記下「開始發譜」→ 發譜三段式
（services/publish_runner.py）→ 記下結果。每一步先寫進譜庫核心（services/publish_notes.py），再動下一步。全部發完才把資料夾、
先後與公演行程跟上（services/publish_there.py），寫不進去不擋發好的譜。

    - 發出去的是按下「發譜」那一刻的內容，之後改的下次再發
    - 每一首都會碰到的原因（Halt）整個停下來，剩下的記著，接著發只發剩下的；只有那一首不行的跳過，繼續發別首
    - 切換送出去、沒收到回應的說不準做了沒有：之後讀到華夏時看登記了沒有（PieceSender.settle），紀錄才對得上
    - 曲目與資料夾的編號由泠靈的編號算出來，兩台電腦同時發同一場也是同一份；差不多同時新建聲部時，同一個檔不能登記兩次，後到的
      那一台整首不生效，重讀之後再發一次

背景的事都經 services/jobs.py 的 Lane.PUBLISH，一次一件。

使用範例：
    desk = PublishDesk(core, account, files, jobs, log)
    desk.look(concert_id)                                    # 背後讀華夏
    sheet = desk.sheet(concert_id)
    desk.start(concert_id, [row.performance_id for row in sheet.rows if row.is_due], sheet.event_id)
    len(desk.run.done), len(desk.run.ids)
"""
import threading
from collections import deque
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Callable, Dict, FrozenSet, Iterable, List, Mapping, Optional, Sequence, Set, Tuple, Union

from core.constants import COMPRESS_SIZE_LIMIT
from core.disk_words import why_not_stored
from core.locale import Phrase, phrase
from core.publish_state import CountChoice, KeptCount, Unfinished
from core.voice_edits import NotThere
from services.activity_log import ActivityLog
from services.catalog_core import CatalogReadOnly
from services.file_service import FileService
from services.huaxia_account import HuaXiaAccount
from services.huaxia_client import HuaXiaError, HuaXiaEvent
from services.huaxia_trouble import Halt, Halted, Trouble, check, trouble_of
from services.jobs import Jobs, Lane
from services.publish_piece import Job, PieceSender, new_id
from services.publish_plan import huaxia_piece_id
from services.publish_runner import UPLOAD_WORKERS
from services.publish_sheet import PublishSheet, SheetMaker, event_of, folder_of, piece_of, places_of
from services.publish_there import ConcertThere, attach_event, place_concert, read_concert
from services.rotate_desk import CannotTurn

if TYPE_CHECKING:
    from services.catalog_core import CatalogCore

# 沒發成的原因：泠靈的是 Phrase，華夏說的是字串
Words = Union[str, Phrase]


@dataclass(frozen=True)
class Run:
    """正在發的

    Attributes:
        concert_id: 哪一場
        name: 演出名稱
        ids: 要發的（演出紀錄的編號），依先後；只更新資料夾時是空的
        done: 發好的
        sending: 正在發的那一首；在準備、在整理資料夾時為空字串
    """
    concert_id: str
    name: str
    ids: Tuple[str, ...] = ()
    done: FrozenSet[str] = frozenset()
    sending: str = ""


@dataclass(frozen=True)
class Ended:
    """發完了，或停下來了

    Attributes:
        concert_id: 哪一場
        name: 演出名稱
        count: 發好幾首
        trouble: 停下來的原因；發完了時為 None
        failures: 沒發成、不影響別首的：（曲名，原因）
        is_placed: 資料夾、先後與公演行程也跟上了
        kept: 按下「發」之後才看到別人在華夏上改過人數的，沒有問過人，先留著沒動
    """
    concert_id: str
    name: str
    count: int
    trouble: Optional[Trouble] = None
    failures: Tuple[Tuple[str, Words], ...] = ()
    is_placed: bool = True
    kept: Tuple[KeptCount, ...] = ()


class Unnamed(Exception):
    """演出還沒有名稱，團員會看到沒有名字的資料夾"""


class PublishDesk:
    """一個譜庫的發譜"""

    def __init__(
        self, core: "CatalogCore", account: HuaXiaAccount, files: FileService, jobs: Jobs, log: Optional[ActivityLog] = None,
        size_limit: int = COMPRESS_SIZE_LIMIT, workers: int = UPLOAD_WORKERS,
    ):
        """
        Args:
            core: 譜庫核心
            account: 華夏帳號
            files: 檔案服務
            jobs: 時鐘與背景工作
            log: 紀錄檔；沒有給時不寫
            size_limit: 單檔上限（位元組）
            workers: 同時傳幾份
        """
        self._core, self._account, self._jobs = core, account, jobs
        self._maker, self._sender = SheetMaker(core, size_limit), PieceSender(core, account, files, jobs, log, workers)
        self._lock = threading.Lock()              # 底下幾項
        self._listeners: List[Callable[[], None]] = []
        self._looking: Dict[str, bool] = {}        # 排著要讀的場次 → 人在等，發不了時要說原因
        self._there: Dict[str, ConcertThere] = {}  # 場次的編號 → 最近讀到的
        self._seen: Set[str] = set()               # 其中以幹部身分讀到的：看得到全部，才比得出差在哪
        self._trouble: Optional[Trouble] = None    # 最近一次為什麼發不了
        self._run: Optional[Run] = None
        self._ended: Optional[Ended] = None
        self._failures: Dict[str, Words] = {}      # 演出紀錄的編號 → 剛才為什麼沒發成
        self._is_stopping = False
        core.subscribe(self._keep_findable)

    # --- 現在怎麼樣 ---

    @property
    def account(self) -> HuaXiaAccount:
        """華夏帳號"""
        return self._account

    @property
    def run(self) -> Optional[Run]:
        """正在發的；沒有時為 None"""
        return self._run

    @property
    def trouble(self) -> Optional[Trouble]:
        """最近一次讀華夏時，為什麼發不了；發得了、還沒讀過時為 None"""
        return self._trouble

    def is_looking(self, concert_id: str) -> bool:
        """正在讀這一場在華夏上的樣子"""
        return concert_id in self._looking

    @property
    def unfinished(self) -> Tuple[Unfinished, ...]:
        """發到一半停下來的，一場一個；left 空的只剩資料夾與公演行程。已經刪掉的場次、拿掉的與從譜庫刪掉的曲目不算"""
        found, running = [], self._run.concert_id if self._run else ""
        for each in self._core.publishing.unfinished:
            concert = self._core.view.concerts.concert(each.concert_id)
            if concert is None or each.concert_id == running:
                continue
            left = tuple(row.id for row in concert.rows if row.id in each.left and not row.is_gone)
            if left or concert.is_on_huaxia:
                found.append(replace(each, left=left))
        return tuple(found)

    def assigned(self, performance_ids: Sequence[str]) -> Optional[int]:
        """華夏上這一首（或一項的每個樂章）排了幾個人，同一個人只算一次；還沒讀過、還沒有這首時為 None"""
        found = [there.assigned[row_id] for there in self._there.values() for row_id in performance_ids if row_id in there.assigned]
        return len(set().union(*found)) if found else None

    def failure(self, performance_id: str) -> Words:
        """剛才為什麼沒發成；沒有發過、發成了的是空字串"""
        return self._failures.get(performance_id, "")

    def name_of(self, concert_id: str) -> str:
        """一場的演出名稱；沒有取名、已經不在時為空字串"""
        concert = self._core.view.concerts.concert(concert_id)
        return concert.entry.name if concert else ""

    def subscribe(self, listener: Callable[[], None]) -> Callable[[], None]:
        """讀好了、發好一首、停下來之後呼叫 listener，在哪個執行緒不一定

        Returns:
            不再聽時呼叫的函式
        """
        self._listeners.append(listener)

        def stop() -> None:
            """不再聽"""
            if listener in self._listeners:
                self._listeners.remove(listener)
        return stop

    def take_ended(self) -> Optional[Ended]:
        """剛發完、還沒跟人說的；問過就沒有了"""
        with self._lock:
            ended, self._ended = self._ended, None
            return ended

    def sheet(self, concert_id: str) -> Optional[PublishSheet]:
        """一場的發譜頁；這一場已經不在時為 None"""
        return self._maker.sheet(concert_id, self._there.get(concert_id) if concert_id in self._seen else None)

    def is_attached(self, concert_id: str, event_id: str) -> bool:
        """這一場在華夏上的每一首都掛著這個公演行程了；沒選行程、還沒讀過時也算"""
        there = self._there.get(concert_id)
        return not event_id or there is None or all(event_id in piece.events for piece in there.pieces.values() if piece.exists)

    def attached_besides(self, concert_id: str, event_id: str) -> List[HuaXiaEvent]:
        """這一場另外還掛著的公演行程：泠靈不從行程拿掉曲目，換了行程時人要自己到華夏拿掉"""
        there = self._there.get(concert_id)
        attached = {each for piece in there.pieces.values() for each in piece.events} if there else set()
        return [event for event in there.events if event.id in attached and event.id != event_id] if there else []

    # --- 讀華夏 ---

    def look(self, concert_id: str, is_asked: bool = True) -> None:
        """在背後讀這一場在華夏上的樣子；已經排著的不再排

        Args:
            concert_id: 哪一場
            is_asked: 人要發譜了，發不了時要說原因；只是想知道排了幾個人時是 False，讀不到就算了
        """
        with self._lock:
            is_queued = concert_id in self._looking
            self._looking[concert_id] = is_asked or self._looking.get(concert_id, False)
        if not is_queued:
            self._jobs.run(Lane.PUBLISH, lambda: self._look(concert_id))
        self._tell()

    def look_if_new(self, concert_id: str) -> None:
        """登入著、還沒讀過這一場，而且有發過的，才讀：為了知道排了幾個人"""
        concert = self._core.view.concerts.concert(concert_id)
        if self._account.is_known and concert is not None and concert.is_on_huaxia and concert_id not in self._there:
            self.look(concert_id, is_asked=False)

    def _look(self, concert_id: str) -> None:
        """讀一場"""
        trouble, is_asked = None, self._looking[concert_id]
        try:
            if is_asked:
                check(self._account)
            self._read(concert_id, is_officer=is_asked, with_files=is_asked)
            if self._there[concert_id].is_archived:
                trouble = Trouble(Halt.ARCHIVED)
        except Halted as error:
            trouble = error.trouble
        except HuaXiaError as error:
            trouble = trouble_of(self._account, error)
        except OSError as error:
            trouble = Trouble(Halt.NOT_STORED, detail=why_not_stored(error))
        finally:
            with self._lock:
                is_asked_since = self._looking.pop(concert_id) and not is_asked
                if is_asked:
                    self._keep(trouble)
        if is_asked_since:  # 讀到一半人才要發譜：身分還沒查
            self.look(concert_id)
        self._tell()

    def _keep(self, trouble: Optional[Trouble]) -> None:
        """記下為什麼發不了；拿著 _lock 時呼叫。不是幹部的會被登出，再看只看得到沒登入，所以留著不是幹部的那一個"""
        was, now = self._trouble, trouble
        if not (was is not None and now is not None and (was.halt, now.halt) == (Halt.NOT_OFFICER, Halt.SIGNED_OUT)):
            self._trouble = trouble

    def _read(self, concert_id: str, is_officer: bool = True, with_files: bool = False) -> None:
        """讀這一場在華夏上的樣子，順便認出上次沒收到回應的那幾首成了沒有，記下其實在華夏上的

        Args:
            concert_id: 哪一場
            is_officer: 剛確認過是幹部；不是時華夏上有的也可能看不到，不認成了沒有，也不拿來比發譜頁
            with_files: 同 read_concert

        Raises:
            Halted: 正要認的時候不是幹部了
            HuaXiaError: 讀不到
            OSError: 寫不進這台電腦
        """
        concert = self._core.view.concerts.concert(concert_id)
        rows = concert.ids if concert else ()
        in_doubt = {
            row_id: started.row["piece_id"] for row_id, started in self._core.publishing.started.items()
            if started.row["concert_id"] == concert_id
        }
        pieces = {**{row_id: piece_of(self._core, row_id) for row_id in rows}, **in_doubt}
        there = read_concert(
            self._account.auth, pieces, folder_of(self._core, concert_id), list(filter(None, (event_of(self._core, concert_id),))),
            self._jobs.now(), with_files,
        )
        for row_id in in_doubt if is_officer else ():
            self._sender.settle(row_id, there.pieces[row_id])
        self._core.note_found({
            row_id: pieces[row_id] for row_id in rows if there.pieces[row_id].exists and not self._core.huaxia_piece(row_id)
        })
        with self._lock:
            self._there[concert_id] = there
            (self._seen.add if is_officer else self._seen.discard)(concert_id)

    def _keep_findable(self) -> None:
        """譜庫變了：記著發過、或還不知道成不成，卻沒有曲目編號的補回來。編號算得出來，寫不進這台電腦時下次再補"""
        lost = self._core.unfindable
        if lost:
            try:
                self._core.note_found({row_id: huaxia_piece_id(row_id) for row_id in lost})
            except (CatalogReadOnly, OSError):
                pass

    # --- 發 ---

    def start(
        self, concert_id: str, performance_ids: Sequence[str], event_id: str = "",
        choices: Mapping[str, Mapping[str, CountChoice]] = {}, lost: Mapping[str, Tuple[str, ...]] = {},
    ) -> None:
        """在背後開始發；正在發別的時不做

        發的是現在這一刻的內容，發譜頁上擋下的不發。要發的先記在這台電腦，關掉再開也接得下去；上次沒發完、這次沒有要發的照樣記著。

        Args:
            concert_id: 哪一場
            performance_ids: 發哪幾首（演出紀錄的編號）；空的是只把資料夾與公演行程跟上
            event_id: 掛在哪個公演行程；不掛時為空字串
            choices: 人數跟華夏上的不同時人選的：演出紀錄的編號 → 選了什麼（CountQuestion.chosen）；沒有在裡面的不動，發完了說是哪幾個
            lost: 人在發譜頁上看過、華夏上不見了的（SheetRow.lost）：演出紀錄的編號 → 哪幾份；沒有在裡面的不補

        Raises:
            Unnamed: 演出還沒有名稱
            CatalogReadOnly: 這次不能改譜庫
            OSError: 寫不進這台電腦，什麼都沒做
        """
        if self._run is not None:
            return
        self.settle_turns()
        concerts = self._core.view.concerts
        concert = concerts.concert(concert_id)
        if concert is None:
            return
        if not concert.entry.name:
            raise Unnamed(concert_id)
        contents = {row_id: concerts.to_publish(row_id) for row_id in concert.ids if row_id in performance_ids}
        contents = {row_id: each for row_id, each in contents.items() if each is not None}
        blocked = {
            row.performance_id: phrase(f"distribute.problem.{row.problem.value}", names="、".join(filter(None, row.names)))
            for row in self._maker.sheet(concert_id, None).rows if row.problem is not None and row.performance_id in contents
        }
        chosen = tuple(row_id for row_id in contents if row_id not in blocked)
        before = next((each for each in self.unfinished if each.concert_id == concert_id), None)
        chosen_before = before.choices if before else {}
        job = Job(
            concert_id, concert.entry.name, new_id(), contents, deque(chosen), blocked,
            tuple(row_id for row_id in before.left if row_id not in contents) if before else (), before.why if before else "",
            event_id, {row_id: {**chosen_before.get(row_id, {}), **choices.get(row_id, {})} for row_id in {**chosen_before, **choices}},
            {**{row_id: each for row_id, each in (before.lost if before else {}).items() if row_id not in contents}, **lost},
        )
        self._note_left(job, contents, "")
        with self._lock:
            self._is_stopping, self._ended = False, None
            self._run = Run(concert_id, concert.entry.name, chosen)
            self._failures = {row_id: why for row_id, why in self._failures.items() if row_id not in chosen}
        self._jobs.run(Lane.PUBLISH, lambda: self._guarded(job, self._begin))
        self._tell()

    def settle_turns(self) -> None:
        """轉到一半的譜先存好，要發的才是人看到的樣子；轉不了的已經丟掉，看譜的那一邊會說，發的是原本那一份

        Raises:
            OSError: 寫不進這台電腦
        """
        try:
            self._core.rotating.save()
        except CannotTurn:
            pass

    def go_on(self, concert_id: str) -> None:
        """接著發剩下的，都發好了就只把資料夾與公演行程跟上；行程與人數照上次選的。例外同 start"""
        unfinished = next((each for each in self.unfinished if each.concert_id == concert_id), None)
        if unfinished is not None:
            self.start(concert_id, unfinished.left, unfinished.event_id, unfinished.choices, unfinished.lost)

    def give_up(self, concert_id: str) -> None:
        """剩下的不接著發了，不再提示；發好的還在。寫不進這台電腦也沒關係，下次再提示一次"""
        try:
            self._core.note_unfinished(concert_id, None)
        except OSError:
            pass

    def stop(self) -> None:
        """發完手上這一首就停下來；剩下的記著"""
        self._is_stopping = True

    def _guarded(self, job: Job, work: Callable[[Job], None]) -> None:
        """做一步；停下來的記下原因與還剩哪幾首"""
        try:
            work(job)
        except Halted as error:
            self._halt(job, error.trouble)
        except HuaXiaError as error:
            self._halt(job, trouble_of(self._account, error))
        except OSError as error:
            self._halt(job, Trouble(Halt.NOT_STORED, detail=why_not_stored(error)))
        except Exception as error:
            self._halt(job, Trouble(Halt.ERROR, detail=str(error)))
            raise

    def _begin(self, job: Job) -> None:
        """重查身分，讀一次華夏，開始發第一首"""
        job.operator = check(self._account)
        with self._lock:
            self._trouble = None
        self._read(job.concert_id)
        self._check_shown(job)
        job.event = next((event for event in self._there[job.concert_id].events if event.id == job.event_id), None)
        self._proceed(job)

    def _check_shown(self, job: Job) -> None:
        """資料夾在華夏上封存了的，發了團員也看不到：停下來，丟 Halted"""
        there = self._there.get(job.concert_id)
        if there is not None and there.is_archived:
            raise Halted(Trouble(Halt.ARCHIVED))

    def _proceed(self, job: Job) -> None:
        """排下一首；都發完了就整理資料夾"""
        if self._is_stopping:
            raise Halted(Trouble(Halt.STOPPED))
        self._jobs.run(Lane.PUBLISH, lambda: self._guarded(job, self._send if job.queue else self._finish))

    def _send(self, job: Job) -> None:
        """發下一首"""
        performance_id = job.queue[0]
        with self._lock:
            self._run = replace(self._run, sending=performance_id)
        self._tell()
        is_gone = is_done = False
        try:
            is_done = self._sender.send(job, performance_id)
        except NotThere:  # 按下去之後從曲目單或譜庫拿掉了，當作沒有要發它
            del job.contents[performance_id]
            is_gone = True
        job.queue.popleft()
        there = self._there[job.concert_id]
        with self._lock:
            # 開始時讀到的已經不是這一首現在的樣子了，等全部發完再讀
            self._there[job.concert_id] = replace(there, pieces={
                row_id: piece for row_id, piece in there.pieces.items() if row_id != performance_id
            })
            ids = tuple(row_id for row_id in self._run.ids if not is_gone or row_id != performance_id)
            self._run = replace(self._run, ids=ids, sending="", done=self._run.done | ({performance_id} if is_done else set()))
        self._tell()
        self._proceed(job)

    def _finish(self, job: Job) -> None:
        """每一首都發過了：資料夾、先後與公演行程跟上，再讀一次"""
        with self._lock:
            self._run = replace(self._run, sending="")
        is_placed = True
        try:
            self._place_all(job)
        except HuaXiaError as error:
            trouble_of(self._account, error)
            is_placed = False
        try:
            self._read(job.concert_id)
        except HuaXiaError:
            with self._lock:
                self._there.pop(job.concert_id, None)
        self._check_shown(job)
        whys = {**job.blocked, **job.failures}
        failed = tuple(row_id for row_id in job.contents if row_id in whys)
        if is_placed and not failed and not job.rest:
            self._core.note_unfinished(job.concert_id, None)
        else:
            self._note_left(job, failed, Halt.REJECTED.value if failed else job.rest_why)
        self._end(Ended(
            job.concert_id, job.name, len(job.contents) - len(failed), None,
            tuple((job.contents[row_id].title, whys[row_id]) for row_id in failed), is_placed, self._kept(job),
        ), job.failures)

    def _place_all(self, job: Job) -> None:
        """資料夾的名稱與先後照現在的；公演行程每一首都掛上"""
        concert = self._core.view.concerts.concert(job.concert_id)
        if concert is None:
            return
        auth, places = self._account.auth, places_of(self._core, concert)
        exist = auth.client.existing_pieces(auth.access_token(), list(filter(None, places)))
        places = [piece_id if piece_id in exist else "" for piece_id in places]
        if not any(places):
            return
        folder_id = folder_of(self._core, job.concert_id)
        place_concert(auth, folder_id, concert.entry.name or job.name, places, self._jobs.now())
        self._core.note_folder(job.concert_id, huaxia_folder_id=folder_id)
        if job.event is not None:
            attached = auth.client.event_pieces(auth.access_token(), [job.event.id])
            attach_event(auth, sorted(exist - {piece_id for _event_id, piece_id in attached}), job.event.id)
        self._core.note_folder(job.concert_id, huaxia_event_ids=job.event.id if job.event is not None else "")

    def _halt(self, job: Job, trouble: Trouble) -> None:
        """停下來：記下原因與還剩哪幾首"""
        left = [row_id for row_id in job.contents if row_id in job.queue or row_id in job.blocked or row_id in job.failures]
        try:
            self._note_left(job, left, trouble.halt.value)
        except OSError:
            pass  # 記著的是開始時的那一份，發好的已經各自拿掉了
        with self._lock:
            self._keep(trouble if trouble.halt is not Halt.STOPPED else None)
        self._end(Ended(job.concert_id, job.name, len(self._run.done), trouble, is_placed=False, kept=self._kept(job)), job.failures)

    def _note_left(self, job: Job, left: Iterable[str], why: str) -> None:
        """記下還剩哪幾首：這次的 left，連同上次剩的；why 是為什麼停下來。例外同 start"""
        row_ids = (*left, *job.rest)
        self._core.note_unfinished(job.concert_id, Unfinished(
            job.concert_id, row_ids, len(row_ids), job.event_id, dict(job.choices), why, dict(job.lost),
        ))

    def _kept(self, job: Job) -> Tuple[KeptCount, ...]:
        """發好的裡面，人數沒有問過人、先留著華夏上的"""
        return tuple(each for row_id in self._run.ids if row_id in self._run.done for each in job.kept.get(row_id, ()))

    def _end(self, ended: Ended, failures: Mapping[str, Words]) -> None:
        """不再發了；failures 是沒發成的，與原因"""
        with self._lock:
            self._run, self._ended = None, ended
            self._failures.update(failures)
        self._tell()

    def _tell(self) -> None:
        """有變了"""
        for listener in list(self._listeners):
            listener()
