"""Luna-LLMPromptAPI: the Strata provider (load, write, unload, never download) and its payload.

Everything is faked: subprocess.Popen / subprocess.run (no Strata, no taskkill), the server's /v1/models
(_strata_served) and the chat call (urllib.request.urlopen). No process starts and no socket opens.
"""
import contextlib
import io
import json
import os
import shutil
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

import _comfy

UD = "qwen4-35b-a3b-ud-q4_k_xl"
ISTA = "qwen4-35b-a3b-gsq-rco-iq3_xxs"
BROKEN = "qwen4-broken"
GLIMMER = "glimmer-ud-q4_k_xl"
PLAIN = "nemochonk-95b"
REPLY = "[POSITIVE]\nA roof at dusk\n[NEGATIVE]\nblur"


class FakeProc:
    """`strata serve` as Popen gives it. pid 0, so even a leaked one can never name a real process."""

    def __init__(self, lines, exit_code=None):
        self.pid = 0
        self._handle = 0
        self.stdout = list(lines)
        self.returncode = exit_code
        self.killed = False

    def poll(self):
        return self.returncode

    def kill(self):
        self.killed = True
        if self.returncode is None:
            self.returncode = 1

    def wait(self, timeout=None):
        return self.returncode


class FakeStrata:
    """The server side: which ids /v1/models answers with, and what each start does."""

    def __init__(self, mode="ok", lines=None, served_id=None):
        self.mode = mode            # ok | download | exit | hang
        self.lines = lines or ["[strata] loading the model ...", "ready: http://127.0.0.1:8093/v1"]
        self.served_id = served_id
        self.up = None              # the id being served, None = nothing answers
        self.popens = []            # (cmd, kwargs)
        self.procs = []
        self.taskkills = []
        self.chats = []             # (url, payload)
        self.answer = REPLY
        self.chat_error = None

    # subprocess.Popen
    def popen(self, cmd, **kw):
        self.popens.append((cmd, kw))
        profile = Path(cmd[cmd.index("--profile") + 1])
        if self.mode == "exit":
            proc = FakeProc(["[strata] the engine could not start: boom"], exit_code=5)
        else:
            proc = FakeProc(self.lines)
        if self.mode == "ok":
            self.up = self.served_id or json.loads(profile.read_text(encoding="utf-8"))["model_name"]
        self.procs.append(proc)
        return proc

    # subprocess.run (only taskkill reaches it)
    def run(self, cmd, **kw):
        assert cmd[0] == "taskkill", cmd
        self.taskkills.append(cmd)
        for proc in self.procs:
            if proc.returncode is None:
                proc.returncode = 1
        self.up = None
        return mock.Mock(returncode=0, stdout="", stderr="")

    def served(self, base, timeout=3.0):
        return None if self.up is None else [self.up]

    # urllib.request.urlopen (only the chat reaches it)
    def urlopen(self, req, timeout=None):
        payload = json.loads(req.data.decode("utf-8"))
        self.chats.append((req.full_url, payload))
        if self.chat_error:
            raise self.chat_error
        body = json.dumps({"model": payload["model"],
                           "choices": [{"message": {"content": self.answer, "reasoning_content": "hmm"},
                                        "finish_reason": "stop"}],
                           "usage": {"prompt_tokens": 100, "completion_tokens": 50,
                                     "completion_tokens_details": {"reasoning_tokens": 30}}}).encode()
        resp = mock.MagicMock()
        resp.read.return_value = body
        resp.__enter__.return_value = resp
        return resp

    def chat(self):
        assert len(self.chats) == 1, self.chats
        return self.chats[0][1]


