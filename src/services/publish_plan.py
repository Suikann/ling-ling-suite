# -*- coding: utf-8 -*-
"""
一首在一場發出去時，華夏上要改什麼

每場的每一首在華夏各有自己的曲目（ADR 0010），編號由演出紀錄的編號算出來（huaxia_piece_id）：回應沒收到再發一次、兩台電腦
同時發，都是同一首，不會多出第二個。只動有變的：

    - 聲部先認記著的那一個，再看泠靈的譜登記在哪個聲部，再以名稱找，都沒有才新建；華夏上多出來的不動。好幾個樂章各有樂器表時，
      同名的是同一批人，合成一個聲部
    - 人數只有泠靈改了就照泠靈的；華夏上也有人改過的要問人（CountQuestion），沒有問過的不動。這場不用的、從樂器表刪掉的寫 0 人，
      聲部與排的人留著
    - 譜只換泠靈自己發的，別人放的不刪也不蓋；內容一樣的不重傳
    - 華夏上收成分部的聲部不動；它有自己的譜要發時沒有地方登記，擋下來

輸入是要發的（core/publish_contents.py）與剛讀到的華夏，輸出是發譜三段式要的 GroupSnapshot（services/publish_runner.py）。

使用範例：
    plan = plan_piece(contents, piece_id, there, core.huaxia_parts(row_id), last, files, events, choices)
    if not plan.is_empty:
        runner.run(PublishSnapshot("", [plan.snapshot], [], operator), …)
"""
import hashlib
import os
import uuid
from dataclasses import dataclass, field
from typing import Any, Callable, Collection, Dict, FrozenSet, List, Mapping, NamedTuple, Optional, Sequence, Set, Tuple

from core.catalog_voices import larger
from core.models import Headcount
from core.publish_contents import About, LastPublished, OutgoingScore, OutgoingVoice, PieceContents, mark_of
from core.publish_state import CountChoice
from core.voice_names import VoiceKey, same_voice, voice_key
from services.huaxia_client import HuaXiaEvent, HuaXiaPart, HuaXiaPiece, HuaXiaScore, lingling_storage_path
from services.publish_runner import SCORE_TITLE, GroupSnapshot, SnapshotFile, update_entries
from services.publish_service import SCORE_STORAGE_SLOT, OrderedPart, PartCreate, PartUpdate, instrument_order, resorted

# 由泠靈的編號算出 HuaXia 編號用的命名空間；換掉的話，發過的每一首都會再建一次
_NAMESPACE = uuid.UUID("5d0f6f0a-3f6b-5c0e-9f0b-6c696e676c69")
# 分譜在 Storage 路徑裡的登記位置取幾碼
_SLOT_LENGTH = 12
# 沒填人數的聲部在 HuaXia 寫什麼：資料表自己的預設值
_UNFILLED = ("1", 1)
# 曲名、作曲家與時長（About）→ HuaXia 的欄位
_ABOUT_COLUMNS = {"title": "title", "composer": "composer", "minutes": "duration_min"}
# 這場不用的聲部在 HuaXia 寫什麼
_UNUSED = ("0", 0)


def huaxia_piece_id(performance_id: str) -> str:
    """一首在一場的 HuaXia 曲目編號，由演出紀錄的編號算出來"""
    return str(uuid.uuid5(_NAMESPACE, f"performance:{performance_id}"))


def huaxia_folder_id(concert_id: str) -> str:
    """一場的 HuaXia 資料夾編號，由場次的編號算出來"""
    return str(uuid.uuid5(_NAMESPACE, f"concert:{concert_id}"))


class ScoreFile(NamedTuple):
    """要傳的一份譜：在這台電腦的哪裡、內容的 SHA-256"""
    path: str
    sha256: str


