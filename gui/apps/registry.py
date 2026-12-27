from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from PySide6.QtWidgets import QWidget

from .context import ApplicationContext
from .notes import NotesWidget
from .tic_tac_toe import TicTacToeWidget


ApplicationFactory = Callable[[ApplicationContext, QWidget | None], QWidget]


@dataclass(frozen=True, slots=True)
class ApplicationSpec:
    app_id: str
    title: str
    factory: ApplicationFactory


class ApplicationRegistry:
    """Maps stable application IDs to independent QWidget instances."""

    def __init__(self) -> None:
        self._specs: dict[str, ApplicationSpec] = {}

    def register(self, app_id: str, title: str, factory: ApplicationFactory) -> None:
        if not isinstance(app_id, str) or not app_id.strip():
            raise ValueError("app_id must be a non-empty string")
        if not isinstance(title, str) or not title.strip():
            raise ValueError("title must be a non-empty string")
        if not callable(factory):
            raise ValueError("factory must be callable")

        if app_id != app_id.strip():
            raise ValueError("app_id must not contain surrounding whitespace")
        title = title.strip()
        if app_id in self._specs:
            raise ValueError(f"Application {app_id!r} is already registered")
        self._specs[app_id] = ApplicationSpec(app_id, title, factory)

    def contains(self, app_id: str) -> bool:
        return app_id in self._specs

    def title(self, app_id: str) -> str:
        return self._specs[app_id].title

    def create_widget(
        self, app_id: str, context: ApplicationContext, parent: QWidget | None = None
    ) -> QWidget:
        try:
            spec = self._specs[app_id]
        except KeyError as error:
            raise KeyError(f"Unknown application: {app_id}") from error
        widget = spec.factory(context, parent)
        if not isinstance(widget, QWidget):
            raise TypeError(f"Factory for {app_id!r} must return a QWidget")
        return widget


def create_default_registry() -> ApplicationRegistry:
    registry = ApplicationRegistry()
    registry.register(
        "notes",
        "Заметки",
        lambda context, parent: NotesWidget(context.notes_document, parent),
    )
    registry.register(
        "tic_tac_toe",
        "Крестики-нолики",
        lambda context, parent: TicTacToeWidget(context.tic_tac_toe_game, parent),
    )
    return registry
