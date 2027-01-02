# -*- coding: utf-8 -*-
"""
切譜：從哪一份切、切成了什麼、收下時改譜庫的哪幾列

一份合併譜是分譜工作表的一列，只標 is_combined，沒有聲部名稱，跟其他譜一樣上傳；收下切好的之後那一列就拿掉。切過的留下一筆
Cut：合併譜的內容、切法、每個聲部得到的內容，只在這台電腦、留 30 天（core/catalog_expiry.py）。之後在切出來的任何一份上再切，就接著改當時的
切法；那一份後來換成別的檔的，從它自己切起。

改到一半、還沒收下的是 CutDraft，不在譜庫的內容裡，另外存（services/local_catalog.py）。切法怎麼往下帶在 core/cutting.py。

使用範例：
    origin = origin_of(state.rows, state.cuts, part_id)          # 從哪一份切：內容與上次的切法
    cutting = first_cutting(state.rows, origin, part_id, voices, page_count)
    voices = [voice.part_id for voice in cut_voices(edits, state.rows, draft)]    # 連同切譜時新增的
    take_cut(edits, draft, voices, {"t14": "9e10…"}, origin.applied)
"""
import os
from dataclasses import dataclass, fields, replace
from datetime import datetime, timedelta
from typing import Any, Dict, Iterable, Iterator, List, Mapping, NamedTuple, Optional, Sequence, Set, Tuple

from core.catalog_constants import CATALOG_TRUE, SHEET_HEADERS, SHEET_PARTS, STAMPS
from core.catalog_edits import SheetEdits
from core.catalog_models import Part, is_true
from core.catalog_register import add_score, file_cells
from core.catalog_rows import Row, Rows
from core.catalog_voices import named_parts
from core.cutting import SCORE_VOICE, Cutting, packed_cutting, unpacked_cutting
from core.instrument_edits import book_in
from core.voice_edits import NotThere, add_voice

# 曲名與後面的字中間的
_AROUND = " \u3000-－_—～~.、，"
# 看得出樂器表順序、有沒有譜的幾欄
_VOICE_KEYS = ("id", "instrument_name", "sort_order", "is_score", "md5")


@dataclass(frozen=True)
class Cut:
    """切過的一次

    Attributes:
        source: 合併譜（或原本那一份）的內容（MD5）
        edition_id: 哪個版本
        movement_id: 哪個樂章；整首的為空字串
        at: 什麼時候收下的（ISO 8601，帶時區）
        cutting: 切法
        voices: 收下時樂器表的聲部，依順序；之後改過順序的，照當時的名稱打開
        results: 聲部 → 切出來的內容；不是聲部現在的譜，之後可能換過
        name: 合併譜匯入時的檔名；從一個聲部自己的譜切的、不知道的是空字串
    """
    source: str
    edition_id: str
    movement_id: str
    at: str
    cutting: Cutting
    voices: Tuple[str, ...]
    results: Mapping[str, str]
    name: str = ""


class NewVoice(NamedTuple):
    """切譜時新增、收下才放進樂器表的聲部

    Attributes:
        part_id: 分譜的編號，先取好
        name: 聲部名稱
        beside: 接在哪個聲部後面；最後面為空字串
    """
    part_id: str
    name: str
    beside: str


@dataclass(frozen=True)
class CutDraft:
    """改到一半的切法

    Attributes:
        piece_id: 哪一首
        movement_id: 哪個樂章；整首的為空字串
        part_id: 按「切譜」時選到的那一列
        source: 切的是哪一份內容（MD5）
        cutting: 切法
        added: 切譜時新增的聲部，依新增的先後
        voices: 上次改的時候樂器表的聲部，依順序，連同新增的；別處改了樂器表時，照它釘住人看過的名稱
    """
    piece_id: str
    movement_id: str
    part_id: str
    source: str
    cutting: Cutting
    added: Tuple[NewVoice, ...] = ()
    voices: Tuple[str, ...] = ()

    def on_sheet(self, voices: Sequence[str]) -> "CutDraft":
        """樂器表現在是 voices：跟上次改的時候不同時，每一份都還是人看過的名稱"""
        now = tuple(voices)
        if now == self.voices:
            return self
        return replace(self, cutting=self.cutting.pinned(self.voices) if self.voices else self.cutting, voices=now)

    def missing_voice(self, voices: Sequence[str]) -> str:
        """人看過、分到了頁，現在（voices）已經不在樂器表上的一個聲部；都還在時是空字串"""
        return next((voice for voice in self.cutting.kept(self.voices) if voice not in (SCORE_VOICE, *voices)), "")

    def is_of(self, other: "CutDraft") -> bool:
        """切的是同一份"""
        return (self.piece_id, self.movement_id, self.source) == (other.piece_id, other.movement_id, other.source)


