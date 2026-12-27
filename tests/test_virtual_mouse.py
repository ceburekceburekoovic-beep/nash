import unittest

from input.virtual_mouse import (
    VirtualMouseError,
    VirtualMouseState,
    project_workspace_to_widget,
)


class VirtualMouseStateTests(unittest.TestCase):
    def setUp(self):
        self.mouse = VirtualMouseState()

    def test_initial_state_is_empty(self):
        self.assertIsNone(self.mouse.cursor_pos)
        self.assertEqual(self.mouse.pressed_buttons, frozenset())

    def test_move_updates_cursor_without_pressing_buttons(self):
        self.assertEqual(self.mouse.move_to(120, 240), (120, 240))
        self.assertEqual(self.mouse.cursor_pos, (120, 240))
        self.assertEqual(self.mouse.pressed_buttons, frozenset())

    def test_move_rejects_negative_and_upper_boundary_coordinates(self):
        for point in ((-1, 0), (0, -1), (1280, 0), (0, 720)):
            with self.subTest(point=point):
                with self.assertRaises(VirtualMouseError):
                    self.mouse.move_to(*point)

    def test_move_rejects_bool_float_none_and_string_coordinates(self):
        invalid_values = (True, False, 1.0, None, "1")
        for value in invalid_values:
            with self.subTest(value=value):
                with self.assertRaises(VirtualMouseError) as raised:
                    self.mouse.move_to(value, 0)
                self.assertEqual(raised.exception.code, "invalid_coordinate")

    def test_move_rejects_invalid_y_type(self):
        with self.assertRaises(VirtualMouseError) as raised:
            self.mouse.move_to(0, 1.5)
        self.assertEqual(raised.exception.code, "invalid_coordinate")

    def test_move_accepts_all_four_valid_workspace_corners(self):
        for point in ((0, 0), (1279, 0), (0, 719), (1279, 719)):
            with self.subTest(point=point):
                self.assertEqual(self.mouse.move_to(*point), point)

    def test_down_then_up_updates_cursor_and_pressed_state(self):
        self.mouse.move_to(10, 20)
        self.assertEqual(self.mouse.button_down(30, 40, "left"), (30, 40))
        self.assertEqual(self.mouse.cursor_pos, (30, 40))
        self.assertEqual(self.mouse.pressed_buttons, frozenset({"left"}))

        self.assertEqual(self.mouse.button_up(50, 60, "left"), (50, 60))
        self.assertEqual(self.mouse.cursor_pos, (50, 60))
        self.assertEqual(self.mouse.pressed_buttons, frozenset())

    def test_all_supported_buttons_can_be_held(self):
        for button in ("left", "middle", "right"):
            self.mouse.button_down(1, 2, button)
        self.assertEqual(
            self.mouse.pressed_buttons, frozenset({"left", "middle", "right"})
        )

    def test_duplicate_down_is_rejected_without_changing_state(self):
        self.mouse.button_down(10, 20, "left")
        with self.assertRaises(VirtualMouseError) as raised:
            self.mouse.button_down(30, 40, "left")
        self.assertEqual(raised.exception.code, "button_already_pressed")
        self.assertEqual(self.mouse.cursor_pos, (10, 20))
        self.assertEqual(self.mouse.pressed_buttons, frozenset({"left"}))

    def test_orphan_up_is_rejected_without_changing_state(self):
        with self.assertRaises(VirtualMouseError) as raised:
            self.mouse.button_up(30, 40, "right")
        self.assertEqual(raised.exception.code, "button_not_pressed")
        self.assertIsNone(self.mouse.cursor_pos)
        self.assertEqual(self.mouse.pressed_buttons, frozenset())

    def test_invalid_button_is_rejected_by_down_and_up(self):
        for operation in (self.mouse.button_down, self.mouse.button_up):
            for button in ("", "LEFT", "wheel", None, True):
                with self.subTest(operation=operation.__name__, button=button):
                    with self.assertRaises(VirtualMouseError) as raised:
                        operation(1, 2, button)
                    self.assertEqual(raised.exception.code, "invalid_mouse_button")

    def test_down_and_up_reject_invalid_coordinates_without_state_change(self):
        for operation in (self.mouse.button_down, self.mouse.button_up):
            for point, expected_code in (
                ((True, 1), "invalid_coordinate"),
                ((1.5, 1), "invalid_coordinate"),
                ((-1, 1), "out_of_bounds"),
                ((1280, 1), "out_of_bounds"),
            ):
                with self.subTest(operation=operation.__name__, point=point):
                    with self.assertRaises(VirtualMouseError) as raised:
                        operation(*point, "left")
                    self.assertEqual(raised.exception.code, expected_code)
                    self.assertIsNone(self.mouse.cursor_pos)
                    self.assertEqual(self.mouse.pressed_buttons, frozenset())

    def test_release_all_buttons_is_deterministic_and_idempotent(self):
        self.mouse.button_down(1, 2, "right")
        self.mouse.button_down(1, 2, "left")
        self.mouse.button_down(1, 2, "middle")

        self.assertEqual(
            self.mouse.release_all_buttons(), ("left", "middle", "right")
        )
        self.assertEqual(self.mouse.pressed_buttons, frozenset())
        self.assertEqual(self.mouse.release_all_buttons(), ())
        self.assertEqual(self.mouse.cursor_pos, (1, 2))

    def test_release_all_does_not_change_cursor_when_nothing_is_pressed(self):
        self.mouse.move_to(1279, 719)
        self.assertEqual(self.mouse.release_all_buttons(), ())
        self.assertEqual(self.mouse.cursor_pos, (1279, 719))


