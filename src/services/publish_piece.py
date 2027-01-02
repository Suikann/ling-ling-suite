# -*- coding: utf-8 -*-
"""
發一首：讀華夏上那一首現在的樣子 → 比出要改什麼（services/publish_plan.py）→ 記下「開始發譜」→ 發譜三段式
（services/publish_runner.py）→ 記下結果；每一步先寫進譜庫核心（services/publish_notes.py），再動下一步

切換送出去、沒收到回應的說不準做了沒有：之後讀到華夏時由 settle 看登記了沒有，補上那一次的紀錄。只有 services/publish_desk.py 使用，
都在背景執行緒。

使用範例：
    sender = PieceSender(core, account, files, jobs, log)
    sender.send(job, performance_id)         # 華夏不收的回傳 False，原因在 job.failures
"""
import uuid
from dataclasses import dataclass, field, replace
from datetime import timedelta
from typing import TYPE_CHECKING, Collection, Deque, Dict, Mapping, Optional, Sequence, Set, Tuple, Union

from core.catalog_errors import CatalogError, CatalogErrorKind
from core.constants import HUAXIA_PART_FIELDS
from core.locale import Phrase, phrase
from core.log_entry import TIME_FORMAT
from core.publish_contents import LastPublished, PieceContents
from core.publish_log import PublishAction, PublishRecord, failure_entry
from core.publish_state import CountChoice, Finished, KeptCount, Started, parts_cell
from core.voice_names import same_voice
from services.activity_log import ActivityLog
from services.file_service import FileService
from services.huaxia_account import HuaXiaAccount
from services.huaxia_client import HuaXiaError, HuaXiaErrorKind, HuaXiaEvent, lingling_storage_folder
from services.huaxia_trouble import Halted, check, trouble_of
from services.jobs import Jobs
from services.publish_plan import PiecePlan, PieceThere, ScoreFile, lost_there, parts_by_scores, plan_piece
from services.publish_runner import GroupFailure, PublishEvent, PublishRunner, PublishSnapshot
from services.publish_sheet import last_published, piece_of
from services.publish_there import read_pieces

if TYPE_CHECKING:
    from services.catalog_core import CatalogCore

# 華夏上剛被別人改過、重讀再發一次可能就好的錯誤（docs/huaxia/LINGLING.md 的錯誤）
_STALE = frozenset({"PT404", "23505", "23514", "22023", "23503"})
_NO_SUCH_EVENT = "23503"
# 傳了這麼久還沒登記的才當作孤兒檔清掉：再新的可能是別台電腦正在發的
_ORPHAN_AGE = timedelta(days=1)


@dataclass
class Job:
    """這一次要發的；只有 Lane.PUBLISH 那一條動它

    Attributes:
        concert_id: 哪一場
        name: 演出名稱
        publish_id: 發譜編號
        contents: 演出紀錄的編號 → 按下去那一刻要發的；發之前從曲目單拿掉的不在裡面
        queue: 還沒發的
        blocked: 發不了的（發譜頁的 Problem）：演出紀錄的編號 → 原因
        rest: 上次沒發完、這次也沒有要發的；接著發的提示還要算它們
        rest_why: 它們上次為什麼停下來
        event_id: 掛在哪個公演行程；不掛時為空字串
        choices: 人數不同時人選的：演出紀錄的編號 → 選了什麼（plan_piece 的 choices）
        lost: 人在發譜頁上看過、華夏上不見了要補的（Unfinished 的 lost）
        event: 那個公演行程；已經不在時為 None
        operator: 登入的 Discord 帳號名稱
        retried: 重讀之後再發過一次的
        failures: 發不成的：演出紀錄的編號 → 原因
        kept: 人數沒有問過人、先留著華夏上的：演出紀錄的編號 → 哪幾個聲部
    """
    concert_id: str
    name: str
    publish_id: str
    contents: Dict[str, PieceContents]
    queue: Deque[str]
    blocked: Mapping[str, Phrase] = field(default_factory=dict)
    rest: Tuple[str, ...] = ()
    rest_why: str = ""
    event_id: str = ""
    choices: Mapping[str, Mapping[str, CountChoice]] = field(default_factory=dict)
    lost: Mapping[str, Tuple[str, ...]] = field(default_factory=dict)
    event: Optional[HuaXiaEvent] = None
    operator: str = ""
    retried: Set[str] = field(default_factory=set)
    failures: Dict[str, Union[str, Phrase]] = field(default_factory=dict)
    kept: Dict[str, Tuple[KeptCount, ...]] = field(default_factory=dict)


