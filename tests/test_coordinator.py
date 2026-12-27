import unittest

from core.coordinator import NashCoordinator
from core.event_bus import Event, EventBus
from core.safety import ActionProposal


class NashCoordinatorTests(unittest.TestCase):
    def setUp(self):
        self.ui_callbacks = []
        self.calls = []
        self.active_app = "pong"
        self.active_epoch = 3
        self.bus = EventBus()
        self.coordinator = NashCoordinator(
            (640, 480),
            dispatch_to_ui=self.ui_callbacks.append,
            active_app_provider=lambda: self.active_app,
            active_app_snapshot_provider=lambda: (self.active_app, self.active_epoch),
            executor=lambda context: self.calls.append(
                context.proposal.action_id
            ) or {"status": "ok"},
            interval_seconds=60.0,
            max_queue_size=4,
            event_bus=self.bus,
        )

    def tearDown(self):
        self.coordinator.close(timeout=1.0)

    def proposal(self, skill_id=None):
        return ActionProposal(
            app_id="pong",
            action_type="click",
            payload={"x": 10, "y": 20},
            skill_id=skill_id,
            app_epoch=self.active_epoch,
        )

    def tick(self, index=1):
        return Event(type="cognitive.tick", source="test", payload={"tick_index": index})

    def test_start_is_idempotent_and_starts_paused(self):
        self.assertTrue(self.coordinator.is_paused)
        self.assertTrue(self.coordinator.start())
        self.assertFalse(self.coordinator.start())
        self.assertTrue(self.coordinator.is_running)
        self.assertTrue(self.coordinator.is_paused)

    def test_tick_is_dispatched_to_ui_before_action_execution(self):
        self.coordinator.start()
        self.assertTrue(self.coordinator.resume())
        self.assertTrue(self.coordinator.submit_action(self.proposal()))
        self.coordinator._on_cognitive_tick(self.tick())
        self.assertEqual(len(self.ui_callbacks), 1)
        self.assertEqual(self.calls, [])
        self.ui_callbacks.pop(0)()
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(self.coordinator.queued_count, 0)

    def test_at_most_one_action_runs_per_dispatched_tick(self):
        self.coordinator.start()
        self.coordinator.resume()
        self.coordinator.submit_action(self.proposal())
        self.coordinator.submit_action(self.proposal())
        self.coordinator._on_cognitive_tick(self.tick(1))
        self.ui_callbacks.pop(0)()
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(self.coordinator.queued_count, 1)
        self.coordinator._on_cognitive_tick(self.tick(2))
        self.ui_callbacks.pop(0)()
        self.assertEqual(len(self.calls), 2)
        self.assertEqual(self.coordinator.queued_count, 0)

    def test_pending_ticks_are_counted_as_dropped(self):
        self.coordinator.start()
        self.coordinator._on_cognitive_tick(self.tick(1))
        self.coordinator._on_cognitive_tick(self.tick(2))
        self.coordinator._on_cognitive_tick(self.tick(3))
        self.assertEqual(len(self.ui_callbacks), 1)
        self.assertEqual(self.coordinator.dropped_tick_count, 2)
        self.assertEqual(self.coordinator.reentrant_tick_count, 0)

    def test_tick_arriving_during_processing_is_counted_as_reentrant(self):
        self.coordinator.start()
        original_provider = self.coordinator._active_app_provider

        def provider():
            self.coordinator._on_cognitive_tick(self.tick(99))
            return original_provider(), self.active_epoch

        self.coordinator._active_app_snapshot_provider = provider
        self.coordinator._on_cognitive_tick(self.tick(1))
        self.ui_callbacks.pop(0)()
        self.assertEqual(self.coordinator.dropped_tick_count, 1)
        self.assertEqual(self.coordinator.reentrant_tick_count, 1)
        self.assertEqual(self.ui_callbacks, [])

    def test_stop_invalidates_already_dispatched_callback(self):
        self.coordinator.start()
        self.coordinator.resume()
        self.coordinator.submit_action(self.proposal())
        self.coordinator._on_cognitive_tick(self.tick())
        callback = self.ui_callbacks.pop(0)
        self.assertTrue(self.coordinator.stop(timeout=1.0))
        callback()
        self.assertEqual(self.calls, [])
        self.assertTrue(self.coordinator.is_paused)
        self.assertEqual(self.coordinator.queued_count, 0)

    def test_pause_keeps_clock_running_but_blocks_actions(self):
        self.coordinator.start()
        self.coordinator.resume()
        self.coordinator.submit_action(self.proposal())
        self.coordinator.pause()
        self.coordinator._on_cognitive_tick(self.tick())
        self.ui_callbacks.pop(0)()
        self.assertEqual(self.calls, [])
        self.assertEqual(self.coordinator.queued_count, 0)
        self.assertTrue(self.coordinator.is_running)

    def test_rejected_action_emits_result_event(self):
        rejected = []
        self.bus.subscribe("action.rejected", rejected.append)
        self.coordinator.start()
        self.coordinator.resume()
        self.coordinator.submit_action(self.proposal())
        self.active_app = "chess"
        self.coordinator._on_cognitive_tick(self.tick(7))
        self.ui_callbacks.pop(0)()
        self.assertEqual(len(self.calls), 0)
        self.assertEqual(len(rejected), 1)
        self.assertEqual(rejected[0].payload["reason"], "app_mismatch")
        self.assertEqual(rejected[0].payload["code"], "app_mismatch")
        self.assertEqual(rejected[0].payload["tick_index"], 7)

    def test_stale_epoch_is_rejected_without_coordinator_error(self):
        rejected = []
        errors = []
        self.bus.subscribe("action.rejected", rejected.append)
        self.bus.subscribe("coordinator.error", errors.append)
        self.coordinator.start()
        self.coordinator.resume()
        self.coordinator.submit_action(self.proposal())
        self.active_epoch += 1
        self.coordinator._on_cognitive_tick(self.tick(8))
        self.ui_callbacks.pop(0)()
        self.assertEqual(len(rejected), 1)
        self.assertEqual(rejected[0].payload["code"], "stale_epoch")
        self.assertEqual(errors, [])
        self.assertEqual(self.calls, [])

    def test_active_snapshot_rejects_proposal_without_epoch(self):
        rejected = []
        errors = []
        self.bus.subscribe("action.rejected", rejected.append)
        self.bus.subscribe("coordinator.error", errors.append)
        proposal = ActionProposal(
            app_id="pong",
            action_type="click",
            payload={"x": 10, "y": 20},
        )
        self.coordinator.start()
        self.coordinator.resume()
        self.assertTrue(self.coordinator.submit_action(proposal))
        self.coordinator._on_cognitive_tick(self.tick(9))
        self.ui_callbacks.pop(0)()
        self.assertEqual(len(rejected), 1)
        self.assertEqual(rejected[0].payload["code"], "stale_epoch")
        self.assertEqual(errors, [])
        self.assertEqual(self.calls, [])

    def test_paused_submission_is_a_normal_rejection(self):
        rejected = []
        errors = []
        self.bus.subscribe("action.rejected", rejected.append)
        self.bus.subscribe("coordinator.error", errors.append)
        accepted = self.coordinator.submit_action(self.proposal())
        self.assertFalse(accepted)
        self.assertEqual(rejected[-1].payload["code"], "paused")
        self.assertEqual(errors, [])

    def test_successful_action_emits_result_event_and_executor_result(self):
        executed = []
        self.bus.subscribe("action.executed", executed.append)
        self.coordinator.start()
        self.coordinator.resume()
        proposal = self.proposal()
        self.coordinator.submit_action(proposal)
        self.coordinator._on_cognitive_tick(self.tick(4))
        self.ui_callbacks.pop(0)()
        self.assertEqual(len(executed), 1)
        self.assertEqual(executed[0].payload["action_id"], proposal.action_id)
        self.assertTrue(executed[0].payload["allowed"])
        self.assertEqual(executed[0].payload["result"], {"status": "ok"})

    def test_non_json_result_is_safely_omitted_and_typed(self):
        self.coordinator._executor = lambda _context: object()
        executed = []
        self.bus.subscribe("action.executed", executed.append)
        self.coordinator.start()
        self.coordinator.resume()
        self.coordinator.submit_action(self.proposal())
        self.coordinator._on_cognitive_tick(self.tick())
        self.ui_callbacks.pop(0)()
        self.assertTrue(executed[0].payload["result_omitted"])
        self.assertEqual(executed[0].payload["result_type"], "object")

    def test_executor_failure_includes_exception_type(self):
        self.coordinator._executor = lambda _context: (_ for _ in ()).throw(
            LookupError("private message must not be forwarded")
        )
        rejected = []
        self.bus.subscribe("action.rejected", rejected.append)
        self.coordinator.start()
        self.coordinator.resume()
        self.coordinator.submit_action(self.proposal())
        self.coordinator._on_cognitive_tick(self.tick(5))
        self.ui_callbacks.pop(0)()
        self.assertEqual(rejected[0].payload["reason"], "execution_failed")
        self.assertEqual(rejected[0].payload["error_type"], "LookupError")

    def test_close_is_terminal_and_detaches_tick_handler(self):
        self.coordinator.start()
        self.assertTrue(self.coordinator.close(timeout=1.0))
        self.assertEqual(self.bus.subscriber_count("cognitive.tick"), 0)
        with self.assertRaises(RuntimeError):
            self.coordinator.start()

    def test_dispatch_failure_releases_pending_tick_slot(self):
        def broken_dispatch(_callback):
            raise RuntimeError("dispatch failed")

        coordinator = NashCoordinator(
            (100, 100),
            dispatch_to_ui=broken_dispatch,
            active_app_provider=lambda: "pong",
            executor=lambda _context: None,
            interval_seconds=60.0,
        )
        errors = []
        coordinator.event_bus.subscribe("coordinator.error", errors.append)
        try:
            coordinator.start()
            coordinator._on_cognitive_tick(self.tick())
            coordinator._on_cognitive_tick(self.tick(2))
            self.assertFalse(coordinator._pending_tick)
            self.assertEqual(errors[-1].payload["stage"], "dispatch")
            self.assertEqual(errors[-1].payload["error_type"], "RuntimeError")
        finally:
            coordinator.close(timeout=1.0)

    def test_active_app_provider_error_is_reported_without_sticking_processing(self):
        errors = []
        self.bus.subscribe("coordinator.error", errors.append)
        self.coordinator._active_app_snapshot_provider = lambda: (
            _ for _ in ()
        ).throw(RuntimeError("provider failed"))
        self.coordinator.start()
        self.coordinator.resume()
        self.coordinator.submit_action(self.proposal())
        self.coordinator._on_cognitive_tick(self.tick())
        self.ui_callbacks.pop(0)()
        self.assertEqual(len(errors), 1)
        self.assertEqual(errors[0].payload["stage"], "active_app_provider")
        self.assertEqual(errors[0].payload["error_type"], "RuntimeError")
        self.assertEqual(self.coordinator.queued_count, 1)
        self.coordinator._active_app_snapshot_provider = lambda: (
            self.active_app, self.active_epoch
        )
        self.coordinator._on_cognitive_tick(self.tick(2))
        self.ui_callbacks.pop(0)()
        self.assertEqual(len(self.calls), 1)


if __name__ == "__main__":
    unittest.main()
