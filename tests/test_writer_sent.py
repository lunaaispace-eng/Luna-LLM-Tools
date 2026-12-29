"""What really leaves for each maker (Luna-LLMPromptAPI). The HTTP call and both SDK clients are recorders, so these
tests read the request itself, not a setting on its way there. No network, key, CLI or model is touched."""
import contextlib
import io
import json
import unittest
import urllib.error
from types import SimpleNamespace
from unittest import mock

import _comfy

SYS = "You write one prompt. " * 300   # long enough to be kept in a cache
SAMPLING = ("temperature", "top_p", "top_k", "presence_penalty", "frequency_penalty", "min_p", "repeat_penalty",
            "repetition_penalty")
SLIDERS = dict(temperature=0.7, top_p=0.9, top_k=0, presence_penalty=0.3, frequency_penalty=0.3)


class Http:
    """Stands in for urllib's urlopen: keeps each request, answers like an OpenAI-compatible server or raises."""

    def __init__(self, *errors):
        self.errors, self.requests, self.timeouts = list(errors), [], []

    def __call__(self, req, timeout=None):
        self.requests.append(req)
        self.timeouts.append(timeout)
        if self.errors:
            raise self.errors.pop(0)
        body = json.dumps({"model": "m", "choices": [{"message": {"content": "A prompt"}, "finish_reason": "stop"}],
                           "usage": {"prompt_tokens": 5, "completion_tokens": 1}}).encode()
        return contextlib.nullcontext(SimpleNamespace(read=lambda: body))

    @property
    def body(self):
        return json.loads(self.requests[-1].data)

    def header(self, name):
        return {k.lower(): v for k, v in self.requests[-1].header_items()}.get(name)


class Google:
    """Stands in for google.genai.Client."""

    def __init__(self):
        self.calls, self.options = [], []

    def __call__(self, **kw):
        self.options.append(kw.get("http_options"))

        def generate(model, contents, config):
            self.calls.append((model, config))
            part = SimpleNamespace(text="A prompt", thought=False)
            return [SimpleNamespace(candidates=[SimpleNamespace(content=SimpleNamespace(parts=[part]),
                                                                finish_reason="STOP")],
                                    model_version=model, usage_metadata=None)]
        return SimpleNamespace(models=SimpleNamespace(generate_content_stream=generate), close=lambda: None)

    @property
    def config(self):
        return self.calls[-1][1]


class Claude:
    """Stands in for the anthropic client."""

    def __init__(self, *errors):
        self.errors, self.calls, self.clients = list(errors), [], []

    def __call__(self, key, base="", timeout=0.0, max_retries=2):
        self.clients.append((timeout, max_retries))
        msg = SimpleNamespace(content=[SimpleNamespace(type="text", text="A prompt")], stop_reason="end_turn",
                              stop_details=None, model="claude", usage=SimpleNamespace(input_tokens=1, output_tokens=1))

        def stream(**kw):
            self.calls.append(kw)
            if self.errors:
                raise self.errors.pop(0)
            return contextlib.nullcontext(SimpleNamespace(get_final_message=lambda: msg))
        return SimpleNamespace(beta=SimpleNamespace(messages=SimpleNamespace(stream=stream)))


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mod = _comfy.load("llm_prompt_api_node")
        cls.rules = _comfy.load("writer_rules")

    def write(self, provider, model, *, http=None, google=None, claude=None, **kw):
        """One write with recorders in place; returns (recorder, console text)."""
        http, google, claude = http or Http(), google or Google(), claude or Claude()
        kw = {"thinking": "recommended", "custom_system_prompt": SYS, "user_prompt": "a fox", **SLIDERS, **kw}
        out = io.StringIO()
        with mock.patch.object(self.mod.urllib.request, "urlopen", http), \
                mock.patch("google.genai.Client", google), \
                mock.patch.object(self.mod, "_anthropic_client", claude), \
                mock.patch.object(self.mod.time, "sleep"), \
                mock.patch.object(self.mod, "_resolve_api_key", return_value="secret-key-123"), \
                contextlib.redirect_stdout(out):
            try:
                self.mod.write_prompt_api(provider=provider, model_name=model, **kw)
            except RuntimeError as exc:
                self.error = str(exc)
        self.stats = dict(self.mod._run_stats())
        rec = {"Gemini": google, "Gemini (Vertex)": google, "Anthropic": claude}.get(provider, http)
        return rec, out.getvalue()


