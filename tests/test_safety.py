import threading
import time
import unittest

from core.safety import ActionProposal, SafetyGate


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
        decision = gate.evaluate(
            self.proposal(), active_app_id="pong"
        )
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

    def test_action_must_target_active_app(self):
        decision = self.gate.evaluate(
            self.proposal(payload={"x": 10, "y": 20}), "chess"
        )
        self.assertFalse(decision.allowed)
        self.assertEqual(decision.reason, "inactive_or_unknown_app")

    def test_unknown_active_app_is_rejected(self):
        decision = self.gate.evaluate(
            self.proposal(payload={"x": 10, "y": 20}), None
        )
        self.assertFalse(decision.allowed)

    def test_click_coordinates_must_be_inside_viewport(self):
        for x, y in ((-1, 0), (800, 0), (0, 600), (float("nan"), 1), (True, 1)):
            with self.subTest(x=x, y=y):
                decision = self.gate.evaluate(
                    self.proposal(payload={"x": x, "y": y}), "pong"
                )
                self.assertFalse(decision.allowed)
                self.assertEqual(
                    decision.reason, "coordinate_out_of_bounds_or_invalid"
                )

    def test_valid_actions_are_authorized(self):
        cases = (
            ("click", {"x": 0, "y": 599}),
            ("move", {"x": 799, "y": 599}),
            ("key_press", {"key": "space"}),
            ("key_release", {"key": "space"}),
            ("scroll", {"dx": 0, "dy": -120}),
            ("text_input", {"text": "hello"}),
        )
        for action_type, payload in cases:
            with self.subTest(action_type=action_type):
                decision = self.gate.evaluate(
                    self.proposal(action_type, payload), "pong"
                )
                self.assertTrue(decision.allowed, decision.reason)

    def test_invalid_action_payloads_are_rejected(self):
        cases = (
            ("click", {"x": 1, "y": 1, "button": "sideways"}),
            ("key_press", {"key": ""}),
            ("key_release", {"key": "x" * 33}),
            ("scroll", {"dx": 1001, "dy": 0}),
            ("scroll", {"dx": float("inf"), "dy": 0}),
            ("text_input", {"text": "x" * 4097}),
            ("text_input", {"text": 123}),
        )
        for action_type, payload in cases:
            with self.subTest(action_type=action_type, payload=payload):
                decision = self.gate.evaluate(
                    self.proposal(action_type, payload), "pong"
                )
                self.assertFalse(decision.allowed)

    def test_action_proposal_copies_payload(self):
        payload = {"x": 10, "y": 20, "meta": {"items": [1]}}
        proposal = self.proposal(payload=payload)
        payload["meta"]["items"].append(2)
        self.assertEqual(proposal.payload["meta"]["items"], [1])

    def test_execute_calls_executor_only_when_authorized(self):
        calls = []
        proposal = self.proposal(payload={"x": 10, "y": 20})
        decision, result = self.gate.execute(
            proposal, "pong", lambda action: calls.append(action.action_id) or "ok"
        )
        self.assertTrue(decision.allowed)
        self.assertEqual(decision.reason, "executed")
        self.assertEqual(result, "ok")
        self.assertEqual(calls, [proposal.action_id])

        self.gate.set_paused(True)
        decision, result = self.gate.execute(
            proposal, "pong", lambda action: calls.append("unexpected")
        )
        self.assertFalse(decision.allowed)
        self.assertIsNone(result)
        self.assertEqual(calls, [proposal.action_id])

    def test_pause_waits_for_current_atomic_execution(self):
        entered = threading.Event()
        release = threading.Event()
        execution_done = threading.Event()
        pause_done = threading.Event()
        proposal = self.proposal(payload={"x": 10, "y": 20})

        def executor(_action):
            entered.set()
            release.wait(1.0)
            execution_done.set()

        worker = threading.Thread(
            target=lambda: self.gate.execute(proposal, "pong", executor)
        )
        worker.start()
        self.assertTrue(entered.wait(1.0))

        pauser = threading.Thread(
            target=lambda: (self.gate.set_paused(True), pause_done.set())
        )
        pauser.start()
        time.sleep(0.02)
        self.assertFalse(pause_done.is_set())

        release.set()
        worker.join(1.0)
        pauser.join(1.0)
        self.assertTrue(execution_done.is_set())
        self.assertTrue(pause_done.is_set())
        self.assertTrue(self.gate.is_paused)

    def test_invalid_configuration_and_inputs(self):
        for viewport in ((0, 10), (10, -1), (10.5, 10), (True, 10), (10,)):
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

    def test_execute_requires_callable(self):
        with self.assertRaises(TypeError):
            self.gate.execute(
                self.proposal(payload={"x": 1, "y": 1}), "pong", None
            )


if __name__ == "__main__":
    unittest.main()
