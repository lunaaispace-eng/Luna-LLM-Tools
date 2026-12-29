"""Grok in Luna-LLMPromptAPI: effort levels, the thinking note, timeouts, and the SuperGrok CLI call.

No network, CLI or key is touched. The values were measured live 2026-12-02.
"""
import contextlib
import io
import json
import pathlib
import tempfile
import types
import unittest
from unittest import mock

import _comfy


class GrokTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mod = _comfy.load("llm_prompt_api_node")

    # ---- effort levels ----
    def test_effort_per_model(self):
        e = self.mod._grok_effort
        for m in ("grok-4.7", "grok-4.6", "grok-4.20-multi-agent-0309"):
            self.assertEqual([e(m, x) for x in ("none", "low", "medium", "high", "xhigh")],
                             ["low", "low", "medium", "high", "xhigh"], m)
        self.assertEqual(e("grok-4.5", "xhigh"), "high")
        self.assertEqual(e("grok-4.5", "none"), "low")
        self.assertEqual(e("grok-4.3", "none"), "none")  # the only model that turns thinking off
        for m in ("grok-4.20-0309-reasoning", "grok-4.20-0309-non-reasoning"):
            self.assertIsNone(e(m, "medium"), m)

    def test_quality_levels_unchanged(self):
        q = self.mod._request_quality_settings
        for p in ("Grok (xAI)", "Grok (SuperGrok)"):
            self.assertEqual([q(p, "grok-4.7", x)["reasoning_effort"] for x in ("fast", "normal", "quality", "ultra")],
                             ["low", "medium", "high", "xhigh"], p)

    # ---- the thinking note ----
    def test_note_only_at_low_and_medium(self):
        n = self.mod.rules.brief_note
        for p in ("Grok (xAI)", "Grok (SuperGrok)"):
            for level, want in (("low", True), ("medium", True), ("high", False), ("xhigh", False), ("", False),
                                ("off", False)):
                self.assertEqual(bool(n(p, "grok-4.7", level)), want, (p, level))
        for p in ("OpenAI", "Gemini", "Anthropic", "Claude (Max)", "Codex (ChatGPT)", "Custom"):
            self.assertEqual(n(p, "grok-4.7", "medium"), "", p)

    def _system(self, provider, model, **kw):
        got = {}

        def chat(**k):
            got["messages"] = k["messages"]
            return "A"

        def cli(model, messages, timeout, effort):
            got["messages"] = messages
            return "A"
        with mock.patch.multiple(self.mod, _send_chat_completion=chat, _send_grok_cli=cli, _send_codex_cli=cli,
                                 _resolve_api_key=lambda *a, **k: "k"), contextlib.redirect_stdout(io.StringIO()):
            self.mod.write_prompt_api(provider=provider, model_name=model, user_prompt="x", **kw)
        first = got["messages"][0]
        return first["content"] if first["role"] == "system" else None

    def test_note_reaches_the_system_prompt_last(self):
        note = "in your thinking."
        for p in ("Grok (xAI)", "Grok (SuperGrok)"):
            for quality, level in (("fast", "low"), ("normal", "medium")):
                s = self._system(p, "grok-4.7", custom_system_prompt="RULES", quality=quality)
                self.assertTrue(s.startswith("RULES") and s.endswith(self.mod.rules.brief_note(p, "grok-4.7", level)),
                                (p, quality))
            s = self._system(p, "grok-4.7", custom_system_prompt="RULES", quality="quality")
            self.assertTrue(s.endswith("no markdown fences."), s)
            self.assertIsNone(self._system(p, "grok-4.7", quality="fast"))  # no preset, no rules to re-check
        self.assertNotIn(note, self._system("OpenAI", "gpt-6-luna", custom_system_prompt="RULES", quality="quality"))
        self.assertNotIn(note, self._system("Codex (ChatGPT)", "gpt-5.6-sol", custom_system_prompt="RULES",
                                            quality="normal"))

    # ---- timeouts ----
    def _post(self, provider, model, effort, timeout, fail=False):
        seen = []

        class Resp:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def read(self):
                return json.dumps({"model": model, "choices": [{"message": {"content": "A"}, "finish_reason": "stop"}],
                                   "usage": {"prompt_tokens": 5, "completion_tokens": 1, "completion_tokens_details":
                                             {"reasoning_tokens": 77}}}).encode()

        def urlopen(req, timeout):
            seen.append(timeout)
            if fail:
                raise TimeoutError()
            return Resp()
        out = io.StringIO()
        with mock.patch.object(self.mod.urllib.request, "urlopen", urlopen), contextlib.redirect_stdout(out):
            try:
                self.mod._send_chat_completion(
                    provider=provider, base_url="http://x", api_key="k", model=model,
                    messages=[{"role": "user", "content": "x"}], sampling={}, output_format="text",
                    stop_sequences=[], timeout=timeout, reasoning_effort=effort)
            except RuntimeError as e:
                return seen, out.getvalue(), str(e)
        return seen, out.getvalue(), None

    def test_the_waiting_time_is_the_callers(self):
        for eff in ("low", "medium", "high", "xhigh", "default"):
            self.assertEqual(self._post("Grok (xAI)", "grok-4.7", eff, 120.0)[0], [120.0], eff)
        self.assertEqual(self._post("Grok (xAI)", "grok-4.7", "low", 1200.0)[0], [1200.0])
        self.assertEqual(self._post("OpenAI", "gpt-6-luna", "medium", 60.0)[0], [60.0])

    def test_no_second_billed_call_after_a_timeout(self):
        seen, _, err = self._post("Grok (xAI)", "grok-4.7", "medium", 120.0, fail=True)
        self.assertEqual(len(seen), 1)
        self.assertIn("120", err)
        self.assertEqual(len(self._post("Grok (xAI)", "grok-4.20-0309-reasoning", "low", 120.0, fail=True)[0]), 1)
        self.assertEqual(len(self._post("OpenAI", "gpt-6-luna", "none", 10.0, fail=True)[0]), 1)

    def test_console_shows_thinking_tokens(self):
        _, out, _ = self._post("Grok (xAI)", "grok-4.7", "medium", 120.0)
        self.assertIn("reasoning=77 (effort=medium)", out)
        self.assertEqual(self.mod._run_stats()["reasoning_tokens"], 77)

    # ---- the SuperGrok CLI ----
    def _cli(self, messages, effort="medium", payload=None, timeout=10.0, model="grok-4.7"):
        seen = {}

        def fake_run(cmd, *, input_text, cwd, timeout, env=None):
            seen.update(cmd=cmd, timeout=timeout, env=env,
                        files={p.name: p.read_bytes().decode("utf-8") for p in pathlib.Path(cwd).iterdir()})
            events = payload if payload is not None else [
                {"type": "available_commands", "tools": []}, {"type": "thought", "data": "h"}, {"type": "thought", "data": "m"},
                {"type": "text", "data": "ANS"}, {"type": "text", "data": "WER"}, {"type": "end", "stopReason": "end_turn", "usage": {
                    "input_tokens": 400, "cache_read_input_tokens": 87, "output_tokens": 130, "reasoning_tokens": 100}}]
            return types.SimpleNamespace(stdout="\n".join(json.dumps(e) for e in events), stderr="", returncode=0)
        with mock.patch.object(self.mod, "_cli_run", fake_run), \
                mock.patch.object(self.mod, "_cli_exe", lambda *a: "grok"), \
                mock.patch.object(self.mod, "_cli_workdir", lambda: tempfile.TemporaryDirectory()), \
                mock.patch.dict(self.mod.os.environ, {"XAI_API_KEY": "secret", "GROK_API_KEY": "secret"}), \
                contextlib.redirect_stdout(io.StringIO()):
            self.mod._run_stats().clear()
            seen["answer"] = self.mod._send_grok_cli(model, messages, timeout, effort)
        seen["stats"] = dict(self.mod._run_stats())
        return seen

    def test_cli_preset_replaces_the_agent_whatever_its_length(self):
        for rules in ("SHORT", "LONG RULE.\n" * 4000):
            r = self._cli([{"role": "system", "content": rules}, {"role": "user", "content": "REQUEST"}])
            agent = r["files"]["writer.md"]
            head, body = agent[4:].split("\n---\n", 1)
            self.assertTrue(agent.startswith("---\n"))
            self.assertNotIn("\r", agent)
            for line in ("promptMode: full", "tools: []", "discoverSkills: false", "agentsMd: false"):
                self.assertIn(line, head.split("\n"))
            self.assertEqual(body.strip(), rules.strip())
            self.assertEqual(r["files"]["prompt.md"], "REQUEST")
            self.assertLess(len(" ".join(r["cmd"])), 2000)

    def test_cli_runs_without_tools_keys_or_the_machine_s_rules(self):
        r = self._cli([{"role": "system", "content": "S"}, {"role": "user", "content": "U"}])
        cmd, env = r["cmd"], r["env"]
        self.assertNotIn("", cmd)  # `--tools ""` leaves every tool in
        allowed = cmd[cmd.index("--tools") + 1]
        denied = cmd[cmd.index("--disallowed-tools") + 1].split(",")
        self.assertIn(allowed, denied)
        self.assertIn("use_tool", denied)
        self.assertIn("--verbatim", cmd)
        self.assertEqual(cmd[cmd.index("--reasoning-effort") + 1], "medium")
        self.assertNotIn("XAI_API_KEY", env)
        self.assertNotIn("GROK_API_KEY", env)
        for k in ("GROK_CLAUDE_AGENTS_ENABLED", "GROK_CLAUDE_SKILLS_ENABLED", "GROK_CLAUDE_MCPS_ENABLED", "GROK_MEMORY"):
            self.assertEqual(env[k], "0", k)

    def test_cli_effort_timeout_and_stats(self):
        msgs = [{"role": "user", "content": "U"}]
        for eff, sent in (("none", "low"), ("medium", "medium"), ("xhigh", "xhigh")):
            r = self._cli(msgs, effort=eff)
            self.assertEqual(r["cmd"][r["cmd"].index("--reasoning-effort") + 1], sent)
            self.assertEqual(r["timeout"], 10.0)
        r = self._cli(msgs, effort="default", timeout=1200.0)
        self.assertNotIn("--reasoning-effort", r["cmd"])
        self.assertEqual(r["timeout"], 1200.0)
        self.assertEqual(r["answer"], "ANSWER")
        s = r["stats"]
        self.assertNotIn("served", s)
        self.assertEqual((s["tokens_in"], s["tokens_out"], s["reasoning_tokens"], s["reasoning"]), (487, 30, 100, "hm"))
        self.assertEqual(s["tokens_cached"], 87)
        self.assertEqual(r["cmd"][r["cmd"].index("--output-format") + 1], "streaming-json")

    def test_cli_level_the_model_has(self):
        self.assertEqual(self.mod._request_quality_settings("Grok (SuperGrok)", "grok-4.5", "ultra"),
                         {"reasoning_effort": "high"})
        r = self._cli([{"role": "user", "content": "U"}], effort="xhigh", model="grok-4.5")
        self.assertEqual(r["cmd"][r["cmd"].index("--reasoning-effort") + 1], "high")

    def test_cli_errors_are_readable(self):
        msgs = [{"role": "user", "content": "U"}]
        with self.assertRaisesRegex(RuntimeError, "Not logged in"):
            self._cli(msgs, payload=[{"type": "error", "message": "Not logged in"}])
        with self.assertRaisesRegex(RuntimeError, "no answer"):
            self._cli(msgs, payload=[1])
        with self.assertRaisesRegex(RuntimeError, "max_turn_requests"):
            self._cli(msgs, payload=[{"type": "end", "stopReason": "max_turn_requests"}])
        said = {"type": "text", "data": "ANSWER"}
        self.assertEqual(self._cli(msgs, payload=[said, {"type": "end", "usage": "odd"}])["answer"], "ANSWER")
        with self.assertRaisesRegex(RuntimeError, "no answer"):  # it ended before the end: half a text is no answer
            self._cli(msgs, payload=[said])

    def test_cli_timeout_ends_the_children_and_says_so(self):
        import sys
        import time
        child = "import time; time.sleep(30)"
        parent = f"import subprocess, sys; subprocess.run([sys.executable, '-c', {child!r}])"
        t0 = time.perf_counter()
        with self.mod._cli_workdir() as wd:
            with self.assertRaisesRegex(RuntimeError, "sent nothing for 2 s"):
                self.mod._cli_run([sys.executable, "-c", parent], input_text=None, cwd=wd, timeout=2)
        self.assertLess(time.perf_counter() - t0, 12)
        self.assertFalse(pathlib.Path(wd).exists())

    def test_cli_run_passes_stdin_and_output(self):
        import sys
        r = self.mod._cli_run([sys.executable, "-c", "import sys; print(sys.stdin.read()); sys.exit(3)"],
                              input_text="hello", cwd=".", timeout=20)
        self.assertEqual((r.returncode, r.stdout.strip()), (3, "hello"))

    def test_dropped_connection_is_readable(self):
        with mock.patch.object(self.mod.urllib.request, "urlopen", side_effect=ConnectionResetError("gone")), \
                self.assertRaisesRegex(RuntimeError, "Connection to http://x/chat/completions lost"), \
                contextlib.redirect_stdout(io.StringIO()):
            self.mod._send_chat_completion(
                provider="Grok (xAI)", base_url="http://x", api_key="k", model="grok-4.7",
                messages=[{"role": "user", "content": "x"}], sampling={}, output_format="text",
                stop_sequences=[], timeout=5.0)

    def test_cli_template_marks_and_missing_usage(self):
        r = self._cli([{"role": "system", "content": "a ${{ x }} {{ y }} ${% z %}"}, {"role": "user", "content": "U"}],
                      payload=[{"type": "text", "data": "ANSWER"}, {"type": "end"}])
        self.assertIn("a $ {{ x }} {{ y }} $ {% z %}", r["files"]["writer.md"])
        self.assertNotIn("tokens_in", r["stats"])


if __name__ == "__main__":
    unittest.main()