class WorkspaceProjectionTests(unittest.TestCase):
    def test_default_16_by_9_projection_is_identity(self):
        for point in ((0, 0), (640, 360), (1279, 719)):
            with self.subTest(point=point):
                result = project_workspace_to_widget(
                    *point, (0, 0, 1280, 720)
                )
                self.assertTrue(result.inside)
                self.assertEqual((result.local_x, result.local_y), point)

    def test_16_by_9_projection_scales_to_widget_size(self):
        result = project_workspace_to_widget(640, 360, (12, 34, 1920, 1080))
        self.assertTrue(result.inside)
        self.assertEqual((result.local_x, result.local_y), (960, 540))

    def test_4_by_3_widget_maps_workspace_inside_letterboxed_content(self):
        top_left = project_workspace_to_widget(0, 0, (0, 0, 800, 600))
        center = project_workspace_to_widget(640, 360, (0, 0, 800, 600))
        bottom_right = project_workspace_to_widget(1279, 719, (0, 0, 800, 600))

        self.assertTrue(top_left.inside)
        self.assertEqual((top_left.local_x, top_left.local_y), (0, 75))
        self.assertTrue(center.inside)
        self.assertEqual((center.local_x, center.local_y), (400, 300))
        self.assertTrue(bottom_right.inside)
        self.assertEqual((bottom_right.local_x, bottom_right.local_y), (799, 524))

    def test_ultrawide_widget_maps_workspace_inside_pillarboxed_content(self):
        top_left = project_workspace_to_widget(0, 0, (0, 0, 2100, 900))
        center = project_workspace_to_widget(640, 360, (0, 0, 2100, 900))
        bottom_right = project_workspace_to_widget(1279, 719, (0, 0, 2100, 900))

        self.assertTrue(top_left.inside)
        self.assertEqual((top_left.local_x, top_left.local_y), (250, 0))
        self.assertTrue(center.inside)
        self.assertEqual((center.local_x, center.local_y), (1050, 450))
        self.assertTrue(bottom_right.inside)
        self.assertEqual((bottom_right.local_x, bottom_right.local_y), (1849, 899))

    def test_widget_origin_does_not_leak_into_local_coordinates(self):
        result = project_workspace_to_widget(640, 360, (250, -40, 800, 600))
        self.assertEqual((result.local_x, result.local_y), (400, 300))

    def test_zero_or_negative_widget_size_is_rejected(self):
        for rect in ((0, 0, 0, 720), (0, 0, 1280, 0), (0, 0, -1, 720)):
            with self.subTest(rect=rect):
                with self.assertRaises(ValueError):
                    project_workspace_to_widget(1, 1, rect)

    def test_invalid_widget_rect_is_rejected(self):
        invalid_rects = (
            (0, 0, 1280),
            (0, 0, 1280, 720, 1),
            (0, 0, True, 720),
            (0, 0, 1280.0, 720),
        )
        for rect in invalid_rects:
            with self.subTest(rect=rect):
                with self.assertRaises(ValueError):
                    project_workspace_to_widget(1, 1, rect)

    def test_invalid_workspace_size_is_rejected(self):
        for workspace in ((0, 720), (1280, -1), (True, 720), (1280.0, 720)):
            with self.subTest(workspace=workspace):
                with self.assertRaises(ValueError):
                    project_workspace_to_widget(
                        1, 1, (0, 0, 1280, 720), workspace
                    )

    def test_invalid_workspace_coordinates_fail_closed(self):
        invalid_points = (
            (-1, 0),
            (0, -1),
            (1280, 0),
            (0, 720),
            (True, 0),
            (0, False),
            (1.0, 1),
            (1, None),
        )
        for point in invalid_points:
            with self.subTest(point=point):
                result = project_workspace_to_widget(
                    *point, (0, 0, 1280, 720)
                )
                self.assertFalse(result.inside)
                self.assertIsNone(result.local_x)
                self.assertIsNone(result.local_y)

    def test_custom_workspace_size_maps_into_contain_content(self):
        result = project_workspace_to_widget(
            50, 25, (0, 0, 200, 100), workspace=(100, 50)
        )
        self.assertTrue(result.inside)
        self.assertEqual((result.local_x, result.local_y), (101, 51))


if __name__ == "__main__":
    unittest.main()
