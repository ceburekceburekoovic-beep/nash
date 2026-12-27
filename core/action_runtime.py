from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from threading import Event, RLock
from typing import Any

from .safety import ActionExecutor, ActionProposal, SafetyDecision, SafetyGate


@dataclass(slots=True)
class SkillSession:
    """Cancellation state for one currently active skill."""

    skill_id: str
    cancel_event: Event = field(default_factory=Event)

    @property
    def cancelled(self) -> bool:
        return self.cancel_event.is_set()


class ActionRuntime:
    """Coordinates the SafetyGate, pending action queue, and active skill.

    The runtime is a small, event-loop-friendly coordinator. It does not own a
    worker thread: the application calls execute_next() when it is ready to
    process one action. All input remains inside Nash's virtual UI.
    """

    def __init__(self, safety_gate: SafetyGate, max_queue_size: int = 256) -> None:
        if not isinstance(safety_gate, SafetyGate):
            raise TypeError("safety_gate must be a SafetyGate")
        if (
            isinstance(max_queue_size, bool)
            or not isinstance(max_queue_size, int)
            or max_queue_size <= 0
        ):
            raise ValueError("max_queue_size must be a positive integer")

        self._safety_gate = safety_gate
        self._max_queue_size = max_queue_size
        self._queue: deque[ActionProposal] = deque()
        self._active_skill: SkillSession | None = None
        self._inflight_cancellations: dict[Event, str | None] = {}
        # A dequeued action reserves its slot until execution finishes. This
        # guarantees it can be restored if SafetyGate reports busy.
        self._reserved_queue_slots = 0
        self._lock = RLock()

    @property
    def is_paused(self) -> bool:
        return self._safety_gate.is_paused

    @property
    def queued_count(self) -> int:
        with self._lock:
            return len(self._queue)

    @property
    def active_skill_id(self) -> str | None:
        with self._lock:
            return (
                self._active_skill.skill_id
                if self._active_skill is not None
                else None
            )

    def pause(self) -> bool:
        """Activate OFF, cancel the current skill, and discard all queued work."""
        with self._lock:
            changed = self._safety_gate.set_paused(True)
            self._queue.clear()
            for cancel_event in self._inflight_cancellations:
                cancel_event.set()
            if self._active_skill is not None:
                self._active_skill.cancel_event.set()
                self._active_skill = None
            return changed

    def resume(self) -> bool:
        """Deactivate OFF. No discarded action or skill is restored."""
        with self._lock:
            # Do not resume while an executor from the previous ON epoch is
            # still unwinding. This prevents old work overlapping new work.
            if self._inflight_cancellations:
                return False
            if self._safety_gate.active_execution_count:
                return False
            return self._safety_gate.set_paused(False)

    def begin_skill(self, skill_id: str) -> SkillSession:
        if not isinstance(skill_id, str) or not skill_id.strip():
            raise ValueError("skill_id is required")
        with self._lock:
            if self._safety_gate.is_paused:
                raise RuntimeError("Cannot start a skill while Nash is paused")
            if self._active_skill is not None:
                raise RuntimeError("A skill is already active")
            if self._inflight_cancellations:
                raise RuntimeError("A previous action is still stopping")
            session = SkillSession(skill_id=skill_id)
            self._active_skill = session
            return session

    def cancel_skill(self, skill_id: str | None = None) -> bool:
        """Cancel the active skill and discard its queued actions."""
        with self._lock:
            session = self._active_skill
            if session is None:
                return False
            if skill_id is not None and skill_id != session.skill_id:
                return False

            session.cancel_event.set()
            self._active_skill = None
            self._queue = deque(
                proposal
                for proposal in self._queue
                if proposal.skill_id != session.skill_id
            )
            return True

    def complete_skill(self, skill_id: str) -> bool:
        """Mark a skill complete and discard any actions it left queued."""
        with self._lock:
            session = self._active_skill
            if session is None or session.skill_id != skill_id:
                return False
            # Completing a skill invalidates any action still running under
            # that session; completion must not leave a late action alive.
            session.cancel_event.set()
            self._active_skill = None
            self._queue = deque(
                proposal
                for proposal in self._queue
                if proposal.skill_id != skill_id
            )
            return True

    def submit(self, proposal: ActionProposal) -> bool:
        """Queue a proposal if the runtime and its skill context allow it."""
        if not isinstance(proposal, ActionProposal):
            raise TypeError("proposal must be an ActionProposal")

        # Snapshot mutable payload data at enqueue time, not later when an
        # executor finally dequeues the proposal.
        queued_proposal = ActionProposal(
            app_id=proposal.app_id,
            action_type=proposal.action_type,
            payload=proposal.payload,
            action_id=proposal.action_id,
            skill_id=proposal.skill_id,
            app_epoch=proposal.app_epoch,
        )

        with self._lock:
            if self._safety_gate.is_paused:
                return False
            if len(self._queue) + self._reserved_queue_slots >= self._max_queue_size:
                return False

            if queued_proposal.skill_id is not None:
                session = self._active_skill
                if (
                    session is None
                    or session.cancelled
                    or session.skill_id != queued_proposal.skill_id
                ):
                    return False

            self._queue.append(queued_proposal)
            return True

    def execute_next(
        self,
        active_app_id: str | None,
        executor: ActionExecutor,
        *,
        active_app_epoch: int | None = None,
        enforce_app_epoch: bool = False,
    ) -> tuple[SafetyDecision, Any | None] | None:
        """Execute at most one queued action; return None if none is runnable."""
        if not callable(executor):
            raise TypeError("executor must be callable")

        with self._lock:
            if (
                self._safety_gate.is_paused
                or self._inflight_cancellations
                or self._safety_gate.active_execution_count
            ):
                return None

            proposal: ActionProposal | None = None
            skill_session: SkillSession | None = None

            while self._queue:
                candidate = self._queue.popleft()
                if candidate.skill_id is None:
                    proposal = candidate
                    break

                current = self._active_skill
                if (
                    current is None
                    or current.cancelled
                    or current.skill_id != candidate.skill_id
                ):
                    continue

                proposal = candidate
                skill_session = current
                break

            if proposal is None:
                return None

            # Register this execution before releasing the runtime lock. OFF
            # can now cancel it even if it has not entered SafetyGate.execute.
            runtime_cancel_event = Event()
            self._inflight_cancellations[runtime_cancel_event] = proposal.skill_id
            self._reserved_queue_slots += 1

        cancellation_sources = [runtime_cancel_event]
        if skill_session is not None:
            cancellation_sources.append(skill_session.cancel_event)

        try:
            decision, result = self._safety_gate.execute(
                proposal,
                active_app_id,
                executor,
                external_cancel_events=tuple(cancellation_sources),
                active_app_epoch=active_app_epoch,
                enforce_app_epoch=enforce_app_epoch,
            )
            if decision.reason == "execution_in_progress":
                # A direct SafetyGate caller won the single-flight race after
                # dequeue. Preserve this action's FIFO position for a later tick.
                with self._lock:
                    skill_still_valid = (
                        proposal.skill_id is None
                        or (
                            self._active_skill is skill_session
                            and skill_session is not None
                            and not skill_session.cancelled
                        )
                    )
                    if (
                        not self._safety_gate.is_paused
                        and skill_still_valid
                        and self._reserved_queue_slots > 0
                    ):
                        self._queue.appendleft(proposal)
            return decision, result
        finally:
            with self._lock:
                self._inflight_cancellations.pop(runtime_cancel_event, None)
                self._reserved_queue_slots -= 1