class StrataBase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mod = _comfy.load("llm_prompt_api_node")

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="luna-strata-test-"))
        self.home = self.tmp / "home"
        self.home.mkdir()
        models = self.tmp / "models"
        (models / "pack" / "tokenizer").mkdir(parents=True)
        for name in ("trunk40.gguf", "ple.gguf", "mmproj-BF16.gguf"):
            (models / name).write_bytes(b"x")
        self.cli = self.tmp / "bin" / "strata.cmd"
        self.cli.parent.mkdir()
        self.cli.write_text("@echo off\n", encoding="utf-8")
        gone = str(self.tmp / "gone")

        def profile(name, args, **own):
            cfg = {"exe": "component:strata-q4-lite", "args": args, "cwd": gone + "\\control",
                   "tokenizer": str(models / "pack" / "tokenizer"), "model_name": name, "arch": "qwen4exp_q4_lite",
                   "log": str(self.home / f"strata-{name}.log"), "port": 8080, "effort": "high", "thinking": "on",
                   "own_gguf_dir": str(models),
                   "vision": {"exe": gone + "\\strata-vision.exe", "mmproj": str(models / "mmproj-BF16.gguf")}, **own}
            (self.home / f"strata-{name}.json").write_text(json.dumps(cfg, indent=1), encoding="utf-8")
            return cfg
        good = ["--pack", str(models / "pack"), "--native", str(models / "trunk40.gguf"),
                "--ple-gguf", str(models / "ple.gguf"), "--kv", "int8", "--max-context", "40960"]
        profile(UD, good)
        profile(ISTA, good)
        profile(BROKEN, good + ["--expert-profile", str(models / "not-prepared" / "expert-profile.bin")])
        profile(GLIMMER, good, arch="muse-glimmer", family="glimmer", reasoning_effort="high", effort=None, thinking=None)
        profile(PLAIN, good, arch="nemochonk")
        (self.home / f"strata-{UD}.json.bak").write_text("{}", encoding="utf-8")

        self.server = FakeStrata()
        self.env = {"STRATA_HOME": str(self.home), "STRATA_CMD": str(self.cli)}
        self.patches = [
            mock.patch.dict(os.environ, self.env),
            mock.patch.object(self.mod, "_load_env_file_keys", return_value={}),
            mock.patch("subprocess.Popen", side_effect=lambda cmd, **kw: self.server.popen(cmd, **kw)),
            mock.patch("subprocess.run", side_effect=lambda cmd, **kw: self.server.run(cmd, **kw)),
            mock.patch.object(self.mod, "_strata_served", side_effect=lambda base, timeout=3.0:
                              self.server.served(base, timeout)),
            mock.patch.object(self.mod, "_strata_job", return_value=None),
            mock.patch.object(self.mod.urllib.request, "urlopen",
                              side_effect=lambda req, timeout=None: self.server.urlopen(req, timeout)),
            mock.patch.object(self.mod, "_STRATA_POLL", 0.001),
            mock.patch.object(self.mod, "_STRATA_STOP_WAIT", 0.05),
            contextlib.redirect_stdout(io.StringIO()),
        ]
        for p in self.patches:
            p.__enter__()

    def tearDown(self):
        for p in reversed(self.patches):
            p.__exit__(None, None, None)
        self.mod._STRATA.update(proc=None, job=None, profile="", base="", model_id="", run=None)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def write(self, model=UD, **kw):
        kw.setdefault("custom_system_prompt", "sys [NEGATIVE]")
        return self.mod.write_prompt_api(provider="Strata", model_name=model, user_prompt="a bell tower", **kw)


