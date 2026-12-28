"""Every local model gets its model card's sampling, for the mode that runs (2026-12-12).

The expected values are copied from the Hugging Face cards (SPEC § 2, Sampling), not from the code. The names are
the ones each route builds: Luna-LLMPrompt's display name plus the GGUF architecture, LM Studio's key plus its
architecture, publisher and display name, and Strata's profile name plus its arch.
"""
import unittest

import _comfy

F = ("temperature", "top_p", "top_k", "min_p", "presence_penalty", "repetition_penalty")
ON = {
    "qwen4": (1.0, 0.95, 20, 0.0, 0.0, 1.0), "unbound": (0.7, 0.95, 20, 0.0, 0.0, 1.0),
    "qwen36_a3b": (1.0, 0.95, 20, 0.0, 1.5, 1.0), "qwen36_27b": (1.0, 0.95, 20, 0.0, 0.0, 1.0),
    "qwen38": (1.0, 0.95, 20, 0.0, 0.0, 1.0), "qwen35": (1.0, 0.95, 20, 0.0, 1.5, 1.0),
}
OFF = {k: (0.7, 0.8, 20, 0.0, 1.5, 1.0) for k in ON}
OFF["unbound"] = (0.7, 0.95, 20, 0.0, 1.5, 1.0)
ANY = {"gemma4": (1.0, 0.95, 64, 0.0, 0.0, 1.0), "orion": (0.9, 0.95, 64, 0.0, 0.0, 1.0),
       "melody": (0.8, 0.95, 64, 0.03, 0.0, 1.0),
       "glimmer": (1.0, 0.95, 64, 0.0, 0.0, 1.0)}   # Meta Muse-Glimmer 1.5 30B (Unsloth's page, 2026-12-28)
VL = {True: (0.7, 0.8, 20, 0.0, 1.5, 1.0), False: (1.0, 1.0, 40, 0.0, 2.0, 1.0)}

# (family string as the route builds it, family)
GGUF = [
    ("hauhaucs/gemma4-26b-a4b-uncensored-hauhaucs-balanced-q4_k_p.gguf gemma4", "gemma4"),
    ("hauhaucs/qwen3.5-9b-uncensored-hauhaucs-aggressive-q8_0.gguf qwen35", "qwen35"),
    ("hauhaucs/qwen3.6-35b-a3b-uncensored-hauhaucs-aggressive-iq4_xs.gguf qwen35moe", "qwen36_a3b"),
    ("ista-daslab/qwen4-35b-a3b-gsq-rco-iq3_xxs-00001-of-00002.gguf qwen4exp", "qwen4"),
    ("naphula/goetia-26b-a4b-v1.3-absolute-heretic-ara.i1-q4_k_m.gguf gemma4", "gemma4"),
    ("qwen3.6/qwen3.6-27b-uncensored-heretic-v2-native-mtp-preserved.q4_k_m.gguf qwen35", "qwen36_27b"),
    ("readyart/melody1437-26b-a4b-v2.0-q5_k_m.gguf gemma4", "melody"),
    ("supergemma/supergemma4-26b-uncensored-fast-v2-q4_k_m.gguf gemma4", "gemma4"),
    ("superqwen/superqwen3.8-27b-abliterated-q4_k_m.gguf qwen35", "qwen38"),
    ("thedrummer/orion-26b-a4b-v1.1.i1-q4_k_m.gguf gemma4", "orion"),
    ("llmfan46/qwen3.6-35b-a3b-uncensored-heretic-native-mtp-preserved-q4_k_m.gguf qwen35moe", "qwen36_a3b"),
    ("llmfan46/qwen3.8-27b-ultra-uncensored-heretic-native-mtp-preserved-q4_k_m.gguf qwen35", "qwen38"),
    ("llmfan46/gemma-4-26b-a4b-it-ultra-uncensored-heretic-q4_k_s.gguf gemma4", "gemma4"),
    ("llmfan46/gemma-4-31b-it-uncensored-heretic.i1-q4_k_m.gguf gemma4", "gemma4"),
    ("mradermacher/qwen3-vl-8b-instruct-c_abliterated-v3.q8_0.gguf qwen3vl", "vl"),
    ("nokeepai/qwen4-35b-a3b-unbound-iq4_xs-00001-of-00002.gguf qwen4exp", "unbound"),
    ("unsloth/qwen4-35b-a3b-ud-q4_k_xl-00001-of-00002.gguf qwen4exp", "qwen4"),
    ("unsloth/muse-glimmer-1.5-30b-ud-q4_k_xl.gguf muse-glimmer", "glimmer"),
]
# LM Studio records as /api/v1/models gives them (the fields the family name reads).
LMS = [
    ({"key": "iq4_xs", "architecture": "qwen4exp", "publisher": "Qwen4-35B-A3B-Unbound-GGUF",
      "display_name": "Qwen4 35B A3B Unbound"}, "unbound"),
    ({"key": "orion-26b-a4b-v1.1", "architecture": "gemma4", "publisher": "TheDrummer",
      "display_name": "Orion 26B A4B v1.1"}, "orion"),
    ({"key": "melody1437-26b-a4b-v2.0", "architecture": "gemma4"}, "melody"),
    ({"key": "goetia-26b-a4b-v1.3-absolute-heretic-ara", "architecture": "gemma4"}, "gemma4"),
    ({"key": "qwen3.8-27b-heretic-mtp", "architecture": "qwen35"}, "qwen38"),
    ({"key": "qwen3.6-27b-uncensored-heretic-v2", "architecture": "qwen35"}, "qwen36_27b"),
    ({"key": "qwen3.5-9b-uncensored-aggressive", "architecture": "qwen35"}, "qwen35"),
    ({"key": "qwen3.6-35b-a3b-uncensored-hauhaucs-aggressive", "architecture": "qwen35moe"}, "qwen36_a3b"),
    ({"key": "qwen4-35b-a3b-gsq-rco", "architecture": "qwen4exp"}, "qwen4"),
    ({"key": "qwen3-vl-8b-instruct-c_abliterated-v3", "architecture": "qwen3vl"}, "vl"),
]


