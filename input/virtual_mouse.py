"""Qt-independent virtual mouse state and workspace projection.

The logical workspace covers the complete target widget rectangle. When the
widget aspect ratio differs from the workspace aspect ratio, the active
workspace image is centered using contain; coordinates landing in the
resulting letterbox/pillarbox bars are reported as outside.
"""

from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction
from typing import Final


DEFAULT_WORKSPACE: Final[tuple[int, int]] = (1280, 720)
MOUSE_BUTTONS: Final[tuple[str, ...]] = ("left", "middle", "right")


class VirtualMouseError(ValueError):
    """A rejected virtual mouse state transition with a stable reason code."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True, slots=True)
class ProjectionResult:
    """Projection into widget-local coordinates.

    local_x and local_y are populated for valid workspace coordinates,
    including points that land in letterbox bars. Consumers must check
    inside before dispatching an input event.
    """

    local_x: int | None
    local_y: int | None
    inside: bool


class VirtualMouseState:
    """Mutable virtual mouse state.

    This class deliberately has no lock and no Qt dependency. Its owner must
    serialize every mutation on the GUI thread.
    """

    def __init__(self) -> None:
        self._cursor_pos: tuple[int, int] | None = None
        self._pressed_buttons: set[str] = set()

    @property
    def cursor_pos(self) -> tuple[int, int] | None:
        return self._cursor_pos

    @property
    def pressed_buttons(self) -> frozenset[str]:
        return frozenset(self._pressed_buttons)

    def move_to(self, x: int, y: int) -> tuple[int, int]:
        point = self._validate_point(x, y)
        self._cursor_pos = point
        return point

    def button_down(self, x: int, y: int, button: str) -> tuple[int, int]:
        point = self._validate_point(x, y)
        self._validate_button(button)
        if button in self._pressed_buttons:
            raise VirtualMouseError(
                "button_already_pressed",
                f"Mouse button {button!r} is already pressed",
            )
        self._cursor_pos = point
        self._pressed_buttons.add(button)
        return point

    def button_up(self, x: int, y: int, button: str) -> tuple[int, int]:
        point = self._validate_point(x, y)
        self._validate_button(button)
        if button not in self._pressed_buttons:
            raise VirtualMouseError(
                "button_not_pressed",
                f"Mouse button {button!r} is not pressed",
            )
        self._cursor_pos = point
        self._pressed_buttons.remove(button)
        return point

    def release_all_buttons(self) -> tuple[str, ...]:
        """Clear held buttons and return them in deterministic release order.

        The operation is idempotent. It does not depend on the normal ON
        authorization path and does not change the last cursor position.
        """
        released = tuple(
            button for button in MOUSE_BUTTONS if button in self._pressed_buttons
        )
        self._pressed_buttons.clear()
        return released

    @staticmethod
    def _validate_point(x: int, y: int) -> tuple[int, int]:
        for name, value, limit in (
            ("x", x, DEFAULT_WORKSPACE[0]),
            ("y", y, DEFAULT_WORKSPACE[1]),
        ):
            if isinstance(value, bool) or not isinstance(value, int):
                raise VirtualMouseError(
                    "invalid_coordinate",
                    f"{name} must be an integer pixel coordinate",
                )
            if not 0 <= value < limit:
                raise VirtualMouseError(
                    "out_of_bounds",
                    f"{name} must be in the range [0, {limit})",
                )
        return x, y

    @staticmethod
    def _validate_button(button: str) -> None:
        if not isinstance(button, str) or button not in MOUSE_BUTTONS:
            raise VirtualMouseError(
                "invalid_mouse_button",
                "button must be 'left', 'middle', or 'right'",
            )


def project_workspace_to_widget(
    x: int,
    y: int,
    widget_rect: tuple[int, int, int, int],
    workspace: tuple[int, int] = DEFAULT_WORKSPACE,
) -> ProjectionResult:
    """Map a workspace point to widget-local coordinates using contain.

    widget_rect is (left, top, width, height) in the parent coordinate system.
    The returned coordinates are local to the widget, so its left/top offset
    is validated but not added to the result.

    The logical workspace is normalized across the complete widget rectangle.
    The active workspace image is centered inside that rectangle while
    preserving aspect ratio. A point in the resulting bars has inside=False
    and must not be sent to a Qt input target.
    """
    _validate_size_pair(workspace, "workspace")
    if (
        not isinstance(widget_rect, tuple)
        or len(widget_rect) != 4
        or any(
            isinstance(value, bool) or not isinstance(value, int)
            for value in widget_rect
        )
    ):
        raise ValueError("widget_rect must be (left, top, width, height) integers")

    _left, _top, widget_width, widget_height = widget_rect
    if widget_width <= 0 or widget_height <= 0:
        raise ValueError("widget_rect width and height must be positive")

    workspace_width, workspace_height = workspace
    if (
        isinstance(x, bool)
        or not isinstance(x, int)
        or isinstance(y, bool)
        or not isinstance(y, int)
        or not 0 <= x < workspace_width
        or not 0 <= y < workspace_height
    ):
        return ProjectionResult(None, None, False)

    # Map the logical point to the full widget rectangle using pixel centers.
    # Fractions avoid edge errors caused by floating-point rounding.
    point_x = Fraction((2 * x + 1) * widget_width, 2 * workspace_width)
    point_y = Fraction((2 * y + 1) * widget_height, 2 * workspace_height)
    local_x = point_x.numerator // point_x.denominator
    local_y = point_y.numerator // point_y.denominator

    scale = min(
        Fraction(widget_width, workspace_width),
        Fraction(widget_height, workspace_height),
    )
    content_width = workspace_width * scale
    content_height = workspace_height * scale
    content_left = (widget_width - content_width) / 2
    content_top = (widget_height - content_height) / 2

    inside = (
        content_left <= point_x < content_left + content_width
        and content_top <= point_y < content_top + content_height
    )
    return ProjectionResult(local_x, local_y, inside)


def _validate_size_pair(value: tuple[int, int], name: str) -> None:
    if (
        not isinstance(value, tuple)
        or len(value) != 2
        or any(
            isinstance(item, bool) or not isinstance(item, int) or item <= 0
            for item in value
        )
    ):
        raise ValueError(f"{name} must be a pair of positive integers")
