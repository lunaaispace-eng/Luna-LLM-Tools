"""Nano Banana 3 on the Luna-GeminiImage node (2026-12-16), and its Vertex route.

Google's model page (read 2026-12-16): gemini-nano-banana-3, GA 2026-12-08; sizes 1K, 2K, 4K, 8K; the ten base ratios
plus 1:4, 4:1, 1:8, 8:1; 14 references; thinking minimal, medium (default), high. Vertex serves it on the projectless
URL (probe 2026-12-16), which the SDK's express client uses; Vertex's projectless URL does not serve Nano Banana 2.1.

Every key and HTTP call is stubbed: no test reads a real key or calls a paid API.
"""
import unittest
from unittest import mock

import _comfy

NB3 = "gemini-nano-banana-3"


class NanoBanana3NodeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.g = _comfy.load("gemini_image_node")
        from google.genai import types
        cls.types = types

    def config(self, model, aspect_ratio="auto", resolution="auto", thinking_level="auto"):
        notes = []
        cfg = self.g.GeminiImageNode._build_config(
            self.types, model, self.g._caps_for(model), aspect_ratio, resolution, 1.0, 0.95, 64, 0, "",
            thinking_level, "image only", False, "google_default", notes)
        return cfg, notes

    def test_nb3_caps(self):
        caps = self.g._caps_for(NB3)
        self.assertEqual(caps["label"], "Nano Banana 3")
        self.assertEqual(caps["sizes"], ["1K", "2K", "4K", "8K"])
        self.assertEqual(caps["levels"], ["minimal", "medium", "high"])
        self.assertEqual(caps["max_refs"], 14)
        self.assertEqual(len(caps["ratios"]), 14)

    def test_8k_offered_and_sent(self):
        self.assertIn("8K", self.g.IMAGE_SIZES)
        cfg, notes = self.config(NB3, "16:9", "8K", "medium")
        self.assertEqual((cfg.image_config.image_size, cfg.image_config.aspect_ratio), ("8K", "16:9"))
        self.assertEqual(notes, [])

    def test_nb3_gets_no_sampling(self):
        # Live 2026-12-16 on Vertex: HTTP 400 "temperature is not supported for this model", then "seed is not supported".
        cfg, notes = self.config(NB3, "16:9", "1K")
        self.assertEqual((cfg.temperature, cfg.top_p, cfg.top_k, cfg.seed), (None, None, None, None))
        self.assertEqual(notes, [])
        cfg2, _ = self.config("gemini-3-pro-image", "16:9", "1K")
        self.assertEqual((cfg2.temperature, cfg2.top_p, cfg2.top_k, cfg2.seed), (1.0, 0.95, 64, 0))

    def test_nb3_says_when_changed_sampling_is_not_sent(self):
        notes = []
        self.g.GeminiImageNode._build_config(self.types, NB3, self.g._caps_for(NB3), "16:9", "1K", 0.4, 0.95, 64, 0, "",
                                             "auto", "image only", False, "google_default", notes)
        self.assertTrue(any("temperature" in n and "not sent" in n for n in notes))
        notes = []
        self.g.GeminiImageNode._build_config(self.types, NB3, self.g._caps_for(NB3), "16:9", "1K", 1.0, 0.95, 64, 7, "",
                                             "auto", "image only", False, "google_default", notes)
        self.assertTrue(any("seed" in n and "not sent" in n for n in notes))

    def test_auto_prefers_nb3(self):
        self.assertEqual(self.g._pick_auto(["gemini-3-pro-image", NB3, "gemini-nano-banana-2.1"]), NB3)
        self.assertEqual(self.g.FALLBACK_IMAGE_MODELS[0], NB3)

    def test_route_gemini_wins(self):
        keys = {"Gemini": "g-key", "Gemini (Vertex)": "v-key"}
        with mock.patch.object(self.g, "_resolve_api_key", lambda p, o="": keys.get(p)):
            self.assertEqual(self.g._route(), ("gemini", "g-key"))

    def test_route_vertex_when_only_vertex_key(self):
        keys = {"Gemini (Vertex)": "v-key"}
        with mock.patch.object(self.g, "_resolve_api_key", lambda p, o="": keys.get(p)):
            self.assertEqual(self.g._route(), ("vertex", "v-key"))
        with mock.patch.object(self.g, "_resolve_api_key", lambda p, o="": None):
            self.assertEqual(self.g._route(), ("", ""))

    def test_vertex_model_list_is_fixed(self):
        g = self.g
        with mock.patch.object(g, "_route", lambda: ("vertex", "v-key")), \
                mock.patch.object(g, "_read_cache", lambda: (["gemini-nano-banana-2.1"], 9e12)), \
                mock.patch.object(g, "_fetch_image_models", side_effect=AssertionError("no ListModels on Vertex")):
            models = g._available_models()
        self.assertEqual(models, g.VERTEX_IMAGE_MODELS)
        self.assertEqual(models[0], NB3)
        self.assertNotIn("gemini-nano-banana-2.1", models)

    def test_vertex_client_is_the_express_client(self):
        made = {}

        class FakeGenai:
            @staticmethod
            def Client(**kw):
                made.update(kw)
                return "client"

        self.assertEqual(self.g._make_client(FakeGenai, self.types, "vertex", "v-key", 60), "client")
        self.assertEqual((made.get("vertexai"), made.get("api_key")), (True, "v-key"))
        made.clear()
        self.g._make_client(FakeGenai, self.types, "gemini", "g-key", 60)
        self.assertNotIn("vertexai", made)
        self.assertEqual(made.get("api_key"), "g-key")


class SizeClampTest(unittest.TestCase):
    """Review 2026-12-16: a size a model does not take is clamped DOWN (largest at or below it, else the smallest),
    so a 0.5K draft on Nano Banana 3 is 1K at $0.0336, not 8K at $0.3402."""

    @classmethod
    def setUpClass(cls):
        cls.t = NanoBanana3NodeTest
        cls.t.setUpClass()

    def test_half_k_on_nb3_is_1k(self):
        cfg, notes = self.t.config(self.t, NB3, resolution="0.5K")
        self.assertEqual(cfg.image_config.image_size, "1K")
        self.assertEqual(notes, [f"{NB3} does not accept 0.5K - clamped to 1K"])

    def test_8k_on_pro_is_4k(self):
        cfg, _ = self.t.config(self.t, "gemini-3-pro-image", resolution="8K")
        self.assertEqual(cfg.image_config.image_size, "4K")


if __name__ == "__main__":
    unittest.main()
