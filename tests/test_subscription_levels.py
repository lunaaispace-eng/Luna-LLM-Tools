"""The four subscriptions (Claude Max, Codex, SuperGrok, Antigravity) follow the same table as the APIs: the level on
the command line, the waiting time, and what the console says. No program is started."""
import contextlib
import io
import json
import re
import subprocess
import unittest
from pathlib import Path
from unittest import mock

import _comfy

ROOT = Path(__file__).resolve().parent.parent


class SubscriptionLevels(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mod = _comfy.load("llm_prompt_api_node")

    def run_cli(self, provider, model, thinking="recommended"):
        """(command, seconds, console) of one write on a subscription."""
        seen = {}
        usage = {"input_tokens": 3, "cache_read_input_tokens": 4000, "cache_creation_input_tokens": 500, "output_tokens": 9}
        answers = {"Claude (Max)": json.dumps({"type": "result", "result": "A", "modelUsage": {}, "usage": usage}),
                   "Codex (ChatGPT)": "", "Grok (SuperGrok)": '{"type": "text", "data": "A"}\n{"type": "end", "usage": {}}',
                   "Gemini (Antigravity)": json.dumps({"event": "result", "result": {"status": "SUCCESS", "response": "A"}})}

        def fake_run(cmd, *, input_text, cwd, timeout, env=None):
            seen.update(cmd=cmd, timeout=timeout)
            if provider == "Codex (ChatGPT)":
                Path(cmd[cmd.index("-o") + 1]).write_text("A", encoding="utf-8")
            return subprocess.CompletedProcess(cmd, 0, answers[provider], "")
        out = io.StringIO()
        with mock.patch.object(self.mod, "_cli_run", fake_run), mock.patch.object(self.mod, "_cli_exe", lambda n: n), \
                mock.patch.object(self.mod, "_codex_writer_home", return_value=""), contextlib.redirect_stdout(out):
            self.mod.write_prompt_api(provider=provider, model_name=model, user_prompt="x", custom_system_prompt="S",
                                      split_output=False, thinking=thinking)
        return seen["cmd"], seen["timeout"], out.getvalue()

    def after(self, cmd, flag):
        return cmd[cmd.index(flag) + 1] if flag in cmd else None

    def test_claude_max(self):
        for model, level in (("claude-sonnet-5-6", "medium"), ("claude-opus-5-6", "medium"), ("claude-fable-5-2", "high"),
                             ("claude-haiku-4-5", None)):
            cmd, seconds, log = self.run_cli("Claude (Max)", model)
            self.assertEqual((self.after(cmd, "--effort"), seconds), (level, 120.0), model)
            self.assertIn(f"thinking={level or 'no control'}", log)
        self.assertEqual(self.mod._run_stats()["tokens_in"], 4503, "kept tokens count as read")

    def test_codex(self):
        for model, level in (("gpt-6-luna", "medium"), ("gpt-6.2-sol", "medium")):
            cmd, seconds, log = self.run_cli("Codex (ChatGPT)", model)
            self.assertIn(f'model_reasoning_effort="{level}"', cmd)
            self.assertEqual(seconds, 120.0)
            self.assertIn(f"thinking={level}", log)
        self.assertIn('model_reasoning_effort="low"', self.run_cli("Codex (ChatGPT)", "gpt-6-luna", "off")[0])

    def test_supergrok(self):
        for thinking, level in (("recommended", "low"), ("off", "low"), ("xhigh", "xhigh")):
            cmd, seconds, log = self.run_cli("Grok (SuperGrok)", "grok-4.7", thinking)
            self.assertEqual((self.after(cmd, "--reasoning-effort"), seconds), (level, 120.0))
            self.assertIn(f"thinking={level}", log)

    def test_antigravity(self):
        for model, thinking, slug in (("gemini-4-neon", "recommended", "gemini-4-neon-medium"),
                                      ("gemini-helium", "xhigh", "gemini-helium-xhigh"),
                                      ("gemini-4-hydrogen", "xhigh", "gemini-4-hydrogen-high"),
                                      ("gemini-3.8-flash", "recommended", "gemini-3.8-flash-medium"),
                                      ("gemini-3.1-pro", "recommended", "gemini-3.1-pro-low"),
                                      ("claude-opus-5-5", "recommended", "claude-opus-5-5-medium"),
                                      ("gpt-6-luna", "off", "gpt-6-luna-none"),
                                      ("gemini-3.8-flash-low", "high", "gemini-3.8-flash-high")):
            cmd, seconds, _ = self.run_cli("Gemini (Antigravity)", model, thinking)
            self.assertEqual(self.after(cmd, "--model"), slug)
            self.assertEqual((self.after(cmd, "--print-timeout"), seconds), ("3600s", 600.0 if slug.endswith("high") else 120.0))

    def test_the_built_in_names(self):
        names = {p: c["fallback_models"] for p, c in self.mod.PROVIDERS.items()}
        gemini4 = ["gemini-4-neon", "gemini-4-hydrogen", "gemini-4-carbon", "gemini-helium"]
        gpt = ["gpt-6.3-astra", "gpt-6.2-sol", "gpt-6.1-terra", "gpt-6-luna"]
        want = {"Gemini": [*gemini4, "gemini-3.5-flash-lite"], "Gemini (Vertex)": [*gemini4, "gemini-3.5-flash-lite"],
                "Gemini (Antigravity)": [*gemini4, "claude-opus-5-5", "claude-sonnet-5-5", "gpt-6.2-sol", "gpt-6-luna"],
                "OpenAI": gpt, "Codex (ChatGPT)": gpt, "Grok (xAI)": ["grok-4.7", "grok-4.3"],
                "Grok (SuperGrok)": ["grok-4.7", "grok-4.7-build-fast"],
                "Anthropic": ["claude-opus-5-6", "claude-sonnet-5-6", "claude-haiku-5-5", "claude-fable-5-2"],
                "Claude (Max)": ["claude-sonnet-5-6", "claude-opus-5-6", "claude-haiku-5-5", "claude-fable-5-2"]}
        self.assertEqual({p: names[p] for p in want}, want)
        self.assertEqual(sum(map(len, want.values())), 38)
        for provider, models in want.items():  # the dropdown shows them all, in this order
            with mock.patch.object(self.mod, "_gemini_hidden_models", return_value={}):
                self.assertEqual(self.mod._filter_models(provider, models), models, provider)

    def test_a_refresh_brings_no_old_model_back(self):
        live = {"Anthropic": ["claude-sonnet-5-5", "claude-opus-5-5", "claude-opus-5-6", "claude-sonnet-5-6", "claude-haiku-5-5",
                              "claude-fable-5-1", "claude-fable-5-2"],
                "OpenAI": ["gpt-4o", "gpt-5.6-sol", "gpt-6-luna", "gpt-6-sol", "gpt-6-astra", "gpt-6.1-terra", "gpt-6.2-sol", "gpt-6.3-astra"],
                "Grok (xAI)": ["grok-4.3", "grok-4.5", "grok-4.6", "grok-4.7", "grok-4.20-0309-reasoning"]}
        for provider, models in live.items():
            self.assertEqual(self.mod._filter_models(provider, models), self.mod.PROVIDERS[provider]["fallback_models"], provider)
        local = ["qwen3.5-9b", "qwen3.8-27b", "gpt-6-luna-copy"]
        for provider in ("LM Studio", "Strata", "Custom"):
            self.assertEqual(self.mod._filter_models(provider, local), local, provider)

    def test_a_saved_older_model_still_runs(self):
        """Its name is in no list; the node takes it, sends it as it is, and knows its levels."""
        cmd, _, log = self.run_cli("Claude (Max)", "claude-opus-5-5", "max")
        self.assertEqual((self.after(cmd, "--model"), self.after(cmd, "--effort")), ("claude-opus-5-5", "max"))
        self.assertIs(self.mod.LLMPromptAPINode.validate_inputs(model_name="claude-opus-5-5"), True)

    def test_the_face_knows_every_provider(self):
        """One without an entry is taken for Custom: Vertex told the user it needs a server URL (2026-12-29)."""
        face = (ROOT / "web" / "llm_prompt_api_face.js").read_text(encoding="utf-8")
        known = dict(re.findall(r'^    "([^"]+)": \["[^"]+", "(\w+)"\],', face, re.M))
        self.assertEqual(set(known), set(self.mod.PROVIDERS))
        self.assertEqual([p for p, kind in known.items() if kind == "custom"], ["Custom"])

    def test_the_page_carries_the_same_names(self):
        js = re.sub(r"//.*", "", (ROOT / "web" / "llm_prompt_api.js").read_text(encoding="utf-8"))
        for provider, cfg in self.mod.PROVIDERS.items():
            block = re.search(r'"%s": \{(.*?)\n    \},' % re.escape(provider), js, re.S)
            self.assertIsNotNone(block, provider)
            listed = re.findall(r'"([^"]+)"', re.search(r"fallback: \[(.*?)\]", block.group(1), re.S).group(1))
            self.assertEqual(listed, cfg["fallback_models"], provider)


if __name__ == "__main__":
    unittest.main()
