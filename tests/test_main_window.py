import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from PySide6.QtCore import QObject, Signal
    from PySide6.QtWidgets import QApplication
except ImportError:
    QObject = None
    Signal = None
    QApplication = None

if QApplication is not None:
    from gui.main_window import NashMainWindow
else:
    NashMainWindow = None


@unittest.skipIf(QApplication is None, "PySide6 is not installed")
class MainWindowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        existing = QApplication.instance()
        if existing is not None and not isinstance(existing, QApplication):
            raise unittest.SkipTest("A QCoreApplication already exists")
        cls.app = existing or QApplication([])

    class FakeCoordinator:
        is_paused = True
        queued_count = 0
        dropped_tick_count = 0

    class FakeSession(QObject):
        status_changed = Signal()
        event_received = Signal(object)
        tick_received = Signal(int)

        def __init__(self):
            super().__init__()
            self.coordinator = MainWindowTests.FakeCoordinator()
            self.active_app_id = None
            self.shutdown_called = False

        def set_active_app(self, app_id):
            self.active_app_id = app_id
            self.status_changed.emit()

        def set_enabled(self, enabled):
            self.coordinator.is_paused = not enabled
            self.status_changed.emit()
            return True

        def shutdown(self):
            self.shutdown_called = True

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

    def test_selecting_application_updates_shared_session(self):
        from PySide6.QtCore import Qt

        session = self.FakeSession()
        window = NashMainWindow(session, "user")
        for index in range(window.app_list.count()):
            item = window.app_list.item(index)
            if item.data(Qt.ItemDataRole.UserRole) == "chess":
                window.app_list.setCurrentItem(item)
                break
        self.assertEqual(session.active_app_id, "chess")
        self.assertIn("Шахматы", window.active_app_label.text())
        window.deleteLater()

    def test_close_shuts_down_shared_session(self):
        session = self.FakeSession()
        window = NashMainWindow(session, "user")
        window.close()
        self.assertTrue(session.shutdown_called)


if __name__ == "__main__":
    unittest.main()
