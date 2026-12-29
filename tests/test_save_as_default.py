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

    def pick(self, store, old, new, now, brought):
        got = self.one("pick", store, self.key(old), self.key(new), {**OWN, **now}, brought)
        return got["set"], got["brought"]

    def test_a_pick_brings_no_job_settings(self):
        self.assertEqual(self.pick(saved((*LUNA, SAVED)), ("Gemini", "x"), LUNA, {}, {}),
                         ({"thinking": "max", "max_tokens": 30000}, {"thinking": ["max", "recommended"], "max_tokens": [30000, 0]}))

    def test_a_default_leaves_with_its_model(self):
        brought = self.one("brings", SAVED, OWN)
        self.assertEqual(brought, {"thinking": ["max", "recommended"], "max_tokens": [30000, 0]})
        self.assertEqual(self.pick(saved((*LUNA, SAVED)), LUNA, GROK, SAVED, brought),
                         ({"thinking": "recommended", "max_tokens": 0}, {}))

    def test_what_was_set_by_hand_stays(self):
        self.assertEqual(self.pick(saved((*LUNA, SAVED)), LUNA, GROK, {**SAVED, "max_tokens": 9000}, self.one("brings", SAVED, OWN)),
                         ({"thinking": "recommended"}, {}))
        self.assertEqual(self.pick(saved((*LUNA, SAVED)), LUNA, GROK, SAVED, {})[0], {}, "nothing was brought: all of it is the user's")

    def test_what_was_set_by_hand_survives_a_saved_model_on_the_way(self):
        """Every way to another provider's second model goes through its first one."""
        store, hand = saved((*LUNA, SAVED)), {"thinking": "high", "max_tokens": 8000}
        there, brought = self.pick(store, ("Gemini", "x"), LUNA, hand, {})
        self.assertEqual(self.pick(store, LUNA, GROK, {**hand, **there}, brought), (hand, {}))

    def test_a_default_changed_on_another_node(self):
        store, brought = saved((*LUNA, {"thinking": "low", "max_tokens": 5000})), self.one("brings", SAVED, OWN)
        self.assertEqual(self.pick(store, LUNA, GROK, SAVED, brought)[0], {"thinking": "recommended", "max_tokens": 0})

    def test_both_saved(self):
        store = saved((*LUNA, SAVED), (*GROK, {"thinking": "low"}))
        self.assertEqual(self.pick(store, LUNA, GROK, SAVED, self.one("brings", SAVED, OWN)),
                         ({"thinking": "low", "max_tokens": 0}, {"thinking": ["low", "recommended"]}))

    def test_the_same_name_elsewhere(self):
        store = saved(("Anthropic", "claude-opus-5-6", SAVED))
        self.assertEqual(self.pick(store, ("Gemini", "x"), ("Claude (Max)", "claude-opus-5-6"), {}, {}), ({}, {}))

    def test_the_server_address(self):
        here, typed = "http://a/v1", "http://b/v1"
        values = {"max_tokens": 9000, "server_url": here}
        store, brought = saved(("Custom", "one", values)), self.one("brings", values, OWN)
        one, two, none = ("Custom", "one"), ("Custom", "two"), ("Custom", "")   # none: its list is not known yet
        for name, old, new, now, had, want in (
                ("another model, same server", one, two, values, brought, {"max_tokens": 0}),
                ("back, another address typed meanwhile", two, one, {"server_url": typed}, {}, {"max_tokens": 9000}),
                ("to this provider, list unknown", ("Gemini", "x"), none, {}, {}, {"server_url": here}),
                ("then its first model", none, one, {"server_url": here}, {"server_url": [here, ""]}, {"max_tokens": 9000}),
                ("to a provider without one", one, ("Strata", "x"), values, brought, {"max_tokens": 0, "server_url": ""}),
                ("the same, address typed by hand", one, ("Strata", "x"), {**values, "server_url": typed}, brought, {"max_tokens": 0})):
            with self.subTest(name):
                self.assertEqual(self.pick(store, old, new, now, had)[0], want)
        with self.subTest("the brought address is remembered from model to model"):
            self.assertEqual(self.pick(store, one, two, values, brought)[1], {"server_url": [here, ""]})
        with self.subTest("the address saved last"):
            later = saved(("Custom", "two", {"server_url": typed}), ("Custom", "one", values), into=saved(("Custom", "one", values)))
            self.assertEqual(self.pick(later, ("Gemini", "x"), none, {}, {})[0], {"server_url": here})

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


