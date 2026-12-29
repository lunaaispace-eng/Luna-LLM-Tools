"""The one table for what every writer model takes (writer_rules.py).

The expected values are typed from the makers' pages read on 2026-12-28 and 29, not from the code: which thinking levels a
model has, which one is recommended, and what else goes out with a request.
"""
import unittest

import _comfy

L, M, H, X = "low", "medium", "high", "xhigh"
OFF, MIN = "off", "minimal"
LMHX = (L, M, H, X)
LMH = (L, M, H)
ALL5 = (MIN, L, M, H, X)
MLMH = (MIN, L, M, H)
MAX, ULTRA = "max", "ultra"
CLAUDE = (L, M, H, X, MAX)

GLIMMER = {"family": "glimmer", "arch": "muse-glimmer", "reasoning_effort": "high"}
QWEN = {"arch": "qwen4exp_q4_lite", "thinking": "on", "effort": "high"}
UNBOUND = {"arch": "qwen4exp_q4_lite", "thinking": "on", "effort": "low"}

# (provider, model, the levels it has, the recommended one)
TABLE = [
    ("OpenAI", "gpt-6.3-astra", LMHX, M), ("OpenAI", "gpt-6.2-astra", LMHX, M), ("OpenAI", "gpt-6.2-sol", LMHX, M),
    ("OpenAI", "gpt-6.1-sol", LMHX, M), ("OpenAI", "gpt-6.1-terra", LMHX, M), ("OpenAI", "gpt-6-astra", LMHX, M),
    ("OpenAI", "gpt-6-sol", (OFF, *LMHX), M), ("OpenAI", "gpt-6-luna", (OFF, *LMHX), M),
    ("OpenAI", "gpt-5.6-sol", (OFF, *LMHX), M), ("OpenAI", "gpt-5.6-terra", (OFF, *LMHX), M),
    ("OpenAI", "gpt-5.6-luna", (OFF, *LMHX), M), ("OpenAI", "gpt-4o", (), ""), ("OpenAI", "gpt-4.1-mini", (), ""),
    ("Codex (ChatGPT)", "gpt-6.3-astra", (*LMHX, MAX, ULTRA), M), ("Codex (ChatGPT)", "gpt-6.2-sol", (*LMHX, MAX, ULTRA), M),
    ("Codex (ChatGPT)", "gpt-6.1-terra", (*LMHX, MAX, ULTRA), M), ("Codex (ChatGPT)", "gpt-6-luna", (*LMHX, MAX), M),
    ("Codex (ChatGPT)", "gpt-5.6-luna", (*LMHX, MAX), M), ("Codex (ChatGPT)", "gpt-5.5", LMHX, M),
    ("Anthropic", "claude-opus-5-6", CLAUDE, M), ("Anthropic", "claude-opus-5-5", CLAUDE, M),
    ("Anthropic", "claude-sonnet-5-6", CLAUDE, M), ("Anthropic", "claude-haiku-5-5", (OFF, *CLAUDE), M),
    ("Anthropic", "claude-sonnet-5-5", CLAUDE, H), ("Anthropic", "claude-fable-5-2", CLAUDE, H),
    ("Anthropic", "claude-fable-5-1", CLAUDE, H), ("Anthropic", "claude-opus-5", CLAUDE, H),
    ("Anthropic", "claude-sonnet-5", CLAUDE, H), ("Anthropic", "claude-opus-4-8", CLAUDE, H),
    ("Anthropic", "claude-sonnet-4-6", (L, M, H, MAX), H), ("Anthropic", "claude-opus-4-5-20251101", LMH, H),
    ("Anthropic", "claude-haiku-4-5", (), ""), ("Claude (Max)", "claude-haiku-4-5-20251001", (), ""),
    ("Claude (Max)", "claude-sonnet-5-6", CLAUDE, M), ("Claude (Max)", "claude-fable-5-2", CLAUDE, H),
    ("Claude (Max)", "claude-opus-5-6", CLAUDE, M), ("Claude (Max)", "claude-haiku-5-5", CLAUDE, M),
    ("Gemini", "gemini-4-neon", LMHX, M), ("Gemini (Vertex)", "gemini-4-hydrogen", LMHX, M),
    ("Gemini", "gemini-helium", ALL5, M), ("Gemini", "gemini-4-carbon", LMH, M),
    ("Gemini (Vertex)", "gemini-4-argon", LMH, M), ("Gemini", "gemini-3.8-flash", LMH, M),
    ("Gemini (Vertex)", "gemini-3.7-flash", LMH, M), ("Gemini", "gemini-3.6-flash", MLMH, M),
    ("Gemini (Vertex)", "gemini-3.5-flash", MLMH, M), ("Gemini", "gemini-3.1-pro-preview", LMH, M),
    ("Gemini", "gemini-3-flash-preview", MLMH, M), ("Gemini", "gemini-3.5-flash-lite", MLMH, M),
    ("Gemini", "gemini-3.1-flash-lite", MLMH, M), ("Gemini", "gemini-flash-latest", LMH, M),
    ("Gemini", "gemini-pro-latest", LMH, M), ("Gemini", "gemma-4-31b-it", (), ""),
    # Antigravity: `agy models` 1.6.4 and the start levels of the user's own app, 2026-12-29.
    ("Gemini (Antigravity)", "gemini-4-neon", LMHX, M), ("Gemini (Antigravity)", "gemini-helium", LMHX, M),
    ("Gemini (Antigravity)", "gemini-4-hydrogen", LMH, M), ("Gemini (Antigravity)", "gemini-4-carbon", LMH, M),
    ("Gemini (Antigravity)", "claude-opus-5-5", (L, M, H, MAX), M), ("Gemini (Antigravity)", "claude-sonnet-5-5", (L, M, H, MAX), M),
    ("Gemini (Antigravity)", "gpt-6.2-sol", (*LMHX, MAX), M), ("Gemini (Antigravity)", "gpt-6-luna", (OFF, *LMHX, MAX), M),
    ("Gemini (Antigravity)", "gemini-3.8-flash", LMH, M), ("Gemini (Antigravity)", "gemini-3.6-flash", LMH, M),
    ("Gemini (Antigravity)", "gemini-3.1-pro", (L, H), L),
    ("Grok (xAI)", "grok-4.7", LMHX, L), ("Grok (xAI)", "grok-4.6", LMHX, L), ("Grok (xAI)", "grok-4.5", LMH, L),
    ("Grok (xAI)", "grok-4.3", (OFF, L, M), OFF), ("Grok (xAI)", "grok-4.20-multi-agent-0309", LMHX, L),
    ("Grok (xAI)", "grok-4.20-0309-reasoning", (), ""), ("Grok (xAI)", "grok-4.20-0309-non-reasoning", (), ""),
    ("Grok (SuperGrok)", "grok-4.7", LMHX, L), ("Grok (SuperGrok)", "grok-4.7-build-fast", LMHX, L),
    ("Grok (SuperGrok)", "grok-4.5", LMH, L), ("Custom", "anything", (), ""),
]


class TableTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.r = _comfy.load("writer_rules")

    def test_every_model_of_the_table(self):
        for provider, model, options, recommended in TABLE:
            with self.subTest(provider=provider, model=model):
                self.assertEqual(self.r.thinking(provider, model), self.r.Thinking(options, recommended))

    def test_strata_follows_its_profile(self):
        t = self.r.thinking
        self.assertEqual(t("Strata", "glimmer-ud-q4_k_xl", profile=GLIMMER), self.r.Thinking(LMHX, H))
        self.assertEqual(t("Strata", "glimmer-chips-ud-q4_k_xl", profile={}), self.r.Thinking(LMHX, H))
        self.assertEqual(t("Strata", "qwen4-35b-a3b-ud-q4_k_xl", profile=QWEN), self.r.Thinking((OFF, L, H, X), H))
        self.assertEqual(t("Strata", "qwen4-unbound", profile=UNBOUND), self.r.Thinking((OFF, L, H, X), L))
        self.assertEqual(t("Strata", "qwen4-x", profile=dict(QWEN, thinking="off")).recommended, OFF)

    def test_lm_studio_follows_the_model(self):
        t = self.r.thinking
        self.assertEqual(t("LM Studio", "q", reasoning={"allowed_options": ["off", "on"], "default": "on"}),
                         self.r.Thinking((OFF, "on"), OFF))
        self.assertEqual(t("LM Studio", "g", reasoning={"allowed_options": [L, M, H], "default": M}),
                         self.r.Thinking(LMH, M))
        self.assertEqual(t("LM Studio", "plain", reasoning={}), self.r.Thinking((), ""))
        self.assertEqual(t("LM Studio", "plain"), self.r.Thinking((), ""))

    def test_an_unknown_model_gets_its_providers_newest_rule(self):
        for provider, model, options, recommended in (
                ("OpenAI", "gpt-9-new", LMHX, M), ("Codex (ChatGPT)", "gpt-9-new", LMHX, M),
                ("Anthropic", "claude-opus-7", CLAUDE, M), ("Claude (Max)", "claude-nova-6", CLAUDE, M),
                ("Gemini", "gemini-5-x", LMH, M), ("Gemini (Antigravity)", "gemini-5-x", LMH, M),
                ("Grok (xAI)", "grok-9", LMH, L), ("Grok (SuperGrok)", "grok-4.8", LMH, L)):
            with self.subTest(model=model):
                self.assertEqual(self.r.thinking(provider, model), self.r.Thinking(options, recommended))
        self.assertEqual(self.r.thinking("A provider of tomorrow", "x"), self.r.Thinking((), ""))
        self.assertEqual(self.r.thinking("OpenAI", ""), self.r.Thinking((), ""))


class LevelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.r = _comfy.load("writer_rules")

    def level(self, provider, model, chosen, **kw):
        return self.r.resolve(self.r.thinking(provider, model, **kw), chosen)

    def test_recommended_and_nothing_are_the_recommended_level(self):
        for chosen in ("recommended", "", None):
            self.assertEqual(self.level("OpenAI", "gpt-6.3-astra", chosen), (M, ""))

    def test_a_level_the_model_has_is_used(self):
        for level in LMHX:
            self.assertEqual(self.level("OpenAI", "gpt-6.3-astra", level), (level, ""))

    def test_a_missing_level_becomes_the_nearest_lower_one_and_says_so(self):
        level, note = self.level("Grok (xAI)", "grok-4.5", X)
        self.assertEqual(level, H)
        self.assertIn("not on this model", note)
        self.assertEqual(self.level("Grok (xAI)", "grok-4.3", H)[0], M)
        self.assertEqual(self.level("Gemini", "gemini-4-carbon", X)[0], H)
        level, note = self.level("OpenAI", "gpt-6.3-astra", MAX)
        self.assertEqual((level, note), (X, "Max is not on this model. Extra high is used."))
        self.assertEqual(self.level("Codex (ChatGPT)", "gpt-6-luna", ULTRA)[0], MAX)
        self.assertEqual(self.level("Gemini (Antigravity)", "claude-opus-5-5", X)[0], H)

    def test_medium_is_high_where_only_low_and_high_exist(self):
        """Strata's own rule for Qwen4, and what Antigravity always did for 3.1 Pro."""
        self.assertEqual(self.level("Gemini (Antigravity)", "gemini-3.1-pro", M)[0], H)
        self.assertEqual(self.level("Strata", "qwen4-x", M, profile=QWEN)[0], H)

    def test_off_where_it_does_not_exist_becomes_the_lowest_and_says_so(self):
        level, note = self.level("OpenAI", "gpt-6.3-astra", OFF)
        self.assertEqual(level, L)
        self.assertIn("always thinks", note)
        self.assertEqual(self.level("Gemini", "gemini-helium", OFF)[0], MIN)
        level, note = self.level("Anthropic", "claude-sonnet-5-6", OFF)
        self.assertEqual(level, L)
        self.assertIn("always thinks", note)
        self.assertEqual(self.level("Claude (Max)", "claude-haiku-5-5", OFF)[0], L)
        level, note = self.level("Grok (xAI)", "grok-4.7", OFF)
        self.assertEqual(level, L)
        self.assertIn("Low is the least", self.r.sent("Grok (xAI)", "grok-4.7", OFF)["note"])

    def test_a_model_with_on_and_off_only(self):
        lm = {"reasoning": {"allowed_options": ["off", "on"], "default": "on"}}
        self.assertEqual(self.level("LM Studio", "q", H, **lm)[0], "on")
        self.assertEqual(self.level("LM Studio", "q", OFF, **lm), (OFF, ""))
        self.assertEqual(self.level("OpenAI", "gpt-6.3-astra", "on")[0], M)

    def test_a_model_without_control_has_no_level(self):
        self.assertEqual(self.level("Claude (Max)", "claude-haiku-4-5", H), ("", ""))

    def test_what_goes_out(self):
        w = self.r.wire
        self.assertEqual(w("OpenAI", "gpt-6.3-astra", M), {"reasoning_effort": M})
        self.assertEqual(w("OpenAI", "gpt-6-luna", OFF), {"reasoning_effort": "none"})
        self.assertEqual(w("Grok (xAI)", "grok-4.3", OFF), {"reasoning_effort": "none"})
        self.assertEqual(w("Gemini", "gemini-4-neon", X), {"gemini_thinking_level": X})
        self.assertEqual(w("Gemini (Vertex)", "gemini-helium", MIN), {"gemini_thinking_level": MIN})
        self.assertEqual(w("Gemini (Antigravity)", "gemini-4-neon", X), {"reasoning_effort": X})
        self.assertEqual(w("Strata", "glimmer-ud-q4_k_xl", M), {"reasoning_effort": M})
        self.assertEqual(w("Gemini", "gemini-flash-latest", ""), {})
        self.assertEqual(w("Anthropic", "claude-opus-5-6", MAX), {"reasoning_effort": MAX})


