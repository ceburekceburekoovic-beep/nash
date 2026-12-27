from __future__ import annotations

import logging
from collections.abc import Callable

from PySide6.QtCore import QObject, Qt, Signal, Slot


logger = logging.getLogger("nash.gui.qt_dispatch")


class QtUiDispatcher(QObject):
    """Marshal callbacks from any thread onto this object's Qt thread.

    Construct this object on the GUI thread and keep it alive for as long as
    the coordinator may dispatch callbacks. The explicit QueuedConnection is
    important: even calls originating on the GUI thread are deferred through
    the Qt event queue instead of being invoked reentrantly.
    """

    _callback_requested = Signal(object)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._callback_requested.connect(
            self._run_callback,
            Qt.ConnectionType.QueuedConnection,
        )

    def dispatch(self, callback: Callable[[], None]) -> None:
        """Queue a zero-argument callback for execution on the GUI thread."""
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