class CutVoice(NamedTuple):
    """切譜時樂器表的一列

    Attributes:
        part_id: 分譜的編號
        number: 序號，從 1 起算
        name: 聲部名稱，照譜庫選的語言寫
        has_score: 現在有譜
    """
    part_id: str
    number: int
    name: str
    has_score: bool = False


class Origin(NamedTuple):
    """從哪一份切

    Attributes:
        source: 內容（MD5）
        last: 上次切它的；沒切過時為 None
        is_applied: 上次切出來的現在還在用。合併譜還在樂器表上時不是：還沒切，或切了又復原，每一份都要切出來
        is_half: 放進來之後，別份合併譜切好過：有譜的聲部多半是那一份的，不是要整套換掉
        name: 合併譜匯入時的檔名；從一個聲部自己的譜切的、不知道的是空字串
    """
    source: str
    last: Optional[Cut] = None
    is_applied: bool = False
    is_half: bool = False
    name: str = ""

    @property
    def applied(self) -> Optional[Cut]:
        """樂器表上現在是它切出來的；沒有時為 None"""
        return self.last if self.is_applied else None


CUT_KEYS = tuple(each.name for each in fields(Cut))


# --- 從哪一份切 ---

def voice_of(row: Row) -> str:
    """分譜的一列是切譜時的哪個聲部；合併譜是空字串"""
    return "" if is_true(row["is_combined"]) else SCORE_VOICE if is_true(row["is_score"]) else row["id"]


def origin_of(rows: Rows, cuts: Sequence[Cut], part_id: str) -> Origin:
    """在這一列上切譜是切哪一份：合併譜是它自己；切出來的是當時的合併譜；其他的是它自己

    Args:
        rows: 譜庫的內容
        cuts: 切過而且合併譜還在的，依先後
        part_id: 分譜的編號

    Raises:
        NotThere: 這一列已經不在，或沒有譜
    """
    row = rows[SHEET_PARTS].get(part_id)
    if row is None or not row["md5"]:
        raise NotThere(part_id)
    voice, here = voice_of(row), [cut for cut in cuts if _place(row) == (cut.edition_id, cut.movement_id)]
    now = _contents(rows, *_place(row))
    if not voice:
        last = next((cut for cut in reversed(here) if cut.source == row["md5"]), None)
        others = [cut for cut in here if cut.source != row["md5"] and any(now.get(each) == md5 for each, md5 in cut.results.items())]
        return Origin(row["md5"], last, is_half=any(_is_since(cut, row) for cut in others), name=noted_file_name(row["notes"]))
    if voice != SCORE_VOICE and not any(cut.results.get(voice) == row["md5"] for cut in here):
        # 刪掉的時候整首改成了樂章（或改回來），之後放回原本那一處的：切過的跟著別的聲部走了，內容一樣的就是它
        here = [replace(cut, movement_id=row["movement_id"]) for cut in cuts if cut.edition_id == row["edition_id"]]
    # 重切過的有好幾筆，有幾份沒有變：最像現在這個樣子的那一筆，一樣像時是比較後面的
    found = max(
        ((sum(now.get(each) == md5 for each, md5 in cut.results.items()), number, cut)
         for number, cut in enumerate(here) if cut.results.get(voice) == row["md5"]),
        key=lambda pair: pair[:2], default=None,
    )
    return Origin(found[2].source, found[2], is_applied=True, name=found[2].name) if found else Origin(row["md5"])


def _is_since(cut: Cut, row: Row) -> bool:
    """這一列放進來之後才切的；時間讀不懂時當成是"""
    try:
        return datetime.fromisoformat(cut.at) >= datetime.fromisoformat(row[STAMPS[0]])
    except (ValueError, TypeError):
        return True


def _place(row: Row) -> Tuple[str, str]:
    """一列在哪一處"""
    return row["edition_id"], row["movement_id"]


def _contents(rows: Rows, edition_id: str, movement_id: str) -> Dict[str, str]:
    """一處每個聲部現在的內容；總譜有兩列時是看得到的那一列（core/catalog_voices.py 的 score_part）"""
    listed = [row for row in rows[SHEET_PARTS].values() if _place(row) == (edition_id, movement_id)]
    return {voice_of(row): row["md5"] for row in reversed(listed)}


