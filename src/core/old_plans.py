# -*- coding: utf-8 -*-
"""
搬舊的譜庫：資料夾裡有哪幾首，還沒打開來看，只從資料夾與檔名就知道的

哪幾份是一首、哪幾個是同一套的樂章照 core/import_folders.py，跟匯入一首是同一套；這裡多看的是整個資料夾才看得出來的：

    - 同一首的好幾個版本：「望春風/舊版」「望春風(修訂)」「望春風 2019」曲名都是望春風，記下各是哪一個版本
    - 可能是同一套的樂章、只是看不出來的（FolderBatch.doubtful），放在一起當一列，看的時候才能說是不是同一套

使用範例：
    plans = planned(folder_batches(files, "u"))
    [(plan.wanted.title, plan.version, plan.is_sure) for plan in plans]     # [("望春風", "舊版", True), ("望春風", "新版", True)]
"""
import os
import re
from dataclasses import dataclass, replace
from enum import Enum
from typing import Dict, FrozenSet, Iterator, List, Optional, Sequence, Tuple

from core.catalog_namesakes import Wanted
from core.folder_roles import split_copy, split_version
from core.import_draft import ImportBatch, ImportDraft, ScoreFile
from core.import_folders import FolderBatch, is_merged, name_order
from core.import_guess import Knows, folder_title, names_only_a_voice, split_form
from core.instrument_book import InstrumentBook
from core.loose_words import loose_key
from core.movement_guess import movement_from, movement_order
from core.voice_names import voice_key

# 資料夾裡直接放著一首的檔，底下又有別的資料夾時，最多幾個還可能是同一首的（「望春風/參考」）；再多就是放很多首的資料夾
_MOST_INSIDE = 3
# 曲名後面的括號，多半是作曲家或說明
_LAST_BRACKET = re.compile(r"(?<=.)\s*[（(\[【][^（()）\[\]【】]*[）)\]】]$")
# 曲名最短幾個字，才跟別首比像不像
_SHORTEST_NEAR = 2


class Beside(Enum):
    """跟別首的檔放在同一個資料夾裡"""
    ROUND = "round"    # 資料夾裡還有別首
    INSIDE = "inside"  # 放在別首的資料夾裡


@dataclass(frozen=True)
class Plan:
    """資料夾裡的一首，還沒打開來看

    Attributes:
        key: 認得出是哪一首；同一個資料夾裡每一首都不同
        batch: 有哪些檔；一整套的樂章在一起，不確定是不是同一套的也是
        wanted: 是哪一首，從名稱猜的
        place: 放在哪一層層資料夾裡，從選的那一個算起
        beside: 跟別首的檔放在同一個資料夾裡；沒有時為 None
        other: beside 說的那一首
        voices: 每個樂章的檔名寫的聲部，不分第幾部（instrument_of）
        version: 是哪一個版本，照資料夾寫的；沒有說時為空字串
        is_sure: 是一首還是一套，從名稱就確定
        is_from_top: 曲名是從選的那個資料夾來的，多半不是曲名
        near: 資料夾裡曲名差一點的另一首；沒有時為空字串
    """
    key: str
    batch: FolderBatch
    wanted: Wanted
    place: Tuple[str, ...]
    beside: Optional[Beside] = None
    other: str = ""
    voices: Tuple[FrozenSet[str], ...] = ()
    version: str = ""
    is_sure: bool = True
    is_from_top: bool = False
    near: str = ""

    @property
    def title(self) -> str:
        """曲名，連著體裁"""
        return self.wanted.title + self.wanted.form


def planned(batches: Sequence[FolderBatch], book: Optional[InstrumentBook] = None) -> List[Plan]:
    """把資料夾裡找到的分成一首一首讀，照放在哪裡的先後；一整套的樂章算一首（ImportBatch 認的），其他的一個資料夾一首

    Args:
        batches: core/import_folders.py 的 folder_batches 分好的
        book: 譜庫的樂器對照；省略時是內建的
    """
    plans = []
    for batch in batches:
        for one, drafts, is_sure in _units(batch, book):
            files = [file for group in one.groups for file in group.files]
            plans.append(Plan(
                files[0].origin or files[0].path, one, drafts[0].wanted, _place_of(one),
                voices=tuple(frozenset(instrument_of(file.voice) for file in each.parts if file.certain) for each in drafts),
                version=drafts[0].about.choice.name, is_sure=is_sure,
                is_from_top=any(file.within and _is_title_of(drafts[0], file.within[0]) for file in files),
            ))
    plans.sort(key=lambda plan: [name_order(name) for name in plan.place])
    plans = _with_versions(plans)
    direct = {plan.place: plan for plan in plans if any(file.within == plan.place for group in plan.batch.groups for file in group.files)}
    knows = (book or InstrumentBook()).knows
    return [replace(plan, near=_near(plan, plans), **_beside(plan, plans, direct, knows)) for plan in plans]


def instrument_of(voice: str) -> str:
    """比對聲部用的寫法，不分第幾部：「新笛 I」與「新笛 II」一樣；voice 是存進譜庫的寫法"""
    return voice_key(voice)[0]