@dataclass(frozen=True)
class PieceThere:
    """一首現在在華夏上的樣子

    Attributes:
        parts: 聲部，連同分部
        scores: 登記的樂譜，連同別人放的
        events: 掛著哪幾場（場次的編號）
        piece: 曲目本身；華夏上沒有時為 None
        missing: 登記著、檔卻已經不在 Storage 的泠靈的譜（路徑）；沒有去看時是空的
    """
    parts: Sequence[HuaXiaPart] = ()
    scores: Sequence[HuaXiaScore] = ()
    events: FrozenSet[str] = frozenset()
    piece: Optional[HuaXiaPiece] = None
    missing: FrozenSet[str] = frozenset()

    @property
    def exists(self) -> bool:
        """華夏上有這首曲目"""
        return self.piece is not None

    @property
    def is_archived(self) -> bool:
        """封存了，團員看不到"""
        return self.piece is not None and self.piece.archived


@dataclass(frozen=True)
class CountQuestion:
    """一個聲部的人數，華夏上有人改過、跟泠靈的不同

    Attributes:
        part_ids: 分譜的編號；好幾個樂章的同一個聲部是好幾個
        name: 聲部名稱
        ours: 泠靈這場幾個人；這場不用的是 0
        theirs: 華夏上幾個人
        uses_ours: 先選好的：泠靈上次發過之後也改了的照泠靈的
    """
    part_ids: Tuple[str, ...]
    name: str
    ours: str
    theirs: str
    uses_ours: bool

    def chosen(self, uses_ours: bool) -> Dict[str, CountChoice]:
        """人看著這一題選了哪一邊，plan_piece 的 choices 要的"""
        return dict.fromkeys(self.part_ids, CountChoice(uses_ours, self.theirs))


@dataclass(frozen=True)
class PiecePlan:
    """一首要改什麼

    Attributes:
        snapshot: 發譜三段式要的
        parts: 分譜的編號 → 對到的 HuaXia 聲部；這次新建的不在裡面
        creating: 分譜的編號 → 這次新建的聲部叫什麼
        kept: 人數留著華夏上的：分譜的編號 → 華夏上幾個人
        questions: 人數不同、要問人的
        unasked: 其中還沒問過的；照這樣發的話留著華夏上的
        revises: 曲名、作曲家與時長要改的：HuaXia 的欄位 → （現在的，改成什麼）
        about_there: 曲名、作曲家與時長裡別人在華夏上改過、不動的（About 的哪幾欄）
        divided: 有譜要發、華夏上卻是分部的聲部
        files: 發好之後泠靈登記著的每一份，連同已經登記、不必動的
        exists: 華夏上已經有這首曲目
        last: 上次發的，分譜換成現在的編號；沒有發過時為 None
    """
    snapshot: GroupSnapshot
    parts: Mapping[str, str] = field(default_factory=dict)
    creating: Mapping[str, str] = field(default_factory=dict)
    kept: Mapping[str, str] = field(default_factory=dict)
    questions: Tuple[CountQuestion, ...] = ()
    unasked: Tuple[CountQuestion, ...] = ()
    revises: Mapping[str, Tuple[Any, Any]] = field(default_factory=dict)
    about_there: Tuple[str, ...] = ()
    divided: Tuple[str, ...] = ()
    files: Tuple[SnapshotFile, ...] = ()
    exists: bool = False
    last: Optional[LastPublished] = None

    @property
    def is_empty(self) -> bool:
        """華夏上已經是這樣，不必動"""
        now = self.snapshot
        return self.exists and not (now.creates or now.updates or now.files or now.removes or now.events)


@dataclass
class _Voice:
    """華夏上的一個聲部：各樂章同名的合在一起

    Attributes:
        voice: 聲部名稱
        members: 泠靈的每一列
        part: 對到的 HuaXia 聲部；沒對上時為 None
        create: 這次新建
    """
    voice: str
    members: List[OutgoingVoice]
    part: Optional[HuaXiaPart] = None
    create: bool = False

    @property
    def headcount(self) -> Headcount:
        """幾個人：各樂章取最多的"""
        found = Headcount()
        for member in self.members:
            found = larger(found, member.headcount)
        return found

    @property
    def section(self) -> str:
        """聲部組"""
        return next((member.section for member in self.members if member.section), "")


