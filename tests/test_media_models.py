"""The image and video nodes' models and settings, as the providers' docs and live model lists gave them on 2026-12-04.

OpenAI: gpt-image-2.6 added; gpt-image-1, -1.5, -1-mini and chatgpt-image-latest shut down and run on their replacement.
Google: Nano Banana's -preview ids shut down; 1:4 / 4:1 / 1:8 / 8:1 on 2.1 and 3.1 Flash Image only; Flash Lite thinks;
Omni 1.2 replaces 1.1, with a duration. xAI: grok-imagine-image-quality / -pro served as 2.0 at quality low; two voices.

Every HTTP request is stubbed: no test calls a paid API or reads a real key.
"""
import contextlib
import io
import unittest
from unittest import mock

import _comfy


class _Stop(Exception):
    status = 400


class GPTImageModelsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.openai = _comfy.load("openai_image_node")

    def run_gpt(self, **kw):
        seen = {}

        def fake_call(path, key, timeout, **payload):
            seen["path"], seen["payload"] = path, payload
            raise _Stop()
        args = dict(prompt="a cat", model="gpt-image-2.6-flare", aspect_ratio="1:1", resolution="1K",
                    batch_count=1, seed=0)
        args.update(kw)
        out = io.StringIO()
        with mock.patch.object(self.openai, "_resolve_api_key", lambda *a: "k"), \
                mock.patch.object(self.openai, "_call", fake_call), contextlib.redirect_stdout(out), \
                self.assertRaises(_Stop):
            self.openai.OpenAIImageNode.execute(**args)
        return seen["path"], seen["payload"].get("json_body")

    def test_26_first_and_the_default(self):
        self.assertEqual(self.openai.MODELS[:2], ["gpt-image-2.6-flare", "gpt-image-2.6-sunburst"])

    def test_shut_down_models_run_on_their_replacement(self):
        for old, new in (("gpt-image-1.5", "gpt-image-2.6-flare"), ("chatgpt-image-latest", "gpt-image-2.6-flare"),
                         ("gpt-image-1-mini", "gpt-image-2.6-flare"), ("gpt-image-1", "gpt-image-2.5-flare")):
            with self.subTest(model=old):
                _, body = self.run_gpt(model=old, aspect_ratio="16:9")
                self.assertEqual(body["model"], new)
                self.assertNotEqual(body["size"], "1536x1024")   # the free-size rules, not 1.x's three sizes

    def test_26_keeps_xhigh_max_and_transparent(self):
        _, body = self.run_gpt(quality="max", background="transparent")
        self.assertEqual((body["quality"], body["background"]), ("max", "transparent"))

    def test_gpt_image_2_still_lowers_them(self):
        _, body = self.run_gpt(model="gpt-image-2", quality="xhigh", background="transparent")
        self.assertEqual((body["quality"], body["background"]), ("high", "auto"))

    def test_rewriter_skips_26(self):
        path, _ = self.run_gpt(prompt_rewriter="gpt-6.2-astra")
        self.assertEqual(path, "/images/generations")
        path, body = self.run_gpt(model="gpt-image-2.5-flare", prompt_rewriter="gpt-6.2-astra",
                                  rewriter_effort="max")
        self.assertEqual((path, body["model"], body["reasoning"]["effort"]), ("/responses", "gpt-6.2-astra", "max"))

    def test_newest_flagship_can_rewrite(self):
        path, body = self.run_gpt(model="gpt-image-2.5-flare", prompt_rewriter="gpt-6.3-astra", rewriter_effort="max")
        self.assertEqual((path, body["model"], body["reasoning"]["effort"]), ("/responses", "gpt-6.3-astra", "max"))
        node = self.openai.OpenAIImageNode.define_schema()
        rewriter = next(i for i in node.inputs if i.id == "prompt_rewriter")
        self.assertIn("gpt-6.3-astra", rewriter.options)
        self.assertEqual(rewriter.default, "off")

    def test_quality_tooltip_prices_26_and_25(self):
        node = self.openai.OpenAIImageNode.define_schema()
        tip = next(i for i in node.inputs if i.id == "quality").tooltip
        for part in ("2.6 at 1024x1024: low 824 tok ~$0.025, medium 1449 ~$0.043, high 1756 ~$0.053",
                     "2.5 at 1024x1024: low 196 tok ~$0.006, medium 439 ~$0.013, high 1756 ~$0.053"):
            self.assertIn(part, tip)
        self.assertNotIn("2.6 bills more", tip)

    def test_batch_up_to_ten(self):
        node = self.openai.OpenAIImageNode.define_schema()
        batch = next(i for i in node.inputs if i.id == "batch_count")
        self.assertEqual(batch.max, 10)


class GeminiImageModelsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.gemini = _comfy.load("gemini_image_node")
        from google.genai import types
        cls.types = types

    def config(self, model, aspect_ratio="auto", thinking_level="auto"):
        notes = []
        cfg = self.gemini.GeminiImageNode._build_config(
            self.types, model, self.gemini._caps_for(model), aspect_ratio, "auto", 1.0, 0.95, 64, 0, "",
            thinking_level, "image only", False, "google_default", notes)
        return cfg, notes

    def test_new_ratios_on_21_and_31_flash(self):
        for model in ("gemini-nano-banana-2.1", "gemini-3.1-flash-image"):
            cfg, notes = self.config(model, "1:8")
            self.assertEqual((cfg.image_config.aspect_ratio, notes), ("1:8", []))

    def test_new_ratios_go_to_the_nearest_elsewhere(self):
        cfg, notes = self.config("gemini-3-pro-image", "4:1")
        self.assertEqual(cfg.image_config.aspect_ratio, "21:9")
        self.assertEqual(notes, ["gemini-3-pro-image does not take 4:1 - sent 21:9"])

    def test_flash_lite_thinks(self):
        cfg, notes = self.config("gemini-3.1-flash-lite-image", thinking_level="high")
        self.assertEqual((str(cfg.thinking_config.thinking_level).split(".")[-1].lower(), notes), ("high", []))

    def test_previews_are_retired_and_listed_last(self):
        g = self.gemini
        self.assertEqual(g._retired("gemini-3.1-flash-image-preview"), "gemini-nano-banana-2.1")
        self.assertEqual(g._retired("nano-banana-pro-preview"), "gemini-3-pro-image")
        self.assertIsNone(g._retired("gemini-2.5-flash-image", today="2027-03-14"))
        self.assertEqual(g._retired("gemini-2.5-flash-image", today="2027-03-15"), "gemini-3.1-flash-lite-image")
        self.assertFalse(any(g._retired(m) for m in g.FALLBACK_IMAGE_MODELS + g.AUTO_PREFERENCE))
        live = ["gemini-3-pro-image-preview", "gemini-3-pro-image", "gemini-nano-banana-2.1"]
        with mock.patch.object(g, "_available_models", lambda force=False: live):
            options = next(i for i in g.GeminiImageNode.define_schema().inputs if i.id == "model").options
        self.assertEqual(options, ["auto", "gemini-3-pro-image", "gemini-nano-banana-2.1",
                                   "gemini-3-pro-image-preview"])


class OmniWidgetOrderTest(unittest.TestCase):
    def test_duration_is_the_last_widget_value(self):
        """Saved workflows keep their widget values: duration lands after every widget that was there before."""
        omni = _comfy.load("gemini_omni_node")
        order = omni.GeminiOmniVideoNode.GET_NODE_INFO_V1()["input_order"]
        widgets = [n for n in order["required"] + order.get("optional", [])
                   if n not in ("reference_images", "video", "seconds", "refs")]
        self.assertEqual(widgets[-2:], ["previous_interaction_id", "duration"])
        self.assertEqual(omni.OMNI_MODELS[0], "gemini-omni-1.2-flash")
        self.assertEqual(omni.MAX_REFS, 6)


class GrokModelsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.grok = _comfy.load("grok_imagine_nodes")

    def run_grok(self, cls, **kw):
        sent = {}

        def fake_post(path, key, payload, timeout=120.0):
            sent["body"] = payload
            raise _Stop()
        out = io.StringIO()
        with mock.patch.object(self.grok, "_resolve_xai_key", lambda: "k"), \
                mock.patch.object(self.grok, "_post", fake_post), \
                mock.patch.object(self.grok, "_tensor_to_data_uri", lambda f: "img"), \
                contextlib.redirect_stdout(out), self.assertRaises(_Stop):
            getattr(self.grok, cls)().generate(**kw)
        return sent["body"], out.getvalue()

    def test_retired_image_models_go_out_as_20_low(self):
        for model in ("grok-imagine-image-quality", "grok-imagine-image-pro"):
            with self.subTest(model=model):
                body, console = self.run_grok("GrokImageAPINode", model=model, prompt="a cat", aspect_ratio="1:1",
                                              number_of_images=1, resolution="1K", seed=0, timeout_seconds=10,
                                              quality="medium")
                self.assertEqual((body["model"], body["quality"]), ("grok-imagine-image-2.0", "low"))
                self.assertIn("retired by xAI", console)

    def test_retired_edit_takes_five_images_at_low(self):
        import torch
        body, _ = self.run_grok("GrokImageEditAPINode", model="grok-imagine-image-pro", image=torch.rand(5, 8, 8, 3),
                                prompt="x", resolution="1K", number_of_images=1, aspect_ratio="auto", seed=0,
                                timeout_seconds=10)
        self.assertEqual((body["model"], body["quality"], len(body["images"])), ("grok-imagine-image-2.0", "low", 5))

    def test_lists(self):
        self.assertEqual(self.grok._IMAGE_MODELS[0], "grok-imagine-image-2.0")
        self.assertEqual(self.grok._VIDEO_AR[-2:], ["21:9", "5:2"])
        self.assertEqual(len(self.grok._VOICES), 28)


if __name__ == "__main__":
    unittest.main()