def card(fam, thinking, pictures):
    if fam in ANY:
        return ANY[fam]
    if fam == "vl":
        return VL[pictures]
    return (ON if thinking else OFF)[fam]


class CardSamplingTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.node = _comfy.load("llm_prompt_node")
        cls.api = _comfy.load("llm_prompt_api_node")

    def got(self, family, thinking, pictures):
        r = self.node._resolve_model_settings(family, thinking=thinking, pictures=pictures)
        self.assertIsNotNone(r, family)
        return tuple(r[k] for k in F)

    def test_gguf_names(self):
        for family, fam in GGUF:
            for thinking in (False, True):
                for pictures in (False, True):
                    with self.subTest(family=family, thinking=thinking, pictures=pictures):
                        self.assertEqual(self.got(family, thinking, pictures), card(fam, thinking, pictures))

    def test_lmstudio_names(self):
        for rec, fam in LMS:
            family = self.api._lmstudio_family(rec, rec["key"])
            for thinking in (False, True):
                for pictures in (False, True):
                    with self.subTest(key=rec["key"], thinking=thinking, pictures=pictures):
                        self.assertEqual(self.got(family, thinking, pictures), card(fam, thinking, pictures))

    def test_strata_profiles(self):
        for name, fam in (("qwen4-35b-a3b-ud-q4_k_xl qwen4exp_q4_lite", "qwen4"),
                          ("qwen4-35b-a3b-gsq-rco-iq3_xxs qwen4exp_q4_lite", "qwen4"),
                          ("qwen4-35b-a3b-custom-unbound-v1-3-iq4-xs qwen4exp_q4_lite", "unbound"),
                          ("glimmer-ud-q4_k_xl muse-glimmer", "glimmer"),
                          ("glimmer-chips-ud-q4_k_xl muse-glimmer", "glimmer")):
            for thinking in (False, True):
                with self.subTest(name=name, thinking=thinking):
                    self.assertEqual(self.got(name, thinking, False), card(fam, thinking, False))

    def test_lmstudio_thinking_is_what_is_sent(self):
        rec = {"capabilities": {"reasoning": {"allowed_options": ["off", "on"], "default": "on"}}}
        thinks = self.api._lmstudio_thinks
        self.assertFalse(thinks(rec, "off"))
        self.assertFalse(thinks(rec, "none"))
        for effort in ("low", "medium", "high", "xhigh", "on"):
            self.assertTrue(thinks(rec, effort), effort)
        self.assertTrue(thinks(rec, "default"))       # nothing sent: the model's default (on) runs
        self.assertFalse(thinks({"capabilities": {}}, "low"))   # a model without reasoning never thinks

    def test_an_unknown_family_has_no_card(self):
        self.assertIsNone(self.node._resolve_model_settings("llama-3.1-8b.gguf llama", thinking=True))


if __name__ == "__main__":
    unittest.main()
