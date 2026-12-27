from __future__ import annotations

import logging
import weakref
from threading import RLock
from typing import Any

from PySide6.QtCore import QObject, QThread, Signal
from PySide6.QtWidgets import QWidget
from shiboken6 import isValid

from core.coordinator import NashCoordinator
from core.event_bus import Event
from core.safety import ActionCancelled, ActionExecutionContext, ActionProposal, ActionRejected
from .apps.context import ApplicationContext
from .apps.notes import NotesDocument
from .apps.tic_tac_toe import TicTacToeGame
from .apps.registry import ApplicationRegistry, create_default_registry
from .qt_dispatch import QtUiDispatcher
from input.qt_mouse import QtVirtualMouseAdapter
from input.virtual_mouse import VirtualMouseError
from input.qt_keyboard import QtVirtualKeyboardAdapter
from input.virtual_keyboard import VirtualKeyboardError


logger = logging.getLogger("nash.gui.session")

_MOUSE_ACTIONS = frozenset({"move", "click", "mouse_move", "mouse_down", "mouse_up", "mouse_click"})
_KEYBOARD_ACTIONS = frozenset({"key_down", "key_up", "release_all_keys"})


class NashSession(QObject):
    """Own shared services used by both user-facing windows."""

    status_changed = Signal()
    event_received = Signal(object)
    tick_received = Signal(int)

    def __init__(
        self,
        parent: QObject | None = None,
        *,
        interval_seconds: float = 1.0,
    ) -> None:
        super().__init__(parent)
        self._active_app_id: str | None = None
        self._app_epoch = 0
        self._app_state_lock = RLock()
        self._app_transitioning = False
        self._closed = False
        self._input_root_ref: weakref.ReferenceType[QWidget] | None = None
        self.virtual_mouse = QtVirtualMouseAdapter()
        self.virtual_keyboard = QtVirtualKeyboardAdapter()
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
            active_app_provider=lambda: self._active_app_snapshot()[0],
            active_app_snapshot_provider=self._active_app_snapshot,
            executor=self._execute_virtual_action,
            interval_seconds=interval_seconds,
        )
        self.coordinator.event_bus.subscribe("cognitive.tick", self._on_tick)
        for event_type in ("action.executed", "action.rejected", "coordinator.error"):
            self.coordinator.event_bus.subscribe(event_type, self._on_event)

    def set_input_root(self, root: QWidget | None) -> None:
        """Bind Nash's virtual mouse to its own active application widget."""
        self._assert_gui_thread()
        if root is not None and (
            not isinstance(root, QWidget) or not isValid(root)
        ):
            raise TypeError("root must be a live QWidget or None")
        current = self._input_root()
        if current is root and (
            root is not None or self._input_root_ref is None
        ):
            return
        self.virtual_mouse.release_all_buttons()
        self._input_root_ref = weakref.ref(root) if root is not None else None

    def _input_root(self) -> QWidget | None:
        root = self._input_root_ref() if self._input_root_ref is not None else None
        if root is None:
            return None
        if not isValid(root):
            self._input_root_ref = None
            return None
        return root

    def _queue_mouse_action(
        self,
        action_type: str,
        x: int,
        y: int,
        button: str | None = None,
    ) -> bool:
        if self._closed:
            return False
        app_id, app_epoch = self._active_app_snapshot()
        if app_id is None:
            return False
        payload: dict[str, Any] = {"x": x, "y": y}
        if button is not None:
            payload["button"] = button
        return self.coordinator.submit_action(
            ActionProposal(
                app_id=app_id,
                action_type=action_type,
                payload=payload,
                app_epoch=app_epoch,
            )
        )

    def queue_mouse_move(self, x: int, y: int) -> bool:
        return self._queue_mouse_action("mouse_move", x, y)

    def queue_mouse_down(self, x: int, y: int, button: str = "left") -> bool:
        return self._queue_mouse_action("mouse_down", x, y, button)

    def queue_mouse_up(self, x: int, y: int, button: str = "left") -> bool:
        return self._queue_mouse_action("mouse_up", x, y, button)

    def queue_mouse_click(self, x: int, y: int, button: str = "left") -> bool:
        return self._queue_mouse_action("mouse_click", x, y, button)

    def _queue_keyboard_action(self, action_type: str, key: str | None = None) -> bool:
        """Queue one keyboard transition with an atomic app/epoch snapshot."""
        if self._closed:
            return False
        app_id, app_epoch = self._active_app_snapshot()
        if app_id is None:
            return False
        payload = {} if action_type == "release_all_keys" else {"key": key}
        return self.coordinator.submit_action(
            ActionProposal(
                app_id=app_id,
                action_type=action_type,
                payload=payload,
                app_epoch=app_epoch,
            )
        )

    def queue_key_down(self, key: str) -> bool:
        return self._queue_keyboard_action("key_down", key)

    def queue_key_up(self, key: str) -> bool:
        return self._queue_keyboard_action("key_up", key)

    def queue_release_all_keys(self) -> bool:
        """Queue a normal, SafetyGate-authorized keyboard release action."""
        return self._queue_keyboard_action("release_all_keys")

    def queue_tic_tac_toe_move(self, index: int, player: str) -> bool:
        """Queue one Nash move; execution remains gated by the next UI tick."""
        if self._closed:
            return False
        proposal = ActionProposal(
            app_id="tic_tac_toe",
            action_type="app_action",
            payload={"command": "play", "index": index, "player": player},
            app_epoch=self._active_app_snapshot()[1],
        )
        return self.coordinator.submit_action(proposal)

    def _execute_virtual_action(self, context: ActionExecutionContext) -> dict[str, Any]:
        """Execute one app command on the owning Qt thread."""
        if QThread.currentThread() != self.thread():
            raise RuntimeError("Virtual app actions must execute on the session Qt thread")

        context.raise_if_cancelled()
        proposal = context.proposal
        if proposal.action_type in _MOUSE_ACTIONS:
            return self._execute_mouse_action(context)
        if proposal.action_type in _KEYBOARD_ACTIONS:
            return self._execute_keyboard_action(context)
        active_app_id, active_app_epoch = self._active_app_snapshot()
        if proposal.app_epoch is None or proposal.app_epoch != active_app_epoch:
            raise ActionRejected("Application view changed", code="stale_epoch")
        if proposal.app_id != "tic_tac_toe" or active_app_id != proposal.app_id:
            raise ActionRejected("Unsupported application", code="app_mismatch")
        if proposal.action_type != "app_action":
            raise ActionRejected("Unsupported action type", code="invalid_action")

        payload = proposal.payload
        if set(payload) != {"command", "index", "player"} or payload["command"] != "play":
            raise ActionRejected("Unsupported tic-tac-toe command", code="invalid_payload")

        snapshot = self.tic_tac_toe_game.snapshot
        index = payload["index"]
        player = payload["player"]
        if snapshot.finished:
            raise ActionRejected("The game has finished", code="game_finished")
        if (
            isinstance(index, bool)
            or not isinstance(index, int)
            or not 0 <= index < 9
        ):
            raise ActionRejected("Invalid board cell", code="invalid_move")
        if snapshot.board[index] is not None:
            raise ActionRejected("The selected cell is occupied", code="cell_occupied")
        if player != snapshot.current_player:
            raise ActionRejected("It is not this player's turn", code="wrong_turn")
        if not self.tic_tac_toe_game.play(index, player):
            raise ActionRejected("Move is no longer valid", code="invalid_move")

        return {
            "status": "move_applied",
            "app_id": proposal.app_id,
            "index": payload["index"],
            "player": payload["player"],
            "moves": self.tic_tac_toe_game.snapshot.moves,
        }

    def _execute_keyboard_action(
        self, context: ActionExecutionContext
    ) -> dict[str, Any]:
        """Execute one authorized virtual keyboard transition in Nash's workspace."""
        proposal = context.proposal
        active_app_id, active_app_epoch = self._active_app_snapshot()
        if proposal.app_epoch is None or proposal.app_epoch != active_app_epoch:
            raise ActionRejected("Application view changed", code="stale_epoch")
        if proposal.app_id != active_app_id:
            raise ActionRejected("Unsupported application", code="app_mismatch")

        root = self._input_root()
        if root is None:
            raise ActionRejected(
                "Nash's application workspace is unavailable",
                code="target_unavailable",
            )

        action_type = proposal.action_type
        payload = proposal.payload
        key = payload.get("key")
        was_pressed = (
            key in self.virtual_keyboard.pressed_modifiers
            if key in {"shift", "ctrl", "alt"}
            else key in self.virtual_keyboard.pressed_keys
        ) if action_type in {"key_down", "key_up"} else False

        context.raise_if_cancelled()
        try:
            if action_type == "key_down":
                self.virtual_keyboard.key_down(root, key)
            elif action_type == "key_up":
                self.virtual_keyboard.key_up(root, key)
            elif action_type == "release_all_keys":
                self.virtual_keyboard.release_all_keys()
            else:
                raise ActionRejected("Unsupported keyboard action", code="invalid_action")

            context.raise_if_cancelled()
            if self._active_app_snapshot() != (proposal.app_id, proposal.app_epoch):
                raise ActionRejected("Application view changed", code="stale_epoch")
        except ActionCancelled:
            # Cancellation after a newly acquired key-down must undo only this
            # action's key. Never reset keys that were already held beforehand.
            if (
                action_type == "key_down"
                and not was_pressed
                and (
                    key in self.virtual_keyboard.pressed_modifiers
                    if key in {"shift", "ctrl", "alt"}
                    else key in self.virtual_keyboard.pressed_keys
                )
            ):
                try:
                    self.virtual_keyboard.key_up(root, key)
                except VirtualKeyboardError:
                    # Focus loss clears the adapter's logical state and never
                    # redirects the release to a different widget.
                    pass
            raise
        except VirtualKeyboardError as error:
            raise ActionRejected(str(error), code=error.code) from error

        return {
            "status": action_type,
            "app_id": proposal.app_id,
            "key": key,
        }

    def _execute_mouse_action(
        self, context: ActionExecutionContext
    ) -> dict[str, Any]:
        """Execute one authorized virtual mouse event in Nash's workspace."""
        proposal = context.proposal
        active_app_id, active_app_epoch = self._active_app_snapshot()
        if proposal.app_epoch is None or proposal.app_epoch != active_app_epoch:
            raise ActionRejected("Application view changed", code="stale_epoch")
        if proposal.app_id != active_app_id:
            raise ActionRejected("Unsupported application", code="app_mismatch")

        payload = proposal.payload
        x, y = payload.get("x"), payload.get("y")
        button = payload.get("button", "left")
        if (
            isinstance(x, bool) or not isinstance(x, int)
            or isinstance(y, bool) or not isinstance(y, int)
        ):
            raise ActionRejected(
                "Mouse coordinates must be integer pixels",
                code="invalid_coordinate",
            )
        if proposal.action_type in {"click", "mouse_click", "mouse_down", "mouse_up"}:
            if not isinstance(button, str) or button not in {"left", "middle", "right"}:
                raise ActionRejected("Invalid mouse button", code="invalid_mouse_button")

        root = self._input_root()
        if root is None:
            raise ActionRejected(
                "Nash's application workspace is unavailable",
                code="target_unavailable",
            )

        is_move = proposal.action_type in {"move", "mouse_move"}
        is_click = proposal.action_type in {"click", "mouse_click"}
        point: tuple[int, int] | None = None
        click_started = False
        try:
            context.raise_if_cancelled()
            if is_move:
                point = self.virtual_mouse.move_to(root, x, y)
            elif proposal.action_type == "mouse_down":
                point = self.virtual_mouse.button_down(root, x, y, button)
            elif proposal.action_type == "mouse_up":
                point = self.virtual_mouse.button_up(root, x, y, button)
            elif is_click:
                point = self.virtual_mouse.button_down(root, x, y, button)
                click_started = button in self.virtual_mouse.pressed_buttons
                context.raise_if_cancelled()
                self.virtual_mouse.button_up(root, x, y, button)
                click_started = button in self.virtual_mouse.pressed_buttons
            else:
                raise ActionRejected("Unsupported mouse action", code="invalid_action")

            context.raise_if_cancelled()
            if self._active_app_snapshot() != (proposal.app_id, proposal.app_epoch):
                raise ActionRejected("Application view changed", code="stale_epoch")
        except ActionCancelled:
            raise
        except ActionRejected:
            raise
        except VirtualMouseError as error:
            raise ActionRejected(str(error), code=error.code) from error
        except Exception as error:
            if is_click:
                raise ActionRejected(
                    "Mouse click was interrupted before completion",
                    code="mouse_click_interrupted",
                ) from error
            raise
        finally:
            # A click is one logical operation: never leave its own button
            # held if cancellation or an exception occurs between press/release.
            if is_click and (
                click_started or button in self.virtual_mouse.pressed_buttons
            ):
                if button in self.virtual_mouse.pressed_buttons:
                    try:
                        self.virtual_mouse.button_up(root, x, y, button)
                    except Exception:
                        # If Qt invalidated the captured target, the adapter may
                        # already have reset its logical state. Only use the
                        # emergency all-buttons path while this click's button
                        # is still recorded as pressed.
                        if button in self.virtual_mouse.pressed_buttons:
                            self.virtual_mouse.release_all_buttons()

        return {
            "status": proposal.action_type,
            "app_id": proposal.app_id,
            "x": x,
            "y": y,
            "button": button if not is_move else None,
            "local_x": point[0],
            "local_y": point[1],
        }

    def start(self) -> None:
        if self._closed:
            raise RuntimeError("NashSession is closed")
        self.coordinator.start()
        self.status_changed.emit()

    @property
    def active_app_id(self) -> str | None:
        return self._active_app_snapshot()[0]

    @property
    def app_epoch(self) -> int:
        return self._active_app_snapshot()[1]

    def _active_app_snapshot(self) -> tuple[str | None, int]:
        """Return app identity and generation as one consistent snapshot."""
        with self._app_state_lock:
            return self._active_app_id, self._app_epoch

    def set_active_app(self, app_id: str | None) -> None:
        self._assert_gui_thread()
        if self._closed:
            return
        # The mouse adapter is GUI-thread confined. Keep the generation
        # transition and emergency release in one critical section so no
        # observer can pair a new epoch with a pre-transition held gesture.
        with self._app_state_lock:
            if app_id == self._active_app_id or self._app_transitioning:
                return
            self._app_transitioning = True
            try:
                self.virtual_mouse.release_all_buttons()
                self._active_app_id = app_id
                self._app_epoch += 1
            finally:
                self._app_transitioning = False
        self.status_changed.emit()

    def _assert_gui_thread(self) -> None:
        if QThread.currentThread() != self.thread():
            raise RuntimeError("NashSession GUI state must be changed on its Qt thread")

    def set_enabled(self, enabled: bool) -> bool:
        self._assert_gui_thread()
        if self._closed:
            return False
        changed = self.coordinator.resume() if enabled else self.coordinator.pause()
        if not enabled:
            self.virtual_mouse.release_all_buttons()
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
        self._assert_gui_thread()
        if self._closed:
            return
        self._closed = True
        stopped = self.coordinator.close(timeout=3.0)
        self.virtual_mouse.release_all_buttons()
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
