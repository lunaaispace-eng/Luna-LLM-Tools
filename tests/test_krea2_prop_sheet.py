"""Krea 2 Prop Sheet preset (2026-12-20): listed by the writers, three views of one object, nobody in the picture.

The fixed sentences are the ones the skill image-generation sends (asset_prompts.py, job `prop`), which drew the ring box
sheets of 2026-12-20: the same wording, whoever writes the prompt.
"""

import re
import unittest

import _comfy

TITLE = "Krea 2 Prop Sheet"


class Krea2PropSheetTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.text = _comfy.load("llm_prompt_node").load_system_prompts()[TITLE]
        cls.example = cls.text.split("Output —\n", 1)[1].split("\n\n## Output contract", 1)[0]

    def test_fixed_sentences_are_the_example_s_own(self):
        for part in ("in three views on one continuous seamless plain white background, with bright, even, shadowless "
                     "high-key studio lighting, free of borders, dividing lines, text and labels.",
                     "whole, with clear space around it.",
                     "It is one and the same object in all three views, identical in shape, parts, materials, colours and "
                     "marks. Deep focus, sharp from its nearest edge to its farthest, clean crisp detail, true colour."):
            with self.subTest(part=part):
                self.assertEqual(self.text.count(part), 2)   # the rule and the example
                self.assertIn(part, self.example)

    def test_the_example_holds_no_person_and_nothing_alight(self):
        for word in ("hand", "hands", "finger", "person", "man", "woman", "fire", "flame", "glow", "lit", "prop", "video"):
            with self.subTest(word=word):
                self.assertIsNone(re.search(rf"\b{word}\b", self.example.lower()))

    def test_rules_present(self):
        for rule in ("Nobody and no hand is in the picture", "The user's own choice of views comes first",
                     "Lettering, a logo or an engraving only when the user gives it", "shown unlit unless"):
            with self.subTest(rule=rule):
                self.assertIn(rule, self.text)


if __name__ == "__main__":
    unittest.main()
