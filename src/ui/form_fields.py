# -*- coding: utf-8 -*-
"""
表單裡人填的欄位：重新建立表單時，打了還沒儲存的字留得住

譜庫視窗的頁籤在顯示的曲目被改了時以新讀到的內容重新建立（例如收進了人在譜庫目錄上改的）。建立時把每個欄位以鍵記進
FormFields，連同那時的內容；換成新的之前取出跟那時不同的（typed），建好後填回去（type_again）。沒動過的欄位就顯示新的值，
填回去的跟新的值不同，按儲存照樣算改過。

使用範例：
    from ui.form_fields import FormFields
    fields = FormFields()
    fields.add("title", QLineEdit(piece.title))
    typed, focus = fields.typed(), fields.focus()       # 換掉舊的表單之前
    renewed.type_again(typed)                            # 新的表單
    renewed.focus_again(focus)
"""
from typing import Dict, Hashable, Mapping, Optional, Tuple, Union

from PySide6.QtWidgets import QComboBox, QLineEdit, QTableWidgetItem, QTextEdit

# 文字欄、多行文字、可以打字或只能挑的選單、表格的一格
Field = Union[QLineEdit, QTextEdit, QComboBox, QTableWidgetItem]
# 游標所在的欄位的鍵與位置
Focus = Tuple[Hashable, int]


class FormFields:
    """一張表單裡人填得了的欄位，連同建立時的內容"""

    def __init__(self):
        """還沒有欄位"""
        self._fields: Dict[Hashable, Tuple[Field, str]] = {}

    def add(self, key: Hashable, field: Field) -> None:
        """記下一個填好內容的欄位；鍵在重新建立之後要相同（例如欄位名稱，或那一筆的編號與欄位名稱）"""
        self._fields[key] = (field, _text(field))

    def typed(self) -> Dict[Hashable, str]:
        """人改過的欄位現在的內容"""
        return {key: _text(field) for key, (field, shown) in self._fields.items() if _text(field) != shown}

    def type_again(self, typed: Mapping[Hashable, str]) -> None:
        """把人打的填回去；已經沒有的欄位略過"""
        for key, text in typed.items():
            if key in self._fields:
                _set_text(self._fields[key][0], text)

    def focus(self) -> Optional[Focus]:
        """游標在哪個欄位的哪個位置；不在這些欄位裡時為 None"""
        for key, (field, _) in self._fields.items():
            if not isinstance(field, QTableWidgetItem) and field.window().focusWidget() is field:
                editor = field.lineEdit() if isinstance(field, QComboBox) else field
                if isinstance(editor, QTextEdit):
                    return key, editor.textCursor().position()
                return key, editor.cursorPosition() if editor is not None else 0
        return None

    def focus_again(self, focus: Optional[Focus]) -> None:
        """游標放回原本的欄位與位置"""
        if focus is None or focus[0] not in self._fields:
            return
        field = self._fields[focus[0]][0]
        field.setFocus()
        editor = field.lineEdit() if isinstance(field, QComboBox) else field
        if isinstance(editor, QTextEdit):
            cursor = editor.textCursor()
            cursor.setPosition(min(focus[1], len(editor.toPlainText())))
            editor.setTextCursor(cursor)
        elif editor is not None:
            editor.setCursorPosition(focus[1])


def _text(field: Field) -> str:
    """一個欄位現在的內容"""
    if isinstance(field, QTextEdit):
        return field.toPlainText()
    return field.currentText() if isinstance(field, QComboBox) else field.text()


def _set_text(field: Field, text: str) -> None:
    """填進一個欄位；選單有這一項時選它，只能挑的選單沒有這一項時不動"""
    if isinstance(field, QTextEdit):
        field.setPlainText(text)
    elif isinstance(field, QComboBox):
        index = field.findText(text)
        if index >= 0:
            field.setCurrentIndex(index)
        elif field.isEditable():
            field.setEditText(text)
    else:
        field.setText(text)
