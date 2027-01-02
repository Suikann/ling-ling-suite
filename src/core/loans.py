# -*- coding: utf-8 -*-
"""
外借的規則：標不可外借、記一筆借給誰、刪掉記錯的、匯出時順便記的

不可外借與外借紀錄都跟著版本，同一個版本的樂章一起算。紀錄是外借紀錄工作表的一列；版本、曲目刪掉了紀錄照樣留著，記著是哪一首、
那時叫什麼（core/score_edits.py、catalog_gone_titles.py），拿回來就接得上。

每個規則看著 SheetEdits 裡現在的內容放進改動，同 core/concerts.py。匯出一次、一個版本記一筆，「給了什麼」寫哪個樂章幾份
（Given、given_text）；寫到一半、之後接著寫的加在同一筆（GivenLoan）。看的在 core/loan_view.py。

使用範例：
    set_not_for_loan(edits, "p1", "e2", True)
    add_loan(edits, "p1", "e1", "某某高中國樂社", "2025-09-03", "Ⅳ 水鄉綠野　18 份")
"""
from dataclasses import dataclass
from typing import TYPE_CHECKING, Dict, Iterable, List, Mapping, Sequence, Tuple

from core.catalog_constants import (
    CATALOG_TRUE, SHEET_COMPOSERS, SHEET_EDITIONS, SHEET_LOANS, SHEET_MOVEMENTS, SHEET_PARTS, SHEET_PIECES,
)
from core.catalog_display import piece_texts
from core.catalog_edits import SheetEdits
from core.catalog_gone_titles import gone_edition
from core.catalog_models import Composer, Piece, is_true, sort_order_key
from core.catalog_rows import models_of, numbered_records
from core.locale import t_in
from core.movement_names import movement_numeral, movement_title
from core.voice_edits import NotThere, edition_to_edit

if TYPE_CHECKING:
    from core.catalog_view import CatalogView


class BadLoan(Exception):
    """沒有寫借給誰，不記"""


class EditionNotForLoan(Exception):
    """這個版本標了不可外借，不記"""


# --- 改 ---

def set_not_for_loan(edits: SheetEdits, piece_id: str, edition_id: str, closed: bool) -> str:
    """標一個版本不可外借，或拿掉；回傳是哪個版本，還沒有版本的曲目新增一個

    Args:
        edits: 這次改動
        piece_id: 哪一首
        edition_id: 哪個版本；還沒有版本的是空字串
        closed: 不可外借

    Raises:
        NotThere: 曲目或版本已經不在
    """
    edition_id = _edition(edits, piece_id, edition_id)
    row, record = _find(edits, SHEET_EDITIONS, edition_id)
    if is_true(record["not_for_loan"]) != closed:
        edits.set(SHEET_EDITIONS, row, "not_for_loan", CATALOG_TRUE if closed else "")
    return edition_id


def add_loan(edits: SheetEdits, piece_id: str, edition_id: str, borrower: str, day: str = "", items: str = "") -> str:
    """記一筆借給誰，回傳它的編號

    Args:
        edits: 這次改動
        piece_id: 哪一首
        edition_id: 哪個版本；還沒有版本的是空字串
        borrower: 借給誰
        day: 哪一天，「年-月-日」；不知道的是空字串
        items: 給了什麼

    Raises:
        BadLoan: 沒有寫借給誰
        EditionNotForLoan: 這個版本不可外借
        NotThere: 曲目或版本已經不在
    """
    if not borrower.strip():
        raise BadLoan
    edition_id = _edition(edits, piece_id, edition_id)
    if is_true(_find(edits, SHEET_EDITIONS, edition_id)[1]["not_for_loan"]):
        raise EditionNotForLoan
    return edits.add(SHEET_LOANS, {
        "edition_id": edition_id, "date": day.strip(), "borrower": borrower.strip(), "items": items.strip(),
    })


def remove_loan(edits: SheetEdits, loan_id: str) -> None:
    """刪掉一筆

    Raises:
        NotThere: 這一筆已經不在
    """
    edits.delete(SHEET_LOANS, _find(edits, SHEET_LOANS, loan_id)[0])


def _edition(edits: SheetEdits, piece_id: str, edition_id: str) -> str:
    """要記在哪個版本；一個都沒有的曲目新增一個"""
    edition_id = edition_to_edit(edits, piece_id, "", edition_id)
    edits.show_changes()
    return edition_id


def _find(edits: SheetEdits, sheet: str, row_id: str) -> Tuple[int, Mapping[str, str]]:
    """一列的列號與內容

    Raises:
        NotThere: 已經不在
    """
    for number, record in numbered_records(edits.tables[sheet], sheet):
        if record["id"] == row_id:
            return number, record
    raise NotThere(row_id)


# --- 匯出時順便記的 ---

