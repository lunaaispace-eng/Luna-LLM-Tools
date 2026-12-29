"""Luna-LLMPromptAPI: Google's model lists on the three Google routes, the thinking levels of Gemini 4, and
Google's announced retirements.

The expected values come from Google's pages read 2026-12-04 (Gemini API thinking and deprecations pages,
Agent Platform model-versions page) and `agy models`. No network, key or CLI is touched.
"""
import contextlib
import io
import unittest
from unittest import mock

import _comfy

V, G, A = "Gemini (Vertex)", "Gemini", "Gemini (Antigravity)"
GEMINI_4 = ["gemini-4-neon", "gemini-4-hydrogen", "gemini-4-carbon"]


class GoogleModelsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mod = _comfy.load("llm_prompt_api_node")

    def setUp(self):
        self.mod._MODEL_LIST_CACHE_TS.clear()

    def _list(self, provider, today="2026-12-04", live=None):
        with mock.patch.object(self.mod, "_today", return_value=today), \
                mock.patch.object(self.mod, "_resolve_api_key", return_value="k"), \
                mock.patch.object(self.mod, "_fetch_models_from_server", return_value=live or []), \
                mock.patch.object(self.mod, "_gemini_hidden_models", return_value={}):
            self.mod._MODEL_LIST_CACHE_TS.clear()
            return self.mod._get_models_for_provider(provider)

    def test_vertex_lists_gemini_4_first_neon_on_top(self):
        models = self._list(V)
        self.assertEqual(models[:4], GEMINI_4 + ["gemini-4-argon"])
        for m in ("gemini-3.8-flash", "gemini-3.7-flash", "gemini-3.6-flash", "gemini-3.5-flash",
                  "gemini-3.5-flash-lite", "gemini-3.1-flash-lite", "gemini-3.1-pro-preview", "gemini-3-flash-preview"):
            self.assertIn(m, models)

    def test_vertex_drops_3_6_and_3_7_on_their_retirement_day(self):
        self.assertIn("gemini-3.7-flash", self._list(V, today="2027-01-27"))
        after = self._list(V, today="2027-01-28")
        self.assertNotIn("gemini-3.7-flash", after)
        self.assertNotIn("gemini-3.6-flash", after)
        self.assertIn("gemini-3.8-flash", after)

    def test_gemini_api_hides_argon_from_15_december(self):
        live = ["gemini-4-argon", "gemini-4-carbon", "gemini-3.8-flash"]
        self.assertIn("gemini-4-argon", self._list(G, today="2026-12-14", live=live))
        self.assertNotIn("gemini-4-argon", self._list(G, today="2026-12-15", live=live))
        self.assertEqual(self.mod.PROVIDERS[G]["fallback_models"][:3], GEMINI_4)

    def test_a_saved_retired_model_runs_on_the_replacement(self):
        calls = []

        def send(*a, **kw):
            calls.append(kw)
            return "[POSITIVE]\nA\n[NEGATIVE]\nB"
        with mock.patch.multiple(self.mod, _send_gemini_native=send, _resolve_api_key=lambda *a, **k: "k",
                                 _today=lambda: "2027-02-01"), contextlib.redirect_stdout(io.StringIO()):
            self.mod.write_prompt_api(provider=V, model_name="gemini-3.7-flash", user_prompt="x", quality="fast")
        self.assertEqual(calls[0]["model"], "gemini-4-hydrogen")
        self.assertEqual(calls[0]["thinking_level"], "low")
        # The validation list keeps the old name, so the saved workflow still loads.
        self.assertIn("gemini-3.7-flash", self.mod.PROVIDERS[V]["fallback_models"])

    def test_antigravity_lists_gemini_4(self):
        self.assertEqual(self.mod.PROVIDERS[A]["fallback_models"][:3], GEMINI_4)