def plan_piece(
    contents: PieceContents, piece_id: str, there: PieceThere, known: Mapping[str, str], last: Optional[LastPublished],
    files: Mapping[str, ScoreFile], events: Sequence[HuaXiaEvent] = (), choices: Mapping[str, CountChoice] = {},
    full: Callable[[str], str] = str, leaving: Collection[str] = (),
) -> PiecePlan:
    """一首要改什麼

    Args:
        contents: 要發的
        piece_id: HuaXia 的曲目編號
        there: 剛讀到的華夏
        known: 分譜的編號 → 記著的 HuaXia 聲部
        last: 上次發的；沒有發過、已經收回時為 None
        files: 譜的內容 → 檔；contents 的每一份都要有。只看聲部時可以是空的，這時不管譜
        events: 要掛的公演行程
        choices: 人數不同時人選的：分譜的編號 → 選了哪一邊；沒有在裡面、選過之後華夏上又變了的，是還沒問過
        full: 聲部名稱存進譜庫的寫法（InstrumentBook.full）：之前以別種語言、別的寫法發上去的，認得出是同一個聲部
        leaving: 華夏上不見了、先不補的（lost_there 的登記位置）
    """
    tops = [part for part in there.parts if part.parent_id is None]
    last, known = _remembered(contents.voices, there, known, last, full)
    voices = _grouped(contents.voices)
    divisi = _match(voices, tops, there, known, full)
    voices = [each for each in voices if not each.create or any(_voice_slot(member) not in leaving for member in each.members)]
    updates, asked, kept = _updates(voices, tops, known, last, choices)
    creates = [
        PartCreate(each.voice, *(_asked(each.headcount) or _UNFILLED), each.section, 0) for each in voices if each.create
    ]
    next_sort = max((part.sort for part in there.parts), default=0)
    creates = [create._replace(sort=next_sort + number) for number, create in enumerate(creates, start=1)]
    unordered: List[OrderedPart] = [*tops, *creates]
    arranged = instrument_order(unordered, voices)
    if arranged != unordered or len({part.sort for part in tops}) < len(tops):
        creates, updates = resorted(arranged, updates)
    adds, wanted = _files(contents, voices, piece_id, files)
    ours = [score for score in there.scores if score.lingling]
    here = {(score.file_path, score.part_id) for score in ours}
    left = [file for file in adds if any(file.storage_path.endswith(f"-{slot}.pdf") for slot in leaving)]
    new = [
        file for file in adds if ((file.storage_path, file.part_id) not in here or file.new_part is not None) and file not in left
    ]
    staying = {(file.storage_path, file.part_id) for file in adds} - {(file.storage_path, file.part_id) for file in new}
    removes = [score for score in ours if (score.file_path, score.part_id) not in staying] if files or not contents.copies else []
    parts = {member.part_id: each.part.id for each in voices if each.part is not None for member in each.members}
    return PiecePlan(
        GroupSnapshot(
            contents.performance_id, contents.title, piece_id, contents.title, {
                "title": contents.title, "composer": contents.composer, "duration_min": contents.minutes,
                "ensemble": contents.ensemble.value,
            }, creates, update_entries(updates, {part.id: part for part in tops}), new, removes,
            [score.file_path for score in removes if score.file_path not in wanted],
            [event for event in events if event.id not in there.events],
        ),
        {**known, **parts}, {member.part_id: each.voice for each in voices if each.create for member in each.members}, kept,
        tuple(asked), tuple(question for question, is_new in asked.items() if is_new),
        *_revised(contents, there, last),
        tuple(each.voice for each in divisi if any(member.md5 for member in each.members)),
        tuple(file for file in adds if file not in left), there.exists, last,
    )


def _remembered(
    voices: Sequence[OutgoingVoice], there: PieceThere, known: Mapping[str, str], last: Optional[LastPublished], full: Callable[[str], str],
) -> Tuple[Optional[LastPublished], Dict[str, str]]:
    """上次發的與記著的聲部，照現在的分譜編號：刪掉之後又加了同名的還是同一個聲部；沒有記著、記著的已經不在的，看譜登記在哪個聲部。
    參數同 plan_piece"""
    moved, ids = last.matches(voices, full) if last is not None else {}, {part.id for part in there.parts}
    listed = {voice.part_id for voice in voices} | (last.voices.keys() if last is not None else set())
    known = {**known, **{part_id: found for part_id, found in parts_by_scores(listed, there).items() if known.get(part_id) not in ids}}
    for before, now in moved.items():
        if known.get(before) in ids and known.get(now) not in ids:
            known[now] = known.pop(before)
    return last.moved(moved) if last is not None else None, known