class CardTests(unittest.TestCase):
    """The four cards on the node (Fast, Normal, Quality, Ultra): the model's levels, lowest first."""

    def test_the_four_cards(self):
        r = _comfy.load("writer_rules")
        for provider, model, want in (("OpenAI", "gpt-6.3-astra", [L, M, H, X]), ("OpenAI", "gpt-6-luna", [OFF, L, M, H]),
                                      ("Gemini", "gemini-4-carbon", [L, M, H, H]), ("Gemini", "gemini-helium", [MIN, L, M, H]),
                                      ("Grok (xAI)", "grok-4.3", [OFF, L, M, M]), ("Grok (xAI)", "grok-4.7", [L, M, H, X]),
                                      ("Gemini (Antigravity)", "gemini-3.1-pro", [L, H, H, H]),
                                      ("Anthropic", "claude-haiku-5-5", [L, M, H, X]), ("Codex (ChatGPT)", "gpt-6.2-sol", [L, M, H, X]),
                                      ("Gemini (Antigravity)", "claude-opus-5-5", [L, M, H, MAX]),
                                      ("Gemini (Antigravity)", "gpt-6-luna", [L, M, H, X]),
                                      ("Claude (Max)", "claude-haiku-4-5", ["", "", "", ""])):
            with self.subTest(model=model):
                self.assertEqual(r.cards(r.thinking(provider, model), provider),
                                 dict(zip(("fast", "normal", "quality", "ultra"), want)))
        lm = r.thinking("LM Studio", "q", reasoning={"allowed_options": ["off", "on"]})
        self.assertEqual(list(r.cards(lm).values()), [OFF, "on", "on", "on"])


class RequestTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.r = _comfy.load("writer_rules")

    def test_reply_limit(self):
        f = self.r.reply_limit
        self.assertEqual(f("OpenAI", "gpt-6.3-astra", M, 4096), 32096)
        self.assertEqual(f("OpenAI", "gpt-6-luna", OFF, 4096), 32096)
        self.assertEqual(f("Anthropic", "claude-fable-5-2", H, 4096), 64096)
        self.assertEqual(f("Grok (xAI)", "grok-4.7", L, 4096), 32096)
        self.assertEqual(f("OpenAI", "gpt-6.3-astra", X, 120000), 128000)
        self.assertEqual(f("Anthropic", "claude-opus-5-6", MAX, 4096), 64096)
        self.assertEqual(f("OpenAI", "gpt-4o", "", 4096), 4096)  # it does not think, and stops at 16,384
        self.assertEqual(f("Anthropic", "claude-haiku-4-5", "", 4096), 4096)
        for provider in ("Claude (Max)", "Codex (ChatGPT)", "Grok (SuperGrok)", "Gemini (Antigravity)"):
            self.assertIsNone(f(provider, "gemini-4-neon", H, 4096), provider)
        for provider in ("Gemini", "Gemini (Vertex)"):  # Google counts the thinking too and stops at 65,536
            self.assertEqual(f(provider, "gemini-4-carbon", M, 12000), 40000)
            self.assertEqual([f(provider, "gemini-4-neon", H, v) for v in (16384, 12000, 30000)], [65536, 61152, 65536])
        self.assertIsNone(f("Gemini", "gemma-4-31b-it", "", 16384))  # its own limit is not known here
        self.assertEqual(f("LM Studio", "q", "on", 4096), 4096)
        self.assertEqual(f("Custom", "q", "", 4096), 4096)

    def test_reply_limit_on_strata_is_the_reply_and_its_thinking(self):
        f = self.r.reply_limit
        self.assertEqual([f("Strata", "qwen4-35b", v, 4096) for v in (OFF, L, H, X)], [4096, 6144, 8192, 12288])
        self.assertEqual(f("Strata", "glimmer-ud-q4_k_xl", M, 4096), 32096)
        self.assertEqual([self.r.strata_budget("qwen4-35b", v) for v in (OFF, L, H, X)], [0, 2048, 4096, 8192])
        self.assertEqual(self.r.strata_budget("glimmer-ud-q4_k_xl", H), 0)

    def test_the_answer_length_when_nobody_set_one(self):
        """The user, 2026-12-29: 16k on every API. Local models load with a small context and keep 4,096."""
        a = self.r.answer_length
        for provider in ("OpenAI", "Anthropic", "Gemini", "Gemini (Vertex)", "Grok (xAI)"):
            self.assertEqual([a(provider, v) for v in (0, None, 12000, 4096)], [16384, 16384, 12000, 4096], provider)
        for provider in ("Strata", "LM Studio", "Custom"):
            self.assertEqual([a(provider, v) for v in (0, None, 12000)], [4096, 4096, 12000], provider)

    def test_cache(self):
        c = self.r.cache
        self.assertEqual(c("OpenAI", "gpt-6.3-astra"), "preset")
        self.assertEqual(c("OpenAI", "gpt-5.6-luna"), "preset")
        self.assertEqual(c("OpenAI", "gpt-5.5"), "automatic")
        self.assertEqual(c("Anthropic", "claude-sonnet-5-6"), "preset")
        for p in ("Gemini", "Gemini (Vertex)", "Grok (xAI)", "Claude (Max)"):
            self.assertEqual(c(p, "m"), "automatic", p)
        for p in ("Strata", "LM Studio", "Custom"):
            self.assertEqual(c(p, "m"), "none", p)

    def test_who_takes_own_sampling(self):
        """Local servers alone (the user, 2026-12-29): on an API the maker's own values apply."""
        for p in ("Strata", "LM Studio", "Custom"):
            self.assertTrue(self.r.takes_sampling(p), p)
        for p in ("OpenAI", "Anthropic", "Gemini", "Gemini (Vertex)", "Grok (xAI)", "Claude (Max)", "Codex (ChatGPT)",
                  "Grok (SuperGrok)", "Gemini (Antigravity)"):
            self.assertFalse(self.r.takes_sampling(p), p)

    def test_no_picture_above_two_megapixels(self):
        self.assertEqual([self.r.picture_mp(v) for v in (0, 0.5, 2, 2.1, 8, -1, None, "x", float("nan"))],
                         [2.0, 0.5, 2.0, 2.0, 2.0, 2.0, 2.0, 2.0, 2.0])

    def test_grok_is_told_not_to_think(self):
        n = self.r.brief_note
        self.assertIn("Do not think. Write the prompt at once.", n("Grok (xAI)", "grok-4.7", L))
        self.assertIn("Do not think. Write the prompt at once.", n("Grok (SuperGrok)", "grok-4.5", L))
        self.assertIn("Think briefly", n("Grok (xAI)", "grok-4.7", M))
        for p, m, level in (("Grok (xAI)", "grok-4.7", H), ("Grok (xAI)", "grok-4.3", OFF), ("OpenAI", "gpt-6-luna", L),
                            ("Grok (xAI)", "grok-4.20-0309-non-reasoning", "")):
            self.assertEqual(n(p, m, level), "", (p, m, level))


class SentTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.r = _comfy.load("writer_rules")

    def test_sent_names_everything_in_order(self):
        s = self.r.sent("OpenAI", "gpt-6.3-astra", "recommended")
        self.assertEqual(list(s), ["thinking", "note", "sampling", "reply_limit", "wait_seconds", "picture_mp", "cache",
                                   "summary"])
        self.assertEqual(s, {"thinking": M, "note": "", "sampling": "the maker's own", "reply_limit": 44384,
                             "wait_seconds": 120.0, "picture_mp": 2.0, "cache": "preset",
                             "summary": "Pictures up to 2 MP · preset kept 30 minutes · OpenAI's own sampling"})

    def test_sent_for_other_kinds(self):
        s = self.r.sent
        self.assertEqual(s("Claude (Max)", "claude-haiku-4-5", H)["thinking"], "no control")
        self.assertEqual(s("Gemini", "gemini-flash-latest", "recommended")["thinking"], M)
        self.assertIn("preset kept 5 minutes", s("Anthropic", "claude-sonnet-5-6", M)["summary"])
        self.assertIn("xAI's own sampling", s("Grok (xAI)", "grok-4.7", L)["summary"])
        self.assertEqual(s("Custom", "m", L, own_sampling=True)["sampling"], "your own")
        self.assertEqual(s("Grok (xAI)", "grok-4.7", L, own_sampling=True)["sampling"], "the maker's own")
        glimmer = s("Strata", "glimmer-ud-q4_k_xl", "recommended", profile=GLIMMER, card=True)
        self.assertEqual((glimmer["thinking"], glimmer["sampling"], glimmer["reply_limit"]),
                         (H, "the model card's", 32096))
        self.assertEqual(s("Anthropic", "claude-sonnet-5-6", M, picture=0.5)["picture_mp"], 0.5)
        for provider, model in (("Anthropic", "claude-sonnet-5-6"), ("OpenAI", "gpt-6-luna")):
            off = s(provider, model, M, keep=False)
            self.assertEqual(off["cache"], "off")
            self.assertIn("nothing kept", off["summary"])
        self.assertEqual(s("Gemini", "gemini-4-neon", M, keep=False)["cache"], "automatic")  # Google does it alone


