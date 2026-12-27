import os
import threading
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from PySide6.QtCore import QEvent, QEventLoop, QPoint, QTimer, Qt
    from PySide6.QtWidgets import QApplication, QWidget
except ImportError:
    QApplication = None

if QApplication is not None:
    from core.event_bus import Event
    from core.safety import ActionExecutionContext, ActionProposal, ActionRejected
    from gui.session import NashSession


if QApplication is not None:
    class MouseRecordingWidget(QWidget):
        def __init__(self, parent=None):
            super().__init__(parent)
            self.received = []

        def mouseMoveEvent(self, event):
            self.received.append(
                ("move", event.position().toPoint(), threading.get_ident())
            )
            event.accept()

        def mousePressEvent(self, event):
            self.received.append(
                ("down", event.position().toPoint(), threading.get_ident())
            )
            event.accept()

        def mouseReleaseEvent(self, event):
            self.received.append(
                ("up", event.position().toPoint(), threading.get_ident())
            )
            event.accept()


    class KeyboardRecordingWidget(QWidget):
        def __init__(self, parent=None):
            super().__init__(parent)
            self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
            self.received = []

        def keyPressEvent(self, event):
            self.received.append(
                ("down", event.key(), event.modifiers(), event.text(), threading.get_ident())
            )
            event.accept()

        def keyReleaseEvent(self, event):
            self.received.append(
                ("up", event.key(), event.modifiers(), event.text(), threading.get_ident())
            )
            event.accept()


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


    def _live_session(self, *, interval_seconds=1.0):
        session = NashSession(interval_seconds=interval_seconds)
        session.start()
        session.set_active_app("tic_tac_toe")
        self.assertTrue(session.set_enabled(True))
        return session

    def _create_mouse_root(self, session):
        root = QWidget()
        root.resize(1280, 720)
        child = MouseRecordingWidget(root)
        child.setGeometry(100, 100, 200, 200)
        root.show()
        self.app.processEvents()
        session.set_input_root(root)
        return root, child

    def _create_keyboard_root(self, session):
        root = QWidget()
        root.resize(1280, 720)
        child = KeyboardRecordingWidget(root)
        child.setGeometry(100, 100, 300, 200)
        root.show()
        child.show()
        child.setFocus()
        self.app.processEvents()
        self.assertIs(self.app.focusWidget(), child)
        session.set_input_root(root)
        return root, child

    def _destroy_mouse_root(self, root):
        if root is not None:
            root.close()
            root.deleteLater()
            self.app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
            self.app.processEvents()

    def _dispatch_one_tick(self, session, tick_index=1):
        session.coordinator._on_cognitive_tick(
            Event(
                type="cognitive.tick",
                source="test",
                payload={"tick_index": tick_index},
            )
        )
        self.app.processEvents()

    def test_nash_move_runs_through_runtime_and_updates_shared_game(self):
        session = self._live_session()
        events = []
        session.event_received.connect(events.append)
        try:
            self.assertTrue(session.tic_tac_toe_game.play(0, "X"))
            self.assertTrue(session.queue_tic_tac_toe_move(4, "O"))
            self.assertEqual(session.coordinator.queued_count, 1)
            self.assertIsNone(session.coordinator.active_skill_id)

            self._dispatch_one_tick(session, 42)

            snapshot = session.tic_tac_toe_game.snapshot
            self.assertEqual(snapshot.board[4], "O")
            self.assertEqual(snapshot.current_player, "X")
            executed = [event for event in events if event.type == "action.executed"]
            self.assertEqual(len(executed), 1)
            self.assertEqual(executed[0].payload["tick_index"], 42)
            self.assertEqual(
                executed[0].payload["result"],
                {
                    "status": "move_applied",
                    "app_id": "tic_tac_toe",
                    "index": 4,
                    "player": "O",
                    "moves": 2,
                },
            )
        finally:
            session.shutdown()

    def test_stale_tic_tac_toe_move_is_reported_as_rejected(self):
        session = self._live_session()
        events = []
        session.event_received.connect(events.append)
        try:
            self.assertTrue(session.tic_tac_toe_game.play(0, "X"))
            self.assertTrue(session.queue_tic_tac_toe_move(4, "O"))
            # Another input consumes the proposed cell before the queued action.
            self.assertTrue(session.tic_tac_toe_game.play(4, "O"))

            self._dispatch_one_tick(session)

            rejected = [event for event in events if event.type == "action.rejected"]
            self.assertEqual(len(rejected), 1)
            self.assertEqual(
                rejected[0].payload["reason"], "application_action_rejected"
            )
            self.assertEqual(rejected[0].payload["code"], "cell_occupied")
            self.assertEqual(session.tic_tac_toe_game.snapshot.moves, 2)
        finally:
            session.shutdown()

    def test_switching_active_app_rejects_queued_game_action(self):
        session = self._live_session()
        events = []
        session.event_received.connect(events.append)
        try:
            self.assertTrue(session.tic_tac_toe_game.play(0, "X"))
            self.assertTrue(session.queue_tic_tac_toe_move(4, "O"))
            session.set_active_app("notes")

            self._dispatch_one_tick(session)

            rejected = [event for event in events if event.type == "action.rejected"]
            self.assertEqual(len(rejected), 1)
            self.assertEqual(rejected[0].payload["reason"], "app_mismatch")
            self.assertEqual(rejected[0].payload["code"], "app_mismatch")
            self.assertEqual(session.tic_tac_toe_game.snapshot.moves, 1)
        finally:
            session.shutdown()

    def test_app_epoch_increments_only_on_real_switch_and_rejects_aba(self):
        session = self._live_session()
        events = []
        session.event_received.connect(events.append)
        try:
            first_epoch = session.app_epoch
            session.set_active_app("tic_tac_toe")
            self.assertEqual(session.app_epoch, first_epoch)
            self.assertTrue(session.queue_tic_tac_toe_move(0, "X"))
            session.set_active_app("notes")
            notes_epoch = session.app_epoch
            session.set_active_app("tic_tac_toe")
            self.assertEqual(session.app_epoch, notes_epoch + 1)
            self.assertGreater(session.app_epoch, first_epoch)

            self._dispatch_one_tick(session)
            rejected = [event for event in events if event.type == "action.rejected"]
            self.assertEqual(len(rejected), 1)
            self.assertEqual(rejected[0].payload["code"], "stale_epoch")
            self.assertEqual(session.tic_tac_toe_game.snapshot.moves, 0)
        finally:
            session.shutdown()

    def test_wrong_turn_is_a_typed_rejection(self):
        session = self._live_session()
        events = []
        session.event_received.connect(events.append)
        try:
            self.assertTrue(session.queue_tic_tac_toe_move(0, "O"))
            self._dispatch_one_tick(session)
            rejected = [event for event in events if event.type == "action.rejected"]
            self.assertEqual(len(rejected), 1)
            self.assertEqual(rejected[0].payload["code"], "wrong_turn")
            self.assertFalse(any(event.type == "coordinator.error" for event in events))
            self.assertEqual(session.tic_tac_toe_game.snapshot.moves, 0)
        finally:
            session.shutdown()

    def test_finished_game_is_a_typed_rejection(self):
        session = self._live_session()
        events = []
        session.event_received.connect(events.append)
        try:
            for index, player in ((0, "X"), (3, "O"), (1, "X"), (4, "O"), (2, "X")):
                self.assertTrue(session.tic_tac_toe_game.play(index, player))
            self.assertTrue(session.queue_tic_tac_toe_move(5, "O"))
            self._dispatch_one_tick(session)
            rejected = [event for event in events if event.type == "action.rejected"]
            self.assertEqual(len(rejected), 1)
            self.assertEqual(rejected[0].payload["code"], "game_finished")
            self.assertFalse(any(event.type == "coordinator.error" for event in events))
            self.assertEqual(session.tic_tac_toe_game.snapshot.moves, 5)
        finally:
            session.shutdown()

    def test_off_clears_queued_game_action_before_next_tick(self):
        session = self._live_session()
        events = []
        session.event_received.connect(events.append)
        try:
            self.assertTrue(session.tic_tac_toe_game.play(0, "X"))
            self.assertTrue(session.queue_tic_tac_toe_move(4, "O"))
            self.assertTrue(session.set_enabled(False))
            self.assertEqual(session.coordinator.queued_count, 0)

            self._dispatch_one_tick(session)

            self.assertEqual(session.tic_tac_toe_game.snapshot.moves, 1)
            self.assertFalse(
                any(event.type in {"action.executed", "action.rejected"} for event in events)
            )
        finally:
            session.shutdown()

    def test_real_worker_tick_is_queued_to_gui_thread_and_stops_cleanly(self):
        session = self._live_session(interval_seconds=0.02)
        main_thread_id = threading.get_ident()
        worker_thread_ids = []
        executor_thread_ids = []
        finished = QEventLoop()
        timeout = QTimer()
        timeout.setSingleShot(True)
        timeout.timeout.connect(finished.quit)
        session.coordinator.event_bus.subscribe(
            "cognitive.tick",
            lambda _event: worker_thread_ids.append(threading.get_ident()),
        )
        original_executor = session.coordinator._executor

        def recording_executor(context):
            executor_thread_ids.append(threading.get_ident())
            return original_executor(context)

        session.coordinator._executor = recording_executor
        session.event_received.connect(
            lambda event: finished.quit()
            if event.type == "action.executed"
            else None
        )
        try:
            self.assertTrue(session.queue_tic_tac_toe_move(0, "X"))
            timeout.start(2000)
            session.start()
            finished.exec()
            self.assertTrue(worker_thread_ids, "CognitiveTick worker never emitted")
            self.assertTrue(executor_thread_ids, "GUI executor never ran")
            self.assertNotEqual(worker_thread_ids[0], main_thread_id)
            self.assertEqual(executor_thread_ids[0], main_thread_id)
        finally:
            timeout.stop()
            session.shutdown()
        self.assertFalse(session.coordinator.is_running)



    def test_destroyed_input_root_reference_is_cleared(self):
        session = self._live_session()
        root, _child = self._create_mouse_root(session)
        self._destroy_mouse_root(root)

        self.assertIsNone(session._input_root())
        self.assertIsNone(session._input_root_ref)

        session.shutdown()

    def test_keyboard_down_and_up_run_through_runtime_and_qt_adapter(self):
        session = self._live_session()
        root, child = self._create_keyboard_root(session)
        events = []
        session.event_received.connect(events.append)
        try:
            self.assertTrue(session.queue_key_down("a"))
            self._dispatch_one_tick(session, 71)
            self.assertEqual([entry[0] for entry in child.received], ["down"])
            self.assertEqual(child.received[0][1], Qt.Key.Key_A)
            self.assertEqual(session.virtual_keyboard.pressed_keys, frozenset({"a"}))

            self.assertTrue(session.queue_key_up("a"))
            self._dispatch_one_tick(session, 72)
            self.assertEqual([entry[0] for entry in child.received], ["down", "up"])
            self.assertEqual(session.virtual_keyboard.pressed_keys, frozenset())
            executed = [event for event in events if event.type == "action.executed"]
            self.assertEqual(len(executed), 2)
            self.assertEqual(executed[0].payload["result"]["status"], "key_down")
            self.assertEqual(executed[1].payload["result"]["status"], "key_up")
        finally:
            session.shutdown()
            self._destroy_mouse_root(root)

    def test_queued_release_all_keys_releases_held_keyboard_state(self):
        session = self._live_session()
        root, child = self._create_keyboard_root(session)
        try:
            self.assertTrue(session.queue_key_down("shift"))
            self._dispatch_one_tick(session, 73)
            self.assertTrue(session.queue_key_down("a"))
            self._dispatch_one_tick(session, 74)
            self.assertEqual(session.virtual_keyboard.pressed_modifiers, frozenset({"shift"}))
            self.assertEqual(session.virtual_keyboard.pressed_keys, frozenset({"a"}))

            self.assertTrue(session.queue_release_all_keys())
            self._dispatch_one_tick(session, 75)

            self.assertEqual(session.virtual_keyboard.pressed_modifiers, frozenset())
            self.assertEqual(session.virtual_keyboard.pressed_keys, frozenset())
            self.assertEqual([entry[0] for entry in child.received], [
                "down", "down", "up", "up"
            ])
        finally:
            session.shutdown()
            self._destroy_mouse_root(root)

    def test_stale_keyboard_epoch_is_rejected_before_qt_injection(self):
        session = self._live_session()
        root, child = self._create_keyboard_root(session)
        events = []
        session.event_received.connect(events.append)
        try:
            self.assertTrue(session.queue_key_down("w"))
            session.set_active_app("notes")
            session.set_active_app("tic_tac_toe")

            self._dispatch_one_tick(session, 76)

            self.assertEqual(child.received, [])
            self.assertEqual(session.virtual_keyboard.pressed_keys, frozenset())
            rejected = [event for event in events if event.type == "action.rejected"]
            self.assertEqual(len(rejected), 1)
            self.assertEqual(rejected[0].payload["code"], "stale_epoch")
            self.assertFalse(any(event.type == "coordinator.error" for event in events))
        finally:
            session.shutdown()
            self._destroy_mouse_root(root)

    def test_mouse_move_and_click_run_through_runtime_and_qt_adapter(self):
        session = self._live_session()
        root, child = self._create_mouse_root(session)
        events = []
        session.event_received.connect(events.append)
        try:
            self.assertTrue(session.queue_mouse_move(150, 150))
            self._dispatch_one_tick(session, 43)
            self.assertEqual(child.received[0][0], "move")
            self.assertEqual(child.received[0][1], QPoint(50, 50))

            self.assertTrue(session.queue_mouse_click(150, 150, "left"))
            self._dispatch_one_tick(session, 44)
            self.assertEqual(
                [entry[0] for entry in child.received],
                ["move", "down", "up"],
            )
            self.assertEqual(session.virtual_mouse.pressed_buttons, frozenset())
            executed = [event for event in events if event.type == "action.executed"]
            self.assertEqual(len(executed), 2)
            self.assertEqual(executed[0].payload["tick_index"], 43)
            self.assertEqual(executed[1].payload["result"]["status"], "mouse_click")
        finally:
            session.shutdown()
            self._destroy_mouse_root(root)

    def test_off_releases_a_held_mouse_button(self):
        session = self._live_session()
        root, child = self._create_mouse_root(session)
        try:
            self.assertTrue(session.queue_mouse_down(150, 150, "left"))
            self._dispatch_one_tick(session)
            self.assertEqual(session.virtual_mouse.pressed_buttons, frozenset({"left"}))

            self.assertTrue(session.set_enabled(False))

            self.assertEqual(session.virtual_mouse.pressed_buttons, frozenset())
            self.assertEqual(
                [entry[0] for entry in child.received],
                ["down", "up"],
            )
        finally:
            session.shutdown()
            self._destroy_mouse_root(root)

    def test_app_switch_releases_held_mouse_button_before_view_changes(self):
        session = self._live_session()
        root, child = self._create_mouse_root(session)
        try:
            self.assertTrue(session.queue_mouse_down(150, 150, "left"))
            self._dispatch_one_tick(session)
            self.assertEqual(session.virtual_mouse.pressed_buttons, frozenset({"left"}))

            session.set_active_app("notes")

            self.assertEqual(session.virtual_mouse.pressed_buttons, frozenset())
            self.assertEqual(
                [entry[0] for entry in child.received],
                ["down", "up"],
            )
        finally:
            session.shutdown()
            self._destroy_mouse_root(root)


    def test_explicit_mouse_up_releases_a_queued_mouse_down(self):
        session = self._live_session()
        root, child = self._create_mouse_root(session)
        try:
            self.assertTrue(session.queue_mouse_down(150, 150, "left"))
            self._dispatch_one_tick(session, 51)
            self.assertEqual(session.virtual_mouse.pressed_buttons, frozenset({"left"}))

            self.assertTrue(session.queue_mouse_up(150, 150, "left"))
            self._dispatch_one_tick(session, 52)

            self.assertEqual(session.virtual_mouse.pressed_buttons, frozenset())
            self.assertEqual([entry[0] for entry in child.received], ["down", "up"])
        finally:
            session.shutdown()
            self._destroy_mouse_root(root)

    def test_stale_mouse_epoch_is_rejected_before_qt_injection(self):
        session = self._live_session()
        root, child = self._create_mouse_root(session)
        events = []
        session.event_received.connect(events.append)
        try:
            self.assertTrue(session.queue_mouse_move(150, 150))
            session.set_active_app("notes")
            session.set_active_app("tic_tac_toe")

            self._dispatch_one_tick(session, 53)

            self.assertEqual(child.received, [])
            rejected = [event for event in events if event.type == "action.rejected"]
            self.assertEqual(len(rejected), 1)
            self.assertEqual(rejected[0].payload["code"], "stale_epoch")
            self.assertFalse(any(event.type == "coordinator.error" for event in events))
        finally:
            session.shutdown()
            self._destroy_mouse_root(root)

    def test_shutdown_releases_a_held_mouse_button(self):
        session = self._live_session()
        root, child = self._create_mouse_root(session)
        self.assertTrue(session.queue_mouse_down(150, 150, "left"))
        self._dispatch_one_tick(session, 54)
        self.assertEqual(session.virtual_mouse.pressed_buttons, frozenset({"left"}))

        session.shutdown()

        self.assertEqual(session.virtual_mouse.pressed_buttons, frozenset())
        self.assertEqual([entry[0] for entry in child.received], ["down", "up"])
        self._destroy_mouse_root(root)

    def test_real_worker_tick_dispatches_mouse_click_to_gui_thread(self):
        session = self._live_session(interval_seconds=0.02)
        root, child = self._create_mouse_root(session)
        main_thread_id = threading.get_ident()
        worker_thread_ids = []
        executor_thread_ids = []
        finished = QEventLoop()
        timeout = QTimer()
        timeout.setSingleShot(True)
        timeout.timeout.connect(finished.quit)
        session.coordinator.event_bus.subscribe(
            "cognitive.tick",
            lambda _event: worker_thread_ids.append(threading.get_ident()),
        )
        original_executor = session.coordinator._executor

        def recording_executor(context):
            executor_thread_ids.append(threading.get_ident())
            return original_executor(context)

        session.coordinator._executor = recording_executor
        session.event_received.connect(
            lambda event: finished.quit()
            if event.type == "action.executed"
            else None
        )
        try:
            self.assertTrue(session.queue_mouse_click(150, 150, "left"))
            timeout.start(2000)
            finished.exec()
            self.assertTrue(worker_thread_ids, "CognitiveTick worker never emitted")
            self.assertTrue(executor_thread_ids, "Mouse executor never ran")
            self.assertNotEqual(worker_thread_ids[0], main_thread_id)
            self.assertEqual(executor_thread_ids[0], main_thread_id)
            self.assertEqual([entry[0] for entry in child.received], ["down", "up"])
            self.assertTrue(all(entry[2] == main_thread_id for entry in child.received))
        finally:
            timeout.stop()
            session.shutdown()
            self._destroy_mouse_root(root)
        self.assertFalse(session.coordinator.is_running)

    def test_successful_shutdown_schedules_dispatcher_deletion(self):
        session, _coordinator, dispatcher, _bus = self._build_session(
            close_result=True
        )

        session.shutdown()

        dispatcher.deleteLater.assert_called_once_with()



    def test_mouse_click_failure_releases_its_held_button_and_is_rejected(self):
        session = self._live_session()
        root, child = self._create_mouse_root(session)
        events = []
        session.event_received.connect(events.append)
        try:
            self.assertTrue(session.queue_mouse_click(150, 150, "left"))
            with patch.object(
                session.virtual_mouse,
                "button_up",
                side_effect=RuntimeError("simulated Qt target loss"),
            ):
                self._dispatch_one_tick(session, 61)

            self.assertEqual(session.virtual_mouse.pressed_buttons, frozenset())
            self.assertEqual([entry[0] for entry in child.received], ["down", "up"])
            rejected = [event for event in events if event.type == "action.rejected"]
            self.assertEqual(len(rejected), 1)
            self.assertEqual(rejected[0].payload["code"], "mouse_click_interrupted")
        finally:
            session.shutdown()
            self._destroy_mouse_root(root)

    def test_mouse_executor_rejects_bool_coordinates_at_session_boundary(self):
        session = self._live_session()
        root, _child = self._create_mouse_root(session)
        try:
            proposal = ActionProposal(
                app_id="tic_tac_toe",
                action_type="mouse_move",
                payload={"x": True, "y": 10},
                app_epoch=session.app_epoch,
            )
            context = ActionExecutionContext(proposal, threading.Event())
            with self.assertRaises(ActionRejected) as raised:
                session._execute_mouse_action(context)
            self.assertEqual(raised.exception.code, "invalid_coordinate")
        finally:
            session.shutdown()
            self._destroy_mouse_root(root)

    def test_app_switch_is_confined_to_gui_thread(self):
        session = self._live_session()
        initial_app = session.active_app_id
        initial_epoch = session.app_epoch
        errors = []

        def switch_from_worker():
            try:
                session.set_active_app("notes")
            except Exception as error:
                errors.append(error)

        worker = threading.Thread(target=switch_from_worker)
        worker.start()
        worker.join(1.0)
        try:
            self.assertFalse(worker.is_alive())
            self.assertEqual(len(errors), 1)
            self.assertIsInstance(errors[0], RuntimeError)
            self.assertEqual(session.active_app_id, initial_app)
            self.assertEqual(session.app_epoch, initial_epoch)
        finally:
            session.shutdown()

if __name__ == "__main__":
    unittest.main()
