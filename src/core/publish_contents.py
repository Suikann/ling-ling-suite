# -*- coding: utf-8 -*-
"""
一首在一場演出要發的是什麼、上次發的是什麼、差在哪裡（規格 #155 的〈演出與 HuaXia〉）

要發的（PieceContents）由 CatalogView.to_publish 交出：這場要用的每個聲部幾個人、是哪一份譜，連同總譜。上次發的（LastPublished）
記在演出紀錄的 published 欄，發成了才寫，寫的是按下「發譜」那一刻的內容：發的時候人又改了，之後照樣看得出有更動。

比的是四樣：這場幾個人、是哪一份譜、還用不用這個聲部，與曲名、作曲家、時長。聲部以分譜的編號認，改名稱不算有更動。

使用範例：
    contents = view.to_publish(performance_id)
    difference(contents, LastPublished.from_cell(cell)).counts      # 改了人數的聲部名稱
"""
import json
from dataclasses import dataclass, field, replace
from datetime import datetime
from enum import Enum
from typing import Any, Callable, Dict, List, Mapping, NamedTuple, Optional, Sequence, Tuple

from core.constants import HuaXiaEnsemble
from core.models import Headcount
from core.voice_names import same_voice

# 一份譜的內容只記前幾碼：夠分出是不是同一份，又不會被當成還用得到的譜檔（core/catalog_state.py 的 mentioned_scores）
_MARK_LENGTH = 16


@dataclass(frozen=True)
class OutgoingVoice:
    """這場要用的一個聲部

    Attributes:
        part_id: 分譜的編號
        name: 聲部名稱
        headcount: 這場幾個人；樂譜與這場都沒填時是空的
        section: 聲部組；認不得的樂器是空字串
        md5: 譜的內容；缺譜時為空字串
        movement: 哪個樂章（「Ⅰ」）；這首只有一處樂器表時為空字串
    """
    part_id: str
    name: str
    headcount: Headcount = Headcount()
    section: str = ""
    md5: str = ""
    movement: str = ""

    @property
    def full_name(self) -> str:
        """分得出是哪個樂章的：「Ⅰ 梆笛」"""
        return " ".join(filter(None, (self.movement, self.name)))


@dataclass(frozen=True)
class OutgoingScore:
    """一份總譜

    Attributes:
        movement_id: 哪個樂章的；整首為空字串
        md5: 譜的內容；沒有總譜時為空字串
        movement: 哪個樂章（「Ⅰ」）；這首只有一處樂器表時為空字串
    """
    movement_id: str
    md5: str = ""
    movement: str = ""


class About(NamedTuple):
    """曲目本身寫的：曲名、作曲家（沒填時為空字串）與時長（分鐘；沒填時為 None）"""
    title: str
    composer: str = ""
    minutes: Optional[float] = None

    def unlike(self, other: "About") -> Tuple[str, ...]:
        """跟 other 哪幾欄不同（_fields 裡的名稱）"""
        return tuple(name for name in self._fields if getattr(self, name) != getattr(other, name))


@dataclass(frozen=True)
class PieceContents:
    """一首（或一個樂章）在一場要發的全部，某一刻的

    Attributes:
        performance_id: 演出紀錄的編號
        title: 華夏上的曲名：「望春風」「春天 Ⅳ 水鄉綠野」
        composer: 作曲家；沒填時為空字串
        minutes: 時長（分鐘）；沒填時為 None
        ensemble: 大團或絲竹
        voices: 這場要用的聲部，依總譜的順序；不用的不在裡面
        scores: 總譜，一處樂器表一份
        repeated: 重名的聲部，華夏上分不出來
        edition_id: 是哪個版本的；發之前刪掉的話就不發
    """
    performance_id: str
    title: str
    composer: str = ""
    minutes: Optional[float] = None
    ensemble: HuaXiaEnsemble = HuaXiaEnsemble.TUTTI
    voices: Tuple[OutgoingVoice, ...] = ()
    scores: Tuple[OutgoingScore, ...] = ()
    repeated: Tuple[str, ...] = ()
    edition_id: str = ""

    @property
    def about(self) -> About:
        """曲名、作曲家與時長"""
        return About(self.title, self.composer, self.minutes)

    @property
    def copies(self) -> List[str]:
        """要發的每一份譜的內容，連同總譜；同樣內容的各算一份"""
        return [each.md5 for each in (*self.scores, *self.voices) if each.md5]

    @property
    def lacking(self) -> List[str]:
        """缺譜的是哪幾個聲部；總譜是空字串"""
        return [
            *(each.movement for each in self.scores if not each.md5), *(each.full_name for each in self.voices if not each.md5),
        ]


