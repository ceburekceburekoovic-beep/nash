from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, field
from datetime import datetime, timezone
import logging
from threading import RLock
from typing import Any, Callable
from uuid import uuid4

logger = logging.getLogger("nash.event_bus")


@dataclass(frozen=True, slots=True)
class Event:
    """An event published inside Nash."""

    type: str
    source: str
    payload: dict[str, Any] = field(default_factory=dict)
    event_id: str = field(default_factory=lambda: str(uuid4()))
    timestamp: str = field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat()
    )
    schema_version: str = "1.0"


EventHandler = Callable[[Event], None]
ErrorHandler = Callable[[Event, Exception], None]


class EventBus:
    """Synchronous, thread-safe event dispatcher for lightweight events."""

    def __init__(self) -> None:
        self._handlers: dict[str, list[EventHandler]] = {}
        self._wildcard_handlers: list[EventHandler] = []
        self._lock = RLock()
        self._error_handler: ErrorHandler | None = None

    def subscribe(self, event_type: str, handler: EventHandler) -> None:
        if not event_type or not callable(handler):
            raise ValueError("A valid event type and callable handler are required")

        with self._lock:
            target = (
                self._wildcard_handlers
                if event_type == "*"
                else self._handlers.setdefault(event_type, [])
            )
            if handler not in target:
                target.append(handler)

    def unsubscribe(self, event_type: str, handler: EventHandler) -> bool:
        with self._lock:
            target = (
                self._wildcard_handlers
                if event_type == "*"
                else self._handlers.get(event_type, [])
            )
            if handler not in target:
                return False

            target.remove(handler)
            if event_type != "*" and not target:
                self._handlers.pop(event_type, None)
            return True

    def publish(self, event: Event) -> Event:
        if not isinstance(event, Event):
            raise TypeError("publish() expects an Event instance")
        if not event.type or not event.source:
            raise ValueError("Event type and source are required")
        if not isinstance(event.payload, dict):
            raise TypeError("Event payload must be a dictionary")

        # Payloads are intentionally limited to lightweight, copyable data.
        # Large frames and binary assets should be stored separately and
        # referenced by ID/path in the payload.
        try:
            snapshot = deepcopy(event.payload)
        except Exception as error:
            raise TypeError(
                "Event payload must contain copyable data only; "
                "store heavy or stateful objects separately and pass a reference"
            ) from error

        with self._lock:
            handlers = tuple(self._handlers.get(event.type, ()))
            wildcard = tuple(self._wildcard_handlers)
            error_handler = self._error_handler

        # A handler subscribed both ways is called once for each subscription.
        for handler in (*handlers, *wildcard):
            delivery = Event(
                type=event.type,
                source=event.source,
                payload=deepcopy(snapshot),
                event_id=event.event_id,
                timestamp=event.timestamp,
                schema_version=event.schema_version,
            )
            try:
                handler(delivery)
            except Exception as error:
                if error_handler is not None:
                    try:
                        error_handler(delivery, error)
                    except Exception:
                        logger.exception("Nash event error handler failed")
                else:
                    logger.exception(
                        "Event handler failed: type=%s id=%s",
                        event.type,
                        event.event_id,
                    )
        return event

    def emit(
        self,
        event_type: str,
        source: str,
        payload: dict[str, Any] | None = None,
    ) -> Event:
        if not event_type or not source:
            raise ValueError("Event type and source are required")
        return self.publish(
            Event(
                type=event_type,
                source=source,
                payload=deepcopy(payload) if payload is not None else {},
            )
        )

    def set_error_handler(self, handler: ErrorHandler | None) -> None:
        with self._lock:
            self._error_handler = handler

    def subscriber_count(self, event_type: str) -> int:
        with self._lock:
            if event_type == "*":
                return len(self._wildcard_handlers)
            return len(self._handlers.get(event_type, ()))

    def clear(self) -> None:
        with self._lock:
            self._handlers.clear()
            self._wildcard_handlers.clear()


event_bus = EventBus()
