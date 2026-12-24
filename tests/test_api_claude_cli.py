"""Claude (Max) uses the subscription, never an API key (the user, 2026-12-24).

Claude Code prefers these settings over its sign-in (code.claude.com/docs/en/authentication, read 2026-12-24). The
program is never started here.
"""
import json
import os
import subprocess
import unittest
from unittest import mock

import _comfy

PREFERRED = ("CLAUDE_CODE_USE_BEDROCK", "CLAUDE_CODE_USE_VERTEX", "CLAUDE_CODE_USE_FOUNDRY", "CLAUDE_CODE_USE_ANTHROPIC_AWS",
             "CLAUDE_CODE_USE_ANTHROPIC_GOOGLE_CLOUD", "CLAUDE_CODE_USE_MANTLE", "ANTHROPIC_CUSTOM_HEADERS", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_API_KEY",
             "ANTHROPIC_PROFILE", "ANTHROPIC_FEDERATION_RULE_ID", "ANTHROPIC_ORGANIZATION_ID")


class Subscription(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mod = _comfy.load("llm_prompt_api_node")

    def send(self):
        seen = {}

        def fake_run(cmd, *, input_text, cwd, timeout, env=None):
            seen.update(cmd=cmd, env=env)
            return subprocess.CompletedProcess(cmd, 0, json.dumps({"type": "result", "result": "A", "modelUsage": {}}), "")
        with mock.patch.object(self.mod, "_cli_run", fake_run), mock.patch.object(self.mod, "_cli_exe", lambda name: name):
            self.assertEqual(self.mod._send_claude_cli("claude-opus-5-5", [{"role": "user", "content": "x"}], 60, "medium"), "A")
        return seen["env"]

    def test_nothing_that_beats_the_sign_in_reaches_the_program(self):
        self.assertEqual(self.mod._CLAUDE_DROP_ENV, PREFERRED)
        with mock.patch.dict(os.environ, {**{k: "secret" for k in PREFERRED}, "CLAUDE_CODE_OAUTH_TOKEN": "mine"}):
            env = self.send()
            self.assertEqual([k for k in env if k.upper() in PREFERRED], [])
            self.assertNotIn("secret", env.values())
            self.assertEqual((env["CLAUDE_CODE_OAUTH_TOKEN"], env.get("PATH")), ("mine", os.environ.get("PATH")))      # The subscription, and what a program needs.
            self.assertEqual(os.environ["ANTHROPIC_API_KEY"], "secret")
            self.assertEqual(self.mod._resolve_api_key("Anthropic"), "secret")       # The API route keeps its key.

    def test_a_key_in_other_letters_is_the_same_key(self):
        with mock.patch.object(self.mod.os, "environ", {"Anthropic_Api_Key": "secret", "PATH": "p"}):
            self.assertEqual(self.send(), {"PATH": "p"})


if __name__ == "__main__":
    unittest.main()
