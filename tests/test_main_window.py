import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from PySide6.QtWidgets import QApplication, QWidget
except ImportError:
    QApplication = None

if QApplication is not None:
    from PySide6.QtCore import Qt
    from gui.main_window import NashMainWindow
    from gui.apps.context import ApplicationContext
    from gui.apps.notes import NotesDocument
    from gui.apps.tic_tac_toe import TicTacToeGame
    from gui.apps.registry import ApplicationRegistry, create_default_registry
else:
    Qt = None
    NashMainWindow = None
    ApplicationRegistry = None


class _FakeSignal:
    def __init__(self):
        self._callbacks = []

    def connect(self, callback):
        self._callbacks.append(callback)

    def emit(self, *args):
        for callback in tuple(self._callbacks):
            callback(*args)


@unittest.skipIf(QApplication is None, "PySide6 is not installed")
class MainWindowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        existing = QApplication.instance()
        if existing is not None and not isinstance(existing, QApplication):
            raise unittest.SkipTest("A QCoreApplication already exists")
        cls.app = existing or QApplication([])

    class FakeCoordinator:
        def __init__(self):
            self.is_paused = True
            self.queued_count = 0
            self.dropped_tick_count = 0

    class FakeSession:
        def __init__(self):
            self.status_changed = _FakeSignal()
            self.event_received = _FakeSignal()
            self.tick_received = _FakeSignal()
            self.coordinator = MainWindowTests.FakeCoordinator()
            self.active_app_id = None
            self.shutdown_called = False
            self.input_root = None
            self.notes_document = NotesDocument()
            self.tic_tac_toe_game = TicTacToeGame()
            self.application_context = ApplicationContext(
                self.notes_document, self.tic_tac_toe_game
            )
            self.application_registry = create_default_registry()

        def set_active_app(self, app_id):
            if app_id == self.active_app_id:
                return
            self.active_app_id = app_id
            self.status_changed.emit()

        def set_input_root(self, root):
            self.input_root = root

        def set_enabled(self, enabled):
            paused = not enabled
            if paused == self.coordinator.is_paused:
                return False
            self.coordinator.is_paused = paused
            self.status_changed.emit()
            return True

        def shutdown(self):
            self.shutdown_called = True

    def _find_app(self, window, app_id):
        for index in range(window.app_list.count()):
            item = window.app_list.item(index)
            if item.data(Qt.ItemDataRole.UserRole) == app_id:
                return item
        self.fail(f"Application {app_id!r} was not found")

    def test_user_window_has_observation_tabs_and_nash_window_has_chat(self):
        session = self.FakeSession()
        user_window = NashMainWindow(session, "user")
        nash_window = NashMainWindow(session, "nash")
        self.assertEqual(user_window.right_tabs.count(), 3)
        self.assertEqual(nash_window.right_tabs.count(), 1)
        self.assertEqual(user_window.windowTitle(), "Nash — Пользователь")
        self.assertEqual(nash_window.windowTitle(), "Nash — Nash")
        user_window.deleteLater()
        nash_window.deleteLater()

    def test_selecting_application_updates_both_windows(self):
        session = self.FakeSession()
        user_window = NashMainWindow(session, "user")
        nash_window = NashMainWindow(session, "nash")

        user_window.app_list.setCurrentItem(self._find_app(user_window, "chess"))

        self.assertEqual(session.active_app_id, "chess")
        for window in (user_window, nash_window):
            self.assertEqual(window.active_app_label.text(), "Шахматы")
            self.assertIn("Шахматы", window._workspace_widget.text())
            self.assertEqual(
                window.app_list.currentItem().data(Qt.ItemDataRole.UserRole),
                "chess",
            )
        self.assertIsNone(session.input_root)

        user_window.deleteLater()
        nash_window.deleteLater()

    def test_clearing_application_updates_both_windows(self):
        session = self.FakeSession()
        user_window = NashMainWindow(session, "user")
        nash_window = NashMainWindow(session, "nash")
        user_window.app_list.setCurrentItem(self._find_app(user_window, "chess"))

        user_window._clear_active_app()

        self.assertIsNone(session.active_app_id)
        self.assertIsNone(session.input_root)
        for window in (user_window, nash_window):
            self.assertEqual(window.active_app_label.text(), "Рабочая область")
            self.assertIsNone(window.app_list.currentItem())

        user_window.deleteLater()
        nash_window.deleteLater()


    def test_closing_nash_window_unbinds_input_without_closing_session(self):
        session = self.FakeSession()
        user_window = NashMainWindow(session, "user")
        nash_window = NashMainWindow(session, "nash")
        user_window.app_list.setCurrentItem(self._find_app(user_window, "notes"))
        self.assertIs(session.input_root, nash_window._workspace_widget)

        nash_window.close()

        self.assertIsNone(session.input_root)
        self.assertFalse(session.shutdown_called)

        user_window.app_list.setCurrentItem(
            self._find_app(user_window, "tic_tac_toe")
        )
        self.assertIsNone(session.input_root)

        user_window.deleteLater()
        nash_window.deleteLater()

    def test_closing_one_window_keeps_shared_session_for_other(self):
        session = self.FakeSession()
        user_window = NashMainWindow(session, "user")
        nash_window = NashMainWindow(session, "nash")

        user_window.close()

        self.assertFalse(session.shutdown_called)
        nash_window.app_list.setCurrentItem(self._find_app(nash_window, "chess"))
        self.assertEqual(session.active_app_id, "chess")
        self.assertEqual(nash_window.active_app_label.text(), "Шахматы")

        nash_window.deleteLater()

    def test_notes_app_is_mounted_and_shared_between_both_windows(self):
        session = self.FakeSession()
        user_window = NashMainWindow(session, "user")
        nash_window = NashMainWindow(session, "nash")

        user_window.app_list.setCurrentItem(self._find_app(user_window, "notes"))

        self.assertEqual(user_window.active_app_label.text(), "Заметки")
        self.assertEqual(nash_window.active_app_label.text(), "Заметки")
        user_window._workspace_widget.editor.setPlainText("Проверка общей заметки")

        self.assertEqual(session.notes_document.text, "Проверка общей заметки")
        self.assertEqual(
            nash_window._workspace_widget.editor.toPlainText(),
            "Проверка общей заметки",
        )
        self.assertIs(session.input_root, nash_window._workspace_widget)
        self.assertIsNot(session.input_root, user_window._workspace_widget)

        user_window.deleteLater()
        nash_window.deleteLater()

    def test_tic_tac_toe_is_shared_between_both_windows(self):
        session = self.FakeSession()
        user_window = NashMainWindow(session, "user")
        nash_window = NashMainWindow(session, "nash")

        user_window.app_list.setCurrentItem(
            self._find_app(user_window, "tic_tac_toe")
        )

        self.assertEqual(user_window.active_app_label.text(), "Крестики-нолики")
        self.assertEqual(nash_window.active_app_label.text(), "Крестики-нолики")
        user_window._workspace_widget.cells[0].click()

        self.assertEqual(session.tic_tac_toe_game.snapshot.board[0], "X")
        self.assertEqual(nash_window._workspace_widget.cells[0].text(), "X")
        self.assertEqual(nash_window._workspace_widget.status_label.text(), "Ход: O")

        nash_window._workspace_widget.cells[4].click()
        self.assertEqual(session.tic_tac_toe_game.snapshot.board[4], "O")
        self.assertEqual(user_window._workspace_widget.cells[4].text(), "O")

        user_window.deleteLater()
        nash_window.deleteLater()

    def test_registry_rejects_whitespace_only_identifiers_and_titles(self):
        registry = ApplicationRegistry()
        factory = lambda _context, parent: QWidget(parent)

        with self.assertRaises(ValueError):
            registry.register("   ", "Valid title", factory)
        with self.assertRaises(ValueError):
            registry.register("valid_id", "   ", factory)
        with self.assertRaises(ValueError):
            registry.register(" notes ", "Заметки", factory)

    def test_workspace_widgets_have_workspace_panel_as_parent(self):
        session = self.FakeSession()
        window = NashMainWindow(session, "user")

        self.assertIs(window._workspace_widget.parentWidget(), window.workspace_panel)

        window.app_list.setCurrentItem(self._find_app(window, "notes"))
        self.assertIs(window._workspace_widget.parentWidget(), window.workspace_panel)

        window.deleteLater()

    def test_unimplemented_app_keeps_placeholder_without_failing(self):
        session = self.FakeSession()
        window = NashMainWindow(session, "user")

        window.app_list.setCurrentItem(self._find_app(window, "chess"))

        self.assertEqual(window.active_app_label.text(), "Шахматы")
        self.assertIn("пока не подключён", window._workspace_widget.text())

        window.deleteLater()

    def test_window_close_does_not_directly_shutdown_session(self):
        session = self.FakeSession()
        window = NashMainWindow(session, "user")

        window.close()

        self.assertFalse(session.shutdown_called)
        window.deleteLater()


if __name__ == "__main__":
    unittest.main()