class StrataLoadUnloadTest(StrataBase):
    def test_profiles_are_the_model_list(self):
        names = [UD, ISTA, BROKEN, GLIMMER, PLAIN]
        self.assertEqual(sorted(self.mod._strata_profiles()), sorted(names), ".json.bak is not a profile")
        self.mod._MODEL_LIST_CACHE_TS.clear()
        self.assertEqual(sorted(self.mod._get_models_for_provider("Strata")), sorted(names))
        self.assertIn(UD, self.mod._fetch_schema_live_models(), "the schema superset has the profiles")

    def test_loads_writes_and_unloads(self):
        pos, neg, _ = self.write(quality="normal")
        self.assertEqual((pos, neg), ("A roof at dusk", "blur"))
        cmd, kw = self.server.popens[0]
        self.assertEqual(cmd, [str(self.cli), "serve", "--profile", str(self.home / f"strata-{UD}.json"),
                               "--port", "8093", "--offline"])
        self.assertEqual(kw["env"]["STRATA_HOME"], str(self.home))
        self.assertEqual(kw["env"]["PYTHONUNBUFFERED"], "1")
        url, payload = self.server.chats[0]
        self.assertEqual(url, "http://127.0.0.1:8093/v1/chat/completions")
        self.assertEqual(payload["model"], UD)
        self.assertEqual(self.server.taskkills, [["taskkill", "/PID", "0", "/T", "/F"]])
        self.assertIsNone(self.mod._STRATA["proc"])
        stats = self.mod._run_stats()
        self.assertEqual(stats["model_state"], "unloaded")
        self.assertIn("load_s", stats)
        self.assertEqual(stats["level"], "low")

    def test_unload_off_keeps_it_for_the_next_shots(self):
        self.write(quality="normal", unload_after_run=False)
        self.assertEqual(self.mod._run_stats()["model_state"], "loaded by this run, kept")
        self.write(quality="normal", unload_after_run=False)
        self.assertEqual(self.mod._run_stats()["model_state"], "loaded by this node, kept")
        self.assertEqual((len(self.server.popens), self.server.taskkills), (1, []))
        # The last shot with unload on frees the card, whichever run started the server.
        self.write(quality="normal", unload_after_run=True)
        self.assertEqual(len(self.server.popens), 1)
        self.assertEqual(len(self.server.taskkills), 1)
        self.assertEqual(self.mod._run_stats()["model_state"], "unloaded")
        self.assertIsNone(self.mod._STRATA["proc"])

    def test_another_profile_stops_the_first(self):
        self.write(model=UD, unload_after_run=False)
        self.write(model=ISTA, unload_after_run=False)
        self.assertEqual(len(self.server.taskkills), 1)
        self.assertEqual(self.server.popens[1][0][3], str(self.home / f"strata-{ISTA}.json"))
        self.assertEqual(self.mod._STRATA["profile"], ISTA)

    def test_a_server_it_did_not_start_is_used_and_never_stopped(self):
        self.server.up = UD
        self.write(quality="normal")
        self.assertEqual((self.server.popens, self.server.taskkills), ([], []))
        self.assertEqual(self.mod._run_stats()["model_state"], "already running, kept")

    def test_a_server_with_another_model_is_an_error(self):
        self.server.up = "gemma-4-31b"
        with self.assertRaisesRegex(RuntimeError, f"gemma-4-31b, not {UD}"):
            self.write()
        self.assertEqual((self.server.popens, self.server.chats), ([], []))

    def test_an_error_mid_write_still_unloads(self):
        self.server.chat_error = urllib.error.HTTPError("u", 500, "boom", {}, io.BytesIO(b"engine crashed"))
        with self.assertRaisesRegex(RuntimeError, "HTTP 500"):
            self.write(quality="normal")
        self.assertEqual(len(self.server.taskkills), 1)
        self.assertIsNone(self.mod._STRATA["proc"])

    def test_no_answer_is_an_error_and_it_still_unloads(self):
        self.server.answer = ""
        with self.assertRaisesRegex(RuntimeError, "Strata returned no prompt.*2048-token budget.*6144 tokens"):
            self.write(quality="normal")
        self.assertEqual(len(self.server.taskkills), 1)

    def test_early_exit_shows_strata_s_last_lines(self):
        self.server.mode = "exit"
        with self.assertRaisesRegex(RuntimeError, r"(?s)exit code 5.*could not start: boom"):
            self.write()
        self.assertEqual(self.server.chats, [])

    def test_no_answer_in_time_stops_it(self):
        self.server.mode = "hang"
        with mock.patch.object(self.mod, "_STRATA_LOAD_TIMEOUT", 0.05), \
                self.assertRaisesRegex(RuntimeError, "did not answer"):
            self.write()
        self.assertEqual(len(self.server.taskkills), 1)
        self.assertIsNone(self.mod._STRATA["proc"])

    def test_cli_not_found_names_the_settings(self):
        with mock.patch.dict(os.environ, {"STRATA_CMD": str(self.tmp / "nowhere" / "strata.cmd")}), \
                self.assertRaisesRegex(RuntimeError, "STRATA_CMD is .*does not exist.*STRATA_HOME"):
            self.write()
        self.assertEqual(self.server.popens, [])

    def test_settings_from_the_env_file(self):
        with mock.patch.dict(os.environ, {"STRATA_HOME": "", "STRATA_CMD": ""}), \
                mock.patch.object(self.mod, "_load_env_file_keys", return_value=self.env):
            self.assertEqual(self.mod._strata_cli(), str(self.cli))
            self.assertIn(UD, self.mod._strata_profiles())

    def test_server_url_must_be_this_computer(self):
        with self.assertRaisesRegex(RuntimeError, "must be http://127.0.0.1"):
            self.write(server_url="http://192.168.1.20:8093/v1")
        self.write(server_url="http://localhost:8094")
        self.assertEqual(self.server.popens[0][0][5], "8094")
        self.assertEqual(self.server.chats[0][0], "http://127.0.0.1:8094/v1/chat/completions")


