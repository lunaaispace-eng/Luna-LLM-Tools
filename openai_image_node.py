"""Luna-GPTImage — OpenAI image generation and editing on your own key.

Calls OpenAI's Images API directly with OPENAI_API_KEY (env / .env, same
resolver as the other nodes — never a widget, never in the workflow). No Codex
CLI, no ComfyUI credits, no proxy. The Codex route is Luna-GPTImageCodex.

  no reference image -> POST /v1/images/generations   (JSON)
  reference image(s) -> POST /v1/images/edits         (multipart, image[]; a MASK: see Mask edits)

Everything below was LIVE-VERIFIED on 2026-10-04 (~100 low-quality calls):
  - gpt-image-2.5-flare / -sunburst (launched 2026-09-08) and gpt-image-2 take
    ANY WxH: both edges divisible by 16, longest edge <= 3840. Docs add: aspect
    1:3..3:1, 655,360..8,294,400 total pixels, >2560x1440 "experimental".
  - The 1.x family and chatgpt-image-latest take ONLY 1024x1024, 1024x1536,
    1536x1024 or auto.
  - quality xhigh / max exist on 2.5 only — and the 400 for a bad value on 2.5
    lists only low/medium/high/auto, so don't trust that message.
  - background=transparent: every model EXCEPT gpt-image-2.
  - input_fidelity: gpt-image-1, gpt-image-1.5, chatgpt-image-latest only.
  - moderation: auto | low.
  - Edits accepted 101 input images on the 2.x models (and 17 on 1.x, the most
    tried) and billed them all; the documented cap was ~16.
  - flare vs sunburst: identical parameters and errors. OpenAI positions flare
    as the fast default and sunburst for precision edits / fine detail.
  - Response: data[].b64_json (never a URL), plus usage with image token counts.
  - No seed parameter exists; the seed widget is only a re-run trigger.

Second, deeper pass (2026-10-04, ~$1.3, scratch FINDINGS openai_img2):
  - BILLING IS BY TOKENS, not per image: usage reports input text/image tokens
    and output image (and on 1.x, text) tokens. Output image tokens are
    deterministic per size x quality and identical for flare and sunburst --
    the 1024x1024 figures are luna_imaging.cost.OPENAI_OUT_TOKENS_1024 (one
    source; the quality tooltip is built from it). gpt-image-2 `high` at 1024
    used as many tokens as 2.5 `max`, so 2.5 high is ~4x cheaper than it.
    Reference images bill as input image tokens.
  - NO reasoning / thinking / mode parameter exists on the Images API: every
    spelling tried (reasoning_effort, reasoning, thinking, mode, ...) is a 400
    "Unknown parameter". xhigh / max are just more output tokens and latency
    (flare max ~49 s, sunburst max ~87 s at 1024).
  - Reasoning lives only on the Responses API, on the MAINLINE model that calls
    the image_generation tool (it rewrites the prompt; the rewrite comes back as
    revised_prompt). Side-by-side on a 7-step text-heavy infographic: no
    measurable gain in text accuracy -- direct medium spelled every label right
    too. Higher effort changed the rewritten constraints and sometimes added
    unrequested scenery, for +600-900 mainline tokens and +10 s. Single samples.
    So `prompt_rewriter` below is opt-in and OFF by default.

Model update, 2026-12-04 (OpenAI docs: guides/image-generation, models/gpt-image-2.6-*, deprecations, changelog;
a live /v1/models on the user's key agrees):
  - gpt-image-2.6-flare / -sunburst (2026-11-04) are the newest; flare is the default. Same size rules and token
    rates as 2.5; quality up to xhigh / max (guide; the API reference still names 2.5 only). Images API only: the
    model pages say the Responses endpoint does not take 2.6, so the rewriter skips it. 2.6 has its own output-token
    table (OPENAI_OUT_TOKENS_1024_26, OpenAI's guide, read 2026-12-23): dearer than 2.5 at low and medium, the same
    from high up.
  - Shut down: gpt-image-1 (2026-10-23); gpt-image-1.5, gpt-image-1-mini, chatgpt-image-latest (2026-12-01).
    They stay in the list so saved workflows validate and run on their replacement (_RETIRED), with a note.
    gpt-image-2 shuts down 2027-02-10 (replacement 2.6).
  - n is 1-10. input_fidelity was a 1.x / chatgpt-image-latest field; no current model takes it.
  - Mask edits (2026-12-23): no API mask is sent. gpt-image-2.x edits the OPAQUE part of a mask, the reverse of 1.x, and
    returns the rest black (Luna-Studio, live 2026-10-06 and 2.6 on 2026-11-07); flipped, it left a visible box. As in
    the studio, the masked area plus a margin goes out as image 1 and the result is blended into the original.
  - Not added: 2.6 `complexity` (Luna-Studio's SPEC decided against it, 2026-11-07), gif / svg output, markup edits.
"""

