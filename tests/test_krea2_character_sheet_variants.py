"""The female and male Krea 2 character sheets: the wording that keeps each view in its place, in both writers.

Krea draws each view from the words of that view. With the wording before 2026-12-30 the front view turned into a second
profile in 5 of 5 pictures, a garment named once was missing in the other views, and left and right came out swapped. So
the prompt opens with a map of the views, every view says which way the person faces and names the outfit again, and a
detail on one side is written by the side of the picture.
"""

import re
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
        for title in (MALE,):
            with self.subTest(title=title):
                rules = self.local[title].split("## Worked example")[0]
                for phrase in ("For three views", "For four views", "twice the width",
                               "common floor line", "true side profile facing the left edge",
                               "same supporting leg", "fingers gently curved", "Never invent",
                               "shape and volume", "## Safety"):
                    self.assertIn(phrase, rules)

    def test_widths_follow_the_view_count(self):
        for title in (MALE,):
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

    def test_photographic_directions_precede_posture(self):
        for title in (MALE,):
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


class SheetWording:
    """What both presets share; the two classes below add the person's own words."""

    @classmethod
    def setUpClass(cls):
        cls.rules, example = _comfy.load("llm_prompt_api_node").load_system_prompts()[cls.title].split("## Worked example")
        cls.output = example.split("Output —")[1].strip()

    @staticmethod
    def _views(output):
        head, rest = output.split("First view, the portrait on the left:")
        portrait, rest = rest.split("Second view:")
        front, rest = rest.split("Third view:")
        side, back = rest.split("Fourth view, on the right:")
        return head, portrait, front, side, back

    def test_one_person_only(self):
        rules, output = self.rules, self.output
        self.assertNotRegex(rules + output, self.other)

    def test_the_map_comes_first(self):
        rules, output = self.rules, self.output
        start = f"From left to right the sheet shows a large portrait of {self.obj} facing the viewer, then {self.her} full figure facing the viewer, then"
        three = f"{start} {self.her} full figure from behind. The portrait fills the entire left half of the picture and each full figure fills one quarter."
        four = (f"{start} {self.her} full figure in true side profile, then {self.her} full figure from behind. "
                "The portrait fills the left two fifths of the picture and each full figure fills one fifth.")
        scale = "The full figures stand at the same scale, the tops of their heads level and their feet on a common floor line."
        for text in ("50%, 25%, 25%", "40%, 20%, 20%, 20%", three, four, scale):
            self.assertIn(text, rules)
        head = self._views(output)[0]
        self.assertIn(four, head)
        self.assertIn(scale, head)
        self.assertNotIn("%", output)

    def test_every_view_says_which_way_the_person_faces(self):
        rules, output = self.rules, self.output
        her = self.her
        _head, portrait, front, side, back = self._views(output)
        for view, opening in (
            (portrait, "a tight head-and-chest portrait taken directly from the front, " + self.crop),
            (front, f"{her} full figure from the front, facing the viewer exactly as in the portrait. {her.capitalize()} nose, chest, "
                    "both knees and the toes of both feet point straight at the viewer. Both eyes, both cheeks and both shoulders are seen equally."),
            (side, f"{her} full figure in true side profile, the only figure turned to the side, facing the left edge of the picture. "
                   "One eye, one shoulder and one arm are seen."),
            (back, f"{her} full figure from behind, {her} back to the viewer, {her} face hidden."),
        ):
            self.assertIn(opening, rules)
            self.assertTrue(view.strip().startswith(opening), view[:120])

    def test_the_portrait_ends_under_the_chest(self):
        # The user's rule: the waist is never in the portrait.
        rules, output = self.rules, self.output
        self.assertIn("Never mention the waist", rules)
        self.assertNotRegex(self._views(output)[1], r"(?i)\b(waist|hips?|belt|skirt|trousers|knees?)\b")

    def test_the_outfit_is_named_in_every_view(self):
        rules, output = self.rules, self.output
        same = f"In every view {self.she} wears the same"
        self.assertIn(same, rules)
        self.assertIn(self.outfit, rules)
        head, portrait, *figures = self._views(output)
        self.assertIn(same, head)
        for piece in self.portrait_names:
            self.assertIn(piece, portrait)
        for figure in figures:
            self.assertRegex(figure, self.shoes)

    def test_one_side_is_written_by_the_side_of_the_picture(self):
        rules, output = self.rules, self.output
        self.assertIn("write the side of the picture", rules)
        _head, _portrait, front, _side, back = self._views(output)
        self.assertIn("at the right side of the picture", front)
        self.assertIn("at the left side of the picture", back)
        self.assertIn(self.side_piece, front)
        self.assertIn(self.side_piece, back)
        self.assertNotRegex(output, r"(?i)\b(left|right) wrist\b")

    def test_clothes_named_designed_or_missing(self):
        rules = self.rules
        for rule in ("use exactly that, every piece, colour and material, and add nothing",
                     "design the whole outfit", "form-fitting sleeveless top", "form-fitting full-length tights, barefoot"):
            self.assertIn(rule, rules)

    def test_no_word_on_the_skin(self):
        # The user's rule of 2026-12-13: the LoRA carries the skin.
        rules, output = self.rules, self.output
        self.assertIn("Never describe skin tone, skin texture, pores or lines unless the user does.", rules)
        self.assertNotRegex(output, r"(?i)\b(skin|pores?|complexion|creases?|wrinkles?)\b")

    def test_safety_and_no_angles_in_numbers(self):
        rules, output = self.rules, self.output
        self.assertIn("Keep everyone clothed and every view non-sexual.", rules)
        self.assertNotRegex(rules + output, r"(?i)°|\d+\s*(?:deg|degrees?)\b")


class FemaleSheetTest(SheetWording, unittest.TestCase):
    title, she, her, obj = FEMALE, "she", "her", "her"
    other = r"(?i)\b(man|male|he|his|him|pectoral|Marco)\b"
    crop = "framed from directly beneath her breasts up to just above the top of her head"
    outfit = "Every full figure names the top, the lower garment and the footwear."
    portrait_names, shoes, side_piece = ("satin bodice", "V-neckline"), r"\b(pumps?|heels?)\b", "gold bracelet"

    def test_closed_cloth_unless_asked(self):
        self.assertIn("Call the top closed and opaque unless the user asks for sheer or open cloth.", self.rules)
        self.assertIn("opaque", self.output)

    def test_her_bust_keeps_its_shape(self):
        # The user's rule: her body's own contours come first, the side view above all.
        self.assertIn("the garment keeps the natural projection of her bust", self.rules)
        self.assertIn("keeps the natural projection of her bust", self._views(self.output)[3])


if __name__ == "__main__":
    unittest.main()
