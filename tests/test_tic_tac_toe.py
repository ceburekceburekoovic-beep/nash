import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from PySide6.QtWidgets import QApplication
except ImportError:
    QApplication = None

if QApplication is not None:
    from gui.apps.tic_tac_toe import TicTacToeGame, TicTacToeWidget


@unittest.skipIf(QApplication is None, "PySide6 is not installed")
class TicTacToeModelTests(unittest.TestCase):
    def setUp(self):
        self.game = TicTacToeGame()

    def test_valid_moves_alternate_and_update_board(self):
        self.assertTrue(self.game.play(0, "X"))
        self.assertTrue(self.game.play(4, "O"))
        snapshot = self.game.snapshot
        self.assertEqual(snapshot.board[0], "X")
        self.assertEqual(snapshot.board[4], "O")
        self.assertEqual(snapshot.current_player, "X")
        self.assertEqual(snapshot.moves, 2)

    def test_rejects_wrong_turn_occupied_cell_and_invalid_index(self):
        self.assertFalse(self.game.play(0, "O"))
        self.assertFalse(self.game.play(-1, "X"))
        self.assertFalse(self.game.play(9, "X"))
        self.assertFalse(self.game.play(True, "X"))
        self.assertFalse(self.game.play(0, []))
        self.assertTrue(self.game.play(0, "X"))
        self.assertFalse(self.game.play(0, "O"))
        self.assertFalse(self.game.play(1, "X"))

    def test_detects_winner_and_rejects_moves_after_finish(self):
        for index, player in ((0, "X"), (3, "O"), (1, "X"), (4, "O"), (2, "X")):
            self.assertTrue(self.game.play(index, player))
        snapshot = self.game.snapshot
        self.assertEqual(snapshot.winner, "X")
        self.assertTrue(snapshot.finished)
        self.assertFalse(self.game.play(8, "O"))

    def test_detects_draw(self):
        moves = (
            (0, "X"), (1, "O"), (2, "X"),
            (4, "O"), (3, "X"), (5, "O"),
            (7, "X"), (6, "O"), (8, "X"),
        )
        for index, player in moves:
            self.assertTrue(self.game.play(index, player))
        self.assertTrue(self.game.snapshot.draw)
        self.assertIsNone(self.game.snapshot.winner)

    def test_reset_restores_initial_state(self):
        self.game.play(0, "X")
        self.game.reset()
        snapshot = self.game.snapshot
        self.assertEqual(snapshot.board, (None,) * 9)
        self.assertEqual(snapshot.current_player, "X")
        self.assertIsNone(snapshot.winner)
        self.assertFalse(snapshot.draw)
        self.assertEqual(snapshot.moves, 0)


@unittest.skipIf(QApplication is None, "PySide6 is not installed")
class TicTacToeWidgetTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_two_widgets_share_one_game_state(self):
        game = TicTacToeGame()
        first = TicTacToeWidget(game)
        second = TicTacToeWidget(game)

        first.cells[0].click()

        self.assertEqual(game.snapshot.board[0], "X")
        self.assertEqual(second.cells[0].text(), "X")
        self.assertEqual(first.status_label.text(), "Ход: O")
        self.assertEqual(second.status_label.text(), "Ход: O")

        second.reset_button.click()
        self.assertEqual(game.snapshot.board, (None,) * 9)
        self.assertEqual(first.cells[0].text(), "·")
        first.deleteLater()
        second.deleteLater()


if __name__ == "__main__":
    unittest.main()
