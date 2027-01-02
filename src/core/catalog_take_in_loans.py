# -*- coding: utf-8 -*-
"""
收進外借：既有的列改過的格子，與新增的列登記成外借紀錄

頁上一列是一個版本借出一次。曲名與版本是哪一首、哪個版本在 core/catalog_take_in_titles.py，一定要知道是哪個版本：那一首有兩個以上而沒寫的
由人選，一個都沒有的替它新增一個。日期怎麼讀跟演出同一套（core/catalog_performances.py）。標了不可外借的版本照樣收：人記的是已經給出去的。

使用範例：
    from core.catalog_take_in_loans import take_loans
    take_loans(turn)
"""
from functools import partial
from typing import Dict, Optional, Sequence

from core.catalog_constants import SHEET_EDITIONS, SHEET_LOANS
from core.catalog_gone_titles import gone_edition
from core.catalog_models import Edition, Loan
from core.catalog_page_compare import ShownRow
from core.catalog_pages import CatalogContent, PageRow
from core.catalog_performances import parse_performance_date
from core.catalog_register import add_editions
from core.catalog_rows import numbered_models
from core.catalog_take_in_report import AddedKind
from core.catalog_take_in_titles import Pointed, Titles, repointed
from core.catalog_take_in_turn import NewRow, Turn, required_text

# 欄的鍵 → 外借紀錄的欄
_FIELDS = {"date": "date", "borrower": "borrower", "items": "items", "notes": "notes"}


def take_loans(turn: Turn) -> None:
    """收進外借；曲目總覽先收，同一次新增的曲目這裡就對得到"""
    readers = {"piece": required_text, "date": lambda cell: parse_performance_date(cell.text)}
    titles = Titles(turn)
    edits = turn.edited(readers)
    groups = turn.agreed([edit for edit in edits if edit.column.key in _FIELDS], lambda edit: edit.row.id)
    piece_of = {each.id: piece_id for piece_id, editions in turn.content.editions_of.items() for each in editions}
    pointed = repointed(turn, titles, [edit for edit in edits if edit.column.key not in _FIELDS], {
        loan.id: Pointed(piece_of.get(loan.edition_id, loan.piece_id), loan.edition_id) for loan in turn.content.loans
    }, partial(_edition_of, turn, titles))
    for row, loan in numbered_models(turn.edits.tables[SHEET_LOANS], SHEET_LOANS, Loan):
        for key, column in _FIELDS.items():
            if (loan.id, key) in groups:
                turn.edits.set(SHEET_LOANS, row, column, str(groups[(loan.id, key)][0].value).strip())
        if loan.id in pointed:
            turn.edits.set(SHEET_LOANS, row, "edition_id", pointed[loan.id][0].edition_id)
            for column, value in gone_edition("", "", "").items():  # 原本的版本已經刪掉的，現在指到還在的
                if getattr(loan, column) != value:
                    turn.edits.set(SHEET_LOANS, row, column, value)
    turn.edits.show_changes()
    registered = _register_loans(turn, titles, turn.added(readers, ("piece",)))
    turn.ask_about_missing()
    content = CatalogContent(turn.edits.tables, turn.edits.locale)
    for group in (*groups.values(), *([edit] for _place, typed in pointed.values() for edit in typed)):
        turn.accept(group, content, {})
    for loan_id, row in registered.items():
        turn.accept_added(row, loan_id, AddedKind.LOAN, content, _FIELDS)


def _edition_of(turn: Turn, titles: Titles, shown: ShownRow, piece_id: str, label: str, row: Optional[PageRow] = None) -> Optional[str]:
    """填的版本是哪一個，引數與回傳同 Titles.edition；曲目還沒有版本時新增它的第一個"""
    if titles.editions_of(piece_id):
        return titles.edition(shown, piece_id, label, row, needed=True)
    edition = Edition(turn.edits.new_id(SHEET_EDITIONS), piece_id, edition_label=label.strip())
    titles.add_edition(edition)
    add_editions(turn.edits, [{"id": edition.id, "piece_id": piece_id, "edition_label": edition.edition_label}])
    turn.edits.show_changes()
    return edition.id


def _register_loans(turn: Turn, titles: Titles, rows: Sequence[NewRow]) -> Dict[str, NewRow]:
    """把人新增的列登記成外借紀錄；曲名或版本對不上的整列不收，等人選

    Returns:
        登記好的編號 → 哪一列
    """
    registered: Dict[str, NewRow] = {}
    for row in rows:
        piece_id = titles.piece(row.shown, str(row.values["piece"]))
        edition_id = _edition_of(turn, titles, row.shown, piece_id, str(row.values.get("label", ""))) if piece_id is not None else None
        if edition_id is not None:
            registered[turn.edits.add(SHEET_LOANS, {
                "edition_id": edition_id, **{column: str(row.values.get(key, "")).strip() for key, column in _FIELDS.items()},
            })] = row
    turn.edits.show_changes()
    return registered
