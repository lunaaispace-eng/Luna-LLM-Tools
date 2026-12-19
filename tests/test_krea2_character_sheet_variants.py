"""The two Krea 2 presets keep their own crop and example in both writers."""

import unittest

import _comfy

BASE = "Krea 2 Character Sheet"
FEMALE = BASE + " — Female"
MALE = BASE + " — Male"


class CharacterSheetVariantsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.local = _comfy.load("llm_prompt_node").SYSTEM_PROMPTS
        cls.api = _comfy.load("llm_prompt_api_node").load_system_prompts()

    def test_both_writers_keep_all_three_choices(self):
        for title in (BASE, FEMALE, MALE):
            with self.subTest(title=title):
                self.assertEqual(self.local[title], self.api[title])
                self.assertFalse(self.local[title].startswith("---"))

    def test_separate_portrait_rules_and_examples(self):
        for title, crop, other in (
            (FEMALE, "directly beneath her breasts", r"(?i)\b(man|male|he|his|him|pectoral|Marco)\b"),
            (MALE, "directly beneath his pectoral muscles", r"(?i)\b(woman|female|she|her|breasts?|lisavx)\b"),
        ):
            with self.subTest(title=title):
                text = self.local[title]
                rules, example = text.split("## Worked example")
                self.assertIn(crop, rules.split("## Portrait crop")[1])
                self.assertIn(crop, example.split("Output —")[1])
                self.assertNotRegex(text, other)
                self.assertNotIn("lower edge of their chest", text)

    def test_each_preset_supports_both_layouts_and_natural_stance(self):
        for title in (FEMALE, MALE):
            with self.subTest(title=title):
                rules = self.local[title].split("## Worked example")[0]
                for phrase in ("For three views", "For four views", "twice the width",
                               "common floor line", "true side profile facing the left edge",
                               "same supporting leg", "fingers gently curved", "Never invent",
                               "shape and volume", "## Safety"):
                    self.assertIn(phrase, rules)

    def test_widths_follow_the_view_count(self):
        for title in (FEMALE, MALE):
            with self.subTest(title=title):
                rules, example = self.local[title].split("## Worked example")
                layout = rules.split("## Layout and light")[1].split("## The person")[0]
                three, four = layout.split("- Four views")
                self.assertIn("50%, 25%, 25%", three)
                self.assertIn("entire left half", three)
                self.assertIn("one quarter", three)
                self.assertIn("40%, 20%, 20%, 20%", four)
                self.assertIn("same full-body height", four)
                self.assertNotIn("43 to 45", rules)
                for text in (four, example):
                    self.assertIn("left two fifths", text)
                    self.assertIn("each occupy one fifth", text)
                    self.assertIn("tops of their heads level", text)
                    self.assertIn("common floor line", text)
                    self.assertNotIn("half", text)
                    self.assertNotIn("smaller", text)
                self.assertNotIn("%", example)

    def test_female_portrait_starts_under_bust(self):
        rules, example = self.local[FEMALE].split("## Worked example")
        portrait, full_length = example.split("First view,", 1)[1].split("Second view:")
        crop = "from directly beneath her breasts up to just above the top of her head"
        self.assertIn(crop, rules)
        self.assertIn(crop, portrait)
        self.assertIn("Her waist stays outside the portrait", rules)
        self.assertNotIn("waist", portrait)
        self.assertIn("defined waist", full_length)

    def test_photographic_directions_precede_posture(self):
        for title in (FEMALE, MALE):
            with self.subTest(title=title):
                rules, example = self.local[title].split("## Worked example")
                self.assertIn("repeat the full frontal alignment", rules)
                self.assertNotRegex(self.local[title], r"(?i)°|\d+\s*(?:deg|degrees?)\b")
                self.assertIn("Never give numerical angles", rules)
                self.assertNotIn("slightly ahead", example)
                portrait, rest = example.split("First view,", 1)[1].split("Second view:")
                front, rest = rest.split("Third view:")
                side, back = rest.split("Fourth view, at the right:")
                self.assertLess(front.index("shoulders and hips square"), front.index("weight"))
                for view, cues in (
                    (portrait, ("directly from the front", "face is centred", "both eyes meet the lens")),
                    (front, ("directly from the front", "shoulders and hips square to the camera",
                             "chest facing straight forward", "both arms", "knees and feet face forward",
                             "both eyes meet the lens", "comfortably apart", "both hands", "left knee soft")),
                    (side, ("directly from the side", "facing the left edge", "only one eye is visible",
                            "hides the far shoulder")),
                    (back, ("directly from behind", "back square to the camera", "face completely hidden",
                            "both heels")),
                ):
                    for cue in cues:
                        self.assertIn(cue.lower(), view.lower())
