# -*- coding: utf-8 -*-
"""
匯出給別團時順便記的外借：寫好的才記，一次匯出、一個版本一筆

記在寫檔的那一條執行緒：整批寫完、停下來或寫不下去的那一刻一次記好，視窗關了、人去別頁都不影響；寫到一半程式當掉的，寫出去的
沒有記。寫不進這台電腦時不丟例外：還沒記的留著，下次一起記。怎麼記在 core/loans.py 的 record_given。

使用範例：
    handover = Handover(core)                       # 一次匯出一個
    handover.give("某某高中國樂社", written)         # 寫好的；沒寫完、接著寫的加在同一筆
    handover.owed or handover.give()                # 沒記成的再記一次
"""
import threading
from typing import Dict, List, Mapping, Optional, Sequence, Set, Tuple

from core.catalog_constants import SHEET_LOANS
from core.loans import Given, GivenLoan
from services.catalog_core import CatalogCore, CatalogReadOnly


class Handover:
    """一次匯出給出去的：寫好的記成外借。沒寫完、接著寫的加在同一筆；沒記成的留著，下次一起記"""

    def __init__(self, core: CatalogCore):
        """
        Args:
            core: 從哪個譜庫匯出的
        """
        self._core = core
        self._lock = threading.Lock()  # 寫檔的在背景，再試一次的在畫面那一條
        self._loans: Dict[str, Dict[str, GivenLoan]] = {}  # 借給誰 → 版本 → 記下的那一筆
        self._owed: Dict[str, List[Given]] = {}            # 借給誰 → 給出去了、還沒記下的
        self._recorded_at: Optional[int] = None            # 剛記下時譜庫改到第幾次；那一次沒有多記什麼時為 None
        self.error: Optional[Exception] = None             # 最近一次沒記成的原因：CatalogReadOnly 或 OSError

    @property
    def owed(self) -> Tuple[str, ...]:
        """還沒記成的是借給誰的"""
        return tuple(self._owed)

    @property
    def is_given(self) -> bool:
        """這一次匯出給過別人了，連同沒記成的"""
        return bool(self._loans or self._owed)

    def give(self, borrower: str = "", given: Sequence[Given] = (), before: Sequence[Given] = ()) -> bool:
        """記下寫好的這幾份，連同之前沒記成的；同一份只算一次，換了資料夾從頭寫也是。沒有填借給誰的不記

        Args:
            borrower: 借給誰
            given: 這次寫好的
            before: 同一個資料夾裡之前寫好的：那時還沒填借給誰、記錯了又復原掉的，這次一起算；已經記給別人的不算

        Returns:
            都記下了；沒記成的還留著，原因在 error
        """
        with self._lock:
            borrower, self.error, self._recorded_at = borrower.strip(), None, None
            if borrower and given:
                theirs = self._given_to_others(borrower)
                self._owed.setdefault(borrower, []).extend((*(each for each in before if each.part_id not in theirs), *given))
            try:
                for each in tuple(self._owed):
                    before = self._loans.get(each, {})
                    self._loans[each] = self._core.record_given(each, self._owed[each], before)
                    if _written(self._loans[each]) != _written(before):
                        self._recorded_at = self._core.turns
                    del self._owed[each]
            except (CatalogReadOnly, OSError) as error:
                self.error = error
        return self.error is None

    def is_last_of(self, core: CatalogCore) -> bool:
        """最近一次 give 記下的，是這個譜庫最近改的一件：現在復原的就是它"""
        return self._core is core and self._recorded_at == core.turns

    def forget(self) -> None:
        """沒記成的不記了"""
        with self._lock:
            self._owed, self.error = {}, None

    def _given_to_others(self, borrower: str) -> Set[str]:
        """這一次匯出裡給了別人、那一筆還在或還沒記成的（分譜的編號）"""
        records = self._core.view.rows[SHEET_LOANS]
        loans = (loan for name, found in self._loans.items() if name != borrower for loan in found.values() if loan.loan_id in records)
        owed = (each for name, found in self._owed.items() if name != borrower for each in found)
        return {each.part_id for each in (*owed, *(each for loan in loans for each in loan.given))}


def _written(loans: Mapping[str, GivenLoan]) -> Dict[str, Tuple[str, str]]:
    """記在譜庫裡的：版本 → 哪一筆、給了什麼"""
    return {edition_id: (loan.loan_id, loan.items) for edition_id, loan in loans.items()}
