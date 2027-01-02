# -*- coding: utf-8 -*-
"""
看譜上方的「放入譜」、「更多」與「太大，壓縮」：旋轉、換成別的譜、跟別的聲部對調、以前的譜、移到別首、刪除、壓縮

接起看譜那一欄（ui/app/score_pane.py）與譜庫核心。換一份譜要抄檔，在背景做；看以前的譜而這台電腦上沒有時，先向 Google 要。
換掉的要先看過才換回去，在設定裡找回時也一樣（look_at）。旋轉在 ui/app/turning.py，壓縮在 ui/app/squeezing.py。

使用範例：
    tools = ScoreTools(core, window, picker, pane, voices, editor, sight, page.work, drawer, squeezer)
    tools.look_at(entry)
    spot = tools.spot_at(place)
"""
import os
from datetime import datetime, timedelta
from functools import partial
from typing import TYPE_CHECKING, Any, Callable, List, Optional, Tuple

from PySide6.QtCore import QObject, QPoint, Qt, Signal

from core.catalog_constants import KEPT_DAYS
from core.catalog_errors import CatalogErrorKind
from core.catalog_take_back import ThrownEntry
from core.catalog_view import VoiceEntry
from core.day_and_time import day_and_time
from core.disk_words import why_not_stored
from core.locale import Phrase, phrase, written
from core.voice_edits import NotThere
from services.catalog_core import CatalogCore
from services.page_drawer import PageDrawer
from services.score_actions import Fetched, ScoreNotHere, UnreadableScore
from services.squeezer import Squeezer
from ui.app import look
from ui.app.file_picker import FilePicker
from ui.app.landing import DropSpot
from ui.app.messages import Notice
from ui.app.parts import MenuEntry, PushButton, Words, beside, open_menu
from ui.app.score_pane import ScorePane, Tool
from ui.app.seen import Seen, Sight
from ui.app.sheet_editor import SheetEditor
from ui.app.squeezing import Squeezing
from ui.app.turning import Turning
from ui.app.voice_list import VoiceList
from ui.app.voice_rows import place_of, voice_words

if TYPE_CHECKING:
    from ui.app.window import AppWindow


# 上方提示的鍵：譜沒有放上去
NOT_PUT = "score.not_put"


def exact_time(entry: ThrownEntry, now: datetime) -> Phrase:
    """什麼時候換掉或刪掉的：「今天 14:02」「12/27 01:56」"""
    return day_and_time(entry.at.isoformat(), now)


def gone_words(entry: ThrownEntry, now: datetime) -> Phrase:
    """清單上的一件拿不回來了：滿了，或別處已經拿回來、換掉了"""
    is_expired = now - entry.at >= timedelta(days=KEPT_DAYS)
    return phrase("thrown.expired", days=KEPT_DAYS) if is_expired else phrase("thrown.gone")


def failure_words(fetched: Fetched, name: Words) -> Optional[Phrase]:
    """向 Google 要以前的譜沒要到，為什麼；要到了，或 Google 也沒有時為 None

    Args:
        fetched: 要的結果
        name: 哪個聲部的
    """
    if fetched.not_stored is not None:
        return phrase("score.old.not_stored", name=written(name), error=why_not_stored(fetched.not_stored))
    if fetched.failed is None:
        return None
    return phrase({
        CatalogErrorKind.OFFLINE: "score.old.offline", CatalogErrorKind.SIGN_IN: "score.old.sign_in",
    }.get(fetched.failed, "score.old.failed"))