from __future__ import annotations

import base64
import io as _io
import json
import time
import urllib.error
import urllib.request
import uuid

import numpy as np
import torch
from PIL import Image

from comfy_api.latest import io

from .api_refs import at_replace, place_refs, refs_tip
from .llm_prompt_api_node import _resolve_api_key, _comfyui_root
from .luna_imaging.cost import OPENAI_OUT_TOKENS_1024, OPENAI_OUT_TOKENS_1024_26, OPENAI_RATES, openai_cost_line
from .luna_imaging.masks import expand_box, feather_weight, fit_mask, mask_bbox
from .luna_imaging.sizes import RESOLUTIONS, openai_size

_BASE = "https://api.openai.com/v1"

MODELS = [
    "gpt-image-2.6-flare",
    "gpt-image-2.6-sunburst",
    "gpt-image-2.5-flare",
    "gpt-image-2.5-sunburst",
    "gpt-image-2",
    # Shut down by OpenAI; kept so saved workflows validate. Run on _RETIRED's replacement.
    "gpt-image-1.5",
    "gpt-image-1",
    "gpt-image-1-mini",
    "chatgpt-image-latest",
]

# OpenAI deprecations page, read 2026-12-04: shut-down model -> the replacement it names.
_RETIRED = {
    "gpt-image-1": ("2026-10-23", "gpt-image-2.5-flare"),
    "gpt-image-1.5": ("2026-12-01", "gpt-image-2.6-flare"),
    "gpt-image-1-mini": ("2026-12-01", "gpt-image-2.6-flare"),
    "chatgpt-image-latest": ("2026-12-01", "gpt-image-2.6-flare"),
}

ASPECT_RATIOS = ["auto", "1:1", "2:3", "3:2", "3:4", "4:3", "4:5", "5:4",
                 "9:16", "16:9", "21:9", "1:3", "3:1"]
QUALITIES = ["auto", "low", "medium", "high", "xhigh", "max"]
BACKGROUNDS = ["auto", "opaque", "transparent"]
FORMATS = ["png", "webp", "jpeg"]
MODERATION = ["auto", "low"]
FIDELITY = ["auto", "low", "high"]

# Mainline models offered for the Responses-API prompt rewriter: the image tool guide lists all of them (read
# 2026-12-23); gpt-6.3-astra is the newest, and the one its examples use. Older ids stay for saved workflows.
REWRITERS = ["off", "gpt-6-sol", "gpt-5.6-sol", "gpt-6-luna", "gpt-5.6-luna",
             "gpt-6.3-astra", "gpt-6.2-astra", "gpt-6.2-sol", "gpt-6.1-sol", "gpt-6.1-terra"]
# "max" is on the Sol and Astra models (gpt-6-sol page); appended so saved values keep their meaning.
REWRITER_EFFORTS = ["low", "medium", "high", "xhigh", "max"]


REF_SLOTS = 16  # UI cap; the 2.x API took 101 live — a batch per slot goes past it

# Mask edits, with Luna-Studio's values: the margin around the masked area (share of its sides), the inward blend, and
# the words before the prompt.
_REGION_PADDING, _REGION_FEATHER = 0.25, 16
_REGION_PREFIX = "Edit only the marked region of the first image: "


def _quality_cost_tip() -> str:
    """The quality tooltip's cost lines, built from the core's output-token tables (one source)."""
    lines = []
    for name, table in (("2.6", OPENAI_OUT_TOKENS_1024_26), ("2.5", OPENAI_OUT_TOKENS_1024)):
        rate = OPENAI_RATES[f"gpt-image-{name}"][2]
        lines.append(f"{name} at 1024x1024: " + ", ".join(
            f"{q} {t}{' tok' if i == 0 else ''} ~${t * rate / 1e6:.3f}" for i, (q, t) in enumerate(table.items())))
    return "Billed by output tokens. " + ". ".join(lines)


_QUALITY_COST_TIP = _quality_cost_tip()