class SentTests(Base):
    def test_the_recommended_level_leaves(self):
        self.assertEqual(self.write("OpenAI", "gpt-6.3-astra")[0].body["reasoning_effort"], "medium")
        self.assertEqual(self.write("Grok (xAI)", "grok-4.7")[0].body["reasoning_effort"], "low")
        self.assertEqual(self.write("Grok (xAI)", "grok-4.3")[0].body["reasoning_effort"], "none")
        self.assertEqual(self.write("Anthropic", "claude-fable-5-2")[0].calls[0]["output_config"], {"effort": "high"})
        for provider in ("Gemini", "Gemini (Vertex)"):
            for model, level in (("gemini-4-neon", "MEDIUM"), ("gemini-3.5-flash-lite", "MEDIUM"), ("gemini-helium", "MEDIUM")):
                config = self.write(provider, model)[0].config
                self.assertEqual(str(getattr(config.thinking_config.thinking_level, "value",
                                             config.thinking_config.thinking_level)).upper(), level, model)
        self.assertEqual(self.write("Gemini", "gemini-flash-latest")[0].config.thinking_config.thinking_level.value, "MEDIUM")

    def test_claude_off_and_max(self):
        """Haiku 5.5 is the one Claude whose thinking can be off: `disabled`, with the model's own effort."""
        call = self.write("Anthropic", "claude-haiku-5-5", thinking="off")[0].calls[0]
        self.assertEqual((call["thinking"], call["output_config"]), ({"type": "disabled"}, {"effort": "medium"}))
        call = self.write("Anthropic", "claude-sonnet-5-6", thinking="off")[0].calls[0]
        self.assertEqual((call["thinking"]["type"], call["output_config"]), ("adaptive", {"effort": "low"}))
        call = self.write("Anthropic", "claude-opus-5-6", thinking="max")[0].calls[0]
        self.assertEqual((call["thinking"]["type"], call["output_config"]), ("adaptive", {"effort": "max"}))

    def test_the_chosen_level_wins_over_the_old_widgets(self):
        body = self.write("OpenAI", "gpt-6.3-astra", thinking="high", quality="fast", reasoning_effort="low")[0].body
        self.assertEqual(body["reasoning_effort"], "high")
        config = self.write("Gemini", "gemini-4-neon", thinking="low", quality="ultra",
                            gemini_thinking_level="xhigh")[0].config
        self.assertIn("LOW", str(config.thinking_config.thinking_level).upper())

    def test_no_sampling_leaves_for_a_cloud_model(self):
        for provider, model in (("OpenAI", "gpt-6.3-astra"), ("OpenAI", "gpt-6-luna"), ("Grok (xAI)", "grok-4.7"),
                                ("Grok (xAI)", "grok-4.20-0309-non-reasoning")):
            for level in ("recommended", "off"):
                body = self.write(provider, model, thinking=level)[0].body
                self.assertFalse(set(SAMPLING) & set(body), (model, level, body.keys()))
        for provider in ("Gemini", "Gemini (Vertex)"):
            for model in ("gemini-3.8-flash", "gemini-3.1-pro-preview", "gemini-4-neon"):
                config = self.write(provider, model)[0].config
                self.assertEqual((config.temperature, config.top_p, config.top_k), (None, None, None), model)
        self.assertFalse(set(SAMPLING) & set(self.write("Anthropic", "claude-sonnet-5-6")[0].calls[0]))

    def test_own_sampling_is_for_local_servers(self):
        body = self.write("Custom", "m", auto_settings=False, server_url="http://127.0.0.1:9/v1")[0].body
        self.assertEqual((body["temperature"], body["top_p"]), (0.7, 0.9))
        self.assertEqual(self.stats["sent"]["sampling"], "your own")
        for provider, model, level in (("Grok (xAI)", "grok-4.7", "low"), ("OpenAI", "gpt-6-luna", "off")):
            body = self.write(provider, model, auto_settings=False, thinking=level)[0].body
            self.assertFalse(set(SAMPLING) & set(body), model)
            self.assertEqual(self.stats["sent"]["sampling"], "the maker's own")
        for model in ("gemini-3.1-pro-preview", "gemma-4-31b-it"):
            for auto in (True, False):
                self.assertIsNone(self.write("Gemini", model, auto_settings=auto)[0].config.temperature, model)

    def test_openai_keeps_only_the_preset(self):
        body = self.write("OpenAI", "gpt-6.3-astra", images_b64=["AAA"])[0].body
        self.assertEqual(body["prompt_cache_options"], {"mode": "explicit"})
        system, user = body["messages"]
        self.assertEqual([p["type"] for p in system["content"]], ["text"])
        self.assertTrue(system["content"][0]["text"].startswith(SYS.strip()))
        self.assertEqual(system["content"][0]["prompt_cache_breakpoint"], {"mode": "explicit"})
        self.assertNotIn("prompt_cache_breakpoint", json.dumps(user))
        old = self.write("OpenAI", "gpt-5.5")[0].body
        self.assertNotIn("prompt_cache_options", old)
        self.assertIsInstance(old["messages"][0]["content"], str)

    def test_openai_a_short_preset_is_not_marked(self):
        body = self.write("OpenAI", "gpt-6.3-astra", custom_system_prompt="Answer in JSON.")[0].body
        self.assertEqual(body["prompt_cache_options"], {"mode": "explicit"})
        self.assertNotIn("prompt_cache_breakpoint", json.dumps(body))

    def test_claude_keeps_the_preset(self):
        call = self.write("Anthropic", "claude-sonnet-5-6", enable_caching=False)[0].calls[0]
        self.assertEqual(call["system"][0]["cache_control"], {"type": "ephemeral"})

    def test_grok_gets_one_id_per_preset(self):
        one = self.write("Grok (xAI)", "grok-4.7", user_prompt="a")[0].header("x-grok-conv-id")
        two = self.write("Grok (xAI)", "grok-4.7", user_prompt="b")[0].header("x-grok-conv-id")
        other = self.write("Grok (xAI)", "grok-4.7", custom_system_prompt="Another preset")[0].header("x-grok-conv-id")
        self.assertTrue(one)
        self.assertEqual(one, two)
        self.assertNotEqual(one, other)
        self.assertIsNone(self.write("OpenAI", "gpt-6-luna")[0].header("x-grok-conv-id"))

    def test_google_has_no_cache_of_ours(self):
        self.assertFalse(hasattr(self.mod, "_gemini_create_cached_content"))
        for model in ("gemini-4-neon", "gemini-3.1-pro-preview"):
            self.assertIsNone(self.write("Gemini", model, enable_caching=True)[0].config.cached_content)

    def test_the_cache_can_be_switched_off(self):
        call = self.write("Anthropic", "claude-sonnet-5-6", cache="off")[0].calls[0]
        self.assertNotIn("cache_control", json.dumps(call["system"]))
        self.assertEqual(self.stats["sent"]["cache"], "off")
        body = self.write("OpenAI", "gpt-6.3-astra", cache="off")[0].body
        self.assertEqual(body["prompt_cache_options"], {"mode": "explicit"})  # left out, OpenAI writes everything
        self.assertNotIn("prompt_cache_breakpoint", json.dumps(body))
        self.assertEqual(self.stats["sent"]["cache"], "off")

    def test_the_answer_and_its_room_for_thinking(self):
        def limit(provider, model, **kw):
            rec = self.write(provider, model, **kw)[0]
            return (rec.body.get("max_completion_tokens") or rec.body.get("max_tokens") if hasattr(rec, "requests")
                    else rec.calls[0]["max_tokens"] if provider == "Anthropic" else rec.config.max_output_tokens)
        self.assertEqual(limit("OpenAI", "gpt-6.3-astra"), 16384 + 28000)
        self.assertEqual(limit("Grok (xAI)", "grok-4.7", thinking="high"), 16384 + 60000)
        self.assertEqual(limit("Anthropic", "claude-fable-5-2"), 16384 + 60000)
        self.assertEqual(limit("Gemini", "gemini-4-carbon"), 16384 + 28000)
        self.assertEqual(limit("Gemini (Vertex)", "gemini-4-neon", thinking="high"), 65536)
        self.assertEqual(limit("OpenAI", "gpt-6.3-astra", max_tokens=12000), 40000)
        self.assertEqual(limit("Gemini", "gemini-4-carbon", max_tokens=12000), 40000)
        self.assertEqual(limit("Custom", "m", server_url="http://127.0.0.1:9/v1"), 4096)

    def test_waiting_time_is_the_user_s(self):
        for seconds in (120, 60, 600):
            kw = {} if seconds == 120 else {"timeout_seconds": seconds}
            self.assertEqual(self.write("OpenAI", "gpt-6.3-astra", **kw)[0].timeouts, [float(seconds)])
            self.assertEqual(self.write("Grok (xAI)", "grok-4.7", **kw)[0].timeouts, [float(seconds)])
            self.assertEqual(self.write("Anthropic", "claude-sonnet-5-6", **kw)[0].clients[0][0], float(seconds))
            self.assertEqual(self.write("Gemini", "gemini-4-neon", **kw)[0].options[0].timeout, seconds * 1000)
            self.assertEqual(self.stats["sent"]["wait_seconds"], float(seconds))

    def test_a_late_answer_is_not_paid_twice(self):
        import anthropic
        for provider, model in (("OpenAI", "gpt-6.3-astra"), ("Grok (xAI)", "grok-4.7"), ("Custom", "m")):
            http = Http(TimeoutError())
            self.write(provider, model, http=http, server_url="http://127.0.0.1:9/v1")
            self.assertEqual(len(http.requests), 1, provider)
            self.assertIn("120", self.error)
        claude = Claude(anthropic.APITimeoutError(request=None))
        self.write("Anthropic", "claude-sonnet-5-6", claude=claude)
        self.assertEqual((len(claude.calls), claude.clients[0][1]), (1, 0))

    def test_a_busy_provider_is_asked_again(self):
        import anthropic
        for code in (429, 503):
            http = Http(urllib.error.HTTPError("u", code, "busy", {}, io.BytesIO(b"busy")))
            self.write("OpenAI", "gpt-6.3-astra", http=http)
            self.assertEqual(len(http.requests), 2, code)
        busy = anthropic.RateLimitError.__new__(anthropic.RateLimitError)
        busy.message, busy.status_code, busy.response = "busy", 429, None
        claude = Claude(busy)
        self.write("Anthropic", "claude-sonnet-5-6", claude=claude)
        self.assertEqual(len(claude.calls), 2)

    def test_a_failure_is_in_the_log(self):
        reason = json.dumps({"error": {"message": "image exceeds 10 MB maximum secret-key-123 " + "x" * 2000}}).encode()
        http = Http(urllib.error.HTTPError("https://api.openai.com/v1", 400, "bad", {}, io.BytesIO(reason)))
        _, log = self.write("OpenAI", "gpt-6.3-astra", http=http, images_b64=["PICTUREDATA"])
        failed = [line for line in log.splitlines() if "FAILED" in line]
        self.assertEqual(len(failed), 1, log)
        for word in ("OpenAI", "gpt-6.3-astra", "400", "image exceeds 10 MB"):
            self.assertIn(word, failed[0])
        self.assertLess(len(failed[0]), 420)
        self.assertNotIn("secret-key-123", failed[0])
        self.assertNotIn("PICTUREDATA", log)

    def test_sonnet_5_6_has_the_fallback(self):
        for model in ("claude-sonnet-5-6", "claude-opus-5-6", "claude-fable-5-2", "claude-sonnet-5-5"):
            self.assertEqual(self.write("Anthropic", model)[0].calls[0].get("fallbacks"), "default", model)
        self.assertNotIn("fallbacks", self.write("Anthropic", "claude-haiku-5-5")[0].calls[0])

    def test_grok_gets_the_note_with_a_reviewed_preset(self):
        title = "MiniMax H3 T2V Architect"
        system = self.mod.load_system_prompts()[title]
        kw = dict(custom_system_prompt="", system_prompt=title, reviewed_system_prompt=system, split_output=False)
        text = self.write("Grok (xAI)", "grok-4.7", **kw)[0].body["messages"][0]["content"]
        self.assertEqual(text, system + self.rules.brief_note("Grok (xAI)", "grok-4.7", "low"))
        body = self.write("OpenAI", "gpt-6.3-astra", **kw)[0].body
        self.assertEqual(body["messages"][0]["content"][0]["text"], system)

    def test_an_unknown_server_gets_nothing_it_did_not_ask_for(self):
        body = self.write("Custom", "some-model", server_url="http://127.0.0.1:9/v1")[0].body
        self.assertEqual(sorted(body), ["max_tokens", "messages", "model", "stream", "stream_options"])
        self.assertEqual(body["max_tokens"], 4096)


