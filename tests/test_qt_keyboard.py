import os
import threading
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from PySide6.QtCore import QEvent, Qt
    from PySide6.QtWidgets import QApplication, QWidget
    from shiboken6 import isValid
except ImportError:
    QApplication = None

if QApplication is not None:
    from input.qt_keyboard import QtVirtualKeyboardAdapter
    from input.virtual_keyboard import VirtualKeyboardError


class RecordingFocusWidget(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.received = []

    def keyPressEvent(self, event):
        self.received.append((
            event.type(), event.key(), event.modifiers(), event.text(),
            event.isAutoRepeat(),
        ))
        event.accept()

    def keyReleaseEvent(self, event):
        self.received.append((
            event.type(), event.key(), event.modifiers(), event.text(),
            event.isAutoRepeat(),
        ))
        event.accept()


@unittest.skipIf(QApplication is None, "PySide6 is not installed")
class QtVirtualKeyboardAdapterTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        existing = QApplication.instance()
        if existing is not None and not isinstance(existing, QApplication):
            raise unittest.SkipTest("A QCoreApplication already exists")
        cls.app = existing or QApplication([])

    def setUp(self):
        self.root = QWidget()
        self.root.resize(640, 480)
        self.first = RecordingFocusWidget(self.root)
        self.first.setGeometry(0, 0, 200, 100)
        self.second = RecordingFocusWidget(self.root)
        self.second.setGeometry(220, 0, 200, 100)
        self.root.show()
        self.app.setActiveWindow(self.root)
        self.first.setFocus()
        self.app.processEvents()
        if self.app.focusWidget() is not self.first:
            self.skipTest("Offscreen Qt platform did not assign child focus")
        self.keyboard = QtVirtualKeyboardAdapter()

    def tearDown(self):
        self.keyboard.release_all_keys()
        if isValid(self.root):
            self.root.close()
            self.root.deleteLater()
            self.app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
            self.app.processEvents()

    def _focus(self, widget):
        widget.setFocus()
        self.app.processEvents()

    def test_key_press_and_release_are_delivered_to_focused_widget(self):
        self.assertEqual(self.keyboard.key_down(self.root, "a"), "a")
        self.assertEqual(self.keyboard.key_up(self.root, "a"), "a")
        self.assertEqual(
            [item[0] for item in self.first.received],
            [QEvent.Type.KeyPress, QEvent.Type.KeyRelease],
        )
        self.assertEqual(self.first.received[0][1], Qt.Key.Key_A)
        self.assertEqual(self.first.received[0][3], "a")
        self.assertFalse(self.first.received[0][4])
        self.assertEqual(self.keyboard.pressed_keys, frozenset())

    def test_modifier_flags_are_derived_from_logical_state(self):
        self.keyboard.key_down(self.root, "shift")
        self.keyboard.key_down(self.root, "w")
        self.keyboard.key_up(self.root, "w")
        self.keyboard.key_up(self.root, "shift")
        events = self.first.received
        self.assertEqual(events[0][1], Qt.Key.Key_Shift)
        self.assertTrue(events[0][2] & Qt.KeyboardModifier.ShiftModifier)
        self.assertEqual(events[1][1], Qt.Key.Key_W)
        self.assertTrue(events[1][2] & Qt.KeyboardModifier.ShiftModifier)
        self.assertEqual(events[1][3], "W")
        self.assertTrue(events[2][2] & Qt.KeyboardModifier.ShiftModifier)
        self.assertFalse(events[3][2] & Qt.KeyboardModifier.ShiftModifier)

    def test_repeated_key_down_does_not_send_duplicate_press(self):
        self.keyboard.key_down(self.root, "w")
        self.keyboard.key_down(self.root, "w")
        self.assertEqual(len(self.first.received), 1)
        self.assertEqual(self.keyboard.pressed_keys, frozenset({"w"}))

    def test_orphan_key_up_does_not_send_event(self):
        self.keyboard.key_up(self.root, "w")
        self.assertEqual(self.first.received, [])

    def test_release_all_keys_is_ordered_and_idempotent(self):
        self.keyboard.key_down(self.root, "alt")
        self.keyboard.key_down(self.root, "z")
        self.keyboard.key_down(self.root, "shift")
        self.keyboard.key_down(self.root, "a")
        self.assertEqual(
            self.keyboard.release_all_keys(),
            ("a", "z", "shift", "alt"),
        )
        releases = [item for item in self.first.received if item[0] == QEvent.Type.KeyRelease]
        self.assertEqual([item[1] for item in releases], [
            Qt.Key.Key_A, Qt.Key.Key_Z, Qt.Key.Key_Shift, Qt.Key.Key_Alt,
        ])
        self.assertTrue(releases[0][2] & Qt.KeyboardModifier.ShiftModifier)
        self.assertTrue(releases[1][2] & Qt.KeyboardModifier.AltModifier)
        self.assertFalse(releases[2][2] & Qt.KeyboardModifier.ShiftModifier)
        self.assertEqual(self.keyboard.release_all_keys(), ())

    def test_focus_change_releases_only_to_original_widget_and_rejects_new_input(self):
        self.keyboard.key_down(self.root, "shift")
        self.keyboard.key_down(self.root, "w")
        self._focus(self.second)
        with self.assertRaises(VirtualKeyboardError) as raised:
            self.keyboard.key_up(self.root, "w")
        self.assertEqual(raised.exception.code, "target_unavailable")
        self.assertEqual(self.keyboard.pressed_keys, frozenset())
        self.assertEqual(self.keyboard.pressed_modifiers, frozenset())
        self.assertEqual(self.second.received, [])
        releases = [item for item in self.first.received if item[0] == QEvent.Type.KeyRelease]
        self.assertEqual([item[1] for item in releases], [
            Qt.Key.Key_W, Qt.Key.Key_Shift,
        ])


    def test_repeated_key_down_after_focus_change_releases_and_rejects(self):
        self.keyboard.key_down(self.root, "shift")
        self.keyboard.key_down(self.root, "w")
        self._focus(self.second)
        with self.assertRaises(VirtualKeyboardError) as raised:
            self.keyboard.key_down(self.root, "w")
        self.assertEqual(raised.exception.code, "target_unavailable")
        self.assertEqual(self.keyboard.pressed_keys, frozenset())
        self.assertEqual(self.keyboard.pressed_modifiers, frozenset())
        self.assertEqual(self.second.received, [])
        releases = [item for item in self.first.received if item[0] == QEvent.Type.KeyRelease]
        self.assertEqual([item[1] for item in releases], [
            Qt.Key.Key_W, Qt.Key.Key_Shift,
        ])

    def test_no_focus_inside_root_rejects_without_sending_event(self):
        self._focus(self.second)
        self.second.clearFocus()
        self.app.processEvents()
        with self.assertRaises(VirtualKeyboardError) as raised:
            self.keyboard.key_down(self.root, "a")
        self.assertEqual(raised.exception.code, "target_unavailable")
        self.assertEqual(self.first.received, [])
        self.assertEqual(self.second.received, [])

    def test_destroyed_focus_target_clears_state_without_redirecting(self):
        self.keyboard.key_down(self.root, "shift")
        target = self.first
        target.deleteLater()
        self.app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.app.processEvents()
        self.assertFalse(isValid(target))
        self.assertEqual(self.keyboard.release_all_keys(), ("shift",))
        self.assertEqual(self.keyboard.pressed_modifiers, frozenset())
        self.assertEqual(self.second.received, [])


    def test_hidden_root_releases_held_keys_to_original_target(self):
        self.keyboard.key_down(self.root, "shift")
        self.root.hide()
        self.app.processEvents()
        with self.assertRaises(VirtualKeyboardError) as raised:
            self.keyboard.key_down(self.root, "a")
        self.assertEqual(raised.exception.code, "target_unavailable")
        self.assertEqual(self.keyboard.pressed_modifiers, frozenset())
        releases = [item for item in self.first.received if item[0] == QEvent.Type.KeyRelease]
        self.assertEqual([item[1] for item in releases], [Qt.Key.Key_Shift])
        self.assertEqual(self.second.received, [])

    def test_calls_from_non_gui_thread_are_rejected(self):
        errors = []
        def call_from_worker():
            try:
                self.keyboard.key_down(self.root, "a")
            except Exception as error:
                errors.append(error)
        worker = threading.Thread(target=call_from_worker)
        worker.start()
        worker.join(timeout=1.0)
        self.assertFalse(worker.is_alive())
        self.assertEqual(len(errors), 1)
        self.assertIsInstance(errors[0], RuntimeError)
        self.assertEqual(self.first.received, [])


if __name__ == "__main__":
    unittest.main()