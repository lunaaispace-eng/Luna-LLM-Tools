"""Mask maths for region edits (from Luna-Studio's `luna_imaging/masks.py`). Pillow only: no numpy, torch or ComfyUI.

Masks are PIL mode "L"; 255 = region to change.
"""
from __future__ import annotations

from PIL import Image, ImageChops, ImageFilter, ImageMath


def fit_mask(mask, size):
    """Any-mode mask -> L at `size`, NEAREST resized, hard 0/255 (threshold > 127)."""
    m = mask.convert("L")
    if m.size != tuple(size):
        m = m.resize(tuple(size), Image.NEAREST)
    return m.point(lambda v: 255 if v > 127 else 0)


def mask_bbox(mask):
    """(x0, y0, x1, y1) with exclusive end of the non-zero area, or None when empty."""
    return mask.convert("L").getbbox()


def expand_box(box, padding, size):
    """Grow each side by padding x the box side, clamped to the image."""
    x0, y0, x1, y1 = box
    w, h = x1 - x0, y1 - y0
    px, py = round(w * padding), round(h * padding)
    return (max(0, x0 - px), max(0, y0 - py), min(size[0], x1 + px), min(size[1], y1 + py))


def feather_weight(hard, feather_px):
    """Blend weight of a hard 0/255 mask: inward-only feather (0 wherever the mask is 0, so the original stays exactly
    as it was), normalised locally so every region's core reaches full strength.

    weight = hard * min(1, blur / D), D = max of the blur (inside the mask only) within `feather_px` (about 2 sigma: far
    enough to see a wide region's interior, so wide regions are normalised by ~255 = unchanged, and
    near enough that a distant island is normalised by its own peak, not by another region's).
    """
    if not feather_px or feather_px <= 0:
        return hard
    blurred = hard.filter(ImageFilter.GaussianBlur(feather_px / 2))
    inside = ImageChops.multiply(blurred, hard)  # blur tails outside a region must not count as its peak
    f = max(1, int(feather_px) // 8)
    if f > 1:  # max-pool (never average) so the neighbourhood max is not underestimated
        pooled = inside.filter(ImageFilter.MaxFilter(f | 1))
        small = pooled.resize((max(1, hard.width // f), max(1, hard.height // f)), Image.NEAREST)
    else:
        small = inside
    r = max(1, -(-int(feather_px) // f))
    denom = small.filter(ImageFilter.MaxFilter(2 * r + 1))
    if f > 1:
        denom = denom.resize(hard.size, Image.NEAREST)
    denom = ImageChops.lighter(denom, blurred).point(lambda v: max(v, 1))
    ratio = ImageMath.lambda_eval(lambda a: a["x"] * 255 / a["y"],
                                  x=blurred.convert("F"), y=denom.convert("F")).convert("L")
    return ImageChops.multiply(ratio, hard)