@dataclass(frozen=True)
class SentVoice:
    """上次發的一個聲部

    Attributes:
        name: 那時叫什麼
        count: 那時幾個人，HuaXia 的記法；沒填的是空字串
        section: 那時的聲部組
        mark: 那時的譜（mark_of）；那時缺譜的是空字串
        kept: 那時人選了留華夏上的人數，是幾個人；照泠靈的是空字串
    """
    name: str
    count: str = ""
    section: str = ""
    mark: str = ""
    kept: str = ""


@dataclass(frozen=True)
class LastPublished:
    """一首在一場上次發的

    Attributes:
        at: 什麼時候發的（ISO 8601，帶時區）
        voices: 分譜的編號 → 那個聲部
        scores: 樂章的編號（整首為空字串）→ 總譜；沒有總譜的不在裡面
        unused: 那時不用、人選了留華夏上的人數的聲部（分譜的編號）→ 是幾個人
        about: 那時的曲名、作曲家與時長；以前發的沒有記，是 None
    """
    at: str = ""
    voices: Mapping[str, SentVoice] = field(default_factory=dict)
    scores: Mapping[str, str] = field(default_factory=dict)
    unused: Mapping[str, str] = field(default_factory=dict)
    about: Optional[About] = None

    @classmethod
    def of(cls, contents: PieceContents, at: str, kept: Mapping[str, str]) -> "LastPublished":
        """發出去的就是 contents

        Args:
            contents: 按下「發譜」那一刻的內容
            at: 什麼時候
            kept: 人數留著華夏上的聲部（分譜的編號）→ 華夏上是幾個人
        """
        voices = {
            each.part_id: SentVoice(each.name, each.headcount.text(), each.section, mark_of(each.md5), kept.get(each.part_id, ""))
            for each in contents.voices
        }
        scores = {each.movement_id: mark_of(each.md5) for each in contents.scores if each.md5}
        return cls(at, voices, scores, {part_id: count for part_id, count in kept.items() if part_id not in voices}, contents.about)

    def matches(self, voices: Sequence[OutgoingVoice], written: Callable[[str], str] = str) -> Dict[str, str]:
        """刪掉之後又加了同名的聲部，還是同一個：那時的分譜編號 → 現在的

        Args:
            voices: 現在要發的聲部
            written: 那時的聲部名稱 → 現在怎麼寫
        """
        ids = {voice.part_id for voice in voices}
        free, moved = {part_id: written(each.name) for part_id, each in self.voices.items() if part_id not in ids}, {}
        for voice in voices if free else ():
            old = next((part_id for part_id, name in free.items() if same_voice(name, voice.name)), None)
            if old is not None and voice.part_id not in self.voices:
                moved[old] = voice.part_id
                del free[old]
        return moved

    def matched(self, voices: Sequence[OutgoingVoice], written: Callable[[str], str] = str) -> "LastPublished":
        """同樣的內容，刪掉之後又加了同名的聲部換成現在的編號；參數同 matches"""
        return self.moved(self.matches(voices, written))

    def to_cell(self) -> str:
        """寫進演出紀錄的 published 欄；後面空白的不寫，一格放得下幾百個聲部"""
        voices = {
            part_id: _trimmed([each.name, each.count, each.section, each.mark, each.kept]) for part_id, each in self.voices.items()
        }
        cell = {"at": self.at, "voices": voices, "scores": self.scores}
        cell.update({key: value for key, value in (("unused", self.unused), ("about", self.about)) if value})
        return json.dumps(cell, ensure_ascii=False, separators=(",", ":"))

    def moved(self, moved: Mapping[str, str]) -> "LastPublished":
        """同樣的內容，分譜與樂章換成另一個編號（原本的 → 換成哪一個）：兩首併成一首時"""
        return replace(
            self, voices={moved.get(part_id, part_id): voice for part_id, voice in self.voices.items()},
            scores={moved.get(movement_id, movement_id): mark for movement_id, mark in self.scores.items()},
            unused={moved.get(part_id, part_id): count for part_id, count in self.unused.items()},
        )

    @classmethod
    def from_cell(cls, cell: str) -> Optional["LastPublished"]:
        """讀回來；沒有發過，或看不懂（人在試算表上改過）時為 None"""
        try:
            data = json.loads(cell)
            voices = {str(part_id): SentVoice(*map(_text, listed)) for part_id, listed in data["voices"].items()}
            scores, unused = ({str(key): _text(mark) for key, mark in each.items()} for each in (data["scores"], data.get("unused", {})))
            return cls(_text(data["at"]), voices, scores, unused, _about(data["about"]) if "about" in data else None)
        except (ValueError, TypeError, KeyError, AttributeError):
            return None


