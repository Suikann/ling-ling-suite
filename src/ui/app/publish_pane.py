# -*- coding: utf-8 -*-
"""
演出右邊的發譜頁：掛在哪個公演行程、每一首跟上次發的差在哪，勾好了發出去

勾了哪幾首、行程與人數選了什麼記在這裡，按了「發」由演出那一頁交給 services/publish_desk.py。先勾的是沒發過與有更動的；人勾過、
拿掉過的，內容再變也照人的。

使用範例：
    pane = PublishPane(desk, sign_in)
    pane.sending.connect(lambda: desk.start(*pane.asked))
    pane.open(concert_id)
"""
from typing import Dict, List, NamedTuple, Optional, Tuple

from PySide6.QtCore import QEvent, Qt, Signal
from PySide6.QtWidgets import QBoxLayout, QGridLayout, QWidget

from core.locale import phrase
from core.publish_state import CountChoice, Unfinished
from services.huaxia_client import HuaXiaEvent
from services.huaxia_trouble import Halt
from services.publish_desk import PublishDesk
from services.publish_plan import CountQuestion
from services.publish_sheet import Problem, PublishSheet, SheetRow
from ui.app import look
from ui.app.huaxia_sign_in import HuaXiaSignIn
from ui.app.huaxia_words import about_words, difference_words, lacking_words, lost_words, problem_words, trouble_words
from ui.app.parts import Choice, PushButton, ShortText, Text, Words, band, beside, column, panel, row
from ui.app.publish_rows import ALL, PublishKey, PublishRow, PublishRows

# 要登入（或換一個帳號登入）才發得了的
_NEEDS_SIGN_IN = (Halt.SIGNED_OUT, Halt.EXPIRED, Halt.NOT_OFFICER)
# 原因在按鈕旁邊最多折成幾行，再多就讓按鈕到下面
_MOST_LINES = 3
# 要華夏那邊更新、或人到華夏改了才發得了的，按「再試一次」看好了沒有
_NEEDS_HUAXIA = (Halt.NO_FUNCTION, Halt.WRONG_VERSION, Halt.ARCHIVED)


class Asked(NamedTuple):
    """人要發的：哪一場、哪幾首、掛在哪個公演行程、人數怎麼選、看過哪幾份不見了（PublishDesk.start 的參數）"""
    concert_id: str
    performance_ids: Tuple[str, ...]
    event_id: str
    choices: Dict[str, Dict[str, CountChoice]]
    lost: Dict[str, Tuple[str, ...]]


