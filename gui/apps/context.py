from __future__ import annotations

from dataclasses import dataclass

from .notes import NotesDocument


@dataclass(frozen=True, slots=True)
class ApplicationContext:
    """Shared services supplied to every application view."""

    notes_document: NotesDocument