class ScoreTools(QObject):
    """看譜上方能對這一份做的"""

    exporting = Signal(str, str, str)  # 按了「匯出」：曲目、版本，與正在看的是樂器表的哪一列（分譜的編號）
    _came_back = Signal(object)  # 向 Google 要的有結果了，在背後的執行緒；交出回到主執行緒要做的

    def __init__(
        self, core: CatalogCore, window: "AppWindow", picker: FilePicker, pane: ScorePane, voices: VoiceList, editor: SheetEditor,
        sight: Sight, work: Callable[[Callable[[], Any], Callable[[Any], Any], Callable[[Exception], Any]], bool],
        drawer: PageDrawer, squeezer: Squeezer, can_move: Callable[[], bool], move: Callable[[str], Any],
    ):
        """
        Args:
            core: 譜庫核心
            window: 主視窗；要跟人說的話經它的 say
            picker: 系統的選檔視窗
            pane: 看譜那一欄
            voices: 樂器表那一欄
            editor: 改樂器表的；刪聲部跟它同一個
            sight: 記下人看到的是哪幾列
            work: 在背景做一件事，在主執行緒收下結果，或沒做成的原因；正在做別的時回傳 False，什麼都不做
            drawer: 畫譜的行程，旋轉時排每一頁用
            squeezer: 在背後壓縮的
            can_move: 這一首的譜有沒有別首可以移去
            move: 打開「移到別首」，先勾這一份（分譜的編號）
        """
        super().__init__(pane)
        self._core, self._window, self._picker, self._pane = core, window, picker, pane
        self._voices, self._editor, self._sight, self._work = voices, editor, sight, work
        self._can_move, self._move = can_move, move
        self._export = PushButton(phrase("export.open"), self._start_export, icon_name="export")
        self._fill = PushButton(phrase("score.fill"), lambda: self._open(self._fill, self._swapping), icon_name="plus")
        self._more = PushButton(phrase("score.more"), lambda: self._open(self._more, self._entries), icon_name="more")
        pane.add_tool(Tool(self._export, lambda voice: voice.has_score, lambda _voice: True))
        self._export.setFocusPolicy(Qt.StrongFocus)  # 按了就離開這一頁：正在改的名稱先收下
        pane.add_tool(Tool(self._fill, lambda voice: not voice.has_score, lambda _voice: True))
        pane.add_tool(Tool(
            self._more, lambda voice: bool(voice.has_score or voice.number or core.old_scores(voice.part_id)),
            lambda voice: voice.is_combined,  # 只有刪除，樂器表那一列上也有
        ))
        self._turning = Turning(core, window, pane, drawer, lambda lit: self._more.set_kind("lit" if lit else "plain"))
        self._squeezing = Squeezing(core, window, pane, squeezer, work)
        self._not_put: Optional[Seen] = None  # 上方說著沒放成的是哪一份；那一份換過、不在了就收走
        self._wanted = ""  # 人要看哪一份以前的譜（ThrownEntry.mark），還沒要到；去看別的就不要了
        pane.restoring.connect(self._restore)
        pane.left.connect(self._forget)
        self._came_back.connect(lambda finish: finish())

    # --- 匯出 ---

    def _start_export(self):
        """按了「匯出」"""
        piece = self._voices.piece
        self.exporting.emit(piece.id, piece.edition_id, self._pane.voice.part_id)

    # --- 選單 ---

    def _open(self, button: PushButton, entries: Callable[[Seen], List[MenuEntry]]):
        """在按鈕底下打開選單；選的時候看的已經換成別份了，哪一項都不做

        Args:
            button: 哪一顆
            entries: 有哪幾項；收到打開時人看到的
        """
        seen = self._pane.seen()
        found = entries(seen)
        if found:
            open_menu(button, QPoint(0, button.height() + look.MENU_GAP), found, seen)
        else:  # 只有以前的譜，剛剛滿了
            self._window.say(phrase("thrown.expired", days=KEPT_DAYS))
            self._pane.refit()

    def _entries(self, seen: Seen) -> List[MenuEntry]:
        """「更多」：有的才列出來"""
        voice, entries = self._pane.voice, []
        exporting = [(phrase("export.open"), self._start_export)] if voice.has_score and not self._export.isVisible() else []
        moving: List[MenuEntry] = [
            (phrase("score.move"), lambda: self._move(voice.part_id)),
        ] if voice.has_score and self._can_move() else []
        if voice.is_combined:  # 切好就不在了：沒有聲部，也不跟別份換；歪的先轉好再切
            can_turn = self._core.score_path(voice.md5) and not self._turning.is_on
            entries += [*exporting, *([(phrase("turn.menu"), self._turning.start)] if can_turn else []), *moving]
            return [*entries, *([None] if entries else []), (phrase("library.combined.remove"), lambda: self._editor.remove(voice.part_id))]
        if self._squeezing.is_waiting:
            entries.append((phrase("squeeze.start"), self._squeezing.start))
        cutting = self._pane.waiting_cut
        if cutting is not None:
            entries.append((cutting, self._pane.start_cut))
        entries += exporting
        if self._core.score_path(voice.md5) and not self._turning.is_on:
            entries.append((phrase("turn.menu"), self._turning.start))
        if voice.has_score:
            entries.append((phrase("score.replace"), self._swapping(seen)))
        elif not self._fill.isVisible():
            entries.append((phrase("score.fill"), self._swapping(seen)))
        olds = [(self._old_words(entry, pages=True), partial(self.look_at, entry)) for entry in self._core.old_scores(voice.part_id)]
        if olds:
            entries.append((phrase("score.old.menu"), olds))
        entries += moving
        if entries:
            entries.append(None)
        if voice.has_score:
            entries.append((phrase("score.drop"), lambda: self._drop(voice)))
        if voice.number:
            removing = phrase("library.voice.remove.with_score" if voice.has_score else "library.voice.remove")
            entries.append((removing, lambda: self._editor.remove(voice.part_id)))
        return entries if not entries or entries[-1] is not None else entries[:-1]

    def _swapping(self, seen: Seen) -> List[MenuEntry]:
        """換譜的兩種情況：檔案錯了，或放到別的聲部去了；對調的那一份也要還是選單上寫的"""
        voice, piece = self._pane.voice, self._voices.piece
        others = [
            each for each in (piece.score, *piece.voices)
            if each.part_id and each.part_id != voice.part_id and (each.has_score or voice.has_score)
        ] if voice.part_id else []
        entries: List[MenuEntry] = [(phrase("score.choose.menu"), lambda: self._choose(seen, voice, place_of(piece)))]
        if others:
            entries.append((phrase("score.swap"), [(
                voice_words(each) if each.has_score else phrase("score.swap.missing", name=written(voice_words(each))),
                self._sight.of_rows(piece, each).only(partial(self._swap, voice, each)),
            ) for each in others]))
        return entries

    def _old_words(self, entry: ThrownEntry, pages: bool) -> Any:
        """「12/27 01:56 換掉的　1 頁」"""
        words = phrase("score.old" if entry.was_replaced else "score.old.deleted", when=exact_time(entry, self._core.now()))
        count = self._core.pages_of(entry.scores[0].md5) if pages else 0
        return beside(words, phrase("score.pages", count=count)) if count else words

    # --- 放上與換掉 ---

    def _choose(self, seen: Seen, voice: VoiceEntry, place: Tuple[str, str, str]):
        """「選另一個檔案…」：選檔的時候背後也可能換了內容

        Args:
            seen: 打開選單時人看到的
            voice: 哪一列
            place: 哪一首、哪個樂章、哪個版本
        """
        path = self._picker.score(self._window)
        if path:
            seen.only(self._put)(path, voice, place)

    def spot_at(self, place: QPoint) -> Optional[DropSpot]:
        """拖著一份 PDF 到缺譜的看譜區：放下就補上拖進來時看著的那一個；其他地方是 None

        Args:
            place: 滑鼠在螢幕的哪裡
        """
        if not self._pane.takes_drop(place):
            return None
        voice, where = self._pane.voice, place_of(self._voices.piece)
        return DropSpot(self._pane.light, self._pane.covers, self._pane.seen(), lambda paths: self._put(paths[0], voice, where))

    def _put(self, path: str, voice: VoiceEntry, place: Tuple[str, str, str]):
        """在背景抄進來放上

        Args:
            path: 使用者的檔
            voice: 哪一列
            place: 哪一首、哪個樂章、哪個版本
        """
        name, seen = written(voice_words(voice)), self._sight.of_rows(self._voices.piece, voice)

        def done(_part_id: str):
            """放好了"""
            self._tell_not_put(None)
            self._window.say(phrase("score.replaced" if voice.has_score else "score.filled", name=name), undoable=True)

        def failed(error: Exception):
            """沒放成，原本的不動"""
            if isinstance(error, NotThere):
                self._window.say(phrase("library.voice.gone"))
            elif isinstance(error, UnreadableScore):
                self._tell_not_put(seen, unreadable_words(error))
            else:
                why = why_not_stored(error) if isinstance(error, OSError) else str(error)
                self._tell_not_put(seen, phrase("score.put.failed", name=name, error=why))
        if not self._work(lambda: self._core.put_score(*place[:2], voice.part_id, path, place[2]), done, failed):
            self._window.say(phrase("score.put.wait"))

    def _tell_not_put(self, seen: Optional[Seen], words: Words = ""):
        """在上方說哪一份沒放成；None 是收走"""
        self._not_put = seen
        self._window.set_notice(NOT_PUT, Notice(words, urgent=True) if seen is not None else None)

    def save_turned(self) -> bool:
        """轉到一半的存成一份新的譜：要讀譜庫裡的內容去做別的事（匯出）之前。存不下來時是 False，在上方說了"""
        return self._turning.save()

    def is_turned_safe(self) -> bool:
        """轉到一半的先存好；現在離開會弄丟時是 False，在上方說了"""
        return self._turning.is_safe()

    def may_close(self) -> bool:
        """視窗現在能不能關；轉到一半的關掉會不見時先留著，在上方說了"""
        return self._turning.may_close()

    def stop(self):
        """不看這個譜庫了：轉到一半的存好，正在壓縮的停下來"""
        self._turning.stop()
        self._squeezing.stop()

    def refresh(self):
        """譜庫改了：上方說沒放成的那一份已經換過、刪掉了就收走；正在壓縮的換過了就不壓了"""
        self._turning.refresh()
        self._squeezing.refresh()
        if self._not_put is not None and not self._not_put.is_still():
            self._tell_not_put(None)

    def _swap(self, voice: VoiceEntry, other: VoiceEntry):
        """跟別的聲部對調"""
        words = phrase("score.swapped", name=written(voice_words(voice)), other=written(voice_words(other)))
        try:
            self._editor.do(
                lambda: self._core.swap_scores(voice.part_id, other.part_id), lambda _done: self._window.say(words, undoable=True),
            )
        except ScoreNotHere:
            self._window.say(phrase("score.swap.not_here"))

    def _drop(self, voice: VoiceEntry):
        """刪掉這份譜，聲部留著"""
        words = phrase("score.dropped", name=voice.name) if voice.number else phrase("score.dropped.score")
        self._editor.do(lambda: self._core.drop_score(voice.part_id), lambda _done: self._window.say(words, undoable=True))

    # --- 以前的譜 ---

    def look_at(self, entry: ThrownEntry):
        """看以前的一份；這台電腦上沒有時先向 Google 要，要到之前人去看別的了就不換過去，回來也不換

        Args:
            entry: 看著的那個聲部的哪一份
        """
        self._wanted, is_late = entry.mark, False

        def show(fetched: Fetched):
            """有結果了"""
            if self._wanted != entry.mark:
                return
            self._wanted = ""
            trouble = failure_words(fetched, voice_words(self._pane.voice))
            if trouble is not None or fetched.lost:
                self._window.say(trouble or phrase("score.old.lost"))
                return
            md5 = entry.scores[0].md5
            path, pages = self._core.score_path(md5), self._core.pages_of(md5)
            self._pane.show_old(entry, self._old_words(entry, pages=False), path, pages, is_late)
        self.bring(entry, show)
        is_late = True

    def _forget(self):
        """人去看別的了：還沒要到的那一份不看了"""
        self._wanted = ""

    def bring(self, entry: ThrownEntry, done: Callable[[Fetched], Any]):
        """讓一件換掉或刪掉的內容都在這台電腦上，再在主執行緒呼叫 done

        Args:
            entry: 哪一件
            done: 收下結果
        """
        if any(each.md5 and not self._core.score_path(each.md5) for each in entry.scores):
            self._window.say(phrase("score.old.asking"))
        self._core.bring_scores(entry.scores, lambda fetched: self._came_back.emit(partial(done, fetched)))

    def _restore(self, entry: ThrownEntry):
        """看過了，按了「換回以前的」"""
        words = phrase("score.old.restored", name=written(voice_words(self._pane.voice)))
        self._pane.leave_old()
        if self._core.thrown_entry(entry.mark) is None:
            self._window.say(gone_words(entry, self._core.now()))
            return
        self._editor.do(lambda: self._core.take_back(entry.mark), lambda _done: self._window.say(words, undoable=True))


def unreadable_words(error: UnreadableScore) -> Phrase:
    """選的檔打不開，沒有換"""
    return phrase("score.put.unreadable", name=os.path.basename(error.file.path))