class StrataNeverDownloadsTest(StrataBase):
    def test_a_download_line_stops_it_at_once(self):
        self.server.mode = "download"
        self.server.lines = ["[strata] loading the model ...",
                             "Downloading the draft layer (about 5 GB; it makes answers about twice as fast)"]
        with self.assertRaisesRegex(RuntimeError, "began to fetch files.*Downloading the draft layer.*never "
                                                  "downloads"):
            self.write()
        self.assertGreaterEqual(len(self.server.taskkills), 1)
        self.assertEqual(self.server.chats, [])
        self.assertIsNone(self.mod._STRATA["proc"])

    def test_checking_files_is_not_a_download(self):
        self.server.lines = ["Checking that the model files are complete (a few minutes for a big model; nothing is "
                             "downloaded): 24.7 of 24.7 GB", "[strata] prefetching experts"]
        self.write()
        self.assertEqual(len(self.server.chats), 1)

    def test_a_profile_that_lacks_files_is_refused_before_strata_starts(self):
        with self.assertRaisesRegex(RuntimeError, "not on this computer.*expert-profile.bin.*never downloads"):
            self.write(model=BROKEN)
        self.assertEqual(self.server.popens, [])

    def test_strata_s_own_folders_are_not_model_files(self):
        cfg = self.mod._strata_profile_cfg(UD)
        self.assertEqual(self.mod._strata_missing_files(cfg), [], "cwd, the vision exe and the log may be absent")

    def test_serve_runs_offline(self):
        self.write()
        self.assertEqual(self.server.popens[0][0][-1], "--offline")


