"""Luna-LLMPromptAPI: the LM Studio route (unload rule, context, reasoning) and audio routing.

_lmstudio_request is faked; no server, CLI or key is touched.
"""
import contextlib
import io
import unittest
from unittest import mock

import _comfy

MODELS = [
    {"type": "llm", "key": "melody", "loaded_instances": [],
     "capabilities": {"vision": False, "reasoning": {"allowed_options": ["off", "on"], "default": "on"}}},
    {"type": "llm", "key": "busy", "loaded_instances": [{"id": "busy"}],
     "capabilities": {"vision": True, "reasoning": {"allowed_options": ["off", "on"]}}},
    {"type": "llm", "key": "plain", "loaded_instances": [], "capabilities": {"vision": False}},
    {"type": "embedding", "key": "nomic-embed", "loaded_instances": []},
]


class FakeLMStudio:
    def __init__(self, load_s=10.9, models=MODELS, answer="[POSITIVE]\nA\n[NEGATIVE]\nB"):
        self.calls = []
        self.load_s = load_s
        self.models = models
        self.answer = answer

    def __call__(self, base_url, path, api_key, body=None, timeout=5.0, stream=False):
        self.calls.append((path, body))
        if path == "/api/v1/models":
            return {"models": self.models}
        if path == "/api/v1/chat":
            stats = {"input_tokens": 10, "total_output_tokens": 5, "tokens_per_second": 80.0}
            if self.load_s is not None and body["model"] != "busy":
                stats["model_load_time_seconds"] = self.load_s
            output = [{"type": "reasoning", "content": "hmm"}]
            if self.answer:
                output.append({"type": "message", "content": self.answer})
            return {"model_instance_id": body["model"], "stats": stats, "output": output}
        if path == "/api/v1/models/unload":
            return {"instance_id": body["instance_id"]}
        raise AssertionError(path)

    def chat(self):
        return next(b for p, b in self.calls if p == "/api/v1/chat")

    def unloaded(self):
        return [b["instance_id"] for p, b in self.calls if p == "/api/v1/models/unload"]


class LMStudioTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mod = _comfy.load("llm_prompt_api_node")

    def _write(self, model, fake=None, **kw):
        fake = fake or FakeLMStudio()
        with mock.patch.object(self.mod, "_lmstudio_request", fake), \
             mock.patch.object(self.mod, "_check_load", return_value={}), \
             contextlib.redirect_stdout(io.StringIO()):
            pos, neg, log = self.mod.write_prompt_api(provider="LM Studio", model_name=model,
                                                      user_prompt="x", custom_system_prompt="sys [NEGATIVE]", **kw)
        return fake, pos, neg

    def test_loads_with_context_and_unloads_what_it_loaded(self):
        fake, pos, neg = self._write("melody", quality="normal")
        body = fake.chat()
        self.assertEqual(body["context_length"], 8192)
        self.assertEqual(body["reasoning"], "on")  # off / on model: a thinking level becomes "on"
        self.assertTrue(body["system_prompt"].startswith("sys"))
        self.assertFalse(body["store"])
        self.assertEqual(fake.unloaded(), ["melody"])
        self.assertEqual((pos, neg), ("A", "B"))
        stats = self.mod._run_stats()
        self.assertEqual(stats["model_state"], "unloaded")
        self.assertEqual(stats["reasoning"], "hmm")

    def test_already_loaded_model_is_left_alone(self):
        fake, _, _ = self._write("busy", quality="fast", context_length=16384)
        body = fake.chat()
        self.assertNotIn("context_length", body)  # would load a second copy
        self.assertEqual(body["reasoning"], "off")
        self.assertEqual(fake.unloaded(), [])
        self.assertEqual(self.mod._run_stats()["model_state"], "already loaded, kept")

    def test_unload_switch_off_keeps_model(self):
        fake, _, _ = self._write("melody", unload_after_run=False)
        self.assertEqual(fake.unloaded(), [])
        self.assertEqual(self.mod._run_stats()["model_state"], "loaded by this run, kept")

    def test_recommended_is_thinking_off(self):
        """The 8k context a model is loaded with has no room for long thinking."""
        fake, _, _ = self._write("melody", thinking="recommended")
        self.assertEqual(fake.chat()["reasoning"], "off")
        self.assertEqual(self.mod._run_stats()["sent"]["thinking"], "off")
        fake, _, _ = self._write("melody", thinking="high")
        self.assertEqual((fake.chat()["reasoning"], self.mod._run_stats()["sent"]["thinking"]), ("on", "on"))

    def test_model_without_reasoning_gets_none(self):
        fake, _, _ = self._write("plain", quality="ultra")
        self.assertNotIn("reasoning", fake.chat())

    def test_auto_settings_sends_family_values(self):
        fake, _, _ = self._write("gemma-4-e4b", quality="fast")
        body = fake.chat()
        self.assertEqual((body["temperature"], body["top_p"], body["top_k"]), (1.0, 0.95, 64))
        self.assertEqual(body["repeat_penalty"], 1.0)

    def test_auto_settings_finds_the_family_by_architecture(self):
        # Keys that do not name the family (2026-12-05): LM Studio's architecture does.
        reasoning = {"allowed_options": ["off", "on"], "default": "on"}
        models = [{"type": "llm", "key": "melody1437-26b-a4b-v2.0", "architecture": "gemma4",
                   "loaded_instances": [], "capabilities": {"reasoning": reasoning}},
                  {"type": "llm", "key": "heretic-35b", "architecture": "qwen35moe",
                   "loaded_instances": [], "capabilities": {"reasoning": reasoning}}]
        fake, _, _ = self._write("melody1437-26b-a4b-v2.0", fake=FakeLMStudio(models=models), quality="fast")
        body = fake.chat()
        # Melody's own card (ReadyArt, 2026-12-12): temperature 0.8, top_p 0.95, min_p 0.03; top_k is Gemma 4's.
        self.assertEqual((body["temperature"], body["top_p"], body["top_k"], body["min_p"]), (0.8, 0.95, 64, 0.03))
        fake, _, _ = self._write("heretic-35b", fake=FakeLMStudio(models=models), quality="fast")
        body = fake.chat()
        self.assertEqual((body["temperature"], body["top_p"], body["top_k"]), (0.7, 0.8, 20))

    def test_qwen_a3b_sampling_follows_thinking(self):
        models = [{"type": "llm", "key": "qwen3.6-35b-a3b-uncensored", "architecture": "qwen35moe",
                   "loaded_instances": [],
                   "capabilities": {"reasoning": {"allowed_options": ["off", "on"], "default": "on"}}}]
        fake, _, _ = self._write("qwen3.6-35b-a3b-uncensored", fake=FakeLMStudio(models=models), quality="fast")
        body = fake.chat()
        self.assertEqual(body["reasoning"], "off")
        # Qwen/Qwen3.6-35B-A3B's instruct values (model card, 2026-12-12), presence_penalty included.
        self.assertEqual((body["temperature"], body["top_p"], body["top_k"], body["min_p"], body["repeat_penalty"],
                          body["presence_penalty"]), (0.7, 0.8, 20, 0.0, 1.0, 1.5))
        fake, _, _ = self._write("qwen3.6-35b-a3b-uncensored", fake=FakeLMStudio(models=models), quality="normal")
        body = fake.chat()
        self.assertEqual(body["reasoning"], "on")
        # The card's thinking values for general tasks: 1.0 / 0.95 / 20 / 0 / presence 1.5 / repetition 1.0.
        self.assertEqual((body["temperature"], body["top_p"], body["top_k"], body["min_p"], body["repeat_penalty"],
                          body["presence_penalty"]), (1.0, 0.95, 20, 0.0, 1.0, 1.5))

    def test_no_answer_is_an_error_and_the_model_still_unloads(self):
        # 2026-12-05: thinking filled the 8k context, the answer was empty and the sampler ran without a prompt.
        fake = FakeLMStudio(answer="")
        with self.assertRaisesRegex(RuntimeError, "LM Studio returned no prompt.*Use Fast"):
            self._write("melody", fake=fake, quality="normal")
        self.assertEqual(fake.unloaded(), ["melody"])

    def test_server_down_message(self):
        def down(base_url, path, api_key, body=None, timeout=5.0):
            raise RuntimeError("LM Studio's server does not answer at http://localhost:1234")
        with self.assertRaisesRegex(RuntimeError, "does not answer"):
            self._write("melody", fake=down)

    def test_list_has_only_llms(self):
        with mock.patch.object(self.mod, "_lmstudio_request", FakeLMStudio()), \
             mock.patch.object(self.mod, "_check_load", return_value={}), \
             mock.patch.object(self.mod, "_MODEL_CHECK_FILE"):
            self.mod._MODEL_LIST_CACHE_TS.clear()
            self.assertEqual(self.mod._get_models_for_provider("LM Studio"), ["melody", "busy", "plain"])


class Down:
    """LM Studio's server: refuses until `up` is set (by the fake `lms server start`)."""

    def __init__(self):
        self.up = False
        self.inner = FakeLMStudio()

    def __call__(self, base_url, path, api_key, body=None, timeout=5.0, stream=False):
        if not self.up:
            raise RuntimeError(f"LM Studio's server does not answer at {base_url}")
        return self.inner(base_url, path, api_key, body, timeout)


