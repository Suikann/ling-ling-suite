# -*- coding: utf-8 -*-
"""
旋轉的工作檯（CatalogCore.rotating）：按一下就記下，停手或離開那一份時才存成一份新的譜

人看到的要馬上轉、當掉不能白做，又不能每按一下就多一份以前的譜、多傳一次，所以分成兩段：

- turn：只記下按了哪幾頁、轉幾度，寫進譜庫資料夾的 rotating.json。譜還是原本那一份，畫面照 angles 轉著給人看
- save：照記下的轉好，成為譜庫裡新的一份：一步復原、一份以前的譜、傳一次。轉了又轉回原本的等於沒有轉，什麼都不改

一次只有一份轉到一半：要改別的（CatalogCore._apply）、收進別台改的、轉別份之前都先存好，所以其他地方不必管。按「復原」時還沒存的
一次拿掉一下，存好了的是整個改回去。上次當掉、沒存到的，打開譜庫時存好。

使用範例：
    core.rotating.turn(voice.part_id, voice.md5, [0], TURN_LEFT)
    core.rotating.angles(voice.part_id)   # {0: 270}
    core.rotating.save()
"""
import hashlib
import threading
from typing import Callable, Dict, Mapping, Optional, Sequence, Tuple

from core.score_turns import Press, TurnDraft, added_up
from core.voice_edits import NotThere
from services.local_catalog import LocalCatalog
from services.pdf_service import DefectivePdf, turned_pdf

# 一份譜看起來是什麼樣子：從哪一份內容轉來的，每一頁轉了幾度
Look = Tuple[str, Tuple[Tuple[int, int], ...]]


class CannotTurn(Exception):
    """這份譜轉不了：讀不到，或檔案有問題；按過的已經丟掉，譜維持原本的樣子

    Attributes:
        part_id: 哪一份
    """

    def __init__(self, part_id: str):
        """
        Args:
            part_id: 分譜的編號
        """
        super().__init__(part_id)
        self.part_id = part_id