class StrataPayloadTest(StrataBase):
    THINK = (1.0, 0.95, 20, 0.0, 0.0, 1.0)
    PLAIN = (0.7, 0.8, 20, 0.0, 1.5, 1.0)

    def sampling(self, p):
        return tuple(p[k] for k in ("temperature", "top_p", "top_k", "min_p", "presence_penalty",
                                    "repetition_penalty"))

    def test_recommended_is_the_profile_s_own_level(self):
        self.write(thinking="recommended", frequency_penalty=0.9)
        self.assertEqual((self.server.chat()["reasoning_effort"], self.server.chat()["max_tokens"]), ("high", 8192))
        self.assertEqual(self.server.chat()["frequency_penalty"], 0.0, "automatic: no value set by hand goes along")
        self.assertEqual(self.mod._run_stats()["sent"]["sampling"], "the model card's")
        self.server.chats.clear()
        self.write(model=GLIMMER, thinking="recommended")
        self.assertEqual(self.server.chat()["reasoning_effort"], "high")

    def test_a_glimmer_profile_under_another_name_keeps_medium(self):
        """The profile says which family it is, not its file name."""
        for profile, level in (({"family": "glimmer"}, "medium"), ({"family": "qwen4"}, "high")):
            with mock.patch.object(self.mod, "_strata_profile_cfg", return_value=profile):
                self.assertEqual(self.mod._strata_effort("mine", "medium"), level, profile)

    def test_glimmer_gets_its_own_values(self):
        for level, word in (("low", "low"), ("medium", "medium"), ("high", "high"), ("xhigh", "xhigh"), ("off", "low")):
            with self.subTest(level=level):
                self.server.chats.clear()
                self.write(model=GLIMMER, thinking=level)
                p = self.server.chat()
                self.assertEqual((p["reasoning_effort"], p["max_tokens"]), (word, 32096))
                self.assertNotIn("reasoning_budget_tokens", p)
                self.assertEqual(self.sampling(p), (1.0, 0.95, 64, 0.0, 0.0, 1.0))
                self.assertEqual(self.mod._run_stats()["level"], word)
        self.assertIn("always thinks", self.mod._run_stats()["sent"]["note"])

    def test_a_family_without_a_card_gets_no_sampling(self):
        """Strata then uses the profile's values, else the model's own (serve/server_parts/http_api.py)."""
        self.write(model=PLAIN, thinking="low")
        p = self.server.chat()
        self.assertFalse({"temperature", "top_p", "top_k", "min_p", "presence_penalty", "repetition_penalty"} & set(p))
        self.server.chats.clear()
        self.write(model=PLAIN, thinking="low", auto_settings=False, temperature=0.4)
        self.assertEqual(self.server.chat()["temperature"], 0.4)

    def test_each_level_sends_its_effort_budget_and_the_card_s_sampling(self):
        for quality, effort, budget, values in (("fast", "off", None, self.PLAIN),
                                                ("normal", "low", 2048, self.THINK),
                                                ("quality", "high", 4096, self.THINK),
                                                ("ultra", "xhigh", 8192, self.THINK)):
            with self.subTest(quality=quality):
                self.server.chats.clear()
                self.write(quality=quality, max_tokens=4096)
                p = self.server.chat()
                self.assertEqual(p["reasoning_effort"], effort)
                self.assertEqual(p.get("reasoning_budget_tokens"), budget)
                self.assertEqual(p["max_tokens"], 4096 + (budget or 0))
                self.assertEqual(self.sampling(p), values)
                self.assertEqual(p["frequency_penalty"], 0.0)
                self.assertNotIn("repeat_penalty", p)
                self.assertNotIn("seed", p)

    def test_custom_default_sends_no_level_and_the_profile_thinks(self):
        self.write(quality="custom", reasoning_effort="default")
        p = self.server.chat()
        self.assertNotIn("reasoning_effort", p)
        self.assertNotIn("reasoning_budget_tokens", p)
        self.assertEqual(self.sampling(p), self.THINK)

    def test_custom_words_become_strata_s(self):
        for word, sent in (("none", "off"), ("medium", "high"), ("xhigh", "xhigh")):
            with self.subTest(word=word):
                self.server.chats.clear()
                self.write(quality="custom", reasoning_effort=word)
                self.assertEqual(self.server.chat()["reasoning_effort"], sent)

    def test_auto_off_sends_the_widgets_zeros_included(self):
        self.write(quality="fast", auto_settings=False, temperature=0.5, top_p=0.9, top_k=0, min_p=0.0,
                   presence_penalty=0.0, repeat_penalty=1.0, seed=7)
        p = self.server.chat()
        self.assertEqual((p["temperature"], p["top_p"], p["top_k"], p["min_p"], p["presence_penalty"],
                          p["repetition_penalty"], p["seed"]), (0.5, 0.9, 0, 0.0, 0.0, 1.0, 7))

    def test_custom_provider_still_drops_no_op_values(self):
        payload = {"model": "m", "min_p": 0.0, "top_k": 0, "repetition_penalty": 1.0, "presence_penalty": 0.0,
                   "seed": 0}
        self.assertEqual(self.mod._sanitize_payload_for_provider("Custom", payload), {"model": "m"})
        kept = self.mod._sanitize_payload_for_provider("Strata", dict(payload, repeat_penalty=1.0))
        self.assertEqual(kept, {"model": "m", "min_p": 0.0, "top_k": 0, "repetition_penalty": 1.0,
                                "presence_penalty": 0.0})

    def test_quality_settings_match_for_luna_writer_api(self):
        api = _comfy.load("luna_writer_api")
        got = [api.quality_settings(provider="Strata", model_name=UD, quality=q)
               for q in ("fast", "normal", "quality", "ultra")]
        self.assertEqual(got, [{"reasoning_effort": e} for e in ("off", "low", "high", "xhigh")])
        self.assertIsNone(api.quality_settings(provider="Strata", model_name=UD, quality="custom"))
        self.assertIn("Strata", api.api_providers())

    def test_qwen4_card_values_in_the_shared_table(self):
        node = _comfy.load("llm_prompt_node")
        r = node._resolve_model_settings(UD, thinking=True)
        self.assertEqual(self.sampling(r), self.THINK)
        r = node._resolve_model_settings(UD, thinking=False)
        self.assertEqual(self.sampling(r), self.PLAIN)
        # Qwen3.6 A3B keeps its own branch: its card's thinking set keeps presence 1.5 (Qwen4's is 0).
        self.assertEqual(node._resolve_model_settings("qwen3.6-35b-a3b", thinking=True)["presence_penalty"], 1.5)


