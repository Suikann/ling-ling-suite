# -*- coding: utf-8 -*-
"""
一場演出在華夏上現在是什麼樣子：每一首的聲部與樂譜、排了幾個人、可以掛的公演行程、資料夾，與把資料夾和行程跟上

發譜函式只管一首；資料夾與先後在每一首都發完之後以幹部身分寫，寫不進去不影響發好的譜，下次再補（ADR 0010）。
都會連網，在背景執行緒呼叫；失敗丟出 HuaXiaError。讀到排了誰只數幾個人，不留名字。

使用範例：
    there = read_concert(auth, {row_id: piece_id}, folder_id, event_ids, now)
    there.pieces[row_id].parts
    place_concert(auth, folder_id, "夏季公演 臺北場", [piece_id], sort)
"""
from dataclasses import dataclass, field
from datetime import datetime
from typing import Dict, FrozenSet, List, Mapping, Optional, Sequence, Set, Tuple

from services.huaxia_auth_service import HuaXiaAuthService
from services.huaxia_client import (
    PUBLISH_INTERFACE_VERSION, HuaXiaError, HuaXiaErrorKind, HuaXiaEvent, HuaXiaFolder, lingling_storage_folder,
)
from services.publish_plan import PieceThere
from services.publish_service import upcoming_concerts

# HuaXia 的資料夾照建立的時間排：網頁上建的寫「毫秒對這個數取餘數」，照它才排在一起
_FOLDER_SORTS = 2147483647


@dataclass(frozen=True)
class ConcertThere:
    """一場在華夏上，某一刻的

    Attributes:
        pieces: 演出紀錄的編號 → 那一首
        assigned: 演出紀錄的編號 → 排了誰（只拿來數，不寫下來）；華夏上還沒有的不在裡面
        events: 可以掛的公演行程，依開始時間；已經掛著的，結束了也在
        folder: 資料夾；還沒有時為 None
    """
    pieces: Mapping[str, PieceThere] = field(default_factory=dict)
    assigned: Mapping[str, FrozenSet[str]] = field(default_factory=dict)
    events: Tuple[HuaXiaEvent, ...] = ()
    folder: Optional[HuaXiaFolder] = None

    @property
    def is_archived(self) -> bool:
        """資料夾封存了，整場團員都看不到"""
        return self.folder is not None and self.folder.archived


def read_concert(
    auth: HuaXiaAuthService, pieces: Mapping[str, str], folder_id: str, event_ids: Sequence[str], now: datetime, with_files: bool = False,
) -> ConcertThere:
    """讀一場的每一首、可以掛的公演行程與資料夾

    Args:
        auth: 華夏登入服務
        pieces: 演出紀錄的編號 → HuaXia 曲目編號；華夏上還沒有的也可以
        folder_id: 資料夾編號
        event_ids: 記著掛過的公演行程
        now: 現在，帶時區
        with_files: 連登記的檔在不在也看，每一首多一個請求

    Raises:
        HuaXiaError: 沒有登入、登入已失效、連不上或讀不到
    """
    client, there = auth.client, read_pieces(auth, list(dict.fromkeys(pieces.values())), with_files)
    parts = [part for piece in there.values() for part in piece.parts]
    people = client.assigned_people(auth.access_token(), [part.id for part in parts])
    owners = {part.id: part.piece_id for part in parts}
    assigned: Dict[str, Set[str]] = {}
    for part_id, listed in people.items():
        assigned.setdefault(owners.get(part_id, ""), set()).update(listed)
    semester = client.current_semester(auth.access_token())
    events = upcoming_concerts(client.events(auth.access_token(), semester), now) if semester else []
    attached = {event_id for piece in there.values() for event_id in piece.events} | set(event_ids)
    others = client.events_by_id(auth.access_token(), sorted(attached - {event.id for event in events}))
    return ConcertThere(
        {row_id: there[piece_id] for row_id, piece_id in pieces.items()},
        {row_id: frozenset(assigned.get(piece_id, ())) for row_id, piece_id in pieces.items() if there[piece_id].exists},
        tuple(sorted((*events, *others), key=lambda event: event.starts_at)), client.folder(auth.access_token(), folder_id),
    )


