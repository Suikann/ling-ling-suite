# -*- coding: utf-8 -*-
"""
看譜上方的「放入譜」與「更多」：換成別的譜、跟別的聲部對調、以前的譜、刪除

接起看譜那一欄（ui/app/score_pane.py）與譜庫核心。換一份譜要抄檔，在背景做；看以前的譜而這台電腦上沒有時，先向 Google 要。
換掉的要先看過才換回去，在設定裡找回時也一樣（look_at）。

使用範例：
    tools = ScoreTools(core, window, picker, pane, voices, editor, page.work)
    tools.look_at(entry)
    pane.takes_drop(place) and tools.put(path)
"""
import os
from functools import partial
from typing import TYPE_CHECKING, Any, Callable, List, Tuple

from PySide6.QtCore import QObject, QPoint, Signal

from core.catalog_errors import CatalogErrorKind
from core.catalog_take_back import ThrownEntry
from core.catalog_view import VoiceEntry
from core.locale import Phrase, phrase, written
from services.catalog_core import CatalogCore
from services.score_actions import Fetched, ScoreNotHere, UnreadableScore
from ui.app import look
from ui.app.file_picker import FilePicker
from ui.app.parts import MenuEntry, PushButton, beside, open_menu
from ui.app.score_pane import ScorePane, Tool
from ui.app.sheet_editor import SheetEditor
from ui.app.voice_list import VoiceList
from ui.app.voice_rows import place_of, voice_words

if TYPE_CHECKING:
    from ui.app.window import AppWindow


def exact_time(entry: ThrownEntry) -> str:
    """什麼時候換掉或刪掉的，照這台電腦的時區：「12/27 01:56」"""
    return entry.at.astimezone().strftime("%m/%d %H:%M")


def failure_words(kind: CatalogErrorKind) -> Phrase:
    """向 Google 要以前的譜沒要到，為什麼"""
    return phrase({
        CatalogErrorKind.OFFLINE: "score.old.offline", CatalogErrorKind.SIGN_IN: "score.old.sign_in",
    }.get(kind, "score.old.failed"))


