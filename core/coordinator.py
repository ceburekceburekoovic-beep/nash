from __future__ import annotations

import logging
from threading import RLock
from typing import Callable

from .action_runtime import ActionRuntime, SkillSession
from .event_bus import Event, EventBus
from .safety import ActionExecutor, ActionProposal, SafetyGate
from .tick import CognitiveTick


logger = logging.getLogger("nash.coordinator")

UiDispatch = Callable[[Callable[[], None]], None]
ActiveAppProvider = Callable[[], str | None]


class NashCoordinator:
    """Connects the cognitive clock to the action runtime and UI thread.

    The CognitiveTick worker never executes actions or touches widgets. It
    schedules at most one pending callback through dispatch_to_ui. The supplied
    dispatcher must enqueue that callback onto the GUI thread (for PySide6,
    use a queued Signal(object)). The callback then processes at most one
    action, using the active-app provider and executor on the GUI thread.

    Executors used here must be short and non-blocking. They should perform
    only one small virtual-UI operation, check ActionExecutionContext
    cancellation where appropriate, and never sleep or wait for long-running
    work. Longer work belongs in a separate worker and must report completion
    back through a queued UI signal.
    """

    def __init__(
        self,
        viewport_size: tuple[int, int],
        *,
        dispatch_to_ui: UiDispatch,
        active_app_provider: ActiveAppProvider,
        executor: ActionExecutor,
        interval_seconds: float = 1.0,
        max_queue_size: int = 256,
        event_bus: EventBus | None = None,
    ) -> None:
        if not callable(dispatch_to_ui):
            raise TypeError("dispatch_to_ui must be callable")
        if not callable(active_app_provider):
            raise TypeError("active_app_provider must be callable")
        if not callable(executor):
            raise TypeError("executor must be callable")
        if event_bus is not None and not isinstance(event_bus, EventBus):
            raise TypeError("event_bus must be an EventBus")

        self._bus = event_bus if event_bus is not None else EventBus()
        self._gate = SafetyGate(viewport_size)
        self._runtime = ActionRuntime(self._gate, max_queue_size=max_queue_size)
        self._clock = CognitiveTick(
            self._bus,
            interval_seconds=interval_seconds,
            source="nash_coordinator",
        )
        self._dispatch_to_ui = dispatch_to_ui
        self._active_app_provider = active_app_provider
        self._executor = executor

        self._lock = RLock()
        self._running = False
        self._closed = False
        self._generation = 0
        self._pending_tick = False
        self._pending_generation: int | None = None
        self._processing = False
        self._bus.subscribe("cognitive.tick", self._on_cognitive_tick)

    @property
    def event_bus(self) -> EventBus:
        """The event bus used by the coordinator and cognitive clock."""
        return self._bus

    @property
    def is_running(self) -> bool:
        with self._lock:
            return self._running and self._clock.is_running

    @property
    def is_paused(self) -> bool:
        return self._runtime.is_paused

    @property
    def queued_count(self) -> int:
        return self._runtime.queued_count

    @property
    def active_skill_id(self) -> str | None:
        return self._runtime.active_skill_id

    @property
    def active_execution_count(self) -> int:
        return self._gate.active_execution_count

    def start(self) -> bool:
        """Start the 1 Hz cognitive clock. Actions remain OFF until resume()."""
        with self._lock:
            if self._closed:
                raise RuntimeError("Coordinator is closed")
            if self._running:
                return False
            self._generation += 1
            self._pending_tick = False
            self._pending_generation = None
            self._running = True

            if not self._clock.start():
                self._running = False
                return False
            return True

    def stop(self, timeout: float | None = 1.0) -> bool:
        """Stop scheduling, activate OFF, and wait up to timeout for the clock."""
        with self._lock:
            self._running = False
            self._generation += 1
            self._pending_tick = False
            self._pending_generation = None

        self._runtime.pause()
        return self._clock.stop(timeout=timeout)

    def pause(self) -> bool:
        """Activate OFF and discard pending actions without stopping cognition."""
        return self._runtime.pause()

    def resume(self) -> bool:
        """Deactivate OFF only after all previous executions have unwound."""
        return self._runtime.resume()

    def submit_action(self, proposal: ActionProposal) -> bool:
        return self._runtime.submit(proposal)

    def begin_skill(self, skill_id: str) -> SkillSession:
        return self._runtime.begin_skill(skill_id)

    def cancel_skill(self, skill_id: str | None = None) -> bool:
        return self._runtime.cancel_skill(skill_id)

    def complete_skill(self, skill_id: str) -> bool:
        return self._runtime.complete_skill(skill_id)

    def _on_cognitive_tick(self, event: Event) -> None:
        """Called on the clock worker; only enqueue a callback to the UI."""
        with self._lock:
            if not self._running or self._pending_tick:
                return
            generation = self._generation
            self._pending_tick = True
            self._pending_generation = generation

        try:
            self._dispatch_to_ui(
                lambda: self._process_dispatched_tick(generation, event)
            )
        except Exception:
            with self._lock:
                if self._pending_generation == generation:
                    self._pending_tick = False
                    self._pending_generation = None
            logger.exception("Could not dispatch cognitive tick to UI thread")

    def _process_dispatched_tick(self, generation: int, event: Event) -> None:
        """Run from the GUI thread; process no more than one queued action."""
        with self._lock:
            if (
                not self._running
                or generation != self._generation
                or self._pending_generation != generation
            ):
                if self._pending_generation == generation:
                    self._pending_tick = False
                    self._pending_generation = None
                return

            self._pending_tick = False
            self._pending_generation = None
            if self._processing:
                return
            self._processing = True

        try:
            active_app_id = self._active_app_provider()
            outcome = self._runtime.execute_next(active_app_id, self._executor)
            if outcome is None:
                return

            decision, _result = outcome
            proposal_id = decision.action_id
            payload = {
                "action_id": proposal_id,
                "active_app_id": decision.active_app_id,
                "allowed": decision.allowed,
                "reason": decision.reason,
                "tick_index": event.payload.get("tick_index"),
            }
            if decision.allowed:
                self._bus.emit("action.executed", "nash_coordinator", payload)
            else:
                self._bus.emit("action.rejected", "nash_coordinator", payload)
        except Exception:
            logger.exception("Coordinator failed while processing a cognitive tick")
            self._bus.emit(
                "coordinator.error",
                "nash_coordinator",
                {"tick_index": event.payload.get("tick_index")},
            )
        finally:
            with self._lock:
                self._processing = False

    def close(self, timeout: float | None = 1.0) -> bool:
        """Stop permanently and detach the cognitive-tick subscription."""
        with self._lock:
            if self._closed:
                return not self._clock.is_running
            self._closed = True
        stopped = self.stop(timeout=timeout)
        self._bus.unsubscribe("cognitive.tick", self._on_cognitive_tick)
        return stopped
