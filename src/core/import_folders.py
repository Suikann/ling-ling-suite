# -*- coding: utf-8 -*-
"""
一起放進來的資料夾各是哪一首：從資料夾名稱分，不看檔案裡面（規格 #155 的〈匯入〉）

    - 一個有 PDF 的資料夾是一首；壓縮檔等於資料夾；散的 PDF 合成一首
    - 名稱只有「總譜」「分譜」「PDF」、聲部組（「吹管」「吹管組」）或樂器的子資料夾併到上一層；「望春風總譜」與「望春風分譜」是同一首
    - 名稱看得出是樂章的子資料夾是同一套（core/movement_guess.py），上一層的名稱是整套的曲名。照季節、月份分的不是：裡面的檔名寫著不同的
      曲名，或底下還有一層資料夾；檔名寫著不同曲名的各是一首。寫的是整套的曲名、或就是這個樂章的，算同一個

使用範例：
    found = [FoundFile("/u/四季/春/梆笛.pdf", ("四季", "春")), FoundFile("/u/四季/夏/梆笛.pdf", ("四季", "夏"))]
    suite, = folder_batches(found, "u")
    suite.title, suite.are_movements                       # ("四季", True)
    [group.movement.text for group in suite.groups]        # ["Ⅰ 春", "Ⅱ 夏"]
"""
import os
import re
from dataclasses import dataclass, field, replace
from typing import Dict, Iterator, List, Optional, Sequence, Tuple

from core.constants import OrchestraType
from core.import_guess import Knows, folder_title, holds_score, says_which_scores, split_form, title_in_name
from core.movement_guess import (
    MovementName, Suite, is_by_time, is_same_time, matching_movements, movement_from, movement_order, suite_of, without_title,
)
from core.paths import name_key
from core.score_order import is_instrument, section_names

# 整個名稱就是聲部組：吹管、吹管樂、吹管組、弦樂聲部
_SECTION = re.compile(rf"""(?:{"|".join(
    sorted({name.removesuffix("樂") for orchestra in OrchestraType for name in section_names(orchestra)})
)})(?:樂器?)?(?:組|聲?部)?""")
# 只說裡面是哪一種檔的
_KINDS_OF_FILE = ("pdf", "pdf檔", "pdf檔案", "樂譜")
# 系統自己放在資料夾裡的檔，不是使用者的，不算略過；macOS 壓縮時另外放一份的資料夾、Windows 磁碟的資源回收筒也是
_BY_SYSTEM = ("thumbs.db", "desktop.ini", "__macosx", "$recycle.bin", "system volume information")


def name_order(name: str) -> List[Tuple[bool, int, str]]:
    """資料夾名稱的排序鍵：數字與其他的字分開比，數字照大小、在前，「2」在「10」前面"""
    parts = [words for words in re.split(r"(\d+)", name) if words]
    return [(False, int(words), "") if words.isdecimal() else (True, 0, name_key(words)) for words in parts]


def is_by_system(levels: Sequence[str]) -> bool:
    """系統自己放的：隱藏檔（.DS_Store、._望春風.pdf）、縮圖快取，與放在這種資料夾裡的

    Args:
        levels: 一層層資料夾的名稱，最後是檔名
    """
    return levels[-1].startswith(".") or any(name_key(level) in _BY_SYSTEM for level in levels)


@dataclass(frozen=True)
class FoundFile:
    """一份 PDF

    Attributes:
        path: 在這台電腦的哪裡
        folders: 放在哪一層層資料夾裡，從使用者放進來的那一個算起；散的檔是空的
        origin: 使用者看得到的來源，認得出是不是同一份；壓縮檔裡的跟 path 不同，省略時就是 path
        within: 同 folders，分成一首一首之後還是從頭算起；folder_batches 填
    """
    path: str
    folders: Tuple[str, ...] = ()
    origin: str = ""
    within: Tuple[str, ...] = ()


@dataclass(frozen=True)
class FolderGroup:
    """一首，或一套裡的一個樂章

    Attributes:
        title: 資料夾寫的曲名；一套裡的樂章是當成各自一首時的曲名
        files: 裡面的 PDF；folders 只剩這一首底下的
        movement: 資料夾寫的是哪個樂章；看不出來時整個是樂章名稱
    """
    title: str
    files: Tuple[FoundFile, ...]
    movement: MovementName = MovementName()

    @property
    def scores(self) -> List[int]:
        """哪幾份放在「總譜」資料夾裡"""
        return [place for place, file in enumerate(self.files) if any(holds_score(folder) for folder in file.folders)]


@dataclass(frozen=True)
class FolderBatch:
    """放在同一層的幾首

    Attributes:
        title: 上一層資料夾寫的曲名：這幾首是同一套的樂章時就是它
        groups: 每一首；看得出是同一套時依樂章的先後
        are_movements: 從名稱就看得出是同一套
    """
    title: str
    groups: Tuple[FolderGroup, ...]
    are_movements: bool = False


