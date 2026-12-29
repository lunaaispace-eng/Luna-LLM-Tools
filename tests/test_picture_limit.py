"""No picture above 2 megapixels goes to any model on any route (the user, 2026-12-28). The largest random picture is
the worst case for PNG: at 2 MP it is about 8 MB as base64, under the smallest limit of a maker (Anthropic, 10 MB)."""
import base64
import contextlib
import io
import json
import pathlib
import types
import unittest
from unittest import mock

import _comfy

BIG = (1536, 2752)   # height, width: one 2K picture of the user's failed with 14.5 MB
TWO_MP = 2_000_000


def _tensor(h, w, n=1):
    import torch
    return torch.rand(n, h, w, 3)


def _open(b64):
    from PIL import Image
    return Image.open(io.BytesIO(base64.b64decode(b64.split(",", 1)[-1])))


def _png(h, w):
    from PIL import Image
    buf = io.BytesIO()
    Image.effect_noise((w, h), 80).convert("RGB").save(buf, "PNG")
    return base64.b64encode(buf.getvalue()).decode()


class PictureLimitTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.api = _comfy.load("llm_prompt_api_node")
        cls.gguf = _comfy.load("llm_prompt_node")
        cls.writer = _comfy.load("luna_writer_api")
        cls.big = _tensor(*BIG)

    def assertSmall(self, b64, note=""):
        im = _open(b64)
        self.assertLessEqual(im.width * im.height, TWO_MP, note)
        self.assertGreater(im.width * im.height, 1_900_000, note)
        self.assertLess(len(b64), 10_000_000, note)

    def test_the_encoders(self):
        for mp in (0, 2, 8, 0.0, 2.0):
            self.assertSmall(self.gguf._tensor_to_base64_png(self.big[0], max_mp=mp), mp)
            self.assertSmall(self.gguf._image_tensor_to_content(self.big, max_mp=mp)["image_url"]["url"], mp)
        self.assertSmall(self.gguf._tensor_to_base64_png(self.big[0]))
        self.assertEqual(_open(self.gguf._tensor_to_base64_png(_tensor(1024, 1024)[0])).size, (1024, 1024))
        half = _open(self.gguf._tensor_to_base64_png(self.big[0], max_mp=0.5))
        self.assertLessEqual(half.width * half.height, 500_000)

    def _node(self, **kw):
        """The pictures one run of Luna-LLMPromptAPI hands to its sender."""
        got = []
        args = dict(provider="Claude (Max)", model_name="claude-sonnet-5-6", server_url="", model_filter="all",
                    system_prompt="None", custom_system_prompt="S", user_prompt="x", output_format="text",
                    split_output=False, max_tokens=4096, temperature=0.7, top_p=0.9, top_k=0, presence_penalty=0.0,
                    frequency_penalty=0.0, seed=0, stop_sequences="", gemini_thinking_budget=0,
                    gemini_thinking_level="None", enable_caching=False, disable_thinking=True, timeout_seconds=120)
        with mock.patch.object(self.api, "_send_claude_cli", lambda m, messages, *a: got.append(messages) or "A"), \
                contextlib.redirect_stdout(io.StringIO()):
            self.api.LLMPromptAPINode.execute(**{**args, **kw})
        return [p["image_url"]["url"] for p in got[0][-1]["content"] if p["type"] == "image_url"]

    def test_every_input_of_the_api_node(self):
        for name, kw in (("image", {"image": self.big}), ("video", {"video": self.big, "video_input_mode": "sampled_frames"}),
                         ("refs", {"refs": {"images": [self.big], "brief": "Image 1 (x, 2752x1536)"}})):
            for mp in (0.0, 8.0):
                pictures = self._node(vision_mp=mp, **kw)
                self.assertTrue(pictures, name)
                for p in pictures:
                    self.assertSmall(p, (name, mp))

    def test_pictures_other_packs_hand_over(self):
        """Luna-Studio and the Builder give base64 pictures to write_api and chat."""
        big, small, seen = _png(*BIG), _png(600, 800), []
        send = lambda m, messages, *a: seen.append(messages) or "A"
        with mock.patch.object(self.api, "_send_claude_cli", send), contextlib.redirect_stdout(io.StringIO()):
            self.writer.write_api(provider="Claude (Max)", model_name="claude-sonnet-5-6", user_prompt="x",
                                  images_b64=[big, small], labelled_images=[("Image 3 (a, 1x1)", big)])
            self.writer.chat(provider="Claude (Max)", model_name="claude-sonnet-5-6", user_prompt="x", images_b64=[big])
        first = [p["image_url"]["url"] for p in seen[0][-1]["content"] if p["type"] == "image_url"]
        self.assertSmall(first[0])
        self.assertEqual(first[1].split(",", 1)[1], small, "a small picture is not touched")
        self.assertSmall(first[2])
        self.assertSmall([p["image_url"]["url"] for p in seen[1][-1]["content"] if p["type"] == "image_url"][0])

    def test_write_gguf(self):
        seen = {}
        with mock.patch.object(self.gguf._RUNNER, "generate", side_effect=lambda **kw: seen.update(kw) or ("p", "", "")):
            self.writer.write_gguf(model="m.gguf", request="r", context="", images=[("Image 1", _open(_png(*BIG)))],
                                   width=0, height=0, split_output=False, thinking=False)
        self.assertSmall([m for m in seen["media_override"] if m["type"] == "image_url"][0]["image_url"]["url"])

    def test_supergrok_gets_the_same_size_as_the_others(self):
        got = {}

        def run(cmd, *, input_text, cwd, timeout, env=None):
            blocks = json.loads(pathlib.Path(cmd[cmd.index("--prompt-file") + 1]).read_text(encoding="utf-8"))
            got["pictures"] = [b["data"] for b in blocks if b["type"] == "image"]
            return types.SimpleNamespace(stdout='{"type": "text", "data": "A"}\n{"type": "end", "usage": {}}', stderr="", returncode=0)
        msgs = [{"role": "user", "content": self.api._build_multimodal_user_content("x", [_png(1080, 1440)])}]
        with mock.patch.object(self.api, "_cli_run", run), mock.patch.object(self.api, "_cli_exe", return_value="grok"), \
                contextlib.redirect_stdout(io.StringIO()):
            self.api._send_grok_cli("grok-4.7", msgs, 10.0, "low")
        self.assertEqual(_open(got["pictures"][0]).size, (1440, 1080))


if __name__ == "__main__":
    unittest.main()
