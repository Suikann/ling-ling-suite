# -*- coding: utf-8 -*-
"""
演出那一頁：左邊場次，中間曲目單，右邊選到的那一首在這場的聲部與人數

各欄在自己的檔：ui/app/concert_list.py、program_rows.py、stage_pane.py，從譜庫挑曲目是 pick_page.py，發譜是 publish_pane.py。這裡管哪一場、哪一首打開了，
把人做的事交給譜庫核心，再說做了什麼。當場看得到結果的（名稱、日期、換先後、人數、指揮與獨奏）不說話，靠「復原」改回去。

使用範例：
    page = ConcertsPage(core, window, folded=False)
    page.open_performance(row_id)       # 到那一場的那一首
"""
from datetime import timedelta
from enum import Enum, auto
from functools import partial
from typing import Any, Callable, List, Optional, Tuple, TYPE_CHECKING

from PySide6.QtCore import QEvent, QPoint, Qt, QTimer, Signal
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QApplication, QHBoxLayout, QStackedWidget, QWidget

from core.catalog_steps import Spot
from core.catalog_view import CatalogView
from core.concert_view import ConcertView
from core.concerts import Pick
from core.locale import phrase, t
from core.on_huaxia import OnHuaXia
from services.catalog_core import CatalogCore
from services.publish_desk import PublishDesk
from ui.app import look
from ui.app.concert_list import ConcertList, concert_words
from ui.app.doing import Done, do
from ui.app.huaxia_sign_in import HuaXiaSignIn
from ui.app.kept_field import DateField, KeptField, Typed
from ui.app.parts import MenuEntry, PushButton, Text, Words, band, column, open_menu, panel, row
from ui.app.pick_page import PickPage
from ui.app.piece_menu import on_huaxia_words
from ui.app.program_rows import ProgramKey, ProgramRows, key_in, rows_in
from ui.app.publish_pane import PublishPane
from ui.app.seen import Seen, Sight
from ui.app.stage_pane import StagePane

if TYPE_CHECKING:
    from ui.app.window import AppWindow

# 新演出的日期先填今天加幾天
_DAYS_AHEAD = 30


class _Aside(Enum):
    """右邊開著的別頁"""
    PICK = auto()     # 從譜庫挑曲目
    PUBLISH = auto()  # 發譜


