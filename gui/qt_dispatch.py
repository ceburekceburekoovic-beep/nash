from __future__ import annotations

import logging
from collections.abc import Callable

from PySide6.QtCore import QCoreApplication, QObject, QThread, Qt, Signal, Slot


logger = logging.getLogger("nash.gui.qt_dispatch")


class QtUiDispatcher(QObject):
    """Marshal callbacks from any thread onto the Qt application thread.

    Construct this object on the application (GUI) thread and keep it alive
    until the coordinator has stopped and invalidated all pending callbacks.
    The explicit QueuedConnection ensures callbacks are deferred even when
    dispatch() is called from the owner thread.
    """

    _callback_requested = Signal(object)

    def __init__(self, parent: QObject | None = None) -> None:
        app = QCoreApplication.instance()
        if app is None:
            raise RuntimeError("A QCoreApplication must exist before QtUiDispatcher")
        app_thread = app.thread()
        if QThread.currentThread() != app_thread:
            raise RuntimeError("QtUiDispatcher must be created on the application thread")
        if parent is not None and parent.thread() != app_thread:
            raise RuntimeError("QtUiDispatcher parent must belong to the application thread")

        super().__init__(parent)
        self._callback_requested.connect(
            self._run_callback,
            Qt.ConnectionType.QueuedConnection,
        )

    def dispatch(self, callback: Callable[[], None]) -> None:
        """Queue a zero-argument callback for execution on the application thread."""
        if not callable(callback):
            raise TypeError("callback must be callable")
        self._callback_requested.emit(callback)

    @Slot(object)
    def _run_callback(self, callback: object) -> None:
        """Execute a queued callback; keep exceptions out of Qt's event loop."""
        if not callable(callback):
            logger.error("Qt dispatcher received a non-callable callback")
            return
        try:
            callback()
        except Exception:
            logger.exception("A queued Nash UI callback failed")
