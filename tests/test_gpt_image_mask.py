"""Luna-GPTImage with a MASK: only the white area of the first image changes.

gpt-image-2.x edits the opaque part of an API mask and returns the rest black (Luna-Studio, live 2026-10-06 and
2026-11-07), so the node sends the masked area as a padded crop, without a mask, and blends the result back into the
original. The API is stubbed: it returns one flat colour at the size it was asked for.
"""
import base64
import contextlib
import io
import re
import unittest
from unittest import mock

import _comfy

BLUE = (0, 0, 255)


class GPTImageMaskTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.openai = _comfy.load("openai_image_node")

    def setUp(self):
        import torch
        torch.manual_seed(0)
        self.picture = torch.rand(1, 600, 800, 3) * 0.5 + 0.25     # 800 wide, 600 high, nowhere blue
        self.mask = torch.zeros(1, 600, 800)
        self.mask[:, 200:300, 400:600] = 1.0                       # box x 400-600, y 200-300

    def run_node(self, colour=BLUE, **kw):
        from PIL import Image
        sent = {}

        def fake_call(path, key, timeout, json_body=None, multipart=None):
            sent["path"] = path
            fields, files = {}, []
            for chunk in multipart[0].split(b"------LunaGPTImage")[1:]:
                head, _, data = chunk.partition(b"\r\n\r\n")
                name = re.search(rb'name="([^"]+)"', head)
                if not name:
                    continue
                name, data = name.group(1).decode(), data[:-2]
                if b"filename=" in head:
                    files.append((name, Image.open(io.BytesIO(data)).size))
                else:
                    fields[name] = data.decode()
            sent["fields"], sent["files"] = fields, files
            size = (1024, 1024) if fields["size"] == "auto" else tuple(int(v) for v in fields["size"].split("x"))
            buf = io.BytesIO()
            Image.new("RGBA" if len(colour) == 4 else "RGB", size, colour).save(buf, format="PNG")
            one = {"b64_json": base64.b64encode(buf.getvalue()).decode()}
            return {"data": [one] * int(fields["n"]), "usage": {}}
        args = dict(prompt="a red hat", model="gpt-image-2.6-flare", aspect_ratio="1:1", resolution="1K",
                    batch_count=1, seed=0, reference_images={"reference_image_1": self.picture}, mask=self.mask)
        args.update(kw)
        with mock.patch.object(self.openai, "_resolve_api_key", lambda *a: "k"), \
                mock.patch.object(self.openai, "_call", fake_call), contextlib.redirect_stdout(io.StringIO()):
            out = self.openai.OpenAIImageNode.execute(**args)
        image, alpha, info = out.result
        return image, alpha, info, sent

    def assert_blue(self, pixel):
        self.assertLess(max(abs(float(p) - c / 255) for p, c in zip(pixel, BLUE)), 0.02)

    def test_only_the_white_area_changes(self):
        import torch
        for model in ("gpt-image-2.6-flare", "gpt-image-2.6-sunburst", "gpt-image-2.5-flare", "gpt-image-2"):
            with self.subTest(model=model):
                image, alpha, _, _ = self.run_node(model=model)
                self.assertEqual(tuple(image.shape), (1, 600, 800, 3))
                keep = self.mask[0] == 0
                self.assertTrue(torch.equal(image[0][keep], self.picture[0][keep]))   # exact, not merely close
                self.assert_blue(image[0, 250, 500])
                self.assertEqual(tuple(alpha.shape), (1, 600, 800))
                self.assertEqual(float(alpha.min()), 1.0)

    def test_the_padded_area_is_sent_and_no_mask(self):
        import torch
        refs = {"reference_image_1": self.picture, "reference_image_2": torch.rand(1, 70, 90, 3)}
        _, _, info, sent = self.run_node(reference_images=refs)
        self.assertEqual(sent["path"], "/images/edits")
        # 200x100 plus a quarter of each side all round; the second reference goes whole
        self.assertEqual(sent["files"], [("image[]", (300, 150)), ("image[]", (90, 70))])
        w, h = (int(v) for v in sent["fields"]["size"].split("x"))
        self.assertAlmostEqual(w / h, 2.0, delta=0.06)              # the area's shape, not the 1:1 widget
        self.assertEqual(sent["fields"]["prompt"], "Edit only the marked region of the first image: a red hat")
        self.assertIn("aspect_ratio / resolution are not used", info)

    def test_invert_mask_keeps_the_white_area(self):
        import torch
        image, _, _, _ = self.run_node(invert_mask=True)
        keep = self.mask[0] == 1
        self.assertTrue(torch.equal(image[0][keep], self.picture[0][keep]))
        self.assert_blue(image[0, 30, 30])

    def test_an_empty_mask_edits_the_whole_picture(self):
        import torch
        image, _, info, sent = self.run_node(mask=torch.zeros(1, 64, 64))   # what Load Image gives with nothing painted
        self.assertEqual(sent["files"], [("image[]", (800, 600))])
        self.assertEqual((sent["fields"]["size"], sent["fields"]["prompt"]), ("1024x1024", "a red hat"))
        self.assertEqual(tuple(image.shape), (1, 1024, 1024, 3))
        self.assertIn("the mask is empty", info)

    def test_a_mask_of_another_size_is_fitted(self):
        import torch
        import torch.nn.functional as F
        small = F.interpolate(self.mask[None], size=(150, 200), mode="nearest")[0]
        image, _, _, sent = self.run_node(mask=small)
        self.assertEqual(sent["files"], [("image[]", (300, 150))])
        self.assertTrue(torch.equal(image[0, :150], self.picture[0, :150]))
        self.assert_blue(image[0, 250, 500])

    def test_the_background_is_sent_opaque(self):
        for asked, noted in (("auto", False), ("transparent", True)):
            with self.subTest(background=asked):
                _, _, info, sent = self.run_node(background=asked)
                self.assertEqual(sent["fields"]["background"], "opaque")
                self.assertEqual("transparent background is not applied" in info, noted)

    def test_transparent_pixels_keep_the_original(self):
        import torch
        image, _, _, _ = self.run_node(colour=(0, 0, 0, 0))
        self.assertTrue(torch.allclose(image, self.picture, atol=1e-6))

    def test_every_image_of_a_batch_is_blended(self):
        import torch
        image, _, _, _ = self.run_node(batch_count=3)
        self.assertEqual(tuple(image.shape), (3, 600, 800, 3))
        for frame in image:
            self.assertTrue(torch.equal(frame[:200], self.picture[0, :200]))
            self.assert_blue(frame[250, 500])

    def test_a_long_thin_mask_is_sent_within_three_to_one(self):
        import torch
        for box, sent_size in (((0, 300, 800, 340), (800, 267)), ((0, 0, 800, 40), (800, 267)),
                               ((740, 0, 800, 600), (200, 600))):
            with self.subTest(box=box):
                x0, y0, x1, y1 = box
                mask = torch.zeros(1, 600, 800)
                mask[:, y0:y1, x0:x1] = 1.0
                image, _, _, sent = self.run_node(mask=mask)
                self.assertEqual(sent["files"], [("image[]", sent_size)])   # not stretched to the API's widest shape
                self.assertTrue(torch.equal(image[0][mask[0] == 0], self.picture[0][mask[0] == 0]))
                self.assert_blue(image[0, (y0 + y1) // 2, (x0 + x1) // 2])

    def test_wired_size_resizes_the_finished_picture(self):
        image, _, _, sent = self.run_node(width=400, height=300)
        self.assertEqual(sent["files"], [("image[]", (300, 150))])
        self.assertEqual(tuple(image.shape), (1, 300, 400, 3))
        self.assert_blue(image[0, 125, 250])


if __name__ == "__main__":
    unittest.main()
