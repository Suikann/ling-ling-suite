# -*- coding: utf-8 -*-
"""
這台電腦該有哪些譜：分譜裡登記了 Drive 檔的每一份，與說得出是哪一首哪個聲部的位置

使用範例：
    for score in wanted_scores(state):
        score.md5, score.place.title
"""
from dataclasses import dataclass
from operator import eq, itemgetter
from typing import Collection, Dict, List, Mapping, NamedTuple, Sequence, Tuple

from core.catalog_constants import REGISTER, SHEET_EDITIONS, SHEET_MOVEMENTS, SHEET_PARTS, SHEET_PIECES
from core.catalog_models import is_true
from core.catalog_rows import Rows
from core.catalog_state import CatalogState
from core.instrument_book import VoiceWords
from core.movement_names import movement_numeral, movement_title


# 一份譜在哪裡、是什麼，看分譜的這幾欄
_SHOWN_COLUMNS = ("edition_id", "movement_id", "instrument_name", "drive_file_id", "md5")


@dataclass(frozen=True)
class ScorePlace:
    """一份譜在譜庫的哪裡

    Attributes:
        piece_id: 哪一首；版本已經不在譜庫的是空字串
        movement_id: 哪個樂章；整首的是空字串
        part_id: 樂器表的哪一列
        title: 曲名；是樂章的寫到那個樂章：「四季 Ⅱ 夏」
        voice: 聲部名稱；總譜與合併譜是空字串
        is_combined: 是還沒切的合併譜
    """
    piece_id: str
    movement_id: str
    part_id: str
    title: str
    voice: str
    is_combined: bool = False


@dataclass(frozen=True)
class WantedScore:
    """這台電腦該有的一份譜

    Attributes:
        file_id: Drive 上的檔
        md5: 內容；還不知道的（Drive 上找不到那個檔）是空字串
        place: 在譜庫的哪裡
    """
    file_id: str
    md5: str
    place: ScorePlace

    @property
    def key(self) -> str:
        """同一份內容只抄一次"""
        return self.md5


def score_place(rows: Rows, locale: str, part_id: str) -> ScorePlace:
    """分譜的一列在譜庫的哪裡；locale 是譜庫目錄的欄位語言"""
    pieces, part = rows[SHEET_PIECES], rows[SHEET_PARTS][part_id]
    piece_id = rows[SHEET_EDITIONS].get(part["edition_id"], {}).get("piece_id", "")
    piece_id = piece_id if piece_id in pieces else ""
    title = pieces[piece_id]["title"].strip() if piece_id else ""
    movement = rows[SHEET_MOVEMENTS].get(part["movement_id"])
    if title and movement is not None:
        title = movement_title(title, movement_numeral(movement["movement_number"]), movement["name"].strip())
    return ScorePlace(
        piece_id, part["movement_id"], part_id, title, VoiceWords(rows, locale).of(part), is_true(part["is_combined"]),
    )


def without_scores(rows: Rows, part_ids: Collection[str]) -> Rows:
    """這幾列的譜沒有了：聲部留著，變成缺譜；還沒切的合併譜只有一份譜，整列拿掉"""
    if not part_ids:
        return rows
    blank, parts = dict.fromkeys(REGISTER, ""), {}
    for part_id, part in rows[SHEET_PARTS].items():
        if part_id not in part_ids:
            parts[part_id] = part
        elif not is_true(part["is_combined"]):
            parts[part_id] = {**part, **blank}
    return {**rows, SHEET_PARTS: parts}


def wanted_scores(state: CatalogState, before: Sequence[WantedScore] = ()) -> List[WantedScore]:
    """登記了 Drive 檔的每一份，照曲目清單的先後；清單上沒有的在最後

    Args:
        state: 這台電腦的譜庫
        before: 改之前的那一份；沒有改到的沿用它的，不重算
    """
    rows, known = state.rows, {score.place.part_id: score for score in before}
    order = {piece_id: number for number, piece_id in enumerate(rows[SHEET_PIECES])}
    spots: Dict[Tuple[str, str], Tuple[str, str, int]] = {}  # （版本，樂章）→ 曲目、曲名、排在第幾首
    found: List[Tuple[int, WantedScore]] = []
    voices = VoiceWords(rows, state.locale)
    for part_id, part in rows[SHEET_PARTS].items():
        file_id = part["drive_file_id"].strip()
        if not file_id:
            continue
        spot = part["edition_id"], part["movement_id"]
        if spot not in spots:
            place = score_place(rows, state.locale, part_id)
            spots[spot] = place.piece_id, place.title, order.get(place.piece_id, len(order))
        piece_id, title, number = spots[spot]
        md5, voice, score = part["md5"].strip(), voices.of(part), known.get(part_id)
        wanted = (file_id, md5, piece_id, spot[1], title, voice)
        if score is None or wanted != (score.file_id, score.md5, *_shown(score.place)):
            score = WantedScore(file_id, md5, ScorePlace(piece_id, spot[1], part_id, title, voice, is_true(part["is_combined"])))
        found.append((number, score))
    return [score for _number, score in sorted(found, key=itemgetter(0))]


def _shown(place: ScorePlace) -> Tuple[str, str, str, str]:
    """在哪裡，不連同是哪一列"""
    return place.piece_id, place.movement_id, place.title, place.voice