def first_cutting(rows: Rows, origin: Origin, part_id: str, voices: Sequence[str], page_count: int) -> Cutting:
    """打開切譜時的切法：切過的照上次，沒切過的是一整份。別處來的譜（不是這一份切出來的）先當成不在這份裡，不會帶到它、換掉它

    只有一種時候不先標：每個聲部都有譜，之後才放進來一份沒切過的合併譜，是要整套換掉。

    Args:
        rows: 譜庫的內容
        origin: 從哪一份切
        part_id: 選到的那一列
        voices: 樂器表現在的聲部，依順序
        page_count: 那一份有幾頁
    """
    row, given = rows[SHEET_PARTS][part_id], origin.applied.results if origin.applied else {}
    voice, now = voice_of(row), _contents(rows, *_place(row))
    others = {each for each in voices if now.get(each) and now[each] not in (given.get(each), origin.source)}
    last = origin.last
    if last is not None and last.cutting.page_count == page_count:
        cutting = last.cutting if tuple(voices) == last.voices else last.cutting.pinned(last.voices)
        return cutting.with_scored(others - set(cutting.kept(voices)))
    if not voice:
        is_whole_set = len(others) == len(voices) and not origin.is_half
        return Cutting.whole(page_count, () if is_whole_set else others)
    return Cutting.whole(page_count, others).with_voice(0, voice)


def cut_voices(edits: SheetEdits, rows: Rows, draft: CutDraft) -> List[CutVoice]:
    """切譜時的樂器表：現在的聲部，加上這次新增、還沒收下的，排在收下之後會在的地方

    Args:
        edits: 試做用的，放進去的不寫下
        rows: 譜庫的內容
        draft: 切法

    Raises:
        NotThere: 要切的那一列或曲目已經不在
    """
    source = rows[SHEET_PARTS].get(draft.part_id)
    if source is None:
        raise NotThere(draft.part_id)
    _add_voices(edits, draft)
    written = book_in(edits).writer(row["instrument_name"] for _number, row in _rows(edits) if row["edition_id"] == source["edition_id"])
    here = [
        (number, Part(**{key: row[key] for key in _VOICE_KEYS})) for number, row in _rows(edits) if _place(row) == _place(source)
    ]
    return [
        CutVoice(part.id, place, written(part.instrument_name), bool(part.md5))
        for place, (_row, part) in enumerate(named_parts(here), start=1)
    ]


def _add_voices(edits: SheetEdits, draft: CutDraft) -> None:
    """把切譜時新增的聲部放進樂器表：要切的那一列現在在哪個版本、哪個樂章，就放在那裡"""
    edition_id, movement_id = next(
        (_place(row) for _number, row in _rows(edits) if row["id"] == draft.part_id), ("", draft.movement_id),
    )
    for each in draft.added:
        add_voice(edits, draft.piece_id, movement_id, each.name, each.beside, each.part_id, edition_id)
    edits.show_changes()


# --- 收下 ---

def new_pages(rows: Rows, draft: CutDraft, voices: Sequence[str], applied: Optional[Cut]) -> Dict[str, Tuple[int, ...]]:
    """收下時要切出新檔的聲部與它的頁；跟樂器表上現在這次切的一樣的那幾份不動，之後轉過、壓縮過的也留著

    Args:
        rows: 譜庫的內容
        draft: 切法
        voices: 樂器表的聲部，依順序，連同新增的
        applied: 樂器表上現在是哪一次切出來的（Origin.applied）；都不是時為 None
    """
    before = applied.cutting.kept(applied.voices) if applied else {}
    now = _contents(rows, applied.edition_id, applied.movement_id) if applied else {}
    return {
        voice: pages for voice, pages in draft.cutting.kept(voices).items() if before.get(voice) != pages or not now.get(voice)
    }


def replaced_voices(rows: Rows, draft: CutDraft, voices: Sequence[str], applied: Optional[Cut]) -> Set[str]:
    """收下時會換掉別處來的譜的聲部：現在有譜，不是這一份切出來的

    Args:
        rows: 譜庫的內容
        draft: 切法
        voices: 同 new_pages
        applied: 同 new_pages
    """
    given, now = applied.results if applied else {}, _contents(rows, *_place(rows[SHEET_PARTS][draft.part_id]))
    return {
        voice for voice in new_pages(rows, draft, voices, applied)
        if now.get(voice) and now[voice] not in (given.get(voice), draft.source)
    }


def left_alone(rows: Rows, draft: CutDraft, voices: Sequence[str], applied: Optional[Cut]) -> Set[str]:
    """收下時留著現在的譜的聲部：頁跟上次切給它的一樣，之後換過譜，這次的頁不放進去。參數同 replaced_voices"""
    if applied is None:
        return set()
    now = _contents(rows, applied.edition_id, applied.movement_id)
    same = set(draft.cutting.kept(voices)) - set(new_pages(rows, draft, voices, applied))
    return {voice for voice in same if now.get(voice) != applied.results.get(voice)}


