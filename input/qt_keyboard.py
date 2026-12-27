"""Qt-only adapter for virtual keyboard events inside Nash widgets.

Events are delivered synchronously with QApplication.sendEvent(); no
operating-system input APIs are used. A held-key sequence is bound to the
focused widget captured by its first key press.
"""

from __future__ import annotations

import weakref
from typing import Final

from PySide6.QtCore import QCoreApplication, QEvent, QThread, Qt
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import QApplication, QWidget
from shiboken6 import isValid

from .virtual_keyboard import (
    MODIFIERS,
    VirtualKeyboardError,
    VirtualKeyboardState,
)


_MODIFIER_FLAGS: Final[dict[str, Qt.KeyboardModifier]] = {
    "shift": Qt.KeyboardModifier.ShiftModifier,
    "ctrl": Qt.KeyboardModifier.ControlModifier,
    "alt": Qt.KeyboardModifier.AltModifier,
}
_MODIFIER_QT_KEYS: Final[dict[str, Qt.Key]] = {
    "shift": Qt.Key.Key_Shift,
    "ctrl": Qt.Key.Key_Control,
    "alt": Qt.Key.Key_Alt,
}
_SPECIAL_QT_KEYS: Final[dict[str, Qt.Key]] = {
    "space": Qt.Key.Key_Space,
    "enter": Qt.Key.Key_Return,
    "escape": Qt.Key.Key_Escape,
    "tab": Qt.Key.Key_Tab,
    "backspace": Qt.Key.Key_Backspace,
    "delete": Qt.Key.Key_Delete,
    "up": Qt.Key.Key_Up,
    "down": Qt.Key.Key_Down,
    "left": Qt.Key.Key_Left,
    "right": Qt.Key.Key_Right,
    "home": Qt.Key.Key_Home,
    "end": Qt.Key.Key_End,
    "page_up": Qt.Key.Key_PageUp,
    "page_down": Qt.Key.Key_PageDown,
}
_QT_KEYS: Final[dict[str, Qt.Key]] = {
    **{key: Qt.Key(ord(key.upper())) for key in "abcdefghijklmnopqrstuvwxyz"},
    **{key: Qt.Key(ord(key)) for key in "0123456789"},
    **_SPECIAL_QT_KEYS,
    **_MODIFIER_QT_KEYS,
}


