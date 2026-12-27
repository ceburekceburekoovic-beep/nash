import os
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from PySide6.QtWidgets import QApplication
except ImportError:
    QApplication = None

if QApplication is not None:
    from core.event_bus import Event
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


    def _live_session(self):
        session = NashSession()
        session.start()
        session.set_active_app("tic_tac_toe")
        self.assertTrue(session.set_enabled(True))
        return session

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
            self.assertEqual(rejected[0].payload["reason"], "inactive_or_unknown_app")
            self.assertEqual(session.tic_tac_toe_game.snapshot.moves, 1)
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

    def test_successful_shutdown_schedules_dispatcher_deletion(self):
        session, _coordinator, dispatcher, _bus = self._build_session(
            close_result=True
        )

        session.shutdown()

        dispatcher.deleteLater.assert_called_once_with()


if __name__ == "__main__":
    unittest.main()