class PieceSender:
    """發一首"""

    def __init__(
        self, core: "CatalogCore", account: HuaXiaAccount, files: FileService, jobs: Jobs, log: Optional[ActivityLog], workers: int,
    ):
        """
        Args:
            core: 譜庫核心
            account: 華夏帳號
            files: 檔案服務
            jobs: 時鐘
            log: 紀錄檔；沒有給時不寫
            workers: 同時傳幾份
        """
        self.core = core
        self._account, self._files, self._jobs = account, files, jobs
        self._runner = PublishRunner(account.auth, files, log=log, workers=workers, orphan_age=_ORPHAN_AGE)
        self._digests: Dict[str, str] = {}  # 譜的內容 → SHA-256

    def send(self, job: Job, performance_id: str) -> bool:
        """發一首；華夏不收的記下原因

        Returns:
            發好了

        Raises:
            Halted: 之後的也發不了
            NotThere: 按下去之後從曲目單或譜庫拿掉了，沒有動華夏
            HuaXiaError: 連不上、讀不到
            OSError: 寫不進這台電腦
        """
        contents, piece_id = job.contents[performance_id], piece_of(self.core, performance_id)
        there = read_pieces(self._account.auth, [piece_id])[piece_id]
        if self.core.huaxia_piece(performance_id) and not any(score.lingling for score in there.scores):
            check(self._account)  # 發過的卻看不到譜：不是幹部了也會這樣，不能當成要重新發
        if performance_id in self.core.publishing.started:
            self.settle(performance_id, there)
        if there.is_archived:
            job.failures[performance_id] = phrase("distribute.problem.archived")
            return False
        try:
            files = {md5: self._file(md5) for md5 in contents.copies}
        except FileNotFoundError:
            job.failures[performance_id] = phrase("distribute.why.not_here")
            return False
        except OSError as error:
            job.failures[performance_id] = str(error)
            return False
        plan = self._plan(job, contents, piece_id, there, files)
        if plan.divided:
            job.failures[performance_id] = phrase("distribute.why.divided")
            return False
        if plan.revises and not self._revise(job, performance_id, plan):
            return False
        job.kept[performance_id] = tuple(KeptCount(contents.title, each.name, each.theirs) for each in plan.unasked)
        published = LastPublished.of(contents, self._jobs.now().isoformat(timespec="milliseconds"), plan.kept).to_cell()
        if plan.is_empty:
            self._put_back(plan)
            self.core.note_published(performance_id, piece_id, published, parts_cell(plan.parts), contents.edition_id)
            return True
        return self._switch(job, performance_id, plan, published)

    def _plan(self, job: Job, contents: PieceContents, piece_id: str, there: PieceThere, files: Mapping[str, ScoreFile]) -> PiecePlan:
        """要改什麼；華夏上不見了、人在發譜頁上沒有看過的先不補，可能是幹部剛剛拿掉的"""
        performance_id, full = contents.performance_id, self.core.view.book.full
        last = last_published(self.core, performance_id) if there.exists else None

        def made(leaving: Collection[str] = ()) -> PiecePlan:
            """照這樣補的話要改什麼"""
            return plan_piece(
                contents, piece_id, there, self.core.huaxia_parts(performance_id), last, files, [job.event] if job.event else [],
                job.choices.get(performance_id, {}), full, leaving,
            )
        plan = made()
        unseen = lost_there(contents, there, plan).keys() - set(job.lost.get(performance_id, ()))
        return made(unseen) if unseen else plan

    def _revise(self, job: Job, performance_id: str, plan: PiecePlan) -> bool:
        """改曲名、作曲家與時長；比別的先改，沒有記成發好了才會再試。剛被別人改過的留著別人的。回傳值與例外同 send"""
        auth = self._account.auth
        try:
            auth.client.revise_piece(auth.access_token(), plan.snapshot.piece_id, plan.revises)
        except HuaXiaError as error:
            if error.kind is not HuaXiaErrorKind.REJECTED:
                raise
            check(self._account)
            job.failures[performance_id] = error.detail
            return False
        return True

    def _switch(self, job: Job, performance_id: str, plan: PiecePlan, published: str) -> bool:
        """傳檔、切換、清舊檔，記下結果；參數與例外同 send"""
        book, is_cut = _Book(self, job, plan, published), []

        def report(progress) -> None:
            """傳不上去的多半是斷線：後面的不必一份一份等到逾時"""
            if progress.event is PublishEvent.UPLOAD_FAILED:
                is_cut.append(True)
        outcome = self._runner.run(PublishSnapshot("", [plan.snapshot], [], job.operator), lambda: book, lambda: bool(is_cut), report)
        if book.not_stored is not None:
            raise book.not_stored
        group = outcome.groups[0]
        if group.is_unsure:
            raise Halted(trouble_of(self._account, group.error))
        if group.published:
            created = {part["name"]: part["id"] for part in group.result.get("created_parts") or []}
            parts = {**plan.parts, **{part_id: created[name] for part_id, name in plan.creating.items() if name in created}}
            self.core.note_finished(Finished(performance_id, book.rows, True, parts_cell(parts)))
            try:
                self._put_back(plan)
            except HuaXiaError:
                pass  # 這一首發好了；檔真的不在的話，下次打開發譜頁看得到
            return True
        error = group.error
        is_stale = isinstance(error, HuaXiaError) and error.code in _STALE and performance_id not in job.retried
        unseen = is_absent = None
        try:
            is_absent = self._is_absent(plan.snapshot.piece_id)
        except (Halted, HuaXiaError) as why:
            unseen = why
        self.core.note_finished(Finished(performance_id, () if is_stale and not unseen else book.rows, False, is_absent=is_absent))
        if unseen is not None:
            is_known = isinstance(error, HuaXiaError) and error.kind is not HuaXiaErrorKind.REJECTED
            raise error if is_known else unseen
        if is_stale:
            job.retried.add(performance_id)
            if error.code == _NO_SUCH_EVENT and job.event is not None:
                job.event = next(iter(self._account.auth.client.events_by_id(self._account.auth.access_token(), [job.event.id])), None)
            return self.send(job, performance_id)
        if isinstance(error, HuaXiaError):
            if error.kind is not HuaXiaErrorKind.REJECTED:
                raise error
            check(self._account)  # 不是幹部了、發譜函式換了版本的，每一首都發不了
        job.failures[performance_id] = group.detail
        return False

    def _put_back(self, plan: PiecePlan) -> None:
        """登記著、檔卻不在華夏的補傳，登記不動：在網頁上刪了檔，或別台同時清舊檔。例外同 send"""
        auth = self._account.auth
        stored = auth.client.stored_files(auth.access_token(), lingling_storage_folder(plan.snapshot.piece_id)) if plan.files else {}
        for file in plan.files:
            if file.storage_path not in stored:
                auth.client.upload(auth.access_token(), file.storage_path, self._files.read_bytes(file.copy))

    def _is_absent(self, piece_id: str) -> bool:
        """華夏上沒有這個曲目；不是幹部的看不到，所以讀完再確認一次還是幹部。例外同 send"""
        exist = self._account.auth.client.existing_pieces(self._account.auth.access_token(), [piece_id])
        check(self._account)
        return piece_id not in exist

    def settle(self, performance_id: str, there: PieceThere) -> None:
        """不知道成不成的一首：華夏上登記了那次要登記的譜（全成或全不成），就是發成了；補上那一次的紀錄

        Args:
            performance_id: 演出紀錄的編號
            there: 剛讀到的華夏

        Raises:
            Halted: 不是幹部了，讀到的可能少了看不到的；什麼都不記
            HuaXiaError: 連不上
            OSError: 寫不進這台電腦
        """
        check(self._account)
        started = self.core.publishing.started[performance_id]
        if started.is_over:
            self.core.note_finished(Finished(performance_id, (), False, is_absent=not there.exists))
            return
        record = PublishRecord.from_cells(started.row) or PublishRecord(PublishAction.START)
        paths = {each["file_path"] for each in record.scores_added}
        names = [each["name"] for each in record.parts_created]
        tops = [part for part in there.parts if part.parent_id is None]
        added = [score for score in there.scores if score.file_path in paths]
        by_id, new = {part.id: part for part in tops}, {each["file_path"]: each.get("new_part") for each in record.scores_added}
        # 這次新建的聲部叫什麼 → 是哪一個。有譜的看譜登記在哪，在網頁上改了名稱也認得；沒有譜的只能看名稱
        created = {new[score.file_path]: score.part_id for score in added if new[score.file_path] and score.part_id in by_id}
        for part in tops:
            if part.name in names and part.name not in created and part.id not in created.values():
                created[part.name] = part.id
        is_updated = bool(record.parts_updated) and all(
            each["id"] in by_id and all(getattr(by_id[each["id"]], name) == each[name][1] for name in HUAXIA_PART_FIELDS if name in each)
            for each in record.parts_updated
        )
        attached = [event for event in record.events if event["id"] in there.events]
        gone = record.scores_removed and not {each["id"] for each in record.scores_removed} & {score.id for score in there.scores}
        is_done = there.exists and bool(
            added if paths else created if names else gone if record.scores_removed else is_updated or attached
        )
        if not is_done:
            self.core.note_finished(Finished(performance_id, (self.log_row(started.row, replace(
                _result_of(record), failure=failure_entry("", "no answer", GroupFailure.SWITCH.value),
            )),), False, is_absent=not there.exists))
            return
        result = replace(
            _result_of(record), parts_created=[{"id": created[name], "name": name, "absorbed": []} for name in names if name in created],
            parts_updated=record.parts_updated, scores_removed=record.scores_removed, events=attached,
            scores_added=[{"id": score.id, "part_id": score.part_id, "file_path": score.file_path} for score in added],
        )
        parts, published = self.core.huaxia_parts(performance_id), LastPublished.from_cell(started.published)
        voices = {part_id: voice for part_id, voice in published.voices.items() if parts.get(part_id) not in by_id} if published else {}
        listed = [*created.items(), *((part.name, part.id) for part in tops if part.id not in created.values())]
        for part_id, voice in voices.items():
            found = next((there_id for name, there_id in listed if same_voice(name, voice.name)), None)
            parts.update({part_id: found} if found else {})
        parts.update(parts_by_scores(voices, there))
        self.core.note_finished(Finished(performance_id, (self.log_row(started.row, result),), True, parts_cell(parts)))

    def _file(self, md5: str) -> ScoreFile:
        """要傳的一份譜

        Raises:
            OSError: 不在這台電腦上，或讀不到
        """
        path = self.core.score_path(md5)
        if not path:
            raise FileNotFoundError(md5)
        if md5 not in self._digests:
            self._digests[md5] = self._files.sha256(path)
        return ScoreFile(path, self._digests[md5])

    def log_row(self, begun: Mapping[str, str], record: PublishRecord) -> Dict[str, str]:
        """接著「開始發譜」那一列寫的一列：同一個發譜編號、同一個人"""
        return {
            **record.cells(), "id": new_id(), "publish_id": begun["publish_id"], "operator": begun["operator"],
            "time": self._jobs.now().strftime(TIME_FORMAT),
        }