@dataclass
class _Folder:
    """一層資料夾：名稱、直接放在裡面的（連同併上來的子資料夾裡的）、底下的資料夾"""
    name: str
    files: List[FoundFile] = field(default_factory=list)
    folders: Dict[str, "_Folder"] = field(default_factory=dict)

    @property
    def title(self) -> str:
        """名稱寫的曲名"""
        return folder_title(self.name) or self.name

    @property
    def in_order(self) -> List["_Folder"]:
        """底下的資料夾，照名稱（name_order）"""
        return sorted(self.folders.values(), key=lambda folder: name_order(folder.name))

    def everything(self) -> Iterator[FoundFile]:
        """裡面全部的檔，連同每一層底下的"""
        yield from self.files
        for name, folder in self.folders.items():
            for file in folder.everything():
                yield replace(file, folders=(name, *file.folders))


def folder_batches(files: Sequence[FoundFile], above: str, knows: Knows = is_instrument) -> List[FolderBatch]:
    """把一起放進來的檔分成一首一首，同一層的在一起

    Args:
        files: 每一份 PDF
        above: 放進來的東西原本在哪個資料夾裡（名稱）；散的檔、只放進「分譜」資料夾時拿它當曲名
        knows: 一段字整個是不是一種樂器（core/instrument_book.py 的 knows）
    """
    top = _Folder(above)
    for file in files:
        folder, merged = top, []
        for name in file.folders:
            title = _title_of(name, knows)
            if title:
                folder = folder.folders.setdefault(title, _Folder(title))
            if title != name:
                merged.append(name)
        folder.files.append(replace(file, folders=tuple(merged), within=file.folders))
    whole = () if _suite_in(top, knows) or not top.files else (FolderBatch(top.title, (FolderGroup(top.title, tuple(top.files)),)),)
    return [*whole, *_batches_under(top, knows)]


def _title_of(name: str, knows: Knows) -> str:
    """這一層資料夾分出哪一首；併到上一層的是空字串"""
    title = folder_title(name)
    if _SECTION.fullmatch(title) or knows(name) or name_key(title) in _KINDS_OF_FILE:
        return ""
    return title if says_which_scores(name) else name


def _suite_in(folder: _Folder, knows: Knows) -> Optional[Suite]:
    """底下的資料夾（in_order 的先後）是同一套的樂章時是哪一套；不是時為 None"""
    suite = suite_of([each.name for each in folder.in_order], folder.title)
    if suite is None or suite.is_numbered:
        return suite
    return None if any(each.folders or len(_by_title(each, suite.title, knows)) > 1 for each in folder.in_order) else suite


def _by_title(folder: _Folder, above: str, knows: Knows) -> Dict[str, List[FoundFile]]:
    """照季節、月份取名的一個資料夾，照檔名寫的曲名分開：曲名 → 哪幾份；沒有寫曲名的、寫的其實是同一個的（一個是另一個的開頭），全部在一起

    Args:
        folder: 哪一個資料夾；檔名寫的就是它（「春之晨」放在「春」裡），或整套的曲名的，都算它自己的
        above: 上一層寫的曲名
        knows: 同 folder_batches
    """
    whole, _form = split_form(above)

    def title_of(file: FoundFile) -> str:
        """一份檔寫的曲名；是這個資料夾自己的就是資料夾的名稱"""
        title = title_in_name(os.path.basename(file.path), knows)
        is_own = title and (split_form(title)[0] == whole or is_same_time(without_title(title, whole), folder.name))
        return folder.name if is_own else title
    titles = [title_of(file) for file in folder.files]
    found = [title for title in dict.fromkeys(titles) if title]
    others = [title for title in found if title != folder.name]
    if len(found) < 2 or any(a != b and b.startswith(a) for a in others for b in others):
        return {"": folder.files}
    groups: Dict[str, List[FoundFile]] = {title: [] for title in found}
    for file, title in zip(folder.files, titles):
        groups[title or found[0]].append(file)
    return groups


def _batches_under(folder: _Folder, knows: Knows) -> List[FolderBatch]:
    """一層資料夾底下的每一首；是一套時連同直接放在這一層的，那是整首的譜"""
    suite = _suite_in(folder, knows)
    if suite is not None:
        return [_as_batch(folder, suite)]
    pieces = [
        FolderGroup(title or each.title, tuple(files), movement_from(each.name) if not title else MovementName())
        for each in folder.in_order if each.files and _suite_in(each, knows) is None
        # 「三月」裡面放著好幾首的，檔名寫的曲名各是一首
        for title, files in (_by_title(each, folder.title, knows) if is_by_time(each.name) else {"": each.files}).items()
    ]
    deeper = [batch for each in folder.in_order for batch in _batches_under(each, knows)]
    return [*([FolderBatch(folder.title, tuple(pieces))] if pieces else []), *deeper]


def _as_batch(folder: _Folder, suite: Suite) -> FolderBatch:
    """一套：整首的在前，樂章照先後；「總譜/春.pdf」「四季-春-總譜.pdf」這種分開放的，歸到檔名說的那個樂章"""
    folders, movements, (title, _form) = folder.in_order, suite.movements, split_form(suite.title)
    files, whole = [list(each.everything()) for each in folders], []
    for file in folder.files:
        stem = without_title(without_title(folder_title(os.path.splitext(os.path.basename(file.path))[0]), suite.title), title)
        place, = matching_movements([movement_from(stem)], movements)
        (whole if place is None else files[place]).append(file)
    groups = [FolderGroup(folders[place].title, tuple(files[place]), movements[place]) for place in movement_order(movements)]
    return FolderBatch(suite.title, (*([FolderGroup(suite.title, tuple(whole))] if whole else []), *groups), True)
