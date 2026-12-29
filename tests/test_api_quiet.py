"""No cloud provider is asked for its models without a press (the user, 2026-12-24).

Every connection is refused and its host written down. Keys are made up, no .env is read.
"""
import asyncio
import json
import os
import shutil
import socket
import subprocess
import time
import unittest
from unittest import mock

import _comfy

KEYS = {"GEMINI_API_KEY": "k", "XAI_API_KEY": "k", "OPENAI_API_KEY": "k", "ANTHROPIC_API_KEY": "k"}
CLOUD = {"generativelanguage.googleapis.com", "api.x.ai", "api.openai.com", "api.anthropic.com"}
ASKED = ("Gemini", "Grok (xAI)", "OpenAI", "Anthropic")


class Refused(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mod = _comfy.load("llm_prompt_api_node")
        cls.gemini = _comfy.load("gemini_image_node")

    def setUp(self):
        self.hosts = set()

        def refuse(host, *args, **kwargs):
            self.hosts.add(host.decode() if isinstance(host, bytes) else host)
            raise OSError("refused by the test")
        self.checked = mock.Mock(return_value=0)
        for patch in (mock.patch.object(socket, "getaddrinfo", refuse),
                      mock.patch.object(self.mod, "_load_env_file_keys", lambda: {}),
                      mock.patch.dict(os.environ, KEYS),
                      mock.patch.object(self.mod, "_check_gemini_models", self.checked)):
            patch.start()
            self.addCleanup(patch.stop)
        os.environ.pop("LUNA_MODEL_LISTS", None)
        self.forget()
        self.mod._MODEL_CHECK_FILE.unlink(missing_ok=True)
        self.addCleanup(self.mod._MODEL_CHECK_FILE.unlink, missing_ok=True)
        self.addCleanup(self.forget)

    def forget(self):
        """ComfyUI starts anew: what was only in memory is gone."""
        self.mod._SCHEMA_MODELS = None
        self.mod._MODEL_LIST_CACHE.clear()
        self.mod._MODEL_LIST_CACHE_TS.clear()

    def auto(self, value="auto"):
        return mock.patch.dict(os.environ, {"LUNA_MODEL_LISTS": value})


class Writer(Refused):
    """Luna-LLMPromptAPI: only its refresh button asks."""
    def answers(self, *models):
        """The provider answers with these names."""
        return mock.patch.object(self.mod, "_fetch_models_from_server", mock.Mock(return_value=list(models)))

    def options(self):
        schema = self.mod.LLMPromptAPINode.define_schema()
        return next(i for i in schema.inputs if i.id == "model_name").options

    # ---- the start
    def test_loading_asks_nobody(self):
        self.options()
        self.assertEqual(self.hosts - {"127.0.0.1"}, set())
        for value in ("auto", " AUTO "):
            self.forget()
            self.hosts.clear()
            with self.auto(value):
                self.options()
            self.assertEqual(self.hosts - {"127.0.0.1"}, CLOUD)

    def test_the_setting_may_stand_in_the_env_file(self):
        with mock.patch.object(self.mod, "_load_env_file_keys", lambda: {"LUNA_MODEL_LISTS": "auto"}):
            self.assertFalse(self.mod._model_lists_quiet())
        for value in ("", "off", "yes"):
            with self.auto(value):
                self.assertTrue(self.mod._model_lists_quiet())

    # ---- a workflow is opened, the provider is changed
    def test_opening_a_workflow_asks_nobody(self):
        for provider in ASKED:
            self.assertTrue(set(self.mod._listed_models(provider)) <= set(self.mod.PROVIDERS[provider]["fallback_models"]), provider)
            self.assertTrue(self.mod._listed_models(provider), provider)
        self.mod._listed_models("Custom", "https://models.example/v1")
        for odd in ("http://127.evil.example/v1", "http://localhost.evil.example/v1", "http://[", "nothing", ""):
            self.mod._listed_models("Custom", odd)
        self.assertEqual(self.hosts, set())
        self.checked.assert_not_called()

    def test_with_auto_it_asks_as_before(self):
        with self.auto(), mock.patch.object(self.mod.threading, "Thread") as thread:
            for provider in ASKED:
                self.mod._listed_models(provider)
        self.assertEqual(self.hosts, CLOUD)
        thread.assert_called_once()         # The Gemini check, in the background.

    # ---- a press
    def test_refresh_asks_and_is_remembered(self):
        for provider, name in (("OpenAI", "gpt-5.6-new"), ("Grok (xAI)", "grok-9")):
            with self.answers(name) as fetch:
                self.assertIn(name, self.mod._listed_models(provider, refresh=True))
                self.assertEqual(fetch.call_count, 1)
        self.forget()
        for provider, name in (("OpenAI", "gpt-5.6-new"), ("Grok (xAI)", "grok-9")):
            self.assertIn(name, self.mod._listed_models(provider))
            self.assertIn(name, self.options())
        with self.answers():        # The provider is down. What is known stays.
            self.mod._listed_models("OpenAI", refresh=True)
        self.forget()
        self.assertIn("gpt-5.6-new", self.mod._listed_models("OpenAI"))
        self.assertEqual(self.hosts - {"127.0.0.1"}, set())

    def test_refresh_checks_the_gemini_models(self):
        with self.answers("gemini-3.7-flash"):
            self.assertEqual(self.mod._listed_models("Gemini", refresh=True), ["gemini-3.7-flash"])
        self.checked.assert_called_once_with(["gemini-3.7-flash"], True)

    def test_a_press_in_director_still_asks(self):
        with self.answers("gpt-5.6-new") as fetch:
            self.assertIn("gpt-5.6-new", self.mod._get_models_for_provider("OpenAI"))
        fetch.assert_called_once()
        self.forget()
        self.assertIn("gpt-5.6-new", self.mod._listed_models("OpenAI"))

    def test_each_custom_address_has_a_list_of_its_own(self):
        with self.answers("one"):
            self.mod._listed_models("Custom", "https://one.example/v1", refresh=True)
        self.forget()
        self.assertEqual(self.mod._listed_models("Custom", "https://one.example/v1"), ["one"])
        self.assertNotIn("one", self.mod._listed_models("Custom", "https://two.example/v1"))

    # ---- what is on this PC
    def test_local_servers_are_still_listed(self):
        for provider, url in (("LM Studio", ""), ("Custom", "http://localhost:8080/v1"), ("Custom", "http://127.0.0.1:8080/v1"), ("Custom", "http://[::1]:8080/v1")):
            with self.subTest(provider, url=url), self.answers("melody") as fetch:
                self.forget()
                self.assertEqual(self.mod._listed_models(provider, url), ["melody"])
                fetch.assert_called_once()

    # ---- saved workflows and the file
    def test_a_saved_model_in_no_list_validates(self):
        self.assertIs(self.mod.LLMPromptAPINode.validate_inputs(model_name="gpt-9-new"), True)
        for empty in ("", "<no models available>", "<set server_url and refresh>"):
            self.assertIn("model", self.mod.LLMPromptAPINode.validate_inputs(model_name=empty))

    def test_a_press_shows_its_list_also_where_nothing_can_be_written(self):
        """The page throws the answer to the press away and asks once more."""
        with self.answers("gpt-5.6-new"), mock.patch.object(type(self.mod._MODEL_CHECK_FILE), "write_text", side_effect=OSError("read only")):
            self.mod._listed_models("OpenAI", refresh=True)
        self.assertEqual(self.mod._listed_models("OpenAI"), ["gpt-5.6-new"])

    def test_a_damaged_file_is_no_crash(self):
        for text in ("{", "[]", json.dumps({"_lists": 3}), json.dumps({"_lists": {"OpenAI|x": {"models": 5}}}), json.dumps({"_lists": {"OpenAI|x": None}})):
            with self.subTest(text):
                self.mod._MODEL_CHECK_FILE.write_text(text, encoding="utf-8")
                self.forget()
                self.assertTrue(self.mod._listed_models("OpenAI"))
                self.assertTrue(self.options())
                self.assertEqual(self.mod._gemini_hidden_models(), {})
                with self.answers("gpt-5.6-new"):
                    self.mod._listed_models("OpenAI", refresh=True)
                self.forget()
                self.assertIn("gpt-5.6-new", self.mod._listed_models("OpenAI"))

    def test_a_file_that_cannot_be_written_is_no_crash(self):
        with self.answers("gpt-5.6-new"), mock.patch.object(type(self.mod._MODEL_CHECK_FILE), "write_text", side_effect=OSError("read only")):
            self.assertIn("gpt-5.6-new", self.mod._listed_models("OpenAI", refresh=True))

    def test_the_gemini_check_and_the_lists_share_the_file(self):
        with self.answers("gpt-5.6-new"):
            self.mod._listed_models("OpenAI", refresh=True)
        self.mod._check_record("gemini-3.5-flash", "dead")
        self.assertEqual(set(self.mod._gemini_hidden_models()), {"gemini-3.5-flash"})
        self.forget()
        self.assertIn("gpt-5.6-new", self.mod._listed_models("OpenAI"))


class GeminiImage(Refused):
    """Luna-GeminiImage: only its refresh_models asks."""
    def setUp(self):
        super().setUp()
        self.file = self.gemini.MODEL_CACHE_FILE
        self.file.unlink(missing_ok=True)
        self.addCleanup(self.file.unlink, missing_ok=True)
        for patch in (mock.patch.object(self.gemini, "_route", lambda: ("gemini", "k")), mock.patch.object(self.gemini, "_fetch_image_models", self.fetch)):
            patch.start()
            self.addCleanup(patch.stop)

    def fetch(self, key, timeout=15.0):
        self.hosts.add("google")
        return ["gemini-image-new"]

    def save(self, days):
        self.file.write_text(json.dumps({"fetched_at": time.time() - days * 86400, "models": ["gemini-image-kept"]}), encoding="utf-8")

    def test_an_old_list_is_kept_and_nobody_asked(self):
        self.save(30)
        self.gemini.GeminiImageNode.define_schema()
        self.assertEqual((self.gemini._available_models(), self.hosts), (["gemini-image-kept"], set()))

    def test_without_a_list_the_built_in_names_stand(self):
        self.assertEqual((self.gemini._available_models(), self.hosts), (list(self.gemini.FALLBACK_IMAGE_MODELS), set()))

    def test_refresh_models_asks(self):
        self.save(30)
        self.assertEqual((self.gemini._available_models(force=True), self.hosts), (["gemini-image-new"], {"google"}))
        self.assertEqual(self.gemini._available_models(), ["gemini-image-new"])

    def test_with_auto_an_old_list_is_fetched_anew(self):
        self.save(30)
        with self.auto():
            self.assertEqual((self.gemini._available_models(), self.hosts), (["gemini-image-new"], {"google"}))

    def test_a_saved_model_in_no_list_validates(self):
        self.assertIs(self.gemini.GeminiImageNode.validate_inputs(model="gemini-image-other"), True)
        self.assertIn("model", self.gemini.GeminiImageNode.validate_inputs(model=""))


class Validation(Refused):
    """ComfyUI's own check before a run, with the model typed, wired or missing."""
    class Switch:
        RETURN_TYPES = ("COMBO", "*", "STRING")

        @classmethod
        def INPUT_TYPES(cls):
            return {"required": {}}

    def verdict(self, node, name, **changed):
        import execution
        import nodes
        inputs = {}
        for kind in ("required", "optional"):
            for key, (type_, *more) in node.INPUT_TYPES().get(kind, {}).items():
                meta = more[0] if more else {}
                options = type_ if isinstance(type_, list) else meta.get("options")
                if kind == "required" and (options or "default" in meta):
                    inputs[key] = meta.get("default", options[0] if options else None)
        inputs.update(changed)
        prompt = {"1": {"class_type": "Tested", "inputs": {k: v for k, v in inputs.items() if v is not None}}, "2": {"class_type": "Switch", "inputs": {}}}
        with mock.patch.dict(nodes.NODE_CLASS_MAPPINGS, {"Tested": node, "Switch": self.Switch}):
            valid, errors, _ = asyncio.run(execution.validate_inputs("p", prompt, "1", {}))
        return valid, {e["type"] for e in errors if e["extra_info"].get("input_name") == name}

    def test_comfyui_takes_the_model_as_it_comes(self):
        for node, name, other in ((self.mod.LLMPromptAPINode, "model_name", "model_filter"), (self.gemini.GeminiImageNode, "model", "aspect_ratio")):
            with self.subTest(node.__name__):
                self.assertEqual(self.verdict(node, name), (True, set()))
                self.assertEqual(self.verdict(node, name, **{name: "a-model-in-no-list"}), (True, set()))
                for slot in (0, 1):
                    self.assertEqual(self.verdict(node, name, **{name: ["2", slot]}), (True, set()))         # Wired from a switch.
                self.assertEqual(self.verdict(node, name, **{name: None}), (False, {"required_input_missing"}))
                self.assertEqual(self.verdict(node, name, **{name: ""}), (False, {"custom_validation_failed"}))
                self.assertEqual(self.verdict(node, other, **{other: "nonsense"}), (False, {"value_not_in_list"}))


@unittest.skipUnless(shutil.which("node"), "Node runs the page's code")
class Page(unittest.TestCase):
    def test_a_press_on_refresh_keeps_the_chosen_model(self):
        """Another provider brings its own first model. The same provider asked anew does not."""
        page = lambda name: open(os.path.join(_comfy.ROOT, "web", name), encoding="utf-8").read()
        api, face = page("llm_prompt_api.js"), page("llm_prompt_api_face.js")
        code = """const PROVIDERS={P:{fallback:["built-in"]}},shouldShow=()=>true,app={},console={log(){},warn(){}};let lists=["other"];
        const fetchServerModels=async()=>lists,fetch=async()=>{},fetchInfo=async()=>{},renderFace=()=>{},provOf=()=>"P",updateProviderSpecificVisibility=()=>{};
        const widget=(n,name)=>n.widgets.find(w=>w.name===name);
        """ + "function updateModelDropdown(" + api.split("function updateModelDropdown(")[1].split("\n}\n")[0] + "\n}\n" \
            + "async function refreshModels(" + api.split("async function refreshModels(")[1].split("\n}\n")[0] + "\n}\n" \
            + "function askList(" + face.split("function askList(")[1].split("\n}\n")[0] + "\n}\n" \
            + "async function refreshList(" + face.split("async function refreshList(")[1].split("\n}\n")[0] + "\n}\n" \
            + "const onProvider=node=>" + api.split('watch("provider", () => {')[1].split("refreshModels(")[1].split(";")[0].join(["refreshModels(", ";\n"]) + """
        const make=()=>{const node={setDirtyCanvas(){}};node.widgets=[{name:"provider",value:"P",callback:()=>onProvider(node)},{name:"model_name",value:"chosen",options:{values:[]}}];return node;};
        const nap=()=>new Promise(r=>setTimeout(r,5));
        (async()=>{const a=make(),b=make();await refreshList(a);await nap();b.widgets[0].callback();await nap();await refreshList(b);await nap();
        process.stdout.write(JSON.stringify([a.widgets[1].value,a.widgets[1].options.values,b.widgets[1].value]));})();"""
        done = subprocess.run(["node", "-e", code], capture_output=True, text=True, encoding="utf-8", timeout=30)
        self.assertEqual(json.loads(done.stdout or "null"), ["chosen", ["chosen", "other"], "other"], done.stderr[-800:])


if __name__ == "__main__":
    unittest.main()