class _Book:
    """發譜三段式要的發譜紀錄（CatalogService 的 begin_publish、record_publish）：「開始發譜」先寫進這台電腦，結果留給 PieceSender 一起記"""

    def __init__(self, sender: "PieceSender", job: Job, plan: PiecePlan, published: str):
        """
        Args:
            sender: 發這一首的
            job: 這一次發譜
            plan: 這一首要改什麼
            published: 發成之後演出紀錄的 published 寫什麼
        """
        self._sender, self._job, self._plan, self._published = sender, job, plan, published
        self._begun: Dict[str, str] = {}
        self.rows: Tuple[Dict[str, str], ...] = ()
        self.not_stored: Optional[Exception] = None

    def begin_publish(self, records: Sequence[PublishRecord], operator: str) -> str:
        """寫下「開始發譜」；寫不進這台電腦就不發"""
        sender, now = self._sender, self._plan.snapshot
        begun = {"publish_id": self._job.publish_id, "operator": operator}
        self._begun = sender.log_row(begun, replace(records[0], concert_id=self._job.concert_id))
        started = Started(self._begun, self._published, sender.core.huaxia_piece(now.group_id))
        try:
            sender.core.note_started(now.group_id, started, now.piece_id, self._job.contents[now.group_id].edition_id)
        except Exception as error:
            self.not_stored = error
            raise CatalogError(CatalogErrorKind.OTHER, str(error)) from error
        return self._job.publish_id

    def record_publish(self, _publish_id: str, records: Sequence[PublishRecord], _operator: str) -> None:
        """記下結果"""
        self.rows = tuple(
            self._sender.log_row(self._begun, replace(record, concert_id=self._job.concert_id)) for record in records
        )


def _result_of(begun: PublishRecord) -> PublishRecord:
    """「開始發譜」那一列對著的「發譜結果」，還沒寫做到了什麼"""
    return PublishRecord(
        PublishAction.RESULT, group_id=begun.group_id, group=begun.group, piece_id=begun.piece_id, piece_title=begun.piece_title,
        concert_id=begun.concert_id,
    )


def new_id() -> str:
    """抽一個編號，跟譜庫核心抽的一樣長"""
    return uuid.uuid4().hex[:16]
