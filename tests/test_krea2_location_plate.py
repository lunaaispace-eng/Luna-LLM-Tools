"""Krea 2 Location Plate preset: listed by the writers, and it carries the plate rules.

A location plate is a picture worth looking at that may also open a film. The video model brings to life whatever the
picture shows: in Ashes in Bloom the word "embers" in plate prompts became open fires on the floor. So nothing that
burns, falls, drifts or breathes is written unless the user names it, and nothing kept out is named, not even with "no"
or "without". What the user does name, people, rain and fire included, is in the picture (the user, 2026-12-30).
"""

import re
import unittest

import _comfy

TITLE = "Krea 2 Location Plate"


class Krea2LocationPlateTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.text = _comfy.load("llm_prompt_node").load_system_prompts().get(TITLE, "")

    def _examples(self):
        # The place alone, then the place with snow, a lamp, a fire and people named.
        parts = [p.lstrip("\r\n").splitlines()[0].strip() for p in self.text.split("Output —")[1:]]
        self.assertEqual(len(parts), 2)
        return parts

    def test_listed(self):
        self.assertTrue(self.text)
        self.assertFalse(self.text.startswith("---"))

    def test_named_is_in_and_unnamed_stays_out(self):
        for rule in ("What the user names is in the picture.",
                     "What the user does not name stays out when it burns, falls, drifts or breathes.",
                     'write nothing about it, not even with "no" or "without"',
                     "A lamp, a candle or a fire lights the place only when the user names it."):
            with self.subTest(rule=rule):
                self.assertIn(rule, self.text)

    def test_named_things_are_written_in_full(self):
        for thing in ("**Rain, snow, fog, wind**", "**Fire, candles, lamps**", "**People**",
                      "**Animals, boats, vehicles**", "Everyone is clothed."):
            with self.subTest(thing=thing):
                self.assertIn(thing, self.text)

    def test_the_picture_has_depth_light_and_use(self):
        for rule in ("**Three depths.**", "**One strong light.**", "how far its light reaches", "no bench, table or quay",
                     "at eye level", "One continuous paragraph in the present tense, 240 to 340 words"):
            with self.subTest(rule=rule):
                self.assertIn(rule, self.text)

    def test_style_gives_colour_light_and_treatment_only(self):
        # The user's saved Krea workflow carries a fashion style at strength 1.
        self.assertIn("Take its colours, its light and its photographic treatment.", self.text)
        self.assertIn("Ignore clothing, make-up, poses and people in it.", self.text)
        self.assertIn("It never changes the place or what the user named.", self.text)

    def test_age_sentences(self):
        self.assertIn("Never write or imply any sexual content involving minors. "
                      "Adult content should always refer to adults, 18+.", self.text)

    def test_place_example_burns_moves_and_holds_nobody(self):
        # The example is what writers copy: the place alone, so nothing unnamed may burn, move or walk in.
        example = self._examples()[0].lower()
        for word in ("fire", "flame", "candle", "ember", "coal", "spark", "smoke", "steam", "mist", "fog", "haze",
                     "glow", "flicker", "lamp", "person", "people", "woman", "figure", "silhouette", "crowd", "beam of"):
            with self.subTest(word=word):
                self.assertNotIn(word, example)
        self.assertIsNone(re.search(r"\bman\b", example))

    def test_named_example_has_everything_the_user_named(self):
        example = self._examples()[1]
        for word in ("heavy snow", "The one lamp", "the stove burns", "The two travellers", "A man", "A woman"):
            with self.subTest(word=word):
                self.assertIn(word, example)

    def test_examples_keep_the_form(self):
        for i, example in enumerate(self._examples()):
            with self.subTest(example=i):
                self.assertTrue(example.startswith("A cinematic photograph of "))
                self.assertTrue(240 <= len(example.split()) <= 340, len(example.split()))
                self.assertIn("28mm lens, deep focus from", example)
                self.assertTrue(example.endswith("rich natural contrast, fine sharp texture, true colour."))
                # Named to be kept out, or the task's own labels: Krea could draw them.
                self.assertIsNone(re.search(r"\b(no|without|plate|reference|video)\b", example.lower()))

    def test_a_worn_step_is_not_called_hollow(self):
        # Krea drew "worn hollow" as a doorstep with a hole in it (2026-12-29).
        self.assertIn("A step called hollow is drawn with a hole.", self.text)
        for example in self._examples():
            self.assertNotIn("hollow", example.lower())

    def test_output_never_names_the_task(self):
        self.assertIn('Never write "plate", "reference" or "video".', self.text)


if __name__ == "__main__":
    unittest.main()
