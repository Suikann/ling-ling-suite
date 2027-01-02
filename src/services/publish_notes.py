# -*- coding: utf-8 -*-
"""
譜庫核心的發譜：發到哪裡了、發成了什麼先寫進這台電腦，再跟著別的改動送到 Google；CatalogCore 的一部分，分開放才看得完

動華夏的是 services/publish_desk.py，這裡只記；規則在 core/publish_state.py。這些都不是人的操作，不能復原，也不通過 _change。
每一個都丟得出 CatalogReadOnly 與 OSError（寫不進這台電腦，維持原本的樣子）。

使用範例：
    core.note_started(performance_id, Started(row, published), piece_id, edition_id)     # 要動華夏之前
    core.note_finished(Finished(performance_id, (row,), True, parts))        # 發成了
    core.publishing.unfinished
"""
from typing import TYPE_CHECKING, Dict, Mapping, Optional, Tuple

from core.catalog_constants import SHEET_CONCERTS, SHEET_PERFORMANCES
from core.publish_state import (
    Finished, Publishing, Started, Unfinished, parts_of, unfindable, with_finished, with_folder, with_found, with_published, with_started,
    with_unfinished,
)

if TYPE_CHECKING:
    from services.catalog_core import CatalogCore


class PublishNotes:
    """譜庫核心的發譜"""

    @property
    def publishing(self: "CatalogCore") -> Publishing:
        """發譜發到哪裡了"""
        return self._state.publishing

    def huaxia_piece(self: "CatalogCore", performance_id: str) -> str:
        """一首在這場的 HuaXia 曲目編號；還沒發過、已經收回時為空字串"""
        return self._state.rows[SHEET_PERFORMANCES].get(performance_id, {}).get("huaxia_piece_id", "").strip()

    @property
    def unfindable(self: "CatalogCore") -> Tuple[str, ...]:
        """記著發過，或還不知道成不成，卻沒有曲目編號的每一首（演出紀錄的編號）"""
        return unfindable(self._state)

    def huaxia_parts(self: "CatalogCore", performance_id: str) -> Dict[str, str]:
        """一首在這場，分譜的編號 → HuaXia 上的聲部（core/publish_state.py 的 parts_of）"""
        return parts_of(self._state.rows[SHEET_PERFORMANCES].get(performance_id, {}).get("huaxia_parts", ""))

    def huaxia_place(self: "CatalogCore", concert_id: str, column: str) -> str:
        """一場在 HuaXia 上的資料夾（huaxia_folder_id）或公演行程（huaxia_event_ids）；沒有時為空字串"""
        return self._state.rows[SHEET_CONCERTS].get(concert_id, {}).get(column, "").strip()

    def note_unfinished(self: "CatalogCore", concert_id: str, unfinished: Optional[Unfinished]) -> None:
        """記下一場要發哪幾首、發到哪裡；None 是都發好了，或人不要接著發了"""
        self._note(lambda state: with_unfinished(state, concert_id, unfinished))

    def note_started(self: "CatalogCore", performance_id: str, started: Started, piece_id: str, edition_id: str) -> None:
        """要動華夏了；要發的已經從曲目單、譜庫拿掉了時丟 NotThere，什麼都沒記"""
        self._note(lambda state: with_started(state, performance_id, started, piece_id, edition_id))

    def note_finished(self: "CatalogCore", finished: Finished) -> None:
        """一首發完了，不管成不成"""
        self._note(lambda state: with_finished(state, finished))

    def note_published(self: "CatalogCore", performance_id: str, piece_id: str, published: str, parts: str, edition_id: str) -> None:
        """華夏上已經是這樣、不必動的一首；例外同 note_started"""
        self._note(lambda state: with_published(state, performance_id, piece_id, published, parts, edition_id))

    def note_found(self: "CatalogCore", pieces: Mapping[str, str]) -> None:
        """這幾首其實在華夏上：演出紀錄的編號 → HuaXia 的曲目編號"""
        self._note(lambda state: with_found(state, pieces))

    def note_folder(self: "CatalogCore", concert_id: str, **cells: str) -> None:
        """一場在華夏上的資料夾、公演行程"""
        self._note(lambda state: with_folder(state, concert_id, **cells))
