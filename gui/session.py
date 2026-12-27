from __future__ import annotations

import logging
from typing import Any

from PySide6.QtCore import QObject, Signal

from core.coordinator import NashCoordinator
from core.event_bus import Event
from core.safety import ActionExecutionContext
from .apps.context import ApplicationContext
from .apps.notes import NotesDocument
from .apps.tic_tac_toe import TicTacToeGame
from .apps.registry import ApplicationRegistry, create_default_registry
from .qt_dispatch import QtUiDispatcher


logger = logging.getLogger("nash.gui.session")


class NashSession(QObject):
    """Own shared services used by both user-facing windows."""

    status_changed = Signal()
    event_received = Signal(object)
    tick_received = Signal(int)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._active_app_id: str | None = None
        self._closed = False
        self.notes_document = NotesDocument(self)
        self.tic_tac_toe_game = TicTacToeGame(self)
        self.application_context = ApplicationContext(
            notes_document=self.notes_document,
            tic_tac_toe_game=self.tic_tac_toe_game,
        )
        self.application_registry: ApplicationRegistry = create_default_registry()
        self.dispatcher = QtUiDispatcher(self)
        self.coordinator = NashCoordinator(
            (1280, 720),
            dispatch_to_ui=self.dispatcher.dispatch,
            active_app_provider=lambda: self._active_app_id,
            executor=self._execute_virtual_action,
        )
        self.coordinator.event_bus.subscribe("cognitive.tick", self._on_tick)
        for event_type in ("action.executed", "action.rejected", "coordinator.error"):
            self.coordinator.event_bus.subscribe(event_type, self._on_event)

    @staticmethod
    def _execute_virtual_action(context: ActionExecutionContext) -> dict[str, Any]:
        """Placeholder executor; app-specific action routing is added separately."""
        context.raise_if_cancelled()
        return {"status": "virtual_executor_not_connected"}

    def start(self) -> None:
        if self._closed:
            raise RuntimeError("NashSession is closed")
        self.coordinator.start()
        self.status_changed.emit()

    @property
    def active_app_id(self) -> str | None:
        return self._active_app_id

    def set_active_app(self, app_id: str | None) -> None:
        if self._closed:
            return
        if app_id == self._active_app_id:
            return
        self._active_app_id = app_id
        self.status_changed.emit()

    def set_enabled(self, enabled: bool) -> bool:
        if self._closed:
            return False
        changed = self.coordinator.resume() if enabled else self.coordinator.pause()
        if changed:
            self.status_changed.emit()
        return changed

    def _on_tick(self, event: Event) -> None:
        if self._closed:
            return
        tick_index = event.payload.get("tick_index", 0)
        if isinstance(tick_index, int):
            self.tick_received.emit(tick_index)

    def _on_event(self, event: Event) -> None:
        if self._closed:
            return
        self.event_received.emit(event)

    def shutdown(self) -> None:
        if self._closed:
            return
        self._closed = True
        stopped = self.coordinator.close(timeout=3.0)
        bus = self.coordinator.event_bus
        bus.unsubscribe("cognitive.tick", self._on_tick)
        for event_type in ("action.executed", "action.rejected", "coordinator.error"):
            bus.unsubscribe(event_type, self._on_event)
        if stopped:
            self.dispatcher.deleteLater()
        else:
            logger.error(
                "Coordinator clock did not stop within 3 seconds; "
                "keeping the Qt dispatcher alive until process teardown"
            )
