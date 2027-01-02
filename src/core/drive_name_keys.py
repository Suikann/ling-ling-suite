# -*- coding: utf-8 -*-
"""
Drive 上的哪一個檔或資料夾：名稱以什麼認（core/catalog_drive_names.py、core/catalog_renames.py）

就是一段文字，記在 CatalogState 的 named、renaming 與 folders，存得進 catalog.json。

使用範例：
    movement_key("e1", "m1")                   # "movement/e1/m1"
    NameKey("movement/e1/m1").movement_id      # "m1"
"""
from enum import Enum
from functools import cached_property


class Kind(str, Enum):
    """是哪一種的名稱；值是鍵的開頭，寫在 catalog.json 裡"""
    PIECE = "piece"        # 曲目資料夾
    EDITION = "edition"    # 版本的子資料夾
    MOVEMENT = "movement"  # 一個版本裡，樂章的子資料夾
    FILE = "file"          # 一份譜
    PLACE = "place"        # 一份譜放在哪個樂章的子資料夾；不是名稱，是要搬
    LEFT = "left"          # 沒有登記了的檔，上次放在哪幾個資料夾；以 Drive 檔的 ID 認，又登記回來時接著搬
    CALLED = "called"      # 沒有登記了的檔，泠靈取過哪些檔名
    SETTLE = "settle"      # 一個樂章的子資料夾要看一下；不是名稱（core/movement_folders.py）


class NameKey(str):
    """Drive 上哪一個檔或資料夾的名稱：「哪一種/編號」，樂章的是「movement/版本/樂章」。就是文字，存得進 catalog.json。

    拆開的記著：每改一格都要看過整個譜庫的名稱。
    """

    @cached_property
    def kind(self) -> Kind:
        """哪一種"""
        return Kind(self.split("/", 1)[0])

    @cached_property
    def row_id(self) -> str:
        """哪一列：曲目、分譜，或版本（樂章的也是版本）"""
        return self.split("/", 2)[1] if self.kind in (Kind.MOVEMENT, Kind.SETTLE) else self.split("/", 1)[1]

    @cached_property
    def movement_id(self) -> str:
        """樂章的是哪個樂章；其他的是空字串"""
        return self.split("/", 2)[2] if self.kind in (Kind.MOVEMENT, Kind.SETTLE) else ""


def _key(kind: Kind, *ids: str) -> NameKey:
    """一個鍵"""
    return NameKey("/".join((kind.value, *ids)))


def piece_key(piece_id: str) -> NameKey:
    """曲目資料夾"""
    return _key(Kind.PIECE, piece_id)


def edition_key(edition_id: str) -> NameKey:
    """版本的子資料夾"""
    return _key(Kind.EDITION, edition_id)


def movement_key(edition_id: str, movement_id: str) -> NameKey:
    """一個版本裡，樂章的子資料夾"""
    return _key(Kind.MOVEMENT, edition_id, movement_id)


def file_key(part_id: str) -> NameKey:
    """一份譜"""
    return _key(Kind.FILE, part_id)


def place_key(part_id: str) -> NameKey:
    """一份譜放在哪個樂章的子資料夾"""
    return _key(Kind.PLACE, part_id)


def left_key(file_id: str) -> NameKey:
    """沒有登記了的檔，上次放在哪裡"""
    return _key(Kind.LEFT, file_id)


def called_key(file_id: str) -> NameKey:
    """沒有登記了的檔，取過哪些檔名"""
    return _key(Kind.CALLED, file_id)


def settle_key(edition_id: str, movement_id: str) -> NameKey:
    """一個版本裡，要看一下的樂章的子資料夾"""
    return _key(Kind.SETTLE, edition_id, movement_id)
