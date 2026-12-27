"""Shared, Qt-independent keyboard input contract.

This leaf module is the single source of truth for supported key identifiers.
It intentionally imports no application, GUI, or core modules.
"""

from __future__ import annotations

from typing import Final, Any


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


def validate_key(key: Any) -> str | None:
    """Return a stable rejection code, or None when key is supported."""
    if not isinstance(key, str) or not key or not key.strip():
        return "invalid_key"
    if key not in SUPPORTED_KEYS:
        return "unsupported_key"
    return None
