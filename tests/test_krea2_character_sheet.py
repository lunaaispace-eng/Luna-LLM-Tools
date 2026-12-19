"""Check the Krea 2 Character Sheet preset through the writers' Markdown loader."""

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
        for rule in ("side profile", "seamless", "no borders", "square to the lens", "skin tone",
                     "A realistic image, a character reference sheet", "form-fitting sleeveless top", "barefoot"):
            with self.subTest(rule=rule):
                self.assertIn(rule, text)

    def test_first_view_framing_and_width(self):
        text = self.presets[TITLE]
        self.assertNotIn("collarbones", text)
        self.assertNotIn("filling most of the frame", text)
        self.assertIn("43 to 45 percent", text)
        self.assertIn("Keep the face, entire chest, both shoulders and any necklace", text)
        self.assertIn("preserve the portrait width", text)
        for sample in self.examples():
            self.assertIn("fills the whole left half of the picture", sample)
            self.assertIn("both shoulders fully in view", sample)
            self.assertTrue(sample.endswith("Sharp focus, clean crisp detail, true colour."))

    def examples(self):
        sections = self.presets[TITLE].split("## Worked example")[1:]
        self.assertEqual(len(sections), 2)
        return [s.split("Output —", 1)[1].strip() for s in sections]

    def test_crop_selection(self):
        text = self.presets[TITLE]
        rules = text.split("## Portrait crop")[1].split("## Each view")[0]
        self.assertIn("directly beneath her breasts", rules)
        self.assertIn("directly beneath his pectoral muscles", rules)
        self.assertIn("lower edge of their chest", rules)
        self.assertIn("Never infer gender", text)
        woman, man = self.examples()
        self.assertIn("directly beneath her breasts", woman)
        self.assertNotIn("pectoral", woman)
        self.assertIn("directly beneath his pectoral muscles", man)
        self.assertNotIn("breast", man)

    def test_stance(self):
        text = self.presets[TITLE]
        for stiff in ("hip-width", "standing tall", "arms relaxed straight", "legs straight and parallel",
                      "each foot directly below its knee", "leave the place and the pose out"):
            with self.subTest(stiff=stiff):
                self.assertNotIn(stiff, text)
        self.assertIn("same supporting leg", text)
        self.assertIn("in place of the corresponding defaults", text)
        woman, man = self.examples()
        for cue in ("one foot slightly ahead", "quiet confidence", "fingers gently curved",
                    "the same foot still slightly forward"):
            self.assertIn(cue, woman)
        self.assertIn("true side profile facing the left edge", man)
        self.assertIn("his right leg", man.split("Second view:")[1].split("Third view:")[0])
        self.assertIn("his right leg", man.split("Third view:")[1].split("Fourth view")[0])
        self.assertIn("his right leg", man.split("Fourth view")[1])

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
        for rule in ("## Safety", "under 18", "Keep everyone clothed and every view non-sexual", "use the base layer", "age-appropriate clothing"):
            with self.subTest(rule=rule):
                self.assertIn(rule, text)

    def test_adds_nothing_about_the_person(self):
        # Review 2026-12-13: what the user gives is kept (an age, a skin tone), nothing is invented, no barefoot added
        # to a named outfit, no hair placement in the worked example, a style changes nothing.
        text = self.presets[TITLE]
        self.assertIn("Never invent", text)
        self.assertNotIn("Clothing given without footwear", text)
        self.assertNotIn("her hair falling down her back", text)
        self.assertIn("A realistic image, a character reference sheet", text)
        self.assertIn("Ignore `style_description`", text)

    def test_side_and_back_keep_the_garments(self):
        rules = self.presets[TITLE].split("## Each view")[1].split("## Safety")[0]
        self.assertEqual(rules.count("the same garments, their straps and cut unchanged"), 2)
        woman, man = self.examples()
        self.assertIn("its cut and construction unchanged", woman.split("Right view:")[1])
        self.assertIn("its cut unchanged", man.split("Third view:")[1].split("Fourth view")[0])
        self.assertIn("retain their cut and fit", man.split("Fourth view")[1])

    def test_no_frontmatter_in_text(self):
        self.assertFalse(self.presets[TITLE].startswith("---"))


if __name__ == "__main__":
    unittest.main()
