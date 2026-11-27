"""Exercise the EnvironmentFile filter with synthetic values only."""

import importlib.util
from pathlib import Path
import unittest


FILTER = Path(__file__).resolve().parents[1] / "roles/web/filter_plugins/systemd_env.py"
SPEC = importlib.util.spec_from_file_location("systemd_env", FILTER)
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


class EnvironmentFileQuotingTests(unittest.TestCase):
    def test_synthetic_values(self):
        quote = MODULE.FilterModule().filters()["dr_systemd_env_quote"]
        cases = (
            ("plain", "synthetic", '"synthetic"'),
            ("apostrophe", "it's synthetic", '"it\'s synthetic"'),
            ("double quote", 'a"b', r'"a\"b"'),
            ("backslash", "a\\b\\", r'"a\\b\\"'),
            ("dollar", "$HOME", r'"\$HOME"'),
            ("whitespace", " \ta  b \t ", '" \ta  b \t "'),
            ("combined", "  a'\"\\$ b\\ ", r'''"  a'\"\\\$ b\\ "'''),
            ("newline after backslash", "a\\\nb", '"a\\\\\nb"'),
        )
        for name, value, expected in cases:
            with self.subTest(name=name):
                self.assertEqual(quote(value), expected)


if __name__ == "__main__":
    unittest.main()
