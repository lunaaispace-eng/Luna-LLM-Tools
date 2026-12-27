"""Luna-LLMPromptAPI: the Codex CLI (`codex exec`) as a bare writer, and where every CLI route works.

The token figures in the sender's docstring were measured live 2026-12-04 on codex-cli 0.169.0; no network, CLI or
key is touched here.
"""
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


class CodexBareWriterTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mod = _comfy.load("llm_prompt_api_node")

    def _run(self, messages, effort="low", answer="ANSWER", usage=None):
        seen = {}

        def fake_run(cmd, *, input_text, cwd, timeout, env=None):
            wd = pathlib.Path(cwd)
            instr =next(v.split("=", 1)[1] for v in cmd if str(v).startswith("model_instructions_file="))
            seen.update(cmd=cmd, env=env, input=input_text, cwd=str(wd),
                        instructions=pathlib.Path(json.loads(instr)).read_text(encoding="utf-8"),
                        files=sorted(p.name for p in wd.iterdir()))
            pathlib.Path(cmd[cmd.index("-o") + 1]).write_text(answer, encoding="utf-8")
            events = [{"type": "thread.started"}, {"type": "turn.started"},
                      {"type": "item.completed", "item": {"type": "agent_message", "text": answer}},
                      {"type": "turn.completed", "usage": usage or {"input_tokens": 9496, "output_tokens": 303,
                                                                    "reasoning_output_tokens": 40}}]
            return types.SimpleNamespace(stdout="\n".join(json.dumps(e) for e in events), stderr="",
                                         returncode=0)
        with mock.patch.object(self.mod, "_cli_run", fake_run), \
                mock.patch.object(self.mod, "_cli_exe", lambda *a: "codex"), \
                mock.patch.dict(os.environ, {"OPENAI_API_KEY": "secret", "CODEX_API_KEY": "secret"}), \
                contextlib.redirect_stdout(io.StringIO()) as out:
            self.mod._run_stats().clear()
            seen["answer"] = self.mod._send_codex_cli("gpt-6-luna", messages, 10.0, effort)
        seen["stats"] = dict(self.mod._run_stats())
        seen["out"] = out.getvalue()
        return seen

    def test_the_preset_replaces_codex_s_instructions(self):
        r = self._run([{"role": "system", "content": "PRESET RULES"}, {"role": "user", "content": "REQUEST"}])
        self.assertNotIn("served", r["stats"])
        self.assertTrue(r["instructions"].startswith("PRESET RULES"))
        self.assertIn("Reply with only the final answer text.", r["instructions"])
        self.assertEqual(r["input"], "REQUEST")  # the preset is not pasted into the request any more

    def test_runs_without_the_user_s_config_skills_or_agent_features(self):
        r = self._run([{"role": "user", "content": "U"}])
        cmd = r["cmd"]
        for flag in ("--ignore-user-config", "--ignore-rules", "--ephemeral", "--skip-git-repo-check", "--json"):
            self.assertIn(flag, cmd)
        self.assertEqual(cmd[cmd.index("-s") + 1], "read-only")
        values = [cmd[i + 1] for i, v in enumerate(cmd) if v == "-c"]
        for value in ("project_doc_max_bytes=0", "skills.max_context_tokens=1", 'web_search="disabled"',
                      'model_reasoning_effort="low"'):
            self.assertIn(value, values)
        disabled = [cmd[i + 1] for i, v in enumerate(cmd) if v == "--disable"]
        for feature in ("memories", "plugins", "hooks", "skill_search", "shell_tool", "multi_agent"):
            self.assertIn(feature, disabled)
        for flag in ("--dangerously-bypass-approvals-and-sandbox", "--yolo", "--trust"):
            self.assertNotIn(flag, cmd)
        self.assertNotIn("OPENAI_API_KEY", r["env"])
        self.assertNotIn("CODEX_API_KEY", r["env"])

    def test_images_still_go_with_i(self):
        content =self.mod._build_multimodal_user_content("R", [], [("Image 1 (edit base, 10x6)", "iVBORw0KGgo=")])
        r = self._run([{"role": "user", "content": content}])
        images = [r["cmd"][i + 1] for i, v in enumerate(r["cmd"]) if v == "-i"]
        self.assertEqual([pathlib.Path(p).name for p in images], ["image_00.png"])
        self.assertIn("Image 1 (edit base, 10x6)", r["input"])

    def test_reads_codex_s_usage(self):
        r = self._run([{"role": "user", "content": "U"}])
        self.assertEqual(r["answer"], "ANSWER")
        self.assertEqual((r["stats"]["tokens_in"], r["stats"]["tokens_out"], r["stats"]["reasoning_tokens"]),
                         (9496, 303, 40))
        self.assertIn("prompt=9496, completion=303, reasoning=40", r["out"])


class CliWorkdirTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mod = _comfy.load("llm_prompt_api_node")

    def test_every_cli_route_works_outside_comfyui_s_repo(self):
        # ComfyUI's temp folder is inside ComfyUI's git repo, whose AGENTS.md Codex and agy read with every call.
        with self.mod._cli_workdir() as wd:
            folder = os.path.normcase(os.path.realpath(wd))
        self.assertFalse(folder.startswith(os.path.normcase(os.path.realpath(_comfy.COMFY))), folder)
        self.assertTrue(folder.startswith(os.path.normcase(os.path.realpath(tempfile.gettempdir()))), folder)
        self.assertFalse(os.path.exists(wd))


class CliSetupTest(unittest.TestCase):
    """A user without the CLI gets the install and sign-in steps; the lookup uses the installers' own folders."""

    @classmethod
    def setUpClass(cls):
        cls.mod = _comfy.load("llm_prompt_api_node")

    def test_a_missing_cli_says_how_to_install_and_sign_in(self):
        with mock.patch("shutil.which", lambda name: None), \
                mock.patch.object(self.mod, "_cli_install_places", lambda name: []):
            with self.assertRaises(RuntimeError) as caught:
                self.mod._cli_exe("grok")
        message = str(caught.exception)
        for part in ("https://x.ai/cli/install.ps1", "grok login", "restart ComfyUI"):
            self.assertIn(part, message)

    def test_every_cli_route_has_steps_and_looks_only_in_the_user_s_own_folders(self):
        home = os.path.normcase(str(pathlib.Path.home()))
        for name in ("claude", "codex", "grok", "agy"):
            self.assertIn(name, self.mod._CLI_SETUP)
            for place in self.mod._cli_install_places(name):
                self.assertTrue(os.path.normcase(str(place)).startswith(home), place)


class RuntimeFilesTest(unittest.TestCase):
    def test_tests_never_write_the_checkout_s_model_check_file(self):
        mod = _comfy.load("llm_prompt_api_node")
        self.assertNotEqual(os.path.normcase(str(mod._MODEL_CHECK_FILE.parent)), os.path.normcase(_comfy.ROOT))


class CodexWriterHomeTest(unittest.TestCase):
    """CODEX_WRITER_HOME (opt-in, 2026-12-12): Codex loads its home's global AGENTS.md into every run and no option
    turns that off, so a user can give the writer a home of its own that holds only a login. Unset, nothing changes."""

    @classmethod
    def setUpClass(cls):
        cls.mod = _comfy.load("llm_prompt_api_node")

    _run = CodexBareWriterTest._run

    def _with(self, value, files=()):
        env = {"CODEX_WRITER_HOME": value} if value is not None else {}
        with mock.patch.object(self.mod, "_load_env_file_keys", lambda: {}), \
                mock.patch.dict(os.environ, env):
            if value is None:
                os.environ.pop("CODEX_WRITER_HOME", None)
            return self._run([{"role": "user", "content": "U"}])

    def test_unset_leaves_codex_home_alone(self):
        with mock.patch.dict(os.environ, {"CODEX_HOME": "D:/real-home"}):
            r = self._with(None)
        self.assertEqual(r["env"].get("CODEX_HOME"), "D:/real-home")

    def test_set_points_the_writer_at_its_own_home(self):
        with tempfile.TemporaryDirectory() as home:
            pathlib.Path(home, "auth.json").write_text("{}", encoding="utf-8")
            r = self._with(home)
        self.assertEqual(r["env"]["CODEX_HOME"], home)

    def test_a_missing_folder_is_an_error_that_names_the_setting(self):
        with self.assertRaisesRegex(RuntimeError, "CODEX_WRITER_HOME"):
            self._with("D:/no/such/codex-writer-home")

    def test_a_folder_without_a_login_says_how_to_log_in(self):
        with tempfile.TemporaryDirectory() as home:
            with self.assertRaisesRegex(RuntimeError, "codex login"):
                self._with(home)


if __name__ == "__main__":
    unittest.main()