class LMStudioWakeTest(unittest.TestCase):
    """A stopped LM Studio server is started with its CLI, only when LM Studio is the node's provider."""

    @classmethod
    def setUpClass(cls):
        cls.mod = _comfy.load("llm_prompt_api_node")

    def setUp(self):
        self.mod._LMSTUDIO_WAKE.update(at=0.0, ok=False)
        self.mod._MODEL_LIST_CACHE_TS.clear()
        self.server = Down()
        self.started = []

        def lms(cmd, **kw):
            self.started.append(cmd)
            self.server.up = True
            return mock.Mock(returncode=0, stdout="Success! Server is now running on port 1234", stderr="")
        self.lms = lms
        self.patches = [mock.patch.object(self.mod, "_lmstudio_request", self.server),
                        mock.patch.object(self.mod, "_lmstudio_cli", return_value=r"C:\lms.exe"),
                        mock.patch.object(self.mod, "_check_load", return_value={}),
                        mock.patch.object(self.mod, "_MODEL_CHECK_FILE"),
                        mock.patch("subprocess.run", side_effect=lambda cmd, **kw: self.lms(cmd, **kw)),
                        contextlib.redirect_stdout(io.StringIO())]
        for p in self.patches:
            p.__enter__()

    def tearDown(self):
        for p in reversed(self.patches):
            p.__exit__(None, None, None)

    def test_dropdown_starts_a_stopped_server(self):
        self.assertEqual(self.mod._get_models_for_provider("LM Studio"), ["melody", "busy", "plain"])
        self.assertEqual(self.started, [[r"C:\lms.exe", "server", "start", "--port", "1234"]])

    def test_run_starts_a_stopped_server(self):
        pos, neg, _ = self.mod.write_prompt_api(provider="LM Studio", model_name="melody", user_prompt="x",
                                                custom_system_prompt="sys [NEGATIVE]")
        self.assertEqual((pos, neg), ("A", "B"))
        self.assertEqual(len(self.started), 1)

    def test_model_info_starts_it_and_shows_it_up(self):
        info = self.mod._model_info("LM Studio", "melody")
        self.assertTrue(info["status"]["ok"])
        self.assertEqual(info["lmstudio"]["reasoning"], ["off", "on"])
        self.assertEqual(len(self.started), 1)

    def test_schema_and_status_dots_never_start_it(self):
        self.mod._fetch_schema_live_models()
        self.mod._STATUS_CACHE.clear()
        self.assertFalse(self.mod._provider_status("LM Studio")["ok"])
        self.mod._model_info("Grok (xAI)", "grok-4.7")  # its dots ask every provider
        self.assertEqual(self.started, [])

    def test_a_server_on_another_computer_is_not_started(self):
        self.assertEqual(self.mod._lmstudio_models("http://192.168.1.20:1234", None, wake=True), [])
        self.assertEqual(self.started, [])

    def test_one_try_a_minute(self):
        self.lms = lambda cmd, **kw: (self.started.append(cmd),
                                      mock.Mock(returncode=1, stdout="", stderr="no service"))[1]
        self.assertEqual(self.mod._lmstudio_models("", None, wake=True), [])
        self.assertEqual(self.mod._lmstudio_models("", None, wake=True), [])
        self.assertEqual(len(self.started), 1)

    def test_no_cli_keeps_the_plain_message(self):
        with mock.patch.object(self.mod, "_lmstudio_cli", return_value=None), \
                self.assertRaisesRegex(RuntimeError, "does not answer"):
            self.mod.write_prompt_api(provider="LM Studio", model_name="melody", user_prompt="x")
        self.assertEqual(self.started, [])


class AudioRoutingTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mod = _comfy.load("llm_prompt_api_node")

    def _audio(self, seconds=0.5):
        import torch
        return {"waveform": torch.zeros(1, 1, int(16000 * seconds)), "sample_rate": 16000}

    def test_wav_encoding(self):
        clips = self.mod._audio_to_wav(self._audio())
        self.assertEqual(len(clips), 1)
        self.assertEqual(clips[0][:4], b"RIFF")
        self.assertEqual(self.mod._audio_to_wav(None), [])

    def test_audio_refused_where_untested(self):
        for provider, model in (("Grok (xAI)", "grok-4.7"), ("OpenAI", "gpt-6-luna"),
                                ("Codex (ChatGPT)", "gpt-6-luna"), ("LM Studio", "melody"),
                                ("Claude (Max)", "claude-sonnet-5-5")):
            with self.subTest(provider=provider), self.assertRaisesRegex(ValueError, "cannot take audio"):
                self.mod.write_prompt_api(provider=provider, model_name=model, user_prompt="x",
                                          audio=self._audio())

    def test_audio_reaches_gemini_and_agy(self):
        calls = {}

        def rec(name):
            def fn(*a, **k):
                calls[name] = (a, k)
                return "A"
            return fn
        with mock.patch.multiple(self.mod, _send_gemini_native=rec("gemini"), _send_agy_cli=rec("agy"),
                                 _resolve_api_key=lambda *a, **k: "k"), \
                contextlib.redirect_stdout(io.StringIO()):
            self.mod.write_prompt_api(provider="Gemini", model_name="gemini-3.8-flash", user_prompt="x",
                                      audio=self._audio())
            self.mod.write_prompt_api(provider="Gemini (Antigravity)", model_name="gemini-3.8-flash",
                                      user_prompt="x", audio=self._audio())
        self.assertEqual(len(calls["gemini"][1]["audio"]), 1)
        self.assertEqual(calls["agy"][1]["audio"][0][1], "wav")

    def test_gemma_refuses_audio(self):
        with self.assertRaisesRegex(ValueError, "Gemma"):
            self.mod.write_prompt_api(provider="Gemini", model_name="gemma-4-31b-it", user_prompt="x",
                                      audio=self._audio())


if __name__ == "__main__":
    unittest.main()
