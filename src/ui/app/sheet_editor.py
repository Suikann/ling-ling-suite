# -*- coding: utf-8 -*-
"""
改樂器表：人在樂器表與看譜那兩欄做的事，交給譜庫核心，再說做了什麼

當場看得到結果的（改名、改人數、新增、換順序）不說話，靠「復原」改回去；看不出影響多大的（換聲部組、刪除、放上預設的）
在下方說一句，附「復原」。改好之後的畫面由譜庫核心通知，那一頁重寫。
"""
from functools import partial
from typing import Any, Callable, TYPE_CHECKING
from PySide6.QtCore import QObject, QPoint
from core.catalog_view import VoiceEntry
from core.locale import phrase
from core.preset_sheets import PresetSheet
from core.sections import section_label
from core.voice_edits import typed_headcount
from core.voice_names import bare_instrument_name
from services.catalog_core import CatalogCore
from ui.app.doing import Done, do
from ui.app.parts import MenuEntry, Words, open_menu
from ui.app.score_pane import ScorePane
from ui.app.seen import Sight
from ui.app.voice_list import VoiceList
from ui.app.voice_rows import Cell, place_of

if TYPE_CHECKING:
    from ui.app.window import AppWindow


class SheetEditor(QObject):
    """接起樂器表、看譜與譜庫核心"""

    def __init__(
        self, core: CatalogCore, window: "AppWindow", voices: VoiceList, score: ScorePane, sight: Sight,
        can_move: Callable[[], bool], move: Callable[[str], Any],
    ):
        """
        Args:
            core: 譜庫核心
            window: 主視窗；要跟人說的話經它的 say 與 set_notice
            voices: 樂器表那一欄
            score: 看譜那一欄
            sight: 記下人看到的是哪幾列
            can_move: 這一首的譜有沒有別首可以移去
            move: 打開「移到別首」，先勾這一份（分譜的編號）
        """
        super().__init__(voices)
        self._can_move, self._open_move = can_move, move
        self._core, self._window, self._voices, self._sight = core, window, voices, sight
        rows = voices.rows
        rows.renamed.connect(lambda part_id, name: self.do(lambda: core.rename_voice(part_id, name)))
        rows.counted.connect(lambda part_id, words: self.do(lambda: core.set_headcount(part_id, typed_headcount(words))))
        rows.misread.connect(lambda words: window.say(phrase("library.people.misread", words=words)))
        rows.removing.connect(self.remove)
        rows.moved.connect(self._move)
        rows.menu_wanted.connect(self._open_menu)
        rows.vanished.connect(lambda: window.say(phrase("library.voice.gone")))
        voices.adding.connect(self._add)
        voices.preset_chosen.connect(self._use_preset)
        score.grouped.connect(self._group)

    def do(
        self, change: Callable[[], Any], done: Callable[[Any], Any] = lambda _result: None, gone: str = "library.voice.gone",
    ) -> bool:
        """改一次；沒做成時說原因，樂器表維持原本的樣子

        Args:
            change: 經譜庫核心改什麼
            done: 改好之後，以 change 的回傳值呼叫
            gone: 要改的已經不在時說什麼（字串鍵）

        Returns:
            寫得進這台電腦；寫不進去的可以再試
        """
        result = do(self._window, change, done, gone)
        self._voices.rows.settle()
        return result is not Done.NOT_STORED

    def _add(self, name: str):
        """新增一個聲部，接在選到的那一列後面，換它選到"""
        (piece_id, movement_id, edition_id), beside = place_of(self._voices.piece), self._voices.voice()
        self.do(
            lambda: self._core.add_voice(piece_id, movement_id, name, beside.part_id if beside.number else "", edition_id),
            self._voices.pick,
        )

    def remove(self, part_id: str):
        """刪掉一個聲部，連同它的譜；或還沒切的合併譜"""
        voice = self._voices.rows.row_there(part_id)
        if voice.is_combined:
            words = phrase("library.combined.removed")
        else:
            words = phrase("library.voice.removed" if voice.missing else "library.voice.removed.with_score", name=voice.name)
        self.do(lambda: self._core.remove_voice(part_id), lambda _done: self._window.say(words, undoable=True))

    def _move(self, voice: VoiceEntry, follows: str, section: str):
        """換位置；過了界線時說換到哪一組。拖著的時候別處把它改成別種樂器的不動：會替另一種換組

        Args:
            voice: 拿起來時看到的那一列
            follows: 移到哪個聲部後面；最前面是空字串
            section: 放在哪個聲部組
        """
        def move():
            """還是同一種樂器；名稱照現在的說"""
            now = self._voices.rows.voice(voice.part_id)
            self.do(
                lambda: self._core.move_voice(voice.part_id, follows, section),
                lambda pieces: self._tell_section(now, section, pieces),
            )
        self._sight.of_instrument(self._voices.piece, voice).only(move)()

    def _set_section(self, part_id: str, section: str):
        """換聲部組"""
        voice = self._voices.rows.voice(part_id)
        self.do(
            lambda: self._core.set_section(part_id, section), lambda pieces: self._tell_section(voice, section, pieces),
        )

    def _group(self, voice: VoiceEntry, section: str):
        """在看譜那一欄選了聲部組；人看著的那個聲部剛被別台刪掉、換成下一個，或改成別種樂器時不選

        Args:
            voice: 打開選單時看到的那一列
            section: 選了哪個聲部組
        """
        if self._voices.rows.is_meant():
            self._sight.of_instrument(self._voices.piece, voice).only(self._set_section)(voice.part_id, section)
        self._voices.pick(self._voices.voice().part_id)  # 沒有換的，選單回到還沒選

    def _tell_section(self, voice: VoiceEntry, section: str, pieces: int):
        """說這種樂器換到哪一組、有幾首一起換；沒有換組（pieces 是 0）時不說話

        Args:
            voice: 哪個聲部
            section: 換到哪個聲部組
            pieces: 有幾首曲目一起換，連同這一首
        """
        self._voices.pick(voice.part_id)
        if pieces:
            key = "library.section.moved.everywhere" if pieces > 1 else "library.section.moved"
            self._window.say(phrase(
                key, instrument=bare_instrument_name(voice.name), section=section_label(section), count=pieces,
            ), undoable=True)

    def _use_preset(self, preset: PresetSheet):
        """放上預設的一套"""
        piece_id, movement_id, edition_id = place_of(self._voices.piece)
        self.do(
            lambda: self._core.use_preset(piece_id, movement_id, preset.voices, edition_id),
            lambda count: count and self._window.say(phrase("library.preset.used", count=count), undoable=True),
        )

    def _open_menu(self, part_id: str, place: QPoint):
        """一個聲部的選單：列上能做的都在這裡，鍵盤也開得了，合併譜只有移到別首與刪除。選單開著時它被別台刪掉了，選哪一項都說一聲；刪除連譜一起，
        所以譜換過了也不刪"""
        rows, piece, voice = self._voices.rows, self._voices.piece, self._voices.rows.row_there(part_id)
        seen, remove = self._sight.of_row_there(piece, voice), self._sight.of_rows(piece, voice).only(partial(self.remove, part_id))

        def item(words: Words, act: Callable[..., Any], *given: Any) -> MenuEntry:
            """一項：對這個聲部做 act"""
            return words, lambda: act(part_id, *given)
        if voice.is_combined:
            moving = [(phrase("score.move"), lambda: self._open_move(part_id))] if self._can_move() else []
            open_menu(rows, place, [*moving, (phrase("library.combined.remove"), remove)], seen)
            return
        regroup = self._sight.of_instrument(piece, voice).only(self._set_section)
        sections = [item(section_label(section), regroup, section) for section in piece.sections if section != voice.section]
        open_menu(rows, place, [
            item(phrase("library.voice.rename"), rows.edit_cell, Cell.NAME),
            item(phrase("library.voice.recount"), rows.edit_cell, Cell.PEOPLE),
            (phrase("library.section.change"), sections),
            item(phrase("library.voice.up"), rows.nudge, -1),
            item(phrase("library.voice.down"), rows.nudge, 1),
            None,
            (phrase("library.voice.remove" if voice.missing else "library.voice.remove.with_score"), remove),
        ], seen)