def title_key(title: str) -> str:
    """資料夾裡的曲名比對用的寫法：不看標點、大小寫、全形半形、體裁與後面的括號，「四季」「《四季》」「四季組曲」「四季（盧亮輝）」一樣"""
    return loose_key(split_form(_LAST_BRACKET.sub("", title.strip()) or title)[0])


def _units(batch: FolderBatch, book: Optional[InstrumentBook]) -> Iterator[Tuple[FolderBatch, Sequence[ImportDraft], bool]]:
    """同一層的這一批要當成哪幾首讀：（哪些檔，只看名稱猜好的，確定不確定）；參數同 planned"""
    rough = ImportBatch.read(batch, lambda file: ScoreFile(file.path, 1), book)
    if rough.is_suite:
        yield batch, rough.drafts, batch.are_movements and not batch.doubtful
        return
    if batch.doubtful:
        groups = [batch.groups[place] for place in batch.doubtful]
        groups = [groups[place] for place in movement_order([group.movement for group in groups])]
        together = FolderBatch(batch.title, tuple(groups), True, batch.doubtful)
        yield together, ImportBatch.read(together, lambda file: ScoreFile(file.path, 1), book).drafts, False
    for place, (group, draft) in enumerate(zip(batch.groups, rough.drafts)):
        if place not in batch.doubtful:
            yield FolderBatch(batch.title, (group,)), [draft], True


def _is_title_of(draft: ImportDraft, top: str) -> bool:
    """曲名就是選的那個資料夾的名稱"""
    return title_key(draft.wanted.title + draft.wanted.form) == title_key(folder_title(top) or top)


def _with_versions(plans: Sequence[Plan]) -> List[Plan]:
    """曲名後面連著版本、資料夾裡又有同一首的（「望春風」「望春風(修訂)」），曲名去掉版本，另外記著是哪一個"""
    titles = {title_key(plan.title) for plan in plans}
    split = [plan.version and (plan.title, "") or split_version(plan.title) for plan in plans]
    bases: Dict[str, int] = {}
    for title, version in split:
        bases[title_key(title)] = bases.get(title_key(title), 0) + 1
    found = []
    for plan, (title, version) in zip(plans, split):
        if not version:
            title, version = split_copy(plan.title)  # 「練習曲 1」「練習曲 2」是兩首，另外有「練習曲」才是同一首放了兩次
            version = version if title_key(title) in titles else ""
        elif bases[title_key(title)] < 2:
            version = ""
        title, form = split_form(title) if plan.batch.are_movements else (title, "")
        found.append(replace(plan, wanted=replace(plan.wanted, title=title, form=form), version=version) if version else plan)
    return found


def _near(plan: Plan, plans: Sequence[Plan]) -> str:
    """資料夾裡曲名差一點的另一首：一個是另一個的開頭，「春天」與「春天的故事」；「月夜」與「春江花月夜」不像"""
    key = title_key(plan.title)
    return next((
        other.title for other in plans
        if min(len(key), len(title_key(other.title))) >= _SHORTEST_NEAR and key != title_key(other.title)
        and (title_key(other.title).startswith(key) or key.startswith(title_key(other.title)))
    ), "")


def _beside(plan: Plan, plans: Sequence[Plan], direct: Dict[Tuple[str, ...], Plan], knows: Knows) -> dict:
    """跟哪一首的檔放在同一個資料夾裡（Plan 的 beside 與 other）；同名的另外說

    Args:
        plan: 哪一首
        plans: 全部的
        direct: 直接放在那一層的檔是哪一首的
        knows: 一段字整個是不是一種樂器
    """
    whole = plan.place
    while len(whole) > 1 and is_merged(whole[-1], knows):
        whole = whole[:-1]
    voice = next((
        each.title for each in plans
        if each is not plan and each.place[:len(whole)] == whole and len(each.place) > len(whole) and names_only_a_voice(each.title, knows)
    ), "")
    if voice and len(whole) > 1:  # 「月夜/笛/梆笛」的「笛」多半是月夜的，先放了月夜會少一份
        return {"beside": Beside.ROUND, "other": voice}
    if direct.get(plan.place) is plan:
        under = [
            each for each in plans if len(each.place) > len(plan.place) and each.place[:len(plan.place)] == plan.place
            and each.wanted.title != plan.wanted.title
        ]
        if under:
            return {"beside": Beside.ROUND, "other": under[0].title}
    for level in range(len(plan.place) - 1, 1, -1):
        above = direct.get(plan.place[:level])
        if above is not None and above.wanted.title != plan.wanted.title:
            if sum(each.place[:level] == above.place for each in plans) <= _MOST_INSIDE + 1:
                return {"beside": Beside.INSIDE, "other": above.title}
    return {}


def _place_of(batch: FolderBatch) -> Tuple[str, ...]:
    """都在哪一層資料夾底下；一套只有一個樂章時不連樂章的資料夾"""
    place = tuple(os.path.commonprefix([file.within for group in batch.groups for file in group.files]))
    is_movement = batch.are_movements and len(batch.groups) == 1 and place and movement_from(place[-1]) == batch.groups[0].movement
    return place[:-1] if is_movement else place
