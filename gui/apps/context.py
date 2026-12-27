from __future__ import annotations

from dataclasses import dataclass

from .notes import NotesDocument
from .tic_tac_toe import TicTacToeGame


@dataclass(frozen=True, slots=True)
class ApplicationContext:
    """Shared services supplied to every application view."""

    notes_document: NotesDocument
    tic_tac_toe_game: TicTacToeGame
