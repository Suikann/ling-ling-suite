# -*- coding: utf-8 -*-
"""
譜庫目錄的工作表怎麼排：給人看的在前面，程式用的隱藏起來並設編輯警告

人看得到的依序是 FRONT_SHEETS：給人看的頁（core/catalog_pages.py 的 PAGES）、社團設定、聲部組對照；其餘 SHEET_HEADERS 的
工作表都是程式用的（is_internal）。人自己加的工作表（名稱不認得的）不動。打開譜庫時由 layout_change 看著現在的樣子算出
要改的：舊版泠靈建的、或被人取消隱藏的程式用工作表再隱藏，先後不對時把看得到的排到最前面；都對時沒有要改的。

使用範例：
    from core.catalog_layout import SheetState, is_internal, layout_change
    change = layout_change([SheetState("曲目"), SheetState("曲目總覽")])
    change.hide     # ("曲目",)
    change.order    # ()：先後對，不必排
"""
from dataclasses import dataclass
from typing import Sequence, Tuple

from core.catalog_constants import SHEET_CLUB_SETTINGS, SHEET_HEADERS, SHEET_SECTIONS
from core.catalog_pages import PAGES

# 人看得到的工作表，依先後
FRONT_SHEETS: Tuple[str, ...] = (*(page.title for page in PAGES), SHEET_CLUB_SETTINGS, SHEET_SECTIONS)


@dataclass(frozen=True)
class SheetState:
    """試算表裡現在的一張工作表

    Attributes:
        title: 名稱
        hidden: 是不是隱藏的
        warned: 整張設了編輯警告（或保護）沒有
    """
    title: str
    hidden: bool = False
    warned: bool = False


@dataclass(frozen=True)
class LayoutChange:
    """工作表的排法要改的；都空著時不必改

    Attributes:
        hide: 要隱藏的工作表
        warn: 要整張設編輯警告的工作表
        order: 依這個先後排到最前面的工作表；先後已經對時為空
    """
    hide: Tuple[str, ...] = ()
    warn: Tuple[str, ...] = ()
    order: Tuple[str, ...] = ()

    @property
    def changed(self) -> bool:
        """有沒有要改的"""
        return bool(self.hide or self.warn or self.order)


def is_internal(sheet: str) -> bool:
    """是不是程式用的工作表：人不必看，也不在那裡改"""
    return sheet in SHEET_HEADERS and sheet not in FRONT_SHEETS


def layout_change(sheets: Sequence[SheetState]) -> LayoutChange:
    """看著現在的工作表算出要改的

    Args:
        sheets: 試算表的全部工作表，依先後；同一次寫入要建立的也算在內，照建好之後的樣子
    """
    internal = [sheet for sheet in sheets if is_internal(sheet.title)]
    front = [sheet.title for sheet in sheets if sheet.title in FRONT_SHEETS]
    ordered = sorted(front, key=FRONT_SHEETS.index)
    return LayoutChange(
        tuple(sheet.title for sheet in internal if not sheet.hidden),
        tuple(sheet.title for sheet in internal if not sheet.warned),
        tuple(ordered) if front != ordered else (),
    )
