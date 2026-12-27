from __future__ import annotations

from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QPlainTextEdit, QVBoxLayout, QWidget


class NotesDocument(QObject):
    """In-memory notes document shared by both Nash windows."""

    changed = Signal(str)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._text = ""

    @property
    def text(self) -> str:
        return self._text

    def set_text(self, text: str) -> bool:
        if not isinstance(text, str):
            raise TypeError("Notes content must be a string")
        if text == self._text:
            return False
        self._text = text
        self.changed.emit(text)
        return True


class NotesWidget(QWidget):
    """Editable notes view backed by the session-wide NotesDocument."""

    def __init__(self, document: NotesDocument, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.document = document
        self.editor = QPlainTextEdit(self)
        self.editor.setObjectName("notesEditor")
        self.editor.setPlaceholderText("Записывай здесь заметки…")
        self.editor.setPlainText(document.text)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.editor)
        self.editor.textChanged.connect(self._on_text_changed)
        self.document.changed.connect(self._sync_document)

    def _on_text_changed(self) -> None:
        self.document.set_text(self.editor.toPlainText())

    def _sync_document(self, text: str) -> None:
        if self.editor.toPlainText() == text:
            return
        self.editor.blockSignals(True)
        self.editor.setPlainText(text)
        self.editor.blockSignals(False)
