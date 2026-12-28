# -*- coding: utf-8 -*-
"""
一起放進來的資料夾各是哪一首：從資料夾名稱分，不看檔案裡面（規格 #155 的〈匯入〉）

    - 一個有 PDF 的資料夾是一首；壓縮檔等於資料夾；散的 PDF 合成一首
    - 名稱只有「總譜」「分譜」「PDF」、聲部組（「吹管」「吹管組」）或樂器的子資料夾併到上一層；「望春風總譜」與「望春風分譜」是同一首
    - 名稱看得出是樂章的子資料夾是同一套（core/movement_guess.py），上一層的名稱是整套的曲名。照季節、月份分的不是：裡面的檔名寫著不同的
      曲名，或底下還有一層資料夾；檔名寫著不同曲名的各是一首。寫的是整套的曲名、或就是這個樂章的，算同一個
    - 沒有分資料夾、樂章寫在檔名裡的（「四季-第一樂章-二胡」）也是同一套
    - 名稱是在說哪一個版本的（「舊版」「D 調」，core/folder_roles.py）不是曲名也不是樂章：是上一層那一首的另一個版本
    - 「總譜」資料夾裡放著好幾首的總譜時，檔名跟旁邊哪一首的資料夾一樣，就是那一首的；沒有對到的各是一首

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

from core.catalog_display import text_key
from core.constants import OrchestraType
from core.folder_roles import is_a_name, is_occasion, is_version
from core.import_guess import Knows, folder_title, holds_score, says_which_scores, split_form, title_in_name
from core.movement_guess import (
    InName, MovementName, Suite, has_several, is_by_time, is_same_time, matching_movements, movement_from, movement_in_name, movement_order, places_of,
    suite_of, without_title,
)
from core.paths import name_key
from core.score_order import is_instrument, section_names

# 整個名稱就是聲部組：吹管、吹管樂、吹管組、弦樂聲部
_SECTION = re.compile(rf"""(?:{"|".join(
    sorted({name.removesuffix("樂") for orchestra in OrchestraType for name in section_names(orchestra)})
)})(?:樂器?)?(?:組|聲?部)?""")
# 只說裡面是哪一種檔的
_KINDS_OF_FILE = ("pdf", "pdf檔", "pdf檔案", "樂譜")
# 照時間、五音取名的寫法（places_of）；一首最多幾個樂章，再多的編號是節目單、櫃子的先後
_TIMES, _MOST_MOVEMENTS = ("month", "season", "tone"), 8
# 曲名說了有好幾個樂章時，底下最多幾個還當成它的樂章；再多就是放同一類曲子的
_MOST_NAMED = 12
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
        named: 猜的時候當成檔名叫什麼：樂章寫在檔名裡的已經拿掉；省略時就是檔名
    """
    path: str
    folders: Tuple[str, ...] = ()
    origin: str = ""
    within: Tuple[str, ...] = ()
    named: str = ""

    @property
    def stem(self) -> str:
        """檔名，不含副檔名"""
        return os.path.splitext(os.path.basename(self.path))[0]