def _has_xhigh(model: str) -> bool:
    """quality xhigh / max: gpt-image-2.5 (live) and 2.6 (OpenAI's guide)."""
    return model.startswith(("gpt-image-2.5", "gpt-image-2.6"))


# ---------------------------------------------------------------------------
# Tensors
# ---------------------------------------------------------------------------

def _iter_images(image):
    if image is None:
        return
    if image.ndim == 4:
        for i in range(image.shape[0]):
            yield image[i]
    else:
        yield image


def _collect_refs(src) -> list:
    if src is None:
        return []
    if isinstance(src, dict):
        def _slot(name):
            tail = str(name).rsplit("_", 1)[-1]
            return int(tail) if tail.isdigit() else 0
        out = []
        for _, v in sorted(src.items(), key=lambda kv: _slot(kv[0])):
            out.extend(_iter_images(v))
        return out
    return list(_iter_images(src))


def _png_bytes(frame: torch.Tensor) -> bytes:
    arr = (frame.clamp(0, 1) * 255.0).to(torch.uint8).cpu().numpy()
    buf = _io.BytesIO()
    Image.fromarray(arr, mode="RGB").save(buf, format="PNG")
    return buf.getvalue()


def _widened(lo: int, hi: int, least: int, limit: int) -> tuple[int, int]:
    """lo..hi grown around its middle to at least `least`, inside 0..limit."""
    least = min(least, limit)
    if hi - lo >= least:
        return lo, hi
    lo = max(0, min(limit - least, (lo + hi - least) // 2))
    return lo, lo + least


def _mask_region(mask: torch.Tensor, frame: torch.Tensor, invert: bool):
    """ComfyUI MASK (1 = repaint) -> (L mask at the frame's size, padded box around it); None when nothing is marked."""
    m = mask[0] if mask.ndim == 3 else mask
    m = m.clamp(0, 1).cpu().numpy()
    if invert:
        m = 1.0 - m
    region = fit_mask(Image.fromarray((m * 255.0).astype(np.uint8), mode="L"), (frame.shape[1], frame.shape[0]))
    bbox = mask_bbox(region)
    if not bbox:
        return None
    x0, y0, x1, y1 = expand_box(bbox, _REGION_PADDING, region.size)
    # The API draws nothing wider than 3:1 or taller than 1:3: a thin area takes more of the picture around it.
    y0, y1 = _widened(y0, y1, -(-(x1 - x0) // 3), region.height)
    x0, x1 = _widened(x0, x1, -(-(y1 - y0) // 3), region.width)
    return region, (x0, y0, x1, y1)


def _blend_region(frame: torch.Tensor, patch: torch.Tensor, alpha: torch.Tensor, region, box) -> torch.Tensor:
    """The returned area blended into the original frame [H,W,3] -> [1,H,W,3]. Outside the mask, and where the API
    returned transparent pixels, the original stays."""
    import torch.nn.functional as F
    x0, y0, x1, y1 = box

    def fit(t):
        return F.interpolate(t, size=(y1 - y0, x1 - x0), mode="bicubic", align_corners=False, antialias=True).clamp(0, 1)
    weight = torch.from_numpy(np.asarray(feather_weight(region.crop(box), _REGION_FEATHER), dtype=np.float32) / 255.0)
    weight = (weight * fit(alpha[:, None])[0, 0])[..., None]
    out = frame[..., :3].cpu().float().clone()
    out[y0:y1, x0:x1] += (fit(patch.permute(0, 3, 1, 2))[0].permute(1, 2, 0) - out[y0:y1, x0:x1]) * weight
    return out[None]


def _decode(b64: str) -> tuple[torch.Tensor, torch.Tensor]:
    """-> (IMAGE [1,H,W,3], MASK [1,H,W]); mask = alpha (1 = opaque)."""
    img = Image.open(_io.BytesIO(base64.b64decode(b64)))
    rgba = img.convert("RGBA")
    arr = np.asarray(rgba, dtype=np.float32) / 255.0
    return torch.from_numpy(arr[..., :3])[None], torch.from_numpy(arr[..., 3])[None]


def _resize_exact(t: torch.Tensor, w: int, h: int, mask: bool = False) -> torch.Tensor:
    import torch.nn.functional as F
    if mask:
        return F.interpolate(t[:, None], size=(h, w), mode="bilinear",
                             align_corners=False)[:, 0].clamp(0, 1)
    x = F.interpolate(t.permute(0, 3, 1, 2), size=(h, w), mode="bicubic", align_corners=False)
    return x.permute(0, 2, 3, 1).clamp(0, 1).contiguous()


def _stack(frames: list[torch.Tensor], mask: bool = False) -> torch.Tensor:
    if len(frames) == 1:
        return frames[0]
    h, w = frames[0].shape[1], frames[0].shape[2]
    return torch.cat([f if (f.shape[1], f.shape[2]) == (h, w) else _resize_exact(f, w, h, mask)
                      for f in frames], dim=0)


# ---------------------------------------------------------------------------
# HTTP
# ---------------------------------------------------------------------------

def _multipart(fields: dict, files: list[tuple[str, str, bytes]]) -> tuple[bytes, str]:
    boundary = "----LunaGPTImage" + uuid.uuid4().hex
    out = _io.BytesIO()
    for k, v in fields.items():
        out.write(f"--{boundary}\r\nContent-Disposition: form-data; name=\"{k}\"\r\n\r\n"
                  f"{v}\r\n".encode("utf-8"))
    for field, fname, data in files:
        out.write(f"--{boundary}\r\nContent-Disposition: form-data; name=\"{field}\"; "
                  f"filename=\"{fname}\"\r\nContent-Type: image/png\r\n\r\n".encode("utf-8"))
        out.write(data)
        out.write(b"\r\n")
    out.write(f"--{boundary}--\r\n".encode("utf-8"))
    return out.getvalue(), f"multipart/form-data; boundary={boundary}"


def _call(path: str, key: str, timeout: float, json_body: dict | None = None,
          multipart: tuple[bytes, str] | None = None) -> dict:
    if json_body is not None:
        data, ctype = json.dumps(json_body).encode("utf-8"), "application/json"
    else:
        data, ctype = multipart
    req = urllib.request.Request(f"{_BASE}{path}", data=data, method="POST")
    req.add_header("Authorization", f"Bearer {key}")
    req.add_header("Content-Type", ctype)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", "replace")
        try:
            msg = json.loads(body).get("error", {}).get("message") or body
        except Exception:
            msg = body
        err = RuntimeError(f"OpenAI HTTP {e.code}: {msg[:600]}")
        err.status = e.code
        raise err from None


# ---------------------------------------------------------------------------
# The node
# ---------------------------------------------------------------------------

class OpenAIImageNode(io.ComfyNode):
    """Text-to-image and image editing (multi-image + mask) on OpenAI gpt-image."""

    @classmethod
    def define_schema(cls) -> io.Schema:
        return io.Schema(
            node_id="Luna-GPTImage",
            display_name="Luna-GPTImage",
            category="Luna-LLM-Tools",
            description=(
                "OpenAI gpt-image generation and editing with your own "
                "OPENAI_API_KEY — no Codex, no ComfyUI credits. Connect reference "
                "images to edit; add a MASK to repaint only part of the first one."
            ),
            inputs=[
                # ===== CORE (same order as Luna-GeminiImage) =====
                io.String.Input(
                    "prompt", multiline=True, default="",
                    tooltip="What to generate, or how to edit the reference images. Point at a reference "
                            "with @image1, @image2 ...: N is its place among the images sent (slot order, a "
                            "batch expanded in place); it is sent as 'Image N'. One with no such image is sent "
                            "as words, with a warning in the console. With `refs` wired and its loader's @ names, "
                            "@imageN is the loader's card N instead."),
                io.Combo.Input(
                    "model", options=MODELS, default=MODELS[0],
                    tooltip="2.6-flare = fast default; 2.6-sunburst = detailed work "
                            "(2026-11). 2.5 the same pair, one generation older. All "
                            "take any size. gpt-image-2 shuts down 2027-02-10. The 1.x "
                            "models and chatgpt-image-latest are shut down by OpenAI: "
                            "a saved workflow runs them on 2.6-flare (2.5-flare for "
                            "gpt-image-1), with a note."),
                io.Combo.Input(
                    "aspect_ratio", options=ASPECT_RATIOS, default="auto",
                    tooltip="'auto' with resolution 'auto' lets the model choose."),
                io.Combo.Input(
                    "resolution", options=list(RESOLUTIONS), default="1K",
                    tooltip="Pixel budget for the 2.x models: 1K ~1 MP, 2K ~4 MP, "
                            "4K = 3840x2160 (the API ceiling; above 2560x1440 is "
                            "'experimental'). Sizes snap to multiples of 16."),
                io.Int.Input(
                    "batch_count", default=1, min=1, max=10,
                    tooltip="Images per call (the API's `n`). Each is billed."),
                io.Int.Input(
                    "seed", default=0, min=0, max=0x7FFFFFFF, control_after_generate=True,
                    tooltip="Re-run trigger only — the Images API has no seed."),

                # ===== EDIT INPUTS =====
                io.Autogrow.Input(
                    "reference_images", optional=True,
                    template=io.Autogrow.TemplatePrefix(
                        input=io.Image.Input("ref"),
                        prefix="reference_image_", min=0, max=REF_SLOTS,
                    ),
                    tooltip="Optional. Any image connected switches to the edit "
                            "endpoint. Sockets grow as you connect them; a batch in "
                            "one slot is expanded. The first image is the one the "
                            "mask applies to; the rest are references. OpenAI documents "
                            "16; live, 2.x accepted 101."),
                io.Mask.Input(
                    "mask", optional=True,
                    tooltip="Optional. ComfyUI MASK (white = area to repaint) for the "
                            "FIRST reference image — from the mask editor, SAM, or any "
                            "segmentation node. That area plus a margin is sent and blended "
                            "back; the rest of the picture stays as it was, at its own size "
                            "(aspect_ratio and resolution are not used). An empty mask "
                            "edits the whole picture."),
                io.Boolean.Input(
                    "invert_mask", default=False, optional=True,
                    tooltip="Repaint everything EXCEPT the white area."),

                # ===== GENERATION SETTINGS =====
                io.Combo.Input(
                    "quality", options=QUALITIES, default="auto",
                    tooltip=_QUALITY_COST_TIP +
                            " (~49 s flare / ~87 s sunburst). "
                            "xhigh / max are 2.5 / 2.6 only and are NOT a reasoning mode - "
                            "the Images API has none. Lowered to high elsewhere."),
                io.Combo.Input(
                    "background", options=BACKGROUNDS, default="auto",
                    tooltip="transparent works on 2.5 and 2.6, not gpt-image-2, and "
                            "needs png or webp. The alpha comes out on the `alpha` output."),
                io.Combo.Input("output_format", options=FORMATS, default="png"),
                io.Int.Input("output_compression", default=100, min=0, max=100,
                             tooltip="jpeg / webp only."),
                io.Combo.Input("moderation", options=MODERATION, default="low",
                               tooltip="'low' is the least restrictive value the API takes."),
                io.Combo.Input(
                    "input_fidelity", options=FIDELITY, default="auto",
                    tooltip="Legacy: only the shut-down 1.x models took it, so it is "
                            "never sent now. Kept so saved workflows keep their widgets."),

                io.Combo.Input(
                    "prompt_rewriter", options=REWRITERS, default="off",
                    tooltip="Opt-in. Routes the call through the Responses API: this "
                            "mainline model reasons, rewrites the prompt and calls the "
                            "image model as a tool. The rewrite lands in info. Tested "
                            "2026-10-04: no gain in text accuracy over a direct call, "
                            "sometimes adds unrequested detail, costs extra mainline "
                            "tokens + ~10 s. Mask edits and the 2.6 models (Images API "
                            "only) always go direct."),
                io.Combo.Input(
                    "rewriter_effort", options=REWRITER_EFFORTS,
                    default="low", tooltip="reasoning.effort for the rewriter model. "
                                           "max: Sol and Astra models."),

                # ===== PLUMBING =====
                io.Int.Input("width", default=0, min=0, max=32768, optional=True,
                             force_input=True,
                             tooltip="Optional, from a size node. With height, overrides "
                                     "aspect_ratio/resolution and the output is resized to "
                                     "exactly this size."),
                io.Int.Input("height", default=0, min=0, max=32768, optional=True,
                             force_input=True, tooltip="See width."),
                io.Int.Input("timeout", default=600, min=30, max=1800, step=10,
                             tooltip="max quality took ~87 s on sunburst at 1024; "
                                     "larger sizes take longer."),
                io.Int.Input("max_retries", default=2, min=0, max=5,
                             tooltip="Retries on 5xx / network errors. A 400 is not retried."),
                # Added last: a socket-only input, so saved widget positions are unchanged.
                io.Custom("LUNA_H3_REFS").Input(
                    "refs", optional=True,
                    tooltip=refs_tip("the images sent", None) + " With a mask, the first wired "
                            "reference stays first (the mask applies to it) and the refs pictures follow it."),
            ],
            outputs=[
                io.Image.Output("image", tooltip="The render(s)."),
                io.Mask.Output("alpha", tooltip="Alpha channel (1 = opaque). Useful with "
                                                "background=transparent."),
                io.String.Output("info", tooltip="Model, size and settings sent, usage, timing."),
            ],
        )

    @classmethod
    def execute(cls, prompt, model, aspect_ratio, resolution, batch_count, seed,
                reference_images=None, mask=None, invert_mask=False,
                quality="auto", background="auto", output_format="png",
                output_compression=100, moderation="low", input_fidelity="auto",
                prompt_rewriter="off", rewriter_effort="low",
                width=0, height=0, timeout=600, max_retries=2, refs=None) -> io.NodeOutput:
        key = _resolve_api_key("OpenAI", "")
        if not key:
            raise RuntimeError(
                "No OpenAI API key found. Set OPENAI_API_KEY or add it to "
                f"{_comfyui_root() / '.env'} — it is never stored in the workflow.")
        prompt = (prompt or "").strip()
        if not prompt:
            raise ValueError("Prompt is required.")

        notes: list[str] = []
        if model in _RETIRED:
            day, model_new = _RETIRED[model]
            notes.append(f"{model} was shut down by OpenAI on {day} - ran {model_new}")
            model = model_new
        wired = _collect_refs(reference_images)
        # The refs pictures go first, then the wired references (no cap: the 2.x API took 101). With a mask, the
        # first wired reference stays first, because the mask is drawn for it and the API applies it to image 1.
        base = wired[:1] if (mask is not None and wired) else []
        listed, naming = place_refs("Luna-GPTImage", refs, wired[len(base):], None, before=len(base))
        refs = base + listed
        # The user's @ names: with the loader's naming, @imageN is its card N wherever it lands; else @imageN is the
        # N-th image sent (slot order, a batch expanded in place). Sent as Image N.
        prompt = at_replace("Luna-GPTImage", prompt, naming, "cloud", {"image": len(refs)})
        region = _mask_region(mask, refs[0], bool(invert_mask)) if (mask is not None and refs) else None
        if region:
            source, box = refs[0], region[1]
            x0, y0, x1, y1 = box
            refs = [source[y0:y1, x0:x1]] + refs[1:]
            prompt = _REGION_PREFIX + prompt
            size = openai_size(model, "auto", "auto", x1 - x0, y1 - y0, notes)
            notes.append(f"mask: sent the masked area ({x1 - x0}x{y1 - y0} with its margin) and blended it into image 1; "
                         "aspect_ratio / resolution are not used")
            if background == "transparent":
                notes.append("transparent background is not applied to a mask edit - sent 'opaque'")
            background = "opaque"   # "auto" may return the area transparent
        else:
            if mask is not None and refs:
                notes.append("the mask is empty - the whole of image 1 was edited")
            size = openai_size(model, aspect_ratio, resolution, width, height, notes)

        if quality in ("xhigh", "max") and not _has_xhigh(model):
            notes.append(f"{model} has no quality '{quality}' - sent 'high'")
            quality = "high"
        if background == "transparent":
            if model == "gpt-image-2":
                notes.append("gpt-image-2 does not support transparent - sent 'auto'")
                background = "auto"
            elif output_format == "jpeg":
                notes.append("transparent needs png/webp - output_format switched to png")
                output_format = "png"

        params = {
            "model": model, "prompt": prompt, "n": int(batch_count), "size": size,
            "quality": quality, "background": background,
            "output_format": output_format, "moderation": moderation,
        }
        if output_format in ("jpeg", "webp"):
            params["output_compression"] = int(output_compression)

        if refs:
            path = "/images/edits"
            if input_fidelity != "auto":
                notes.append(f"input_fidelity not supported by {model} - not sent")
            files = [("image[]", f"ref_{i:02d}.png", _png_bytes(f)) for i, f in enumerate(refs)]
            payload = {"multipart": _multipart({k: str(v) for k, v in params.items()}, files)}
        else:
            path = "/images/generations"
            if mask is not None:
                notes.append("mask ignored - it needs a reference image to apply to")
            payload = {"json_body": params}

        use_rewriter = prompt_rewriter != "off"
        if use_rewriter and mask is not None:
            notes.append("prompt_rewriter skipped - mask edits go direct to the Images API")
            use_rewriter = False
        if use_rewriter and model.startswith("gpt-image-2.6"):
            notes.append(f"prompt_rewriter skipped - {model} is Images API only (no Responses tool)")
            use_rewriter = False
        if use_rewriter:
            tool = {"type": "image_generation", "model": model, "quality": quality,
                    "size": size, "background": background,
                    "output_format": output_format, "moderation": moderation}
            if "output_compression" in params:
                tool["output_compression"] = params["output_compression"]
            content = [{"type": "input_text", "text": prompt}]
            for f in refs:
                content.append({"type": "input_image", "image_url":
                                "data:image/png;base64," + base64.b64encode(_png_bytes(f)).decode()})
            if int(batch_count) > 1:
                notes.append("prompt_rewriter makes one image per call - batch_count ignored")
            path = "/responses"
            payload = {"json_body": {
                "model": prompt_rewriter,
                "input": [{"role": "user", "content": content}],
                "tools": [tool], "tool_choice": {"type": "image_generation"},
                "reasoning": {"effort": rewriter_effort},
            }}

        started = time.time()
        resp, attempt = None, 0
        while True:
            try:
                resp = _call(path, key, float(timeout), **payload)
                break
            except Exception as e:
                status = getattr(e, "status", None)
                attempt += 1
                if (status is not None and status < 500 and status != 429) or attempt > int(max_retries):
                    raise
                wait = 2 ** attempt
                print(f"[Luna-GPTImage] {e}; retry {attempt} in {wait}s")
                time.sleep(wait)
        elapsed = time.time() - started

        revised = ""
        if path == "/responses":
            calls = [o for o in (resp.get("output") or []) if o.get("type") == "image_generation_call"]
            decoded = [_decode(o["result"]) for o in calls if o.get("result")]
            revised = " | ".join(o.get("revised_prompt") or "" for o in calls).strip(" |")
            main_usage = resp.get("usage") or {}
            usage = ((resp.get("tool_usage") or {}).get("image_gen")) or {}
            mdet = main_usage.get("output_tokens_details") or {}
            notes.append(f"rewriter {prompt_rewriter} ({rewriter_effort}): "
                         f"{main_usage.get('input_tokens', 0)} in / "
                         f"{main_usage.get('output_tokens', 0)} out tokens "
                         f"({mdet.get('reasoning_tokens', 0)} reasoning), billed separately")
        else:
            decoded = [_decode(d["b64_json"]) for d in (resp.get("data") or []) if d.get("b64_json")]
            usage = resp.get("usage") or {}
        if not decoded:
            raise RuntimeError(f"No image in the OpenAI response: {json.dumps(resp)[:500]}")
        if region:
            decoded = [(_blend_region(source, img, alpha, *region), torch.ones((1, *source.shape[:2])))
                       for img, alpha in decoded]
        images = _stack([d[0] for d in decoded])
        alphas = _stack([d[1] for d in decoded], mask=True)
        if width and height and width > 0 and height > 0 and \
                (images.shape[2], images.shape[1]) != (int(width), int(height)):
            images = _resize_exact(images, int(width), int(height))
            alphas = _resize_exact(alphas, int(width), int(height), mask=True)

        info = "\n".join([
            f"model      : {model}",
            f"endpoint   : {path}" + (f" ({len(refs)} image(s)"
                                       + (", masked area" if region else "") + ")"
                                       if refs else ""),
            f"size       : sent {size}, got {images.shape[2]}x{images.shape[1]}",
            f"settings   : quality={quality} background={background} "
            f"format={output_format} moderation={moderation}",
            f"images     : {images.shape[0]}",
            f"cost       : {openai_cost_line(model, usage)}",
            f"elapsed    : {elapsed:.1f}s",
        ] + ([f"revised    : {revised[:1500]}"] if revised else [])
          + [f"note       : {n}" for n in notes])
        print(f"[Luna-GPTImage] {model} {path}: {images.shape[0]} image(s) {size} in {elapsed:.1f}s")
        for n in notes:
            print(f"[Luna-GPTImage] note: {n}")
        return io.NodeOutput(images, alphas, info)


NODE_CLASS_MAPPINGS = {"Luna-GPTImage": OpenAIImageNode}
NODE_DISPLAY_NAME_MAPPINGS = {"Luna-GPTImage": "Luna-GPTImage"}
