"""A choice saved before the Thinking control keeps its meaning: the same cases in Python (API-format prompts, Luna
Director's films) and in the node's JavaScript (saved workflows)."""
import json
import shutil
import subprocess
import unittest
from pathlib import Path

import _comfy

HERE = Path(__file__).resolve().parent
CASES = json.loads((HERE / "legacy_thinking_cases.json").read_text(encoding="utf-8"))["cases"]


class LegacyThinkingTest(unittest.TestCase):
    def test_in_python(self):
        rules = _comfy.load("writer_rules")
        for case in CASES:
            with self.subTest(**case):
                self.assertEqual(rules.legacy_thinking(case["provider"], case["model"], case["saved"],
                                                       by_hand=case["by_hand"]), case["is"])

    @unittest.skipUnless(shutil.which("node"), "node is not installed")
    def test_in_javascript(self):
        module = (HERE.parent / "web" / "llm_prompt_api_legacy.mjs").as_uri()
        script = (f"import {{ legacyThinking }} from {json.dumps(module)};"
                  "let t='';for await(const c of process.stdin)t+=c;"
                  "console.log(JSON.stringify(JSON.parse(t).map(c=>legacyThinking(c.provider,c.model,c.saved))));")
        cases = [c for c in CASES if not c["by_hand"]]
        done = subprocess.run(["node", "--input-type=module", "-e", script], input=json.dumps(cases), text=True,
                              capture_output=True, encoding="utf-8", timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr)
        got = json.loads(done.stdout)
        for case, level in zip(cases, got):
            with self.subTest(**case):
                self.assertEqual(level, case["is"])


if __name__ == "__main__":
    unittest.main()
