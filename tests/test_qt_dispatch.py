import threading
import unittest

try:
    from PySide6.QtCore import (
        QCoreApplication,
        QObject,
        QEventLoop,
        QThread,
        QTimer,
    )
    from gui.qt_dispatch import QtUiDispatcher
    from core.coordinator import NashCoordinator
    from core.event_bus import Event
    from core.safety import ActionProposal
except ImportError:
    QCoreApplication = None
    QEventLoop = None
    QThread = None
    QTimer = None
    QtUiDispatcher = None
    NashCoordinator = None
    Event = None
    ActionProposal = None


@unittest.skipIf(QCoreApplication is None, "PySide6 is not installed")
class QtUiDispatcherTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QCoreApplication.instance() or QCoreApplication([])

    def test_worker_dispatch_runs_callback_on_dispatcher_thread(self):
        dispatcher = QtUiDispatcher()
        owner_thread = dispatcher.thread()
        observed = []
        loop = QEventLoop()

        def callback():
            observed.append(QThread.currentThread())
            loop.quit()

        worker = threading.Thread(target=lambda: dispatcher.dispatch(callback))
        worker.start()
        QTimer.singleShot(2000, loop.quit)
        loop.exec()
        worker.join(timeout=1.0)

        self.assertFalse(worker.is_alive())
        self.assertEqual(len(observed), 1)
        self.assertEqual(observed[0], owner_thread)
        dispatcher.deleteLater()

    def test_dispatch_is_queued_even_when_called_from_owner_thread(self):
        dispatcher = QtUiDispatcher()
        observed = []
        dispatcher.dispatch(lambda: observed.append("called"))
        self.assertEqual(observed, [])

        loop = QEventLoop()
        QTimer.singleShot(0, loop.quit)
        loop.exec()
        self.assertEqual(observed, ["called"])
        dispatcher.deleteLater()

    def test_non_callable_is_rejected(self):
        dispatcher = QtUiDispatcher()
        with self.assertRaises(TypeError):
            dispatcher.dispatch(None)
        dispatcher.deleteLater()

    def test_dispatcher_rejects_creation_outside_application_thread(self):
        errors = []

        def create_dispatcher():
            try:
                QtUiDispatcher()
            except Exception as error:
                errors.append(error)

        worker = threading.Thread(target=create_dispatcher)
        worker.start()
        worker.join(timeout=1.0)

        self.assertFalse(worker.is_alive())
        self.assertEqual(len(errors), 1)
        self.assertIsInstance(errors[0], RuntimeError)
        self.assertIn("application thread", str(errors[0]))

    def test_dispatcher_rejects_parent_from_another_thread(self):
        parents = []

        def create_parent():
            parents.append(QObject())

        worker = threading.Thread(target=create_parent)
        worker.start()
        worker.join(timeout=1.0)

        self.assertFalse(worker.is_alive())
        self.assertEqual(len(parents), 1)
        with self.assertRaisesRegex(RuntimeError, "parent must belong"):
            QtUiDispatcher(parent=parents[0])

    def test_coordinator_close_invalidates_callback_already_queued_by_worker(self):
        dispatcher = QtUiDispatcher()
        executed = []
        coordinator = NashCoordinator(
            (100, 100),
            dispatch_to_ui=dispatcher.dispatch,
            active_app_provider=lambda: "test_app",
            executor=lambda _context: executed.append("ran"),
            interval_seconds=60.0,
        )
        coordinator.start()
        coordinator.resume()
        coordinator.submit_action(
            ActionProposal(
                app_id="test_app",
                action_type="click",
                payload={"x": 1, "y": 1},
            )
        )

        event = Event(
            type="cognitive.tick",
            source="test_worker",
            payload={"tick_index": 1},
        )
        worker = threading.Thread(
            target=lambda: coordinator._on_cognitive_tick(event)
        )
        worker.start()
        worker.join(timeout=1.0)
        self.assertFalse(worker.is_alive())

        self.assertTrue(coordinator.close(timeout=1.0))
        loop = QEventLoop()
        QTimer.singleShot(0, loop.quit)
        loop.exec()

        self.assertEqual(executed, [])
        self.assertTrue(coordinator.is_paused)
        dispatcher.deleteLater()


if __name__ == "__main__":
    unittest.main()
