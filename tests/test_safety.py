import threading
import time
import unittest

from core.safety import (
    ActionCancelled,
    ActionProposal,
    ActionRejected,
    SafetyGate,
)


class SafetyGateTests(unittest.TestCase):
    def setUp(self):
        self.gate = SafetyGate((800, 600))
        self.gate.set_paused(False)

    def proposal(self, action_type="click", payload=None, app_id="pong"):
        return ActionProposal(
            app_id=app_id,
            action_type=action_type,
            payload={} if payload is None else payload,
        )

    def test_gate_starts_paused(self):
        gate = SafetyGate((800, 600))
        decision = gate.evaluate(self.proposal(), "pong")
        self.assertFalse(decision.allowed)
        self.assertEqual(decision.reason, "system_paused")

    def test_pause_blocks_actions_and_unpause_allows_them(self):
        proposal = self.proposal(payload={"x": 10, "y": 20})
        self.assertTrue(self.gate.evaluate(proposal, "pong").allowed)
        self.assertTrue(self.gate.set_paused(True))
        self.assertFalse(self.gate.evaluate(proposal, "pong").allowed)
        self.assertFalse(self.gate.set_paused(True))
        self.assertTrue(self.gate.set_paused(False))
        self.assertTrue(self.gate.evaluate(proposal, "pong").allowed)

    def test_proposal_rejects_bool_and_negative_epochs(self):
        for epoch in (True, False, -1, 1.5, "1"):
            with self.subTest(epoch=epoch):
                with self.assertRaises(ValueError):
                    ActionProposal("pong", "click", {"x": 1, "y": 1}, app_epoch=epoch)

    def test_epoch_is_checked_after_app_identity_and_before_payload(self):
        proposal = ActionProposal(
            "pong", "click", {"x": -1, "y": 1}, app_epoch=4
        )
        decision = self.gate.evaluate(
            proposal, "pong", active_app_epoch=5, enforce_app_epoch=True
        )
        self.assertEqual(decision.reason, "stale_epoch")
        self.assertEqual(decision.code, "stale_epoch")

        mismatch = self.gate.evaluate(
            proposal, "chess", active_app_epoch=5, enforce_app_epoch=True
        )
        self.assertEqual(mismatch.code, "app_mismatch")

    def test_enabled_epoch_control_rejects_missing_or_invalid_epoch(self):
        proposal = self.proposal(payload={"x": 1, "y": 1})
        for active_epoch in (None, True, -1, 1.5):
            with self.subTest(active_epoch=active_epoch):
                decision = self.gate.evaluate(
                    proposal,
                    "pong",
                    active_app_epoch=active_epoch,
                    enforce_app_epoch=True,
                )
                self.assertEqual(decision.code, "stale_epoch")

        # Supplying an active epoch enables enforcement even when the
        # explicit compatibility flag is omitted.
        decision = self.gate.evaluate(
            proposal, "pong", active_app_epoch=3
        )
        self.assertEqual(decision.code, "stale_epoch")

    def test_action_must_target_active_app(self):
        decision = self.gate.evaluate(self.proposal(payload={"x": 10, "y": 20}), "chess")
        self.assertFalse(decision.allowed)
        self.assertEqual(decision.reason, "app_mismatch")

    def test_unknown_and_blank_active_app_are_rejected(self):
        for active in (None, "", "   "):
            with self.subTest(active=active):
                decision = self.gate.evaluate(
                    self.proposal(payload={"x": 10, "y": 20}), active
                )
                self.assertFalse(decision.allowed)

    def test_click_coordinates_must_be_integer_pixels_in_viewport(self):
        for x, y in (
            (-1, 0), (800, 0), (0, 600), (1.5, 1),
            (float("nan"), 1), (float("inf"), 1), (True, 1),
        ):
            with self.subTest(x=x, y=y):
                decision = self.gate.evaluate(
                    self.proposal(payload={"x": x, "y": y}), "pong"
                )
                self.assertFalse(decision.allowed)

    def test_valid_actions_are_authorized(self):
        cases = (
            ("click", {"x": 0, "y": 599}),
            ("move", {"x": 799, "y": 599}),
            ("mouse_move", {"x": 799, "y": 599}),
            ("mouse_down", {"x": 10, "y": 20, "button": "left"}),
            ("mouse_up", {"x": 10, "y": 20, "button": "right"}),
            ("mouse_click", {"x": 10, "y": 20, "button": "middle"}),
            ("key_press", {"key": "space"}),
            ("key_release", {"key": "space"}),
            ("scroll", {"dx": 0, "dy": -120}),
            ("text_input", {"text": "hello"}),
            ("app_action", {"command": "play"}),
        )
        for action_type, payload in cases:
            with self.subTest(action_type=action_type):
                decision = self.gate.evaluate(
                    self.proposal(action_type, payload), "pong"
                )
                self.assertTrue(decision.allowed, decision.reason)

    def test_invalid_payloads_are_rejected(self):
        cases = (
            ("click", {"x": 1, "y": 1, "button": "sideways"}),
            ("mouse_down", {"x": 1, "y": 1, "button": "sideways"}),
            ("mouse_up", {"x": 1, "y": 1, "button": "sideways"}),
            ("mouse_click", {"x": 1, "y": 1, "button": "sideways"}),
            ("mouse_down", {"x": 1, "y": 1, "button": True}),
            ("mouse_up", {"x": 1, "y": 1, "button": None}),
            ("mouse_down", {"x": 1, "y": 1, "button": 7}),
            ("mouse_click", {"x": 1, "y": 1, "button": []}),
            ("key_press", {"key": ""}),
            ("key_release", {"key": "x" * 33}),
            ("scroll", {"dx": 1001, "dy": 0}),
            ("scroll", {"dx": float("inf"), "dy": 0}),
            ("scroll", {"dx": float("nan"), "dy": 0}),
            ("scroll", {"dx": True, "dy": 0}),
            ("scroll", {"dx": 0}),
            ("text_input", {"text": "x" * 4097}),
            ("text_input", {"text": 123}),
            ("app_action", {"command": ""}),
            ("app_action", {"command": " "}),
            ("app_action", {"command": "x" * 65}),
            ("app_action", {"command": 123}),
        )
        for action_type, payload in cases:
            with self.subTest(action_type=action_type, payload=payload):
                decision = self.gate.evaluate(
                    self.proposal(action_type, payload), "pong"
                )
                self.assertFalse(decision.allowed)

    def test_click_mouse_buttons(self):
        for button in ("left", "middle", "right"):
            decision = self.gate.evaluate(
                self.proposal(payload={"x": 1, "y": 1, "button": button}), "pong"
            )
            self.assertTrue(decision.allowed)
        decision = self.gate.evaluate(
            self.proposal(payload={"x": 1, "y": 1, "button": "extra"}), "pong"
        )
        self.assertFalse(decision.allowed)

    def test_proposal_copies_payload_at_construction(self):
        payload = {"x": 10, "y": 20, "meta": {"items": [1]}}
        proposal = self.proposal(payload=payload)
        payload["meta"]["items"].append(2)
        self.assertEqual(proposal.payload["meta"]["items"], [1])

    def test_execute_calls_executor_only_when_authorized(self):
        calls = []
        proposal = self.proposal(payload={"x": 10, "y": 20})
        decision, result = self.gate.execute(
            proposal, "pong", lambda context: calls.append(context.proposal.action_id) or "ok"
        )
        self.assertTrue(decision.allowed)
        self.assertEqual(decision.reason, "executed")
        self.assertEqual(result, "ok")
        self.assertEqual(calls, [proposal.action_id])

        self.gate.set_paused(True)
        decision, result = self.gate.execute(
            proposal, "pong", lambda context: calls.append("unexpected")
        )
        self.assertFalse(decision.allowed)
        self.assertIsNone(result)
        self.assertEqual(calls, [proposal.action_id])

    def test_off_does_not_wait_for_blocked_executor_and_signals_cancellation(self):
        entered = threading.Event()
        release = threading.Event()
        finished = threading.Event()
        observed_cancel = threading.Event()
        proposal = self.proposal(payload={"x": 10, "y": 20})

        def executor(context):
            entered.set()
            while not release.is_set():
                if context.cancelled:
                    observed_cancel.set()
                    break
                time.sleep(0.005)
            finished.set()

        worker = threading.Thread(
            target=lambda: self.gate.execute(proposal, "pong", executor)
        )
        worker.start()
        self.assertTrue(entered.wait(1.0))

        started = time.monotonic()
        self.gate.set_paused(True)
        pause_duration = time.monotonic() - started

        self.assertLess(pause_duration, 0.1)
        self.assertTrue(observed_cancel.wait(1.0))
        self.assertTrue(finished.wait(1.0))
        worker.join(1.0)
        self.assertFalse(worker.is_alive())

    def test_cancelled_execution_is_not_reported_as_success(self):
        proposal = self.proposal(payload={"x": 10, "y": 20})
        entered = threading.Event()
        release = threading.Event()
        result_box = []

        def executor(context):
            entered.set()
            release.wait(1.0)
            context.raise_if_cancelled()
            return "should not happen"

        worker = threading.Thread(
            target=lambda: result_box.append(
                self.gate.execute(proposal, "pong", executor)
            )
        )
        worker.start()
        self.assertTrue(entered.wait(1.0))
        self.gate.set_paused(True)
        release.set()
        worker.join(1.0)
        self.assertFalse(worker.is_alive())
        self.assertFalse(result_box[0][0].allowed)
        self.assertEqual(result_box[0][0].reason, "cancelled_during_execution")

    def test_executor_exception_becomes_failed_decision_and_gate_recovers(self):
        proposal = self.proposal(payload={"x": 10, "y": 20})

        def broken(_context):
            raise RuntimeError("test failure")

        decision, result = self.gate.execute(proposal, "pong", broken)
        self.assertFalse(decision.allowed)
        self.assertEqual(decision.reason, "execution_failed")
        self.assertIsNone(result)
        self.assertFalse(self.gate.is_paused)

        decision, result = self.gate.execute(
            proposal, "pong", lambda _context: "ok"
        )
        self.assertTrue(decision.allowed)
        self.assertEqual(result, "ok")

    def test_action_rejected_is_reported_as_application_rejection(self):
        proposal = self.proposal("app_action", {"command": "play"}, "tic_tac_toe")

        def reject(_context):
            raise ActionRejected("stale move", code="cell_occupied")

        decision, result = self.gate.execute(proposal, "tic_tac_toe", reject)
        self.assertFalse(decision.allowed)
        self.assertEqual(decision.reason, "application_action_rejected")
        self.assertEqual(decision.code, "cell_occupied")
        self.assertIsNone(decision.error_type)
        self.assertIsNone(result)
        self.assertEqual(self.gate.active_execution_count, 0)

    def test_execution_exception_releases_active_registration(self):
        proposal = self.proposal(payload={"x": 10, "y": 20})
        self.gate.execute(
            proposal, "pong", lambda _context: (_ for _ in ()).throw(RuntimeError())
        )
        self.assertEqual(self.gate._active_executions, {})


    def test_direct_execution_is_tracked_and_blocks_resume(self):
        proposal = self.proposal(payload={"x": 10, "y": 20})
        entered = threading.Event()
        release = threading.Event()
        result = []

        def executor(context):
            entered.set()
            release.wait(1.0)
            context.raise_if_cancelled()
            return "unexpected"

        worker = threading.Thread(
            target=lambda: result.append(self.gate.execute(proposal, "pong", executor))
        )
        worker.start()
        self.assertTrue(entered.wait(1.0))
        self.assertEqual(self.gate.active_execution_count, 1)

        self.assertTrue(self.gate.set_paused(True))
        # A direct SafetyGate caller must not bypass the active-execution fence.
        self.assertFalse(self.gate.set_paused(False))
        self.assertTrue(self.gate.is_paused)

        release.set()
        worker.join(1.0)
        self.assertFalse(worker.is_alive())
        self.assertEqual(self.gate.active_execution_count, 0)
        self.assertFalse(result[0][0].allowed)
        self.assertEqual(result[0][0].reason, "cancelled_during_execution")

        self.assertTrue(self.gate.set_paused(False))
        self.assertFalse(self.gate.is_paused)


    def test_gate_rejects_concurrent_executor(self):
        proposal = self.proposal(payload={"x": 10, "y": 20})
        entered = threading.Event()
        release = threading.Event()
        first_result = []

        def blocking_executor(_context):
            entered.set()
            release.wait(1.0)
            return "first"

        worker = threading.Thread(
            target=lambda: first_result.append(
                self.gate.execute(proposal, "pong", blocking_executor)
            )
        )
        worker.start()
        self.assertTrue(entered.wait(1.0))

        second_decision, second_result = self.gate.execute(
            proposal, "pong", lambda _context: "second"
        )
        self.assertFalse(second_decision.allowed)
        self.assertEqual(second_decision.reason, "execution_in_progress")
        self.assertIsNone(second_result)

        release.set()
        worker.join(1.0)
        self.assertFalse(worker.is_alive())
        self.assertTrue(first_result[0][0].allowed)
        self.assertEqual(self.gate.active_execution_count, 0)

    def test_active_execution_count_returns_to_zero_after_executor_error(self):
        proposal = self.proposal(payload={"x": 10, "y": 20})
        decision, result = self.gate.execute(
            proposal, "pong", lambda _context: (_ for _ in ()).throw(RuntimeError())
        )
        self.assertFalse(decision.allowed)
        self.assertEqual(decision.reason, "execution_failed")
        self.assertIsNone(result)
        self.assertEqual(self.gate.active_execution_count, 0)


    def test_execute_rejects_invalid_external_cancellation_sources(self):
        with self.assertRaises(TypeError):
            self.gate.execute(
                self.proposal(), "pong", lambda _context: None,
                external_cancel_events=None,
            )
        with self.assertRaises(TypeError):
            self.gate.execute(
                self.proposal(), "pong", lambda _context: None,
                external_cancel_events=(object(),),
            )
        self.assertEqual(self.gate.active_execution_count, 0)

    def test_execute_rejects_non_proposal(self):
        with self.assertRaises(TypeError):
            self.gate.execute(object(), "pong", lambda _context: None)

    def test_execute_requires_callable(self):
        with self.assertRaises(TypeError):
            self.gate.execute(
                self.proposal(payload={"x": 1, "y": 1}), "pong", None
            )

    def test_invalid_configuration_and_inputs(self):
        for viewport in (
            (0, 10), (10, -1), (10.5, 10), (True, 10), (10,),
        ):
            with self.subTest(viewport=viewport):
                with self.assertRaises(ValueError):
                    SafetyGate(viewport)
        with self.assertRaises(TypeError):
            self.gate.set_paused(1)
        with self.assertRaises(ValueError):
            ActionProposal(app_id="", action_type="click")
        with self.assertRaises(ValueError):
            ActionProposal(app_id="pong", action_type="launch_process")
        with self.assertRaises(TypeError):
            ActionProposal(app_id="pong", action_type="click", payload=[])



    def test_virtual_keyboard_actions_accept_supported_keys(self):
        from input.keyboard_contract import SUPPORTED_KEYS

        cases = (
            *(("key_down", {"key": key}) for key in SUPPORTED_KEYS),
            *(("key_up", {"key": key}) for key in SUPPORTED_KEYS),
            ("release_all_keys", {}),
        )
        for action_type, payload in cases:
            with self.subTest(action_type=action_type, payload=payload):
                decision = self.gate.evaluate(
                    self.proposal(action_type, payload), "pong"
                )
                self.assertTrue(decision.allowed, decision.reason)

    def test_virtual_keyboard_actions_reject_invalid_keys_and_extra_fields(self):
        invalid_keys = (
            True, False, 0, 1, 1.5, None, [], {}, "", " ", "\\t",
            "A", "CTRL", "ctrl+c", "shift+a", "insert", "caps_lock",
        )
        for action_type in ("key_down", "key_up"):
            for key in invalid_keys:
                with self.subTest(action_type=action_type, key=key):
                    decision = self.gate.evaluate(
                        self.proposal(action_type, {"key": key}), "pong"
                    )
                    self.assertFalse(decision.allowed)
            for payload in (
                {}, {"key": "a", "extra": 1}, {"extra": 1},
            ):
                with self.subTest(action_type=action_type, payload=payload):
                    decision = self.gate.evaluate(
                        self.proposal(action_type, payload), "pong"
                    )
                    self.assertFalse(decision.allowed)

    def test_release_all_keys_requires_exactly_empty_dictionary(self):
        decision = self.gate.evaluate(
            self.proposal("release_all_keys", {}), "pong"
        )
        self.assertTrue(decision.allowed, decision.reason)

        for payload in ({"key": "a"}, {"extra": 1}, {"keys": []}):
            with self.subTest(payload=payload):
                decision = self.gate.evaluate(
                    self.proposal("release_all_keys", payload), "pong"
                )
                self.assertFalse(decision.allowed)
                self.assertEqual(decision.code, "invalid_keyboard_payload")

        with self.assertRaises(TypeError):
            ActionProposal("pong", "release_all_keys", None)

    def test_virtual_keyboard_actions_remain_subject_to_off_app_and_epoch_gates(self):
        proposal = ActionProposal(
            "pong", "key_down", {"key": "w"}, app_epoch=7
        )
        self.gate.set_paused(True)
        paused = self.gate.evaluate(
            proposal, "pong", active_app_epoch=7, enforce_app_epoch=True
        )
        self.assertEqual(paused.code, "paused")

        self.gate.set_paused(False)
        mismatch = self.gate.evaluate(
            proposal, "chess", active_app_epoch=7, enforce_app_epoch=True
        )
        self.assertEqual(mismatch.code, "app_mismatch")

        stale = self.gate.evaluate(
            proposal, "pong", active_app_epoch=8, enforce_app_epoch=True
        )
        self.assertEqual(stale.code, "stale_epoch")
\n\nif __name__ == "__main__":
    unittest.main()
