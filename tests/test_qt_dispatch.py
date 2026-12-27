import threading
import unittest

try:
    from PySide6.QtCore import QCoreApplication, QEventLoop, QThread, QTimer
    from gui.qt_dispatch import QtUiDispatcher
except ImportError:
    QCoreApplication = None
    QEventLoop = None
    QThread = None
    QTimer = None
    QtUiDispatcher = None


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

    def test_dispatch_is_queued_even_when_called_from_owner_thread(self):
        dispatcher = QtUiDispatcher()
        observed = []
        dispatcher.dispatch(lambda: observed.append("called"))
        self.assertEqual(observed, [])

        loop = QEventLoop()
        QTimer.singleShot(0, loop.quit)
        loop.exec()
        self.assertEqual(observed, ["called"])

    def test_non_callable_is_rejected(self):
        dispatcher = QtUiDispatcher()
        with self.assertRaises(TypeError):
            dispatcher.dispatch(None)


if __name__ == "__main__":
    unittest.main()