class NodeTests(Base):
    """Luna-LLMPromptAPI itself: the Thinking input, and prompts saved before it existed."""

    def run_node(self, **kw):
        args = dict(provider="OpenAI", model_name="gpt-6.3-astra", server_url="", model_filter="all", system_prompt="None",
                    custom_system_prompt=SYS, user_prompt="x", output_format="text", split_output=False, max_tokens=4096,
                    seed=0, stop_sequences="", gemini_thinking_budget=0, gemini_thinking_level="None", enable_caching=False,
                    disable_thinking=True, timeout_seconds=120, **SLIDERS)
        http = Http()
        with mock.patch.object(self.mod.urllib.request, "urlopen", http), \
                mock.patch.object(self.mod, "_resolve_api_key", return_value="k"), \
                contextlib.redirect_stdout(io.StringIO()):
            out = self.mod.LLMPromptAPINode.execute(**{**args, **kw})
        self.body = http.body
        return http.body["reasoning_effort"], out.ui["llm_stats"][0]

    def test_a_workflow_from_before_the_cache_switch(self):
        """4,096 was the default nobody chose; the old caching switch was off for the same reason."""
        self.run_node(thinking="low")
        self.assertEqual(self.body["max_completion_tokens"], 16384 + 28000)
        self.assertIn("prompt_cache_breakpoint", json.dumps(self.body))
        self.run_node(thinking="low", max_tokens=12000)
        self.assertEqual(self.body["max_completion_tokens"], 40000)
        self.run_node(thinking="low", cache="recommended")   # saved since: 4,096 is what the user typed
        self.assertEqual(self.body["max_completion_tokens"], 4096 + 28000)
        self.run_node(thinking="low", cache="off", max_tokens=0)
        self.assertNotIn("prompt_cache_breakpoint", json.dumps(self.body))
        self.assertEqual(self.body["max_completion_tokens"], 16384 + 28000)

    def test_thinking_wins_over_the_old_widgets(self):
        effort, stats = self.run_node(thinking="high", quality="fast", reasoning_effort="low")
        self.assertEqual((effort, stats["sent"]["thinking"], stats["level"]), ("high", "high", "high"))
        self.assertEqual(self.run_node(thinking="recommended", quality="ultra", reasoning_effort="xhigh")[0], "medium")

    def test_a_prompt_saved_before_thinking_keeps_its_choice(self):
        self.assertEqual(self.run_node(quality="custom", reasoning_effort="high")[0], "high")
        self.assertEqual(self.run_node(quality="fast", reasoning_effort="low")[0], "medium")   # nobody chose fast
        self.assertEqual(self.run_node(quality="ultra", reasoning_effort="low")[0], "high")
        self.assertEqual(self.run_node(reasoning_effort="high")[0], "high")
        self.assertEqual(self.run_node()[0], "medium")