@dataclass(frozen=True)
class FolderGroup:
    """一首，或一套裡的一個樂章

    Attributes:
        title: 資料夾寫的曲名；一套裡的樂章是當成各自一首時的曲名
        files: 裡面的 PDF；folders 只剩這一首底下的
        movement: 資料夾寫的是哪個樂章；看不出來時整個是樂章名稱
        version: 是哪一個版本，照資料夾寫的（「舊版」）；沒有說時為空字串
    """
    title: str
    files: Tuple[FoundFile, ...]
    movement: MovementName = MovementName()
    version: str = ""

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
        doubtful: 哪幾首不確定是不是同一套的樂章，在 groups 的第幾個：先照 are_movements 放，要讓人看一下
    """
    title: str
    groups: Tuple[FolderGroup, ...]
    are_movements: bool = False
    doubtful: Tuple[int, ...] = ()


@dataclass
class _Folder:
    """一層資料夾

    Attributes:
        name: 名稱
        knows: 一段字整個是不是一種樂器（folder_batches）
        above: 上一層；最外面的是 None
        path: 從使用者放進來的那一個算起，在哪裡（FoundFile.within）
        files: 直接放在裡面的，連同併上來的子資料夾裡的
        folders: 底下的資料夾
    """
    name: str
    knows: Knows
    above: Optional["_Folder"] = None
    path: Tuple[str, ...] = ()
    files: List[FoundFile] = field(default_factory=list)
    folders: Dict[str, "_Folder"] = field(default_factory=dict)

    @property
    def version(self) -> str:
        """名稱說的是上一層那一首的哪一個版本；不是時為空字串"""
        return self.name if self.above is not None and is_version(self.name) and is_a_name(self.above.title) else ""

    @property
    def title(self) -> str:
        """名稱寫的曲名；名稱是在說哪一個版本時是上一層的"""
        return self.above.title if self.version else folder_title(self.name) or self.name

    @property
    def in_order(self) -> List["_Folder"]:
        """底下的資料夾，照名稱（name_order）"""
        return sorted(self.folders.values(), key=lambda folder: name_order(folder.name))

    @property
    def pieces(self) -> List["_Folder"]:
        """底下的資料夾，不連說是哪一個版本的"""
        return [each for each in self.in_order if not each.version]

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
    top = _Folder(above, knows)
    for file in files:
        folder, merged = top, []
        for place, name in enumerate(file.folders, start=1):
            title = _title_of(name, knows)
            if title:
                folder = folder.folders.setdefault(title, _Folder(title, knows, folder, file.folders[:place]))
            if title != name:
                merged.append(name)
        folder.files.append(replace(file, folders=tuple(merged), within=file.folders))
    _hand_down(top)
    return [*(_batches_of(top) if _suite_in(top) is None else []), *_batches_under(top)]


def _title_of(name: str, knows: Knows) -> str:
    """這一層資料夾分出哪一首；併到上一層的是空字串"""
    title = folder_title(name)
    if _SECTION.fullmatch(title) or knows(name) or name_key(title) in _KINDS_OF_FILE:
        return ""
    return title if says_which_scores(name) else name


def is_merged(name: str, knows: Knows = is_instrument) -> bool:
    """這種名稱的子資料夾（「總譜」「吹管組」「PDF」）裡的，就是上一層那一首的；knows 同 folder_batches"""
    return not _title_of(name, knows)


def _suite_in(folder: _Folder) -> Optional[Suite]:
    """底下的資料夾（pieces 的先後）是同一套的樂章時是哪一套；不是時為 None"""
    above = folder.name if is_occasion(folder.name) else folder.title  # 「2019/3月」的 2019 是哪一年
    suite = suite_of([each.name for each in folder.pieces], above)
    if suite is None or suite.is_numbered:
        return suite
    return None if any(each.folders or len(_by_title(each, suite.title)) > 1 for each in folder.pieces) else suite


def _by_title(folder: _Folder, above: str) -> Dict[str, List[FoundFile]]:
    """照季節、月份取名的一個資料夾，照檔名寫的曲名分開：曲名 → 哪幾份；沒有寫曲名的、寫的其實是同一個的（一個是另一個的開頭），全部在一起

    Args:
        folder: 哪一個資料夾；檔名寫的就是它（「春之晨」放在「春」裡），或整套的曲名的，都算它自己的
        above: 上一層寫的曲名
    """
    whole, _form = split_form(above)

    def title_of(file: FoundFile) -> str:
        """一份檔寫的曲名；是這個資料夾自己的就是資料夾的名稱"""
        title = title_in_name(os.path.basename(file.path), folder.knows)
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


def _batches_under(folder: _Folder) -> List[FolderBatch]:
    """一層資料夾底下的每一首；是一套時連同直接放在這一層的，那是整首的譜"""
    suite = _suite_in(folder)
    if suite is not None:
        versions = [each for each in folder.in_order if each.version]
        return [_as_batch(folder, suite), *(batch for each in versions for batch in (*_batches_of(each), *_batches_under(each)))]
    groups, names, apart = [], [], []
    for each in folder.in_order:
        if not each.files or _suite_in(each) is not None:
            continue
        inside = _suite_in_names(each)
        if inside is not None:
            apart.append(inside)
            continue
        found = _groups_of(each, folder.title)
        groups += found
        names += [each.name if len(found) == 1 and not each.version else ""] * len(found)
    deeper = [batch for each in folder.in_order for batch in _batches_under(each)]
    return [*([FolderBatch(folder.title, tuple(groups), doubtful=_doubtful(names, folder))] if groups else []), *apart, *deeper]


def _batches_of(folder: _Folder) -> List[FolderBatch]:
    """直接放在這一層的檔，自己成一批；沒有時是空的"""
    if not folder.files:
        return []
    inside = _suite_in_names(folder)
    return [inside or FolderBatch(folder.title, tuple(_groups_of(folder, "", is_alone=True)))]


def _groups_of(folder: _Folder, above: str, is_alone: bool = False) -> List[FolderGroup]:
    """直接放在這個資料夾裡的是哪幾首

    Args:
        folder: 哪一個資料夾
        above: 上一層寫的曲名
        is_alone: 不是跟同一層的別首比的：不必看是哪個樂章
    """
    scores = _scores_apart(folder)
    if scores:
        return [FolderGroup(folder_title(file.stem), (file,)) for file in scores]
    # 「三月」裡面放著好幾首的，檔名寫的曲名各是一首
    found = _by_title(folder, above) if not is_alone and is_by_time(folder.name) else {"": folder.files}
    return [FolderGroup(
        title or folder.title, tuple(files), movement_from(folder.name) if not title and not is_alone and not folder.version else MovementName(),
        folder.version,
    ) for title, files in found.items()]


def _hand_down(folder: _Folder) -> None:
    """放在這一層、檔名只寫曲名的（「總譜/望春風.pdf」「望春風總譜.pdf」），跟底下哪一首的資料夾同名就是那一首的；每一層都看。一套的樂章另外對
    （_as_batch）"""
    for each in folder.folders.values():
        _hand_down(each)
    if _suite_in(folder) is not None:
        return
    pieces: Dict[str, List[_Folder]] = {}
    for each in folder.pieces:
        pieces.setdefault(text_key(each.title), []).append(each)
    left = []
    for file in folder.files:
        found = pieces.get(text_key(folder_title(file.stem)), [])
        if len(found) == 1 and (says_which_scores(file.stem) or any(map(says_which_scores, file.folders))):
            found[0].files.append(replace(file, within=found[0].path))
        else:
            left.append(file)
    folder.files[:] = left


def _scores_apart(folder: _Folder) -> List[FoundFile]:
    """「總譜」資料夾裡放著好幾首的總譜，沒有別的：一份是一首。不是時是空的"""
    titles = [text_key(folder_title(file.stem)) for file in folder.files]
    is_apart = all(any(map(holds_score, file.folders)) for file in folder.files) and (len(titles) > 1 or bool(folder.pieces))
    are_titles = all(title and is_a_name(title) and not is_version(title) and not is_by_time(title) for title in titles)
    return folder.files if folder.files and is_apart and are_titles and len(set(titles)) == len(titles) else []


def _suite_in_names(folder: _Folder) -> Optional[FolderBatch]:
    """沒有分資料夾、樂章寫在檔名裡的一套：「四季-第一樂章-二胡」。看不出來時為 None

    沒有寫是哪個樂章的（「四季-總譜」）是整首的。明寫著第幾樂章的才確定；「四季 I 二胡」每一份都這樣寫、不只一個的先當成樂章，要讓人看一下。
    """
    found = [movement_in_name(file.stem, folder.title, folder.knows) for file in folder.files]
    known = [each for each in found if each is not None]
    if not known or not all(each.is_written for each in known) and (len(known) < len(found) or len({each.movement.place for each in known}) < 2):
        return None
    parts: Dict[Optional[int], List[Tuple[FoundFile, Optional[InName]]]] = {}
    for file, each in zip(folder.files, found):
        parts.setdefault(each.movement.place if each else None, []).append((file, each))
    whole = [file for file, _each in parts.pop(None, [])]
    movements = [_named_most([each.movement for _file, each in several]) for several in parts.values()]
    groups = [FolderGroup(movements[place].text, tuple(
        replace(file, named=each.rest + os.path.splitext(file.path)[1]) for file, each in list(parts.values())[place]
    ), movements[place], folder.version) for place in movement_order(movements)]
    is_sure = all(each.is_written for each in known) and len(whole) <= 1 and all(holds_score(file.stem) for file in whole)
    groups = [*([FolderGroup(folder.title, tuple(whole), version=folder.version)] if whole else []), *groups]
    return FolderBatch(folder.title, tuple(groups), True, () if is_sure else tuple(range(len(groups))))


def _named_most(movements: Sequence[MovementName]) -> MovementName:
    """同一個樂章的每一份寫的：有寫名稱的拿它"""
    return next((movement for movement in movements if movement.name), movements[0])


def _doubtful(names: Sequence[str], folder: _Folder) -> Tuple[int, ...]:
    """同一層的這幾首，哪幾首可能是同一套的樂章，只是看不出來（FolderBatch.doubtful）

    Args:
        names: 每一首的資料夾名稱；不必看的（版本、檔名分出來的）是空字串
        folder: 上一層
    """
    if any(names) and folder.pieces and has_several(folder.title) and len(names) <= _MOST_NAMED:
        return tuple(index for index, name in enumerate(names) if name)  # 「黃河大合唱/黃水謠」：樂章只寫名稱
    found = places_of(names)
    written = [index for index, (kind, _place) in enumerate(found) if kind == "numbered"]
    is_inside = folder.above is not None and folder.above.above is not None  # 最外面那一層放的多半不是一首的
    if written:
        others = [index for index, name in enumerate(names) if name and index not in written]
        return tuple(sorted((*written, *others))) if is_inside and len(others) <= len(written) else tuple(written)
    times = [index for index, (kind, _place) in enumerate(found) if kind in _TIMES]
    if len(times) > 1 and not is_occasion(folder.name):
        return tuple(times)
    places = [place for _kind, place in found]
    is_counted = 1 < len(names) <= _MOST_MOVEMENTS and None not in places and sorted(places) == list(range(1, len(places) + 1))
    return tuple(range(len(names))) if is_counted and is_inside and not is_occasion(folder.name) else ()


def _as_batch(folder: _Folder, suite: Suite) -> FolderBatch:
    """一套：整首的在前，樂章照先後；「總譜/春.pdf」「四季-春-總譜.pdf」這種分開放的，歸到檔名說的那個樂章"""
    folders, movements, (title, _form) = folder.pieces, suite.movements, split_form(suite.title)
    files, whole = [list(each.everything()) for each in folders], []
    for file in folder.files:
        stem = without_title(without_title(folder_title(file.stem), suite.title), title)
        place, = matching_movements([movement_from(stem)], movements)
        (whole if place is None else files[place]).append(file)
    groups = [
        FolderGroup(folders[place].title, tuple(files[place]), movements[place], folder.version) for place in movement_order(movements)
    ]
    groups = [*([FolderGroup(suite.title, tuple(whole), version=folder.version)] if whole else []), *groups]
    return FolderBatch(suite.title, tuple(groups), True, () if suite.is_sure else tuple(range(len(groups))))
