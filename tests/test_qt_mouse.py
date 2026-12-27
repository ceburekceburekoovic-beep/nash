import os
import threading
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from PySide6.QtCore import QEvent, QPoint, Qt
    from PySide6.QtWidgets import QApplication, QWidget
    from shiboken6 import isValid
except ImportError:
    QApplication = None

if QApplication is not None:
    from input.qt_mouse import QtVirtualMouseAdapter
    from input.virtual_mouse import VirtualMouseError


class RecordingWidget(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.received = []

    def mouseMoveEvent(self, event):
        self.received.append(
            (event.type(), event.position().toPoint(), event.button(), event.buttons())
        )
        event.accept()

    def mousePressEvent(self, event):
        self.received.append(
            (event.type(), event.position().toPoint(), event.button(), event.buttons())
        )
        event.accept()

    def mouseReleaseEvent(self, event):
        self.received.append(
            (event.type(), event.position().toPoint(), event.button(), event.buttons())
        )
        event.accept()


@unittest.skipIf(QApplication is None, "PySide6 is not installed")
class QtVirtualMouseAdapterTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        existing = QApplication.instance()
        if existing is not None and not isinstance(existing, QApplication):
            raise unittest.SkipTest("A QCoreApplication already exists")
        cls.app = existing or QApplication([])

    def setUp(self):
        self.root = QWidget()
        self.root.resize(1280, 720)
        self.child = RecordingWidget(self.root)
        self.child.setGeometry(100, 100, 200, 200)
        self.root.show()
        self.app.processEvents()
        self.mouse = QtVirtualMouseAdapter()

    def tearDown(self):
        self.mouse.release_all_buttons()
        if isValid(self.root):
            self.root.close()
            self.root.deleteLater()
            self.app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
            self.app.processEvents()

    def _destroy_deferred(self, widget):
        widget.deleteLater()
        self.app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.app.processEvents()

    def test_move_is_delivered_to_widget_under_virtual_cursor(self):
        self.assertEqual(self.mouse.move_to(self.root, 150, 150), (150, 150))
        self.assertTrue(self.child.hasMouseTracking())
        self.assertEqual(len(self.child.received), 1)
        event_type, local, button, buttons = self.child.received[0]
        self.assertEqual(event_type, QEvent.Type.MouseMove)
        self.assertEqual(local, QPoint(50, 50))
        self.assertEqual(button, Qt.MouseButton.NoButton)
        self.assertEqual(buttons, Qt.MouseButton.NoButton)

    def test_press_move_release_stays_captured_by_original_child(self):
        self.mouse.button_down(self.root, 150, 150, "left")
        self.mouse.move_to(self.root, 500, 500)
        self.mouse.button_up(self.root, 500, 500, "left")
        self.assertEqual(
            [entry[0] for entry in self.child.received],
            [
                QEvent.Type.MouseButtonPress,
                QEvent.Type.MouseMove,
                QEvent.Type.MouseButtonRelease,
            ],
        )
        self.assertEqual(self.child.received[0][2], Qt.MouseButton.LeftButton)
        self.assertEqual(self.child.received[0][3], Qt.MouseButton.LeftButton)
        self.assertEqual(self.child.received[1][3], Qt.MouseButton.LeftButton)
        self.assertEqual(self.child.received[2][2], Qt.MouseButton.LeftButton)
        self.assertEqual(self.child.received[2][3], Qt.MouseButton.NoButton)
        self.assertEqual(self.mouse.pressed_buttons, frozenset())

    def test_release_all_sends_release_and_clears_state(self):
        self.mouse.button_down(self.root, 150, 150, "right")
        self.mouse.button_down(self.root, 160, 160, "left")
        self.assertEqual(self.mouse.release_all_buttons(), ("left", "right"))
        self.assertEqual(self.mouse.pressed_buttons, frozenset())
        releases = [
            entry for entry in self.child.received
            if entry[0] == QEvent.Type.MouseButtonRelease
        ]
        self.assertEqual(len(releases), 2)
        self.assertEqual(releases[0][2], Qt.MouseButton.LeftButton)
        self.assertEqual(releases[0][3], Qt.MouseButton.RightButton)
        self.assertEqual(releases[1][2], Qt.MouseButton.RightButton)
        self.assertEqual(releases[1][3], Qt.MouseButton.NoButton)
        self.assertEqual(self.mouse.release_all_buttons(), ())

    def test_destroyed_handlers_are_disconnected_after_each_gesture(self):
        for _ in range(5):
            self.mouse.button_down(self.root, 150, 150, "left")
            self.mouse.button_up(self.root, 150, 150, "left")
            self.assertEqual(self.mouse._grab_destroyed_slots, [])

    def test_destroyed_child_aborts_gesture_without_releasing_to_neighbor(self):
        neighbor = RecordingWidget(self.root)
        neighbor.setGeometry(100, 100, 200, 200)
        neighbor.hide()
        self.app.processEvents()
        self.assertIs(self.root.childAt(QPoint(150, 150)), self.child)

        self.mouse.button_down(self.root, 150, 150, "left")
        self.assertEqual(len(self.child.received), 1)
        self._destroy_deferred(self.child)
        self.assertFalse(isValid(self.child))

        neighbor.show()
        self.app.processEvents()
        self.assertIs(self.root.childAt(QPoint(150, 150)), neighbor)

        with self.assertRaises(VirtualMouseError) as raised:
            self.mouse.button_up(self.root, 150, 150, "left")
        self.assertEqual(raised.exception.code, "grab_target_lost")
        self.assertEqual(self.mouse.pressed_buttons, frozenset())
        self.assertEqual(neighbor.received, [])
        self.assertEqual(self.mouse.release_all_buttons(), ())

        self.mouse.move_to(self.root, 150, 150)
        self.assertEqual(len(neighbor.received), 1)
        self.assertEqual(neighbor.received[0][0], QEvent.Type.MouseMove)

    def test_destroyed_root_makes_release_all_safe_and_idempotent(self):
        self.mouse.button_down(self.root, 150, 150, "left")
        root = self.root
        self._destroy_deferred(root)
        self.assertFalse(isValid(root))
        self.assertEqual(self.mouse.release_all_buttons(), ())
        self.assertEqual(self.mouse.release_all_buttons(), ())
        self.assertEqual(self.mouse.pressed_buttons, frozenset())

    def test_hidden_root_rejects_button_up_and_allows_emergency_release(self):
        self.mouse.button_down(self.root, 150, 150, "left")
        self.root.hide()
        with self.assertRaises(VirtualMouseError) as raised:
            self.mouse.button_up(self.root, 150, 150, "left")
        self.assertEqual(raised.exception.code, "target_unavailable")
        self.assertEqual(self.mouse.pressed_buttons, frozenset({"left"}))
        self.assertEqual(self.mouse.release_all_buttons(), ("left",))
        self.assertEqual(self.mouse.pressed_buttons, frozenset())
        self.assertEqual(self.mouse.release_all_buttons(), ())

    def test_invalid_down_and_up_do_not_change_state(self):
        with self.assertRaises(VirtualMouseError):
            self.mouse.button_down(self.root, True, 10, "left")
        self.assertEqual(self.mouse.pressed_buttons, frozenset())
        with self.assertRaises(VirtualMouseError):
            self.mouse.button_up(self.root, 10, 10, "left")
        self.assertEqual(self.mouse.pressed_buttons, frozenset())

    def test_unavailable_target_is_rejected(self):
        self.root.hide()
        with self.assertRaises(VirtualMouseError) as raised:
            self.mouse.move_to(self.root, 10, 10)
        self.assertEqual(raised.exception.code, "target_unavailable")

    def test_calls_from_non_gui_thread_are_rejected(self):
        errors = []

        def call_from_worker():
            try:
                self.mouse.move_to(self.root, 10, 10)
            except Exception as error:
                errors.append(error)

        worker = threading.Thread(target=call_from_worker)
        worker.start()
        worker.join(timeout=1.0)
        self.assertFalse(worker.is_alive())
        self.assertEqual(len(errors), 1)
        self.assertIsInstance(errors[0], RuntimeError)
        self.assertEqual(self.child.received, [])


if __name__ == "__main__":
    unittest.main()
