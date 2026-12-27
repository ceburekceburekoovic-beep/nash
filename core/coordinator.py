from __future__ import annotations

import json
import logging
from threading import RLock
from typing import Any, Callable

from .action_runtime import ActionRuntime, SkillSession
from .event_bus import Event, EventBus
from .safety import ActionExecutor, ActionProposal, SafetyGate
from .tick import CognitiveTick


logger = logging.getLogger("nash.coordinator")

UiDispatch = Callable[[Callable[[], None]], None]
ActiveAppProvider = Callable[[], str | None]
ActiveAppSnapshotProvider = Callable[[], tuple[str | None, int | None]]


class NashCoordinator:
    """Connect the cognitive clock to the action runtime and UI thread.

    The clock worker only enqueues callbacks. The dispatcher MUST queue them
    onto the GUI thread; for PySide6 use Signal(object) connected with
    Qt.ConnectionType.QueuedConnection. Executors run in that GUI callback
    and must be short, non-blocking, atomic virtual-UI operations.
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
        active_app_snapshot_provider: ActiveAppSnapshotProvider | None = None,
    ) -> None:
        if not callable(dispatch_to_ui):
            raise TypeError("dispatch_to_ui must be callable")
        if not callable(active_app_provider):
            raise TypeError("active_app_provider must be callable")
        if (
            active_app_snapshot_provider is not None
            and not callable(active_app_snapshot_provider)
        ):
            raise TypeError("active_app_snapshot_provider must be callable")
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
        self._active_app_snapshot_provider = active_app_snapshot_provider
        self._executor = executor

        self._lock = RLock()
        self._running = False
        self._closed = False
        self._generation = 0
        self._pending_tick = False
        self._pending_generation: int | None = None
        self._processing = False
        self._dropped_tick_count = 0
        self._reentrant_tick_count = 0
        self._bus.subscribe("cognitive.tick", self._on_cognitive_tick)

    @property
    def event_bus(self) -> EventBus:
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

    @property
    def dropped_tick_count(self) -> int:
        """Total clock ticks coalesced or skipped while a UI callback is busy."""
        with self._lock:
            return self._dropped_tick_count

    @property
    def reentrant_tick_count(self) -> int:
        """Ticks that arrived while a dispatched tick was being processed."""
        with self._lock:
            return self._reentrant_tick_count

    def start(self) -> bool:
        """Start the cognitive clock. Actions remain OFF until resume()."""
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
        return self._runtime.pause()

    def resume(self) -> bool:
        return self._runtime.resume()

    def submit_action(self, proposal: ActionProposal) -> bool:
        accepted = self._runtime.submit(proposal)
        if not accepted and isinstance(proposal, ActionProposal):
            code = "paused" if self._runtime.is_paused else "queue_rejected"
            self._bus.emit(
                "action.rejected",
                "nash_coordinator",
                {
                    "action_id": proposal.action_id,
                    "active_app_id": proposal.app_id,
                    "allowed": False,
                    "reason": code,
                    "code": code,
                    "error_type": None,
                    "tick_index": None,
                },
            )
        return accepted

    def begin_skill(self, skill_id: str) -> SkillSession:
        return self._runtime.begin_skill(skill_id)

    def cancel_skill(self, skill_id: str | None = None) -> bool:
        return self._runtime.cancel_skill(skill_id)

    def complete_skill(self, skill_id: str) -> bool:
        return self._runtime.complete_skill(skill_id)

    def _on_cognitive_tick(self, event: Event) -> None:
        """Called on the clock worker; only enqueue a callback to the UI."""
        with self._lock:
            if not self._running:
                return
            if self._pending_tick or self._processing:
                self._dropped_tick_count += 1
                if self._processing:
                    self._reentrant_tick_count += 1
                return
            generation = self._generation
            self._pending_tick = True
            self._pending_generation = generation

        try:
            self._dispatch_to_ui(
                lambda: self._process_dispatched_tick(generation, event)
            )
        except Exception as error:
            with self._lock:
                if self._pending_generation == generation:
                    self._pending_tick = False
                    self._pending_generation = None
            logger.exception("Could not dispatch cognitive tick to UI thread")
            self._bus.emit(
                "coordinator.error",
                "nash_coordinator",
                {
                    "stage": "dispatch",
                    "error_type": type(error).__name__,
                    "generation": generation,
                },
            )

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
                self._dropped_tick_count += 1
                self._reentrant_tick_count += 1
                return
            self._processing = True

        stage = "active_app_provider"
        try:
            if self._active_app_snapshot_provider is not None:
                snapshot = self._active_app_snapshot_provider()
                if not isinstance(snapshot, tuple) or len(snapshot) != 2:
                    raise TypeError(
                        "active_app_snapshot_provider must return (app_id, app_epoch)"
                    )
                active_app_id, active_app_epoch = snapshot
                enforce_app_epoch = True
            else:
                active_app_id = self._active_app_provider()
                active_app_epoch = None
                enforce_app_epoch = False
            stage = "action_runtime"
            outcome = self._runtime.execute_next(
                active_app_id,
                self._executor,
                active_app_epoch=active_app_epoch,
                enforce_app_epoch=enforce_app_epoch,
            )
            if outcome is None:
                return

            decision, result = outcome
            payload: dict[str, Any] = {
                "action_id": decision.action_id,
                "active_app_id": decision.active_app_id,
                "allowed": decision.allowed,
                "reason": decision.reason,
                "code": decision.code,
                "error_type": decision.error_type,
                "tick_index": event.payload.get("tick_index"),
                "dropped_tick_count": self.dropped_tick_count,
                "reentrant_tick_count": self.reentrant_tick_count,
            }
            if decision.allowed:
                safe_result = self._event_safe_result(result)
                if safe_result is not None:
                    payload["result"] = safe_result
                elif result is not None:
                    payload["result_type"] = type(result).__name__
                    payload["result_omitted"] = True
                self._bus.emit("action.executed", "nash_coordinator", payload)
            else:
                self._bus.emit("action.rejected", "nash_coordinator", payload)
        except Exception as error:
            logger.exception("Coordinator failed while processing a cognitive tick")
            self._bus.emit(
                "coordinator.error",
                "nash_coordinator",
                {
                    "tick_index": event.payload.get("tick_index"),
                    "stage": stage,
                    "error_type": type(error).__name__,
                    "dropped_tick_count": self.dropped_tick_count,
                    "reentrant_tick_count": self.reentrant_tick_count,
                },
            )
        finally:
            with self._lock:
                self._processing = False

    @staticmethod
    def _event_safe_result(result: Any) -> Any | None:
        """Return bounded JSON-compatible data; never put arbitrary objects on the bus."""
        if result is None:
            return None
        try:
            encoded = json.dumps(
                result,
                ensure_ascii=False,
                allow_nan=False,
                separators=(",", ":"),
            )
        except (TypeError, ValueError, OverflowError):
            return None
        if len(encoded.encode("utf-8")) > 16_384:
            return None
        return json.loads(encoded)

    def close(self, timeout: float | None = 1.0) -> bool:
        """Stop permanently and detach the cognitive-tick subscription."""
        with self._lock:
            if self._closed:
                return not self._clock.is_running
            self._closed = True
        stopped = self.stop(timeout=timeout)
        self._bus.unsubscribe("cognitive.tick", self._on_cognitive_tick)
        return stopped
