import unittest

from input.virtual_keyboard import (
    MODIFIERS,
    ORDINARY_KEYS,
    SUPPORTED_KEYS,
    VirtualKeyboardError,
    VirtualKeyboardState,
)


class VirtualKeyboardStateTests(unittest.TestCase):
    def setUp(self):
        self.keyboard = VirtualKeyboardState()

    def test_initial_state_is_empty(self):
        self.assertEqual(self.keyboard.pressed_keys, frozenset())
        self.assertEqual(self.keyboard.pressed_modifiers, frozenset())
        self.assertEqual(self.keyboard.release_all_keys(), ())

    def test_all_declared_keys_are_supported(self):
        self.assertEqual(
            SUPPORTED_KEYS,
            frozenset((*ORDINARY_KEYS, *MODIFIERS)),
        )
        for key in SUPPORTED_KEYS:
            with self.subTest(key=key):
                self.assertEqual(self.keyboard.key_down(key), key)
                self.assertEqual(self.keyboard.key_up(key), key)

    def test_invalid_key_values_have_invalid_key_code(self):
        for key in (True, False, None, 1, "", " ", "\t", "\n"):
            with self.subTest(key=key):
                with self.assertRaises(VirtualKeyboardError) as raised:
                    self.keyboard.key_down(key)
                self.assertEqual(raised.exception.code, "invalid_key")
                self.assertEqual(self.keyboard.pressed_keys, frozenset())
                self.assertEqual(self.keyboard.pressed_modifiers, frozenset())


    def test_invalid_key_values_have_invalid_key_code_on_key_up(self):
        for key in (True, False, None, 1, "", " ", "\\t", "\\n"):
            with self.subTest(key=key):
                with self.assertRaises(VirtualKeyboardError) as raised:
                    self.keyboard.key_up(key)
                self.assertEqual(raised.exception.code, "invalid_key")
                self.assertEqual(self.keyboard.pressed_keys, frozenset())
                self.assertEqual(self.keyboard.pressed_modifiers, frozenset())

    def test_unknown_and_noncanonical_strings_are_unsupported(self):
        for key in ("A", "LEFT", "insert", "caps_lock", " a ", "Shift+a"):
            with self.subTest(key=key):
                with self.assertRaises(VirtualKeyboardError) as raised:
                    self.keyboard.key_down(key)
                self.assertEqual(raised.exception.code, "unsupported_key")

    def test_modifiers_and_ordinary_keys_are_stored_separately(self):
        self.keyboard.key_down("shift")
        self.keyboard.key_down("w")

        self.assertEqual(self.keyboard.pressed_keys, frozenset({"w"}))
        self.assertEqual(
            self.keyboard.pressed_modifiers, frozenset({"shift"})
        )

        self.keyboard.key_up("w")
        self.assertEqual(self.keyboard.pressed_keys, frozenset())
        self.assertEqual(
            self.keyboard.pressed_modifiers, frozenset({"shift"})
        )

    def test_repeated_key_down_is_idempotent(self):
        self.keyboard.key_down("w")
        self.keyboard.key_down("w")
        self.assertEqual(self.keyboard.pressed_keys, frozenset({"w"}))

    def test_repeated_modifier_down_is_idempotent(self):
        self.keyboard.key_down("ctrl")
        self.keyboard.key_down("ctrl")
        self.assertEqual(
            self.keyboard.pressed_modifiers, frozenset({"ctrl"})
        )

    def test_orphan_key_up_is_idempotent(self):
        self.assertEqual(self.keyboard.key_up("w"), "w")
        self.assertEqual(self.keyboard.pressed_keys, frozenset())

    def test_orphan_modifier_up_is_idempotent(self):
        self.assertEqual(self.keyboard.key_up("alt"), "alt")
        self.assertEqual(self.keyboard.pressed_modifiers, frozenset())

    def test_state_properties_are_immutable_snapshots(self):
        self.keyboard.key_down("w")
        self.keyboard.key_down("shift")

        keys = self.keyboard.pressed_keys
        modifiers = self.keyboard.pressed_modifiers
        with self.assertRaises(AttributeError):
            keys.add("a")
        with self.assertRaises(AttributeError):
            modifiers.add("ctrl")

        self.keyboard.key_up("w")
        self.assertEqual(keys, frozenset({"w"}))
        self.assertEqual(self.keyboard.pressed_keys, frozenset())

    def test_release_all_keys_uses_stable_order_and_is_idempotent(self):
        # Deliberately press in an order different from the release order.
        for key in ("alt", "z", "shift", "enter", "a", "ctrl", "0", "w"):
            self.keyboard.key_down(key)

        expected = tuple(
            key for key in ORDINARY_KEYS if key in {"z", "enter", "a", "0", "w"}
        ) + ("shift", "ctrl", "alt")

        self.assertEqual(self.keyboard.release_all_keys(), expected)
        self.assertEqual(self.keyboard.pressed_keys, frozenset())
        self.assertEqual(self.keyboard.pressed_modifiers, frozenset())
        self.assertEqual(self.keyboard.release_all_keys(), ())

    def test_release_all_keys_handles_only_modifiers(self):
        self.keyboard.key_down("alt")
        self.keyboard.key_down("shift")
        self.assertEqual(
            self.keyboard.release_all_keys(), ("shift", "alt")
        )

    def test_release_all_keys_handles_only_ordinary_keys(self):
        self.keyboard.key_down("right")
        self.keyboard.key_down("a")
        self.assertEqual(
            self.keyboard.release_all_keys(),
            tuple(key for key in ORDINARY_KEYS if key in {"right", "a"}),
        )


if __name__ == "__main__":
    unittest.main()
