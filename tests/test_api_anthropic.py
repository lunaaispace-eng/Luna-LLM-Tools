"""Luna-LLMPromptAPI: the "Anthropic" provider (Claude models on the user's API key, official SDK).
SPEC § 2 (2026-11-20). No network and no key are touched: the SDK client is replaced by a fake.
"""
import contextlib
import io
import re
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import _comfy

A = "Anthropic"
ROOT = Path(__file__).resolve().parent.parent


def _usage(i=100, o=50, read=0, write=0):
    return SimpleNamespace(input_tokens=i, output_tokens=o, cache_read_input_tokens=read,
                           cache_creation_input_tokens=write)


def _message(content, stop="end_turn", model="claude-opus-5-5", details=None, usage=None):
    return SimpleNamespace(content=content, stop_reason=stop, stop_details=details, model=model,
                           usage=usage or _usage())


class _FakeClient:
    """Stands in for anthropic.Anthropic: records the stream() kwargs, returns a set message."""

    def __init__(self, message=None, error=None, models=()):
        self.calls = []
        self._message, self._error = message, error
        outer = self

        class _Stream:
            def __enter__(self):
                if outer._error:
                    raise outer._error
                return SimpleNamespace(get_final_message=lambda: outer._message)

            def __exit__(self, *a):
                return False

        def stream(**kw):
            outer.calls.append(kw)
            return _Stream()
        self.beta = SimpleNamespace(messages=SimpleNamespace(stream=stream))
        self.models = SimpleNamespace(list=lambda **kw: SimpleNamespace(data=[SimpleNamespace(id=m) for m in models]))


class AnthropicProviderTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mod = _comfy.load("llm_prompt_api_node")

    def quiet(self):
        return contextlib.redirect_stdout(io.StringIO())

    # ----- configuration -------------------------------------------------

    def test_the_provider_reads_anthropic_api_key_and_has_its_own_sender(self):
        cfg = self.mod.PROVIDERS[A]
        self.assertEqual(cfg["env_var"], ["ANTHROPIC_API_KEY"])
        self.assertEqual((cfg["native_protocol"], cfg["needs_auth"], cfg["live_models"]), ("anthropic", True, True))
        self.assertEqual(cfg["fallback_models"][0], "claude-opus-5-5")
        self.assertIsNone(self.mod.PROVIDERS["Claude (Max)"]["env_var"], "the Max route stays keyless")

    def test_the_js_maps_carry_the_provider_with_the_same_fallback_list(self):
        js = (ROOT / "web" / "llm_prompt_api.js").read_text(encoding="utf-8")
        block = re.search(r'"Anthropic": \{(.*?)\n    \},', js, re.S)
        self.assertIsNotNone(block, "llm_prompt_api.js PROVIDERS has no Anthropic entry")
        self.assertIn('envVar: "ANTHROPIC_API_KEY"', block.group(1))
        listed = re.findall(r'"(claude-[^"]+)"', re.search(r"fallback: \[(.*?)\]", block.group(1), re.S).group(1))
        self.assertEqual(listed, self.mod.PROVIDERS[A]["fallback_models"])
        face = (ROOT / "web" / "llm_prompt_api_face.js").read_text(encoding="utf-8")
        self.assertIn('"Anthropic": ["Claude API", "anthropic"]', face)
        uses = re.search(r"reasoning_effort: \[([^\]]*)\]", face).group(1)
        self.assertIn('"anthropic"', uses)

    def test_the_live_list_keeps_the_claude_5_family(self):
        fake = _FakeClient(models=["claude-opus-5-5", "claude-sonnet-5-5", "claude-haiku-5-5", "claude-opus-4-8",
                                   "claude-3-haiku-20240307", "claude-fable-5-2"])
        self.mod._MODEL_LIST_CACHE_TS.pop((A, self.mod.PROVIDERS[A]["base_url"]), None)
        with mock.patch.object(self.mod, "_anthropic_client", return_value=fake), \
                mock.patch.object(self.mod, "_resolve_api_key", return_value="k"):
            models = self.mod._get_models_for_provider(A)
        self.mod._MODEL_LIST_CACHE_TS.pop((A, self.mod.PROVIDERS[A]["base_url"]), None)
        self.assertEqual(models, ["claude-opus-5-5", "claude-sonnet-5-5", "claude-haiku-5-5", "claude-fable-5-2"])

    def test_no_key_lists_nothing_live(self):
        with mock.patch.object(self.mod, "_anthropic_client", side_effect=AssertionError("no call without a key")):
            self.assertEqual(self.mod._fetch_models_from_server("https://api.anthropic.com", None, "anthropic"), [])

    def test_claude_models_count_as_vision(self):
        self.assertEqual(self.mod._classify_capability("claude-sonnet-5-5"), "vision")

    # ----- effort and quality -------------------------------------------

    def test_effort_rules(self):
        e = self.mod._anthropic_effort
        self.assertEqual(e("claude-opus-5-5", "none"), "low")
        self.assertEqual(e("claude-opus-5-5", "xhigh"), "xhigh")
        self.assertIsNone(e("claude-opus-5-5", "default"))
        self.assertEqual(e("claude-opus-4-6", "xhigh"), "high", "4.6 has no xhigh")
        self.assertIsNone(e("claude-haiku-4-5", "medium"), "Haiku 4.5 takes no effort")
        self.assertEqual(e("claude-haiku-5-5", "medium"), "medium")

    def test_quality_levels_send_effort(self):
        q = lambda m, level: self.mod._request_quality_settings(A, m, level)
        self.assertEqual([q("claude-opus-5-5", lv)["reasoning_effort"] for lv in ("fast", "normal", "quality", "ultra")],
                         ["low", "medium", "high", "xhigh"])
        self.assertEqual(q("claude-haiku-4-5", "normal"), {})
        self.assertIsNone(q("claude-opus-5-5", "custom"))

    # ----- request shape -------------------------------------------------

    def test_messages_keep_labels_before_their_pictures(self):
        msgs = [{"role": "system", "content": "SYS"},
                {"role": "user", "content": self.mod._build_multimodal_user_content(
                    "REQ", ["AAA"], [("Image 1 (hero, 800x600)", "BBB")])}]
        system, out = self.mod._anthropic_messages(msgs)
        self.assertEqual(system, "SYS")
        self.assertEqual(len(out), 1)
        blocks = out[0]["content"]
        self.assertEqual([b["type"] for b in blocks], ["text", "image", "text", "image"])
        self.assertEqual(blocks[1]["source"], {"type": "base64", "media_type": "image/png", "data": "AAA"})
        self.assertEqual(blocks[2]["text"], "Image 1 (hero, 800x600)")
        self.assertEqual(blocks[3]["source"]["data"], "BBB")
        cached, _ = self.mod._anthropic_messages(msgs, cache_system=True)
        self.assertEqual(cached, [{"type": "text", "text": "SYS", "cache_control": {"type": "ephemeral"}}])
        self.assertEqual(self.mod._anthropic_messages([{"role": "user", "content": "hi"}])[0], None)

    def test_request_sends_no_sampling_and_sets_effort_thinking_and_fallbacks(self):
        req = self.mod._anthropic_request("claude-opus-5-5", [{"role": "user", "content": "x"}], 4096, ["END"],
                                          "medium", False)
        for banned in ("temperature", "top_p", "top_k", "seed", "presence_penalty", "frequency_penalty"):
            self.assertNotIn(banned, req)
        self.assertEqual(req["output_config"], {"effort": "medium"})
        self.assertEqual(req["thinking"], {"type": "adaptive", "display": "summarized"})
        self.assertEqual(req["max_tokens"], 4096 + 16000, "room for thinking on top of the reply ceiling")
        self.assertEqual(req["stop_sequences"], ["END"])
        self.assertEqual((req["betas"], req["fallbacks"]), (["server-side-fallback-2026-07-01"], "default"))
        haiku = self.mod._anthropic_request("claude-haiku-5-5", [{"role": "user", "content": "x"}], 32000, [],
                                            "xhigh", False)
        self.assertNotIn("fallbacks", haiku, "Haiku 5.5 has no server-side fallback")
        self.assertEqual(haiku["max_tokens"], 32000 + 48000)
        self.assertNotIn("stop_sequences", haiku)
        old = self.mod._anthropic_request("claude-haiku-4-5", [{"role": "user", "content": "x"}], 4096, [], "low", False)
        self.assertNotIn("thinking", old)
        self.assertNotIn("output_config", old)
        self.assertEqual(old["max_tokens"], 4096)
        default = self.mod._anthropic_request("claude-opus-5-5", [{"role": "user", "content": "x"}], 4096, [],
                                              "default", False)
        self.assertNotIn("output_config", default)

    # ----- sender --------------------------------------------------------

    def test_sender_returns_the_text_and_notes_the_run(self):
        msg = _message([SimpleNamespace(type="thinking", thinking="plan"), SimpleNamespace(type="text", text=" A|B ")],
                       usage=_usage(10, 20, read=1000, write=0))
        fake = _FakeClient(message=msg)
        self.mod._run_stats().clear()
        with mock.patch.object(self.mod, "_anthropic_client", return_value=fake), self.quiet():
            out = self.mod._send_anthropic("https://api.anthropic.com", "k", "claude-opus-5-5",
                                           [{"role": "system", "content": "S"}, {"role": "user", "content": "U"}],
                                           4096, [], 120.0, "low", False)
        self.assertEqual(out, "A|B")
        self.assertEqual(len(fake.calls), 1)
        self.assertEqual(fake.calls[0]["system"], "S")
        stats = self.mod._run_stats()
        self.assertEqual((stats["tokens_in"], stats["tokens_out"], stats["served"]), (1010, 20, "claude-opus-5-5"))
        self.assertEqual(stats["reasoning"], "plan")

    def test_after_a_fallback_only_the_answering_models_text_is_kept(self):
        info = lambda m: SimpleNamespace(model=m)
        msg = _message([SimpleNamespace(type="thinking", thinking="declined plan"),
                        SimpleNamespace(type="text", text="PARTIAL "),
                        SimpleNamespace(type="fallback", from_=info("claude-opus-5-5"), to=info("claude-opus-5")),
                        SimpleNamespace(type="text", text="ANSWER")], model="claude-opus-5")
        self.mod._run_stats().clear()
        with mock.patch.object(self.mod, "_anthropic_client", return_value=_FakeClient(message=msg)), self.quiet():
            out = self.mod._send_anthropic("", "k", "claude-opus-5-5", [{"role": "user", "content": "U"}], 4096, [],
                                           120.0, "low", False)
        self.assertEqual(out, "ANSWER")
        self.assertEqual(self.mod._run_stats()["served"], "claude-opus-5")
        self.assertNotIn("reasoning", self.mod._run_stats())

    def test_a_dropped_stream_becomes_a_clear_message(self):
        with mock.patch.object(self.mod, "_anthropic_client", return_value=_FakeClient(error=OSError("reset"))), \
                self.quiet():
            with self.assertRaisesRegex(RuntimeError, "Anthropic stream failed: OSError"):
                self.mod._send_anthropic("", "k", "claude-opus-5-5", [{"role": "user", "content": "U"}], 4096, [],
                                         120.0, "low", False)

    def test_high_effort_gets_the_long_timeout(self):
        seen = {}

        def client(key, base, timeout=0.0, max_retries=2):
            seen["timeout"] = timeout
            return _FakeClient(message=_message([SimpleNamespace(type="text", text="ok")]))
        with mock.patch.object(self.mod, "_anthropic_client", side_effect=client), self.quiet():
            self.mod._send_anthropic("", "k", "claude-opus-5-5", [{"role": "user", "content": "U"}], 4096, [],
                                     120.0, "xhigh", False)
        self.assertEqual(seen["timeout"], self.mod._HIGH_EFFORT_TIMEOUT)

    def test_a_refusal_raises_with_its_category(self):
        msg = _message([], stop="refusal", details=SimpleNamespace(category="cyber", explanation="no"))
        with mock.patch.object(self.mod, "_anthropic_client", return_value=_FakeClient(message=msg)), self.quiet():
            with self.assertRaisesRegex(RuntimeError, "refusal, category cyber"):
                self.mod._send_anthropic("", "k", "claude-opus-5-5", [{"role": "user", "content": "U"}], 4096, [],
                                         120.0, "low", False)

    def test_sdk_errors_become_clear_messages(self):
        import anthropic
        try:
            import httpx2 as httpx  # anthropic 1.x and later
        except ImportError:
            import httpx
        req = httpx.Request("POST", "https://api.anthropic.com/v1/messages")
        err = anthropic.AuthenticationError("bad key", response=httpx.Response(401, request=req), body=None)
        with mock.patch.object(self.mod, "_anthropic_client", return_value=_FakeClient(error=err)), self.quiet():
            with self.assertRaisesRegex(RuntimeError, "ANTHROPIC_API_KEY"):
                self.mod._send_anthropic("", "k", "claude-opus-5-5", [{"role": "user", "content": "U"}], 4096, [],
                                         120.0, "low", False)

    # ----- through the writer -------------------------------------------

    def test_a_write_goes_to_the_anthropic_sender_with_the_quality_level(self):
        calls = []

        def send(**kw):
            calls.append(kw)
            return "[POSITIVE]\nA\n[NEGATIVE]\nB"
        with mock.patch.multiple(self.mod, _send_anthropic=send, _resolve_api_key=lambda *a, **k: "k",
                                 _send_chat_completion=mock.Mock(side_effect=AssertionError("not chat completions"))), \
                self.quiet():
            pos, neg, _ = self.mod.write_prompt_api(provider=A, model_name="claude-sonnet-5-5", user_prompt="x",
                                                    custom_system_prompt="sys [NEGATIVE]", quality="quality", enable_caching=True,
                                                    images_b64=["IMG"], stop_sequences="END, STOP")
        self.assertEqual((pos, neg), ("A", "B"))
        self.assertEqual(len(calls), 1)
        kw = calls[0]
        self.assertEqual((kw["reasoning_effort"], kw["enable_caching"], kw["stop_sequences"]),
                         ("high", True, ["END", "STOP"]))
        user = kw["messages"][-1]["content"]
        self.assertEqual([p["type"] for p in user], ["text", "image_url"])

    def test_without_a_key_the_write_names_the_variable(self):
        with mock.patch.object(self.mod, "_resolve_api_key", return_value=None), \
                mock.patch.object(self.mod, "_send_anthropic", side_effect=AssertionError("no call without a key")):
            with self.assertRaisesRegex(RuntimeError, "ANTHROPIC_API_KEY"):
                self.mod.write_prompt_api(provider=A, model_name="claude-opus-5-5", user_prompt="x")

    def test_audio_is_refused(self):
        import torch
        audio = {"waveform": torch.zeros(1, 1, 1600), "sample_rate": 16000}
        with self.assertRaisesRegex(ValueError, "cannot take audio"):
            self.mod.write_prompt_api(provider=A, model_name="claude-opus-5-5", user_prompt="x", audio=audio)
        self.assertFalse(self.mod._api_takes_audio(A, "claude-opus-5-5"))

    def test_the_face_shows_vision_effort_and_credit(self):
        with mock.patch.object(self.mod, "_resolve_api_key", return_value="k"):
            info = self.mod._model_info(A, "claude-opus-5-5")
        self.assertEqual([b[0] for b in info["badges"]], ["vision", "effort", "API credit"])
        self.assertEqual(info["levels"], {"fast": "low", "normal": "medium", "quality": "high", "ultra": "xhigh"})
        self.assertFalse(info["audio"])


if __name__ == "__main__":
    unittest.main()