@dataclass(frozen=True)
class Given:
    """給出去的一份譜，照匯出那時的

    Attributes:
        part_id: 分譜的編號
        edition_id: 哪個版本
        piece_title: 哪一首：顯示文字，版本已經不在時記在紀錄上，下面兩個也是
        movement: 哪個樂章：「Ⅳ 水鄉綠野」，整首的寫「整首」；沒有分樂章的是空字串
        order: 那個樂章排第幾，整首在最前面
        edition_title: 那個版本的名稱；沒有名稱的是空字串
        piece_id: 哪一首
    """
    part_id: str
    edition_id: str
    piece_title: str
    movement: str = ""
    order: int = 0
    edition_title: str = ""
    piece_id: str = ""


@dataclass(frozen=True)
class GivenLoan:
    """一次匯出、一個版本記下的那一筆

    Attributes:
        loan_id: 外借紀錄的編號
        items: 記的時候「給了什麼」寫什麼；之後不同的是人改過
        given: 算在裡面的每一份
    """
    loan_id: str
    items: str
    given: Tuple[Given, ...]


def given_from(view: "CatalogView", part_ids: Iterable[str]) -> Dict[str, Given]:
    """這幾份譜是哪個版本、哪個樂章的：分譜的編號 → 是什麼；已經不在的不在裡面

    Args:
        view: 匯出時看到的譜庫
        part_ids: 分譜的編號
    """
    rows, found = view.rows, {}
    titles = piece_texts(
        models_of(rows[SHEET_PIECES].values(), Piece), models_of(rows[SHEET_COMPOSERS].values(), Composer), view.locale,
    )
    ordered = sorted(rows[SHEET_MOVEMENTS].values(), key=lambda row: sort_order_key(row["sort_order"]))
    orders = {row["id"]: number for number, row in enumerate(ordered, start=1)}
    in_movements = {row["piece_id"] for row in ordered}
    for part_id in part_ids:
        part = rows[SHEET_PARTS].get(part_id)
        edition = rows[SHEET_EDITIONS].get(part["edition_id"]) if part is not None else None
        if edition is None:
            continue
        movement = rows[SHEET_MOVEMENTS].get(part["movement_id"])
        if movement is not None:
            text = movement_title("", movement_numeral(movement["movement_number"]), movement["name"].strip())
        else:
            text = t_in(view.locale, "library.whole") if edition["piece_id"] in in_movements else ""
        found[part_id] = Given(
            part_id, edition["id"], titles.get(edition["piece_id"], ""), text, orders.get(part["movement_id"], 0),
            edition["edition_label"].strip(), edition["piece_id"],
        )
    return found


def given_text(given: Iterable[Given], locale: str) -> str:
    """「給了什麼」：哪個樂章幾份，依樂章的順序；沒有分樂章的只寫幾份。同一份只算一次"""
    counts: Dict[Tuple[int, str], int] = {}
    for each in {each.part_id: each for each in given}.values():
        counts[(each.order, each.movement)] = counts.get((each.order, each.movement), 0) + 1
    return t_in(locale, "loans.items.join").join(
        t_in(locale, "loans.items.movement", movement=movement, count=count) if movement else t_in(locale, "loans.items", count=count)
        for (_order, movement), count in sorted(counts.items())
    )


def record_given(
    edits: SheetEdits, borrower: str, day: str, given: Sequence[Given], before: Mapping[str, GivenLoan],
) -> Dict[str, GivenLoan]:
    """記下匯出給了誰：一個版本一筆。已經給出去了，那個版本後來不可外借、刪掉了也照樣記

    之前記的那一筆還在、也沒有人改過的，這次的加在同一筆；刪掉、復原了的，連同之前的重新記一筆；人改過的留著，這次的另外記。

    Args:
        edits: 這次改動
        borrower: 借給誰
        day: 今天，「年-月-日」
        given: 這次寫好的
        before: 同一次匯出、借給同一個人的，之前記下的：版本 → 那一筆

    Returns:
        現在記著的：版本 → 那一筆
    """
    records = {record["id"]: (row, record) for row, record in numbered_records(edits.tables[SHEET_LOANS], SHEET_LOANS)}
    editions = {record["id"] for _row, record in numbered_records(edits.tables[SHEET_EDITIONS], SHEET_EDITIONS)}
    groups: Dict[str, List[Given]] = {}
    for each in given:
        groups.setdefault(each.edition_id, []).append(each)
    after = dict(before)
    for edition_id, group in groups.items():
        kept = before.get(edition_id)
        row, record = records.get(kept.loan_id, (0, None)) if kept is not None else (0, None)
        is_theirs = record is not None and (record["items"], record["borrower"]) != (kept.items, borrower)
        together = tuple(group) if kept is None or is_theirs else (*kept.given, *group)
        items = given_text(together, edits.locale)
        if record is not None and not is_theirs:
            if items != kept.items:
                edits.set(SHEET_LOANS, row, "items", items)
            loan_id = kept.loan_id
        else:
            first = group[0]
            loan_id = edits.add(SHEET_LOANS, {
                "edition_id": edition_id, "date": day, "borrower": borrower, "items": items,
                **({} if edition_id in editions else gone_edition(first.piece_title, first.edition_title, first.piece_id)),
            })
        after[edition_id] = GivenLoan(loan_id, items, together)
    return after
