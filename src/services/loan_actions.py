# -*- coding: utf-8 -*-
"""
譜庫核心的外借：標不可外借、記一筆借給誰、刪掉記錯的，與匯出時順便記的；CatalogCore 的一部分，分開放才看得完

規則在 core/loans.py，看的是 CatalogView.loans、PieceEntry.lendable 與 PieceView.not_for_loan。每一種都復原得回來，回到那一首的曲目資訊。

使用範例：
    core.set_not_for_loan(piece.id, piece.edition_id, True)
    loan_id = core.lend(piece.id, piece.edition_id, "某某高中國樂社", "2025-09-03")
    handover = Handover(core)                      # 一次匯出一個
    handover.give("某某高中國樂社", written)        # 寫好的記成外借；沒寫完、接著寫的加在同一筆
"""
import threading
from typing import TYPE_CHECKING, Dict, List, Mapping, Sequence, Tuple

from core.catalog_constants import SHEET_EDITIONS, SHEET_LOANS
from core.catalog_steps import Area, Spot
from core.loans import Given, GivenLoan, add_loan, record_given, remove_loan, set_not_for_loan

if TYPE_CHECKING:
    from services.catalog_core import CatalogCore


class LoanActions:
    """譜庫核心的外借；丟得出 NotThere（已經不在）、CatalogReadOnly 與 OSError（寫不進這台電腦）"""

    def set_not_for_loan(self: "CatalogCore", piece_id: str, edition_id: str, closed: bool) -> None:
        """標一個版本不可外借，或拿掉；還沒有版本的曲目 edition_id 是空字串"""
        self._change(lambda edits: set_not_for_loan(edits, piece_id, edition_id, closed), self._at_edition)

    def lend(self: "CatalogCore", piece_id: str, edition_id: str, borrower: str, date: str = "", items: str = "") -> str:
        """記一筆，回傳它的編號；date 是「年-月-日」。沒有寫借給誰時丟出 BadLoan，不可外借的丟出 EditionNotForLoan"""
        return self._change(
            lambda edits: add_loan(edits, piece_id, edition_id, borrower, date, items),
            lambda loan_id: self._at_edition(edition_id, piece_id),
        )

    def remove_loan(self: "CatalogCore", loan_id: str) -> None:
        """刪掉一筆，30 天內拿得回來"""
        edition_id = self._state.rows[SHEET_LOANS].get(loan_id, {}).get("edition_id", "")
        self._change(lambda edits: remove_loan(edits, loan_id), lambda _done: self._at_edition(edition_id))

    def record_given(
        self: "CatalogCore", borrower: str, given: Sequence[Given], before: Mapping[str, GivenLoan],
    ) -> Dict[str, GivenLoan]:
        """匯出給了誰，一個版本一筆，一次算一步（core/loans.py 的 record_given）；一次匯出的都經 Handover"""
        return self._change(
            lambda edits: record_given(edits, borrower, self.today.isoformat(), given, before),
            lambda _done: self._at_edition(given[0].edition_id if given else ""),
        )

    def _at_edition(self: "CatalogCore", edition_id: str, piece_id: str = "") -> Spot:
        """一個版本的曲目資訊；曲目已經不在的只說是哪一頁"""
        found = self._state.rows[SHEET_EDITIONS].get(edition_id, {}).get("piece_id", piece_id)
        return Spot(Area.INFO, found, edition_id=self._told_edition(edition_id)) if found else Spot()


class Handover:
    """一次匯出給出去的：寫好的記成外借。沒寫完、接著寫的加在同一筆；沒記成的留著，下次一起記"""

    def __init__(self, core: "CatalogCore"):
        """
        Args:
            core: 從哪個譜庫匯出的
        """
        self._core = core
        self._lock = threading.Lock()  # 寫檔的在背景，再試一次的在畫面那一條
        self._loans: Dict[str, Dict[str, GivenLoan]] = {}  # 借給誰 → 版本 → 記下的那一筆
        self._owed: Dict[str, List[Given]] = {}            # 借給誰 → 給出去了、還沒記下的

    @property
    def owed(self) -> Tuple[str, ...]:
        """還沒記成的是借給誰的"""
        return tuple(self._owed)

    def give(self, borrower: str = "", given: Sequence[Given] = ()) -> None:
        """記下寫好的這幾份，連同之前沒記成的；沒有填借給誰的不記

        Raises:
            CatalogReadOnly: 這次不能改譜庫；都還留著
            OSError: 寫不進這台電腦；都還留著
        """
        with self._lock:
            borrower = borrower.strip()
            if borrower and given:
                self._owed.setdefault(borrower, []).extend(given)
            for each in tuple(self._owed):
                self._loans[each] = self._core.record_given(each, self._owed[each], self._loans.get(each, {}))
                del self._owed[each]
