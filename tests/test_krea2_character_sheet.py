"""Krea 2 Character Sheet preset (2026-12-13): listed by the writers, and it carries the user's fixed sheet rules.

The rules are the user's, given after eight failed Lisa sheets: one seamless white or very light grey background, no
dividers, no complexion, square shoulders and a direct look, a tight close-up, a side profile as the fourth view, and
everything about the person (clothes, accessories, traits) from the user, with a gender-neutral base layer otherwise.
"""

import unittest

import _comfy

TITLE = "Krea 2 Character Sheet"


class Krea2CharacterSheetTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.presets = _comfy.load("llm_prompt_node").load_system_prompts()

    def test_listed(self):
        self.assertIn(TITLE, self.presets)

    def test_fixed_rules_present(self):
        text = self.presets[TITLE]
        for rule in ("side profile", "seamless", "no borders", "square to the lens", "collarbones", "skin tone",
                     "A realistic image, a character reference sheet", "form-fitting sleeveless top", "barefoot"):
            with self.subTest(rule=rule):
                self.assertIn(rule, text)

    def test_trigger_word_kept(self):
        # The user writes the LoRA trigger ("lisavx") into the prompt (2026-12-13).
        text = self.presets[TITLE]
        self.assertIn("trigger word", text)
        self.assertIn("lisavx", text)

    def test_character_named(self):
        # The user, 2026-12-13: the sheet names the character, as the user wrote the name.
        text = self.presets[TITLE]
        # Simplified the same day: the person word, then the name or trigger as written ("a woman lisavx").
        self.assertIn("character reference sheet of a woman lisavx in", text)
        self.assertNotIn("one woman", text)

    def test_safety_section_present(self):
        text = self.presets[TITLE]
        for rule in ("## Safety", "under 18", "clothed in every view"):
            with self.subTest(rule=rule):
                self.assertIn(rule, text)

    def test_adds_nothing_about_the_person(self):
        # Review 2026-12-13: what the user gives is kept (an age, a skin tone), nothing is invented, no barefoot added
        # to a named outfit, no hair placement in the worked example, a style changes nothing.
        text = self.presets[TITLE]
        self.assertIn("Never invent", text)
        self.assertNotIn("Clothing given without footwear", text)
        self.assertNotIn("her hair falling down her back", text)
        self.assertIn("always a realistic photograph", text)

    def test_side_and_back_keep_the_garments(self):
        # The user, 2026-12-13: Krea redrew straps from behind (wide at the front, strapless or thin at the back).
        # Side and back views hold the same garments: the two view rules and the worked example's side and back views.
        self.assertGreaterEqual(self.presets[TITLE].count("the same garments, their straps and cut unchanged"), 4)

    def test_no_frontmatter_in_text(self):
        self.assertFalse(self.presets[TITLE].startswith("---"))


if __name__ == "__main__":
    unittest.main()
