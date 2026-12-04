"""Luna-LLMPromptAPI is cached like any node: a fixed seed with the same inputs makes no new API call (2026-11-27).
The fingerprint is the preset text, so an edited preset file runs again. No network."""
import math
import unittest
from unittest import mock

import _comfy


class ApiCacheTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mod = _comfy.load("llm_prompt_api_node")
        cls.fp = cls.mod.LLMPromptAPINode.fingerprint_inputs

    def test_the_fingerprint_is_stable_not_nan(self):
        with mock.patch.object(self.mod, "load_system_prompts", lambda: {"P": "preset text"}):
            a = self.fp(system_prompt="P", custom_system_prompt="", seed=5, user_prompt="x")
            b = self.fp(system_prompt="P", custom_system_prompt="", seed=5, user_prompt="x")
        self.assertFalse(isinstance(a, float) and math.isnan(a))
        self.assertEqual(a, b, "same inputs and preset: ComfyUI may reuse the last prompt")

    def test_an_edited_preset_changes_the_fingerprint(self):
        with mock.patch.object(self.mod, "load_system_prompts", lambda: {"P": "old"}):
            old = self.fp(system_prompt="P", custom_system_prompt="")
        with mock.patch.object(self.mod, "load_system_prompts", lambda: {"P": "new"}):
            new = self.fp(system_prompt="P", custom_system_prompt="")
        self.assertNotEqual(old, new)

    def test_a_custom_system_prompt_wins_and_no_preset_is_read(self):
        with mock.patch.object(self.mod, "load_system_prompts", side_effect=AssertionError("not read")):
            self.assertEqual(self.fp(system_prompt="P", custom_system_prompt="mine"),
                             self.fp(system_prompt="Q", custom_system_prompt="mine"))
            self.assertIsInstance(self.fp(system_prompt="None", custom_system_prompt=""), str)


if __name__ == "__main__":
    unittest.main()
