# -*- coding: utf-8 -*-
"""
最左欄的狀態：這台電腦的譜庫跟 Google 上的那一份現在怎麼樣，每一頁都看得到

StatusButton 寫短短幾個字，按了在旁邊打開 StatusPanel：出了什麼事、哪幾份、可以怎麼辦。打開著的時候跟著變，點外面或按 Esc
就關。每一種狀態寫什麼在 _FACES 與 _words。
"""
from typing import Any, Callable, Dict, Optional, Tuple
from PySide6.QtCore import QPoint, Qt
from PySide6.QtWidgets import QWidget
from core.catalog_scores import ScorePlace
from core.catalog_status import CatalogStatus, LackingScore, StatusKind, Why
from core.locale import Phrase, phrase
from services.catalogs import Catalogs
from ui.app import look
from ui.app.parts import PushButton, RailButton, ShortText, Text, Words, beside, clear, column, panel, row

# 狀態 → 圖示、寫什麼、要不要緊
_FACES: Dict[StatusKind, Tuple[str, Phrase, bool]] = {
    StatusKind.SIGNED_OUT: ("cloud_off", phrase("status.signed_out"), False),
    StatusKind.EXPIRED: ("cloud_off", phrase("status.expired"), True),
    StatusKind.UNCHOSEN: ("cloud_off", phrase("status.unchosen"), False),
    StatusKind.OFFLINE: ("cloud_off", phrase("status.offline"), False),
    StatusKind.UNREADABLE: ("cloud_off", phrase("status.unreadable"), True),
    StatusKind.READING: ("cloud_down", phrase("status.reading"), False),
    StatusKind.DOWNLOADING: ("cloud_down", phrase("status.downloading"), False),
    StatusKind.INCOMPLETE: ("cloud_off", phrase("status.incomplete"), True),
    StatusKind.COMPLETE: ("cloud_ok", phrase("status.complete"), False),
}
# 一份譜沒抄下來的原因
_WHY = {
    Why.GONE: phrase("status.why.gone"), Why.NO_PERMISSION: phrase("status.why.no_permission"),
    Why.DAMAGED: phrase("status.why.damaged"), Why.NOT_STORED: phrase("status.why.not_stored"),
    Why.NO_ANSWER: phrase("status.why.no_answer"),
}
# 讀不到譜庫目錄的原因
_UNREADABLE = {
    Why.GONE: phrase("status.unreadable.gone"), Why.NO_PERMISSION: phrase("status.unreadable.no_permission"),
    Why.NOT_STORED: phrase("status.unreadable.not_stored"), Why.NEWER: phrase("status.unreadable.newer"),
}
# 沒抄下來的最多列幾份，其他的寫還有幾份
_LISTED = 5


def _words(status: CatalogStatus, on_google: bool) -> Phrase:
    """按了看到的那句話

    Args:
        status: 現在怎麼樣
        on_google: 用的是 Google 上的譜庫，不是只在這台電腦的
    """
    if status.kind is StatusKind.SIGNED_OUT:
        return phrase("status.signed_out.kept" if on_google else "status.signed_out.only_here")
    if status.kind is StatusKind.UNREADABLE:
        return _UNREADABLE.get(status.why, phrase("status.unreadable.no_answer"))
    if status.kind is StatusKind.OFFLINE and status.remaining:
        return phrase("status.offline.remaining", count=status.remaining)
    if status.kind is StatusKind.INCOMPLETE:
        return phrase("status.incomplete.about", count=len(status.lacking))
    return {
        StatusKind.EXPIRED: phrase("status.expired.about"), StatusKind.UNCHOSEN: phrase("status.unchosen.about"),
        StatusKind.OFFLINE: phrase("status.offline.about"), StatusKind.READING: phrase("status.reading.about"),
        StatusKind.DOWNLOADING: phrase("status.downloading.about", count=status.remaining),
        StatusKind.COMPLETE: phrase("status.complete.about"),
    }[status.kind]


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
        icon_name, words, urgent = _FACES[self._catalogs.status.kind]
        self.show_as(icon_name, words, urgent)


