from __future__ import annotations

import logging
import math
from threading import Event as ThreadEvent
from threading import Lock, Thread, current_thread
import time
from typing import Any

from .event_bus import EventBus, event_bus as default_event_bus

logger = logging.getLogger("nash.tick")


class CognitiveTick:
    """Runs the cognitive clock on a dedicated, restartable background thread.

    Event handlers execute synchronously on this worker thread. GUI handlers
    must marshal widget updates onto the GUI thread (for example, with a
    queued Qt signal) rather than touching widgets directly.
    """

    def __init__(
        self,
        bus: EventBus | None = None,
        interval_seconds: float = 1.0,
        source: str = "cognitive_tick",
    ) -> None:
        if isinstance(interval_seconds, bool):
            raise ValueError("interval_seconds must be a finite positive number")
        interval_seconds = float(interval_seconds)
        if not math.isfinite(interval_seconds) or interval_seconds <= 0:
            raise ValueError("interval_seconds must be a finite positive number")
        if not source:
            raise ValueError("source is required")

        self._bus = bus if bus is not None else default_event_bus
        self._interval = interval_seconds
        self._source = source
        self._stop_event = ThreadEvent()
        self._lock = Lock()
        self._thread: Thread | None = None
        self._tick_index = 0

    @property
    def is_running(self) -> bool:
        with self._lock:
            return self._thread is not None and self._thread.is_alive()

    @property
    def tick_index(self) -> int:
        with self._lock:
            return self._tick_index

    def start(self) -> bool:
        """Start the clock; return False if it is already running."""
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return False

            self._stop_event.clear()
            worker = Thread(
                target=self._run,
                name="NashCognitiveTick",
                daemon=True,
            )
            self._thread = worker
            worker.start()
            return True

    def stop(self, timeout: float | None = None) -> bool:
        """Request shutdown and optionally wait; return whether it stopped."""
        if timeout is not None and timeout < 0:
            raise ValueError("timeout must not be negative")

        # Serialize the stop request with start(). Setting the event before
        # acquiring this lock would allow a concurrent start() to clear it,
        # losing the stop request and leaving the worker running.
        with self._lock:
            self._stop_event.set()
            worker = self._thread

        if worker is None:
            return True
        if worker is current_thread():
            return False

        worker.join(timeout)
        stopped = not worker.is_alive()
        if stopped:
            with self._lock:
                if self._thread is worker:
                    self._thread = None
        return stopped

    def _run(self) -> None:
        started_at = time.monotonic()
        next_deadline = started_at + self._interval
        previous_emitted_at = started_at
        pending_missed_intervals = 0

        try:
            while not self._stop_event.is_set():
                remaining = next_deadline - time.monotonic()
                if remaining > 0 and self._stop_event.wait(remaining):
                    break
                if self._stop_event.is_set():
                    break

                emitted_at = time.monotonic()
                drift = max(0.0, emitted_at - next_deadline)
                dt_seconds = emitted_at - previous_emitted_at
                with self._lock:
                    self._tick_index += 1
                    tick_index = self._tick_index

                payload: dict[str, Any] = {
                    "tick_index": tick_index,
                    "dt_seconds": dt_seconds,
                    "drift_seconds": drift,
                    "missed_intervals": pending_missed_intervals,
                    "scheduled_at": next_deadline,
                    "emitted_at": emitted_at,
                }
                try:
                    self._bus.emit("cognitive.tick", self._source, payload)
                except Exception:
                    # A faulty bus must not silently kill the clock.
                    logger.exception("Failed to publish cognitive.tick")

                previous_emitted_at = emitted_at
                following_deadline = next_deadline + self._interval

                # EventBus dispatch is synchronous. Account for time spent in
                # subscribers too, so a slow handler cannot trigger a burst
                # of immediate catch-up ticks on the next loop iteration.
                completed_at = time.monotonic()
                pending_missed_intervals = 0
                if following_deadline <= completed_at:
                    pending_missed_intervals = (
                        int((completed_at - following_deadline) // self._interval)
                        + 1
                    )
                    following_deadline += (
                        pending_missed_intervals * self._interval
                    )
                next_deadline = following_deadline
        except Exception:
            logger.exception("Unexpected CognitiveTick worker failure")
        finally:
            with self._lock:
                if self._thread is current_thread():
                    self._thread = None
