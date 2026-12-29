"""The rules behind "Save as default" in the node's settings: web/llm_prompt_api_defaults.mjs, run in node."""
import json
import shutil
import subprocess
import unittest
from pathlib import Path

MODULE = (Path(__file__).resolve().parent.parent / "web" / "llm_prompt_api_defaults.mjs").as_uri()
LUNA = ("OpenAI", "gpt-6-luna")
GROK = ("Grok (xAI)", "grok-4.7")
OWN = {"thinking": "recommended", "max_tokens": 0, "cache": "recommended", "auto_settings": True, "temperature": 0.7,
       "server_url": "", "output_format": "text"}
SAVED = {"thinking": "max", "max_tokens": 30000, "output_format": "json"}
EMPTY = {"version": 1, "start": None, "models": {}}


def run(calls: list) -> list:
    """Each call is [function, args...]; "$" as an argument is the answer of the call before it."""
    script = (f"import * as d from {json.dumps(MODULE)};"
              "let t='';for await(const c of process.stdin)t+=c;let last=null;const out=[];"
              "for(const [f,...a] of JSON.parse(t)){const args=a.map(x=>x==='$'?last:x);const before=JSON.stringify(args);"
              "last=d[f](...args);if(JSON.stringify(args)!==before)throw new Error(f+' changed its arguments');out.push(last);}"
              "console.log(JSON.stringify(out));")
    done = subprocess.run(["node", "--input-type=module", "-e", script], input=json.dumps(calls), text=True,
                          capture_output=True, encoding="utf-8", timeout=60)
    if done.returncode:
        raise AssertionError(done.stderr)
    return json.loads(done.stdout)


def saved(*entries, into=EMPTY) -> dict:
    """The store after saving each (provider, model, values)."""
    return run([["save", into if i == 0 else "$", *entry] for i, entry in enumerate(entries)])[-1]


