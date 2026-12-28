# -*- coding: utf-8 -*-
"""
系統的選檔視窗；測試時整個換成替身
"""
from typing import List
from PySide6.QtWidgets import QFileDialog, QWidget
from core.constants import ARCHIVE_EXTENSION, PDF_EXTENSION
from core.locale import t


class FilePicker:
    """系統的選檔視窗"""

    def scores(self, parent: QWidget) -> List[str]:
        """選幾份譜或壓縮檔

        Args:
            parent: 主視窗

        Returns:
            選到的檔；按取消時是空的
        """
        kinds = f"{t('import.filter')} (*{PDF_EXTENSION} *{ARCHIVE_EXTENSION})"
        return QFileDialog.getOpenFileNames(parent, t("import.title"), "", kinds)[0]

    def score(self, parent: QWidget) -> str:
        """選一份譜；按取消時是空字串"""
        return QFileDialog.getOpenFileName(parent, t("score.choose"), "", f"{t('import.filter')} (*{PDF_EXTENSION})")[0]

    def folder(self, parent: QWidget) -> str:
        """選一個資料夾；按取消時是空字串"""
        return QFileDialog.getExistingDirectory(parent, t("import.title"))

    def old_library(self, parent: QWidget) -> str:
        """選舊的譜庫放在哪個資料夾；按取消時是空字串"""
        return QFileDialog.getExistingDirectory(parent, t("old.choose.title"))

    def export_folder(self, parent: QWidget, start: str) -> str:
        """選匯出到哪個資料夾；按取消時是空字串

        Args:
            parent: 主視窗
            start: 從哪裡開始看；還沒選過時是空字串
        """
        return QFileDialog.getExistingDirectory(parent, t("export.choose.title"), start)
