import unittest

from niri_kitty_dropdown.core import clamp_percent, has_terminal


class HasTerminalTests(unittest.TestCase):
    def test_non_list_is_false(self):
        self.assertFalse(has_terminal(None))
        self.assertFalse(has_terminal({}))

    def test_empty_windows_is_false(self):
        self.assertFalse(has_terminal([]))
        self.assertFalse(has_terminal([{"tabs": []}]))
        self.assertFalse(has_terminal([{"tabs": [{"windows": []}]}]))

    def test_a_terminal_window_is_true(self):
        data = [
            {
                "id": 1,
                "tabs": [
                    {"windows": [{"id": 1, "title": "~"}]},
                ],
            }
        ]
        self.assertTrue(has_terminal(data))

    def test_ignores_malformed_entries(self):
        self.assertFalse(has_terminal(["not a window"]))
        self.assertTrue(
            has_terminal(
                [
                    "not a window",
                    {"tabs": ["nope", {"windows": [{"id": 2}]}]},
                ]
            )
        )


class ClampPercentTests(unittest.TestCase):
    def test_numbers(self):
        self.assertEqual(clamp_percent("85"), 85)
        self.assertEqual(clamp_percent(70), 70)

    def test_bounds(self):
        self.assertEqual(clamp_percent("120"), 100)
        self.assertEqual(clamp_percent("2"), 10)

    def test_invalid_values_use_default(self):
        self.assertEqual(clamp_percent(None), 85)
        self.assertEqual(clamp_percent("wide"), 85)


if __name__ == "__main__":
    _ = unittest.main()