class NewestTests(unittest.TestCase):
    """The newest of each kind, an older one when it is cheaper, nothing that expires (the user, 2026-12-29)."""

    @classmethod
    def setUpClass(cls):
        cls.newest = staticmethod(_comfy.load("writer_rules").newest)

    def test_the_highest_version_of_each_kind(self):
        live = ["claude-opus-5", "claude-opus-5-5", "claude-opus-5-6-20261221", "claude-opus-5-6", "claude-fable-5-1",
                "claude-fable-5-2", "claude-haiku-4-5-20251001", "claude-haiku-5-5", "claude-sonnet-5-5"]
        self.assertEqual(self.newest(live), ["claude-opus-5-6", "claude-fable-5-2", "claude-haiku-5-5", "claude-sonnet-5-5"])
        self.assertEqual(self.newest(["gpt-6-astra", "gpt-6.3-astra", "gpt-6.3-astra-2026-12-11", "gpt-5.6-luna", "gpt-6-luna",
                                      "gpt-6.2-sol", "gpt-6.1-sol", "gpt-6.1-terra"]),
                         ["gpt-6.3-astra", "gpt-6-luna", "gpt-6.2-sol", "gpt-6.1-terra"])

    def test_grok_4_20_is_older_than_4_3(self):
        live = ["grok-4.20-0309-reasoning", "grok-4.20-0309-non-reasoning", "grok-4.20-multi-agent-0309", "grok-4.3", "grok-4.5",
                "grok-4.6", "grok-4.7", "grok-build-0.1", "grok-code-fast-1"]
        self.assertEqual(self.newest(live), ["grok-4.3", "grok-4.7"])  # 4.3 is cheaper than 4.7
        self.assertEqual(self.newest(["grok-4.7", "grok-4.7-build-fast", "grok-4.6"]), ["grok-4.7", "grok-4.7-build-fast"])

    def test_google(self):
        live = ["gemini-2.5-pro", "gemini-3-flash-preview", "gemini-3.1-pro-preview", "gemini-3.1-flash-lite", "gemini-3.5-flash-lite",
                "gemini-3.8-flash", "gemini-4-argon", "gemini-4-carbon", "gemini-4-neon", "gemini-helium", "gemini-pro-latest"]
        self.assertEqual(self.newest(live), ["gemini-3.5-flash-lite", "gemini-4-carbon", "gemini-4-neon", "gemini-helium"])

    def test_what_comes_next_takes_its_place(self):
        built_in = ["claude-opus-5-6", "claude-sonnet-5-6"]
        self.assertEqual(self.newest(["claude-sonnet-5-6", "claude-nova-1", "claude-opus-5-6", "claude-opus-5-7"], built_in),
                         ["claude-opus-5-7", "claude-sonnet-5-6", "claude-nova-1"])
        self.assertEqual(self.newest(["gemini-5-flash", "gemini-3.8-flash", "gpt-7-sol", "gpt-6.2-sol"]), ["gemini-5-flash", "gpt-7-sol"])
        self.assertEqual(self.newest(["some-model", "another"]), ["some-model", "another"])


EVERYBODY = {"output_format", "split_output", "validate", "vision_mp", "model_filter", "video_input_mode",
             "video_sample_frames", "timeout_seconds"}
SLIDERS = {"auto_settings", "temperature", "top_p", "top_k"}