def take_cut(
    edits: SheetEdits, draft: CutDraft, voices: Sequence[str], contents: Mapping[str, str], applied: Optional[Cut],
) -> None:
    """收下切好的：放上每個聲部的譜，上次切給它、這次不是它的拿掉，合併譜那一列刪掉

    Args:
        edits: 這次改動
        draft: 切法
        voices: 樂器表的聲部，依順序，連同新增的
        contents: 要換內容的聲部 → 內容（MD5）
        applied: 同 new_pages

    Raises:
        NotThere: 有聲部已經不在
    """
    _add_voices(edits, draft)
    rows = dict(_rows(edits))
    source = next((row for row in rows.values() if row["id"] == draft.part_id), None)
    if source is None:
        raise NotThere(draft.part_id)
    here = {voice_of(row): number for number, row in reversed(rows.items()) if _place(row) == _place(source)}  # 總譜有兩列時同 _contents
    kept = draft.cutting.kept(voices)
    for voice, md5 in contents.items():
        if voice in here:
            edits.set(SHEET_PARTS, here[voice], "md5", md5)
        elif voice == SCORE_VOICE:
            add_score(edits, *_place(source), md5=md5)
        else:
            raise NotThere(voice)
    given = applied.results if applied else {voice_of(source): draft.source}
    for voice, md5 in given.items():
        number = here.get(voice)
        if voice and voice not in kept and number and rows[number]["md5"] == md5:
            for column, blank in file_cells(None).items():
                edits.set(SHEET_PARTS, number, column, blank)
    for number, row in rows.items():
        if is_true(row["is_combined"]) and row["md5"] == draft.source and _place(row) == _place(source):
            edits.delete(SHEET_PARTS, number)


def _rows(edits: SheetEdits) -> Iterator[Tuple[int, Dict[str, str]]]:
    """分譜的每一列與列號；刪掉的不算"""
    names = SHEET_HEADERS[SHEET_PARTS]
    for number, row in enumerate(edits.tables[SHEET_PARTS][1:], start=2):
        if row and row[0]:
            yield number, dict(zip(names, row))


def cut_made(
    draft: CutDraft, edition_id: str, voices: Sequence[str], contents: Mapping[str, str], origin: Origin, at: str,
) -> Cut:
    """收下之後記的那一筆

    Args:
        draft: 切法
        edition_id: 哪個版本
        voices: 樂器表的聲部，依順序
        contents: 這次切出來的：聲部 → 內容
        origin: 從哪一份切的；沒有重切的那幾份是樂器表上現在那一次切出來的，不管那個聲部之後換過沒有
        at: 現在（ISO 8601，帶時區）
    """
    results = {**(origin.applied.results if origin.applied else {}), **contents}
    kept = {voice: results[voice] for voice in draft.cutting.kept(voices)}
    return Cut(draft.source, edition_id, draft.movement_id, at, draft.cutting, tuple(voices), kept, origin.name)


def add_combined(edits: SheetEdits, edition_id: str, movement_id: str, md5: str, name: str = "") -> str:
    """放進一份還沒切的合併譜，回傳分譜的編號

    Args:
        edits: 這次改動
        edition_id: 哪個版本
        movement_id: 哪個樂章；整首的為空字串
        md5: 內容
        name: 匯入時的檔名，記在備註：只用來分得出是哪一份，不記使用者放在哪裡
    """
    return edits.add(SHEET_PARTS, {
        "edition_id": edition_id, "movement_id": movement_id, "is_combined": CATALOG_TRUE, "md5": md5, "notes": name,
    })


def noted_file_name(notes: str) -> str:
    """合併譜那一列的備註記的檔名；人在那裡寫了別的話時是空字串"""
    return notes.strip() if notes.strip().lower().endswith(".pdf") else ""


def combined_labels(title: str, notes: Sequence[str]) -> List[str]:
    """一處的幾份合併譜各寫什麼才分得出來：檔名去掉曲名；看不出來的寫第幾份。只有一份時不必寫

    Args:
        title: 曲名
        notes: 每一份的備註，匯入時記著檔名
    """
    if len(notes) < 2:
        return [""] * len(notes)
    stems = [os.path.splitext(noted_file_name(each))[0].strip() for each in notes]
    rests = [(stem[len(title):] if title and stem.startswith(title) else stem).strip(_AROUND) for stem in stems]
    is_told = len(set(rests)) == len(rests) and all(rests)
    return rests if is_told else [str(number) for number in range(1, len(notes) + 1)]


