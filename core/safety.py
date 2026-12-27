from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, field
import math
from threading import RLock
from typing import Any, Callable
from uuid import uuid4


_ALLOWED_ACTIONS = frozenset({
    "click",
    "move",
    "key_press",
    "key_release",
    "scroll",
    "text_input",
})


@dataclass(frozen=True, slots=True)
class ActionProposal:
    """A proposed action that is confined to one Nash application."""

    app_id: str
    action_type: str
    payload: dict[str, Any] = field(default_factory=dict)
    action_id: str = field(default_factory=lambda: str(uuid4()))
    skill_id: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.app_id, str) or not self.app_id.strip():
            raise ValueError("app_id is required")
        if not isinstance(self.action_type, str) or self.action_type not in _ALLOWED_ACTIONS:
            raise ValueError(f"Unsupported action_type: {self.action_type!r}")
        if not isinstance(self.payload, dict):
            raise TypeError("payload must be a dictionary")
        try:
            snapshot = deepcopy(self.payload)
        except Exception as error:
            raise TypeError("payload must contain copyable data only") from error
        object.__setattr__(self, "payload", snapshot)


@dataclass(frozen=True, slots=True)
class SafetyDecision:
    """Result of checking whether a proposed action may be executed."""

    allowed: bool
    reason: str
    action_id: str


ActionExecutor = Callable[[ActionProposal], Any]


class SafetyGate:
    """Fail-closed authorization for actions inside Nash's virtual UI.

    This gate does not send input to Windows or other external applications.
    The active app ID and viewport are supplied by Nash's own UI layer.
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

    @property
    def is_paused(self) -> bool:
        with self._lock:
            return self._paused

    def set_paused(self, paused: bool) -> bool:
        """Set the OFF state; return True only when the state changes."""
        if not isinstance(paused, bool):
            raise TypeError("paused must be a bool")
        with self._lock:
            changed = self._paused != paused
            self._paused = paused
            return changed

    def evaluate(
        self,
        proposal: ActionProposal,
        active_app_id: str | None,
    ) -> SafetyDecision:
        """Authorize one action proposal without executing it."""
        if not isinstance(proposal, ActionProposal):
            raise TypeError("proposal must be an ActionProposal")

        proposal = self._snapshot_proposal(proposal)
        with self._lock:
            if self._paused:
                return SafetyDecision(False, "system_paused", proposal.action_id)

            if not active_app_id or proposal.app_id != active_app_id:
                return SafetyDecision(False, "inactive_or_unknown_app", proposal.action_id)

            reason = self._validate_payload(proposal)
            if reason is not None:
                return SafetyDecision(False, reason, proposal.action_id)

            return SafetyDecision(True, "authorized", proposal.action_id)

    def execute(
        self,
        proposal: ActionProposal,
        active_app_id: str | None,
        executor: ActionExecutor,
    ) -> tuple[SafetyDecision, Any | None]:
        """Authorize and execute one short, atomic in-app action.

        The lock is held through the executor call. A concurrent pause request
        therefore cannot slip between authorization and this action. Executors
        must be short and must never perform blocking work.
        """
        if not callable(executor):
            raise TypeError("executor must be callable")
        if not isinstance(proposal, ActionProposal):
            raise TypeError("proposal must be an ActionProposal")

        proposal = self._snapshot_proposal(proposal)
        with self._lock:
            if self._paused:
                return (
                    SafetyDecision(False, "system_paused", proposal.action_id),
                    None,
                )
            if not active_app_id or proposal.app_id != active_app_id:
                return (
                    SafetyDecision(
                        False, "inactive_or_unknown_app", proposal.action_id
                    ),
                    None,
                )

            reason = self._validate_payload(proposal)
            if reason is not None:
                return SafetyDecision(False, reason, proposal.action_id), None

            result = executor(proposal)
            return SafetyDecision(True, "executed", proposal.action_id), result

    def _validate_payload(self, proposal: ActionProposal) -> str | None:
        payload = proposal.payload
        action_type = proposal.action_type

        if action_type in {"click", "move"}:
            if not self._valid_coordinate(payload.get("x"), self._width):
                return "coordinate_out_of_bounds_or_invalid"
            if not self._valid_coordinate(payload.get("y"), self._height):
                return "coordinate_out_of_bounds_or_invalid"
            if action_type == "click" and payload.get("button", "left") not in (
                "left", "middle", "right"
            ):
                return "invalid_mouse_button"

        elif action_type in {"key_press", "key_release"}:
            key = payload.get("key")
            if not isinstance(key, str) or not key or len(key) > 32:
                return "invalid_key"

        elif action_type == "scroll":
            for axis in ("dx", "dy"):
                value = payload.get(axis, 0)
                if not self._finite_number(value) or abs(value) > 1000:
                    return "invalid_scroll_delta"

        elif action_type == "text_input":
            text = payload.get("text")
            if not isinstance(text, str) or len(text) > 4096:
                return "invalid_text_input"

        return None

    @staticmethod
    def _snapshot_proposal(proposal: ActionProposal) -> ActionProposal:
        """Freeze the data observed by this authorization/execution attempt."""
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
        return cls._finite_number(value) and 0 <= value < limit