@unittest.skipUnless(shutil.which("node"), "node is not installed")
class NodeTest(unittest.TestCase):
    """What the node does with the rules: the real "Save as default" part of web/llm_prompt_api_face.js on stand-in widgets."""
    MADE = {"provider": "Gemini", "model_name": "gemini-4-neon", "server_url": "", "user_prompt": "", "output_format": "text",
            "thinking": "recommended", "max_tokens": 0}

    def after(self, steps: str, start=LUNA) -> dict:
        """The node's values after the steps (JavaScript; n is a node just made, later() lets the page go on)."""
        page = (Path(__file__).resolve().parent.parent / "web" / "llm_prompt_api_face.js").read_text(encoding="utf-8")
        part = page.split('"Save as default" (⚙) */')[1].split("/* ---")[0]
        store = saved(("Custom", "one", {"max_tokens": 9000, "server_url": "http://a"}), (*start, SAVED))
        code = f"""import {{ brings, FILE, forget, keyOf, parse, pick, release, save, startOf, stateOf }} from {json.dumps(MODULE)};
        const FACE="llm_api_face",app={{}},api={{}},renderFace=()=>{{}},notifyGraphChanged=()=>{{}},later=()=>new Promise(r=>setTimeout(r,5));
        const widget=(n,name)=>n.widgets.find(w=>w.name===name),provOf=n=>widget(n,"provider").value,modelOf=n=>widget(n,"model_name").value;
        {part}
        _store={json.dumps(store)};
        const n={{widgets:Object.entries({json.dumps(self.MADE)}).map(([name,value])=>({{name,value,options:{{}}}}))}};
        widget(n,"provider").options.values=["Gemini","OpenAI","Grok (xAI)","Custom"];widget(n,"model_name").options.values=["gemini-4-neon"];
        widget(n,"output_format").options.values=["text","json","list"];
        const set=(name,v)=>{{widget(n,name).value=v;}},to=(p,m)=>{{set("provider",p);set("model_name",m);followModel(n);}};
        watchBirth(n);{steps};await later();
        console.log(JSON.stringify({{...rawValues(n),listed:widget(n,"model_name").options.values.includes(modelOf(n)),brought:!!n.properties?.llmaDefault}}));"""
        done = subprocess.run(["node", "--input-type=module", "-e", code], capture_output=True, text=True, encoding="utf-8", timeout=30)
        self.assertEqual(done.returncode, 0, done.stderr[-800:])
        return json.loads(done.stdout)

    def assert_values(self, got: dict, **want):
        self.assertEqual({name: got[name] for name in want}, want)

    def test_a_new_node_starts_from_the_default(self):
        self.assert_values(self.after(""), provider=LUNA[0], model_name=LUNA[1], **SAVED, listed=True, brought=True, user_prompt="")

    def test_a_node_that_is_filled_when_it_is_made_does_not(self):
        for name, steps in (("a load, a paste, a clone, an undo", "settle(n)"), ("an API prompt with the pack's own values", "n.__llmaPicked=true"),
                            ("a tool that writes the values", 'set("user_prompt","a cat")')):
            with self.subTest(name):
                self.assert_values(self.after(steps), provider="Gemini", model_name="gemini-4-neon", thinking="recommended",
                                   max_tokens=0, output_format="text", brought=False)

    def test_a_provider_the_pack_does_not_have(self):
        self.assert_values(self.after("", start=("Nobody", "x")), provider="Gemini", thinking="recommended", brought=False)

    def test_a_pick_and_the_way_back(self):
        loaded = 'set("max_tokens",8000);settle(n);await later();'
        self.assert_values(self.after(loaded + 'to("OpenAI","gpt-6-luna")'), thinking="max", max_tokens=30000, output_format="text", brought=True)
        self.assert_values(self.after(loaded + 'to("OpenAI","gpt-6-luna");to("Grok (xAI)","grok-4.7")'),
                           thinking="recommended", max_tokens=8000, brought=False)

    def test_a_list_that_is_on_its_way_is_no_pick(self):
        loaded = 'set("provider","Custom");set("model_name","one");set("server_url","http://b");set("max_tokens",8000);settle(n);await later();'
        self.assert_values(self.after(loaded + 'to("Custom","<set server_url and refresh>");to("Custom","one")'), max_tokens=8000, server_url="http://b")
        self.assert_values(self.after('settle(n);await later();to("Custom","<set server_url and refresh>")'), server_url="http://a", max_tokens=0)


if __name__ == "__main__":
    unittest.main()
