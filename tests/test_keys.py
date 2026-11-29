"""Keys come from the environment only; .env.example placeholders must not count as keys."""

import os
import unittest
from unittest.mock import patch

from app import sarvam
from app.keys import key


class KeyTests(unittest.TestCase):
    def test_missing_blank_and_placeholder_values_are_not_keys(self):
        for value in (None, "", "   ", "your-gemini-key-here", "YOUR-KEY", "your_key", "changeme", "<key>", "xxxxxxxx"):
            env = {} if value is None else {"K": value}
            with patch.dict(os.environ, env, clear=False):
                if value is None:
                    os.environ.pop("K", None)
                self.assertIsNone(key("K"), value)

    def test_a_real_looking_key_is_returned_trimmed(self):
        with patch.dict(os.environ, {"K": "  sk_live_abc123  "}):
            self.assertEqual(key("K"), "sk_live_abc123")

    def test_copying_env_example_unedited_leaves_everything_off(self):
        with patch.dict(os.environ, {"SARVAM_API_KEY": "your-sarvam-key-here", "GEMINI_API_KEY": "your-gemini-key-here"}):
            self.assertFalse(sarvam.enabled())
            self.assertIsNone(key("GEMINI_API_KEY"))


if __name__ == "__main__":
    unittest.main()
