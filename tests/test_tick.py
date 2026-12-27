import threading
import time
import unittest
from unittest.mock import patch

from core.event_bus import EventBus
from core.tick import CognitiveTick
import core.tick as tick_module


class CognitiveTickTests(unittest.TestCase):
    def setUp(self):
        self.bus = EventBus()

    def wait_for_count(self, received, count, timeout=1.0):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if len(received) >= count:
                return True
            time.sleep(0.002)
        return len(received) >= count

    def test_start_emits_ticks_and_stop_joins_worker(self):
        received = []
        self.bus.subscribe("cognitive.tick", received.append)
        clock = CognitiveTick(self.bus, interval_seconds=0.03)

        self.assertTrue(clock.start())
        self.assertTrue(self.wait_for_count(received, 2))
        self.assertTrue(clock.stop(timeout=1.0))
        count_after_stop = len(received)
        time.sleep(0.06)

        self.assertEqual(len(received), count_after_stop)
        self.assertFalse(clock.is_running)
        self.assertGreaterEqual(clock.tick_index, 2)

    def test_start_is_idempotent_while_running(self):
        clock = CognitiveTick(self.bus, interval_seconds=0.05)
        self.assertTrue(clock.start())
        try:
            self.assertFalse(clock.start())
        finally:
            self.assertTrue(clock.stop(timeout=1.0))

    def test_clock_can_restart(self):
        received = []
        self.bus.subscribe("cognitive.tick", received.append)
        clock = CognitiveTick(self.bus, interval_seconds=0.02)

        self.assertTrue(clock.start())
        self.assertTrue(self.wait_for_count(received, 1))
        self.assertTrue(clock.stop(timeout=1.0))

        first_run_count = len(received)
        self.assertTrue(clock.start())
        self.assertTrue(self.wait_for_count(received, first_run_count + 1))
        self.assertTrue(clock.stop(timeout=1.0))
        self.assertGreaterEqual(clock.tick_index, 2)

    def test_tick_payload_contains_timing_fields(self):
        received = []
        self.bus.subscribe("cognitive.tick", received.append)
        clock = CognitiveTick(self.bus, interval_seconds=0.02)

        clock.start()
        self.assertTrue(self.wait_for_count(received, 1))
        clock.stop(timeout=1.0)

        payload = received[0].payload
        self.assertEqual(received[0].type, "cognitive.tick")
        self.assertEqual(received[0].source, "cognitive_tick")
        self.assertEqual(payload["tick_index"], 1)
        self.assertGreater(payload["dt_seconds"], 0)
        self.assertGreaterEqual(payload["drift_seconds"], 0)
        self.assertGreaterEqual(payload["missed_intervals"], 0)
        self.assertLessEqual(payload["scheduled_at"], payload["emitted_at"])

    def test_stop_from_worker_thread_does_not_self_join(self):
        clock = CognitiveTick(self.bus, interval_seconds=0.02)
        stopped_from_handler = threading.Event()

        def stop_on_tick(_event):
            clock.stop()
            stopped_from_handler.set()

        self.bus.subscribe("cognitive.tick", stop_on_tick)
        clock.start()

        self.assertTrue(stopped_from_handler.wait(1.0))
        self.assertTrue(clock.stop(timeout=1.0))
        self.assertFalse(clock.is_running)

    def test_no_busy_loop_between_ticks(self):
        received = []
        self.bus.subscribe("cognitive.tick", received.append)
        clock = CognitiveTick(self.bus, interval_seconds=0.08)

        clock.start()
        self.assertTrue(self.wait_for_count(received, 2, timeout=1.0))
        clock.stop(timeout=1.0)

        self.assertLessEqual(len(received), 3)

    def test_slow_subscriber_does_not_cause_catch_up_burst(self):
        received = []

        def slow_handler(event):
            received.append(event)
            if len(received) == 1:
                time.sleep(0.11)

        self.bus.subscribe("cognitive.tick", slow_handler)
        clock = CognitiveTick(self.bus, interval_seconds=0.03)
        clock.start()
        self.assertTrue(self.wait_for_count(received, 2, timeout=1.0))
        clock.stop(timeout=1.0)

        # The second tick must wait for the next future deadline instead of
        # firing immediately after the slow first subscriber returns.
        self.assertGreater(
            received[1].payload["emitted_at"] - received[0].payload["emitted_at"],
            0.10,
        )

    def test_concurrent_stop_cannot_be_lost_during_start(self):
        start_entered = threading.Event()
        allow_start = threading.Event()
        real_thread = threading.Thread

        class DelayedStartThread(real_thread):
            def start(self):
                start_entered.set()
                if not allow_start.wait(1.0):
                    raise RuntimeError("test did not release delayed start")
                super().start()

        clock = CognitiveTick(self.bus, interval_seconds=0.2)
        start_result = []
        stop_result = []

        with patch.object(tick_module, "Thread", DelayedStartThread):
            starter = real_thread(target=lambda: start_result.append(clock.start()))
            starter.start()
            self.assertTrue(start_entered.wait(1.0))

            stopper = real_thread(
                target=lambda: stop_result.append(clock.stop(timeout=1.0))
            )
            stopper.start()
            allow_start.set()

            starter.join(1.0)
            stopper.join(1.5)

        self.assertFalse(starter.is_alive())
        self.assertFalse(stopper.is_alive())
        self.assertEqual(start_result, [True])
        self.assertEqual(stop_result, [True])
        self.assertFalse(clock.is_running)

    def test_invalid_interval_is_rejected(self):
        for value in (0, -0.1, float("nan"), float("inf"), -float("inf")):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    CognitiveTick(self.bus, interval_seconds=value)

    def test_import_does_not_start_a_worker(self):
        # Constructing the clock is inert; only start() creates a thread.
        clock = CognitiveTick(self.bus, interval_seconds=0.02)
        self.assertFalse(clock.is_running)
        self.assertEqual(clock.tick_index, 0)


if __name__ == "__main__":
    unittest.main()
