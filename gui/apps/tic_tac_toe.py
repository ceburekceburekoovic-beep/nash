from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QGridLayout, QLabel, QPushButton, QVBoxLayout, QWidget


WINNING_LINES = (
    (0, 1, 2), (3, 4, 5), (6, 7, 8),
    (0, 3, 6), (1, 4, 7), (2, 5, 8),
    (0, 4, 8), (2, 4, 6),
)


@dataclass(frozen=True, slots=True)
class TicTacToeSnapshot:
    board: tuple[str | None, ...]
    current_player: str
    winner: str | None
    draw: bool
    moves: int

    @property
    def finished(self) -> bool:
        return self.winner is not None or self.draw


class TicTacToeGame(QObject):
    """Single source of truth for a shared tic-tac-toe match."""

    changed = Signal(object)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._board: list[str | None] = [None] * 9
        self._current_player = "X"
        self._winner: str | None = None
        self._draw = False
        self._moves = 0

    @property
    def snapshot(self) -> TicTacToeSnapshot:
        return TicTacToeSnapshot(
            board=tuple(self._board),
            current_player=self._current_player,
            winner=self._winner,
            draw=self._draw,
            moves=self._moves,
        )

    def play(self, index: int, player: str) -> bool:
        """Apply a move only when index, player, and game state are valid."""
        if isinstance(index, bool) or not isinstance(index, int) or not 0 <= index < 9:
            return False
        if not isinstance(player, str) or player not in ("X", "O") or player != self._current_player:
            return False
        if self._board[index] is not None or self._winner is not None or self._draw:
            return False

        self._board[index] = player
        self._moves += 1
        self._winner = None
        for first, second, third in WINNING_LINES:
            mark = self._board[first]
            if mark is not None and mark == self._board[second] == self._board[third]:
                self._winner = mark
                break
        self._draw = self._winner is None and self._moves == 9
        if not self._winner and not self._draw:
            self._current_player = "O" if player == "X" else "X"
        self.changed.emit(self.snapshot)
        return True

    def reset(self) -> None:
        self._board = [None] * 9
        self._current_player = "X"
        self._winner = None
        self._draw = False
        self._moves = 0
        self.changed.emit(self.snapshot)


class TicTacToeWidget(QWidget):
    """Independent view of the session-wide tic-tac-toe match."""

    def __init__(self, game: TicTacToeGame, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.game = game
        self.cells: list[QPushButton] = []

        layout = QVBoxLayout(self)
        self.status_label = QLabel()
        self.status_label.setObjectName("gameStatus")
        layout.addWidget(self.status_label)

        grid = QGridLayout()
        grid.setSpacing(8)
        for index in range(9):
            button = QPushButton("·")
            button.setObjectName("ticTacToeCell")
            button.setMinimumSize(76, 76)
            button.setStyleSheet(
                "QPushButton { font-size: 30px; font-weight: 700; "
                "background: #202630; border: 1px solid #465365; border-radius: 9px; }"
                "QPushButton:hover:enabled { background: #34303a; }"
            )
            button.clicked.connect(
                lambda _checked=False, cell=index: self._play_cell(cell)
            )
            self.cells.append(button)
            grid.addWidget(button, index // 3, index % 3)
        layout.addLayout(grid)

        self.reset_button = QPushButton("Новая партия")
        self.reset_button.clicked.connect(self.game.reset)
        layout.addWidget(self.reset_button)
        layout.addStretch(1)

        self.game.changed.connect(self._render)
        self._render(self.game.snapshot)

    def _play_cell(self, index: int) -> None:
        snapshot = self.game.snapshot
        self.game.play(index, snapshot.current_player)

    def _render(self, snapshot: TicTacToeSnapshot) -> None:
        for index, cell in enumerate(snapshot.board):
            button = self.cells[index]
            button.setText(cell or "·")
            button.setEnabled(cell is None and not snapshot.finished)
        if snapshot.winner:
            status = f"Победили: {snapshot.winner}"
        elif snapshot.draw:
            status = "Ничья"
        else:
            status = f"Ход: {snapshot.current_player}"
        self.status_label.setText(status)
