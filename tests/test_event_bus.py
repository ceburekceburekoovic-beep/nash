import unittest

from core.event_bus import Event, EventBus


class EventBusTests(unittest.TestCase):
    def setUp(self):
        self.bus = EventBus()

    def test_subscribe_publish_and_unsubscribe(self):
        received = []
        handler = received.append

        self.bus.subscribe("user.message", handler)
        event = self.bus.emit("user.message", "test", {"text": "hello"})

        self.assertEqual(len(received), 1)
        self.assertEqual(received[0].event_id, event.event_id)
        self.assertTrue(self.bus.unsubscribe("user.message", handler))
        self.assertFalse(self.bus.unsubscribe("user.message", handler))

    def test_nested_payload_is_isolated_between_handlers(self):
        received = []

        def mutate(event):
            event.payload["data"]["items"].append("changed")

        def observe(event):
            received.append(event.payload["data"]["items"])

        self.bus.subscribe("test", mutate)
        self.bus.subscribe("test", observe)
        self.bus.emit("test", "unit-test", {"data": {"items": ["original"]}})

        self.assertEqual(received, [["original"]])

    def test_wildcard_handler_receives_events(self):
        received = []
        self.bus.subscribe("*", received.append)
        self.bus.emit("anything.happened", "unit-test")

        self.assertEqual(len(received), 1)
        self.assertEqual(received[0].type, "anything.happened")

    def test_handler_failure_does_not_stop_delivery(self):
        received = []
        errors = []

        def broken(_event):
            raise RuntimeError("expected test failure")

        self.bus.set_error_handler(lambda event, error: errors.append((event, error)))
        self.bus.subscribe("test", broken)
        self.bus.subscribe("test", received.append)
        self.bus.emit("test", "unit-test")

        self.assertEqual(len(received), 1)
        self.assertEqual(len(errors), 1)
        self.assertIsInstance(errors[0][1], RuntimeError)

    def test_subscription_changes_apply_to_next_publish(self):
        received = []

        def late_handler(event):
            received.append("late")

        def first_handler(event):
            received.append("first")
            self.bus.subscribe("test", late_handler)
            self.bus.unsubscribe("test", first_handler)

        self.bus.subscribe("test", first_handler)
        self.bus.emit("test", "unit-test")
        self.assertEqual(received, ["first"])

        self.bus.emit("test", "unit-test")
        self.assertEqual(received, ["first", "late"])

    def test_publish_rejects_non_event(self):
        with self.assertRaises(TypeError):
            self.bus.publish("not-an-event")

    def test_publish_rejects_invalid_event_fields(self):
        with self.assertRaises(ValueError):
            self.bus.publish(Event(type="", source="test"))

        with self.assertRaises(ValueError):
            self.bus.publish(Event(type="test", source=""))

    def test_emit_rejects_missing_fields(self):
        with self.assertRaises(ValueError):
            self.bus.emit("", "test")

        with self.assertRaises(ValueError):
            self.bus.emit("test", "")


if __name__ == "__main__":
    unittest.main()
