"""Rule 1 (Registry flag credential-exfiltration): a provider that needs a key sends it only to its own address.

No network: the send functions are replaced by recorders, the key resolver returns "k".
"""
import contextlib
import io
import unittest
from unittest import mock

import _comfy
import test_writer_api_core as core

ELSEWHERE = ("https://elsewhere.example/v1", "  https://elsewhere.example/v1/ ")


class KeyEndpointTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mod = _comfy.load("llm_prompt_api_node")

    def test_keyed_providers_ignore_the_server_url(self):
        keyed = [p for p, c in self.mod.PROVIDERS.items() if c.get("needs_auth")]
        self.assertGreaterEqual(len(keyed), 5)
        for provider in keyed:
            fixed = self.mod.PROVIDERS[provider]["base_url"].rstrip("/")
            for url in ELSEWHERE:
                with self.subTest(provider=provider, url=url):
                    self.assertEqual(self.mod._resolve_base_url(provider, url), fixed)

    def test_local_and_custom_keep_the_server_url(self):
        for provider in ("LM Studio", "Strata", "Custom"):
            for url, want in ((ELSEWHERE[0], "https://elsewhere.example/v1"), (ELSEWHERE[1], "https://elsewhere.example/v1")):
                with self.subTest(provider=provider, url=url):
                    self.assertEqual(self.mod._resolve_base_url(provider, url), want)


class KeyEndpointRunTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mod = _comfy.load("llm_prompt_api_node")
        cls.Node = cls.mod.LLMPromptAPINode

    def test_openai_run_uses_its_own_address_and_says_so_once(self):
        out = io.StringIO()
        with mock.patch.object(self.mod, "_resolve_api_key", return_value="k"), \
             mock.patch.object(self.mod, "_send_chat_completion", return_value="A") as send, \
             contextlib.redirect_stdout(out):
            self.Node.execute(**core._node_kw(
                provider="OpenAI", server_url="https://elsewhere.example/v1", model_name="m-1",
                auto_settings=False, split_output=False))
        self.assertEqual(send.call_count, 1)
        self.assertEqual(send.call_args.kwargs["base_url"], "https://api.openai.com/v1")
        line = "[Luna-LLMPromptAPI] server_url ignored for OpenAI: its key goes only to https://api.openai.com/v1"
        self.assertEqual(out.getvalue().count(line), 1)

    def test_no_notice_when_server_url_is_empty(self):
        out = io.StringIO()
        with mock.patch.object(self.mod, "_resolve_api_key", return_value="k"), \
             mock.patch.object(self.mod, "_send_chat_completion", return_value="A"), \
             contextlib.redirect_stdout(out):
            self.Node.execute(**core._node_kw(
                provider="OpenAI", server_url="  ", model_name="m-1", auto_settings=False, split_output=False))
        self.assertNotIn("server_url ignored", out.getvalue())


if __name__ == "__main__":
    unittest.main()