class PublishPane(QWidget):
    """發譜頁"""

    sending = Signal()              # 按了「發」
    closed = Signal()               # 按了「取消」「關閉」
    squeeze_wanted = Signal(object)  # 按了「去壓縮」：那一份在哪裡（ScorePlace）

    def __init__(self, desk: PublishDesk, sign_in: HuaXiaSignIn):
        """
        Args:
            desk: 發譜的工作檯
            sign_in: 登入華夏
        """
        super().__init__()
        self._desk, self._sign_in = desk, sign_in
        self._sheet: Optional[PublishSheet] = None
        self._ticks: Dict[str, bool] = {}            # 人勾的、拿掉的：演出紀錄的編號 → 勾了
        self._choices: Dict[PublishKey, bool] = {}   # 人數人改選的：哪一列的哪一題 → 照泠靈的
        self._event: Optional[str] = None            # 人選的公演行程；還沒選過時為 None
        self.leave = PushButton(phrase("distribute.cancel"), self.closed.emit)
        self.send = PushButton(phrase("distribute.send"), self.sending.emit, "main")
        self._name = ShortText("", "strong")
        self._events = Choice(phrase("distribute.event"), (("", phrase("distribute.event.none")),), "", shrinks=True)
        self._events.setMaximumWidth(look.EVENT_WIDTH)
        self._events.chosen.connect(self._choose_event)
        self._event_name = Text(phrase("distribute.event"), "muted")
        self._aside = Text("", "warn")
        self._why, self._hint = Text("", "warn"), Text(phrase("distribute.login.link_first"), "muted")
        for text in (self._aside, self._why, self._hint):
            text.setWordWrap(True)
        self.act = PushButton("", self._do)
        self.rows = PublishRows()
        self.rows.ticked.connect(self._tick)
        self.rows.squeezed.connect(self._squeeze)
        self._arrange()
        sign_in.changed.connect(self._when_seen)

    # --- 打開哪一場 ---

    def open(self, concert_id: str):
        """打開一場：勾選重新開始，在背後看華夏"""
        self._ticks, self._choices, self._event = {}, {}, None
        self._concert_id = concert_id
        self._sign_in.why = ""
        self.refresh()
        self._desk.look(concert_id)

    def refresh(self):
        """照現在的譜庫與華夏重寫"""
        self._sheet = self._desk.sheet(self._concert_id)
        if self._sheet is None:
            return
        self._name.set_words(self._sheet.name)
        self._write_events()
        self._write_why()
        self.rows.show_rows(self._rows())
        self._write_buttons()

    def _when_seen(self):
        """登入開始、結束了；沒有打開時不必管"""
        if self.isVisible():
            self.refresh()

    # --- 人要發的 ---

    @property
    def asked(self) -> Asked:
        """人要發的"""
        ticked = tuple(each for each in self._sheet.rows if self._is_ticked(each)) if self._sheet else ()
        choices: Dict[str, Dict[str, CountChoice]] = {}
        for row_id, question in ((each.performance_id, question) for each in ticked for question in each.questions):
            choices.setdefault(row_id, {}).update(question.chosen(self._uses_ours(row_id, question)))  # 沒有動的也是人看過的
        return Asked(
            self._concert_id, tuple(each.performance_id for each in ticked), self._event_id, choices,
            {each.performance_id: each.lost for each in ticked if each.lost},
        )

    @property
    def facts(self) -> Tuple:
        """按下「發」時人看到的：要發的每一首差在哪、怎麼選；放開之前變了就不發"""
        rows = tuple(each for each in self._sheet.rows if self._is_ticked(each)) if self._sheet else ()
        return rows, self._event_id, tuple(sorted(self._choices.items())), self._sheet.name if self._sheet else ""

    @property
    def offered(self) -> Tuple:
        """原因旁邊那顆按鈕現在做的是什麼：按著「取消」時剛好沒登入成，放開不能變成再登入一次"""
        return self._concert_id, self._sign_in.waiting, self._needs_sign_in

    @property
    def _event_id(self) -> str:
        """選了哪個公演行程；人沒有選過時是先選好的"""
        events = {event.id for event in self._sheet.events} if self._sheet else set()
        if self._event is not None and (not self._event or self._event in events):
            return self._event
        unfinished = self._unfinished
        if unfinished is not None and (not unfinished.event_id or unfinished.event_id in events):
            return unfinished.event_id  # 發到一半的照那次選的
        return self._sheet.event_id if self._sheet else ""

    @property
    def _unfinished(self) -> Optional[Unfinished]:
        """這一場發到一半的；沒有時為 None"""
        return next((each for each in self._desk.unfinished if each.concert_id == self._concert_id), None)

    @property
    def _is_running(self) -> bool:
        """正在發這一場"""
        return self._desk.run is not None and self._desk.run.concert_id == self._concert_id

    def _is_ticked(self, each: SheetRow) -> bool:
        """這一首要發"""
        if self._is_running:
            return each.performance_id in self._desk.run.ids
        if each.problem is not None:
            return False
        unfinished = self._unfinished
        is_left = unfinished is not None and each.performance_id in unfinished.left
        return self._ticks.get(each.performance_id, each.is_due or is_left)

    # --- 寫上去 ---

    def _rows(self) -> List[PublishRow]:
        """清單的每一列"""
        is_locked, rows = self._desk.run is not None, []
        free = [each for each in self._sheet.rows if each.problem is None]
        ticked = [each for each in free if self._is_ticked(each)]
        if len(self._sheet.rows) > 1:
            rows.append(PublishRow(
                ALL, phrase("distribute.all"), check=None if ticked and len(ticked) < len(free) else bool(ticked),
                is_tickable=bool(free), is_locked=is_locked,
            ))
        for each in self._sheet.rows:
            state, is_done = self._state_of(each)
            rows.append(PublishRow(
                PublishKey(each.performance_id), each.title, "" if each.problem else lost_words(each.difference),
                "" if each.problem else difference_words(each.difference, each.copies),
                self._warning(each), self._is_ticked(each), each.problem is None, is_locked, state, is_done,
                each.problem is Problem.TOO_LARGE,
            ))
            rows += [self._question(each.performance_id, question) for question in each.questions]
        return rows

    def _state_of(self, each: SheetRow) -> Tuple[Words, bool]:
        """在發、或發到一半的時候，右邊寫這一首發了沒有

        Returns:
            （寫什麼，發好了）；沒有在發的是空字串
        """
        run, unfinished, row_id = self._desk.run if self._is_running else None, self._unfinished, each.performance_id
        if run is not None:
            is_done, is_left = row_id in run.done, row_id in run.ids
        else:
            is_done = unfinished is not None and row_id not in unfinished.left and not each.difference.is_first
            is_left = unfinished is not None and row_id in unfinished.left
        if run is not None and row_id == run.sending:
            return phrase("distribute.now"), False
        return phrase("concerts.sent") if is_done else phrase("concerts.unsent") if is_left else "", is_done

    def _warning(self, each: SheetRow) -> Words:
        """一首缺哪些譜、為什麼發不了，或剛才為什麼沒發成"""
        if each.problem is not None:
            return problem_words(each.problem, each.names)
        failure = self._desk.failure(each.performance_id)
        return phrase("distribute.refused", why=failure) if failure else beside(lacking_words(each.lacking), about_words(each.about_there))

    def _uses_ours(self, performance_id: str, question: CountQuestion) -> bool:
        """一首的一個聲部的人數照泠靈的；人沒有動過時是先選好的。同一首可以排兩次，各選各的"""
        return self._choices.get(PublishKey(performance_id, question.part_ids[0]), question.uses_ours)

    def _question(self, performance_id: str, question: CountQuestion) -> PublishRow:
        """人數跟華夏上的不同的一個聲部；勾了就照泠靈的"""
        return PublishRow(
            PublishKey(performance_id, question.part_ids[0]), phrase("distribute.count", name=question.name, count=question.ours),
            about=phrase("distribute.count.there", count=question.theirs), check=self._uses_ours(performance_id, question),
            is_locked=self._desk.run is not None,
        )

    def _write_events(self):
        """掛在哪個公演行程；還沒看過華夏時不寫"""
        sheet, chosen = self._sheet, self._event_id
        for each in (self._event_name, self._events):
            each.setVisible(sheet.is_known)
        self._events.setEnabled(self._desk.run is None)
        options = [(event.id, _event_words(event)) for event in sheet.events] + [("", phrase("distribute.event.none"))]
        self._events.offer(options, chosen)
        others = self._desk.attached_besides(self._concert_id, chosen)
        words: Words = "" if chosen else phrase("distribute.event.unattached")
        if others:
            words = phrase("distribute.event.also", titles=tuple(phrase("distribute.name", name=event.title) for event in others))
        self._aside.set_words(words)
        self._aside.setVisible(sheet.is_known and words != "")

    def _write_why(self):
        """還不能發的原因與要做什麼"""
        trouble, waiting = self._desk.trouble, self._sign_in.waiting
        words, action, needs_sign_in, role = "", "", False, "muted"
        if waiting:
            words, action = phrase("distribute.login.waiting"), phrase("google.cancel")
        elif self._sign_in.why:
            words, action, needs_sign_in, role = self._sign_in.why, phrase("distribute.login"), True, "warn"
        elif self._desk.run is not None and not self._is_running:
            words = phrase("distribute.other", name=self._desk.run.name)
        elif self._desk.is_looking(self._concert_id) or self._is_running:
            words = "" if self._sheet.is_known else phrase("distribute.looking")
        elif trouble is not None:
            words, needs_sign_in, role = trouble_words(trouble), trouble.halt in _NEEDS_SIGN_IN, "warn"
            if needs_sign_in:
                action = phrase("distribute.login")
            elif not self._sheet.is_known or trouble.halt in _NEEDS_HUAXIA:
                action = phrase("distribute.retry")  # 看過華夏的直接按「發」就會再試
        self._needs_sign_in = needs_sign_in
        self._why.set_words(words)
        self._why.set_role(role)
        self._why.setVisible(words != "")
        self._hint.setVisible(needs_sign_in and trouble is not None and trouble.halt is Halt.SIGNED_OUT and not self._sign_in.why)
        self.act.set_words(action)
        self.act.setVisible(action != "")

    def _write_buttons(self):
        """「發 N 首」「接著發 N 首」「更新華夏」；發的時候「取消」變成「關閉」"""
        run, unfinished, asked = self._desk.run, self._unfinished, self.asked
        count, trouble = len(asked.performance_ids), self._desk.trouble
        is_behind = self._sheet.is_known and (
            not self._sheet.is_placed or not self._desk.is_attached(self._concert_id, asked.event_id)
        )
        if self._is_running:
            words = phrase("distribute.send.count", count=len(run.ids)) if run.ids else phrase("distribute.update")
        elif count and unfinished is not None and set(asked.performance_ids) <= set(unfinished.left):
            words = phrase("distribute.go_on.count", count=count)
        elif count:
            words = phrase("distribute.send.count", count=count)
        else:
            words = phrase("distribute.update" if is_behind else "distribute.send.none")
        self.send.set_words(words)
        is_blocked = trouble is not None and trouble.halt in (*_NEEDS_SIGN_IN, *_NEEDS_HUAXIA) or self._sign_in.waiting
        self.send.setEnabled(run is None and self._sheet.is_known and not is_blocked and bool(count or is_behind))
        self.leave.set_words(phrase("distribute.close" if self._is_running or unfinished is not None else "distribute.cancel"))

    # --- 人按的 ---

    def _tick(self, key: PublishKey):
        """勾或不勾一首、全部，或人數照不照泠靈的"""
        if self._sheet is None or self._desk.run is not None:
            return
        free = [each for each in self._sheet.rows if each.problem is None]
        if key == ALL:
            is_all = all(self._is_ticked(each) for each in free)
            self._ticks = {each.performance_id: not is_all for each in free}
        elif key.part_id:
            question = next((
                question for each in free if each.performance_id == key.performance_id for question in each.questions
                if question.part_ids[0] == key.part_id
            ), None)
            if question is not None:
                self._choices[key] = not self._uses_ours(key.performance_id, question)
                self._ticks[key.performance_id] = True  # 選了人數就是要發這一首
        else:
            each = next((each for each in free if each.performance_id == key.performance_id), None)
            if each is not None:
                self._ticks[key.performance_id] = not self._is_ticked(each)
        self.refresh()

    def _choose_event(self, event_id: str):
        """選了公演行程"""
        self._event = event_id
        self.refresh()

    def _squeeze(self, performance_id: str):
        """「去壓縮」"""
        place = next((each.place for each in self._sheet.rows if each.performance_id == performance_id), None)
        if place is not None:
            self.squeeze_wanted.emit(place)

    def _do(self):
        """原因旁邊的按鈕：登入、不等了，或再看一次"""
        if self._sign_in.waiting:
            self._sign_in.cancel()
        elif self._needs_sign_in:
            self._sign_in.start()
        else:
            self._desk.look(self._concert_id)

    # --- 版面 ---

    def resizeEvent(self, event):
        """原因在按鈕旁邊太窄時，按鈕換到下一排"""
        super().resizeEvent(event)
        self._fit()

    def event(self, event) -> bool:
        """裡面的字變長變短（換語言、換字型、換了原因）時重新看放不放得下"""
        handled = super().event(event)
        if event.type() == QEvent.LayoutRequest:
            self._fit()
        return handled

    def _fit(self):
        """按鈕在原因旁邊還是下面：在旁邊的話原因要折成好幾行時，放到下面"""
        room = self._panel.width() - 2 * look.PAD - look.GAP - self.act.sizeHint().width()
        lines = self._why.heightForWidth(max(room, 1)) / self._why.fontMetrics().lineSpacing()
        direction = QBoxLayout.LeftToRight if lines < _MOST_LINES + 1 or self.act.isHidden() else QBoxLayout.TopToBottom
        if self._reason.direction() != direction:
            self._reason.setDirection(direction)
            self._reason.setStretch(0, int(direction is QBoxLayout.LeftToRight))
            for each in (self._panel, self):
                each.layout().activate()  # 馬上排好，不等下一輪

    def _arrange(self):
        """標題與兩顆按鈕，底下是資料夾、公演行程、原因，最下面是每一首"""
        self._concert_id, self._needs_sign_in = "", False
        facts = QGridLayout()
        facts.setContentsMargins(look.PAD, 0, look.PAD, look.GAP)
        facts.setHorizontalSpacing(look.PAD)
        facts.setVerticalSpacing(look.GAP)
        facts.setColumnStretch(1, 1)
        facts.addWidget(Text(phrase("distribute.folder"), "muted"), 0, 0)
        facts.addWidget(self._name, 0, 1)
        facts.addWidget(self._event_name, 1, 0)
        events = row(self._events, None)
        events.setStretch(0, 1)  # 都給它，到最寬為止
        events.setStretch(1, 0)
        facts.addLayout(events, 1, 1)
        facts.addWidget(self._aside, 2, 1)
        self._reason = why = row(self._why, self.act, margin=look.PAD)
        why.setStretch(0, 1)
        why.setAlignment(self.act, Qt.AlignTop | Qt.AlignLeft)
        inside = column()
        inside.addWidget(band(ShortText(phrase("distribute.title"), "title"), None, self.leave, self.send, ground="canvas"))
        inside.addLayout(facts)
        inside.addLayout(why)
        inside.addLayout(row(self._hint, margin=look.PAD))
        inside.addSpacing(look.GAP)
        inside.addWidget(self.rows, 1)
        self._panel, whole = panel("canvas", inside), column()
        whole.addWidget(self._panel)
        self.setLayout(whole)


def _event_words(event: HuaXiaEvent) -> Words:
    """「臺北公演　07/17」"""
    return beside(event.title, event.starts_at.astimezone().strftime("%m/%d"))