class RotateDesk:
    """旋轉的工作檯"""

    def __init__(
        self, store: LocalCatalog, content_of: Callable[[str], str], put: Callable[[str, str, str, bytes], None],
        changed: Callable[[], None], draft: Optional[TurnDraft],
    ):
        """
        Args:
            store: 這台電腦上的檔
            content_of: 一份分譜現在的內容（MD5）；不在、沒有譜時為空字串
            put: 把一份分譜換成轉好的：分譜的編號、從哪一份內容轉來的、轉好的 MD5 與內容；已經換過時丟出 NotThere
            changed: 按了、復原了一下，或丟掉了；畫面要重畫
            draft: 上次關掉或當掉時沒存到的
        """
        self._store, self._content_of, self._put, self._changed = store, content_of, put, changed
        self._lock = threading.RLock()  # 存好要一點時間：這時按的等它存完，再加在存好的那一份上
        self._draft, self._is_saving = draft, False
        self._made: Dict[str, Tuple[str, Mapping[int, int]]] = {}  # 打開之後轉好的：內容 → 從哪一份、轉了幾度

    # --- 現在的樣子 ---

    @property
    def waiting(self) -> str:
        """轉了還沒存的是哪一份（分譜的編號）；沒有時為空字串"""
        draft = self._current()
        return draft.part_id if draft is not None and draft.angles else ""

    def angles(self, part_id: str) -> Mapping[int, int]:
        """這一份還沒存的，每一頁轉了幾度（順時針）；沒轉的頁不列"""
        draft = self._current()
        return draft.angles if draft is not None and draft.part_id == part_id else {}

    def look(self, part_id: str, md5: str) -> Look:
        """一份譜看起來是什麼樣子：存好前後是同一個，才不會剛好存好就當成被換掉了

        Args:
            part_id: 分譜的編號
            md5: 內容
        """
        angles = self.angles(part_id) if self._content_of(part_id) == md5 else {}
        while md5 in self._made:
            md5, before = self._made[md5]
            angles = added_up(before, *(Press((page,), angle) for page, angle in angles.items()))
        return md5, tuple(sorted(angles.items()))

    @property
    def can_undo(self) -> bool:
        """最近做的是還沒存的一下"""
        draft = self._current()
        return draft is not None and bool(draft.presses)

    @property
    def can_redo(self) -> bool:
        """最近復原的是還沒存的一下"""
        draft = self._current()
        return draft is not None and bool(draft.taken_back)

    def _current(self) -> Optional[TurnDraft]:
        """轉到一半的；那一份已經換過、不在了時為 None"""
        draft = self._draft
        return draft if draft is not None and self._content_of(draft.part_id) == draft.md5 else None

    # --- 轉 ---

    def turn(self, part_id: str, md5: str, pages: Sequence[int], angle: int) -> None:
        """轉幾頁，馬上記下；別份還沒存的先存好

        Args:
            part_id: 分譜的編號
            md5: 人看到的是哪一份內容
            pages: 哪幾頁（從 0 起算）
            angle: 順時針幾度

        Raises:
            NotThere: 那一份已經不在，或換過了
            CannotTurn: 還沒存的別份轉不了，這一下沒有做
            OSError: 還沒存的別份寫不進這台電腦，這一下沒有做
        """
        with self._lock:
            draft = self._current()
            if draft is None or draft.part_id != part_id:
                self.save()
                draft = None
            now = self._content_of(part_id)
            if not now or self.look(part_id, now)[0] != self.look(part_id, md5)[0]:
                raise NotThere(part_id)
            self._keep((draft or TurnDraft(part_id, now)).pressed(pages, angle))
        self._changed()

    def undo(self) -> str:
        """拿掉還沒存的最後一下；回傳是哪一份，沒有時為空字串"""
        with self._lock:
            if not self.can_undo:
                return ""
            draft = self._draft.undone()
            self._keep(draft)
        self._changed()
        return draft.part_id

    def redo(self) -> str:
        """剛剛拿掉的再做一次；回傳是哪一份，沒有時為空字串"""
        with self._lock:
            if not self.can_redo:
                return ""
            draft = self._draft.redone()
            self._keep(draft)
        self._changed()
        return draft.part_id

    def save(self) -> None:
        """轉到一半的存成一份新的譜；沒有轉、轉回原本的樣子時什麼都不改。復原掉的不能再重做了

        Raises:
            CannotTurn: 轉不了，已經丟掉
            OSError: 讀不到或寫不進這台電腦；轉到一半的還在，之後再存
        """
        with self._lock:
            draft = self._draft
            if draft is None or self._is_saving:
                return
            angles = self._current().angles if self._current() is not None else {}
            if not angles:
                self._keep(None)
                return
            self._is_saving = True
            try:
                content = self._store.read_score(draft.md5)
                if content is None:
                    raise CannotTurn(draft.part_id)
                turned = turned_pdf(content, angles)
                made = hashlib.md5(turned).hexdigest()
                self._remember(made, draft.md5, angles)
                self._put(draft.part_id, draft.md5, made, turned)
            except (CannotTurn, DefectivePdf, NotThere) as error:
                self._keep(None)
                self._changed()
                raise CannotTurn(draft.part_id) from error
            finally:
                self._is_saving = False
            self._keep(None)

    def _remember(self, made: str, source: str, angles: Mapping[int, int]) -> None:
        """記下轉好的是從哪一份轉來的；轉回以前的某一份時不記，才不會繞圈"""
        before = source
        while before != made and before in self._made:
            before = self._made[before][0]
        if before != made:
            self._made[made] = source, angles

    def _keep(self, draft: Optional[TurnDraft]) -> None:
        """換成這一個，寫進這台電腦"""
        self._draft = draft
        self._store.save_turns(draft)
