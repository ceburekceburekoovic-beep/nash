from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from PySide6.QtWidgets import QWidget

from .context import ApplicationContext
from .notes import NotesWidget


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
        if not app_id or not title or not callable(factory):
            raise ValueError("app_id, title, and a callable factory are required")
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
    return registry
