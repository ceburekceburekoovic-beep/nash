import os
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from PySide6.QtWidgets import QApplication
except ImportError:
    QApplication = None

if QApplication is not None:
    from gui.session import NashSession


@unittest.skipIf(QApplication is None, "PySide6 is not installed")
class NashSessionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        existing = QApplication.instance()
        if existing is not None and not isinstance(existing, QApplication):
            raise unittest.SkipTest("A QCoreApplication already exists")
        cls.app = existing or QApplication([])

    def _build_session(self, *, close_result=True, resume_result=False):
        bus = Mock()
        coordinator = Mock()
        coordinator.event_bus = bus
        coordinator.is_paused = True
        coordinator.close.return_value = close_result
        coordinator.resume.return_value = resume_result
        dispatcher = Mock()

        with patch("gui.session.QtUiDispatcher", return_value=dispatcher), patch(
            "gui.session.NashCoordinator", return_value=coordinator
        ):
            session = NashSession()

        return session, coordinator, dispatcher, bus

    def test_rejected_resume_does_not_emit_status_changed(self):
        session, coordinator, _dispatcher, _bus = self._build_session(
            resume_result=False
        )
        emissions = []
        session.status_changed.connect(lambda: emissions.append(True))

        changed = session.set_enabled(True)

        self.assertFalse(changed)
        self.assertEqual(emissions, [])
        coordinator.resume.assert_called_once_with()

    def test_shutdown_timeout_keeps_dispatcher_and_closes_session(self):
        session, coordinator, dispatcher, bus = self._build_session(
            close_result=False
        )

        session.shutdown()

        coordinator.close.assert_called_once_with(timeout=3.0)
        dispatcher.deleteLater.assert_not_called()
        self.assertTrue(session._closed)
        bus.unsubscribe.assert_any_call("cognitive.tick", session._on_tick)
        with self.assertRaises(RuntimeError):
            session.start()

    def test_successful_shutdown_schedules_dispatcher_deletion(self):
        session, _coordinator, dispatcher, _bus = self._build_session(
            close_result=True
        )

        session.shutdown()

        dispatcher.deleteLater.assert_called_once_with()


if __name__ == "__main__":
    unittest.main()