def parts_by_scores(part_ids: Collection[str], there: PieceThere) -> Dict[str, str]:
    """泠靈發的譜登記在哪個聲部：分譜的編號 → HuaXia 的聲部；沒有登記著的不在裡面

    登記位置照分譜的編號算，所以在網頁上改了名稱、這台又沒有記著對到哪一個時，還認得出來。
    """
    slots, found = {_slot(f"part:{part_id}"): part_id for part_id in part_ids}, {}
    for score in there.scores:
        part_id = slots.get(os.path.splitext(score.file_path)[0].rpartition("-")[2]) if score.lingling and score.part_id else None
        if part_id is not None:
            found.setdefault(part_id, score.part_id)
    return found


def lost_there(contents: PieceContents, there: PieceThere, plan: PiecePlan) -> Dict[str, str]:
    """上次發過、現在也還要發的，華夏上卻沒有了：聲部被刪掉，譜被拿掉，或登記著而檔不在。換了譜的不算，本來就會重發

    Args:
        contents: 現在要發的
        there: 以幹部身分讀到的華夏；不是幹部的看不到全部，不能拿來比
        plan: 照它們算出來要改什麼

    Returns:
        登記位置 → 哪個聲部，依總譜的順序；總譜是空字串，好幾個樂章時寫是哪個樂章
    """
    last = plan.last
    if last is None:
        return {}
    kept: Dict[Optional[str], List[str]] = {}
    for score in there.scores:
        if score.lingling and score.file_path not in there.missing:
            kept.setdefault(score.part_id, []).append(score.file_path)
    wanted: Dict[Optional[str], List[str]] = {}  # 聲部 → 它的每一份的登記位置
    for score in contents.scores:
        if score.md5 and last.scores.get(score.movement_id) == mark_of(score.md5):
            wanted.setdefault(None, []).append(_score_slot(score))
    gone = set()
    for voice in contents.voices:
        before = last.voices.get(voice.part_id)
        if before is not None and voice.part_id in plan.creating:
            gone.add(_voice_slot(voice))
        elif before is not None and voice.md5 and before.mark == mark_of(voice.md5):
            wanted.setdefault(plan.parts.get(voice.part_id, ""), []).append(_voice_slot(voice))
    for part_id, copies in wanted.items():
        here = kept.get(part_id, [])
        if len(here) < len(copies):  # 併過曲目的登記位置是以前的，份數對就是都在
            gone |= {slot for slot in copies if not any(path.endswith(f"-{slot}.pdf") for path in here)}
    names = {_score_slot(each): each.movement for each in contents.scores}
    names.update({_voice_slot(each): each.full_name for each in contents.voices})
    return {slot: name for slot, name in names.items() if slot in gone}


def _revised(
    contents: PieceContents, there: PieceThere, last: Optional[LastPublished],
) -> Tuple[Dict[str, Tuple[Any, Any]], Tuple[str, ...]]:
    """曲名、作曲家與時長：華夏上的還是上次泠靈寫的才跟著改，其他是別人改過的

    Returns:
        PiecePlan 的 revises 與 about_there
    """
    if there.piece is None:
        return {}, ()
    now = About(there.piece.title, there.piece.composer, there.piece.duration_min)
    theirs = now.unlike(last.about) if last is not None and last.about is not None else About._fields
    unlike = contents.about.unlike(now)
    return {
        _ABOUT_COLUMNS[name]: (getattr(now, name), getattr(contents.about, name)) for name in unlike if name not in theirs
    }, tuple(name for name in unlike if name in theirs)


