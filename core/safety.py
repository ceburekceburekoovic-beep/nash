from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, field
from threading import Event, RLock
from typing import Any, Callable
from uuid import uuid4
import logging
import math

from input.keyboard_contract import validate_key


logger = logging.getLogger(__name__)


_ALLOWED_ACTIONS = frozenset({
    "click", "move", "key_press", "key_release", "scroll", "text_input",
    "app_action", "mouse_move", "mouse_down", "mouse_up", "mouse_click",
    "key_down", "key_up", "release_all_keys",
})


@dataclass(frozen=True, slots=True)
class ActionProposal:
    """A proposed action confined to one Nash application."""

    app_id: str
    action_type: str
    payload: dict[str, Any] = field(default_factory=dict)
    action_id: str = field(default_factory=lambda: str(uuid4()))
    skill_id: str | None = None
    app_epoch: int | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.app_id, str) or not self.app_id.strip():
            raise ValueError("app_id is required")
        if not isinstance(self.action_type, str) or self.action_type not in _ALLOWED_ACTIONS:
            raise ValueError(f"Unsupported action_type: {self.action_type!r}")
        if self.app_epoch is not None and (
            isinstance(self.app_epoch, bool)
            or not isinstance(self.app_epoch, int)
            or self.app_epoch < 0
        ):
            raise ValueError("app_epoch must be a non-negative integer or None")
        if not isinstance(self.payload, dict):
            raise TypeError("payload must be a dictionary")
        try:
            snapshot = deepcopy(self.payload)
        except Exception as error:
            raise TypeError("payload must contain copyable data only") from error
        object.__setattr__(self, "payload", snapshot)


@dataclass(frozen=True, slots=True)
class SafetyDecision:
    """Auditable result of an authorization or execution attempt."""

    allowed: bool
    reason: str
    action_id: str
    active_app_id: str | None = None
    error_type: str | None = None
    code: str | None = None


@dataclass(frozen=True, slots=True)
class ActionExecutionContext:
    """Executor input with a cooperative cancellation signal.

    Executors must check cancellation between steps. A currently running
    atomic operation cannot be forcibly interrupted by Python.
    """

    proposal: ActionProposal
    cancel_event: Event
    external_cancel_events: tuple[Event, ...] = ()

    @property
    def cancelled(self) -> bool:
        return self.cancel_event.is_set() or any(
            event.is_set() for event in self.external_cancel_events
        )

    def raise_if_cancelled(self) -> None:
        if self.cancelled:
            raise ActionCancelled("Action execution was cancelled")


class ActionCancelled(Exception):
    """Raised by an executor when OFF cancels its in-progress action."""


class ActionRejected(Exception):
    """A normal, typed refusal to apply an otherwise authorized app command."""

    def __init__(
        self,
        message: str = "Application action was rejected",
        *,
        code: str = "application_action_rejected",
    ) -> None:
        if not isinstance(code, str) or not code.strip():
            raise ValueError("rejection code must be a non-empty string")
        super().__init__(message)
        self.code = code


ActionExecutor = Callable[[ActionExecutionContext], Any]


