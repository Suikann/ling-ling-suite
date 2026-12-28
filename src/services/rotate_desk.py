# -*- coding: utf-8 -*-
"""
旋轉的工作檯（CatalogCore.rotating）：按一下就記下，停手或離開那一份時才存成一份新的譜

人看到的要馬上轉、當掉不能白做，又不能每按一下就多一份以前的譜、多傳一次，所以分成兩段：

- turn：只記下按了哪幾頁、轉幾度，寫進譜庫資料夾的 rotating.json。譜還是原本那一份，畫面照 angles 轉著給人看
- save：照記下的轉好，成為譜庫裡新的一份：一步復原、一份以前的譜、傳一次。轉了又轉回原本的等於沒有轉，什麼都不改

一次只有一份轉到一半，轉別份之前先存好。人接著改別的、別處換掉了這一份時由譜庫核心先存好（CatalogCore._put_in_place），其他地方不必管；
背後匯入、別處改了別的都不打斷，連續轉才是一份。按「復原」時還沒存的一次拿掉一下，存好了的是整個改回去。上次當掉、沒存到的，打開譜庫時存好。

使用範例：
    core.rotating.turn(voice.part_id, voice.md5, [0], TURN_LEFT)
    core.rotating.angles(voice.part_id)   # {0: 270}
    core.rotating.save()
"""
import hashlib
import threading
from typing import Callable, ContextManager, Dict, List, Mapping, Optional, Sequence, Tuple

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
        self, store: LocalCatalog, contents: ContextManager, content_of: Callable[[str], str],
        put: Callable[[str, str, str, bytes], None], changed: Callable[[], None], draft: Optional[TurnDraft],
    ):
        """
        Args:
            store: 這台電腦上的檔
            contents: 拿著時譜庫的內容不會換
            content_of: 一份分譜現在的內容（MD5）；不在、沒有譜時為空字串
            put: 把一份分譜換成轉好的：分譜的編號、從哪一份內容轉來的、轉好的 MD5 與內容；已經換過時丟出 NotThere
            changed: 按了、復原了一下，或丟掉了；畫面要重畫
            draft: 上次關掉或當掉時沒存到的
        """
        self._store, self._contents, self._content_of, self._put, self._changed = store, contents, content_of, put, changed
        self._lock = threading.RLock()  # 存好要一點時間：這時按的等它存完，再加在存好的那一份上。先拿它，再拿 contents
        self._draft, self._is_saving = draft, False
        self._unkept: Optional[OSError] = None  # 按的沒有記進這台電腦的原因；記好了時為 None
        self._lost: List[str] = []              # 轉不了、已經丟掉的是哪幾份，還沒跟人說
        self._made: Dict[str, Tuple[str, Mapping[int, int]]] = {}  # 打開之後轉好的：內容 → 從哪一份、轉了幾度

    # --- 現在的樣子 ---

    @property
    def waiting(self) -> str:
        """轉了還沒存的是哪一份（分譜的編號）；沒有時為空字串"""
        draft = self._current()
        return draft.part_id if draft is not None and draft.angles else ""

    @property
    def on_desk(self) -> str:
        """記著哪一份按過的，連同轉回原本的、都復原掉還能重做的；沒有時為空字串"""
        draft = self._current()
        return draft.part_id if draft is not None else ""

    @property
    def not_kept(self) -> Optional[OSError]:
        """按過的沒有記進這台電腦（例如磁碟滿了），這時關掉或當掉就沒有了，為什麼；都記好了，或沒有要存的時為 None"""
        return self._unkept if self.waiting else None

    def take_lost(self) -> Tuple[str, ...]:
        """轉不了、按過的已經丟掉的是哪幾份（分譜的編號），跟人說一聲；拿過就不再給"""
        return tuple(self._lost.pop(0) for _each in range(len(self._lost)))  # 不拿鎖：背後可能正在存，畫面不等它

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
            if self.on_desk != part_id:
                self.save()
            with self._contents:  # 看著是哪一份才記下，背後不能剛好在這時換掉它
                now = self._content_of(part_id)
                if not now or self.look(part_id, now)[0] != self.look(part_id, md5)[0]:
                    raise NotThere(part_id)
                self._draft = (self._current() or TurnDraft(part_id, now)).pressed(pages, angle)
            self._note()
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
            if self._is_saving:
                return
            if draft is None:
                if self._unkept is not None:  # 上次沒拿掉的還在，下次打開會以為是還沒存的
                    self._note()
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
                self._lost.append(draft.part_id)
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
        """換成這一個，記進這台電腦"""
        self._draft = draft
        self._note()

    def _note(self) -> None:
        """記進這台電腦；寫不進去時按過的還在，由 not_kept 說，下次再記"""
        try:
            self._store.save_turns(self._draft)
            self._unkept = None
        except OSError as error:
            self._unkept = error