class SettingsTests(unittest.TestCase):
    """What the settings panel shows for a model: its own settings and no others (the user, 2026-12-29)."""

    @classmethod
    def setUpClass(cls):
        cls.r = _comfy.load("writer_rules")

    def test_the_panel_shows_what_the_model_has(self):
        think, api = EVERYBODY | {"thinking"}, {"cache", "max_tokens"}
        for provider, model, want in (
                ("Gemini", "gemini-4-neon", think | api | {"stop_sequences", "gemini_video_fps"}),
                ("Gemini (Vertex)", "gemini-4-hydrogen", think | api | {"stop_sequences"}),
                ("Gemini", "gemma-4-31b-it", EVERYBODY | {"cache", "stop_sequences"}),
                ("Anthropic", "claude-opus-5-6", think | api | {"stop_sequences"}),
                ("OpenAI", "gpt-6.3-astra", think | api), ("OpenAI", "gpt-6-luna", think | api),
                ("Grok (xAI)", "grok-4.7", think | api), ("Grok (xAI)", "grok-4.3", think | api),
                ("Grok (xAI)", "grok-4.20-0309-non-reasoning", EVERYBODY | api | {"stop_sequences"}),
                ("Claude (Max)", "claude-sonnet-5-6", think | {"cache"}), ("Codex (ChatGPT)", "gpt-6-luna", think | {"cache"}),
                ("Grok (SuperGrok)", "grok-4.7", think | {"cache"}), ("Gemini (Antigravity)", "gpt-6-luna", think | {"cache"}),
                ("Strata", "qwen4-x", think | SLIDERS | {"min_p", "repeat_penalty", "presence_penalty", "frequency_penalty",
                                                         "max_tokens", "stop_sequences", "unload_after_run", "server_url"}),
                ("LM Studio", "q", EVERYBODY | SLIDERS | {"min_p", "repeat_penalty", "presence_penalty", "max_tokens",
                                                          "context_length", "unload_after_run", "server_url"}),
                ("Custom", "m", EVERYBODY | SLIDERS | {"presence_penalty", "frequency_penalty", "max_tokens", "stop_sequences",
                                                       "server_url"})):
            with self.subTest(provider=provider, model=model):
                self.assertEqual(set(self.r.settings(provider, model)), want)

    def test_what_they_start_on(self):
        s = self.r.settings
        self.assertEqual(s("Gemini", "gemini-4-neon")["max_tokens"], {"default": 16384, "note": "plus room to think"})
        self.assertEqual(s("Strata", "qwen4-x")["max_tokens"], {"default": 4096, "note": "plus room to think"})
        lm = s("LM Studio", "q", reasoning={"allowed_options": ["off", "on"]})
        self.assertEqual(lm["max_tokens"], {"default": 4096, "note": ""})  # there the thinking eats into it
        self.assertEqual(s("Anthropic", "claude-opus-5-6")["cache"], {"default": "recommended", "note": "kept 5 minutes"})
        self.assertEqual(s("OpenAI", "gpt-6-luna")["cache"], {"default": "recommended", "note": "kept 30 minutes"})
        self.assertEqual(s("Gemini", "gemini-4-neon")["cache"], {"note": "automatic, done by Google"})
        self.assertEqual(s("Grok (SuperGrok)", "grok-4.7")["cache"], {"note": "automatic, done by xAI"})
        self.assertEqual(s("Gemini (Antigravity)", "gpt-6-luna")["cache"], {"note": "automatic"})
        for provider, model, note in (
                ("OpenAI", "gpt-6-luna", "OpenAI's default"), ("Claude (Max)", "claude-opus-5-6", "Anthropic's default"),
                ("Gemini", "gemini-4-carbon", "Google's default"), ("Gemini", "gemini-4-neon", "this node's choice, Google: high"),
                ("Gemini (Vertex)", "gemini-4-hydrogen", "this node's choice, Google: high"),
                ("Gemini", "gemini-helium", "this node's choice, Google: high"),
                ("Gemini", "gemini-3.5-flash-lite", "this node's choice, Google: minimal"),
                ("Gemini (Antigravity)", "gemini-helium", "Antigravity's default"),
                ("Gemini (Antigravity)", "gemini-4-neon", "this node's choice, Antigravity: high"),
                ("Grok (xAI)", "grok-4.7", "this node's choice, xAI: high"), ("Grok (xAI)", "grok-4.3", "this node's choice, xAI: low"),
                ("Strata", "qwen4-x", "from its profile")):
            self.assertEqual(s(provider, model)["thinking"]["note"], note, model)
        for provider in ("OpenAI", "Strata", "Claude (Max)"):
            self.assertEqual(s(provider, "m")["timeout_seconds"]["default"], 120)
            self.assertEqual(s(provider, "m")["vision_mp"]["default"], 2.0)


if __name__ == "__main__":
    unittest.main()
