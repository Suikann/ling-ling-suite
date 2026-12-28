# -*- coding: utf-8 -*-
"""
測試用：直接放好內容的譜庫，用在還沒有畫面可以做出來的（樂章、好幾個版本），與要很多首的時候

一次寫進這台電腦的譜庫，之後以 CatalogCore 打開。譜只有內容的 MD5，沒有真的檔；要傳檔時再呼叫 stock_files。

使用範例：
    stock(self.catalog, Stocked("望春風", "鄧雨賢", ("梆笛", "二胡"), lacking=("二胡",)))
    stock(self.catalog, Stocked("四季", "彭修文", movements=(StockedMovement("1", "春之晨", ("梆笛",)),)))
    core = self.open_core()
"""
import hashlib
import os
import sys
import uuid
from dataclasses import dataclass
from types import MappingProxyType
from typing import Dict, Mapping, Tuple

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from core.catalog_constants import (
    CORE_SHEETS, SHEET_COMPOSERS, SHEET_EDITIONS, SHEET_MOVEMENTS, SHEET_PARTS, SHEET_PIECES,
)
from core.catalog_register import add_editions, add_score
from core.catalog_state import CatalogState
from core.constants import LOCALE_ZH_TW
from services.catalog_writer import CatalogBatch
from services.file_service import FileService
from services.local_catalog import LocalCatalog


@dataclass(frozen=True)
class StockedMovement:
    """一個樂章：編號照試算表上寫的，名稱，聲部；lacking 是缺譜的聲部，總譜都有"""
    number: str
    name: str
    voices: Tuple[str, ...] = ()
    lacking: Tuple[str, ...] = ()


@dataclass(frozen=True)
class Stocked:
    """一首：有 movements 時聲部寫在各樂章；composer_short 是作曲家的簡稱，form 是體裁（組曲）"""
    title: str
    composer: str = ""
    voices: Tuple[str, ...] = ()
    lacking: Tuple[str, ...] = ()
    movements: Tuple[StockedMovement, ...] = ()
    composer_short: str = ""
    form: str = ""


def stock(folder: str, *pieces: Stocked) -> None:
    """把這些曲目寫成一個譜庫，原本的內容換掉

    Args:
        folder: 譜庫的資料夾
        pieces: 每一首，依加入的先後
    """
    empty = CatalogState.empty(LOCALE_ZH_TW)
    batch = CatalogBatch(empty.tables(), set(), empty.locale, lambda: uuid.uuid4().hex[:16])
    composers: Dict[str, str] = {}
    for piece in pieces:
        if piece.composer and piece.composer not in composers:
            composers[piece.composer] = batch.add(SHEET_COMPOSERS, {"name": piece.composer, "name_short": piece.composer_short})
        piece_id, edition_id = batch.new_id(SHEET_PIECES), batch.new_id(SHEET_EDITIONS)
        add_editions(batch, [{"id": edition_id, "piece_id": piece_id}], [
            {"id": piece_id, "title": piece.title, "composer_id": composers.get(piece.composer, ""), "form": piece.form},
        ])
        for order, movement in enumerate(piece.movements, start=1):
            movement_id = batch.add(SHEET_MOVEMENTS, {
                "piece_id": piece_id, "movement_number": movement.number, "name": movement.name, "sort_order": str(order),
            })
            _add_parts(batch, edition_id, movement_id, movement.voices, movement.lacking)
        _add_parts(batch, edition_id, "", piece.voices, piece.lacking)
    state = empty.with_tables({sheet: batch.result(sheet) for sheet in CORE_SHEETS})
    LocalCatalog(folder, FileService()).save(state)


def stock_files(folder: str, sizes: Mapping[str, int] = MappingProxyType({})) -> None:
    """stock 寫好的每一份譜都放一個檔，內容各不相同，不是真的 PDF：給只傳檔、不打開的測試

    Args:
        folder: 譜庫的資料夾
        sizes: 聲部名稱 → 要多大（位元組）；總譜是空字串
    """
    state = LocalCatalog(folder, FileService()).open(LOCALE_ZH_TW).state
    for part in state.rows[SHEET_PARTS].values():
        if part["md5"]:
            path = os.path.join(folder, "files", part["md5"][:2], f"{part['md5']}.pdf")
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "wb") as f:
                f.write(part["md5"].encode().ljust(sizes.get(part["instrument_name"], 0), b" "))


def _add_parts(batch: CatalogBatch, edition_id: str, movement_id: str, voices: Tuple[str, ...], lacking: Tuple[str, ...]) -> None:
    """一處的總譜與聲部；沒有聲部時什麼都不加"""
    if voices:
        add_score(batch, edition_id, movement_id, md5=_md5(edition_id, movement_id))
    for order, voice in enumerate(voices, start=1):
        batch.add(SHEET_PARTS, {
            "edition_id": edition_id, "movement_id": movement_id, "instrument_name": voice, "sort_order": str(order),
            "md5": "" if voice in lacking else _md5(edition_id, movement_id, voice),
        })


def _md5(*names: str) -> str:
    """一份譜的內容；每份都不同"""
    return hashlib.md5("/".join(names).encode()).hexdigest()
