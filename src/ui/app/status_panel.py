# -*- coding: utf-8 -*-
"""
最左欄的狀態：這台電腦的譜庫跟 Google 上的那一份現在怎麼樣，每一頁都看得到

StatusButton 寫短短幾個字，按了在旁邊打開 StatusPanel：出了什麼事、哪幾份、可以怎麼辦。打開著的時候跟著變，點外面或按 Esc
就關。每一種狀態寫什麼在 _FACES 與 about。
"""
from typing import Any, Callable, Dict, List, Optional, Tuple
from PySide6.QtCore import QPoint, Qt
from PySide6.QtWidgets import QWidget
from core.catalog_columns import SheetTrouble, SheetTroubleKind
from core.catalog_scores import ScorePlace
from core.catalog_status import CatalogStatus, LackingScore, StatusKind, Why
from core.locale import Phrase, phrase
from services.catalogs import Catalogs
from ui.app import look
from ui.app.arrival_desk import arrival_words, failure_words, kept_words
from ui.app.parts import PushButton, RailButton, ShortText, Text, Words, clear, column, panel, row

# 狀態 → 圖示、寫什麼、要不要緊
_FACES: Dict[StatusKind, Tuple[str, Phrase, bool]] = {
    StatusKind.SIGNED_OUT: ("cloud_off", phrase("status.signed_out"), False),
    StatusKind.EXPIRED: ("cloud_off", phrase("status.expired"), True),
    StatusKind.UNCHOSEN: ("cloud_off", phrase("status.unchosen"), False),
    StatusKind.OFFLINE: ("cloud_off", phrase("status.offline"), False),
    StatusKind.FULL: ("cloud_off", phrase("status.full"), True),
    StatusKind.UNREADABLE: ("cloud_off", phrase("status.unreadable"), True),
    StatusKind.READING: ("cloud_down", phrase("status.reading"), False),
    StatusKind.UPLOADING: ("cloud_up", phrase("status.uploading"), False),
    StatusKind.DOWNLOADING: ("cloud_down", phrase("status.downloading"), False),
    StatusKind.INCOMPLETE: ("cloud_off", phrase("status.incomplete"), True),
    StatusKind.NOT_UPDATED: ("cloud_off", phrase("status.not_updated"), True),
    StatusKind.NOT_PLACED: ("cloud_ok", phrase("status.not_placed"), True),
    StatusKind.UNDECIDED: ("cloud_ok", phrase("status.undecided"), True),
    StatusKind.COMPLETE: ("cloud_ok", phrase("status.complete"), False),
}
# 有幾份沒傳上去的，比沒下載下來的先說
_NOT_SENT = ("cloud_off", phrase("status.not_sent"), True)
# 譜都傳了、也都下載了，只有名稱沒改到
_NOT_RENAMED = ("cloud_ok", phrase("status.not_renamed"), True)
# 一份譜沒傳上去的原因
_WHY_NOT_SENT = {
    Why.NO_PERMISSION: phrase("status.why.not_allowed"),
    Why.NO_ANSWER: phrase("status.why.no_answer"), Why.BROKEN: phrase("status.why.broken"),
    Why.NO_SPACE: phrase("status.why.no_space"), Why.NO_FOLDER: phrase("status.why.no_folder"),
    Why.CHANGED: phrase("status.why.changed"), Why.NOT_RENAMED: phrase("status.why.not_renamed"),
}
# 一份譜沒抄下來的原因
_WHY = {
    Why.GONE: phrase("status.why.gone"), Why.NO_PERMISSION: phrase("status.why.no_permission"),
    Why.DAMAGED: phrase("status.why.damaged"), Why.NO_ANSWER: phrase("status.why.no_answer"),
    Why.NOT_ARRIVED: phrase("status.why.not_arrived"),
}
# 上面沒有寫到的原因：說不清楚也要列得出來，不能讓整個畫面停住
_OTHER = phrase("status.why.other")
# 讀不到譜庫目錄的原因
_UNREADABLE = {
    Why.GONE: phrase("status.unreadable.gone"), Why.NO_PERMISSION: phrase("status.unreadable.no_permission"),
    Why.NOT_STORED: phrase("status.full.about"), Why.NEWER: phrase("status.unreadable.newer"),
    Why.LACKING: phrase("status.unreadable.lacking"),
}
# 還沒讀到過這個譜庫時，這幾種另外說：不能說譜都在這台電腦上、照樣能用
_NEVER_READ = {
    StatusKind.SIGNED_OUT: phrase("status.signed_out.never_read"), StatusKind.EXPIRED: phrase("status.expired.never_read"),
    StatusKind.OFFLINE: phrase("status.offline.never_read"), StatusKind.COMPLETE: phrase("status.reading.about"),
}
# 還有沒傳的時候，這幾種寫出有幾處
_UNSENT = {
    StatusKind.SIGNED_OUT: "status.signed_out.unsent", StatusKind.EXPIRED: "status.expired.unsent",
    StatusKind.OFFLINE: "status.offline.unsent",
}
# 還有沒傳的時候，這幾種在底下另外寫一行；整張工作表不見了、等人選的時候也不送
_UNSENT_NOTED = (StatusKind.FULL, StatusKind.UNREADABLE, StatusKind.NOT_UPDATED, StatusKind.NOT_PLACED, StatusKind.UNDECIDED)
# 沒傳上去、沒抄下來的最多列幾份，其他的寫還有幾份
_LISTED = 5


