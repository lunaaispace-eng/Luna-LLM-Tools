"""Model attribution in writer results. All provider responses are simulated."""
import io
import json
from types import SimpleNamespace
import unittest
from unittest import mock

import _comfy
from test_api_anthropic import _FakeClient, _message
from test_writer_api_core import _node_kw


class ModelReporting(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mod = _comfy.load("llm_prompt_api_node")

    def setUp(self):
        self.mod._run_stats().clear()
        self.addCleanup(self.mod._run_stats().clear)

    def test_api_node_reports_only_response_ids_even_when_the_request_matches(self):
        asked = "gpt-6-luna"
        for value in (asked, "different-model", None, "", "   ", 42):
            with self.subTest(value=value):
                reply = {"choices": [{"message": {"content": "Answer"}, "finish_reason": "stop"}]}
                if value is not None:
                    reply["model"] = value
                with mock.patch.object(self.mod, "_resolve_api_key", return_value="test"), \
                        mock.patch.object(self.mod.urllib.request, "urlopen",
                                          return_value=io.BytesIO(json.dumps(reply).encode())) as send:
                    out = self.mod.LLMPromptAPINode.execute(**_node_kw(model_name=asked))
                send.assert_called_once()
                expected = value if isinstance(value, str) and value.strip() else None
                for stats in (out.ui["llm_stats"][0], self.mod._run_stats()):
                    self.assertEqual(stats["model"], asked)
                    self.assertEqual(stats.get("served"), expected)
                    self.assertIs(stats["model_reported"], expected is not None)

    def test_google_missing_model_version(self):
        try:
            import google.genai
        except ImportError:
            self.skipTest("google-genai not installed")
        with mock.patch.object(google.genai, "Client") as client:
            client.return_value.models.generate_content_stream.return_value = [SimpleNamespace(
                candidates=[], usage_metadata=None, model_version=None)]
            self.mod._send_gemini_native("", "k", "gemini-3.6-flash", [{"role": "user", "content": "x"}],
                                         {}, "text", [], 0, "None", 10.0)
        self.assertNotIn("served", self.mod._run_stats())

    def test_anthropic_missing_model(self):
        msg = _message([SimpleNamespace(type="text", text="Answer")], model=None)
        with mock.patch.object(self.mod, "_anthropic_client", return_value=_FakeClient(message=msg)):
            self.mod._send_anthropic("", "k", "claude-opus-5-5", [{"role": "user", "content": "x"}],
                                     4096, [], 120.0, "low", False)
        self.assertNotIn("served", self.mod._run_stats())

    def test_claude_cli_requires_one_unambiguous_model(self):
        for models, expected in (([], None), (["opus"], "opus"), (["opus", "haiku"], None)):
            with self.subTest(models=models):
                self.mod._run_stats().clear()
                payload = {"type": "result", "result": "Answer", "modelUsage": dict.fromkeys(models, {})}
                result = SimpleNamespace(returncode=0, stdout=json.dumps(payload), stderr="")
                with mock.patch.object(self.mod, "_cli_run", return_value=result), \
                        mock.patch.object(self.mod, "_cli_exe", return_value="claude"):
                    self.mod._send_claude_cli("opus", [{"role": "user", "content": "x"}], 60, "medium")
                self.assertEqual(self.mod._run_stats().get("served"), expected)

    def test_lmstudio_missing_instance_does_not_claim_requested_name(self):
        def fake(base, path, key, body=None, **kwargs):
            if path == "/api/v1/models":
                return {"models": []}
            self.assertEqual(path, "/api/v1/chat")
            return {"output": [{"type": "message", "content": "Answer"}]}

        with mock.patch.object(self.mod, "_lmstudio_request", fake), \
                mock.patch.object(self.mod, "_check_load", return_value={}):
            self.mod.write_prompt_api(provider="LM Studio", model_name="melody", user_prompt="x")
        self.assertNotIn("served", self.mod._run_stats())