@unittest.skipUnless(shutil.which("node"), "node is not installed")
class SaveAsDefaultTest(unittest.TestCase):
    def one(self, function, *args):
        return run([[function, *args]])[0]

    def key(self, pair):
        return "|".join(pair)

    def test_a_new_node_gets_everything(self):
        self.assertEqual(self.one("startOf", saved((*LUNA, SAVED))),
                         {"provider": LUNA[0], "model": LUNA[1], "values": SAVED})

    def test_nothing_saved_starts_nothing(self):
        self.assertIsNone(self.one("startOf", EMPTY))

    def test_the_last_saved_model_starts(self):
        store = saved((*LUNA, SAVED), (*GROK, {"thinking": "low"}))
        self.assertEqual(self.one("startOf", store)["provider"], GROK[0])
        self.assertEqual(sorted(store["models"]), sorted([self.key(LUNA), self.key(GROK)]))

    def test_a_pick_brings_no_job_settings(self):
        got = self.one("pick", saved((*LUNA, SAVED)), "Gemini|x", self.key(LUNA), OWN, OWN)
        self.assertEqual(got, {"thinking": "max", "max_tokens": 30000})

    def test_a_default_leaves_with_its_model(self):
        now = {**OWN, "thinking": "max", "max_tokens": 30000}
        self.assertEqual(self.one("pick", saved((*LUNA, SAVED)), self.key(LUNA), self.key(GROK), now, OWN),
                         {"thinking": "recommended", "max_tokens": 0})

    def test_what_was_set_by_hand_stays(self):
        now = {**OWN, "thinking": "max", "max_tokens": 9000}
        self.assertEqual(self.one("pick", saved((*LUNA, SAVED)), self.key(LUNA), self.key(GROK), now, OWN),
                         {"thinking": "recommended"})

    def test_both_saved(self):
        store = saved((*LUNA, SAVED), (*GROK, {"thinking": "low"}))
        now = {**OWN, "thinking": "max", "max_tokens": 30000}
        self.assertEqual(self.one("pick", store, self.key(LUNA), self.key(GROK), now, OWN),
                         {"thinking": "low", "max_tokens": 0})

    def test_the_same_name_elsewhere(self):
        store = saved(("Anthropic", "claude-opus-5-6", SAVED))
        self.assertEqual(self.one("pick", store, "Gemini|x", "Claude (Max)|claude-opus-5-6", OWN, OWN), {})

    def test_the_server_address(self):
        here = "http://a/v1"
        store = saved(("Custom", "one", {"max_tokens": 9000, "server_url": here}))
        now = {**OWN, "max_tokens": 9000, "server_url": here}
        with self.subTest("away, same server"):
            self.assertEqual(self.one("pick", store, "Custom|one", "Custom|two", now, OWN), {"max_tokens": 0})
        with self.subTest("back, another address typed meanwhile"):
            self.assertEqual(self.one("pick", store, "Custom|two", "Custom|one", {**OWN, "server_url": "http://b/v1"}, OWN),
                             {"max_tokens": 9000})
        with self.subTest("to this provider"):
            self.assertEqual(self.one("pick", store, "Gemini|x", "Custom|one", OWN, OWN),
                             {"max_tokens": 9000, "server_url": here})
        with self.subTest("to another provider"):
            self.assertEqual(self.one("pick", store, "Custom|one", "Strata|x", now, OWN), {"max_tokens": 0, "server_url": ""})
        with self.subTest("to another provider, address typed by hand"):
            self.assertEqual(self.one("pick", store, "Custom|one", "Strata|x", {**now, "server_url": "http://b/v1"}, OWN),
                             {"max_tokens": 0})

    def test_saving_again_replaces(self):
        store = saved((*LUNA, SAVED), (*LUNA, {"thinking": "low"}))
        self.assertEqual(store["models"][self.key(LUNA)], {"thinking": "low"})
        self.assertEqual(self.one("startOf", store)["values"], {"thinking": "low"})

    def test_forget(self):
        both = saved((*GROK, {"thinking": "low"}), (*LUNA, SAVED))
        with self.subTest("the start"):
            left = self.one("forget", both, *LUNA)
            self.assertIsNone(left["start"])
            self.assertEqual(list(left["models"]), [self.key(GROK)])
        with self.subTest("another one"):
            left = self.one("forget", both, *GROK)
            self.assertEqual(self.one("startOf", left)["model"], LUNA[1])
            self.assertEqual(list(left["models"]), [self.key(LUNA)])

    def test_release(self):
        """What forget puts back on the node: only what still is as saved, never the address, never the job."""
        store = saved((*LUNA, {**SAVED, "server_url": "http://a"}))
        now = {**OWN, "thinking": "max", "max_tokens": 9000, "server_url": "http://a", "output_format": "json"}
        self.assertEqual(self.one("release", store, *LUNA, now, OWN), {"thinking": "recommended"})
        self.assertEqual(self.one("release", store, *GROK, now, OWN), {})

    def test_state(self):
        store = saved((*LUNA, SAVED))
        self.assertEqual(self.one("stateOf", store, *LUNA, SAVED), {"isDefault": True, "saved": True})
        self.assertEqual(self.one("stateOf", store, *LUNA, {**SAVED, "output_format": "text"}),
                         {"isDefault": False, "saved": True})
        self.assertEqual(self.one("stateOf", store, *GROK, SAVED), {"isDefault": False, "saved": False})
        later = saved((*GROK, {"thinking": "low"}), into=store)
        self.assertEqual(self.one("stateOf", later, *LUNA, SAVED), {"isDefault": False, "saved": True})

    def test_a_setting_that_was_not_saved(self):
        """It was wired, or came with a later version: a new node has the pack's value there and still is the default."""
        store, plain = saved((*LUNA, SAVED)), {"timeout_seconds": 120}
        self.assertTrue(self.one("stateOf", store, *LUNA, {**SAVED, "timeout_seconds": 120}, plain)["isDefault"])
        self.assertFalse(self.one("stateOf", store, *LUNA, {**SAVED, "timeout_seconds": 300}, plain)["isDefault"])

    def test_a_damaged_file(self):
        for text in ("{", "[]", "", "null", '{"models": 3}', '{"models": {}, "start": 5}'):
            with self.subTest(text):
                self.assertEqual(self.one("parse", text), EMPTY)

    def test_a_good_file(self):
        store = saved((*LUNA, SAVED))
        self.assertEqual(self.one("parse", json.dumps(store)), store)

    def test_who_keeps_the_sliders(self):
        """web/llm_prompt_presets.js writes the model family's values 200 ms after another provider was picked. The refresh
        button calls the same hook with the model kept, and a model saved with own sliders has them already."""
        page = (Path(__file__).resolve().parent.parent / "web" / "llm_prompt_presets.js").read_text(encoding="utf-8")
        code = page.replace('import { app } from "/scripts/app.js";', "let ext;const app={registerExtension(x){ext=x;}};") + """
        console.log=()=>{};
        const make=async()=>{const type=function(){};await ext.beforeRegisterNodeDef(type,{name:"Luna-LLMPromptAPI"});const node=new type();
          node.setDirtyCanvas=()=>{};node.widgets=[{name:"provider"},{name:"model_name",value:"gemma-4-12b"},{name:"temperature",value:0.55}];
          node.onNodeCreated();return node;};
        (async()=>{const nodes=[await make(),await make(),await make()],[picked,kept,saved]=nodes;
          picked.widgets[0].callback();
          kept.__llmKeepModel=true;kept.widgets[0].callback();kept.__llmKeepModel=false;
          saved.__llmaSavedSampling=true;saved.widgets[0].callback();
          await new Promise(r=>setTimeout(r,400));
          process.stdout.write(JSON.stringify(nodes.map(n=>n.widgets[2].value)));process.exit(0);})();"""
        done = subprocess.run(["node", "-e", code], capture_output=True, text=True, encoding="utf-8", timeout=30)
        self.assertEqual(json.loads(done.stdout or "null"), [1.0, 0.55, 0.55], done.stderr[-800:])


if __name__ == "__main__":
    unittest.main()