def _grouped(voices: Sequence[OutgoingVoice]) -> List[_Voice]:
    """各樂章同名的合在一起，依第一次出現的先後"""
    found: Dict[VoiceKey, _Voice] = {}
    for voice in voices:
        found.setdefault(voice_key(voice.name), _Voice(voice.name, [])).members.append(voice)
    return list(found.values())


def _match(
    voices: List[_Voice], tops: Sequence[HuaXiaPart], there: PieceThere, known: Mapping[str, str], full: Callable[[str], str],
) -> List[_Voice]:
    """每個聲部對到華夏上的哪一個，寫進 part 與 create；是分部的從 voices 拿掉、交回來，不動

    先認記著的，全部認完才以名稱找，不會搶走別的聲部記著的那一個。參數同 plan_piece。
    """
    by_id, taken = {part.id: part for part in tops}, set()
    children = {part.id: part for part in there.parts if part.parent_id is not None}
    for each in voices:
        remembered = [known[member.part_id] for member in each.members if member.part_id in known]
        part = next((by_id[part_id] for part_id in remembered if part_id in by_id and part_id not in taken), None)
        if part is not None:
            each.part = part
            taken.add(part.id)
    mine = {score.part_id for score in there.scores if score.lingling}
    divisi = []
    for each in voices:
        if each.part is not None:
            continue
        # 有好幾個同名的（兩台電腦剛好同時發，或網頁上另外加的）：認有泠靈的譜的那一個
        same = [part for part in tops if part.id not in taken and same_voice(full(part.name), full(each.voice))]
        same.sort(key=lambda part: part.id not in mine)
        if same:
            each.part = same[0]
            taken.add(same[0].id)
        elif any(known.get(member.part_id) in children for member in each.members) or any(
            same_voice(full(part.name), full(each.voice)) for part in children.values()
        ):
            divisi.append(each)
        else:
            each.create = True
    for each in divisi:
        voices.remove(each)
    return divisi


def _updates(
    voices: Sequence[_Voice], tops: Sequence[HuaXiaPart], known: Mapping[str, str], last: Optional[LastPublished],
    choices: Mapping[str, CountChoice],
) -> Tuple[List[PartUpdate], Dict[CountQuestion, bool], Dict[str, str]]:
    """對到的聲部要改什麼人數與聲部組，連同這場不用了的寫 0 人

    Returns:
        （要改的，人數不同要問人的 → 還沒問過，問過人、人數留著華夏上的）
    """
    updates, questions, kept = [], {}, {}

    def decide(part_ids: Tuple[str, ...], name: str, asked: Optional[Tuple[str, int]], part: HuaXiaPart) -> bool:
        """一個聲部的人數要不要照泠靈的；要問的、留著的各自記下"""
        theirs = part.needed.strip()
        choice = next((choices[part_id] for part_id in part_ids if part_id in choices and choices[part_id].theirs == theirs), None)
        writes, suggested = _decide(asked, part, *_last_count(part_ids, last), choice)
        if suggested is not None:
            questions[CountQuestion(part_ids, name, asked[0], theirs, suggested)] = choice is None
        if not writes and asked not in (None, (theirs, part.needed_min)) and (suggested is None or choice is not None):
            kept.update(dict.fromkeys(part_ids, theirs))
        return writes
    for each in voices:
        if each.part is None:
            continue
        ids, asked = tuple(member.part_id for member in each.members), _asked(each.headcount)
        writes = decide(ids, each.voice, asked, each.part)
        before = next((last.voices[part_id].section for part_id in ids if last and part_id in last.voices), None)
        section = each.section if each.section not in ("", each.part.section) and each.section != before else None
        if writes or section:
            updates.append(PartUpdate(each.part.id, each.part.name, *(asked if writes else (None, None)), section))
    used = {member.part_id for each in voices for member in each.members}
    by_id, mine, unused = {part.id: part for part in tops}, {each.part.id for each in voices if each.part is not None}, {}
    for part_id, there_id in known.items():
        if part_id not in used and there_id in by_id and there_id not in mine:
            unused.setdefault(there_id, []).append(part_id)  # 刪掉又加回來、各樂章同名的，都是同一個
    for there_id, part_ids in unused.items():
        part = by_id[there_id]
        if decide(tuple(part_ids), part.name, _UNUSED, part):
            updates.append(PartUpdate(part.id, part.name, *_UNUSED, None))
    return updates, questions, kept