class StrataFaceTest(StrataBase):
    def test_status_and_card_labels_without_http(self):
        self.mod._STATUS_CACHE.clear()
        with mock.patch.object(self.mod, "_strata_served", side_effect=AssertionError("no HTTP on the face")):
            info = self.mod._model_info("Strata", UD)
        self.assertTrue(info["status"]["ok"])
        self.assertEqual(info["status"]["text"], "5 profiles")
        self.assertEqual(info["thinking"], {"options": ["off", "low", "high", "xhigh"], "recommended": "high"})
        self.assertEqual(info["levels"], {"fast": "off", "normal": "low", "quality": "high", "ultra": "xhigh"})
        self.assertIn(["reasoning off / low / high / xhigh", "a"], info["badges"])

    def test_status_without_the_cli(self):
        self.mod._STATUS_CACHE.clear()
        with mock.patch.dict(os.environ, {"STRATA_CMD": str(self.tmp / "nowhere.cmd")}):
            st = self.mod._provider_status("Strata")
        self.assertEqual(st, {"ok": False, "text": "strata.cmd not found: set STRATA_CMD"})

    def test_js_maps_name_strata(self):
        web = Path(_comfy.ROOT) / "web"
        listing = (web / "llm_prompt_api.js").read_text(encoding="utf-8")
        self.assertIn('"Strata": {', listing, "llm_prompt_api.js PROVIDERS has no Strata entry")
        self.assertIn('defaultUrl: "http://127.0.0.1:8093/v1"', listing)
        face = (web / "llm_prompt_api_face.js").read_text(encoding="utf-8")
        self.assertIn('"Strata": ["Strata", "strata"]', face)
        self.assertIn("rowVisible: hasSetting", face, "the panel shows what the server says the model has")
        self.assertIn("unload_after_run", self.mod.rules.settings("Strata", "q"))


if __name__ == "__main__":
    unittest.main()