class FaceTests(Base):
    """/llm_prompt_api/model_info, from which the node's face draws the Thinking row and its line."""

    def info(self, provider, model, own=False):
        with mock.patch.object(self.mod, "_provider_status", return_value={"ok": True, "text": ""}), \
                mock.patch.object(self.mod, "_resolve_api_key", return_value="k"):
            return self.mod._model_info(provider, model, own_sampling=own)

    def test_the_face_shows_what_the_run_sends(self):
        for provider in AgreementTests.LEVEL:
            for model in self.mod.PROVIDERS[provider]["fallback_models"]:
                info = self.info(provider, model)
                self.assertEqual(set(info["sent"]), {"recommended", "on", *self.rules.LEVELS})
                for chosen in ("recommended", *info["thinking"]["options"], "xhigh", "off"):
                    with self.subTest(provider=provider, model=model, chosen=chosen):
                        self.write(provider, model, thinking=chosen)
                        self.assertEqual(info["sent"][chosen], self.stats["sent"])

    def test_only_the_model_s_own_levels(self):
        info = self.info("Grok (xAI)", "grok-4.5")
        self.assertEqual(info["thinking"], {"options": ["low", "medium", "high"], "recommended": "low"})
        self.assertIn("not on this model", info["sent"]["xhigh"]["note"])
        self.assertEqual(self.info("Claude (Max)", "claude-haiku-4-5")["thinking"], {"options": [], "recommended": ""})
        self.assertEqual(info["levels"], {"fast": "low", "normal": "medium", "quality": "high", "ultra": "high"})
        self.assertNotIn("sampling", info)

    def test_the_panel_gets_the_model_s_settings(self):
        for provider, cfg in self.mod.PROVIDERS.items():
            for model in cfg["fallback_models"]:
                if cfg.get("native_protocol") == "lmstudio":
                    continue
                with self.subTest(provider=provider, model=model):
                    self.assertEqual(self.info(provider, model)["settings"], self.rules.settings(provider, model))
        self.assertEqual(self.info("Custom", "m", own=True)["sent"]["low"]["sampling"], "your own")
        self.assertEqual(self.info("Grok (xAI)", "grok-4.7", own=True)["sent"]["low"]["sampling"], "the maker's own")
        with mock.patch.object(self.mod, "_provider_status", return_value={"ok": True, "text": ""}):
            info = self.mod._model_info("Anthropic", "claude-opus-5-6", keep=False)
        self.assertIn("nothing kept", info["sent"]["low"]["summary"])

    def test_every_shown_setting_works(self):
        """Another value in the panel is another request: nothing is shown that does nothing. The panel's rows for the
        node's own work (format, split, check, pictures, video, the list filter) have tests of their own."""
        other = {"thinking": "low", "cache": "off", "max_tokens": 9000, "stop_sequences": "END", "timeout_seconds": 300,
                 "auto_settings": False}
        nodes_own = {"output_format", "split_output", "validate", "vision_mp", "model_filter", "video_input_mode",
                     "video_sample_frames", "gemini_video_fps", "server_url"}

        def request(provider, model, **kw):
            rec = self.write(provider, model, server_url="http://127.0.0.1:9/v1" if provider == "Custom" else "", **kw)[0]
            if hasattr(rec, "requests"):
                return rec.requests[-1].data, rec.timeouts
            if provider == "Anthropic":
                return repr(rec.calls), repr(rec.clients)
            return repr(rec.config), rec.options[-1].timeout
        for provider in ("OpenAI", "Grok (xAI)", "Anthropic", "Gemini", "Gemini (Vertex)", "Custom"):
            for model in (["some-model"] if provider == "Custom" else self.mod.PROVIDERS[provider]["fallback_models"]):
                start = self.rules.settings(provider, model)
                was = request(provider, model)
                for name, about in start.items():
                    if name in nodes_own or "default" not in about:
                        continue
                    kw = {name: other[name]} if name in other else {name: 0.4 if name != "top_k" else 33, "auto_settings": False}
                    if name == "thinking" and self.rules.thinking(provider, model).recommended == "low":
                        kw = {name: "medium"}
                    with self.subTest(provider=provider, model=model, setting=name):
                        self.assertNotEqual(request(provider, model, **kw), was)