def moved_cuts(cuts: Sequence[Cut], before: Rows, after: Rows) -> Tuple[Cut, ...]:
    """整首改成一個樂章、改回來時，切過的跟著樂器表換到那一處；切出來的分到了兩處（兩台各改成一個樂章）時兩處都記著

    Args:
        cuts: 切過的
        before: 改之前的內容
        after: 改之後的內容
    """
    old = before[SHEET_PARTS]
    places = {
        _place(old[part_id]): _place(row) for part_id, row in after[SHEET_PARTS].items()
        if (was := old.get(part_id)) is not None and was is not row and _place(was) != _place(row)
    } if cuts else {}
    if not places:
        return tuple(cuts)
    found: List[Cut] = []
    for cut in cuts:
        place = cut.edition_id, cut.movement_id
        made = (after[SHEET_PARTS][part_id] for part_id in cut.results if part_id in after[SHEET_PARTS]) if place in places else ()
        spots = dict.fromkeys(row["movement_id"] for row in made if row["edition_id"] == cut.edition_id)
        found += (replace(cut, movement_id=spot) for spot in spots or (places.get(place, place)[1],))
    return tuple(found)


def carried_cuts(cuts: Sequence[Cut], before: Rows, after: Rows, moved: Mapping[str, str]) -> Tuple[Cut, ...]:
    """切出來的譜移到別首了：那首也記一筆，在那邊再按「切譜」打開的還是當時的合併譜，只有移過去的那幾份；原本那一筆照舊

    Args:
        cuts: 切過的
        before: 移之前的內容
        after: 移之後的內容
        moved: 原本的哪一列 → 到了那首的哪一列（分譜的編號）
    """
    old, new = before[SHEET_PARTS], after[SHEET_PARTS]
    found = []
    for cut in cuts:
        others = {
            voice_of(old[part_id]): new[target_id] for part_id, target_id in moved.items()
            if _place(old[part_id]) == (cut.edition_id, cut.movement_id) and cut.results.get(voice_of(old[part_id])) == old[part_id]["md5"]
        }
        if others:
            voices = {voice: voice_of(row) for voice, row in others.items()}
            edition_id, movement_id = _place(next(iter(others.values())))
            found.append(replace(
                cut, edition_id=edition_id, movement_id=movement_id, cutting=cut.cutting.handed_over(cut.voices, voices),
                voices=tuple(voice for voice in voices.values() if voice != SCORE_VOICE),
                results={voices[voice]: row["md5"] for voice, row in others.items()},
            ))
    return (*cuts, *found)


# --- 存成檔案的樣子 ---

def packed_cut(cut: Cut) -> Dict[str, Any]:
    """換成可以存成 JSON 的樣子"""
    return {**vars(cut), "cutting": packed_cutting(cut.cutting), "voices": list(cut.voices), "results": dict(cut.results)}


def unpacked_cut(data: Any) -> Cut:
    """packed_cut 的反方向

    Raises:
        ValueError: 內容壞了
    """
    try:
        cut = Cut(**data)
        cut = replace(cut, cutting=unpacked_cutting(cut.cutting), voices=tuple(cut.voices), results=dict(cut.results))
    except (TypeError, ValueError) as error:
        raise ValueError(f"unreadable cut: {error}") from error
    _check_texts((
        cut.source, cut.edition_id, cut.movement_id, cut.at, cut.name, *cut.voices, *cut.results, *cut.results.values(),
    ))
    return cut


def packed_draft(draft: CutDraft) -> Dict[str, Any]:
    """換成可以存成 JSON 的樣子"""
    return {
        **vars(draft), "cutting": packed_cutting(draft.cutting), "added": [list(each) for each in draft.added],
        "voices": list(draft.voices),
    }


def unpacked_draft(data: Any) -> CutDraft:
    """packed_draft 的反方向

    Raises:
        ValueError: 內容壞了
    """
    try:
        draft = CutDraft(**data)
        draft = replace(
            draft, cutting=unpacked_cutting(draft.cutting), added=tuple(NewVoice(*each) for each in draft.added),
            voices=tuple(draft.voices),
        )
    except (TypeError, ValueError) as error:
        raise ValueError(f"unreadable draft: {error}") from error
    added = (text for each in draft.added for text in each)
    _check_texts((draft.piece_id, draft.movement_id, draft.part_id, draft.source, *draft.voices, *added))
    return draft


def _check_texts(texts: Iterable[Any]) -> None:
    """全部都是文字

    Raises:
        ValueError: 不是
    """
    if not all(isinstance(text, str) for text in texts):
        raise ValueError("not text")