def same_scores(before: Rows, now: Rows) -> bool:
    """改之前與改之後 wanted_scores 交出來的一樣，不必重算：只改了別的，例如人數"""
    if any(before[sheet] is not now[sheet] for sheet in (SHEET_PIECES, SHEET_EDITIONS, SHEET_MOVEMENTS)):
        return False
    old, new = before[SHEET_PARTS], now[SHEET_PARTS]
    return len(old) == len(new) and all(map(eq, old, new)) and all(
        was[key] == row[key] for was, row in zip(old.values(), new.values()) if was is not row for key in _SHOWN_COLUMNS
    )


# 分譜不再登記的檔，在 CatalogState.known_on_drive 的鍵：後面接 Drive 檔的 ID
KNOWN_FILE = "file/"
# 要丟的檔裡可能是哪些內容，連同別台放的、人選過不要的，在同一欄的鍵：後面接 Drive 檔的 ID。上面那一個只記這台電腦換掉、放過的：試算表又登記
# 它的時候，裡面是那些內容就不算別處換的
SEEN_FILE = "seen/"
# 那個檔原本是哪一份分譜的、登記著什麼檔名，在同一欄的鍵：後面接 Drive 檔的 ID
FILE_OWNER = "owner/"
# 這台電腦換上去的已經到了 Drive，被它換掉的是哪些內容，在同一欄的鍵：後面接分譜的編號
REPLACED = "replaced/"
# 這台電腦換到了 Drive，試算表登記的跟這台電腦的卻已經一樣、不會再寫的，在同一欄的鍵：後面接分譜的編號，內容是什麼時候換好的
UNTOLD = "untold/"


def known_by_file(known: Mapping[str, Sequence[str]], part_id: str, file_id: str) -> Dict[str, Sequence[str]]:
    """分譜不登記那個檔了（人搬走的、拿不回來的）：裡面可能是哪些內容，改以那個檔記著。試算表還登記著時讀得到它，要認得出是這台電腦換的，
    不是別處換的

    Args:
        known: CatalogState.known_on_drive
        part_id: 哪一份分譜
        file_id: 原本登記的檔；沒有登記時是空字串，不另外記
    """
    contents = known.get(part_id, ())
    left = {key: each for key, each in known.items() if key != part_id}
    return {**left, KNOWN_FILE + file_id: contents} if contents and file_id else left


class SeenContent(NamedTuple):
    """讀譜庫目錄時，一份登記的譜：哪個 Drive 檔、分譜工作表寫的內容，與 Drive 上真的是什麼"""
    file_id: str
    sheet: str
    drive: str


def seen_contents(rows: Rows, contents: Mapping[str, str]) -> Dict[str, SeenContent]:
    """每一份登記的譜兩邊各是什麼內容；Drive 上看不到的不在裡面

    Args:
        rows: 試算表上的列
        contents: Drive 檔的 ID → MD5

    Returns:
        分譜的編號 → 兩邊的內容
    """
    files = {part_id: part["drive_file_id"].strip() for part_id, part in rows[SHEET_PARTS].items()}
    return {
        part_id: SeenContent(file_id, rows[SHEET_PARTS][part_id]["md5"], contents[file_id])
        for part_id, file_id in files.items() if contents.get(file_id)
    }


def as_on_drive(rows: Rows, seen: Mapping[str, SeenContent]) -> Rows:
    """試算表上的內容指紋換成 Drive 上真的內容；試算表上的跟讀的時候不同的，是那之後傳好才寫的，照試算表的

    舊版泠靈換檔時不改分譜工作表的內容指紋，人也可能直接在 Drive 換掉檔案，所以不能只看試算表。
    """
    parts = dict(rows[SHEET_PARTS])
    for part_id, content in seen.items():
        part = parts.get(part_id)
        if part and (part["drive_file_id"].strip(), part["md5"]) == (content.file_id, content.sheet):
            parts[part_id] = {**part, "md5": content.drive}
    return {**rows, SHEET_PARTS: parts}


def seen_since(seen: Mapping[str, SeenContent], rows: Rows, strange: Collection[str]) -> Dict[str, SeenContent]:
    """拿來跟現在的試算表比的（as_on_drive）：看過之後試算表又寫了別的內容的，寫的是對的，那時看到的不算

    剛問過 Drive、裡面是這台電腦沒看過的內容的例外：試算表不管寫什麼，檔裡都是它。記著的試算表內容可能是舊的（這台電腦自己後來寫過、
    寫了沒收到回應），以它來比的話，人剛換上去的會當成沒有，跟著丟掉。

    Args:
        seen: 看過的每一份
        rows: 試算表上現在的列
        strange: 剛問過、裡面是這台電腦沒看過的內容的分譜
    """
    parts, found = rows[SHEET_PARTS], {}
    for part_id, content in seen.items():
        written = parts[part_id]["md5"] if part_id in parts else content.sheet
        if written == content.sheet:
            found[part_id] = content
        elif part_id in strange and parts[part_id]["drive_file_id"].strip() == content.file_id:
            found[part_id] = content._replace(sheet=written)
    return found


def with_contents(rows: Rows, contents: Mapping[str, str]) -> Rows:
    """分譜的內容指紋換成 Drive 上那份檔現在的；不在 contents 裡的照舊

    Args:
        rows: 譜庫的列
        contents: Drive 檔的 ID → MD5
    """
    def row_now(row: Mapping[str, str]) -> Mapping[str, str]:
        """一列；沒有變的交回原本那一份"""
        md5 = contents.get(row["drive_file_id"].strip(), "")
        return {**row, "md5": md5} if md5 and md5 != row["md5"] else row
    return {**rows, SHEET_PARTS: {row_id: row_now(row) for row_id, row in rows[SHEET_PARTS].items()}}