def about(status: CatalogStatus, on_google: bool = True) -> Phrase:
    """現在怎麼樣，寫成一句話

    Args:
        status: 現在怎麼樣
        on_google: 用的是 Google 上的譜庫，不是只在這台電腦的
    """
    if status.never_read and status.kind in _NEVER_READ:
        return _NEVER_READ[status.kind]
    if on_google and status.unsent and status.kind in _UNSENT:
        return phrase(_UNSENT[status.kind], count=status.unsent)
    if status.kind is StatusKind.SIGNED_OUT:
        return phrase("status.signed_out.kept" if on_google else "status.signed_out.only_here")
    if status.kind is StatusKind.UNREADABLE:
        return _UNREADABLE.get(status.why, phrase("status.unreadable.no_answer"))
    if status.kind is StatusKind.OFFLINE and status.remaining:
        return phrase("status.offline.remaining", count=status.remaining)
    if status.kind is StatusKind.INCOMPLETE:
        if status.not_uploaded:
            return phrase("status.not_sent.about", count=len(status.not_uploaded))
        if status.lacking:
            return phrase("status.incomplete.about", count=len(status.lacking))
        return phrase("status.not_renamed.also" if status.unsent else "status.not_renamed.about", count=status.not_renamed)
    return {
        StatusKind.EXPIRED: phrase("status.expired.about"), StatusKind.UNCHOSEN: phrase("status.unchosen.about"),
        StatusKind.OFFLINE: phrase("status.offline.about"), StatusKind.FULL: phrase("status.full.about"),
        StatusKind.READING: phrase("status.reading.about"),
        StatusKind.UPLOADING: phrase("status.uploading.about", count=status.unsent),
        StatusKind.DOWNLOADING: phrase("status.downloading.about", count=status.remaining),
        StatusKind.NOT_PLACED: phrase("status.not_placed.about"),
        StatusKind.UNDECIDED: phrase("status.choose_count", count=status.to_choose) if status.to_choose else phrase(
            "status.arriving", count=status.arriving),
        StatusKind.NOT_UPDATED: phrase("status.not_updated.about"), StatusKind.COMPLETE: phrase("status.complete.about"),
    }[status.kind]


def _notes(status: CatalogStatus) -> List[Phrase]:
    """那句話底下一行一件的：另外還有什麼沒好、譜庫目錄哪裡有問題；讀不到時，說看到的是哪一份"""
    notes = [sheet_trouble(each) for each in status.troubles]
    if status.unsent and status.kind in _UNSENT_NOTED:
        notes.append(phrase("status.unsent", count=status.unsent))
    if status.kind is StatusKind.INCOMPLETE and status.not_uploaded and status.lacking:
        notes.append(phrase("status.incomplete.about", count=len(status.lacking)))
    if status.not_renamed and (status.kind is not StatusKind.INCOMPLETE or status.not_uploaded or status.lacking):
        notes.append(phrase("status.not_renamed.also", count=status.not_renamed))
    if status.to_choose and status.kind is not StatusKind.UNDECIDED:
        notes.append(phrase("status.choose_count", count=status.to_choose))
    if status.kind is StatusKind.UNREADABLE and status.why is not Why.NOT_STORED and not status.never_read:
        notes.append(phrase("status.unreadable.kept"))
    return notes


