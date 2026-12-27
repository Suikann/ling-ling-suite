# -*- coding: utf-8 -*-
"""
關視窗時還有沒傳到 Google 的：先留著，在上方說還有幾處，讓人選傳完再關或現在關

改的都已經存在這台電腦，下次打開會接著傳，所以只說一次：再按一次關閉就直接關；按了「先不理」是不關了，下次關再說。沒有網路、沒登入時等不到傳完，只給「現在關閉」。
系統要關機時不擋。
"""
from enum import Enum, auto
from typing import Callable, Optional
from PySide6.QtGui import QGuiApplication
from core.catalog_status import CatalogStatus
from core.locale import phrase
from services.catalogs import Catalogs
from ui.app.messages import Notice

# 上方提示的鍵
_NOTICE = "window.leaving"


class _Leaving(Enum):
    """人要關了沒有"""
    NO = auto()
    ASKED = auto()      # 按過關閉，寫著還有幾處
    WHEN_SENT = auto()  # 選了「傳完再關」


class Leaving:
    """關視窗前看傳完了沒有"""

    def __init__(self, catalogs: Catalogs, set_notice: Callable[[str, Optional[Notice]], None], close: Callable[[], object]):
        """
        Args:
            catalogs: 這台電腦上的譜庫
            set_notice: 主視窗的 set_notice
            close: 關視窗
        """
        self._catalogs, self._set_notice, self._close = catalogs, set_notice, close
        self._state = _Leaving.NO

    def may_close(self) -> bool:
        """視窗現在能不能關；不能時已經在上方說了"""
        if self._state is not _Leaving.NO or QGuiApplication.instance().isSavingSession() or not self._left(self._catalogs.status):
            return True
        self._state = _Leaving.ASKED
        self.refresh()
        return False

    def wait(self):
        """傳完再關"""
        self._state = _Leaving.WHEN_SENT
        status = self._catalogs.status
        if status.failed_uploads:
            self._catalogs.core.start()  # 傳不上去的也再試一次
        else:
            self._catalogs.core.send_now()
        self.refresh()

    def refresh(self):
        """狀態變了：剩幾處跟著改，傳完了就收走；選了傳完再關的就關"""
        if self._state is _Leaving.NO:
            return
        status = self._catalogs.status  # 背後隨時在變，只看一次：看兩次會說還有沒傳的、又說等也沒有用
        left = self._left(status)
        if not left:
            waited, self._state = self._state is _Leaving.WHEN_SENT, _Leaving.NO
            self._set_notice(_NOTICE, None)
            if waited:
                self._close()
            return
        now = (phrase("window.leaving.now"), self._close)
        if self._state is _Leaving.WHEN_SENT and status.will_send:
            self._set_notice(_NOTICE, Notice(
                phrase("window.leaving.waiting", count=left), (now,), dismissed=self._stay,
            ))
            return
        self._state = _Leaving.ASKED  # 等到一半斷線或傳不上去的，不再等著關
        wait = ((phrase("window.leaving.wait"), self.wait),) if status.will_send or status.failed_uploads else ()
        self._set_notice(_NOTICE, Notice(
            phrase("window.leaving", count=left), (*wait, now), urgent=True, dismissed=self._stay,
        ))

    def _stay(self):
        """按了「先不理」：不關了，下次要關再說一次"""
        self._state = _Leaving.NO
        self._set_notice(_NOTICE, None)

    def _left(self, status: CatalogStatus) -> int:
        """還有幾處沒傳：只在這台電腦的譜庫沒有要傳的，壞掉的檔等也沒有用"""
        return status.unsent + status.failed_uploads if self._catalogs.spreadsheet_id else 0