class StatusPanel(QWidget):
    """按了狀態打開的小面板"""

    def __init__(
        self, window: QWidget, catalogs: Catalogs, sign_in: Callable[[], Any], choose: Callable[[], Any],
        look_at: Callable[[ScorePlace], Any],
    ):
        """
        Args:
            window: 主視窗
            catalogs: 這台電腦上的譜庫
            sign_in: 登入 Google
            choose: 到「換一個譜庫」
            look_at: 到譜庫看這一份
        """
        super().__init__(window, Qt.Popup | Qt.FramelessWindowHint | Qt.NoDropShadowWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground)  # 圓角外面透明，底色由裡面那一塊畫
        self._catalogs, self._sign_in, self._choose, self._look_at = catalogs, sign_in, choose, look_at
        self._button: Optional[QWidget] = None
        self._listed: Tuple[LackingScore, ...] = ()
        self._words = Text("")
        self._lines, self._list = QWidget(), column(look.ROW_GAP)
        self._lines.setLayout(self._list)
        self._more = Text("", "muted")
        self._act = PushButton("", self._do)
        self._action: Callable[[], Any] = lambda: None
        inside = column(look.ROW_GAP, (look.PANEL_PAD, look.PAD, look.PANEL_PAD, look.PAD))
        for each in (self._words, self._lines, self._more):
            inside.addWidget(each)
        inside.addLayout(row(None, self._act))
        whole = column()
        whole.addWidget(panel("panel", inside))
        self.setLayout(whole)
        self.setMaximumWidth(look.PANEL_WIDTH)

    def open_beside(self, button: QWidget):
        """在按鈕右邊打開，底邊對齊"""
        self._button = button
        self.refresh()
        self._place()
        self.show()
        self._place()  # 第一次顯示之後，樣式才算進每一樣東西的大小
        (self._act if self._act.isVisibleTo(self) else self).setFocus()

    def refresh(self):
        """照現在的狀態重寫"""
        status = self._catalogs.status
        self._words.set_words(_words(status, bool(self._catalogs.spreadsheet_id)))
        if status.lacking != self._listed:
            self._list_lacking(status.lacking)
        words, self._action = self._offer(status)
        self._act.set_words(words)
        self._act.setVisible(words != "")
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
        if status.kind in (StatusKind.UNREADABLE, StatusKind.INCOMPLETE) and status.can_retry:
            return phrase("status.retry"), self._catalogs.core.start
        return "", lambda: None

    def _do(self):
        """按了按鈕：收起來，再去做"""
        self.close()
        self._action()

    def _list_lacking(self, lacking: Tuple[LackingScore, ...]):
        """列出沒抄下來的：哪一首哪一份、原因與「看這份」"""
        self._listed = lacking
        clear(self._list)
        for each in lacking[:_LISTED]:
            self._list.addWidget(self._line(each))
        self._lines.setVisible(bool(lacking))
        self._more.setVisible(len(lacking) > _LISTED)
        self._more.set_words(phrase("status.more", count=len(lacking) - _LISTED))

    def _line(self, lacking: LackingScore) -> QWidget:
        """一份"""
        place = lacking.place

        def look_at():
            """收起來，到譜庫看這一份"""
            self.close()
            self._look_at(place)
        name = ShortText(beside(place.title or phrase("status.unlisted"), place.voice or phrase("library.score")))
        look_button = PushButton(phrase("status.look"), look_at)
        look_button.setEnabled(bool(place.piece_id))
        line, items = QWidget(), row(name, Text(_WHY[lacking.why], "muted"), None, look_button)
        items.setSpacing(look.PAD)
        line.setLayout(items)
        return line

    def _place(self):
        """放在按鈕右邊"""
        self.adjustSize()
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