class Gemini4LevelsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mod = _comfy.load("llm_prompt_api_node")

    def _levels(self, provider, model):
        return [self.mod._request_quality_settings(provider, model, q)
                for q in ("fast", "normal", "quality", "ultra")]

    def test_neon_and_hydrogen_go_low_to_xhigh(self):
        for model in ("gemini-4-neon", "gemini-4-hydrogen"):
            self.assertEqual(self._levels(V, model), [{"gemini_thinking_level": v}
                                                      for v in ("low", "medium", "high", "xhigh")])

    def test_carbon_and_argon_stop_at_high_and_never_get_minimal(self):
        for model in ("gemini-4-carbon", "gemini-4-argon"):
            self.assertEqual(self._levels(V, model), [{"gemini_thinking_level": v}
                                                      for v in ("low", "medium", "high", "high")])

    def test_gemini_3_levels_are_unchanged(self):
        self.assertEqual(self._levels(G, "gemini-3.6-flash"), [{"gemini_thinking_level": v}
                                                              for v in ("minimal", "low", "medium", "high")])
        self.assertEqual(self._levels(G, "gemini-3.8-flash")[3], {"gemini_thinking_level": "high"})

    def test_xhigh_set_by_hand_is_high_where_the_model_lacks_it(self):
        self.assertEqual(self.mod._gemini_thinking_level("gemini-3.8-flash", "xhigh"), "high")
        self.assertEqual(self.mod._gemini_thinking_level("gemini-4-carbon", "xhigh"), "high")
        self.assertEqual(self.mod._gemini_thinking_level("gemini-4-hydrogen", "xhigh"), "xhigh")

    def test_gemini_4_gets_a_thinking_level_not_a_budget(self):
        seen = {}

        def config(**kw):
            seen.update(kw)
            raise RuntimeError("stop here")
        with mock.patch("google.genai.Client"), mock.patch("google.genai.types.GenerateContentConfig",
                                                           side_effect=config):
            with self.assertRaises(RuntimeError):
                self.mod._send_gemini_native(
                    base_url="", api_key="AQ.k", model="gemini-4-neon",
                    messages=[{"role": "user", "content": "hi"}], sampling={}, output_format="text",
                    stop_sequences=[], thinking_budget=0, thinking_level="xhigh",
                    timeout=10.0, vertex=True)
        self.assertEqual(seen["thinking_config"].thinking_level.lower(), "xhigh")
        self.assertIsNone(seen["thinking_config"].thinking_budget)

    def test_gemini_2_5_keeps_the_budget_its_caller_names(self):
        """It has no levels, only a budget. Luna-Studio names one, and the rule table's "default" must not drop it."""
        seen = {}

        def config(**kw):
            seen.update(kw)
            raise RuntimeError("stop here")
        with mock.patch("google.genai.Client"), mock.patch("google.genai.types.GenerateContentConfig", side_effect=config):
            with self.assertRaises(RuntimeError):
                self.mod._send_gemini_native(
                    base_url="", api_key="AQ.k", model="gemini-2.5-flash", messages=[{"role": "user", "content": "hi"}],
                    sampling={}, output_format="text", stop_sequences=[], thinking_budget=8192, thinking_level="default",
                    timeout=10.0, vertex=True)
        self.assertEqual(seen["thinking_config"].thinking_budget, 8192)

    def test_antigravity_slugs(self):
        slug = self.mod._agy_slug
        self.assertEqual(slug("gemini-4-neon", "xhigh"), "gemini-4-neon-xhigh")
        self.assertEqual(slug("gemini-4-hydrogen", "xhigh"), "gemini-4-hydrogen-high")
        self.assertEqual(slug("gemini-4-carbon", "medium"), "gemini-4-carbon-medium")
        self.assertEqual(slug("gemini-3.1-pro", "medium"), "gemini-3.1-pro-high")
        self.assertEqual(slug("gemini-3.8-flash-low", "none"), "gemini-3.8-flash-low")
        # Its Claude and GPT models (`agy models` 1.6.4): max on all four, none on Luna alone, no xhigh on Claude.
        self.assertEqual(slug("claude-opus-5-5", "max"), "claude-opus-5-5-max")
        self.assertEqual(slug("claude-opus-5-5", "xhigh"), "claude-opus-5-5-high")
        self.assertEqual(slug("claude-sonnet-5-5-max", "low"), "claude-sonnet-5-5-low")
        self.assertEqual(slug("gpt-6.2-sol", "xhigh"), "gpt-6.2-sol-xhigh")
        self.assertEqual(slug("gpt-6-luna", "none"), "gpt-6-luna-none")

    def test_antigravity_s_other_models_get_no_sound(self):
        """Only its Gemini models are known to hear."""
        for model, hears in (("gemini-4-neon", True), ("claude-opus-5-5", False), ("gpt-6-luna", False)):
            self.assertIs(self.mod._api_takes_audio("Gemini (Antigravity)", model), hears, model)
        clip = {"waveform": __import__("torch").zeros(1, 1, 800), "sample_rate": 8000}
        with self.assertRaisesRegex(ValueError, "cannot take audio"):
            self.mod.write_prompt_api(provider="Gemini (Antigravity)", model_name="claude-opus-5-5", user_prompt="x",
                                      audio=clip)
        self.assertEqual(self._levels_agy("gemini-4-neon"), ["low", "medium", "high", "xhigh"])
        self.assertEqual(self._levels_agy("gemini-4-hydrogen"), ["low", "medium", "high", "high"])

    def _levels_agy(self, model):
        return [self.mod._request_quality_settings(A, model, q)["reasoning_effort"]
                for q in ("fast", "normal", "quality", "ultra")]


if __name__ == "__main__":
    unittest.main()