class AgreementTests(Base):
    """The record of a run, the console and the request name the same level."""

    LEVEL = {"OpenAI": lambda r: r.body.get("reasoning_effort"), "Grok (xAI)": lambda r: r.body.get("reasoning_effort"),
             "Anthropic": lambda r: "off" if (r.calls[0].get("thinking") or {}).get("type") == "disabled" else (
                 r.calls[0].get("output_config") or {}).get("effort"),
             "Gemini": lambda r: r.config.thinking_config and r.config.thinking_config.thinking_level,
             "Gemini (Vertex)": lambda r: r.config.thinking_config and r.config.thinking_config.thinking_level}

    def test_record_console_and_request_agree(self):
        for provider, read in self.LEVEL.items():
            for model in self.mod.PROVIDERS[provider]["fallback_models"]:
                for chosen in ("recommended", *self.rules.LEVELS):
                    with self.subTest(provider=provider, model=model, chosen=chosen):
                        rec, log = self.write(provider, model, thinking=chosen)
                        went = read(rec)
                        went = str(getattr(went, "value", went) or "").lower()
                        want = self.rules.sent(provider, model, chosen)
                        self.assertEqual(self.stats["sent"], want)
                        shown = "" if want["thinking"] in ("no control", "the maker's own") else want["thinking"]
                        self.assertEqual({"none": "off"}.get(went, went), shown)
                        self.assertIn(f"thinking={want['thinking']}", log)


if __name__ == "__main__":
    unittest.main()