def sheet_trouble(trouble: SheetTrouble) -> Phrase:
    """譜庫目錄的一個問題：哪一張工作表、哪一欄"""
    places = {"sheet": trouble.sheet, "column": trouble.column}
    if trouble.kind is SheetTroubleKind.PAGE_MOVED and trouble.found:
        return phrase("status.sheet.page_moved", **places, found=trouble.found, expected=trouble.expected)
    return {
        SheetTroubleKind.LACKS_SHEET: phrase("status.sheet.lacks_sheet", sheet=trouble.sheet),
        SheetTroubleKind.LACKS_COLUMN: phrase("status.sheet.lacks_column", **places),
        SheetTroubleKind.PAGE_MOVED: phrase("status.sheet.page_lacks_column", **places),
        SheetTroubleKind.PAGE_FAILED: phrase("status.sheet.page_failed", sheet=trouble.sheet),
        SheetTroubleKind.READ_ONLY: phrase("status.sheet.read_only"),
        SheetTroubleKind.UNWRITTEN: phrase("status.sheet.unwritten"),
    }[trouble.kind]


class StatusButton(RailButton):
    """最左欄的狀態"""

    def __init__(self, catalogs: Catalogs, open_panel: Callable[[], Any]):
        """
        Args:
            catalogs: 這台電腦上的譜庫
            open_panel: 按了做什麼
        """
        super().__init__("cloud_off", "", open_panel)
        self._catalogs = catalogs
        self.refresh()

    def refresh(self):
        """照現在的狀態重寫"""
        run = self._catalogs.publishing.run
        if run is not None:  # 正在發譜：做到第幾首比跟 Google 同步得怎樣要緊
            self.show_as("cloud_up", phrase("distribute.status", done=len(run.done), total=len(run.ids)) if run.ids else phrase(
                "distribute.status.placing",
            ))
            return
        status = self._catalogs.status
        face = _FACES[status.kind]
        if status.kind is StatusKind.INCOMPLETE and status.not_uploaded:
            face = _NOT_SENT
        elif status.kind is StatusKind.INCOMPLETE and not status.lacking:
            face = _NOT_RENAMED
        icon_name, words, urgent = face
        self.show_as(icon_name, words, urgent)