class SafetyGate:
    """Fail-closed authorization for actions inside Nash's virtual UI.

    OFF never waits for an executor: it sets cancellation events while holding
    only the short-lived state lock. Executors run outside that lock and must
    cooperate by checking ActionExecutionContext.cancelled between steps.

    This class does not clear an external action queue or cancel a Skill
    scheduler; the application integration layer must do both on OFF.
    """

    def __init__(self, viewport_size: tuple[int, int]) -> None:
        if (
            not isinstance(viewport_size, tuple)
            or len(viewport_size) != 2
            or any(
                isinstance(value, bool)
                or not isinstance(value, int)
                or value <= 0
                for value in viewport_size
            )
        ):
            raise ValueError("viewport_size must be a pair of positive integers")

        self._width, self._height = viewport_size
        self._paused = True
        self._lock = RLock()
        self._active_executions: dict[str, Event] = {}

    @property
    def is_paused(self) -> bool:
        with self._lock:
            return self._paused

    @property
    def active_execution_count(self) -> int:
        """Number of executors that have not yet left SafetyGate.execute()."""
        with self._lock:
            return len(self._active_executions)

    def set_paused(self, paused: bool) -> bool:
        """Set OFF state without waiting for executors.

        OFF always signals active executions. ON is rejected while any prior
        executor is still unwinding, including executions started by direct
        SafetyGate.execute() calls outside ActionRuntime.
        """
        if not isinstance(paused, bool):
            raise TypeError("paused must be a bool")
        with self._lock:
            if not paused and self._active_executions:
                return False
            changed = self._paused != paused
            self._paused = paused
            if paused:
                for cancel_event in self._active_executions.values():
                    cancel_event.set()
            return changed

    def evaluate(
        self,
        proposal: ActionProposal,
        active_app_id: str | None,
        *,
        active_app_epoch: int | None = None,
        enforce_app_epoch: bool = False,
    ) -> SafetyDecision:
        proposal = self._snapshot_proposal(proposal)
        with self._lock:
            if self._paused:
                return self._decision(False, "system_paused", proposal, active_app_id)
            if not self._valid_active_app(proposal, active_app_id):
                return self._decision(
                    False, "app_mismatch", proposal, active_app_id
                )
            epoch_reason = self._validate_app_epoch(
                proposal, active_app_epoch, enforce_app_epoch
            )
            if epoch_reason is not None:
                return self._decision(False, epoch_reason, proposal, active_app_id)
            reason = self._validate_payload(proposal)
            if reason is not None:
                return self._decision(False, reason, proposal, active_app_id)
            return self._decision(True, "authorized", proposal, active_app_id)

    def execute(
        self,
        proposal: ActionProposal,
        active_app_id: str | None,
        executor: ActionExecutor,
        *,
        external_cancel_events: tuple[Event, ...] = (),
        active_app_epoch: int | None = None,
        enforce_app_epoch: bool = False,
    ) -> tuple[SafetyDecision, Any | None]:
        """Authorize, then run outside the lock with cooperative cancellation.

        The action is registered atomically with authorization. If OFF happens
        afterwards, its cancellation event is set immediately. Executors must
        check the event between steps and keep individual steps short.
        """
        if (
            not isinstance(external_cancel_events, tuple)
            or any(not isinstance(event, Event) for event in external_cancel_events)
        ):
            raise TypeError("external_cancel_events must be a tuple of Event objects")
        proposal = self._snapshot_proposal(proposal)
        cancel_event = Event()

        with self._lock:
            if self._paused:
                return self._decision(
                    False, "system_paused", proposal, active_app_id
                ), None
            if not self._valid_active_app(proposal, active_app_id):
                return self._decision(
                    False, "app_mismatch", proposal, active_app_id
                ), None
            epoch_reason = self._validate_app_epoch(
                proposal, active_app_epoch, enforce_app_epoch
            )
            if epoch_reason is not None:
                return self._decision(
                    False, epoch_reason, proposal, active_app_id
                ), None
            if self._active_executions:
                return self._decision(
                    False, "execution_in_progress", proposal, active_app_id
                ), None
            reason = self._validate_payload(proposal)
            if reason is not None:
                return self._decision(False, reason, proposal, active_app_id), None
            if not callable(executor):
                raise TypeError("executor must be callable")

            execution_id = str(uuid4())
            self._active_executions[execution_id] = cancel_event
            context = ActionExecutionContext(
                proposal, cancel_event, tuple(external_cancel_events)
            )

        try:
            context.raise_if_cancelled()
            result = executor(context)
            with self._lock:
                if context.cancelled or self._paused:
                    return self._decision(
                        False, "cancelled_during_execution", proposal, active_app_id
                    ), None
                return self._decision(
                    True, "executed", proposal, active_app_id
                ), result
        except ActionCancelled:
            return self._decision(
                False, "cancelled_during_execution", proposal, active_app_id
            ), None
        except ActionRejected as error:
            return self._decision(
                False,
                "application_action_rejected",
                proposal,
                active_app_id,
                code=error.code,
            ), None
        except Exception as error:
            # Expose only the exception class to the event journal, never its
            # message, which may contain user data or implementation details.
            logger.exception("Action executor failed (action_id=%s)", proposal.action_id)
            return self._decision(
                False,
                "execution_failed",
                proposal,
                active_app_id,
                error_type=type(error).__name__,
            ), None
        finally:
            with self._lock:
                self._active_executions.pop(execution_id, None)

    @staticmethod
    def _decision(
        allowed: bool,
        reason: str,
        proposal: ActionProposal,
        active_app_id: str | None,
        *,
        error_type: str | None = None,
        code: str | None = None,
    ) -> SafetyDecision:
        default_codes = {
            "system_paused": "paused",
            "inactive_or_unknown_app": "app_mismatch",
        }
        return SafetyDecision(
            allowed,
            reason,
            proposal.action_id,
            active_app_id,
            error_type,
            code if code is not None else default_codes.get(reason, reason if not allowed else None),
        )

    @staticmethod
    def _validate_app_epoch(
        proposal: ActionProposal,
        active_app_epoch: int | None,
        enforce_app_epoch: bool,
    ) -> str | None:
        if not isinstance(enforce_app_epoch, bool):
            raise TypeError("enforce_app_epoch must be a bool")
        if active_app_epoch is not None and (
            isinstance(active_app_epoch, bool)
            or not isinstance(active_app_epoch, int)
            or active_app_epoch < 0
        ):
            return "stale_epoch"
        epoch_control_enabled = enforce_app_epoch or active_app_epoch is not None
        if epoch_control_enabled and proposal.app_epoch is None:
            return "stale_epoch"
        if proposal.app_epoch is not None and (
            active_app_epoch is None or proposal.app_epoch != active_app_epoch
        ):
            return "stale_epoch"
        return None

    @staticmethod
    def _valid_active_app(
        proposal: ActionProposal,
        active_app_id: str | None,
    ) -> bool:
        return (
            isinstance(active_app_id, str)
            and bool(active_app_id.strip())
            and proposal.app_id == active_app_id
        )

    def _validate_payload(self, proposal: ActionProposal) -> str | None:
        payload = proposal.payload
        action_type = proposal.action_type

        if action_type in {"click", "move", "mouse_move", "mouse_down", "mouse_up", "mouse_click"}:
            if not self._valid_coordinate(payload.get("x"), self._width):
                return "coordinate_out_of_bounds_or_invalid"
            if not self._valid_coordinate(payload.get("y"), self._height):
                return "coordinate_out_of_bounds_or_invalid"
            if action_type in {"click", "mouse_click", "mouse_down", "mouse_up"}:
                button = payload.get("button", "left")
                if not isinstance(button, str) or button not in (
                    "left", "middle", "right"
                ):
                    return "invalid_mouse_button"

        elif action_type in {"key_down", "key_up"}:
            if set(payload) != {"key"}:
                return "invalid_keyboard_payload"
            return validate_key(payload["key"])

        elif action_type == "release_all_keys":
            if payload != {}:
                return "invalid_keyboard_payload"

        elif action_type in {"key_press", "key_release"}:
            key = payload.get("key")
            if not isinstance(key, str) or not key or len(key) > 32:
                return "invalid_key"

        elif action_type == "scroll":
            if "dx" not in payload or "dy" not in payload:
                return "invalid_scroll_delta"
            for axis in ("dx", "dy"):
                value = payload[axis]
                if not self._finite_number(value) or abs(value) > 1000:
                    return "invalid_scroll_delta"

        elif action_type == "text_input":
            text = payload.get("text")
            if not isinstance(text, str) or len(text) > 4096:
                return "invalid_text_input"

        elif action_type == "app_action":
            command = payload.get("command")
            if (
                not isinstance(command, str)
                or not command
                or len(command) > 64
                or command != command.strip()
            ):
                return "invalid_app_command"

        return None

    @staticmethod
    def _snapshot_proposal(proposal: ActionProposal) -> ActionProposal:
        if not isinstance(proposal, ActionProposal):
            raise TypeError("proposal must be an ActionProposal")
        try:
            payload = deepcopy(proposal.payload)
        except Exception as error:
            raise TypeError("proposal payload must remain copyable") from error
        return ActionProposal(
            app_id=proposal.app_id,
            action_type=proposal.action_type,
            payload=payload,
            action_id=proposal.action_id,
            skill_id=proposal.skill_id,
            app_epoch=proposal.app_epoch,
        )

    @staticmethod
    def _finite_number(value: Any) -> bool:
        return (
            isinstance(value, (int, float))
            and not isinstance(value, bool)
            and math.isfinite(value)
        )

    @classmethod
    def _valid_coordinate(cls, value: Any, limit: int) -> bool:
        # Coordinates represent discrete pixels in the MVP virtual viewport.
        return (
            isinstance(value, int)
            and not isinstance(value, bool)
            and 0 <= value < limit
        )
