import threading
import unittest

from core.action_runtime import ActionRuntime
from core.safety import ActionProposal, SafetyGate


class ActionRuntimeTests(unittest.TestCase):
    def setUp(self):
        self.gate = SafetyGate((640, 480))
        self.runtime = ActionRuntime(self.gate, max_queue_size=3)
        self.runtime.resume()

    def proposal(self, skill_id=None, app_id="pong"):
        return ActionProposal(
            app_id=app_id,
            action_type="click",
            payload={"x": 10, "y": 20},
            skill_id=skill_id,
        )

    def test_runtime_requires_safety_gate_and_valid_capacity(self):
        with self.assertRaises(TypeError):
            ActionRuntime(object())
        for size in (0, -1, True, 1.5):
            with self.subTest(size=size):
                with self.assertRaises(ValueError):
                    ActionRuntime(self.gate, size)

    def test_pause_clears_queue_and_cancels_active_skill(self):
        session = self.runtime.begin_skill("open_app")
        self.assertTrue(self.runtime.submit(self.proposal("open_app")))
        self.assertEqual(self.runtime.queued_count, 1)

        self.assertTrue(self.runtime.pause())
        self.assertTrue(session.cancelled)
        self.assertIsNone(self.runtime.active_skill_id)
        self.assertEqual(self.runtime.queued_count, 0)
        self.assertTrue(self.runtime.is_paused)

    def test_resume_does_not_restore_old_actions_or_skill(self):
        session = self.runtime.begin_skill("open_app")
        self.runtime.submit(self.proposal("open_app"))
        self.runtime.pause()
        self.runtime.resume()

        self.assertTrue(session.cancelled)
        self.assertEqual(self.runtime.queued_count, 0)
        self.assertIsNone(self.runtime.active_skill_id)
        self.assertIsNone(self.runtime.execute_next("pong", lambda _ctx: None))

    def test_submit_is_rejected_while_paused(self):
        self.runtime.pause()
        self.assertFalse(self.runtime.submit(self.proposal()))

    def test_skill_actions_require_matching_active_skill(self):
        self.assertFalse(self.runtime.submit(self.proposal("not_started")))
        self.runtime.begin_skill("navigation")
        self.assertFalse(self.runtime.submit(self.proposal("other_skill")))
        self.assertTrue(self.runtime.submit(self.proposal("navigation")))

    def test_only_one_skill_can_be_active(self):
        self.runtime.begin_skill("first")
        with self.assertRaises(RuntimeError):
            self.runtime.begin_skill("second")

    def test_cancel_skill_removes_only_its_queued_actions(self):
        session = self.runtime.begin_skill("skill_a")
        self.runtime.submit(self.proposal("skill_a"))
        self.runtime.submit(self.proposal())
        self.assertTrue(self.runtime.cancel_skill("skill_a"))
        self.assertTrue(session.cancelled)
        self.assertEqual(self.runtime.queued_count, 1)
        self.assertFalse(self.runtime.cancel_skill("skill_a"))

    def test_complete_skill_discards_remaining_skill_actions(self):
        session = self.runtime.begin_skill("skill_a")
        self.runtime.submit(self.proposal("skill_a"))
        self.runtime.submit(self.proposal())
        self.assertTrue(self.runtime.complete_skill("skill_a"))
        self.assertTrue(session.cancelled)
        self.assertEqual(self.runtime.queued_count, 1)
        self.assertIsNone(self.runtime.active_skill_id)

    def test_queue_capacity_is_enforced(self):
        for _ in range(3):
            self.assertTrue(self.runtime.submit(self.proposal()))
        self.assertFalse(self.runtime.submit(self.proposal()))
        self.assertEqual(self.runtime.queued_count, 3)

    def test_execute_next_runs_one_action(self):
        calls = []
        self.runtime.submit(self.proposal())
        self.runtime.submit(self.proposal())
        result = self.runtime.execute_next(
            "pong", lambda context: calls.append(context.proposal.action_id) or "ok"
        )
        self.assertTrue(result[0].allowed)
        self.assertEqual(result[1], "ok")
        self.assertEqual(len(calls), 1)
        self.assertEqual(self.runtime.queued_count, 1)

    def test_wrong_active_app_is_rejected_by_safety_gate(self):
        self.runtime.submit(self.proposal())
        decision, result = self.runtime.execute_next("chess", lambda _ctx: "bad")
        self.assertFalse(decision.allowed)
        self.assertIsNone(result)

    def test_off_during_running_skill_cancels_executor_context(self):
        session = self.runtime.begin_skill("long_skill")
        self.runtime.submit(self.proposal("long_skill"))
        entered = threading.Event()
        release = threading.Event()
        observed_cancel = threading.Event()
        output = []

        def executor(context):
            entered.set()
            release.wait(1.0)
            if context.cancelled:
                observed_cancel.set()
            context.raise_if_cancelled()
            return "unexpected"

        worker = threading.Thread(
            target=lambda: output.append(self.runtime.execute_next("pong", executor))
        )
        worker.start()
        self.assertTrue(entered.wait(1.0))
        self.runtime.pause()
        self.assertTrue(session.cancelled)
        release.set()
        worker.join(1.0)

        self.assertFalse(worker.is_alive())
        self.assertTrue(observed_cancel.is_set())
        self.assertFalse(output[0][0].allowed)
        self.assertEqual(output[0][0].reason, "cancelled_during_execution")

    def test_off_between_dequeue_and_execution_prevents_executor(self):
        self.runtime.submit(self.proposal())
        # Pausing before execute_next starts leaves no runnable queued work.
        self.runtime.pause()
        calls = []
        self.assertIsNone(
            self.runtime.execute_next("pong", lambda _ctx: calls.append(True))
        )
        self.assertEqual(calls, [])

    def test_begin_skill_rejects_blank_id_and_paused_state(self):
        for skill_id in ("", "  "):
            with self.subTest(skill_id=skill_id):
                with self.assertRaises(ValueError):
                    self.runtime.begin_skill(skill_id)
        self.runtime.pause()
        with self.assertRaises(RuntimeError):
            self.runtime.begin_skill("skill")


    def test_off_between_dequeue_and_gate_entry_cancels_stale_action(self):
        self.runtime.submit(self.proposal())
        gate_execute = self.gate.execute
        entered_gate = threading.Event()
        release_gate = threading.Event()
        executor_calls = []
        output = []

        def delayed_gate_entry(*args, **kwargs):
            entered_gate.set()
            release_gate.wait(1.0)
            return gate_execute(*args, **kwargs)

        self.gate.execute = delayed_gate_entry
        worker = threading.Thread(
            target=lambda: output.append(
                self.runtime.execute_next(
                    "pong", lambda _ctx: executor_calls.append(True)
                )
            )
        )
        worker.start()
        self.assertTrue(entered_gate.wait(1.0))

        self.runtime.pause()
        # The old execution is still unwinding; ON must not start a new epoch.
        self.assertFalse(self.runtime.resume())

        release_gate.set()
        worker.join(1.0)
        self.assertFalse(worker.is_alive())
        self.assertEqual(executor_calls, [])
        self.assertFalse(output[0][0].allowed)
        self.assertEqual(output[0][0].reason, "system_paused")

        self.assertTrue(self.runtime.resume())

    def test_cancel_skill_signals_already_running_skill_action(self):
        self.runtime.begin_skill("cancel_me")
        self.runtime.submit(self.proposal("cancel_me"))
        entered = threading.Event()
        release = threading.Event()
        output = []

        def executor(context):
            entered.set()
            release.wait(1.0)
            context.raise_if_cancelled()
            return "unexpected"

        worker = threading.Thread(
            target=lambda: output.append(self.runtime.execute_next("pong", executor))
        )
        worker.start()
        self.assertTrue(entered.wait(1.0))
        self.assertTrue(self.runtime.cancel_skill("cancel_me"))
        release.set()
        worker.join(1.0)

        self.assertFalse(worker.is_alive())
        self.assertFalse(output[0][0].allowed)
        self.assertEqual(output[0][0].reason, "cancelled_during_execution")


    def test_submit_snapshots_mutable_payload(self):
        proposal = self.proposal()
        self.assertTrue(self.runtime.submit(proposal))
        proposal.payload["x"] = 99
        seen = []
        self.runtime.execute_next(
            "pong", lambda context: seen.append(context.proposal.payload["x"])
        )
        self.assertEqual(seen, [10])


    def test_new_skill_waits_until_cancelled_skill_action_stops(self):
        self.runtime.begin_skill("old_skill")
        self.runtime.submit(self.proposal("old_skill"))
        entered = threading.Event()
        release = threading.Event()
        output = []

        def executor(context):
            entered.set()
            release.wait(1.0)
            context.raise_if_cancelled()

        worker = threading.Thread(
            target=lambda: output.append(self.runtime.execute_next("pong", executor))
        )
        worker.start()
        self.assertTrue(entered.wait(1.0))
        self.assertTrue(self.runtime.cancel_skill("old_skill"))
        with self.assertRaises(RuntimeError):
            self.runtime.begin_skill("new_skill")

        release.set()
        worker.join(1.0)
        self.assertFalse(worker.is_alive())
        self.runtime.begin_skill("new_skill")
        self.assertEqual(self.runtime.active_skill_id, "new_skill")

    def test_completing_skill_cancels_its_running_action(self):
        self.runtime.begin_skill("finish_me")
        self.runtime.submit(self.proposal("finish_me"))
        entered = threading.Event()
        release = threading.Event()
        output = []

        def executor(context):
            entered.set()
            release.wait(1.0)
            context.raise_if_cancelled()
            return "unexpected"

        worker = threading.Thread(
            target=lambda: output.append(self.runtime.execute_next("pong", executor))
        )
        worker.start()
        self.assertTrue(entered.wait(1.0))
        self.assertTrue(self.runtime.complete_skill("finish_me"))
        release.set()
        worker.join(1.0)

        self.assertFalse(worker.is_alive())
        self.assertFalse(output[0][0].allowed)
        self.assertEqual(output[0][0].reason, "cancelled_during_execution")


    def test_runtime_does_not_execute_two_actions_concurrently(self):
        self.runtime.submit(self.proposal())
        self.runtime.submit(self.proposal())
        entered = threading.Event()
        release = threading.Event()
        output = []

        def executor(_context):
            entered.set()
            release.wait(1.0)
            return "first"

        worker = threading.Thread(
            target=lambda: output.append(self.runtime.execute_next("pong", executor))
        )
        worker.start()
        self.assertTrue(entered.wait(1.0))

        second = self.runtime.execute_next("pong", lambda _ctx: "second")
        self.assertIsNone(second)
        self.assertEqual(self.runtime.queued_count, 1)

        release.set()
        worker.join(1.0)
        self.assertFalse(worker.is_alive())
        self.assertTrue(output[0][0].allowed)


    def test_runtime_resume_waits_for_direct_gate_execution(self):
        proposal = self.proposal()
        entered = threading.Event()
        release = threading.Event()
        output = []

        def executor(context):
            entered.set()
            release.wait(1.0)
            context.raise_if_cancelled()

        worker = threading.Thread(
            target=lambda: output.append(self.gate.execute(proposal, "pong", executor))
        )
        worker.start()
        self.assertTrue(entered.wait(1.0))

        self.runtime.pause()
        self.assertFalse(self.runtime.resume())
        self.assertTrue(self.runtime.is_paused)

        release.set()
        worker.join(1.0)
        self.assertFalse(worker.is_alive())
        self.assertEqual(self.gate.active_execution_count, 0)
        self.assertTrue(self.runtime.resume())
        self.assertFalse(self.runtime.is_paused)
        self.assertFalse(output[0][0].allowed)


    def test_runtime_requeues_action_when_direct_gate_execution_is_active(self):
        proposal = self.proposal()
        self.assertTrue(self.runtime.submit(proposal))

        entered = threading.Event()
        release = threading.Event()
        direct_result = []

        def direct_executor(_context):
            entered.set()
            release.wait(1.0)
            return "direct"

        worker = threading.Thread(
            target=lambda: direct_result.append(
                self.gate.execute(self.proposal(), "pong", direct_executor)
            )
        )
        worker.start()
        self.assertTrue(entered.wait(1.0))

        # Runtime detects the occupied gate before dequeuing or invoking an
        # executor. It does not emit repeated execution_in_progress results.
        decision = self.runtime.execute_next(
            "pong", lambda _context: self.fail("executor must not run")
        )
        self.assertIsNone(decision)
        self.assertEqual(self.runtime.queued_count, 1)

        release.set()
        worker.join(1.0)
        self.assertFalse(worker.is_alive())
        self.assertTrue(direct_result[0][0].allowed)

        decision, result = self.runtime.execute_next("pong", lambda _ctx: "queued")
        self.assertTrue(decision.allowed)
        self.assertEqual(result, "queued")
        self.assertEqual(self.runtime.queued_count, 0)


    def test_dequeued_action_reserves_capacity_until_busy_retry_is_resolved(self):
        for _ in range(3):
            self.assertTrue(self.runtime.submit(self.proposal()))

        gate_execute = self.gate.execute
        runtime_entered_gate = threading.Event()
        allow_runtime_gate = threading.Event()
        direct_entered = threading.Event()
        release_direct = threading.Event()
        direct_output = []
        runtime_output = []

        def delayed_runtime_gate(*args, **kwargs):
            runtime_entered_gate.set()
            allow_runtime_gate.wait(1.0)
            return gate_execute(*args, **kwargs)

        self.gate.execute = delayed_runtime_gate

        runtime_worker = threading.Thread(
            target=lambda: runtime_output.append(
                self.runtime.execute_next("pong", lambda _ctx: "must not run")
            )
        )
        runtime_worker.start()
        self.assertTrue(runtime_entered_gate.wait(1.0))

        # One item is dequeued, but its capacity remains reserved.
        self.assertEqual(self.runtime.queued_count, 2)
        self.assertFalse(self.runtime.submit(self.proposal()))

        def direct_executor(_context):
            direct_entered.set()
            release_direct.wait(1.0)
            return "direct"

        direct_worker = threading.Thread(
            target=lambda: direct_output.append(
                gate_execute(self.proposal(), "pong", direct_executor)
            )
        )
        direct_worker.start()
        self.assertTrue(direct_entered.wait(1.0))

        allow_runtime_gate.set()
        runtime_worker.join(1.0)
        self.assertFalse(runtime_worker.is_alive())
        self.assertEqual(runtime_output[0][0].reason, "execution_in_progress")
        # Reserved capacity guarantees the original proposal is restored.
        self.assertEqual(self.runtime.queued_count, 3)

        release_direct.set()
        direct_worker.join(1.0)
        self.assertFalse(direct_worker.is_alive())
        self.assertTrue(direct_output[0][0].allowed)

        self.gate.execute = gate_execute
        self.assertTrue(self.runtime.pause())
        self.assertEqual(self.runtime.queued_count, 0)
        self.assertEqual(self.runtime._reserved_queue_slots, 0)

    def test_runtime_returns_none_without_dequeue_when_gate_already_busy(self):
        entered = threading.Event()
        release = threading.Event()
        direct_output = []

        def direct_executor(_context):
            entered.set()
            release.wait(1.0)
            return "direct"

        direct_worker = threading.Thread(
            target=lambda: direct_output.append(
                self.gate.execute(self.proposal(), "pong", direct_executor)
            )
        )
        direct_worker.start()
        self.assertTrue(entered.wait(1.0))

        self.runtime.submit(self.proposal())
        calls = []
        self.assertIsNone(
            self.runtime.execute_next("pong", lambda _ctx: calls.append(True))
        )
        self.assertEqual(calls, [])
        self.assertEqual(self.runtime.queued_count, 1)

        release.set()
        direct_worker.join(1.0)
        self.assertFalse(direct_worker.is_alive())
        self.assertTrue(direct_output[0][0].allowed)

    def test_executor_failure_releases_runtime_and_allows_resume(self):
        self.runtime.submit(self.proposal())
        decision, result = self.runtime.execute_next(
            "pong", lambda _context: (_ for _ in ()).throw(RuntimeError("failure"))
        )
        self.assertFalse(decision.allowed)
        self.assertEqual(decision.reason, "execution_failed")
        self.assertIsNone(result)
        self.assertEqual(self.runtime.queued_count, 0)
        self.assertEqual(self.gate.active_execution_count, 0)

        self.runtime.pause()
        self.assertTrue(self.runtime.resume())

    def test_submit_rejects_non_proposal(self):
        with self.assertRaises(TypeError):
            self.runtime.submit(object())

    def test_execute_next_rejects_non_callable_executor_without_leaking_slot(self):
        self.runtime.submit(self.proposal())
        with self.assertRaises(TypeError):
            self.runtime.execute_next("pong", None)
        self.assertEqual(self.runtime.queued_count, 1)
        self.assertEqual(self.runtime._inflight_cancellations, {})
        self.assertEqual(self.runtime._reserved_queue_slots, 0)
        self.assertEqual(self.gate.active_execution_count, 0)

    def test_execute_next_returns_none_for_empty_queue(self):
        self.assertIsNone(self.runtime.execute_next("pong", lambda _ctx: None))


if __name__ == "__main__":
    unittest.main()
