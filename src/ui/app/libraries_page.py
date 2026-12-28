# -*- coding: utf-8 -*-
"""
「換一個譜庫」：一張卡片，選一個打開，或開一個新的（ui/app/library_card.py）
"""
from PySide6.QtCore import Signal
from core.locale import phrase
from services.catalogs import Catalogs
from ui.app.library_card import LibraryCard
from ui.app.parts import Page, PushButton
from ui.app.sign_in import SignIn


class LibrariesPage(Page):
    """選一個譜庫"""

    cancelled = Signal()

    def __init__(self, catalogs: Catalogs, sign_in: SignIn):
        """
        Args:
            catalogs: 這台電腦上的譜庫
            sign_in: 登入 Google
        """
        cancel = PushButton(phrase("google.cancel"), lambda: self.cancelled.emit())
        super().__init__(phrase("google.page"), cancel)
        self.card = LibraryCard(catalogs, sign_in)
        self.card.busy.connect(lambda busy: cancel.setEnabled(not busy))
        self.add(self.card)