class Change(Enum):
    """跟上次發的差在哪裡；值是寫的先後"""
    LOST = 0       # 上次發的還一樣，華夏上卻沒有了（services/publish_plan.py 的 lost_there）；可能是幹部刻意拿掉的
    ABOUT = 1      # 改了曲名、作曲家或時長；名稱是 About 的哪幾欄，不是聲部
    REPLACED = 2   # 換了譜
    ADDED = 3      # 上次缺譜，現在有了
    TAKEN = 4      # 上次有譜，現在沒有
    COUNT = 5      # 改了人數
    MORE = 6       # 上次沒有這個聲部
    UNUSED = 7     # 這場不用了，或從樂器表刪掉了


@dataclass(frozen=True)
class Difference:
    """跟上次發的差在哪裡

    Attributes:
        is_first: 還沒發過
        changes: 哪一種 → 哪幾個聲部，依總譜的順序；總譜是空字串，好幾個樂章時寫是哪個樂章
    """
    is_first: bool
    changes: Mapping[Change, Tuple[str, ...]] = field(default_factory=dict)

    @property
    def is_same(self) -> bool:
        """跟上次發的一樣"""
        return not self.is_first and not self.changes

    @property
    def is_ours(self) -> bool:
        """泠靈這邊有要發的；只是華夏上不見了的不算，補不補由人決定"""
        return self.is_first or any(change is not Change.LOST for change in self.changes)


class PublishState(Enum):
    """曲目單上一首發了沒有"""
    UNSENT = "unsent"
    SENT = "sent"
    CHANGED = "changed"  # 發過，之後又改了


def difference(now: PieceContents, last: Optional[LastPublished], written: Callable[[str], str] = str) -> Difference:
    """現在要發的跟上次發的差在哪裡；聲部以分譜的編號認，改了名稱、換了聲部名稱的語言都不算

    Args:
        now: 現在要發的
        last: 上次發的；還沒發過時為 None
        written: 上次發的時候的聲部名稱 → 現在怎麼寫：不用了的那幾個要用
    """
    if last is None:
        return Difference(True)
    last = last.matched(now.voices, written)
    found: Dict[Change, List[str]] = {}

    def note(change: Change, name: str) -> None:
        """記一處；同名的（各樂章的同一個聲部）只寫一次"""
        listed = found.setdefault(change, [])
        if name not in listed:
            listed.append(name)
    for name in now.about.unlike(last.about) if last.about else ():
        note(Change.ABOUT, name)
    for score in now.scores:
        _compare_copies(last.scores.get(score.movement_id, ""), mark_of(score.md5), score.movement, note)
    for movement_id in last.scores.keys() - {score.movement_id for score in now.scores}:
        note(Change.TAKEN, "")
    for voice in now.voices:
        before = last.voices.get(voice.part_id)
        if before is None:
            note(Change.MORE, voice.full_name)
            continue
        _compare_copies(before.mark, mark_of(voice.md5), voice.full_name, note)
        if before.count != voice.headcount.text():
            note(Change.COUNT, voice.full_name)
    used = {voice.part_id for voice in now.voices}
    for part_id, before in last.voices.items():
        if part_id not in used:
            note(Change.UNUSED, written(before.name))
    return Difference(False, {change: tuple(found[change]) for change in Change if change in found})


def _compare_copies(before: str, now: str, name: str, note: Any) -> None:
    """一份譜跟上次的比，不同的記下來"""
    if before != now:
        note(Change.ADDED if not before else Change.TAKEN if not now else Change.REPLACED, name)


def later(one: str, other: str) -> str:
    """兩台電腦都發過同一首時，published 留哪一格：後發的那一份才是華夏上現在的；有一邊是空白的留另一邊

    Args:
        one: 一邊的 published
        other: 另一邊的
    """
    first, second = _sent_at(one), _sent_at(other)
    if first is None or second is None:
        return other if first is None else one
    return max((first, one), (second, other))[1]


def _sent_at(cell: str) -> Optional[float]:
    """published 的一格是什麼時候發的（秒）；空白、看不懂時為 None"""
    last = LastPublished.from_cell(cell)
    try:
        return datetime.fromisoformat(last.at).timestamp() if last is not None else None
    except ValueError:
        return None


def mark_of(md5: str) -> str:
    """一份譜的記號；沒有譜的是空字串"""
    return md5[:_MARK_LENGTH]


def _trimmed(cells: List[str]) -> List[str]:
    """去掉後面空白的"""
    while cells and not cells[-1]:
        cells = cells[:-1]
    return cells


def _about(cells: Any) -> About:
    """讀回曲名、作曲家與時長

    Raises:
        TypeError: 不是 to_cell 寫的樣子
    """
    title, composer, minutes = cells
    return About(_text(title), _text(composer), None if minutes is None else float(minutes))


def _text(value: Any) -> str:
    """一定要是文字

    Raises:
        TypeError: 不是文字
    """
    if not isinstance(value, str):
        raise TypeError(value)
    return value
