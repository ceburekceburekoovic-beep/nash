"""Qt-only adapter that injects virtual mouse events into Nash widgets.

No operating-system input APIs are used. Events are delivered synchronously
inside the Qt application with QApplication.sendEvent().
"""

from __future__ import annotations

import weakref
from typing import Final

from PySide6.QtCore import QCoreApplication, QEvent, QPoint, QPointF, QThread, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import QApplication, QWidget

from .virtual_mouse import (
    MOUSE_BUTTONS,
    ProjectionResult,
    VirtualMouseError,
    VirtualMouseState,
    project_workspace_to_widget,
)


_BUTTONS: Final[dict[str, Qt.MouseButton]] = {
    "left": Qt.MouseButton.LeftButton,
    "middle": Qt.MouseButton.MiddleButton,
    "right": Qt.MouseButton.RightButton,
}


class QtVirtualMouseAdapter:
    """Deliver virtual mouse events to widgets on the Qt application thread.

    The root widget is the active application widget in Nash's own window.
    Coordinates are projected from the fixed logical workspace into that
    widget. A press captures its receiving child until all buttons are up,
    matching normal Qt mouse-grab behavior for a click/drag sequence.
    """

    def __init__(self, state: VirtualMouseState | None = None) -> None:
        if state is not None and not isinstance(state, VirtualMouseState):
            raise TypeError("state must be a VirtualMouseState")
        self._state = state if state is not None else VirtualMouseState()
        self._grab_root: weakref.ReferenceType[QWidget] | None = None
        self._grab_target: weakref.ReferenceType[QWidget] | None = None
        self._last_projected_pos: tuple[int, int] | None = None

    @property
    def state(self) -> VirtualMouseState:
        return self._state

    @property
    def cursor_pos(self) -> tuple[int, int] | None:
        return self._state.cursor_pos

    @property
    def pressed_buttons(self) -> frozenset[str]:
        return self._state.pressed_buttons

    def move_to(self, root: QWidget, x: int, y: int) -> tuple[int, int]:
        self._assert_gui_thread()
        point = self._project(root, x, y)
        self._state.move_to(x, y)
        self._last_projected_pos = point
        target = self._resolve_target(root, point)
        try:
            self._send_mouse_event(
                root,
                target,
                point,
                QEvent.Type.MouseMove,
                Qt.MouseButton.NoButton,
                self._qt_buttons(self._state.pressed_buttons),
            )
        except RuntimeError:
            self._reset_without_events()
            raise
        return point

    def button_down(
        self, root: QWidget, x: int, y: int, button: str
    ) -> tuple[int, int]:
        self._assert_gui_thread()
        point = self._project(root, x, y)
        target = self._resolve_target(root, point)
        self._state.button_down(x, y, button)
        self._last_projected_pos = point
        if self._grab_target is None:
            self._grab_root = weakref.ref(root)
            self._grab_target = weakref.ref(target)
        try:
            self._send_mouse_event(
                root,
                target,
                point,
                QEvent.Type.MouseButtonPress,
                _BUTTONS[button],
                self._qt_buttons(self._state.pressed_buttons),
            )
        except RuntimeError:
            self._reset_without_events()
            raise
        return point

    def button_up(
        self, root: QWidget, x: int, y: int, button: str
    ) -> tuple[int, int]:
        self._assert_gui_thread()
        point = self._project(root, x, y)
        target = self._resolve_target(root, point)
        self._state.button_up(x, y, button)
        self._last_projected_pos = point
        try:
            self._send_mouse_event(
                root,
                target,
                point,
                QEvent.Type.MouseButtonRelease,
                _BUTTONS[button],
                self._qt_buttons(self._state.pressed_buttons),
            )
        except RuntimeError:
            self._reset_without_events()
            raise
        if not self._state.pressed_buttons:
            self._clear_grab()
        return point

    def release_all_buttons(self) -> tuple[str, ...]:
        """Release held Qt buttons even when normal action authorization is OFF.

        This is an emergency cleanup path for OFF, application switches, and
        shutdown. It is idempotent and always clears the model state. The last
        projected widget-local position is reused, even if the widget has
        since been resized or hidden.
        """
        self._assert_gui_thread()
        released = self._state.release_all_buttons()
        root = self._dereference(self._grab_root)
        target = self._dereference(self._grab_target)
        point = self._last_projected_pos
        try:
            if released and root is not None and target is not None and point is not None:
                for index, name in enumerate(released):
                    remaining = frozenset(released[index + 1 :])
                    self._send_mouse_event(
                        root,
                        target,
                        point,
                        QEvent.Type.MouseButtonRelease,
                        _BUTTONS[name],
                        self._qt_buttons(remaining),
                    )
        except RuntimeError:
            # The target may have been destroyed by Qt during window teardown.
            # The logical state is already clear, so cleanup remains fail-safe.
            pass
        finally:
            self._clear_grab()
        return released

    def _project(self, root: QWidget, x: int, y: int) -> tuple[int, int]:
        if not isinstance(root, QWidget):
            raise TypeError("root must be a QWidget")
        if not root.isVisible() or not root.isEnabled():
            raise VirtualMouseError(
                "target_unavailable",
                "The active application widget is not visible and enabled",
            )
        result: ProjectionResult = project_workspace_to_widget(
            x, y, (0, 0, root.width(), root.height())
        )
        if not result.inside or result.local_x is None or result.local_y is None:
            raise VirtualMouseError("out_of_bounds", "Workspace point cannot be projected")
        return result.local_x, result.local_y

    def _resolve_target(self, root: QWidget, point: tuple[int, int]) -> QWidget:
        grabbed = self._dereference(self._grab_target)
        if self._state.pressed_buttons and grabbed is not None:
            return grabbed
        child = root.childAt(QPoint(*point))
        return child if child is not None else root

    def _send_mouse_event(
        self,
        root: QWidget,
        target: QWidget,
        root_point: tuple[int, int],
        event_type: QEvent.Type,
        button: Qt.MouseButton,
        buttons: Qt.MouseButton,
    ) -> None:
        root_position = QPoint(*root_point)
        local_position = target.mapFrom(root, root_position)
        window_position = target.mapTo(root.window(), local_position)
        global_position = target.mapToGlobal(local_position)
        if event_type == QEvent.Type.MouseMove:
            # QWidget suppresses hover moves by default when mouse tracking is
            # disabled. Virtual movement must remain observable without a press.
            target.setMouseTracking(True)
        event = QMouseEvent(
            event_type,
            QPointF(local_position),
            QPointF(window_position),
            QPointF(global_position),
            button,
            buttons,
            Qt.KeyboardModifier.NoModifier,
        )
        QApplication.sendEvent(target, event)

    @staticmethod
    def _qt_buttons(buttons: frozenset[str]) -> Qt.MouseButton:
        result = Qt.MouseButton.NoButton
        for name in MOUSE_BUTTONS:
            if name in buttons:
                result |= _BUTTONS[name]
        return result

    @staticmethod
    def _dereference(
        reference: weakref.ReferenceType[QWidget] | None,
    ) -> QWidget | None:
        return reference() if reference is not None else None

    def _clear_grab(self) -> None:
        self._grab_root = None
        self._grab_target = None

    def _reset_without_events(self) -> None:
        self._state.release_all_buttons()
        self._clear_grab()

    @staticmethod
    def _assert_gui_thread() -> None:
        app = QCoreApplication.instance()
        if app is None:
            raise RuntimeError("A QCoreApplication must exist before mouse injection")
        if QThread.currentThread() != app.thread():
            raise RuntimeError("Virtual mouse events must be delivered on the Qt application thread")