def _asked(headcount: Headcount) -> Optional[Tuple[str, int]]:
    """人數寫成 HuaXia 的兩欄；沒填時為 None"""
    return (headcount.text(), headcount.minimum) if headcount.filled else None


def _last_count(part_ids: Sequence[str], last: Optional[LastPublished]) -> Tuple[Optional[str], str]:
    """上次發的時候泠靈是幾個人、人選了留華夏上的幾個人（沒有選時為空字串）；不知道上次的樣子時是 None，那時沒有用到的是 0 人"""
    if last is None:
        return None, ""
    found = [last.voices[part_id] for part_id in part_ids if part_id in last.voices]
    count = Headcount()
    for each in found:
        count = larger(count, Headcount.from_text(each.count))
    kept = [each.kept for each in found] + [last.unused.get(part_id, "") for part_id in part_ids]
    return count.text() if found else _UNUSED[0], next(filter(None, kept), "")


def _decide(
    asked: Optional[Tuple[str, int]], part: HuaXiaPart, before: Optional[str], kept: str, choice: Optional[CountChoice],
) -> Tuple[bool, Optional[bool]]:
    """人數要不要照泠靈的

    Args:
        asked: 泠靈這場幾個人；沒填時為 None，不動華夏上的
        part: 華夏上的聲部
        before: 上次發的時候泠靈是幾個人；不知道時為 None
        kept: 上次人選了留華夏上的時，那時華夏上幾個人
        choice: 這次人選的；還沒問過時為 None，要問的先不寫

    Returns:
        （要寫，要問人時選了或先選好照泠靈的）；不必問時後一個是 None
    """
    theirs = part.needed.strip()
    if asked is None or asked == (theirs, part.needed_min):
        return False, None
    is_ours_changed = asked[0] != before
    is_theirs_same = before is not None and theirs == (kept or before or _UNFILLED[0])
    if is_theirs_same and not (kept and is_ours_changed):
        return not kept, None
    return (False, is_ours_changed) if choice is None else (choice.uses_ours, choice.uses_ours)


def _files(
    contents: PieceContents, voices: Sequence[_Voice], piece_id: str, files: Mapping[str, ScoreFile],
) -> Tuple[List[SnapshotFile], Set[str]]:
    """每一份要登記的譜，與它們在 Storage 的路徑；分部的不在裡面

    同一個聲部、同樣的內容一直是同一個路徑，已經傳上去的不必再傳。登記位置照分譜的編號算，改了名稱也一樣。
    """
    found = []

    def add(md5: str, slot: str, title: str, part: Optional[HuaXiaPart] = None, new_part: Optional[str] = None) -> None:
        """加一份；沒有譜的不加"""
        file = files.get(md5)
        if file is not None:
            found.append(SnapshotFile(
                os.path.basename(file.path), title, part.id if part else None, new_part, file.path,
                lingling_storage_path(piece_id, file.sha256, slot),
            ))
    for score in contents.scores:
        add(score.md5, _score_slot(score), " ".join(filter(None, (score.movement, SCORE_TITLE))))
    for each in voices:
        for member in each.members:
            add(member.md5, _voice_slot(member), member.full_name, each.part, each.voice if each.create else None)
    return found, {file.storage_path for file in found}


def _score_slot(score: OutgoingScore) -> str:
    """一份總譜的登記位置"""
    return SCORE_STORAGE_SLOT if not score.movement else _slot(f"score:{score.movement_id}")


def _voice_slot(voice: OutgoingVoice) -> str:
    """一份分譜的登記位置"""
    return _slot(f"part:{voice.part_id}")


def _slot(key: str) -> str:
    """登記位置：1 到 32 個小寫英數字"""
    return hashlib.sha256(key.encode("utf-8")).hexdigest()[:_SLOT_LENGTH]
