"""Qt-independent virtual keyboard state.

Keys are represented by stable, lowercase string identifiers. The model has
no Qt dependency and no internal lock; its owner must serialize mutations.
"""

from __future__ import annotations

from typing import Final


MODIFIERS: Final[tuple[str, ...]] = ("shift", "ctrl", "alt")
ORDINARY_KEYS: Final[tuple[str, ...]] = (
    *tuple("abcdefghijklmnopqrstuvwxyz"),
    *tuple("0123456789"),
    "space",
    "enter",
    "escape",
    "tab",
    "backspace",
    "delete",
    "up",
    "down",
    "left",
    "right",
    "home",
    "end",
    "page_up",
    "page_down",
)
SUPPORTED_KEYS: Final[frozenset[str]] = frozenset((*ORDINARY_KEYS, *MODIFIERS))


class VirtualKeyboardError(ValueError):
    """A rejected virtual keyboard operation with a stable reason code."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


class VirtualKeyboardState:
    """Mutable logical state for held keys and modifiers.

    Repeated key_down and orphan key_up operations are intentionally
    idempotent. pressed_keys contains ordinary keys only; modifiers are
    exposed separately through pressed_modifiers.

    The class deliberately has no lock or GUI-toolkit dependency. Its owner
    must serialize every mutation.
    """

    def __init__(self) -> None:
        self._pressed_keys: set[str] = set()
        self._pressed_modifiers: set[str] = set()

    @property
    def pressed_keys(self) -> frozenset[str]:
        """Return an immutable snapshot of currently held ordinary keys."""
        return frozenset(self._pressed_keys)

    @property
    def pressed_modifiers(self) -> frozenset[str]:
        """Return an immutable snapshot of currently held modifiers."""
        return frozenset(self._pressed_modifiers)

    def key_down(self, key: str) -> str:
        """Mark a supported key as held; repeated presses are idempotent."""
        self._validate_key(key)
        if key in MODIFIERS:
            self._pressed_modifiers.add(key)
        else:
            self._pressed_keys.add(key)
        return key

    def key_up(self, key: str) -> str:
        """Mark a supported key as released; orphan releases are idempotent."""
        self._validate_key(key)
        if key in MODIFIERS:
            self._pressed_modifiers.discard(key)
        else:
            self._pressed_keys.discard(key)
        return key

    def release_all_keys(self) -> tuple[str, ...]:
        """Clear all held keys in a deterministic release order.

        Ordinary keys are returned in ORDINARY_KEYS order, followed by
        modifiers in MODIFIERS order. The operation is idempotent.
        """
        released = tuple(
            key for key in ORDINARY_KEYS if key in self._pressed_keys
        ) + tuple(
            key for key in MODIFIERS if key in self._pressed_modifiers
        )
        self._pressed_keys.clear()
        self._pressed_modifiers.clear()
        return released

    @staticmethod
    def _validate_key(key: str) -> None:
        if not isinstance(key, str) or not key or not key.strip():
            raise VirtualKeyboardError(
                "invalid_key",
                "key must be a non-empty string containing non-whitespace characters",
            )
        if key not in SUPPORTED_KEYS:
            raise VirtualKeyboardError(
                "unsupported_key",
                f"Key {key!r} is not supported",
            )