def read_pieces(auth: HuaXiaAuthService, piece_ids: List[str], with_files: bool = False) -> Dict[str, PieceThere]:
    """這幾首現在在華夏上的樣子；參數與例外同 read_concert"""
    client = auth.client
    exist = client.pieces_by_id(auth.access_token(), piece_ids)
    known = [piece_id for piece_id in piece_ids if piece_id in exist]
    parts, scores = client.piece_parts(auth.access_token(), known), client.scores(auth.access_token(), known)
    events = client.piece_events(auth.access_token(), known)
    missing: Dict[str, FrozenSet[str]] = {}
    for piece_id in known if with_files else ():
        ours = {score.file_path for score in scores if score.piece_id == piece_id and score.lingling}
        if ours:
            missing[piece_id] = frozenset(ours - client.stored_files(auth.access_token(), lingling_storage_folder(piece_id)).keys())
    return {
        piece_id: PieceThere(
            tuple(part for part in parts if part.piece_id == piece_id), tuple(score for score in scores if score.piece_id == piece_id),
            frozenset(event_id for event_id, owner in events if owner == piece_id), exist.get(piece_id),
            missing.get(piece_id, frozenset()),
        ) for piece_id in piece_ids
    }


def is_placed(folder: Optional[HuaXiaFolder], name: str, piece_ids: Sequence[str]) -> bool:
    """資料夾已經叫這個名稱、這幾首在裡面照這個先後；另外放進去的排在哪裡都可以"""
    return folder is not None and folder.name == name and not _misplaced(folder, piece_ids)


def place_concert(auth: HuaXiaAuthService, folder_id: str, name: str, piece_ids: Sequence[str], now: datetime) -> None:
    """把一場的曲目放進它的資料夾，照演出順序排；還沒有資料夾就建，名稱不同就改。人另外放進去的不動

    每一步都可以重做：建過的不會多一個，放過的只換先後。

    Args:
        auth: 華夏登入服務
        folder_id: 資料夾編號
        name: 演出名稱
        piece_ids: 華夏上的每一首，照演出順序；還沒發的位置是空字串
        now: 現在，帶時區；新的資料夾照它排在別的資料夾之間

    Raises:
        HuaXiaError: 連不上、不是幹部，或寫不進去
    """
    client = auth.client
    folder = client.folder(auth.access_token(), folder_id)
    if folder is None:
        client.create_folder(auth.access_token(), folder_id, name, int(now.timestamp() * 1000) % _FOLDER_SORTS)
        folder = HuaXiaFolder(folder_id, name, {})
    elif folder.name != name and not client.rename_folder(auth.access_token(), folder_id, name):
        raise HuaXiaError(HuaXiaErrorKind.REJECTED, "folder not renamed")
    places = _misplaced(folder, piece_ids)
    if places:
        client.put_in_folder(auth.access_token(), folder_id, places)


def attach_event(auth: HuaXiaAuthService, piece_ids: Sequence[str], event_id: str) -> None:
    """把已經在華夏上的這幾首掛上公演行程；已經掛著的不變

    Raises:
        HuaXiaError: 連不上、不是幹部，或行程已經不在
    """
    for piece_id in piece_ids:
        auth.client.publish(auth.access_token(), {
            "version": PUBLISH_INTERFACE_VERSION, "piece_id": piece_id, "attach_events": [event_id],
        })


def _misplaced(folder: HuaXiaFolder, piece_ids: Sequence[str]) -> Dict[str, int]:
    """不在資料夾裡，或先後不對的：曲目編號 → 該排第幾；先後已經對的不動

    原本佔著的那幾個位置照新的先後重新分，不在裡面的接在前一首後面。人另外放進去的排在哪裡不變，也不跟它們同號；中間還沒發的
    先留一個號碼。0 是還沒排（網頁上移出去再放回來的），網頁排在最後。
    """
    placed = {piece_id: number for piece_id, number in folder.items.items() if number}
    mine = [piece_id for piece_id in piece_ids if piece_id in placed]
    slots = dict(zip(mine, sorted(placed[piece_id] for piece_id in mine)))
    others = {number for piece_id, number in placed.items() if piece_id not in slots}
    found, last, unsent = {}, None, 0
    for piece_id in piece_ids:
        if not piece_id:
            unsent += 1
            continue
        number = slots.get(piece_id)
        if number is None or last is not None and number <= last:
            number = (last or 0) + unsent + 1
            while number in others:
                number += 1
        if folder.items.get(piece_id) != number:
            found[piece_id] = number
        last, unsent = number, 0
    return found
