"""Krea 2 Location Plate preset (2026-12-16): listed by the writers, and it carries the plate rules.

A location plate is a reference for video: the video model brings to life whatever the picture shows. In Ashes in Bloom
the word "embers" in plate prompts became open fires on the floor, and the video model ignored "no flame". So the
plate is empty and still, nothing that moves or burns is written unless the user names it, and nothing kept out is
named, not even with "no" or "without".
"""

import re
import unittest

import _comfy

TITLE = "Krea 2 Location Plate"


class Krea2LocationPlateTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.presets = _comfy.load("llm_prompt_node").load_system_prompts()

    def _example(self):
        text = self.presets[TITLE]
        return text.split("Output —\n", 1)[1].split("\n\n## Output contract", 1)[0]

    def test_listed(self):
        self.assertIn(TITLE, self.presets)

    def test_fixed_rules_present(self):
        text = self.presets[TITLE]
        for rule in ("A realistic photograph of an empty", "eye level", "three-quarter angle", "deep focus",
                     "One light per plate", "Never name a thing", "leave the people and their action out",
                     "to the horizon", "Straight verticals, a level camera", "## Safety"):
            with self.subTest(rule=rule):
                self.assertIn(rule, text)

    def test_worked_example_is_still_and_empty(self):
        # The example is what writers copy: nothing in it may burn, move, glow, hold a person or name a dish.
        example = self._example().lower()
        self.assertTrue(example.startswith("a realistic photograph of an empty"))
        for word in ("fire", "flame", "candle", "ember", "coal", "spark", "smoke", "steam", "mist", "fog", "haze",
                     "glow", "flicker", "plate", "reference", "person", "people", "woman", "figure", "silhouette",
                     "crowd"):
            with self.subTest(word=word):
                self.assertNotIn(word, example)
        for word in ("no", "without", "man"):
            with self.subTest(word=word):
                self.assertIsNone(re.search(rf"\b{word}\b", example))

    def test_no_frontmatter_in_text(self):
        self.assertFalse(self.presets[TITLE].startswith("---"))


if __name__ == "__main__":
    unittest.main()
