"""The writer interface other packs use (`luna_writer_api.py`).

Loaded through `tests/_comfy.py`, so the interface and these tests share one `llm_prompt_node._RUNNER_LOCK`.
`_RUNNER.generate` is replaced by a recorder: no test loads a model or touches the GPU.
"""
import contextlib
import inspect
import io
import sys
import threading
import unittest
from unittest import mock

from PIL import Image

import _comfy


def _img(color=(200, 30, 30)):
    return Image.new("RGB", (16, 12), color)


class WriterApiTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.api = _comfy.load("luna_writer_api")
        cls.node = _comfy.load("llm_prompt_node")
        cls.api_node = _comfy.load("llm_prompt_api_node")

    def _gguf(self, reply=("A", "B", "log"), **over):
        seen = {}

        def fake_generate(**kw):
            seen.update(kw)
            seen["locked"] = self.node._RUNNER_LOCK.locked()
            return reply
        kw = dict(model="Qwen3-VL-8B.gguf", request="make the scarf red", context="CTX",
                  images=[("Image 1 — canvas", _img()), ("Image 2 — fabric", _img((0, 0, 255)))],
                  width=0, height=0, split_output=True, thinking=False,
                  system_prompt="Edit Rewrite - Luna-GeminiImage", preset_text="gemini edit")
        kw.update(over)
        with mock.patch.object(self.node._RUNNER, "generate", fake_generate), \
                contextlib.redirect_stdout(io.StringIO()):
            out = self.api.write_gguf(**kw)
        return out, seen

    def test_version(self):
        self.assertEqual(self.api.API_VERSION, 5)

    def test_asking_never_sends_lm_studios_token_to_another_address(self):
        """A question is asked without a press, while the address may still be typed. Only a run sends the token there."""
        node, asked = self.api_node, []
        record = {"key": "own-model", "capabilities": {"reasoning": {"allowed_options": ["off", "on"], "default": "on"}}}

        def models(base, key=None, wake=False):
            asked.append((base, key, wake))
            return [record]
        own = node.PROVIDERS["LM Studio"]["base_url"].rstrip("/")
        with mock.patch.object(node, "_lmstudio_models", models), mock.patch.object(node, "_resolve_api_key", return_value="made-up"):
            for url in ("", own + "/", "http://192.168.1.20:1234/v1"):
                self.api.thinking_levels(provider="LM Studio", model_name="own-model", server_url=url)
                self.api.sent_settings(provider="LM Studio", model_name="own-model", server_url=url)
            node._local_facts("LM Studio", "own-model", "http://192.168.1.20:1234/v1")
        self.assertEqual(asked, [(own, "made-up", False)] * 4 + [("http://192.168.1.20:1234/v1", "", False)] * 2
                         + [("http://192.168.1.20:1234/v1", "made-up", True)])

    def test_a_model_lm_studio_does_not_list_is_not_known(self):
        """Its server is off or has no such model. "No levels" would be a guess: a run starts the server and may think."""
        with mock.patch.object(self.api_node, "_lmstudio_models", lambda *a, **k: []):
            self.assertIs(self.api.thinking_levels(provider="LM Studio", model_name="own-model")["known"], False)
        with mock.patch.object(self.api_node, "_lmstudio_models", lambda *a, **k: [{"key": "own-model"}]):
            self.assertNotIn("known", self.api.thinking_levels(provider="LM Studio", model_name="own-model"))

    def test_the_rules_are_the_writers_own(self):
        """Version 5, for Luna Director: which levels a model has, what a request gets, what an old choice means."""
        rules = self.api_node.rules
        ask = dict(provider="Grok (xAI)", model_name="grok-4.5")
        self.assertEqual(self.api.thinking_levels(**ask), {"options": ["low", "medium", "high"], "recommended": "low"})
        self.assertEqual(self.api.sent_settings(**ask), rules.sent("Grok (xAI)", "grok-4.5", "recommended"))
        self.assertIn("not on this model", self.api.sent_settings(**ask, thinking="xhigh")["note"])
        self.assertEqual(self.api.brief_note(**ask, thinking="recommended"), rules.brief_note("Grok (xAI)", "grok-4.5", "low"))
        self.assertEqual(self.api.brief_note(**ask, thinking="high"), "")
        saved = {"quality": "fast", "reasoning_effort": "high", "vision_mp": 0}
        self.assertEqual(self.api.legacy_thinking(provider="OpenAI", model_name="gpt-6.3-astra", saved=saved), "high")

    def test_other_packs_keep_the_levels_they_know(self):
        """Luna Director's list of 28 December has no max and no ultra and would refuse them; off is new on Claude."""
        for provider, model, want in (("Anthropic", "claude-haiku-5-5", ["low", "medium", "high", "xhigh"]),
                                      ("Codex (ChatGPT)", "gpt-6.2-sol", ["low", "medium", "high", "xhigh"]),
                                      ("OpenAI", "gpt-6-luna", ["off", "low", "medium", "high", "xhigh"]),
                                      ("Gemini (Antigravity)", "claude-opus-5-5", ["low", "medium", "high"])):
            self.assertEqual(self.api.thinking_levels(provider=provider, model_name=model),
                             {"options": want, "recommended": "medium"}, model)

    def test_the_rules_know_local_profiles(self):
        with mock.patch.object(self.api_node, "_strata_profile_cfg", return_value={"family": "glimmer", "reasoning_effort": "high"}):
            self.assertEqual(self.api.thinking_levels(provider="Strata", model_name="g")["recommended"], "high")
            self.assertEqual(self.api.sent_settings(provider="Strata", model_name="glimmer-x")["sampling"], "the model card's")
        record = [{"key": "q", "architecture": "qwen35", "capabilities": {"reasoning": {"allowed_options": ["off", "on"]}}}]
        with mock.patch.object(self.api_node, "_lmstudio_models", return_value=record) as asked:
            self.assertEqual(self.api.thinking_levels(provider="LM Studio", model_name="q"),
                             {"options": ["off", "on"], "recommended": "off"})
            self.assertFalse(asked.call_args.kwargs.get("wake"), "asking for the levels starts no server")

    def test_unload_gguf_clears_runner(self):
        runner = self.node._RUNNER
        calls, held = [], []

        def fake_clear(comfy_models=True):
            calls.append(comfy_models)
            held.append(self.node._RUNNER_LOCK.locked())
            runner.llm = None
        with mock.patch.object(runner, "llm", object()), mock.patch.object(runner, "clear", fake_clear):
            self.assertTrue(self.api.unload_gguf())
        self.assertEqual((calls, held), ([False], [True]), "cleared once, under the lock, ComfyUI part off")
        self.assertFalse(self.node._RUNNER_LOCK.locked())

    def test_unload_gguf_noop_when_nothing_loaded(self):
        runner = self.node._RUNNER
        with mock.patch.object(runner, "llm", None), mock.patch.object(runner, "clear") as clear, \
                mock.patch.object(self.node, "_comfy_unload_caches") as comfy:
            self.assertFalse(self.api.unload_gguf())
        clear.assert_not_called()
        comfy.assert_not_called()
        self.assertFalse(self.node._RUNNER_LOCK.locked())

    def test_unload_gguf_never_unloads_comfy_models(self):
        runner = self.node._RUNNER
        llm = mock.Mock()
        with mock.patch.object(runner, "llm", llm), mock.patch.object(runner, "chat_handler", None), \
                mock.patch.object(self.node, "_comfy_unload_caches") as comfy:
            self.assertTrue(self.api.unload_gguf())
            self.assertIsNone(runner.llm)
        llm.close.assert_called_once()
        comfy.assert_not_called()
        # clear() keeps its old behaviour for its existing callers
        with mock.patch.object(self.node, "_comfy_unload_caches") as comfy:
            runner.clear()
        comfy.assert_called_once()

    def test_unload_gguf_skips_when_lock_held(self):
        runner = self.node._RUNNER
        with mock.patch.object(runner, "llm", object()), mock.patch.object(runner, "clear") as clear:
            self.node._RUNNER_LOCK.acquire()
            try:
                result = []
                t = threading.Thread(target=lambda: result.append(self.api.unload_gguf(lock_wait=0.05)))
                t.start()
                t.join(5)
            finally:
                self.node._RUNNER_LOCK.release()
        self.assertEqual(result, [False])
        clear.assert_not_called()

    def test_quality_settings_are_the_api_nodes_own(self):
        self.assertEqual(self.api.quality_levels(), ["fast", "normal", "quality", "ultra"])
        for provider, model in (("OpenAI", "gpt-6-luna"), ("Gemini (Vertex)", "gemini-3.8-flash"),
                                ("Grok (xAI)", "grok-4.7"), ("Claude (Max)", "claude-sonnet-5-5"), ("Custom", "x")):
            for q in ("fast", "normal", "quality", "ultra", "custom"):
                self.assertEqual(self.api.quality_settings(provider=provider, model_name=model, quality=q),
                                 self.api_node._request_quality_settings(provider, model, q))
        # The senders' per-model rules apply: what the node itself would send for that model.
        qs = lambda p, m, q: self.api.quality_settings(provider=p, model_name=m, quality=q)
        self.assertEqual(qs("OpenAI", "gpt-4o", "normal"), {}, "no reasoning setting on a chat model")
        self.assertEqual(qs("OpenAI", "gpt-6-astra", "fast"), {"reasoning_effort": "low"}, "astra has no 'none'")
        self.assertEqual(qs("OpenAI", "gpt-6-luna", "fast"), {"reasoning_effort": "none"})
        self.assertEqual(qs("OpenAI", "gpt-5-mini", "fast"), {"reasoning_effort": "low"})
        self.assertEqual(qs("Grok (xAI)", "grok-4.5", "ultra"), {"reasoning_effort": "high"})
        self.assertEqual(qs("Grok (xAI)", "grok-4.20-0309-reasoning", "ultra"), {})
        self.assertEqual(qs("Gemini", "gemini-2.5-flash", "normal"), {}, "2.5 refuses thinking_level")
        self.assertEqual(qs("Gemini", "gemini-3.1-flash-image", "ultra"), {})
        self.assertEqual(qs("Gemini", "gemini-flash-latest", "ultra"), {"gemini_thinking_level": "high"})
        anthropic = [self.api.quality_settings(provider="Anthropic", model_name="claude-opus-5-5", quality=q)
                     for q in ("fast", "normal", "quality", "ultra")]
        self.assertEqual([s["reasoning_effort"] for s in anthropic], ["low", "medium", "high", "xhigh"])
        self.assertEqual(self.api.quality_settings(provider="Gemini (Vertex)", model_name="gemini-3.8-flash",
                                                   quality="normal"), {"gemini_thinking_level": "medium"})

    def test_presets_and_providers_delegate(self):
        with mock.patch.object(self.node, "load_system_prompts", lambda: {"T": "text"}):
            self.assertEqual(self.api.presets(), {"T": "text"})
        self.assertEqual(self.api.api_providers(), list(self.api_node.PROVIDERS))

    def test_provider_env_vars(self):
        names = self.api.provider_env_vars()
        self.assertEqual(len(names), len(set(names)))
        for cfg in self.api_node.PROVIDERS.values():
            env = cfg.get("env_var")
            for name in (env if isinstance(env, list) else [env] if env else []):
                self.assertIn(name, names)

    def test_gguf_models_rescans(self):
        with mock.patch.object(self.node, "_refresh_model_list", lambda: {"b.gguf": {}, "a.gguf": {}}):
            self.assertEqual(self.api.gguf_models(), ["a.gguf", "b.gguf"])

    def test_write_api_passes_through(self):
        seen = {}

        def fake(**kw):
            seen.update(kw)
            return ("P", "N", "L")
        with mock.patch.object(self.api_node, "write_prompt_api", fake):
            out = self.api.write_api(provider="Gemini", model_name="m", user_prompt="u")
        self.assertEqual(out, ("P", "N", "L"))
        self.assertEqual(seen, {"provider": "Gemini", "model_name": "m", "user_prompt": "u"})

    def test_cli_providers(self):
        cli = self.api.cli_providers()
        self.assertEqual(list(cli), ["Claude (Max)", "Codex (ChatGPT)", "Grok (SuperGrok)", "Gemini (Antigravity)"])
        for name, models in cli.items():
            self.assertEqual(models, self.api_node.PROVIDERS[name]["fallback_models"])
        self.assertNotIn("gpt-6-astra", cli["Codex (ChatGPT)"])

    def test_chat_sends_text_as_given(self):
        seen = {}

        def fake(model, messages, timeout, effort):
            seen.update(model=model, messages=messages, timeout=timeout, effort=effort)
            return '{"scenes": [1, 2]}\n\nsecond paragraph'
        with mock.patch.object(self.api_node, "_send_codex_cli", fake):
            out = self.api.chat(provider="Codex (ChatGPT)", model_name="gpt-6-luna", user_prompt="Return JSON.")
        self.assertEqual(out, '{"scenes": [1, 2]}\n\nsecond paragraph')
        self.assertEqual(seen["messages"], [{"role": "user", "content": "Return JSON."}])
        self.assertEqual((seen["model"], seen["timeout"], seen["effort"]), ("gpt-6-luna", 300.0, "low"))

    def test_chat_system_and_images(self):
        seen = {}

        def fake(model, messages, timeout, effort):
            seen["messages"] = messages
            return "ok"
        with mock.patch.object(self.api_node, "_send_claude_cli", fake):
            self.api.chat(provider="Claude (Max)", model_name="claude-sonnet-5-5", user_prompt="Describe.",
                          system_prompt=" Be brief. ", images_b64=["QUJD", ""], timeout_seconds=60,
                          reasoning_effort="medium")
        system, user = seen["messages"]
        self.assertEqual(system, {"role": "system", "content": "Be brief."})
        self.assertEqual(user["content"][0], {"type": "text", "text": "Describe."})
        self.assertEqual([p["image_url"]["url"] for p in user["content"][1:]], ["data:image/png;base64,QUJD"])

    def test_chat_routes_each_cli(self):
        for name, sender in (("Grok (SuperGrok)", "_send_grok_cli"), ("Gemini (Antigravity)", "_send_agy_cli")):
            with mock.patch.object(self.api_node, sender, lambda *a, _n=name, **k: _n):
                self.assertEqual(self.api.chat(provider=name, model_name="m", user_prompt="u"), name)

    def test_chat_refuses_api_providers(self):
        with self.assertRaises(ValueError):
            self.api.chat(provider="Gemini", model_name="m", user_prompt="u")

    def test_write_gguf_media_and_lock(self):
        out, kw = self._gguf()
        self.assertEqual(out, ("A", "B", "log"))
        self.assertTrue(kw["locked"])
        self.assertFalse(self.node._RUNNER_LOCK.locked())
        media = kw["media_override"]
        self.assertEqual([m["type"] for m in media], ["text", "image_url"] * 2)
        self.assertEqual(media[0]["text"], "Image 1 — canvas")
        self.assertTrue(media[1]["image_url"]["url"].startswith("data:image/jpeg;base64,"))
        self.assertEqual((kw["model_name"], kw["user_prompt"], kw["context"]),
                         ("Qwen3-VL-8B.gguf", "make the scarf red", "CTX"))
        self.assertEqual((kw["system_prompt"], kw["custom_system_prompt"]),
                         ("Edit Rewrite - Luna-GeminiImage", "gemini edit"))
        self.assertEqual(kw["output_format"], "text")

    def test_gguf_kwargs_cover_generate_signature(self):
        with contextlib.redirect_stdout(io.StringIO()):
            kw = self.api.gguf_kwargs(model="q.gguf", request="r", context="C", media=[], width=0, height=0,
                                      split_output=True, thinking=False, overrides={"n_ctx": 8192, "seed": 7})
        sig = inspect.signature(self.node._LLMRunner.generate)
        required = [n for n, p in sig.parameters.items() if n != "self" and p.default is inspect.Parameter.empty]
        for name in required:
            self.assertIn(name, kw)
        self.assertTrue(set(kw) <= set(sig.parameters))
        self.assertEqual((kw["n_ctx"], kw["seed"]), (8192, 7))

    def test_gguf_thinking(self):
        _, kw = self._gguf(thinking=False)
        self.assertTrue(kw["disable_thinking"])
        self.assertTrue(kw["auto_settings"])
        _, kw = self._gguf(thinking=True)
        self.assertFalse(kw["disable_thinking"])
        self.assertFalse(kw["auto_settings"])
        # A thinking write gets the card's values for what it sends: two pictures here, so Qwen3-VL's "VL" set.
        resolved = self.node._resolve_model_settings(self.node._gguf_family_name("Qwen3-VL-8B.gguf"), thinking=True,
                                                     pictures=True)
        self.assertEqual((kw["temperature"], kw["top_p"], kw["presence_penalty"]),
                         (resolved["temperature"], resolved["top_p"], resolved["presence_penalty"]))
        self.assertEqual(resolved["temperature"], 0.7)

    def test_gguf_busy(self):
        lock = self.node._RUNNER_LOCK
        calls = []
        self.assertTrue(lock.acquire(timeout=1))
        try:
            with mock.patch.object(self.node._RUNNER, "generate", lambda **kw: calls.append(kw)):
                with self.assertRaises(self.api.WriterBusy):
                    self.api.write_gguf(model="q.gguf", request="r", context="", images=[], width=0, height=0,
                                        split_output=True, thinking=False, lock_wait=0.05)
        finally:
            lock.release()
        self.assertEqual(calls, [])

    def test_lock_released_after_failure(self):
        def boom(**kw):
            raise RuntimeError("model failed")
        with mock.patch.object(self.node._RUNNER, "generate", boom), contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaises(RuntimeError):
                self.api.write_gguf(model="q.gguf", request="r", context="", images=[], width=0, height=0,
                                    split_output=True, thinking=False)
        self.assertFalse(self.node._RUNNER_LOCK.locked())

    def test_guard_runs_inside_the_lock(self):
        seen = []

        @contextlib.contextmanager
        def guard():
            seen.append(("enter", self.node._RUNNER_LOCK.locked()))
            yield
            seen.append(("exit", self.node._RUNNER_LOCK.locked()))
        self._gguf(guard=guard)
        self.assertEqual(seen, [("enter", True), ("exit", True)])

    def test_register_first_wins(self):
        saved = sys.modules.pop("luna_writer_api", None)
        try:
            self.api.register()
            self.assertIs(sys.modules["luna_writer_api"], self.api)
            other = object()
            sys.modules["luna_writer_api"] = other
            self.api.register()
            self.assertIs(sys.modules["luna_writer_api"], other)
        finally:
            sys.modules.pop("luna_writer_api", None)
            if saved is not None:
                sys.modules["luna_writer_api"] = saved


if __name__ == "__main__":
    unittest.main()