class ScoreTools(QObject):
    """看譜上方能對這一份做的"""

    _came_back = Signal(object)  # 向 Google 要的有結果了，在背後的執行緒；交出回到主執行緒要做的

    def __init__(
        self, core: CatalogCore, window: "AppWindow", picker: FilePicker, pane: ScorePane, voices: VoiceList, editor: SheetEditor,
        work: Callable[[Callable[[], Any], Callable[[Any], Any]], bool],
    ):
        """
        Args:
            core: 譜庫核心
            window: 主視窗；要跟人說的話經它的 say
            picker: 系統的選檔視窗
            pane: 看譜那一欄
            voices: 樂器表那一欄
            editor: 改樂器表的；刪聲部跟它同一個
            work: 在背景做一件事，做成了在主執行緒收下結果；正在做別的時回傳 False，什麼都不做
        """
        super().__init__(pane)
        self._core, self._window, self._picker, self._pane = core, window, picker, pane
        self._voices, self._editor, self._work = voices, editor, work
        self._fill = PushButton(phrase("score.fill"), lambda: self._open(self._fill, self._swapping()), icon_name="plus")
        self._more = PushButton(phrase("score.more"), lambda: self._open(self._more, self._entries()), icon_name="more")
        pane.add_tool(Tool(self._fill, lambda voice: not voice.has_score, lambda _voice: True))
        pane.add_tool(Tool(
            self._more, lambda voice: bool(voice.has_score or voice.number or core.old_scores(voice.part_id)),
            lambda voice: voice.is_combined,  # 只有刪除，樂器表那一列上也有
        ))
        pane.restoring.connect(self._restore)
        self._came_back.connect(lambda finish: finish())

    # --- 選單 ---

    @staticmethod
    def _open(button: PushButton, entries: List[MenuEntry]):
        """在按鈕底下打開選單"""
        open_menu(button, QPoint(0, button.height() + look.MENU_GAP), entries)

    def _entries(self) -> List[MenuEntry]:
        """「更多」：有的才列出來"""
        voice, entries = self._pane.voice, []
        if voice.is_combined:  # 切好就不在了：沒有聲部，也不跟別份換
            return [(phrase("library.combined.remove"), lambda: self._is_still(voice) and self._editor.remove(voice.part_id))]
        cutting = self._pane.waiting_cut
        if cutting is not None:
            entries.append((cutting, lambda: self._is_still(voice) and self._pane.cutting.emit(voice)))
        if voice.has_score:
            entries.append((phrase("score.replace"), self._swapping()))
        elif not self._fill.isVisible():
            entries.append((phrase("score.fill"), self._swapping()))
        olds = [(self._old_words(entry, pages=True), partial(self.look_at, entry)) for entry in self._core.old_scores(voice.part_id)]
        if olds:
            entries.append((phrase("score.old.menu"), olds))
        if entries:
            entries.append(None)
        if voice.has_score:
            entries.append((phrase("score.drop"), lambda: self._drop(voice)))
        if voice.number:
            removing = phrase("library.voice.remove.with_score" if voice.has_score else "library.voice.remove")
            entries.append((removing, lambda: self._is_still(voice) and self._editor.remove(voice.part_id)))
        return entries if entries[-1] is not None else entries[:-1]

    def _swapping(self) -> List[MenuEntry]:
        """換譜的兩種情況：檔案錯了，或放到別的聲部去了"""
        voice, piece = self._pane.voice, self._voices.piece
        others = [
            each for each in (piece.score, *piece.voices)
            if each.part_id and each.part_id != voice.part_id and (each.has_score or voice.has_score)
        ] if voice.part_id else []
        entries: List[MenuEntry] = [(phrase("score.choose.menu"), lambda: self._choose(voice, place_of(piece)))]
        if others:
            entries.append((phrase("score.swap"), [(
                voice_words(each) if each.has_score else phrase("score.swap.missing", name=written(voice_words(each))),
                partial(self._swap, voice, each),
            ) for each in others]))
        return entries

    def _old_words(self, entry: ThrownEntry, pages: bool) -> Any:
        """「12/27 01:56 換掉的　1 頁」"""
        words = phrase("score.old" if entry.was_replaced else "score.old.deleted", when=exact_time(entry))
        count = self._core.pages_of(entry.scores[0].md5) if pages else 0
        return beside(words, phrase("score.pages", count=count)) if count else words

    # --- 放上與換掉 ---

    def _is_still(self, *voices: VoiceEntry) -> bool:
        """打開選單、選檔的時候背後可能換了內容：這幾列跟人看到的還一樣才做，不一樣就說一聲"""
        now = {voice.part_id: voice for voice in self._rows_now()}
        same = all(
            (each := now.get(voice.part_id)) is not None and (each.name, each.md5, each.has_score) == (
                voice.name, voice.md5, voice.has_score,
            ) for voice in voices
        )
        if not same:
            self._window.say(phrase("score.changed"))
        return same

    def _rows_now(self) -> List[VoiceEntry]:
        """打開的那一處現在的總譜、合併譜與每個聲部；那一首已經不在時是空的"""
        opened = self._voices.piece
        piece = self._core.view.piece(*place_of(opened)) if opened is not None else None
        return [piece.score, *piece.combined, *piece.voices] if piece is not None else []

    def _choose(self, voice: VoiceEntry, place: Tuple[str, str, str]):
        """「選另一個檔案…」：選檔的時候人看著的是打開選單時的那一列

        Args:
            voice: 哪一列
            place: 哪一首、哪個樂章、哪個版本
        """
        path = self._picker.score(self._window)
        if path and self._is_still(voice):
            self._put(path, voice, place)

    def put(self, path: str):
        """看著的這一列放上一份譜，或換掉原本的

        Args:
            path: 使用者的檔
        """
        self._put(path, self._pane.voice, place_of(self._voices.piece))

    def _put(self, path: str, voice: VoiceEntry, place: Tuple[str, str, str]):
        """在背景抄進來放上；引數同 _choose，path 是使用者的檔"""
        words = phrase("score.replaced" if voice.has_score else "score.filled", name=written(voice_words(voice)))
        started = self._work(
            lambda: self._core.put_score(*place[:2], voice.part_id, path, place[2]), lambda _part_id: self._window.say(words, undoable=True),
        )
        if not started:
            self._window.say(phrase("score.put.wait"))

    def _swap(self, voice: VoiceEntry, other: VoiceEntry):
        """跟別的聲部對調"""
        if not self._is_still(voice, other):
            return
        words = phrase("score.swapped", name=written(voice_words(voice)), other=written(voice_words(other)))
        try:
            self._editor.do(
                lambda: self._core.swap_scores(voice.part_id, other.part_id), lambda _done: self._window.say(words, undoable=True),
            )
        except ScoreNotHere:
            self._window.say(phrase("score.swap.not_here"))

    def _drop(self, voice: VoiceEntry):
        """刪掉這份譜，聲部留著"""
        if not self._is_still(voice):
            return
        words = phrase("score.dropped", name=voice.name) if voice.number else phrase("score.dropped.score")
        self._editor.do(lambda: self._core.drop_score(voice.part_id), lambda _done: self._window.say(words, undoable=True))

    # --- 以前的譜 ---

    def look_at(self, entry: ThrownEntry):
        """看以前的一份；這台電腦上沒有時先向 Google 要，要到之前人去看別份了就不換過去

        Args:
            entry: 看著的那個聲部的哪一份
        """
        def show(fetched: Fetched):
            """有結果了"""
            if fetched.failed is not None:
                self._window.say(failure_words(fetched.failed))
            elif fetched.lost:
                self._window.say(phrase("score.old.lost"))
            elif self._pane.voice is not None and self._pane.voice.part_id == entry.part_id:
                md5 = entry.scores[0].md5
                self._pane.show_old(entry, self._old_words(entry, pages=False), self._core.score_path(md5), self._core.pages_of(md5))
        self.bring(entry, show)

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
        words = phrase("score.old.restored", when=entry.at.astimezone().strftime("%m/%d"), name=written(voice_words(self._pane.voice)))
        self._pane.leave_old()
        self._editor.do(lambda: self._core.take_back(entry.mark), lambda _done: self._window.say(words, undoable=True))


def unreadable_words(error: UnreadableScore) -> Phrase:
    """選的檔打不開，沒有換"""
    return phrase("score.put.unreadable", name=os.path.basename(error.file.path))
