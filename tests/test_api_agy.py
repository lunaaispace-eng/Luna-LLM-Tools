"""Luna-LLMPromptAPI: the Antigravity CLI (`agy`) as a bare writer.

agy's own home (~/.gemini) holds the user's plugins, skills, MCP servers and hooks; the node starts it with a fresh
home, the preset as a workspace agent file and the request as one stream-json message on stdin. The token and time
figures in the sender's docstring were measured live 2026-12-04 on agy 1.5.24; no network, CLI or key is touched here.
"""
import base64
import contextlib
import io
import json
import os
import pathlib
import tempfile
import types
import unittest
from unittest import mock

import _comfy

PNG = base64.b64encode(b"\x89PNG\r\n\x1a\nfake").decode()


def _events(result):
    """agy's stream-json output: init, step updates, then the result."""
    return "\n".join(json.dumps(e) for e in (
        {"event": "init", "init": {"model": "gemini-3.8-flash-low", "agent": "luna-writer", "tools": ["view_file"]}},
        {"event": "step_update", "step_update": {"step_index": 1, "state": "ACTIVE", "text_delta": "ANS"}},
        {"event": "result", "result": result},
    )) + "\n"


OK = {"status": "SUCCESS", "response": "ANSWER\n", "num_turns": 1,
      "usage": {"input_tokens": 5642, "output_tokens": 398, "thinking_tokens": 12}}


class AgyBareWriterTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mod = _comfy.load("llm_prompt_api_node")

    def _run(self, messages, audio=None, result=None, stdout=None, effort="low", model="gemini-3.8-flash"):
        seen = {}

        def fake_run(cmd, *, input_text, cwd, timeout, env=None):
            wd = pathlib.Path(cwd)
            home = pathlib.Path(env["USERPROFILE"])
            seen.update(cmd=cmd, env=env, input=input_text, timeout=timeout, cwd=str(wd), home=str(home),
                        agent=(wd / ".agents" / "agents" / "luna-writer.md").read_bytes().decode("utf-8"),
                        files=sorted(p.name for p in wd.iterdir() if p.is_file()),
                        stamp=(home / ".gemini" / "antigravity-cli" / "last_check.timestamp").is_file(),
                        home_items=sorted(str(p.relative_to(home)) for p in home.rglob("*")))
            return types.SimpleNamespace(stdout=stdout if stdout is not None else _events(result or OK),
                                         stderr="", returncode=0)
        with mock.patch.object(self.mod, "_cli_run", fake_run), \
                mock.patch.object(self.mod, "_cli_exe", lambda *a: "agy"), \
                mock.patch.dict(os.environ, {"GEMINI_API_KEY": "secret", "GOOGLE_API_KEY": "secret"}), \
                contextlib.redirect_stdout(io.StringIO()) as out:
            self.mod._run_stats().clear()
            seen["answer"] = self.mod._send_agy_cli(model, messages, 10.0, effort, audio=audio)
        seen["stats"] = dict(self.mod._run_stats())
        seen["out"] = out.getvalue()
        return seen

    def _request(self, seen):
        line = json.loads(seen["input"])
        self.assertEqual(line["event"], "user")
        blocks = line["message"]["content"]
        self.assertEqual([b["type"] for b in blocks], ["text"])  # agy refuses image blocks on stdin
        return blocks[0]["text"]

    def test_runs_in_a_fresh_home_without_the_users_plugins_or_keys(self):
        r = self._run([{"role": "system", "content": "S"}, {"role": "user", "content": "U"}])
        self.assertNotIn("served", r["stats"])
        real_home = str(pathlib.Path.home())
        self.assertEqual(r["env"]["USERPROFILE"], r["env"]["HOME"])
        self.assertNotEqual(os.path.normcase(r["home"]), os.path.normcase(real_home))
        self.assertNotEqual(os.path.normcase(r["home"]), os.path.normcase(r["cwd"]))
        # Only the update-check stamp: no plugins, skills.json, mcp_config.json or hooks.
        self.assertEqual(r["home_items"], [".gemini", os.path.join(".gemini", "antigravity-cli"),
                                           os.path.join(".gemini", "antigravity-cli", "last_check.timestamp")])
        self.assertTrue(r["stamp"])
        self.assertNotIn("GEMINI_API_KEY", r["env"])
        self.assertNotIn("GOOGLE_API_KEY", r["env"])
        self.assertFalse(os.path.exists(r["cwd"]) or os.path.exists(r["home"]))  # both removed afterwards

    def test_works_outside_comfyui_s_repo(self):
        # ComfyUI's temp folder is inside ComfyUI's git repo, whose AGENTS.md agy would read with every call.
        r = self._run([{"role": "user", "content": "U"}])
        temp = os.path.normcase(os.path.realpath(tempfile.gettempdir()))
        for folder in (r["cwd"], r["home"]):
            folder = os.path.normcase(os.path.realpath(folder))
            self.assertFalse(folder.startswith(os.path.normcase(os.path.realpath(_comfy.COMFY))), folder)
            self.assertTrue(folder.startswith(temp), folder)

    def test_command_is_a_writer_not_a_coding_agent(self):
        cmd = self._run([{"role": "user", "content": "U"}], effort="medium")["cmd"]
        for flag in ("--dangerously-skip-permissions", "--mode", "-p"):
            self.assertNotIn(flag, cmd)
        self.assertEqual(cmd[cmd.index("--agent") + 1], "luna-writer")
        self.assertEqual(cmd[cmd.index("--model") + 1], "gemini-3.8-flash-medium")
        self.assertEqual(cmd[cmd.index("--input-format") + 1], "stream-json")
        self.assertEqual(cmd[cmd.index("--output-format") + 1], "stream-json")
        self.assertIn("--disable-slash-commands", cmd)

    def test_the_preset_is_the_agent_and_the_request_goes_on_stdin(self):
        for rules in ("SHORT", "LONG RULE.\n" * 4000):
            r = self._run([{"role": "system", "content": rules}, {"role": "user", "content": "REQUEST"}])
            agent = r["agent"]
            self.assertTrue(agent.startswith("---\n"))
            self.assertNotIn("\r", agent)
            head, body = agent[4:].split("\n---\n", 1)
            self.assertIn("name: luna-writer", head.split("\n"))
            self.assertIn("tools: []", head.split("\n"))  # no tool reaches the model
            self.assertIn("mainAgent: true", head.split("\n"))
            self.assertTrue(body.strip().startswith(rules.strip()))
            self.assertTrue(body.strip().endswith("Reply with only the final answer text."))
            self.assertEqual(self._request(r), "REQUEST")
            self.assertNotIn(rules.strip()[:20], self._request(r))
            self.assertLess(len(" ".join(r["cmd"])), 2000)
            self.assertEqual(r["files"], [])  # no prompt.md for a tool to read

    def test_images_and_audio_get_view_file_and_their_labels(self):
        content = self.mod._build_multimodal_user_content("R", [], [("Image 1 (edit base, 10x6)", PNG)])
        r = self._run([{"role": "user", "content": content}],
                      audio=[(b"RIFF", "wav"), (b"RIFF", "wav", "Song (1.00 s)")])
        self.assertIn('tools: ["view_file"]', r["agent"].split("\n"))
        self.assertEqual(r["files"], ["audio_00.wav", "audio_01.wav", "image_00.png"])
        text = self._request(r)
        self.assertTrue(text.startswith("R"))
        self.assertIn("ATTACHED FILES (in this folder): image_00.png = Image 1 (edit base, 10x6), audio_00.wav, "
                      "audio_01.wav = Song (1.00 s).", text)
        self.assertIn("with view_file", text)

    def test_reads_the_result_event_and_its_usage(self):
        r = self._run([{"role": "user", "content": "U"}])
        self.assertEqual(r["answer"], "ANSWER")
        self.assertEqual((r["stats"]["tokens_in"], r["stats"]["tokens_out"], r["stats"]["reasoning_tokens"]),
                         (5642, 398, 12))
        self.assertIn("prompt=5642, completion=398, thinking=12", r["out"])

    def test_an_error_result_shows_agy_s_own_error(self):
        with self.assertRaises(RuntimeError) as cm:
            self._run([{"role": "user", "content": "U"}],
                      result={"status": "ERROR", "response": "", "error": "model quota exhausted"})
        self.assertIn("model quota exhausted", str(cm.exception))
        with self.assertRaises(RuntimeError) as cm:
            self._run([{"role": "user", "content": "U"}], stdout="Error: not signed in\n")
        self.assertIn("returned no result", str(cm.exception))


if __name__ == "__main__":
    unittest.main()