class QtVirtualKeyboardAdapter:
    """Inject key events into the focused descendant of an application root.

    A held-key sequence remains bound to its original focus widget. If focus
    changes, outstanding releases go only to that original widget; they are
    never redirected to the newly focused widget.
    """

    def __init__(self, state: VirtualKeyboardState | None = None) -> None:
        if state is not None and not isinstance(state, VirtualKeyboardState):
            raise TypeError("state must be a VirtualKeyboardState")
        self._state = state if state is not None else VirtualKeyboardState()
        self._grab_root: weakref.ReferenceType[QWidget] | None = None
        self._grab_target: weakref.ReferenceType[QWidget] | None = None

    @property
    def state(self) -> VirtualKeyboardState:
        return self._state

    @property
    def pressed_keys(self) -> frozenset[str]:
        return self._state.pressed_keys

    @property
    def pressed_modifiers(self) -> frozenset[str]:
        return self._state.pressed_modifiers

    def key_down(self, root: QWidget, key: str) -> str:
        self._assert_gui_thread()
        self._state._validate_key(key)
        already_pressed = (
            key in self._state.pressed_modifiers
            if key in MODIFIERS
            else key in self._state.pressed_keys
        )
        if already_pressed:
            self._resolve_sequence_target(root)
            return key

        target = self._resolve_sequence_target(root)
        if self._grab_target is None:
            self._begin_sequence(root, target)
        modifiers_before = self._state.pressed_modifiers
        self._state.key_down(key)
        try:
            self._send_key_event(
                target, QEvent.Type.KeyPress, key, False,
                modifiers_before if key in MODIFIERS else None,
            )
        except RuntimeError as error:
            self._reset_without_events()
            raise VirtualKeyboardError(
                "target_unavailable", "The focused widget became unavailable"
            ) from error
        return key

    def key_up(self, root: QWidget, key: str) -> str:
        self._assert_gui_thread()
        self._state._validate_key(key)
        is_pressed = (
            key in self._state.pressed_modifiers
            if key in MODIFIERS
            else key in self._state.pressed_keys
        )
        if not is_pressed:
            return self._state.key_up(key)
        target = self._resolve_sequence_target(root)
        modifiers_before = self._state.pressed_modifiers
        self._state.key_up(key)
        try:
            self._send_key_event(
                target, QEvent.Type.KeyRelease, key, False,
                modifiers_before if key in MODIFIERS else None,
            )
        except RuntimeError as error:
            self._reset_without_events()
            raise VirtualKeyboardError(
                "target_unavailable", "The focused widget became unavailable"
            ) from error
        if not self._state.pressed_keys and not self._state.pressed_modifiers:
            self._clear_sequence()
        return key

    def release_all_keys(self) -> tuple[str, ...]:
        """Clear logical state and release keys only to the captured target."""
        self._assert_gui_thread()
        modifiers_before = self._state.pressed_modifiers
        released = self._state.release_all_keys()
        root = self._dereference(self._grab_root)
        target = self._dereference(self._grab_target)
        remaining_modifiers = set(modifiers_before)
        try:
            if released and root is not None and target is not None:
                for key in released:
                    try:
                        self._send_key_event(
                            target, QEvent.Type.KeyRelease, key, False,
                            frozenset(remaining_modifiers),
                        )
                    except RuntimeError:
                        # Keep attempting the remaining releases; never redirect.
                        pass
                    if key in MODIFIERS:
                        remaining_modifiers.discard(key)
        except RuntimeError:
            # Qt objects can be destroyed between validity checking and delivery.
            pass
        finally:
            self._clear_sequence()
        return released

    def _resolve_sequence_target(self, root: QWidget) -> QWidget:
        if self._grab_target is not None:
            try:
                self._validate_root(root)
            except VirtualKeyboardError:
                self.release_all_keys()
                raise
            grabbed_root = self._dereference(self._grab_root)
            grabbed_target = self._dereference(self._grab_target)
            if grabbed_root is None or grabbed_target is None:
                self._reset_without_events()
                raise VirtualKeyboardError(
                    "target_unavailable", "The captured focus widget was destroyed"
                )
            if grabbed_root is not root:
                self.release_all_keys()
                raise VirtualKeyboardError(
                    "target_unavailable", "A held-key sequence cannot change root"
                )
            try:
                focus = self._resolve_focus(root)
            except VirtualKeyboardError:
                self.release_all_keys()
                raise
            if focus is not grabbed_target:
                self.release_all_keys()
                raise VirtualKeyboardError(
                    "target_unavailable", "Keyboard focus changed during a held-key sequence"
                )
            return grabbed_target
        return self._resolve_focus(root)

    @staticmethod
    def _validate_root(root: QWidget) -> None:
        if not isinstance(root, QWidget) or not isValid(root):
            raise VirtualKeyboardError(
                "target_unavailable", "The Nash application root is unavailable"
            )
        if not root.isVisible() or not root.isEnabled():
            raise VirtualKeyboardError(
                "target_unavailable", "The Nash application root is hidden or disabled"
            )

    @staticmethod
    def _resolve_focus(root: QWidget) -> QWidget:
        focus = QApplication.focusWidget()
        if (
            focus is None
            or not isValid(focus)
            or not (focus is root or root.isAncestorOf(focus))
            or focus.window() is not root.window()
            or not focus.isVisible()
            or not focus.isEnabled()
        ):
            raise VirtualKeyboardError(
                "target_unavailable",
                "No visible, enabled focus widget belongs to the Nash application root",
            )
        return focus

    def _begin_sequence(self, root: QWidget, target: QWidget) -> None:
        self._grab_root = weakref.ref(root)
        self._grab_target = weakref.ref(target)

    def _send_key_event(
        self, target: QWidget, event_type: QEvent.Type, key: str,
        auto_repeat: bool, modifiers_override: frozenset[str] | None = None,
    ) -> None:
        if not isValid(target):
            raise RuntimeError("Cannot deliver a key event to a destroyed QWidget")
        active_modifiers = (
            self._state.pressed_modifiers
            if modifiers_override is None
            else modifiers_override
        )
        modifiers = Qt.KeyboardModifier.NoModifier
        for name, flag in _MODIFIER_FLAGS.items():
            if name in active_modifiers:
                modifiers |= flag
        text = ""
        if len(key) == 1 and key.isalpha():
            text = key.upper() if "shift" in active_modifiers else key
        event = QKeyEvent(
            event_type, _QT_KEYS[key], modifiers, text, auto_repeat, 1
        )
        QApplication.sendEvent(target, event)

    def _reset_without_events(self) -> None:
        self._state.release_all_keys()
        self._clear_sequence()

    def _clear_sequence(self) -> None:
        self._grab_root = None
        self._grab_target = None

    @staticmethod
    def _dereference(
        reference: weakref.ReferenceType[QWidget] | None,
    ) -> QWidget | None:
        widget = reference() if reference is not None else None
        if widget is None or not isValid(widget):
            return None
        return widget

    @staticmethod
    def _assert_gui_thread() -> None:
        app = QCoreApplication.instance()
        if app is None:
            raise RuntimeError("A QCoreApplication must exist before keyboard injection")
        if QThread.currentThread() != app.thread():
            raise RuntimeError(
                "Virtual keyboard events must be delivered on the Qt application thread"
            )