class ConcertsPage(QWidget):
    """演出"""

    folded = Signal(bool)          # 人收起（True）或打開（False）場次清單
    piece_wanted = Signal(str, str, str)  # 「開這首的譜」：曲目、樂章與版本的編號
    exporting = Signal(str)        # 「匯出這場的譜」：場次的編號
    score_wanted = Signal(object)  # 發譜頁的「去壓縮」：那一份在哪裡（ScorePlace）
    publishing = Signal(str)       # 到了一場的發譜頁（場次的編號）；離開時是空字串
    _changed = Signal()            # 譜庫改了；譜庫核心在做這件事的執行緒通知，經它回到主執行緒

    def __init__(self, core: CatalogCore, window: "AppWindow", folded: bool, desk: PublishDesk, sign_in: HuaXiaSignIn):
        """
        Args:
            core: 譜庫核心
            window: 主視窗；要跟人說的話經它的 say 與 set_notice
            folded: 場次清單一開始是不是收著
            desk: 發譜的工作檯
            sign_in: 登入華夏
        """
        super().__init__()
        self._core, self._window, self._desk = core, window, desk
        self._turns = core.turns                   # 上次重寫時是第幾次改
        self._concert_id = ""                      # 打開的是哪一場；還沒有演出時為空字串
        self._opened_name: Words = ""              # 它叫什麼；被別台刪掉之後照樣說得出來
        self._lost: Optional[Tuple[str, Words]] = None  # 打開的時候被別台刪掉、還沒跟人說的：哪一場，叫什麼
        self._order: List[str] = []                # 上次重寫時每一場的先後（編號）
        self._chosen: Optional[ProgramKey] = None  # 曲目單選到哪一列
        self._place = 0                            # 它是曲目單的第幾列，不在了就到這裡
        self._aside: Optional[_Aside] = None       # 右邊開著的別頁；沒有時是選到的那一首
        self._misread: Words = ""                  # 最近一次說日期看不懂的那句話
        self._was_running = False                  # 上次看的時候正在發這一場
        self._concerts = ConcertList(self._create, folded)
        self._concerts.opened.connect(self.open_concert)
        self._concerts.folded.connect(self.folded)
        self._name = KeptField(phrase("concerts.name"), partial(self._set_concert, "name"), phrase("concerts.name"))
        self._name.setProperty("role", "title")
        self._date = DateField(
            phrase("concerts.date"), partial(self._set_concert, "date"), lambda: core.today, lambda: core.view.concerts.days,
        )
        self._weekday = Text("", "muted")
        self._venue = KeptField(phrase("concerts.venue"), partial(self._set_concert, "venue"), phrase("concerts.venue"), "venue")
        self._date.misread.connect(self._say_misread)
        self._more = PushButton(phrase("concerts.more"), self._open_more, icon_name="down")
        self._send = PushButton(phrase("distribute.send"), self._press_send, "main")
        self._program = ProgramRows()
        self._program.picked.connect(self._choose)
        self._program.moved.connect(self._move)
        self._program.removing.connect(self._remove)
        self._program.vanished.connect(lambda: window.say(phrase("concerts.row.gone")))
        self._add_button = PushButton(phrase("concerts.pick.open"), self._start_picking, icon_name="plus")
        self._copy = PushButton(phrase("concerts.copy"), self._copy_program, icon_name="copy")
        self._stage = StagePane(self._open_piece, self._set_credit)
        self._fields = self._name, self._date, self._venue, self._stage.conductor, self._stage.soloist  # 改了就存的
        for field in self._fields:
            field.stuck.connect(partial(self._bring_back, field))
        self._stage.rows.counted.connect(self._set_headcount)
        self._stage.rows.misread.connect(lambda words: window.say(phrase("library.people.misread", words=words)))
        self._pick = PickPage()
        self._pick.accepted.connect(self._add)
        self._pick.cancelled.connect(self._close_aside)
        self._publish = PublishPane(desk, sign_in)
        self._publish.sending.connect(self._start_publishing)
        self._publish.closed.connect(self._close_aside)
        self._publish.squeeze_wanted.connect(self.score_wanted)
        sign_in.done.connect(self._look_signed_in)
        self._arrange()
        self._sight = Sight(core, window.say)
        for button in (self._more, self._send, self._add_button, self._copy, self._pick_button):
            button.watch(self._seen)
        self._stage.open_button.watch(lambda: self._seen(lambda: self._chosen))
        self._pick.accept.watch(lambda: self._seen(lambda: self._pick.picked, "concerts.piece.missing"))
        self._publish.send.watch(lambda: self._seen(lambda: self._publish.facts, "distribute.changed"))
        self._publish.act.watch(lambda: self._seen(lambda: self._publish.offered, "distribute.changed.login"))
        self._changed.connect(self.refresh)
        self._stop_listening = core.subscribe(self._changed.emit)
        self.refresh()

    # --- 打開哪一場、哪一首 ---

    def refresh(self):
        """照現在的譜庫重寫每一欄；打開的那一場不在了就到清單的第一場，人在這一頁時說是哪一場被別台電腦刪掉了"""
        views, turns = self._core.view.concerts, self._core.turns
        is_own, self._turns = turns != self._turns, turns  # 這台電腦改的、復原的
        order = [entry.id for entry in views.entries]
        is_moved = self._concert_id in order and self._concert_id in self._order and (
            order.index(self._concert_id) != self._order.index(self._concert_id)
        )
        self._order = order
        is_lost = bool(self._concert_id) and views.concert(self._concert_id) is None and not is_own
        if views.concert(self._concert_id) is None:
            lost = self._concert_id, self._opened_name
            self._concert_id = views.entries[0].id if views.entries else ""
            self._chosen, self._aside = None, None
            if is_lost and self.isVisible():
                self._lost = lost
                self.tell_lost()
        self._concerts.show_concerts(views.entries, self._concert_id)
        self._write()
        if is_own and is_moved:
            self._concerts.show_open(self._concert_id)  # 改了日期移到別處去了，還看得到它
        if is_own:
            self._program.settle()
        elif is_lost:
            self._program.lose()

    def tell_lost(self):
        """說打開的那一場被別台電腦刪掉了；下方正說著的那句附著「復原」時等它說完，由主視窗再叫一次。那時人不在這一頁、那一場又回來了就不說"""
        if self._lost is not None and not self._window.is_offering:
            (concert_id, name), self._lost = self._lost, None
            if self.isVisible() and self._core.view.concerts.concert(concert_id) is None:
                self._window.say(phrase("concerts.gone.named", name=name))

    def open_concert(self, concert_id: str):
        """打開一場，選到它的第一首"""
        if concert_id != self._concert_id:
            self._concert_id, self._chosen, self._aside = concert_id, None, None
        self._concerts.show_open(concert_id)
        self._write()
        self._desk.look_if_new(concert_id)

    def open_performance(self, performance_id: str) -> bool:
        """到一場的那一首（曲目資訊的「到這場」用）

        Args:
            performance_id: 演出紀錄的編號（CatalogView.concerts 的 played 交出來的）

        Returns:
            還在；已經被拿掉時留在原本的地方
        """
        stage = self._core.view.concerts.stage(performance_id)
        if stage is None:
            return False
        self._go_to(stage.concert_id, ProgramKey(performance_id))
        return True

    def come_back(self, spot: Spot):
        """復原之後到改的那一場、那一首、那個聲部；那一場已經不在時留在現在這一場

        Args:
            spot: 改在哪裡
        """
        if self._core.view.concerts.concert(spot.concert_id) is None:
            return
        self._go_to(spot.concert_id, ProgramKey(spot.performance_id) if spot.performance_id else None)
        if spot.part_id:
            self._stage.rows.reveal((spot.performance_id, spot.part_id))

    def _go_to(self, concert_id: str, key: Optional[ProgramKey]):
        """打開一場、選到一列，捲到看得到"""
        is_other = concert_id != self._concert_id
        self._concert_id, self._aside = concert_id, None
        if key is not None or is_other:
            self._chosen = key
        self._concerts.show_open(concert_id)
        self._write()
        if self._chosen is not None:
            self._program.reveal(self._chosen)

    def showEvent(self, event):
        """到這一頁：焦點原本在別頁裡面的，換到曲目單；視窗縮到最小再還原（spontaneous）的不換"""
        super().showEvent(event)
        self._tell_publishing()
        if not event.spontaneous():
            self._desk.look_if_new(self._concert_id)
            QTimer.singleShot(0, self, self._leave_fields)

    def _leave_fields(self):
        """焦點在這一頁的，到曲目單"""
        focused = QApplication.focusWidget()
        if focused is not None and self.isAncestorOf(focused):
            self.focus_program()

    def focus_program(self):
        """焦點放在曲目單，不放在名稱上，免得一打字就改到"""
        (self._program if self._program.count() else self._concerts.rows).setFocus()

    def _concert(self) -> Optional[ConcertView]:
        """打開的那一場"""
        return self._core.view.concerts.concert(self._concert_id) if self._concert_id else None

    def _seen(self, also: Callable[[], Any] = lambda: None, changed: str = "concerts.row.gone") -> Seen:
        """人看到的是哪一場：按著、選單開著時背後換過了就不做

        Args:
            also: 除了那一場還看到什麼
            changed: 那一場還在、看到的變了時說什麼（字串鍵）
        """
        return self._sight.of_concert(lambda: (self._concert_id, also()), self._opened_name, changed)

    def _still_there(self) -> Optional[ConcertView]:
        """打開的那一場；剛被別台刪掉、畫面還沒重寫時先重寫，回傳 None，按的那一下不做"""
        concert = self._concert()
        if concert is None:
            self.refresh()
        return concert

    def _write(self):
        """重寫打開的那一場：名稱、日期、場地、曲目單與右邊"""
        concert = self._concert()
        self._whole.setCurrentWidget(self._opened if concert else self._nothing)
        if concert is None:
            return
        entry, is_past = concert.entry, concert.is_past(self._core.today)
        self._opened_name = concert_words(entry)
        view = self._core.view
        self._name.show_value(entry.id, entry.name, view)
        self._date.show_date(entry.id, entry.date, view)
        self._venue.show_value(entry.id, entry.venue, view)
        self._weekday.set_words(phrase(f"concerts.weekday.{entry.day.weekday()}") if entry.day else "")
        self._chosen = self._nearest(concert)
        self._program.show_program(concert, self._chosen, is_past)
        self._copy.setEnabled(bool(concert.items))
        self._write_right(concert, is_past)

    def _nearest(self, concert: ConcertView) -> Optional[ProgramKey]:
        """選到的那一列現在是哪一列；拿掉了就到接著的一列，還沒選過的是第一列"""
        key, items = self._chosen, concert.items
        if not items:
            return None
        if key is None or concert.item_of(key.performance_id) is None:
            place = min(self._place, len(concert.rows) - 1) if key else 0
            row_id = concert.rows[place].id
            key = ProgramKey(row_id, concert.item_of(row_id).ids[0] == row_id)
        key = key_in(concert, key)
        self._place = [each.id for each in concert.rows].index(key.performance_id)
        return key

    def _write_right(self, concert: ConcertView, is_past: bool):
        """右邊：從譜庫挑、選到的那一首，或還沒有曲目"""
        views, aside = self._core.view.concerts, self._aside
        self._add_button.setEnabled(aside is not _Aside.PICK)
        self._send.setEnabled(bool(concert.items))
        self._send.set_kind("opened" if aside is _Aside.PUBLISH else "main" if concert.items and aside is None else "plain")
        self._tell_publishing()
        if aside is _Aside.PUBLISH:
            self._publish.refresh()
            self._right.setCurrentWidget(self._publish)
        elif aside is _Aside.PICK:
            self._pick.show_pieces(self._core.view.pieces, concert.picked(self._core.view.pieces))
            self._right.setCurrentWidget(self._pick)
        elif self._chosen is None:
            self._right.setCurrentWidget(self._no_program)
        else:
            stages = list(filter(None, map(views.stage, rows_in(concert, self._chosen))))
            if not stages:
                return  # 剛被別台拿掉，馬上會再重寫一次
            self._stage.show_stages(stages, is_past, self._core.view)
            self._stage.show_assigned(self._desk.assigned(rows_in(concert, self._chosen)))
            self._right.setCurrentWidget(self._stage)

    # --- 改這一場 ---

    def _do(self, change: Callable[[], Any], done: Callable[[Any], Any] = lambda _result: None, gone: str = "concerts.gone") -> Done:
        """改一次；沒做成時說原因，畫面回到現在的樣子"""
        try:
            result = do(self._window, change, done, gone)
        except OnHuaXia as error:
            self._window.say(on_huaxia_words(error))
            result = Done.GONE
        if result is not Done.DONE:
            self.refresh()
        return result

    def _create(self):
        """「新演出」：日期先填一個月後，焦點到名稱"""
        day = self._core.today + timedelta(days=_DAYS_AHEAD)

        def opened(concert_id: str):
            """開好了"""
            self.refresh()
            self.open_concert(concert_id)
            self._name.setFocus()
        self._do(lambda: self._core.add_concert(date=day.isoformat()), opened)

    def _set_concert(self, column: str, concert_id: str, value: str, seen: CatalogView) -> bool:
        """改名稱（name）、日期（date）或場地（venue）；日期改好了，剛才說看不懂的那句話收走。寫不進這台電腦時回傳 False"""
        result = self._do(lambda: self._core.set_concert(concert_id, seen, **{column: value}))
        if result is Done.DONE and column == "date":
            self._window.unsay(self._misread)
        return result is not Done.NOT_STORED

    def _say_misread(self, words: str):
        """打的日期看不懂"""
        self._misread = phrase("concerts.date.misread", words=words)
        self._window.say(self._misread)

    def _open_more(self):
        """「更多」"""
        concert = self._still_there()
        if concert is None:
            return
        words = "concerts.delete.not_yet" if concert.is_on_huaxia else "concerts.delete"
        entries: List[MenuEntry] = [(phrase(words), partial(self._delete, concert.entry.id))]
        if concert.items:
            entries = [(phrase("export.concert"), partial(self.exporting.emit, concert.entry.id)), None, *entries]
        open_menu(self._more, QPoint(0, self._more.height() + look.MENU_GAP), entries, self._seen())

    def _delete(self, concert_id: str):
        """刪除這場"""
        concert = self._core.view.concerts.concert(concert_id)
        name = concert_words(concert.entry) if concert else ""
        self._do(
            lambda: self._core.remove_concert(concert_id),
            lambda _done: self._window.say(phrase("concerts.deleted", name=name), undoable=True),
        )

    # --- 曲目單 ---

    def _choose(self, key: ProgramKey):
        """選了曲目單的一列"""
        concert = self._still_there()
        if concert is None:
            return
        self._chosen, self._aside = key, None
        self._chosen = self._nearest(concert)
        self._write_right(concert, concert.is_past(self._core.today))

    def _move(self, row_ids: List[str], follows: str):
        """換先後"""
        self._do(lambda: self._core.move_in_program(row_ids, follows), gone="concerts.row.gone")

    def _remove(self, row_ids: List[str]):
        """從這場拿掉；剛打的指揮先收好，復原時才拿得回來"""
        self._stage.commit()
        rows = self._core.view.concerts
        stage = rows.stage(row_ids[0])
        name = "" if stage is None else stage.item.text if len(row_ids) > 1 else stage.row.full_title
        self._do(
            lambda: self._core.remove_from_program(row_ids),
            lambda _done: self._window.say(phrase("concerts.taken_off", name=name or t("concerts.piece.gone")), undoable=True),
            "concerts.row.gone",
        )

    def _copy_program(self):
        """「複製曲目單」：一項一行，貼給做海報的人"""
        concert = self._still_there()
        if concert is None:
            return
        QGuiApplication.clipboard().setText(concert.program_text)
        self._window.say(phrase("concerts.copied", count=len(concert.items)))

    def _start_picking(self):
        """「加曲目」；已經在挑時勾好的不動"""
        concert = None if self._aside is _Aside.PICK else self._still_there()
        if concert is None or not self.may_leave():
            return
        self._aside, pieces = _Aside.PICK, self._core.view.pieces
        self._write_right(concert, concert.is_past(self._core.today))
        self._pick.start(pieces, concert.picked(pieces))

    def _close_aside(self):
        """不挑了、不發了，回到原本那一首"""
        self._aside = None
        self._write()
        self.focus_program()

    def _add(self, picks: List[Pick]):
        """加入挑好的，選到加進來的第一首"""
        concert_id = self._concert_id

        def added(row_ids):
            """加好了；加進來的可能跟最後一項連成一項。剛被別台從譜庫刪掉的沒有加"""
            first = next(filter(None, row_ids), "")
            self._aside = None
            self.refresh()
            self._go_to(concert_id, ProgramKey(first) if first else self._chosen)
            self.focus_program()
            if not all(row_ids):
                self._window.say(phrase("concerts.piece.missing"))
        self._do(lambda: self._core.add_to_program(concert_id, picks), added)

    # --- 發譜 ---

    def _press_send(self):
        """「發譜」：到發譜頁；已經開著時不動。還沒取名的先填名稱，團員在華夏看到的資料夾就是它"""
        if self._aside is not _Aside.PUBLISH and self.may_leave():
            self.open_publishing(self._concert_id)

    def open_publishing(self, concert_id: str):
        """到一場的發譜頁

        Args:
            concert_id: 場次的編號
        """
        if concert_id != self._concert_id:
            self.open_concert(concert_id)
        concert = self._still_there()
        if concert is None or concert.entry.id != concert_id:
            return
        if not concert.entry.name:
            self._window.say(phrase("distribute.unnamed"))
            self._name.setFocus()
            return
        self._do(self._desk.settle_turns)
        self._aside = _Aside.PUBLISH
        self._publish.open(concert_id)
        self._write_right(self._concert(), concert.is_past(self._core.today))
        self._publish.rows.setFocus()

    def _start_publishing(self):
        """按了「發」：交給背後，可以去做別的"""
        self._window.publish_watch.start(lambda: self._desk.start(*self._publish.asked))
        self._publish.refresh()

    def show_publishing(self):
        """背後讀好了、發好一首、停下來了；發完了就回到曲目單"""
        is_done = self._aside is _Aside.PUBLISH and self._was_running and self._desk.run is None and not any(
            each.concert_id == self._concert_id and each.left for each in self._desk.unfinished
        )
        is_here = is_done and self._publish.isAncestorOf(QApplication.focusWidget())
        if is_done:
            self._aside = None
        self._was_running = self._desk.run is not None and self._desk.run.concert_id == self._concert_id
        concert = self._concert()
        if concert is not None:
            self._write_right(concert, concert.is_past(self._core.today))
        if is_here:  # 不然焦點落到指揮那一欄，接著打的字會改到它
            self.focus_program()

    def _look_signed_in(self):
        """登入華夏好了：開著的發譜頁接著看"""
        if self._aside is _Aside.PUBLISH:
            self._desk.look(self._concert_id)
        else:
            self._desk.look_if_new(self._concert_id)

    def _tell_publishing(self):
        """人在不在一場的發譜頁：在的話那一場不在上方提示"""
        self.publishing.emit(self._concert_id if self._aside is _Aside.PUBLISH and self.isVisible() else "")

    def hideEvent(self, event):
        """到別頁去了"""
        super().hideEvent(event)
        self.publishing.emit("")

    # --- 這一首 ---

    def _set_credit(self, column: str, row_id: str, words: str, seen: CatalogView) -> bool:
        """改指揮或獨奏；寫不進這台電腦時回傳 False"""
        return self._do(
            lambda: self._core.set_credits(row_id, seen, **{column: words}), gone="concerts.row.gone",
        ) is not Done.NOT_STORED

    def _set_headcount(self, row_id: str, part_id: str, headcount):
        """改這場人數；那一首還在的話，不在的是聲部"""
        gone = "library.voice.gone" if self._core.view.concerts.stage(row_id) else "concerts.row.gone"
        self._do(lambda: self._core.set_stage_headcount(row_id, part_id, headcount), gone=gone)

    def _open_piece(self):
        """「開這首的譜」：到譜庫那一首、那個樂章"""
        concert = self._still_there()
        stage = self._core.view.concerts.stage(rows_in(concert, self._chosen)[0]) if concert and self._chosen else None
        if stage is not None:
            self.piece_wanted.emit(stage.row.piece_id, stage.row.movement_id, stage.row.edition_id)

    # --- 換譜庫、關閉視窗 ---

    def leave(self):
        """收好欄位裡打到一半的，不再聽原本的譜庫"""
        self.save_typed()
        self._stop_listening()

    def save_typed(self) -> bool:
        """欄位裡打到一半的先存好；寫不進這台電腦時回傳 False"""
        return all([each.commit() for each in self._fields])

    def may_leave(self) -> bool:
        """要換到別頁、從譜庫挑了：打到一半的先存好。寫不進這台電腦的還在欄位裡，焦點放回去，回傳 False；原因已經在上方說了"""
        self.save_typed()
        left = next((each for each in self._fields if each.is_changed), None)
        if left is not None:
            left.setFocus()
        return left is None

    def _bring_back(self, field: KeptField, typed: Typed):
        """換到別場、別首之後才存，寫不進這台電腦：回到原本那一個，打的字放回欄位裡"""
        views = self._core.view.concerts
        stage = views.stage(typed.owner) if field in (self._stage.conductor, self._stage.soloist) else None
        if stage is not None:
            self._go_to(stage.concert_id, ProgramKey(typed.owner, len(stage.item.rows) > 1))
        elif views.concert(typed.owner) is not None:
            self.open_concert(typed.owner)
        field.type_again(typed)

    # --- 版面 ---

    def _arrange(self):
        """場次清單在左；右邊上面是名稱與日期，底下是曲目單與選到的那一首；還沒有演出時說一聲"""
        self._program_side = QWidget()
        program = column()
        program.addSpacing(look.GAP)
        program.addWidget(self._program, 1)
        buttons = row(self._add_button, None, self._copy, margin=look.PAD)
        buttons.setContentsMargins(look.PAD, look.GAP, look.PAD, look.PAD)
        program.addLayout(buttons)
        self._program_panel, whole_program = panel("base", program), column()
        whole_program.addWidget(self._program_panel)
        self._program_side.setLayout(whole_program)
        self._pick_button = PushButton(phrase("concerts.pick.from_library"), self._start_picking, "main")
        self._no_program = self._empty("concerts.no_program", self._pick_button)
        self._right = QStackedWidget()
        for page in (self._stage, self._pick, self._publish, self._no_program):
            self._right.addWidget(page)
        sides = QHBoxLayout()
        sides.setContentsMargins(0, 0, 0, 0)
        sides.setSpacing(0)
        sides.addWidget(self._program_side)
        sides.addWidget(self._right, 1)
        inside = column()
        inside.addWidget(self._top())
        inside.addLayout(sides, 1)
        self._opened = QWidget()
        self._opened.setLayout(inside)
        self._nothing = self._empty("window.performances.empty", PushButton(phrase("concerts.new.first"), self._create, "main", icon_name="plus"))
        self._whole = QStackedWidget()
        self._whole.addWidget(self._opened)
        self._whole.addWidget(self._nothing)
        self._concerts.set_neighbor(self._program_side, (look.PROGRAM_WIDTH, look.PROGRAM_NARROW))
        everything = QHBoxLayout()
        everything.setContentsMargins(0, 0, 0, 0)
        everything.setSpacing(0)
        everything.addWidget(self._concerts)
        everything.addWidget(self._concerts.beside(self._whole, "list"), 1)
        self.setLayout(everything)

    def _top(self) -> QWidget:
        """上面那一塊：名稱，底下是日期、星期幾與場地；左右都跟名稱對齊。右邊是「更多」與「發譜」"""
        self._date.setFixedWidth(look.DATE_WIDTH)
        fields = column(look.GAP)
        fields.addWidget(self._name)
        fields.addLayout(row(self._date, self._weekday, self._venue))
        kept = QWidget()
        kept.setLayout(fields)
        kept.setMaximumWidth(look.CONCERT_NAME_WIDTH)
        line = row(margin=look.PAD)
        line.setContentsMargins(look.PAD, 0, look.PAD, 0)
        line.addWidget(kept, 100)  # 先給它，到最寬為止
        line.addStretch(1)
        for button in (self._more, self._send):
            line.addWidget(button, 0, Qt.AlignTop)
        above = (look.TOP - look.CONTROL_HEIGHT) // 2
        inside = column(0, (0, above, 0, above))
        inside.addLayout(line)
        frame = panel("side", inside)
        frame.setFixedHeight(look.CONCERT_TOP)
        return frame

    @staticmethod
    def _empty(words: str, button: PushButton) -> QWidget:
        """還沒有東西的一塊：說一句，底下一顆按鈕，靠左"""
        inside = column()
        inside.addWidget(band(Text(phrase(words), "title"), None, ground="canvas"))
        inside.addLayout(row(button, None, margin=look.PAD))
        inside.addStretch(1)
        return panel("canvas", inside)

    def resizeEvent(self, event):
        """重算每一欄多寬"""
        super().resizeEvent(event)
        self._concerts.fit()
        self._fit_buttons()

    def changeEvent(self, event):
        """換語言之後按鈕的字長短不同"""
        super().changeEvent(event)
        if event.type() == QEvent.LanguageChange:
            QTimer.singleShot(0, self, self._fit_buttons)

    def _fit_buttons(self):
        """曲目單底下的兩顆按鈕放不下時只留字"""
        buttons = (self._add_button, self._copy)
        room = self._program_side.width() - 2 * look.PAD - look.GAP
        for button in buttons:
            button.show_icon(sum(each.full_width() for each in buttons) <= room)
        self._program_panel.layout().activate()  # 馬上排好，不等下一輪：拖著視窗邊時字才不會截掉