class StatusPanel(QWidget):
    """按了狀態打開的小面板"""

    def __init__(
        self, window: QWidget, catalogs: Catalogs, sign_in: Callable[[], Any], choose: Callable[[], Any],
        look_at: Callable[[ScorePlace], Any], send_again: Callable[[], Any], see_elsewhere: Callable[[], Any],
        see_twins: Callable[[], Any], bring: Callable[[], Any], bring_here_too: Callable[[], Any],
    ):
        """
        Args:
            window: 主視窗
            catalogs: 這台電腦上的譜庫
            sign_in: 登入 Google
            choose: 到「換一個譜庫」
            look_at: 到譜庫看這一份
            send_again: 沒傳上去的再傳一次
            see_elsewhere: 到「別處改的」
            see_twins: 選兩首同名的是哪一種
            bring: 沒登入時整理的，拿回去過的、沒放成的再放進來
            bring_here_too: 沒登入時整理的已經放在別的譜庫、看不出放過沒有，也放進這一個
        """
        super().__init__(window, Qt.Popup | Qt.FramelessWindowHint | Qt.NoDropShadowWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground)  # 圓角外面透明，底色由裡面那一塊畫
        self._catalogs, self._sign_in, self._choose, self._look_at = catalogs, sign_in, choose, look_at
        self._send_again = send_again
        self._button: Optional[QWidget] = None
        self._listed: Tuple[Tuple[LackingScore, Phrase], ...] = ()  # 列出來的，與原因怎麼寫
        self._voices: List[Text] = []  # 列出來的每一份是哪個聲部，曲名長時不縮它
        self._words = _wrapped(Text(""))
        self._notes, self._note_list = QWidget(), column(look.NOTE_GAP)
        self._notes.setLayout(self._note_list)
        self._lines, self._list = QWidget(), column(look.ROW_GAP)
        self._lines.setLayout(self._list)
        self._more = Text("", "muted")
        self._act = PushButton("", self._do)
        self._acts = QWidget()  # 沒有按鈕時整排藏起來，不留空白
        self._see = PushButton("", self._go_elsewhere)
        self._see_elsewhere = see_elsewhere
        self._twins = PushButton(phrase("twin.look"), self._go_to_twins)  # 上方的提示「先不理」之後，從這裡回得去
        self._see_twins = see_twins
        self._arrivals = PushButton(phrase("arrivals.bring"), self._bring_arrivals)
        self._here_too = PushButton(phrase("arrivals.here_too"), self._bring_others)
        self._bring, self._bring_here_too = bring, bring_here_too
        self._acts.setLayout(row(None, self._here_too, self._arrivals, self._twins, self._see, self._act))
        self._action: Callable[[], Any] = lambda: None
        inside = column(look.ROW_GAP, (look.PANEL_PAD, look.PAD, look.PANEL_PAD, look.PAD))
        for each in (self._words, self._notes, self._lines, self._more, self._acts):
            inside.addWidget(each)
        whole = column()
        whole.addWidget(panel("panel", inside))
        self.setLayout(whole)

    def open_beside(self, button: QWidget):
        """在按鈕右邊打開，底邊對齊"""
        self._button = button
        self.refresh()
        self._place()
        self.show()
        next((each for each in (self._act, self._see, self._twins, self._arrivals, self._here_too) if each.isVisibleTo(self)), self).setFocus()

    def refresh(self):
        """照現在的狀態重寫"""
        status = self._catalogs.status
        self._words.set_words(about(status, bool(self._catalogs.spreadsheet_id)))
        clear(self._note_list)
        notes, twins, run = _notes(status), len(self._catalogs.core.twins), self._catalogs.publishing.run
        if run is not None and run.ids:
            notes.insert(0, phrase("distribute.status.about", name=run.name, done=len(run.done), total=len(run.ids)))
        if twins:
            notes.append(phrase("twin.count", count=twins))
        arrivals = self._catalogs.core.arrivals
        waiting, failures = arrivals.waiting, failure_words(arrivals)
        notes += failures
        if any(waiting):
            notes.append(arrival_words("arrivals.waiting", waiting))
        kept = kept_words(self._catalogs)
        if kept is not None:
            notes.append(kept[0])
            self._here_too.set_words(kept[1])
        for note in notes:
            self._note_list.addWidget(_wrapped(Text(note, "muted")))
        self._notes.setVisible(bool(notes))
        lacking = (
            *((each, _WHY_NOT_SENT.get(each.why, _OTHER)) for each in status.not_sent),
            *((each, _WHY.get(each.why, _OTHER)) for each in status.lacking),
        )
        if lacking != self._listed or not lacking:
            self._list_lacking(lacking)
        words, self._action = self._offer(status)
        self._act.set_words(words)
        self._act.setVisible(words != "")
        has_elsewhere = not self._catalogs.core.elsewhere.is_empty or any(each.is_page for each in status.troubles)
        self._see.set_words(phrase("elsewhere.go_choose" if status.to_choose else "elsewhere.see"))
        self._see.setVisible(has_elsewhere)
        self._twins.setVisible(twins > 0)
        self._arrivals.set_words(phrase("arrivals.bring" if any(waiting) else "status.retry"))
        self._arrivals.setVisible(any(waiting) or bool(failures))
        self._here_too.setVisible(kept is not None)
        self._acts.setVisible(words != "" or has_elsewhere or twins > 0 or any(waiting) or bool(failures) or kept is not None)
        if self.isVisible():
            self._place()

    def _offer(self, status: CatalogStatus) -> Tuple[Words, Callable[[], Any]]:
        """可以怎麼辦：按鈕上的字與做什麼；沒有什麼好做的時候是空字串"""
        if status.kind is StatusKind.SIGNED_OUT:
            return phrase("google.sign_in"), self._sign_in
        if status.kind is StatusKind.EXPIRED:
            return phrase("google.sign_in_again"), self._sign_in
        if status.kind is StatusKind.UNCHOSEN:
            return phrase("status.choose"), self._choose
        if status.kind is StatusKind.UNREADABLE and status.why in (Why.GONE, Why.NO_PERMISSION):
            return phrase("google.change"), self._choose
        if status.kind is StatusKind.INCOMPLETE and status.failed_uploads:
            return phrase("status.send_again"), self._send_again
        if status.can_retry:
            return phrase("status.retry"), self._catalogs.core.start
        return "", lambda: None

    def _do(self):
        """按了按鈕：收起來，再去做"""
        self.close()
        self._action()

    def _go_elsewhere(self):
        """收起來，到「別處改的」"""
        self.close()
        self._see_elsewhere()

    def _go_to_twins(self):
        """收起來，去選兩首同名的是哪一種"""
        self.close()
        self._see_twins()

    def _bring_arrivals(self):
        """收起來，把沒登入時整理的再放進來"""
        self.close()
        self._bring()

    def _bring_others(self):
        """收起來，把放在別的譜庫的也放進這一個"""
        self.close()
        self._bring_here_too()

    def _list_lacking(self, lacking: Tuple[Tuple[LackingScore, Phrase], ...]):
        """列出沒傳上去、沒抄下來的：哪一首哪一份、原因與「看這份」"""
        self._listed, self._voices = lacking, []
        clear(self._list)
        for each, why in lacking[:_LISTED]:
            self._list.addWidget(self._line(each.place, why))
        self._lines.setVisible(bool(lacking))
        self._more.setVisible(len(lacking) > _LISTED)
        self._more.set_words(phrase("status.more", count=len(lacking) - _LISTED))

    def _line(self, place: ScorePlace, why: Phrase) -> QWidget:
        """一份：曲名與聲部，底下是原因，右邊是「看這份」"""
        def look_at():
            """收起來，到譜庫看這一份"""
            self.close()
            self._look_at(place)
        title = ShortText(place.title or phrase("status.unlisted"))
        nameless = phrase("library.combined" if place.is_combined else "library.score") if place.part_id else ""  # 沒有的是整首的
        voice = ShortText(place.voice or nameless)
        self._voices.append(voice)
        which = row(title, voice, None)
        which.setSpacing(look.GAP)
        words = column(look.NOTE_GAP)
        words.addLayout(which)
        words.addWidget(Text(why, "muted"))
        look_button = PushButton(phrase("status.look"), look_at)
        look_button.setEnabled(bool(place.piece_id))
        both, line = QWidget(), QWidget()
        both.setLayout(words)
        items = row(both, look_button)
        items.setSpacing(look.PAD)
        items.setStretch(0, 1)
        line.setLayout(items)
        return line

    def _place(self):
        """照裡面的字決定多寬多高，放在按鈕右邊：放得下一行的不折行，最寬到 PANEL_WIDTH

        還沒顯示過、剛換過字與語言的，樣式與排版都還沒算，先算好再量。
        """
        for each in self.findChildren(QWidget):
            each.ensurePolished()
        for voice in self._voices:
            voice.setMinimumWidth(min(voice.sizeHint().width(), look.PANEL_VOICE_WIDTH))
        for each in (*reversed(self.findChildren(QWidget)), self):
            if each.layout() is not None:
                each.layout().invalidate()
            each.updateGeometry()  # 外面那一層記著它上次多大
        sentences = [self._words, *(self._note_list.itemAt(index).widget() for index in range(self._note_list.count()))]
        longest = max(each.fontMetrics().horizontalAdvance(each.text()) for each in sentences)
        # 一句話折不折行都要多留一點：QLabel 量字與排字差不到一點，剛好塞滿會多折一行
        wanted = max(longest + 2 + 2 * (look.PANEL_PAD + look.PANEL_EDGE), self.layout().minimumSize().width(), look.PANEL_NARROW)
        width = min(max(wanted, self.layout().sizeHint().width() if self._listed else 0), look.PANEL_WIDTH)
        self.setFixedSize(width, self.layout().totalHeightForWidth(width))
        self.layout().activate()
        corner = self._button.mapToGlobal(QPoint(self._button.width() + look.INSET, self._button.height()))
        self.move(corner - QPoint(0, self.height()))

    def keyPressEvent(self, event):
        """Esc 關掉，焦點回到按鈕"""
        if event.key() == Qt.Key_Escape:
            self.close()
        else:
            super().keyPressEvent(event)

    def closeEvent(self, event):
        """關掉之後鍵盤接得下去"""
        super().closeEvent(event)
        if self._button is not None:
            self._button.setFocus()


def _wrapped(text: Text) -> Text:
    """放不下時折成幾行"""
    text.setWordWrap(True)
    return text
