"""Luna-LLMPromptAPI — ComfyUI node for prompt generation via remote/local OpenAI-compatible endpoints.

Supported providers:
  - Gemini (Google) — native API, default provider
  - Grok (xAI), OpenAI
  - Anthropic (Claude models on your API key, official SDK)
  - LM Studio, Strata (local Qwen4, started and stopped by the node), the subscription CLIs
  - Custom (arbitrary OpenAI-compatible endpoint)

Design principles:
  - No GGUF loading, no chat template hell, no KV cache mgmt — the upstream
    server handles all of that.
  - Live-query /v1/models when possible (Gemini, Custom).
  - Grok has no /models endpoint per docs, so we keep a small curated list.
  - Per-provider parameter sanitization — strip params the provider rejects.
  - Cache-friendly prompt assembly: stable parts (style, canvas) first,
    variable parts (user_prompt) last, so prompt-caching prefix matches.
  - Forced JSON mode at the API level when output_format=json.
  - What each model gets (thinking level, sampling, cache, reply room, time) is
    decided in writer_rules.py alone.
"""

from __future__ import annotations

import atexit
import contextlib
import functools
import hashlib
import http.client
from collections import deque
from contextlib import nullcontext
import ipaddress
import json
import os
import re
import threading
import time
import urllib.request
import urllib.error
import urllib.parse
import uuid
from pathlib import Path
from typing import Any

# Reuse helpers from the sister GGUF node
from .llm_prompt_node import (
    load_system_prompts,
    PRESET_ALIASES,
    _canonical_preset_title,
    _build_canvas_profile,
    _tensor_to_base64_png,
    _limit_base64_picture,
    _sample_video_frames,
    _resolve_model_settings,
    _refs_pictures,
    _refs_stills,
    _refs_sounds,
    _sounds_too_long,
    _refs_brief,
    _pictures_log,
    _preset_row,
    _naming_prepare,
    _naming_finish,
)
from .output_cleaner import (OutputCleanConfig, clean_model_output, normalize_prompt_separator, split_positive_negative,
                             negative_dropped, NEGATIVE_DROPPED_NOTE, NEGATIVE_UNASKED_NOTE, asks_for_negative)
from .h3_validate import validate_h3, format_log
from .gemini_video import gemini_video_part
from . import writer_rules as rules
from comfy_api.latest import io


# ---------------------------------------------------------------------------
# Provider configuration
# ---------------------------------------------------------------------------

PROVIDERS = {
    "Gemini": {
        # NATIVE Gemini REST API — NOT the OpenAI-compat layer. The compat layer
        # silently drops Gemini-specific params (thinking_budget, safety, top_k),
        # and rejects `seed` and `extra_body` at the HTTP level. Going native
        # gives us full feature support and matches Luna Core's approach.
        "base_url": "https://generativelanguage.googleapis.com/v1beta",
        "env_var": ["GEMINI_API_KEY", "GOOGLE_API_KEY", "GOOGLE_GEMINI_API_KEY"],
        "needs_auth": True,
        "live_models": True,
        "native_protocol": "gemini",  # routes to _send_gemini_native()
        # Last-resort fallback when /models fails (e.g. no API key set yet).
        # Current Gemini API models as of late 2025 / early 2026 — verified
        # against https://ai.google.dev/gemini-api/docs/models. Once an API key
        # is set, the live query returns the user's full account-accessible list.
        "fallback_models": [
            # Gemini 4 (Google's deprecations page, 2026-12-04). gemini-4-argon is
            # left out: deprecated, from 2026-12-15 it is answered by gemini-4-carbon.
            "gemini-4-neon",
            "gemini-4-hydrogen",
            "gemini-4-carbon",
            "gemini-helium",
            # Gemini 3 series. 3.8-flash added 2026-10-04 from a
            # live ListModels pass. Removed 2026-10-12 (served by newer models
            # when asked): 3.7-flash -> 3.8-flash, 3.5-flash -> 3.6-flash,
            # 3.1-flash-lite-preview -> 3.1-flash-lite.
            "gemini-3.8-flash",
            "gemini-3.6-flash",
            "gemini-3.1-pro-preview",
            "gemini-3.5-flash-lite",
            "gemini-3-flash-preview",
            "gemini-3.1-flash-lite",
            # Rolling aliases — never go stale.
            "gemini-pro-latest",
            "gemini-flash-latest",
            "gemini-flash-lite-latest",
            # The gemini-2.5-* entries were REMOVED 2026-08-31. ListModels still
            # advertises them, but generateContent 404s: "This model is no longer
            # available to new users." Verified on a live key for 2.5-pro,
            # 2.5-flash AND 2.5-flash-lite. Every 3.x above was confirmed
            # callable in the same pass. Do not restore them from the model list
            # alone — being listed does not mean being callable.
        ],
    },
    "Gemini (Vertex)": {
        # Google through Vertex (Agent Platform) with an "API Key Cloud" key
        # (D:/Claude/Luna-Director-Suite/plans/2026-11-07-vertex-google.md).
        # Same native sender as Gemini, on the SDK's express client:
        # genai.Client(vertexai=True, api_key=...) answered 2026-11-07; the SDK
        # refuses project + key together. No Files API (native video) and no
        # cached content here. The key cannot list models: a fixed list of the
        # text models that answered on Vertex (empty-body probe, 2026-11-07;
        # again 2026-12-04, when the Gemini 4 four were added: all twelve answer,
        # while 2.5, 2.0, 3-pro-preview, the -latest aliases and the allowlisted
        # -cyber-permissive models 404). Retirement dates: _GOOGLE_RETIREMENTS.
        "base_url": "https://aiplatform.googleapis.com/v1/publishers/google",
        "env_var": ["VERTEX_API_KEY"],
        "needs_auth": True,
        "live_models": False,
        "native_protocol": "gemini",
        "vertex": True,
        "fallback_models": [
            "gemini-4-neon",
            "gemini-4-hydrogen",
            "gemini-4-carbon",
            "gemini-4-argon",  # GA on Vertex until 2027-10-13 or later
            "gemini-helium",
            "gemini-3.8-flash",
            "gemini-3.7-flash",
            "gemini-3.6-flash",
            "gemini-3.5-flash",
            "gemini-3.5-flash-lite",
            "gemini-3.1-pro-preview",
            "gemini-3.1-flash-lite",
            "gemini-3-flash-preview",
        ],
    },
    "Grok (xAI)": {
        "base_url": "https://api.x.ai/v1",
        "env_var": ["XAI_API_KEY", "GROK_API_KEY"],
        "needs_auth": True,
        # xAI exposes an OpenAI-compatible GET /v1/models (Bearer auth), so we
        # live-query it just like any other OpenAI-compat provider. The curated
        # list below is only the no-key / offline fallback.
        "live_models": True,
        "fallback_models": [
            # 4.3 is the only one whose thinking can be off, the 4.20 one never thinks.
            "grok-4.7",
            "grok-4.6",
            "grok-4.5",
            "grok-4.3",
            "grok-4.20-0309-non-reasoning",
        ],
    },
    "OpenAI": {
        # Standard OpenAI Chat Completions. NOT the Responses API — OpenAI now
        # recommends Responses for reasoning models, but Chat Completions is
        # still supported and is the protocol this node already speaks.
        "base_url": "https://api.openai.com/v1",
        "env_var": ["OPENAI_API_KEY"],
        "needs_auth": True,
        # OpenAI exposes GET /v1/models with Bearer auth, same as xAI.
        "live_models": True,
        # Whitelist applied to the LIVE list too, not just the fallback. The
        # /v1/models query returns ~124 models — a decade of legacy 3.5/4/4o/o1
        # plus every dated snapshot — and only the 5.6 family is used
        # (2026-08-31). Widen this regex to admit a new family; there is no
        # widget for it on purpose, because a dropdown of 124 models is worse
        # than editing one line when 5.7 ships.
        # Widened 2026-10-04 to admit the GPT-6 family (gpt-6-sol / -luna /
        # -astra, gpt-6.1-sol), which appeared on the live list.
        "model_pattern": r"^gpt-(5\.6|6)",
        # No-key fallback only.
        "fallback_models": [
            "gpt-6.3-astra",
            "gpt-6.2-astra",
            "gpt-6.2-sol",
            "gpt-6.1-sol",
            "gpt-6.1-terra",
            "gpt-6-luna",
            "gpt-5.6-sol",
            "gpt-5.6-terra",
            "gpt-5.6-luna",
        ],
    },
    # The Anthropic API: Claude models on the user's own API credit (SPEC § 2,
    # 2026-11-20). Not the Claude (Max) subscription below. Official SDK
    # (`anthropic`), Messages API, streamed (_send_anthropic). Current Claude
    # models reject temperature / top_p / top_k and take no seed, so no sampling
    # goes out; depth is output_config.effort (reasoning_effort / quality).
    "Anthropic": {
        "base_url": "https://api.anthropic.com",
        "env_var": ["ANTHROPIC_API_KEY"],
        "needs_auth": True,
        # GET /v1/models with the key; the whitelist keeps the 5 family and
        # later, as for OpenAI (older Claude models take other request shapes).
        "live_models": True,
        "native_protocol": "anthropic",
        "model_pattern": r"^claude-(fable|mythos|opus|sonnet|haiku)-[5-9]",
        # No-key fallback only. Prices per 1M tokens in / out (2026-12):
        # Opus $4 / $20, Sonnet $2 / $10, Haiku 5.5 $0.10 / $0.50,
        # Fable 5.2 $8 / $40.
        "fallback_models": [
            "claude-opus-5-6",
            "claude-sonnet-5-6",
            "claude-haiku-5-5",
            "claude-fable-5-2",
            "claude-sonnet-5-5",
            "claude-opus-5-5",
        ],
    },
    # Local models through LM Studio's own REST API (2026-10-12: LM Studio already
    # serves the local models in Luna Bridge, so its server is fine to use, and
    # it has a function to unload a model). Native /api/v1, not
    # the OpenAI-compatible /v1: it reports load state, reasoning options and
    # whether a request loaded the model, which the unload rule needs.
    "LM Studio": {
        # 127.0.0.1, not localhost: Python on Windows tries IPv6 ::1 first and
        # waits ~2 s for the refusal before IPv4 (MEASURED 2026-10-19: 2.06 s vs 0.02 s).
        "base_url": "http://127.0.0.1:1234",
        "env_var": ["LM_API_TOKEN"],  # only when the server requires a token
        "needs_auth": False,
        "live_models": True,
        "native_protocol": "lmstudio",
        "fallback_models": ["<start LM Studio's server and refresh>"],
    },
    # Local Qwen4 through Strata (the user, 2026-12-12; Luna-Research packs-and-nodes/2026-12-12-local-engines).
    # The models are Strata's saved run configs, STRATA_HOME\strata-<model>.json. On the run the node starts
    # `strata serve --profile <run config> --offline` and ends that process after it (unload_after_run). It never
    # downloads (_strata_missing_files, _STRATA_DOWNLOAD_RE). OpenAI-compatible, no key; 8093 is the study's port.
    "Strata": {
        "base_url": "http://127.0.0.1:8093/v1",
        "env_var": None,
        "needs_auth": False,
        "live_models": True,
        "native_protocol": "strata",
        "fallback_models": ["<no Strata profiles: set STRATA_HOME and refresh>"],
    },
    # ---- Subscription routes (2026-10-04: use the Max subscription instead of
    # the API, then the same for Codex and the Grok subscription CLI). Each runs the
    # vendor's own CLI headless on its stored login - the sanctioned way to use
    # a subscription from a program; the node never reads or stores a token.
    # They spend that subscription's quota (shared with interactive sessions)
    # and pay a CLI start-up of several seconds per call. No sampling controls;
    # reasoning_effort maps to each CLI's own effort flag. All three were
    # live-tested with text and an image on 2026-10-04.
    "Claude (Max)": {
        # `claude -p`; preset via --system-prompt-file (no length limit);
        # images as base64 blocks through --input-format stream-json.
        "base_url": "",
        "env_var": None,
        "needs_auth": False,
        "live_models": False,
        "native_protocol": "claude_cli",
        "fallback_models": [
            "claude-sonnet-5-6",
            "claude-opus-5-6",
            "claude-haiku-5-5",
            "claude-fable-5-2",
            "claude-sonnet-5-5",
            "claude-opus-5-5",
        ],
    },
    "Codex (ChatGPT)": {
        # `codex exec`; prompt on stdin, images as temp PNGs via -i, read-only
        # sandbox. Astra is left out on purpose: it empties the ChatGPT
        # quota in a few turns (agent-fleet rule, 2026-09-19).
        "base_url": "",
        "env_var": None,
        "needs_auth": False,
        "live_models": False,
        "native_protocol": "codex_cli",
        "fallback_models": [
            "gpt-6-luna",
            "gpt-6.2-sol",
            "gpt-6.1-sol",
            "gpt-6.1-terra",
            "gpt-6-sol",
            "gpt-5.6-luna",
        ],
    },
    "Grok (SuperGrok)": {
        # `grok` CLI with XAI_API_KEY / GROK_API_KEY removed from ITS process
        # only - otherwise it bills the API key instead of the grok.com login.
        # Images go in as JSON content blocks in the prompt file.
        "base_url": "",
        "env_var": None,
        "needs_auth": False,
        "live_models": False,
        "native_protocol": "grok_cli",
        "fallback_models": [
            "grok-4.7",
            "grok-4.7-build-fast",
            "grok-4.6",
            "grok-4.5",
        ],
    },
    "Gemini (Antigravity)": {
        # `agy` (Antigravity CLI) on the Gemini login (2026-10-12).
        # The npm `gemini` CLI has no login on this machine. agy runs as a
        # bare writer (2026-12-04, see _send_agy_cli): a home of its own, the
        # preset as an agent file, the request on stdin, the images and audio
        # in a throwaway folder. Its models carry the reasoning level in the
        # name (gemini-3.8-flash-low); the node appends it. Takes audio (TESTED).
        "base_url": "",
        "env_var": None,
        "needs_auth": False,
        "live_models": False,
        "native_protocol": "agy_cli",
        # Gemini 4 added 2026-12-04 from `agy models` (Neon has -xhigh, the others
        # -low / -medium / -high). Argon and 3.7-flash are left out: Google
        # deprecated them on the Gemini API (answered by Carbon / 3.8-flash).
        "fallback_models": [
            "gemini-4-neon",
            "gemini-4-hydrogen",
            "gemini-4-carbon",
            "gemini-helium",
            "gemini-3.8-flash",
            "gemini-3.6-flash",
            "gemini-3.1-pro",
        ],
    },
    "Custom": {
        "base_url": "",  # user supplies via the server_url widget
        "env_var": None,
        "needs_auth": False,
        "live_models": True,
        "fallback_models": ["<set server_url and refresh>"],
    },
}


# ---------------------------------------------------------------------------
# Quality levels (plans/api-node-ui.md). A level sets only the reasoning level
# sent to the provider; sampling stays as auto_settings / the sliders decide.
# "custom" leaves every widget as it is. Values checked live 2026-10-12:
# Gemini 3.8-flash and 3.1-pro reject thinking_level "minimal" (the sender
# falls back to "low"); Grok 4.5-4.7 accept low..xhigh and reject "none".
# ---------------------------------------------------------------------------

QUALITY_OPTIONS = ["fast", "normal", "quality", "ultra", "custom"]
_QUALITY_INDEX = {"fast": 0, "normal": 1, "quality": 2, "ultra": 3}
_QUALITY_EFFORTS = {
    "gemini": ("minimal", "low", "medium", "high"),
    "Grok (xAI)": ("low", "medium", "high", "xhigh"),
    "OpenAI": ("none", "low", "medium", "high"),
    "Claude (Max)": ("low", "medium", "high", "xhigh"),
    "Codex (ChatGPT)": ("low", "medium", "high", "xhigh"),
    "Grok (SuperGrok)": ("low", "medium", "high", "xhigh"),
    # LM Studio models with only off / on get "on" for the three thinking
    # levels (the sender maps it from the model's own options).
    "LM Studio": ("off", "low", "medium", "high"),
    # Strata's four Qwen4 levels, one per card (the user, 2026-12-12): Fast = thinking off.
    "Strata": ("off", "low", "high", "xhigh"),
    "Gemini (Antigravity)": ("low", "medium", "high", "high"),
    # The Anthropic provider, and luna_writer_api callers with their own
    # Anthropic route (the Builder copy's LLM Runner). Sent as
    # output_config.effort with adaptive thinking, on models that take it
    # (_anthropic_effort).
    "Anthropic": ("low", "medium", "high", "xhigh"),
}


# Gemini models that reject thinking_level "minimal" (live 2026-10-12, plus the
# names Google routes to them). The sender adds any model it finds at run time.
_GEMINI_NO_MINIMAL = {"gemini-3.8-flash", "gemini-3.7-flash", "gemini-flash-latest",
                      "gemini-3.1-pro-preview", "gemini-3.1-pro-preview-customtools",
                      "gemini-pro-latest"}


def _gemini_no_minimal(name: str) -> bool:
    return name in _GEMINI_NO_MINIMAL or "minimal" not in rules.thinking("Gemini", name).options


def _gemini_has_xhigh(name: str) -> bool:
    return "xhigh" in rules.thinking("Gemini", name).options


# Google's announced retirements, read 2026-12-04 from the Gemini API deprecations page and the Agent Platform
# (Vertex) model-versions page: model -> (first day it is gone, Google's replacement). From that day the model
# leaves the dropdown, and a saved workflow that still names it is sent to the replacement (with a log line),
# as Google itself reroutes on the Gemini API. Vertex 404s retired models instead of rerouting them.
_GOOGLE_RETIREMENTS = {
    "Gemini": {
        "gemini-4-argon": ("2026-12-15", "gemini-4-carbon"),
        "gemini-3.1-flash-lite": ("2027-05-07", "gemini-3.5-flash-lite"),  # earliest announced date
    },
    "Gemini (Vertex)": {
        "gemini-3.7-flash": ("2027-01-28", "gemini-4-hydrogen"),
        "gemini-3.6-flash": ("2027-01-28", "gemini-4-hydrogen"),
    },
}


def _google_retired(provider: str, model: str, today: str | None = None) -> str | None:
    """The replacement for a model Google has retired on this route by `today` (YYYY-MM-DD), else None."""
    entry = (_GOOGLE_RETIREMENTS.get(provider) or {}).get((model or "").lower())
    if not entry:
        return None
    return entry[1] if (today or _today()) >= entry[0] else None


def _today() -> str:
    return time.strftime("%Y-%m-%d")


def _auto_sampling(provider: str, model_name: str, reasoning_effort: str, server_url: str = "",
                   pictures: bool = False, lmstudio_record: dict | None = None) -> dict | None:
    """The model card's sampling for this run (auto_settings): the family from the model's names, the set for the
    mode that runs, decided by what is sent. One function for the run and the panel's dimmed sliders.

    LM Studio: the reasoning value sent for the model (_lmstudio_reasoning), else the model's own default. Strata:
    the effort sent, else the profile's own. Other providers: thinking off (the table is for local families)."""
    cfg = PROVIDERS.get(provider) or {}
    proto = cfg.get("native_protocol")
    family = (model_name or "").lower()
    thinking = False
    if proto == "lmstudio":
        rec = lmstudio_record if lmstudio_record is not None else _lmstudio_record(
            _resolve_base_url(provider, server_url), _resolve_api_key(provider), model_name)
        family = _lmstudio_family(rec, model_name)
        thinking = _lmstudio_thinks(rec, reasoning_effort)
    elif proto == "strata":
        # The profile's arch (qwen4exp_q4_lite) names the family when its name does not.
        thinking = _strata_thinks(model_name, reasoning_effort)
        family += " " + str(_strata_profile_cfg(model_name).get("arch") or "").lower()
    return _resolve_model_settings(family, thinking=thinking, pictures=pictures)


def _quality_settings(provider: str, model_name: str, quality: str) -> dict | None:
    """What a quality level overrides for this provider and model.

    None = "custom" (keep the widgets). {} = the level has nothing to set here
    (Gemma, an unknown Custom server). Otherwise one of `reasoning_effort` /
    `gemini_thinking_level`.
    """
    idx = _QUALITY_INDEX.get((quality or "custom").lower())
    if idx is None:
        return None
    cfg = PROVIDERS.get(provider) or {}
    name = (model_name or "").lower()
    if cfg.get("native_protocol") == "gemini":
        if "gemma" in name:
            return {}
        # A model without "minimal" would run Fast and Normal both at "low";
        # shift up instead: low / medium / high / high.
        levels = _QUALITY_EFFORTS["gemini"]
        if _gemini_no_minimal(name):
            levels = levels[1:] + (("xhigh",) if _gemini_has_xhigh(name) else levels[-1:])
        return {"gemini_thinking_level": levels[idx]}
    efforts = _QUALITY_EFFORTS.get(provider)
    if provider == "Grok (xAI)" and name.startswith("grok-4.3"):
        efforts = ("none", "low", "medium", "medium")  # the one Grok whose thinking can be off
    if provider == "Gemini (Antigravity)" and idx == 3 and name.startswith("gemini-4-neon"):
        return {"reasoning_effort": "xhigh"}
    return {"reasoning_effort": efforts[idx]} if efforts else {}


# Per-model rules the senders apply before a request goes out (writer_rules.py holds the table), also for
# luna_writer_api callers (the Builder copy's LLM Runner). Each returns the value to send, or None to send nothing.
def _gemini_is_gen3(model: str) -> bool:
    """Every Gemini from 3 on takes thinking_level; 2.5 and older 400 on it, and Gemma has no thinking field."""
    return bool(rules.thinking("Gemini", model).options)


def _gemini_thinking_level(model: str, level: str) -> str | None:
    if not level or not _gemini_is_gen3(model):
        return None
    return rules.resolve(rules.thinking("Gemini", model), level)[0] or level


def _effort_for(provider: str, model: str, effort: str | None, **facts) -> str | None:
    """The word a sender puts on the wire for an effort on this model; None sends nothing."""
    e = (effort or "").lower()
    if e in ("", "default"):
        return None
    level, _ = rules.resolve(rules.thinking(provider, model, **facts), "off" if e == "none" else e)
    return rules.wire(provider, model, level).get("reasoning_effort")


def _grok_effort(model: str, effort: str) -> str | None:
    return _effort_for("Grok (xAI)", model, effort)


def _openai_effort(model: str, effort: str) -> str | None:
    return _effort_for("OpenAI", model, effort)


def _anthropic_effort(model: str, effort: str) -> str | None:
    return _effort_for("Anthropic", model, effort)


# Claude models by what else they take (claude-api skill, 2026-12): adaptive thinking with a readable summary on the 5
# family, server-side refusal fallbacks ("default" routing) on the models the API offers them.
_ANTHROPIC_ADAPTIVE_RE = re.compile(r"^claude-(fable|mythos|opus-[5-9]|sonnet-[5-9]|haiku-[5-9])")
_ANTHROPIC_FALLBACK_RE = re.compile(r"^claude-(fable-5-[12]|mythos-5-[12]|opus-5|sonnet-5-[56])")
_ANTHROPIC_FALLBACK_BETA = "server-side-fallback-2026-07-01"


# Strata's own words for the levels (serve/qwen4_dialect.py, strata_control/glimmer_family.py): "off", and for Qwen4
# medium is high. The node sends Strata's word, so the log says what ran.
def _strata_effort(model: str, effort: str) -> str | None:
    """Strata's word for an effort on this profile; None = "default", which sends nothing (the profile's level)."""
    word = _effort_for("Strata", model, {"off": "none", "minimal": "low"}.get((effort or "").lower(), effort),
                       profile=_strata_profile_cfg(model))
    return "off" if word == "none" else word


def _request_quality_settings(provider: str, model_name: str, quality: str) -> dict | None:
    """`_quality_settings` after the senders' per-model rules: what actually goes out for this model."""
    settings = _quality_settings(provider, model_name, quality)
    if not settings:
        return settings
    if "gemini_thinking_level" in settings:
        level = _gemini_thinking_level(model_name, settings["gemini_thinking_level"])
        return {"gemini_thinking_level": level} if level else {}
    effort = settings.get("reasoning_effort")
    if provider == "OpenAI":
        effort = _openai_effort(model_name, effort)
    elif provider in ("Grok (xAI)", "Grok (SuperGrok)"):
        effort = _grok_effort(model_name, effort)
    elif provider == "Anthropic":
        effort = _anthropic_effort(model_name, effort)
    elif provider == "Strata":
        effort = _strata_effort(model_name, effort)
    return {"reasoning_effort": effort} if effort else {}


# Last-run figures for the node face (time, tokens, served model, reasoning).
# Each sender fills it; write_prompt_api clears it first. ComfyUI runs one
# prompt at a time, the thread-local only keeps luna_writer_api callers apart.
_RUN = threading.local()


def _run_stats() -> dict:
    stats = getattr(_RUN, "stats", None)
    if stats is None:
        stats = _RUN.stats = {}
    return stats


def _reported_id(value) -> str:
    """Only nonempty strings from a response can identify the answering model."""
    return value.strip() if isinstance(value, str) else ""


def _note_run(**fields) -> None:
    stats = _run_stats()
    if "served" in fields:
        # A matching response ID is evidence too. Older nodes filled in the
        # requested model, so callers also need a flag they can check.
        served = _reported_id(fields.pop("served"))
        stats.pop("served", None)
        stats["model_reported"] = bool(served)
        if served:
            stats["served"] = served
    stats.update({k: v for k, v in fields.items() if v not in (None, "")})


# Patterns to identify NON-chat models we should hide from the dropdown
# (embeddings, image-gen, video-gen, TTS, STT — they aren't useful here).
_NON_CHAT_PATTERNS = re.compile(
    r"(embed|whisper|tts|audio|imagen|image-gen|dall-e|dalle|gpt-image|veo|omni|"
    r"video-gen|imagine-image|imagine-video|moderation|search|grounding|sora|"
    # OpenAI-specific noise: agentic/codex endpoints, realtime + transcription
    # sockets, and the ancient base-completion models (davinci/babbage) which
    # are not chat models at all.
    r"realtime|transcribe|codex|davinci|babbage|instruct|"
    # Gemini agent/robotics endpoints on the same key (2026-10-04 ListModels):
    # generateContent, but not prompt-writing models.
    r"robotics|computer-use)",
    re.IGNORECASE,
)

# Per-provider name patterns that indicate vision capability.
# Used when the /models response doesn't include a structured modality field.
_VISION_PATTERNS = re.compile(
    r"(vision|vl|multimodal|gemini|gpt-4o|gpt-4-turbo|gpt-4\.|grok-4|grok-2-vision|"
    r"o1|o3|claude|llava|moondream|cogvlm|qwen.?vl|qwen2.?5.?vl|qwen3.?vl|"
    r"intern.?vl|pixtral|paligemma|gemma)",
    re.IGNORECASE,
)

# Pattern for explicit multimodal hint (video / audio input beyond just images).
_MULTIMODAL_PATTERNS = re.compile(
    r"(multimodal|gemini-2|gemini-3|gpt-4o-audio|video|audio.?input)",
    re.IGNORECASE,
)


def _classify_capability(model_id: str, modality_hint: str = "") -> str:
    """Classify a model as 'text', 'vision', or 'multimodal'.

    modality_hint can be passed by OpenRouter-style metadata (e.g.
    'text+image+video->text'). When given, that field takes priority.
    """
    if modality_hint:
        m = modality_hint.lower()
        modality_count = sum(1 for token in ("image", "video", "audio") if token in m)
        if modality_count >= 2:
            return "multimodal"
        if "image" in m or "vision" in m:
            return "vision"
        return "text"

    name = model_id.lower()
    if _MULTIMODAL_PATTERNS.search(name):
        return "multimodal"
    if _VISION_PATTERNS.search(name):
        return "vision"
    return "text"


# Cache (provider, base_url) -> list of model name strings.
_MODEL_LIST_CACHE: dict[tuple[str, str], list[str]] = {}
_MODEL_LIST_CACHE_TS: dict[tuple[str, str], float] = {}
_MODEL_CACHE_TTL_SECONDS = 60


def _fetch_models_from_server(base_url: str, api_key: str | None, native: str = "", wake: bool = False) -> list[str]:
    """Query the models endpoint. Returns the list of model id strings.

    For most providers (OpenAI-compatible), hits `<base>/models` with optional
    Bearer auth and expects `{"data": [{"id": ...}]}`.

    For Gemini native, hits `<base>/models?key=<api_key>` and expects
    `{"models": [{"name": "models/gemini-..."}]}`.

    Silently returns [] on any failure.
    """
    if not base_url:
        return []
    if native == "lmstudio":
        return [m["key"] for m in _lmstudio_models(base_url, api_key, wake=wake) if m.get("type") == "llm"]
    if native == "strata":
        return list(_strata_profiles())  # a file read in STRATA_HOME; Strata need not run
    if native == "anthropic":
        if not api_key:
            return []
        try:
            client = _anthropic_client(api_key, base_url, timeout=3.0, max_retries=0)
            return [m.id for m in client.models.list(limit=100).data if getattr(m, "id", "")]
        except Exception:
            return []
    try:
        if native == "gemini":
            # Native Gemini models endpoint
            if not api_key:
                return []
            # Key in the x-goog-api-key HEADER, not `?key=` — the legacy query
            # form is undocumented for Google's service-account-bound auth keys,
            # which are the only kind the API accepts from September 2026.
            url = f"{base_url.rstrip('/')}/models"
            req = urllib.request.Request(url, method="GET")
            req.add_header("x-goog-api-key", api_key)
        else:
            url = base_url.rstrip("/") + "/models"
            req = urllib.request.Request(url, method="GET")
            if api_key:
                req.add_header("Authorization", f"Bearer {api_key}")

        with urllib.request.urlopen(req, timeout=3.0) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
    except (urllib.error.URLError, urllib.error.HTTPError, json.JSONDecodeError, TimeoutError):
        return []
    except Exception:
        return []

    if not isinstance(payload, dict):
        return []

    names: list[str] = []
    if native == "gemini":
        # Gemini's native REST returns: {"models": [{"name": "models/gemini-2.5-flash", "supportedGenerationMethods": [...]}, ...]}
        for entry in payload.get("models") or []:
            if not isinstance(entry, dict):
                continue
            name = entry.get("name") or ""
            if name.startswith("models/"):
                name = name[len("models/"):]
            # Google serves more than the gemini-* family on this key: Gemma
            # (gemma-3-27b-it and friends) and LearnLM are chat models on the
            # same endpoint. The supportedGenerationMethods check below is the
            # real filter — this prefix list only keeps out obvious non-chat
            # families, so it must not be narrowed back to "gemini-" alone.
            if not name.startswith(("gemini-", "gemma-", "learnlm-")):
                continue
            # Skip non-chat methods (embeddings, tuning, etc.)
            methods = entry.get("supportedGenerationMethods") or []
            if methods and "generateContent" not in methods:
                continue
            # Skip image-gen / video-gen variants — they're not for chat
            if "-image" in name or name.startswith("imagen") or name.startswith("veo"):
                continue
            names.append(name)
    else:
        # OpenAI-compatible format
        data = payload.get("data") if isinstance(payload, dict) else None
        if not isinstance(data, list):
            return []
        for entry in data:
            if not isinstance(entry, dict):
                continue
            name = entry.get("id") or entry.get("name")
            if isinstance(name, str) and name:
                names.append(name)
    return names


def _lmstudio_base(base_url: str) -> str:
    """LM Studio's root URL; a pasted OpenAI-style .../v1 address is accepted too."""
    base = (base_url or PROVIDERS["LM Studio"]["base_url"]).rstrip("/")
    # A typed or saved localhost address gets the same IPv4 shortcut.
    base = re.sub(r"^(https?://)localhost(?=[:/]|$)", r"\g<1>127.0.0.1", base, flags=re.I)
    return base[:-3] if base.endswith("/v1") else base


def _read_lmstudio_stream(resp) -> dict:
    """LM Studio's own events. The last one, chat.end, carries the whole reply (its docs, Streaming events)."""
    failed = ""
    for text in _sse(resp):
        try:
            event = json.loads(text)
        except json.JSONDecodeError:
            continue
        if event.get("type") == "chat.end":
            return event.get("result") or {}
        if event.get("type") == "error":
            why = event.get("error") or {}
            failed = str(why.get("message") if isinstance(why, dict) else why)
    raise RuntimeError(f"LM Studio: {failed}" if failed else "The answer from LM Studio broke off in the middle.")


def _lmstudio_request(base_url: str, path: str, api_key: str | None, body: dict | None = None,
                      timeout: float = 5.0, stream: bool = False) -> dict:
    """stream: the reply comes while it is written, and the timeout counts from one event to the next."""
    url = _lmstudio_base(base_url) + path
    if stream:
        body = {**(body or {}), "stream": True}
    req = urllib.request.Request(url, data=json.dumps(body).encode() if body is not None else None,
                                 method="POST" if body is not None else "GET")
    req.add_header("Content-Type", "application/json")
    if api_key:
        req.add_header("Authorization", f"Bearer {api_key}")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            if stream and _is_stream(resp):
                return _read_lmstudio_stream(resp)
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        try:
            msg = e.read().decode("utf-8", errors="replace")[:500]
        except Exception:
            msg = ""
        raise RuntimeError(f"LM Studio HTTP {e.code} on {path}: {msg or e.reason}") from None
    except (urllib.error.URLError, ConnectionError, TimeoutError) as e:
        if stream and isinstance(e, TimeoutError):
            raise _late("LM Studio", timeout) from None
        raise RuntimeError(
            f"LM Studio's server does not answer at {_lmstudio_base(base_url)} ({getattr(e, 'reason', e)}). "
            f"Start it in LM Studio (Developer > Start server) or run `lms server start`.") from None


_LMSTUDIO_WAKE_LOCK = threading.Lock()
_LMSTUDIO_WAKE = {"at": 0.0, "ok": False}
_LMSTUDIO_WAKE_EVERY = 60.0  # seconds between two tries to start the server


def _lmstudio_cli() -> str | None:
    """LM Studio's own CLI: on PATH, or where LM Studio installs it (~/.lmstudio/bin)."""
    import shutil
    found = shutil.which("lms")
    if found:
        return found
    cand = Path.home() / ".lmstudio" / "bin" / ("lms.exe" if os.name == "nt" else "lms")
    return str(cand) if cand.is_file() else None


def _lmstudio_wake(base_url: str) -> bool:
    """Start LM Studio's server with `lms server start` when it does not answer (2026-12-04: it was down from
    08:20 to 17:14 after LM Studio closed, and the node only showed its placeholder). Only for a server on this
    computer, one try a minute; a caller that waited for another's try gets that try's result. True = started."""
    from urllib.parse import urlsplit
    parts = urlsplit(_lmstudio_base(base_url))
    if (parts.hostname or "").lower() not in ("127.0.0.1", "localhost", "::1"):
        return False
    with _LMSTUDIO_WAKE_LOCK:
        if time.time() - _LMSTUDIO_WAKE["at"] < _LMSTUDIO_WAKE_EVERY:
            return _LMSTUDIO_WAKE["ok"]
        _LMSTUDIO_WAKE.update(at=time.time(), ok=False)
        exe = _lmstudio_cli()
        if not exe:
            return False
        import subprocess
        cmd = [exe, "server", "start"] + (["--port", str(parts.port)] if parts.port else [])
        try:
            r = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60,
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            ok, said = r.returncode == 0, ((r.stdout or "") + (r.stderr or "")).strip()
        except Exception as e:
            ok, said = False, str(e)
        _LMSTUDIO_WAKE["ok"] = ok
        print("[Luna-LLMPromptAPI] LM Studio's server was not running: `lms server start` "
              + ("started it." if ok else f"did not start it: {said[-300:]}"))
        if ok:
            for k in [k for k in _STATUS_CACHE if k.startswith("LM Studio|")]:
                _STATUS_CACHE.pop(k, None)
        return ok


def _lmstudio_models(base_url: str, api_key: str | None = None, wake: bool = False) -> list[dict]:
    """GET /api/v1/models; [] when the server is not running. wake=True (LM Studio is the node's provider)
    starts a stopped local server first. The keys of the last answer are kept on disk so a model picked while
    LM Studio was down at ComfyUI start still passes validation."""
    try:
        models = _lmstudio_request(base_url, "/api/v1/models", api_key, timeout=3.0).get("models") or []
    except Exception:
        if not (wake and _lmstudio_wake(base_url)):
            return []
        try:
            models = _lmstudio_request(base_url, "/api/v1/models", api_key, timeout=10.0).get("models") or []
        except Exception:
            return []
    keys = sorted(m["key"] for m in models if m.get("type") == "llm" and m.get("key"))
    if keys and _check_load().get("_lmstudio", {}).get("models") != keys:
        with _model_check_lock:
            data = _check_load()
            data["_lmstudio"] = {"models": keys, "at": time.time()}
            try:
                _MODEL_CHECK_FILE.write_text(json.dumps(data, indent=1, sort_keys=True), encoding="utf-8")
            except Exception:
                pass
    return models


def _lmstudio_arch(base_url: str, api_key: str | None, model: str) -> str:
    """LM Studio's architecture name for a model key (gemma4, qwen35, qwen35moe), lower case; "" when the server
    does not answer or does not list the model."""
    info = next((m for m in _lmstudio_models(base_url, api_key) if m.get("key") == model), None)
    return str((info or {}).get("architecture") or "").lower()


def _lmstudio_record(base_url: str, api_key: str | None, model: str) -> dict:
    """LM Studio's entry for a model key ({} when the server does not answer or does not list it)."""
    return next((m for m in _lmstudio_models(base_url, api_key) if m.get("key") == model), None) or {}


def _lmstudio_family(record: dict, model: str) -> str:
    """What names an LM Studio model for the sampling table: its key, architecture, publisher and display name.
    A key alone can name nothing ("iq4_xs" is Unbound's) and a fine-tune's key may not name its base (Orion is
    gemma4)."""
    parts = [model, record.get("architecture"), record.get("publisher"), record.get("display_name")]
    return " ".join(str(x) for x in parts if x).lower()


def _lmstudio_reasoning(record: dict, reasoning_effort: str) -> str | None:
    """The `reasoning` value sent for this model and effort; None sends nothing. The model's own options decide:
    off / on models get "on" for any thinking level; a model without reasoning gets nothing."""
    options = ((record.get("capabilities") or {}).get("reasoning") or {}).get("allowed_options") or []
    want = {"none": "off", "off": "off", "low": "low", "medium": "medium", "high": "high",
            "xhigh": "high", "on": "on"}.get((reasoning_effort or "").lower())
    if not (options and want):
        return None
    if want not in options:
        want = "on" if want != "off" and "on" in options else ("off" if "off" in options else None)
    return want


def _lmstudio_thinks(record: dict, reasoning_effort: str) -> bool:
    """Does this LM Studio run think? What is sent decides; with nothing sent, the model's own default does."""
    sent = _lmstudio_reasoning(record, reasoning_effort)
    if sent:
        return sent != "off"
    reasoning = (record.get("capabilities") or {}).get("reasoning") or {}
    return bool(reasoning.get("allowed_options")) and str(reasoning.get("default", "")).lower() not in ("", "off")


def _apply_model_pattern(provider: str, models: list[str]) -> list[str]:
    """Keep only the models a provider's `model_pattern` admits.

    Used by BOTH the dropdown route and the schema's validation superset, so
    the two can never disagree about what is selectable. Providers with no
    `model_pattern` are returned untouched. If the pattern matches nothing
    (a family rename), the unfiltered list is returned rather than an empty
    dropdown — a wrong list beats no list.
    """
    pattern = (PROVIDERS.get(provider) or {}).get("model_pattern")
    if not pattern:
        return models
    keep = [m for m in models if re.search(pattern, m, re.IGNORECASE)]
    if not keep:
        print(f"[Luna-LLMPromptAPI] {provider}: model_pattern {pattern!r} matched "
              f"nothing in {len(models)} models — showing the unfiltered list.")
        return models
    return keep


# ---------------------------------------------------------------------------
# Gemini model check (2026-10-12: check the current models and have the
# node refresh them). ListModels keeps advertising retired models: on
# 2026-10-12 the three gemini-2.5 models 404'd and gemini-3.7-flash /
# 3.5-flash / 3.1-flash-lite-preview were silently served by newer models.
# One tiny call per model tells them apart; the result is cached in a
# git-ignored file and dead or rerouted models leave the dropdown. A real run
# that comes back from another model marks it rerouted for free.
# ---------------------------------------------------------------------------

_MODEL_CHECK_FILE = Path(__file__).resolve().parent / ".api_models_check.json"
_MODEL_CHECK_MAX_AGE = 7 * 24 * 3600
_model_check_lock = threading.Lock()


def _check_load() -> dict:
    try:
        data = json.loads(_MODEL_CHECK_FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _check_record(model: str, status: str, served: str = "", note: str = "") -> None:
    with _model_check_lock:
        data = _check_load()
        data[model] = {"status": status, "served": served, "note": note[:200], "at": time.time()}
        try:
            _MODEL_CHECK_FILE.write_text(json.dumps(data, indent=1, sort_keys=True), encoding="utf-8")
        except Exception as e:
            print(f"[Luna-LLMPromptAPI] could not write the model check file: {e}")


def _note_served_model(model: str, served: str) -> None:
    """A run answered by another model: the asked one is retired and rerouted."""
    if not served or not model or model.endswith("-latest"):
        return
    if served.lower() != model.lower() and not served.lower().startswith(model.lower() + "-"):
        print(f"[Luna-LLMPromptAPI] {model} is now served by {served}; hiding it from the list.")
        _check_record(model, "routed", served=served)


def _probe_gemini_model(api_key: str, model: str) -> tuple[str, str, str] | None:
    """(status, served, note) from one tiny text call; None when the result says nothing."""
    body = json.dumps({"contents": [{"parts": [{"text": "Say OK"}]}],
                       "generationConfig": {"maxOutputTokens": 16, "responseModalities": ["TEXT"]}}).encode()
    req = urllib.request.Request(
        f"{PROVIDERS['Gemini']['base_url']}/models/{model}:generateContent", data=body,
        headers={"Content-Type": "application/json", "x-goog-api-key": api_key})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            served = _reported_id(json.load(r).get("modelVersion"))
    except urllib.error.HTTPError as e:
        try:
            msg = json.load(e).get("error", {}).get("message", "")
        except Exception:
            msg = ""
        if e.code == 404:
            return "dead", "", msg
        return None  # 429 / 5xx / 400: says nothing about the model itself
    except Exception:
        return None
    if not served or model.endswith("-latest") or served.lower() == model.lower():
        return "ok", served, ""
    return "routed", served, ""


def _check_gemini_models(models: list[str], force: bool = False) -> int:
    """Probe the models without a fresh check (all of them when force). Returns calls made."""
    api_key = _resolve_api_key("Gemini")
    if not api_key:
        return 0
    # One check at a time: a node load fires two list requests back to back.
    if not _check_running.acquire(blocking=force):
        return 0
    try:
        return _check_gemini_models_locked(api_key, models, force)
    finally:
        _check_running.release()


_check_running = threading.Lock()


def _check_gemini_models_locked(api_key: str, models: list[str], force: bool) -> int:
    known = _check_load()
    now = time.time()
    todo = [m for m in models if force or now - float((known.get(m) or {}).get("at") or 0) > _MODEL_CHECK_MAX_AGE]
    if not todo:
        return 0
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(lambda m: (m, _probe_gemini_model(api_key, m)), todo))
    summary = []
    for m, res in results:
        if res:
            _check_record(m, *res)
            if res[0] != "ok":
                summary.append(f"{m} {res[0]}" + (f" -> {res[1]}" if res[1] else ""))
    print(f"[Luna-LLMPromptAPI] Gemini model check: {len(todo)} model(s) probed"
          + (f"; hidden: {', '.join(summary)}" if summary else "; all answer"))
    return len(todo)


def _gemini_sort_key(model: str):
    """Newest Gemini first, then the -latest aliases, then Gemma. Gemini 4 goes in the order of Google's
    models page (Neon, Hydrogen, Carbon, Argon), so a switch to the provider lands on Neon."""
    m = model.lower()
    nums = re.findall(r"\d+(?:\.\d+)?", m.split("-", 2)[1] if m.count("-") else m)
    version = -float(nums[0]) if nums else 0.0
    group = 2 if m.startswith("gemma") else (1 if m.endswith("-latest") else 0)
    named = next((i for i, n in enumerate(_GEMINI_4_ORDER) if m.startswith(f"gemini-4-{n}")), len(_GEMINI_4_ORDER))
    return (group, version, "pro" not in m, "lite" in m, named, m)


_GEMINI_4_ORDER = ("neon", "hydrogen", "carbon", "argon")


def _gemini_hidden_models() -> dict[str, dict]:
    return {m: v for m, v in _check_load().items() if isinstance(v, dict) and v.get("status") in ("dead", "routed")}


def _filter_models(provider: str, raw_models: list[str]) -> list[str]:
    """The names a provider's dropdown may show, in its order."""
    cfg = PROVIDERS.get(provider) or {}
    # Filter out non-chat models (embeddings, image-gen, TTS, etc.). LM Studio
    # already lists only its LLMs, and local names often carry "instruct";
    # Strata's list is its run configs.
    filtered = (list(raw_models) if cfg.get("native_protocol") in ("lmstudio", "strata")
                else [m for m in raw_models if not _NON_CHAT_PATTERNS.search(m)])
    if not filtered:
        # If the filter ate everything (rare), keep the raw list so user can see something
        filtered = raw_models

    # Per-provider whitelist (OpenAI keeps only the GPT-5.6 family).
    filtered = _apply_model_pattern(provider, filtered)

    if cfg.get("native_protocol") == "gemini":
        # Image models answer generateContent too (gemini-nano-banana-2.1 got
        # through on 2026-10-12); they belong to the Luna-GeminiImage node.
        filtered = [m for m in filtered if "banana" not in m and "-image" not in m]
        # Models the check found dead or rerouted stay out of the list. The check
        # runs on the Gemini API only; the Vertex list is fixed and was probed.
        hidden = {} if cfg.get("vertex") else _gemini_hidden_models()
        filtered = [m for m in filtered if m not in hidden] or filtered
        # Past Google's announced retirement date (_GOOGLE_RETIREMENTS) a model leaves the list.
        filtered = [m for m in filtered if not _google_retired(provider, m)] or filtered
        filtered.sort(key=_gemini_sort_key)

    # Sort: keep stable order from the API, just dedupe
    seen = set()
    deduped = []
    for m in filtered:
        if m not in seen:
            seen.add(m)
            deduped.append(m)
    return deduped


def _model_lists_quiet() -> bool:
    """A cloud provider is asked for its models only when the user asks: the node's refresh button, Luna-GeminiImage's
    refresh_models, Refresh models in Luna Director (2026-12-24). LUNA_MODEL_LISTS=auto, in the environment or the
    .env, asks at every start and every opened workflow, as before."""
    value = (os.environ.get("LUNA_MODEL_LISTS") or _load_env_file_keys().get("LUNA_MODEL_LISTS") or "").strip()
    return value.lower() != "auto"


def _on_this_pc(provider: str, base_url: str) -> bool:
    if (PROVIDERS.get(provider) or {}).get("native_protocol") in ("lmstudio", "strata"):
        return True
    try:
        host = urllib.parse.urlsplit(base_url).hostname or ""
        return host == "localhost" or ipaddress.ip_address(host).is_loopback
    except ValueError:          # A name, or no address at all.
        return False


def _remember_models(provider: str, base_url: str, models: list[str]) -> None:
    """Keep a fetched list for the next start. It stands beside the model check, in the same git-ignored file."""
    with _model_check_lock:
        data = _check_load()
        lists = data.get("_lists") if isinstance(data.get("_lists"), dict) else {}
        data["_lists"] = {**lists, f"{provider}|{base_url}": {"models": list(models), "at": time.time()}}
        try:
            _MODEL_CHECK_FILE.write_text(json.dumps(data, indent=1, sort_keys=True), encoding="utf-8")
        except Exception as e:
            print(f"[Luna-LLMPromptAPI] could not remember the model list: {e}")


def _remembered_lists() -> dict[str, list[str]]:
    lists = _check_load().get("_lists")
    found = {}
    for key, entry in (lists.items() if isinstance(lists, dict) else ()):
        models = entry.get("models") if isinstance(entry, dict) else None
        if isinstance(models, list):
            found[key] = [m for m in models if isinstance(m, str) and m]
    return found


def _remembered_models(provider: str, base_url: str) -> list[str]:
    return _remembered_lists().get(f"{provider}|{base_url}", [])


def _listed_models(provider: str, server_url: str = "", refresh: bool = False) -> list[str]:
    """What the dropdown shows. `refresh` is the press on the refresh button, the only one that asks a cloud provider."""
    cfg = PROVIDERS.get(provider) or {}
    base = server_url.strip() if provider == "Custom" else cfg.get("base_url", "")
    if not refresh and cfg and not _on_this_pc(provider, base) and _model_lists_quiet():
        # In memory only where the file could not be written.
        return _filter_models(provider, _remembered_models(provider, base) or _MODEL_LIST_CACHE.get((provider, base))
                              or list(cfg.get("fallback_models") or []))
    if refresh:
        _MODEL_LIST_CACHE_TS.pop((provider, base), None)
    if cfg.get("native_protocol") == "gemini" and not cfg.get("vertex"):
        # The check needs the unfiltered list, so it is fetched raw here.
        raw = _fetch_models_from_server(cfg["base_url"], _resolve_api_key("Gemini"), "gemini")
        if raw:
            _remember_models(provider, base, raw)
        raw = [m for m in raw if "banana" not in m and "-image" not in m and not _NON_CHAT_PATTERNS.search(m)]
        if refresh:
            _check_gemini_models(raw, True)
        else:
            # New or stale models only, in the background: the list
            # answers now, the next refresh sees the result.
            threading.Thread(target=_check_gemini_models, args=(raw,), daemon=True).start()
        _MODEL_LIST_CACHE_TS.pop((provider, base), None)
    return _get_models_for_provider(provider, server_url)


def _get_models_for_provider(
    provider: str,
    custom_url: str = "",
    api_key_override: str = "",
) -> list[str]:
    """Live-query the provider's /v1/models (or use the curated fallback).

    Filters out non-chat models (embeddings, image-gen, TTS, etc.) before
    returning. Capability-level filtering (vision/multimodal/text-only) is
    done at the dropdown rendering step by the JS extension.
    """
    cfg = PROVIDERS.get(provider)
    if not cfg:
        return ["<unknown provider>"]

    base_url = custom_url.strip() if provider == "Custom" else cfg["base_url"]
    cache_key = (provider, base_url)
    now = time.time()
    cached_ts = _MODEL_LIST_CACHE_TS.get(cache_key, 0)
    if (now - cached_ts) < _MODEL_CACHE_TTL_SECONDS:
        cached = _MODEL_LIST_CACHE.get(cache_key)
        if cached:
            return cached

    api_key = _resolve_api_key(provider, api_key_override)

    raw_models: list[str] = []
    if cfg.get("live_models") and base_url:
        # The dropdown asks for this provider's list: a stopped LM Studio is started.
        raw_models = _fetch_models_from_server(base_url, api_key, cfg.get("native_protocol", ""), wake=True)

    if raw_models and not _on_this_pc(provider, base_url):
        _remember_models(provider, base_url, raw_models)
    if not raw_models:
        raw_models = list(cfg.get("fallback_models") or [])

    deduped = _filter_models(provider, raw_models)
    _MODEL_LIST_CACHE[cache_key] = deduped
    _MODEL_LIST_CACHE_TS[cache_key] = now
    return deduped


# The validation superset's live part. ComfyUI rebuilds the node schema on every
# queue: once to validate, once per linked input, once to read the inputs. Each
# build live-queried every provider (MEASURED 2026-10-19: 3.3-3.8 s per build),
# so a run waited many seconds before its own API call.
_SCHEMA_MODELS: list[str] | None = None
_schema_models_lock = threading.Lock()


def _fetch_schema_live_models() -> list[str]:
    """Live-query each provider that has a URL and, where needed, a key: those on this PC, and the cloud ones only with
    LUNA_MODEL_LISTS=auto."""
    models: list[str] = []
    quiet = _model_lists_quiet()
    for prov_name, prov_cfg in PROVIDERS.items():
        base = prov_cfg.get("base_url") or ""
        if not prov_cfg.get("live_models") or not base:
            continue  # Custom has no URL until the user fills in the widget
        if quiet and not _on_this_pc(prov_name, base):
            continue
        key = _resolve_api_key(prov_name, "")
        if prov_cfg.get("needs_auth") and not key:
            continue
        try:
            live = _fetch_models_from_server(base, key, prov_cfg.get("native_protocol", ""))
            # Same whitelist the dropdown route applies, so the validation
            # superset and the visible list agree.
            models.extend(_apply_model_pattern(prov_name, live))
        except Exception:
            pass
    return models


def _schema_live_models() -> list[str]:
    """The live lists fetched once at the first build, plus every list remembered or shown by the dropdown route.

    No timed refresh (2026-10-19: providers do not release new models
    often). A new model reaches the dropdown through the refresh button. A saved
    one that is in no list still runs (validate_inputs).
    """
    global _SCHEMA_MODELS
    if _SCHEMA_MODELS is None:
        with _schema_models_lock:
            if _SCHEMA_MODELS is None:
                _SCHEMA_MODELS = _fetch_schema_live_models()
    models = list(_SCHEMA_MODELS)
    for key, listed in _remembered_lists().items():
        models.extend(_apply_model_pattern(key.split("|")[0], listed))
    for listed in list(_MODEL_LIST_CACHE.values()):
        models.extend(listed)
    return models


# ---------------------------------------------------------------------------
# Server route: let the browser fetch the LIVE per-provider model list.
#
# The browser never holds the API keys (they live in env / .env on the ComfyUI
# server), so the client-side JS cannot query Gemini/Grok directly. Instead the
# JS calls this route; the SERVER runs _get_models_for_provider() with the
# resolved credentials when the user presses refresh (_listed_models) and
# otherwise returns the list it remembers.
# ---------------------------------------------------------------------------
try:
    from server import PromptServer
    from aiohttp import web as _aiohttp_web

    @PromptServer.instance.routes.get("/llm_prompt_api/models")
    async def _llm_prompt_api_models_route(request):
        provider = request.query.get("provider", "")
        server_url = request.query.get("server_url", "")
        # refresh=1 (the ↻ on the node face): drop the cached list and, for
        # Gemini, re-check every listed model (~20 tiny calls, < $0.01).
        refresh = request.query.get("refresh") == "1"
        try:
            import asyncio
            models = await asyncio.get_running_loop().run_in_executor(None, _listed_models, provider, server_url, refresh)
        except Exception as exc:  # never 500 the frontend — degrade to fallback
            return _aiohttp_web.json_response(
                {"provider": provider, "models": [], "error": str(exc)}
            )
        hidden = _gemini_hidden_models() if provider == "Gemini" else {}
        return _aiohttp_web.json_response({"provider": provider, "models": models, "hidden": hidden})
    @PromptServer.instance.routes.get("/llm_prompt_api/model_info")
    async def _llm_prompt_api_model_info_route(request):
        import asyncio
        q = request.query
        try:
            info = await asyncio.get_running_loop().run_in_executor(
                None, _model_info, q.get("provider", ""), q.get("model", ""), q.get("server_url", ""),
                q.get("own") == "1", q.get("cache") != "off")
        except Exception as exc:
            info = {"error": str(exc)}
        return _aiohttp_web.json_response(info)
except Exception as _route_exc:  # pragma: no cover — server unavailable at import
    print(f"[Luna-LLMPromptAPI] model-list route not registered: {_route_exc}")


# ---------------------------------------------------------------------------
# Node face data: provider status dots, model badges, the quality cards'
# labels. One source of truth with the run (writer_rules), so a card never
# promises a level the run would not send.
# ---------------------------------------------------------------------------

_STATUS_CACHE: dict[str, tuple[float, dict]] = {}


def _provider_status(provider: str, server_url: str = "") -> dict:
    """{"ok": bool, "text": short state} without spending anything."""
    key = f"{provider}|{server_url}"
    hit = _STATUS_CACHE.get(key)
    if hit and time.time() - hit[0] < 20:
        return hit[1]
    cfg = PROVIDERS.get(provider) or {}
    proto = cfg.get("native_protocol", "")
    if proto == "lmstudio":
        up = bool(_lmstudio_models(server_url or cfg["base_url"], _resolve_api_key(provider)))
        st = {"ok": up, "text": f"server up {_lmstudio_base(server_url).split('//')[-1]}" if up
              else "server not running"}
    elif proto == "strata":
        # No HTTP here: the dots ask every provider on each model change.
        n = len(_strata_profiles())
        if not _strata_cli():
            st = {"ok": False, "text": "strata.cmd not found: set STRATA_CMD"}
        elif not n:
            st = {"ok": False, "text": f"no profiles in {_strata_home()}"}
        else:
            own = _STRATA["profile"] if _strata_own_alive() else ""
            st = {"ok": True, "text": f"serving {own}" if own else f"{n} profile{'s' if n != 1 else ''}"}
    elif proto.endswith("_cli"):
        exe = {"claude_cli": "claude", "codex_cli": "codex", "grok_cli": "grok", "agy_cli": "agy"}[proto]
        try:
            _cli_exe(exe)
            st = {"ok": True, "text": f"{exe} CLI found"}
        except Exception:
            st = {"ok": False, "text": f"{exe} CLI not found"}
    elif provider == "Custom":
        st = {"ok": bool(server_url.strip()), "text": "server_url set" if server_url.strip() else "set server_url"}
    elif cfg.get("needs_auth"):
        ok = bool(_resolve_api_key(provider))
        spec = cfg.get("env_var")
        name = spec[0] if isinstance(spec, list) else spec
        st = {"ok": ok, "text": "key found" if ok else f"no key: set {name}"}
    else:
        st = {"ok": True, "text": ""}
    _STATUS_CACHE[key] = (time.time(), st)
    return st


def _model_info(provider: str, model: str, server_url: str = "", own_sampling: bool = False, keep: bool = True) -> dict:
    """What the node's face shows for a model. `thinking` and `sent` come from writer_rules, as the run's do, so the
    face never promises what the run would not send. own_sampling: automatic is off on the node. keep: its
    cache switch is on."""
    cfg = PROVIDERS.get(provider) or {}
    proto = cfg.get("native_protocol", "")
    name = (model or "").lower()
    badges: list[list[str]] = []
    lm: dict = {}
    m = None
    if proto == "lmstudio":
        m = next((x for x in _lmstudio_models(server_url or cfg["base_url"], _resolve_api_key(provider), wake=True)
                  if x.get("key") == model), None)
        if m:
            caps = m.get("capabilities") or {}
            inst = m.get("loaded_instances") or []
            lm = {"quant": (m.get("quantization") or {}).get("name", ""), "params": m.get("params_string") or "",
                  "arch": m.get("architecture") or "", "size_gb": round((m.get("size_bytes") or 0) / 1e9, 1),
                  "loaded": bool(inst),
                  "loaded_ctx": ((inst[0].get("config") or {}).get("context_length") if inst else None),
                  "reasoning": (caps.get("reasoning") or {}).get("allowed_options") or []}
            if caps.get("vision"):
                badges.append(["vision", ""])
            if lm["reasoning"]:
                badges.append(["reasoning " + " / ".join(lm["reasoning"]), "a"])
    elif proto == "strata":
        badges.append(["reasoning " + " / ".join(rules.thinking(provider, model, profile=_strata_profile_cfg(model)).options), "a"])
        if _strata_own_alive() and _STRATA["profile"] == model:
            badges.append(["loaded", ""])
        badges.append(["local", "b"])
    elif proto == "gemini":
        if "gemma" in name:
            badges += [["vision", ""], ["no thinking control", "off"]]
        elif cfg.get("vertex"):  # no Files API on Vertex: video goes as sampled frames
            badges += [["vision", ""], ["audio", ""], ["thinking levels", "a"]]
        else:
            badges += [["vision", ""], ["video + audio", ""], ["thinking levels", "a"]]
    elif proto == "agy_cli":
        badges += [["vision", ""], *([["audio", ""]] if _api_takes_audio(provider, model) else []), ["subscription", "b"]]
    elif proto.endswith("_cli"):
        badges += [["vision", ""], ["subscription", "b"]]
    elif provider in ("Grok (xAI)", "OpenAI"):
        badges += [["vision", ""], ["reasoning effort", "a"]]
    elif proto == "anthropic":
        badges.append(["vision", ""])
        if rules.thinking(provider, model).options:
            badges.append(["effort", "a"])
        badges.append(["API credit", "b"])

    profile = _strata_profile_cfg(model) if proto == "strata" else None
    reasoning = _lm_reasoning(m) if proto == "lmstudio" else None
    have = rules.thinking(provider, model, profile=profile, reasoning=reasoning)
    chosen = (rules.RECOMMENDED, rules.ON, *rules.LEVELS)
    # The model card's sampling at each level, for the panel's dimmed sliders. Local routes only.
    sampling: dict = {}
    if proto in ("lmstudio", "strata"):
        rec = (m or {}) if proto == "lmstudio" else None
        for c in chosen:
            effort = rules.wire(provider, model, rules.resolve(have, c)[0]).get("reasoning_effort", "default")
            text, pictures = (_auto_sampling(provider, model, effort, server_url, pictures=p, lmstudio_record=rec)
                              for p in (False, True))
            if text:
                sampling[c] = {"text": text, "pictures": pictures}
    card = bool(sampling) or (not own_sampling and rules.takes_sampling(provider)
                              and bool(_auto_sampling(provider, model, "", server_url, lmstudio_record={})))
    sent = {c: rules.sent(provider, model, c, own_sampling=own_sampling, card=card and not own_sampling, profile=profile,
                          reasoning=reasoning, keep=keep) for c in chosen}
    hidden = _gemini_hidden_models() if provider == "Gemini" else {}
    return {"provider": provider, "model": model, "status": _provider_status(provider, server_url),
            "providers": {p: _provider_status(p, server_url if p == provider else "")["ok"] for p in PROVIDERS},
            "badges": badges, "lmstudio": lm, **({"sampling": sampling} if sampling else {}),
            "thinking": {"options": list(have.options), "recommended": have.recommended}, "sent": sent,
            "levels": rules.cards(have, provider),
            "settings": rules.settings(provider, model, profile=profile, reasoning=reasoning),
            "audio": _api_takes_audio(provider, model),
            "hidden_count": len(hidden)}


def _comfyui_root() -> Path:
    """Walk up from this file to find ComfyUI root.

    Expected layout: <ComfyUI>/custom_nodes/Luna-LLM-Tools/llm_prompt_api_node.py
    So __file__.parent (node) .parent (custom_nodes) .parent (ComfyUI) = root.
    """
    return Path(__file__).resolve().parent.parent.parent


def _load_env_file_keys() -> dict[str, str]:
    """Load API keys from .env files. Standard KEY=VALUE per line, # for comments.

    Search order (first match wins per key):
      1. <ComfyUI root>/.env          (PRIMARY — keys live with the install, not the git repo)
      2. <Luna-LLM-Tools node folder>/.env (fallback — only use if you must)

    The node folder is INSIDE the git repo, so don't put your keys there unless
    you've gitignored it. The ComfyUI root is the right location — it's outside
    every custom node's repo, easy to back up, and standard practice.
    """
    keys: dict[str, str] = {}
    candidates = [
        _comfyui_root() / ".env",
        Path(__file__).resolve().parent / ".env",
    ]
    for path in candidates:
        try:
            if not path.is_file():
                continue
            for raw_line in path.read_text(encoding="utf-8").splitlines():
                line = raw_line.strip()
                if not line or line.startswith("#"):
                    continue
                if "=" not in line:
                    continue
                k, v = line.split("=", 1)
                k = k.strip()
                v = v.strip().strip('"').strip("'")
                if k and v and k not in keys:
                    keys[k] = v
        except Exception:
            continue
    return keys


def _resolve_api_key(provider: str, override_key: str = "") -> str | None:
    """Resolve the API key, in priority order:
       1. Process environment variable (os.environ) — checks all accepted names
       2. .env file in the ComfyUI root
       3. .env file in the Luna-LLM-Tools node folder

    The `override_key` parameter exists for backward compatibility but is no
    longer wired to any node widget. Keys are NEVER stored in workflow JSON.
    """
    if override_key and override_key.strip():
        return override_key.strip()
    cfg = PROVIDERS.get(provider, {})
    env_var_spec = cfg.get("env_var")
    if not env_var_spec:
        return None
    # Normalize to list (each provider can accept multiple env var names)
    env_var_names = env_var_spec if isinstance(env_var_spec, list) else [env_var_spec]

    # 2. Process env — try every accepted name
    for name in env_var_names:
        v = os.environ.get(name)
        if v and v.strip():
            return v.strip()

    # 3 + 4. .env file fallback — try every accepted name
    file_keys = _load_env_file_keys()
    for name in env_var_names:
        if name in file_keys and file_keys[name].strip():
            return file_keys[name].strip()
    return None


def _diagnose_env_keys() -> None:
    """Print a one-time diagnostic showing which API key env vars ComfyUI sees.

    Helps users debug why their system env var isn't being picked up — most
    commonly because Easy-Install / embedded python doesn't inherit user-level
    env vars, or the variable was set after Comfy started.
    """
    print("[Luna-LLMPromptAPI] API key environment check:")
    for prov_name, prov_cfg in PROVIDERS.items():
        spec = prov_cfg.get("env_var")
        if not spec:
            continue
        names = spec if isinstance(spec, list) else [spec]
        found = []
        for name in names:
            v = os.environ.get(name)
            if v:
                # Never print any part of a key, only that it is set
                found.append(f"{name}=set")
        # Check .env file too
        file_keys = _load_env_file_keys()
        for name in names:
            if name in file_keys and name not in [f.split("=")[0] for f in found]:
                found.append(f"{name}=set (.env)")
        if found:
            print(f"  {prov_name}: {', '.join(found)}")
        else:
            print(f"  {prov_name}: NOT FOUND in env or .env (tried: {names})")


# Run the diagnostic once at module load
_diagnose_env_keys()


def _resolve_base_url(provider: str, custom_url: str = "") -> str:
    cfg = PROVIDERS.get(provider, {})
    # A provider that needs a key gets that key only at its own address: the Server URL is ignored for it
    # (Registry flag credential-exfiltration; design 2026-12-14 rule 1). Keyed off the flag, not a name list.
    if custom_url and custom_url.strip() and not cfg.get("needs_auth"):
        return custom_url.strip().rstrip("/")
    return str(cfg.get("base_url") or "").rstrip("/")


# ---------------------------------------------------------------------------
# Per-provider request sanitization
# ---------------------------------------------------------------------------

def _limit_reply(provider: str, p: dict) -> None:
    """max_tokens -> max_completion_tokens, with room for the thinking, which counts against it."""
    if "max_tokens" in p:
        effort = _effort_for(provider, str(p.get("model", "")), p.get("reasoning_effort")) or ""
        p["max_completion_tokens"] = rules.reply_limit(provider, str(p.get("model", "")),
                                                       "off" if effort == "none" else effort, p.pop("max_tokens"))


_KEEP_FROM = 4000  # characters, about the 1,024 tokens below which OpenAI keeps nothing


def _keep_the_preset(p: dict, keep: bool = True) -> None:
    """OpenAI from gpt-5.6 on bills 1.25 times the input price for everything it writes to its cache, and left alone it
    writes the whole request, pictures included. Only the preset is ever used again, so only that is marked. keep False
    (the cache switch): nothing is marked, so nothing is written."""
    if rules.cache("OpenAI", str(p.get("model", ""))) != "preset":
        return
    p["prompt_cache_options"] = {"mode": "explicit"}
    if not keep:
        return
    p["messages"] = [
        {**m, "content": [{"type": "text", "text": m["content"], "prompt_cache_breakpoint": {"mode": "explicit"}}]}
        if m.get("role") == "system" and isinstance(m.get("content"), str) and len(m["content"]) >= _KEEP_FROM else m
        for m in p.get("messages") or []]


def _sanitize_payload_for_provider(provider: str, payload: dict, keep: bool = True) -> dict:
    """Strip / rename parameters the provider rejects. keep: the preset may go into OpenAI's cache.

    Returns a NEW dict — does not mutate input.
    """
    p = dict(payload)

    if provider == "Grok (xAI)":
        # Grok rejects llama.cpp-style sampling params
        for k in ("top_k", "min_p", "repetition_penalty", "repeat_penalty"):
            p.pop(k, None)
        # Grok uses max_completion_tokens, not max_tokens
        _limit_reply(provider, p)
        # Grok requires seed to fit in a signed 32-bit int (max 2,147,483,647).
        # ComfyUI's randomize widget uses unsigned 32-bit range (up to 2^32-1),
        # so clamp via modulo to stay within Grok's bounds without losing entropy.
        if "seed" in p:
            seed_val = int(p["seed"])
            if seed_val > 2147483647:
                p["seed"] = seed_val % 2147483647
        _m = str(p.get("model", "")).lower()
        # Live probe 2026-10-04: EVERY current Grok chat model (4.3, 4.5, 4.6,
        # 4.7, 4.20-0309-*) 400s on presence_penalty and frequency_penalty
        # ("Model grok-4.6 does not support parameter presencePenalty."), and
        # 4.3-4.7 also 400 on `stop`. Only 4.20-0309-non-reasoning took `stop`.
        p.pop("presence_penalty", None)
        p.pop("frequency_penalty", None)
        if "grok-4.20" not in _m:
            p.pop("stop", None)
        # reasoning_effort is accepted by grok-4.3 / 4.5 / 4.6 / 4.7 /
        # 4.20-multi-agent (4.3 and 4.7 verified live 2026-10-04). The 4.20
        # reasoning/non-reasoning pair 400s on it, so drop it there. "xhigh" is
        # verified on 4.6 and 4.7; 4.5 treats it as "high", so send "high".
        if "reasoning_effort" in p:
            # "none" exists only on 4.3 — elsewhere "low" is the floor (4.7:
            # "This model does not support `reasoning_effort` value `none`.").
            # Clamp instead of 400.
            # The rules live in _grok_effort (shared with luna_writer_api).
            effort = _grok_effort(_m, p["reasoning_effort"])
            if effort:
                p["reasoning_effort"] = effort
            else:
                p.pop("reasoning_effort")

    elif provider == "OpenAI":
        # Every rule below was established by live probe against gpt-5.6-luna /
        # -terra / -sol on 2026-08-31, NOT from documentation — OpenAI does not
        # document the reasoning/sampling interaction at all. See STATUS.md.
        #
        # Unknown to the OpenAI schema at any effort ("Unknown parameter").
        for k in ("top_k", "min_p", "repetition_penalty", "repeat_penalty"):
            p.pop(k, None)
        # "'stop' is not supported with this model" — at every effort level.
        p.pop("stop", None)
        # "'max_tokens' is not supported with this model. Use
        # 'max_completion_tokens' instead."
        _limit_reply(provider, p)
        _m = str(p.get("model", "")).lower()
        _keep_the_preset(p, keep)
        # GPT-6 (probed 2026-10-04): gpt-6-sol and gpt-6-luna follow the 5.6
        # rules below. gpt-6-astra and gpt-6.1-sol have NO "none" effort —
        # "Supported values are: 'low', 'medium', 'high', and 'xhigh'." —
        # so clamp to "low"; sampling is then stripped by the rule below.
        # The rule lives in _openai_effort (shared with luna_writer_api).
        if p.get("reasoning_effort") == "none" and _openai_effort(_m, "none") == "low":
            p["reasoning_effort"] = "low"
        # gpt-6-luna returns HTTP 500 (server_error, repeatable, 3/3) whenever
        # presence_penalty or frequency_penalty is sent. gpt-6-sol accepts them.
        if _m.startswith("gpt-6-luna"):
            p.pop("presence_penalty", None)
            p.pop("frequency_penalty", None)
        # THE non-obvious one: temperature / top_p / presence_penalty /
        # frequency_penalty are accepted ONLY at reasoning_effort="none".
        # At low/medium/high/xhigh all four hard-400. Verified behaviourally
        # too — at "none", temperature really does change the output
        # (temp 0.0 -> 1 unique of 4 runs; temp 2.0 -> 4 unique of 4).
        # Same rule re-verified on gpt-6-sol / -luna / -astra / 6.1-sol.
        _effort = str(p.get("reasoning_effort", "")).lower()
        if _effort and _effort != "none":
            for k in ("temperature", "top_p", "presence_penalty", "frequency_penalty"):
                p.pop(k, None)
        # json_object mode requires the literal word "json" somewhere in the
        # messages or OpenAI 400s. Drop the format rather than fail the run;
        # the preset's own instructions still ask for JSON.
        if isinstance(p.get("response_format"), dict) and \
                p["response_format"].get("type") == "json_object":
            _blob = json.dumps(p.get("messages", [])).lower()
            if "json" not in _blob:
                p.pop("response_format")
                print("[Luna-LLMPromptAPI] OpenAI: dropped response_format=json_object "
                      "(the API requires the word 'json' in the messages).")

    elif provider == "Gemini":
        # Gemini is handled by the NATIVE API path (_send_gemini_native), not
        # this OpenAI-compat path. If we ever end up here for Gemini, strip
        # everything the compat endpoint rejects.
        p.pop("seed", None)
        p.pop("extra_body", None)
        p.pop("reasoning_effort", None)
        p.pop("top_k", None)
        p.pop("min_p", None)
        p.pop("repetition_penalty", None)
        p.pop("repeat_penalty", None)

    elif provider == "Custom":
        # Unknown server — be conservative, send everything
        pass

    elif provider == "Strata":
        # Every sampling value goes out, a 0 or a 1.0 included (the user, 2026-12-12): a value left out gets Strata's
        # own default (min_p 0 never reached it in the 2026-12-12 check, so its ~0.05 applied). Strata reads
        # repetition_penalty. Only seed 0 (= no seed) is left out.
        if "repeat_penalty" in p:
            p["repetition_penalty"] = p.pop("repeat_penalty")
        if "seed" in p and p["seed"] == 0:
            p.pop("seed")
        return p

    # Drop zero/no-op params to keep the request clean
    for k in ("top_k", "min_p"):
        if k in p and (p[k] == 0 or p[k] == 0.0):
            p.pop(k)
    if "repetition_penalty" in p and abs(p["repetition_penalty"] - 1.0) < 1e-6:
        p.pop("repetition_penalty")
    if "repeat_penalty" in p and abs(p["repeat_penalty"] - 1.0) < 1e-6:
        p.pop("repeat_penalty")
    if "presence_penalty" in p and abs(p["presence_penalty"]) < 1e-6:
        p.pop("presence_penalty")
    if "frequency_penalty" in p and abs(p["frequency_penalty"]) < 1e-6:
        p.pop("frequency_penalty")
    if "seed" in p and p["seed"] == 0:
        p.pop("seed")

    return p


# ---------------------------------------------------------------------------
# Gemini-specific helpers
# ---------------------------------------------------------------------------

# Hardcoded safety: BLOCK_NONE for all categories. Gemini's hard server-side
# filter catches truly forbidden content regardless of this setting; everything
# else should be unblocked for creative prompt-generation work.
_GEMINI_SAFETY_BLOCK_NONE = [
    {"category": "HARM_CATEGORY_HARASSMENT", "threshold": "BLOCK_NONE"},
    {"category": "HARM_CATEGORY_HATE_SPEECH", "threshold": "BLOCK_NONE"},
    {"category": "HARM_CATEGORY_SEXUALLY_EXPLICIT", "threshold": "BLOCK_NONE"},
    {"category": "HARM_CATEGORY_DANGEROUS_CONTENT", "threshold": "BLOCK_NONE"},
]


# _apply_gemini_extras() removed — was for the broken OpenAI-compat extra_body
# approach. Gemini now uses the native API path directly via _send_gemini_native.


# ---------------------------------------------------------------------------
# Native Gemini chat completion
# ---------------------------------------------------------------------------
# The OpenAI-compat layer rejects `seed`, `extra_body`, and silently drops
# Gemini-specific config. The native API supports everything we want.

def _convert_messages_to_gemini(messages: list[dict]) -> tuple[dict | None, list[dict]]:
    """Convert OpenAI-style messages to Gemini native format.

    Returns (system_instruction, contents) where:
      - system_instruction is {"parts": [{"text": "..."}]} or None
      - contents is list of {"role": "user"|"model", "parts": [...]}.

    Handles multimodal user content (text + image_url) by converting image_url
    data URIs to Gemini's inline_data blocks.
    """
    import base64

    system_text = None
    contents = []
    for msg in messages:
        role = msg.get("role")
        content = msg.get("content")
        if role == "system":
            if isinstance(content, str) and content:
                system_text = content
            continue
        # User / assistant messages
        gemini_role = "model" if role == "assistant" else "user"
        parts: list[dict] = []
        if isinstance(content, str):
            if content:
                parts.append({"text": content})
        elif isinstance(content, list):
            for block in content:
                if not isinstance(block, dict):
                    continue
                t = block.get("type")
                if t == "text":
                    text = block.get("text", "")
                    if text:
                        parts.append({"text": text})
                elif t == "image_url":
                    url = block.get("image_url", {}).get("url", "")
                    # Expect data URI: data:image/png;base64,XXXX
                    if url.startswith("data:"):
                        try:
                            header, b64 = url.split(",", 1)
                            mime = header.split(";")[0].replace("data:", "")
                            parts.append({
                                "inline_data": {
                                    "mime_type": mime or "image/png",
                                    "data": b64,
                                }
                            })
                        except Exception:
                            pass
        if parts:
            contents.append({"role": gemini_role, "parts": parts})

    system_instruction = {"parts": [{"text": system_text}]} if system_text else None
    return system_instruction, contents


_GOOGLE_UPLOAD_SECONDS = 900.0  # for a video to go up and be read by Google, before the model is asked


def _is_late(e: BaseException) -> bool:
    """Nothing arrived in time, whatever the HTTP library in use calls it."""
    return isinstance(e, TimeoutError) or type(e).__name__ in ("ReadTimeout", "ConnectTimeout", "TimeoutException",
                                                                 "APITimeoutError")


def _read_google_stream(chunks) -> dict:
    """The pieces of one Gemini answer put together: text, thoughts, finish, model version and the last usage figures."""
    out: dict[str, Any] = {"text": "", "thoughts": "", "finish": "", "version": None, "usage": None}
    for chunk in chunks:
        out["version"] = getattr(chunk, "model_version", None) or out["version"]
        out["usage"] = getattr(chunk, "usage_metadata", None) or out["usage"]
        for cand in (getattr(chunk, "candidates", None) or [])[:1]:
            for part in (getattr(cand.content, "parts", None) or []) if cand.content else []:
                if getattr(part, "text", None):
                    out["thoughts" if getattr(part, "thought", False) else "text"] += part.text
            finish = str(getattr(cand, "finish_reason", None) or "")
            out["finish"] = finish.replace("FinishReason.", "").lower() or out["finish"]
    return out


def _send_gemini_native(
    base_url: str,  # unused — SDK handles endpoints
    api_key: str,
    model: str,
    messages: list[dict],
    sampling: dict,
    output_format: str,
    stop_sequences: list[str],
    thinking_budget: int,
    thinking_level: str,
    timeout: float,
    video=None,
    video_fps: float = 2.0,
    include_thoughts: bool = False,
    audio: list[bytes] | None = None,
    vertex: bool = False,
) -> str:
    """Send a chat request via google-genai SDK.

    Mirrors Luna Core / Comfy Pilot's gemini.py pattern. The SDK handles
    endpoints, message format conversion, retries, and protocol versioning.
    """
    try:
        from google import genai
        from google.genai import types
    except ImportError as e:
        raise RuntimeError(
            "google-genai SDK not installed. Run:\n"
            "    pip install google-genai\n"
            f"(import error: {e})"
        ) from None

    if not api_key:
        raise RuntimeError("Gemini (Vertex) requires an API key — set VERTEX_API_KEY in env or .env" if vertex
                           else "Gemini requires an API key — set GEMINI_API_KEY in env or .env")
    if not model or model.startswith("<"):
        raise RuntimeError(f"Invalid model: {model!r}.")
    if vertex and video is not None:  # _video_route sends frames instead; this is the last guard
        raise RuntimeError("Gemini (Vertex) has no Files API: send the video as sampled_frames.")

    # Vertex: the SDK's express client, key only (project + key together is refused by the SDK).
    # The timeout is from one piece of the answer to the next. The SDK would also tell Google to give up after it, which is
    # for the whole answer: the header says an hour instead.
    client = genai.Client(api_key=api_key, vertexai=True if vertex else None,
                          http_options=types.HttpOptions(timeout=int(timeout * 1000), headers={"X-Server-Timeout": "3600"}))

    # Convert messages: extract system, convert user content (including images)
    system_text = None
    contents = []
    for msg in messages:
        role = msg.get("role")
        content = msg.get("content")
        if role == "system":
            if isinstance(content, str) and content:
                system_text = content
            continue
        gemini_role = "model" if role == "assistant" else "user"
        parts: list = []
        if isinstance(content, str):
            if content:
                parts.append(types.Part(text=content))
        elif isinstance(content, list):
            import base64
            for block in content:
                if not isinstance(block, dict):
                    continue
                t = block.get("type")
                if t == "text":
                    text = block.get("text", "")
                    if text:
                        parts.append(types.Part(text=text))
                elif t == "image_url":
                    url = block.get("image_url", {}).get("url", "")
                    if url.startswith("data:"):
                        try:
                            header, b64 = url.split(",", 1)
                            mime = header.split(";")[0].replace("data:", "") or "image/png"
                            parts.append(types.Part(inline_data=types.Blob(
                                mime_type=mime,
                                data=base64.b64decode(b64),
                            )))
                        except Exception:
                            pass
        if parts:
            contents.append(types.Content(role=gemini_role, parts=parts))

    # Audio clips (WAV) ride inline with the user turn. TESTED 2026-10-12:
    # gemini-3.8-flash quoted a spoken test sentence exactly. A (label, WAV) entry
    # (a `refs` sound) goes right after a text part with its label.
    for clip in audio or []:
        label = None
        if isinstance(clip, (list, tuple)):
            label, clip = clip
        new = ([types.Part(text=label)] if label else []) + [
            types.Part(inline_data=types.Blob(mime_type="audio/wav", data=clip))]
        if contents and contents[-1].role == "user":
            contents[-1].parts.extend(new)
        else:
            contents.append(types.Content(role="user", parts=new))

    # Build the SDK config — match Luna Core's simple pattern
    config_kwargs: dict[str, Any] = {}
    if system_text:
        config_kwargs["system_instruction"] = system_text
    if "temperature" in sampling:
        config_kwargs["temperature"] = float(sampling["temperature"])
    if "top_p" in sampling:
        config_kwargs["top_p"] = float(sampling["top_p"])
    if sampling.get("top_k", 0):
        config_kwargs["top_k"] = int(sampling["top_k"])
    if sampling.get("max_tokens"):  # the answer and its room for the thinking (rules.reply_limit)
        config_kwargs["max_output_tokens"] = int(sampling["max_tokens"])
    if stop_sequences:
        config_kwargs["stop_sequences"] = list(stop_sequences)
    if output_format == "json":
        config_kwargs["response_mime_type"] = "application/json"
    # Thinking control. On Gemini 3 Pro the API uses thinking_level (low/medium/
    # high) instead of a token budget; the two are mutually exclusive. When a
    # level is set AND the model is a Gen-3 Pro, send the level; otherwise fall
    # back to the token budget (0 = disabled, recommended for prompt gen).
    # The split is by MAJOR FAMILY, not by Pro/Flash tier. Probed against the
    # live API 2026-08-05:
    #
    #   model                    budget=0   level=low   omitted
    #   gemini-3.6-flash         400        OK          OK
    #   gemini-3.5-flash         OK         OK          OK
    #   gemini-3.5-flash-lite    400        OK          OK
    #   gemini-3.1-pro-preview   400        OK          OK
    #   gemini-3-flash-preview   OK         OK          OK
    #   gemini-2.5-flash         OK         400         OK
    #
    # So: every Gemini 3 accepts thinking_level and several reject
    # thinking_budget; 2.5 is the reverse. Do NOT narrow this back to a
    # "pro" check — that was the bug, and it made gemini-3.6-flash fail with
    # HTTP 400 INVALID_ARGUMENT on every call.
    # Gemma is served by the same key and endpoint but has no thinking config at
    # all — sending either field is a 400. Must be checked before the Gemini
    # branches, because a Gemma name matches neither and would fall through to
    # thinking_budget below.
    _is_gemma = "gemma" in model.lower()
    # The rolling `-latest` aliases resolve to Gen-3 models now
    # (2026-10-04: flash-latest -> 3.8-flash, pro-latest -> 3.1-pro-preview,
    # flash-lite-latest -> 3.5-flash-lite). pro-latest and flash-lite-latest
    # 400 on thinkingBudget=0 ("Budget 0 is invalid. This model only works in
    # thinking mode.") and all three accept thinking_level, so route them as Gen-3.
    _is_gen3 = _gemini_is_gen3(model)
    if _is_gemma or (_is_gen3 and thinking_level == "default"):  # default: Google's own level applies
        pass
    elif _is_gen3:
        # No true "off" on Gen-3; "low" is the nearest to disabled.
        _level = thinking_level if (thinking_level and thinking_level != "None") else "low"
        _level = _gemini_thinking_level(model, _level) or _level  # xhigh only where the model has it
        try:
            think = {"thinking_level": _level}
            if include_thoughts:
                think["include_thoughts"] = True
            config_kwargs["thinking_config"] = types.ThinkingConfig(**think)
        except Exception:
            # SDK too old for thinking_level — omit the config entirely, which
            # every model accepts, rather than sending a budget it may reject.
            pass
    elif thinking_budget >= 0:
        config_kwargs["thinking_config"] = types.ThinkingConfig(
            thinking_budget=int(thinking_budget),
        )
    # Hardcoded BLOCK_NONE for all four configurable safety categories
    config_kwargs["safety_settings"] = [
        types.SafetySetting(
            category="HARM_CATEGORY_HARASSMENT", threshold="BLOCK_NONE"
        ),
        types.SafetySetting(
            category="HARM_CATEGORY_HATE_SPEECH", threshold="BLOCK_NONE"
        ),
        types.SafetySetting(
            category="HARM_CATEGORY_SEXUALLY_EXPLICIT", threshold="BLOCK_NONE"
        ),
        types.SafetySetting(
            category="HARM_CATEGORY_DANGEROUS_CONTENT", threshold="BLOCK_NONE"
        ),
    ]

    start = time.perf_counter()
    try:
        media = (gemini_video_part(client, types, video, video_fps, _GOOGLE_UPLOAD_SECONDS)
                 if video is not None else nullcontext(None))
        with media as video_part:
            if video_part is not None:
                if contents and contents[-1].role == "user":
                    contents[-1].parts.append(video_part)
                else:
                    contents.append(types.Content(role="user", parts=[video_part]))
            try:
                reply = _read_google_stream(client.models.generate_content_stream(
                    model=model, contents=contents, config=types.GenerateContentConfig(**config_kwargs)))
            except Exception as e:
                # The Fast level asks for "minimal", which 3.8-flash and
                # 3.1-pro reject (live 2026-10-12): retry once at "low".
                if "MINIMAL is not supported" not in str(e):
                    raise
                print(f"[Luna-LLMPromptAPI] {model} has no thinking_level minimal; using low.")
                _GEMINI_NO_MINIMAL.add(model.lower())
                _note_run(level="low")
                tc = config_kwargs["thinking_config"]
                config_kwargs["thinking_config"] = types.ThinkingConfig(
                    thinking_level="low", include_thoughts=tc.include_thoughts)
                reply = _read_google_stream(client.models.generate_content_stream(
                    model=model, contents=contents, config=types.GenerateContentConfig(**config_kwargs)))
    except Exception as e:
        if _is_late(e):
            raise _late("Gemini (Vertex)" if vertex else "Gemini", timeout) from None
        # SDK exception messages are usually descriptive enough
        raise RuntimeError(f"Gemini SDK error: {e}") from None
    finally:
        client.close()
    elapsed = max(time.perf_counter() - start, 1e-6)

    # Thought parts (include_thoughts) go to the run stats, never into the prompt.
    result_text = reply["text"]
    served = _reported_id(reply["version"])
    _note_run(seconds=round(elapsed, 2), served=served, finish=reply["finish"], reasoning=reply["thoughts"].strip())
    _note_served_model(model, served)

    # Log usage like Luna Core does
    try:
        usage = reply["usage"]
        pt = getattr(usage, "prompt_token_count", None)
        ct = getattr(usage, "candidates_token_count", None)
        cached = getattr(usage, "cached_content_token_count", None) or 0
        tt = getattr(usage, "thoughts_token_count", None) or 0
        cache_note = f", cached={cached}" if cached else ""
        think_note = f", thoughts={tt}" if tt else ""
        _note_run(tokens_in=pt, tokens_out=ct, tokens_cached=cached if usage is not None else None, reasoning_tokens=tt or None)
        print(
            f"[Luna-LLMPromptAPI] Gemini | {model} | "
            f"prompt={pt}, completion={ct}{cache_note}{think_note}, "
            f"time={elapsed:.2f}s"
        )
    except Exception:
        print(f"[Luna-LLMPromptAPI] Gemini | {model} | time={elapsed:.2f}s")

    return result_text.strip()


# ---------------------------------------------------------------------------
# HTTP chat completion (OpenAI-compatible — LM Studio, Grok, Custom)
# ---------------------------------------------------------------------------

def _late(provider: str, seconds: float) -> RuntimeError:
    """Nothing arrived for the time the user allows. The request is never sent again: the maker may still be writing, and
    would bill both."""
    level = (_run_stats().get("sent") or {}).get("thinking") or "not set"
    return RuntimeError(f"{provider} sent nothing for {seconds:g} s (thinking: {level}), so the node stopped. It may still "
                        "bill the request, which was not sent again. Choose less thinking, or raise Timeout in the settings.")


def _is_stream(resp) -> bool:
    headers = getattr(resp, "headers", None)
    return headers is not None and "event-stream" in str(headers.get("Content-Type") or "").lower()


def _sse(resp):
    """The `data:` texts of a server-sent event stream. Every line that arrives, a comment too, is a sign of life: the
    connection's timeout counts from one read to the next."""
    for raw in resp:
        line = raw.decode("utf-8", errors="replace").strip()
        if line.startswith("data:"):
            yield line[5:].strip()


def _read_chat_stream(resp, url: str) -> dict:
    """An OpenAI-style stream, put together to the shape of a whole reply."""
    data: dict[str, Any] = {}
    said: list[str] = []
    thought: list[str] = []
    finish, done = "", False
    for text in _sse(resp):
        if text == "[DONE]":
            done = True
            break
        try:
            piece = json.loads(text)
        except json.JSONDecodeError:
            continue
        if not isinstance(piece, dict):
            continue
        if piece.get("error"):
            return piece
        for key in ("model", "usage", "timings"):
            if piece.get(key):
                data[key] = piece[key]
        first = (piece.get("choices") or [None])[0] or {}
        delta = first.get("delta") or {}
        said.append(delta.get("content") or "")
        thought.append(delta.get("reasoning_content") or delta.get("reasoning") or "")
        finish = first.get("finish_reason") or finish
    if not (done or finish):
        raise RuntimeError(f"The answer from {url} broke off in the middle.")
    data["choices"] = [{"message": {"content": "".join(said), "reasoning_content": "".join(thought)}, "finish_reason": finish}]
    return data


def _send_chat_completion(
    provider: str,
    base_url: str,
    api_key: str | None,
    model: str,
    messages: list[dict],
    sampling: dict,
    output_format: str,
    stop_sequences: list[str],
    timeout: float,
    extra_body: dict | None = None,
    response_format_override: dict | None = None,
    reasoning_effort: str = "default",
    keep: bool = True,
) -> str:
    """POST to /v1/chat/completions with per-provider sanitization + retry.

    sampling dict can contain: temperature, top_p, top_k, presence_penalty,
    frequency_penalty, max_tokens, seed. (min_p / repetition_penalty were
    dropped 2026-08-31 — every cloud provider rejects them; they live on in
    the local GGUF node where they do real work.)

    response_format_override: if set, used as-is for response_format (e.g. a
    json_schema dict). Takes priority over the output_format-derived default.
    """
    if not base_url:
        raise RuntimeError("Empty server URL. Set a provider or fill in server_url.")
    if not model or model.startswith("<"):
        raise RuntimeError(f"Invalid model: {model!r}. Pick a real model from the dropdown.")

    url = base_url.rstrip("/") + "/chat/completions"

    payload: dict[str, Any] = {
        "model": model,
        "messages": messages,
    }
    payload.update(sampling)

    if stop_sequences:
        payload["stop"] = stop_sequences

    if response_format_override:
        payload["response_format"] = response_format_override
    elif output_format == "json":
        # Forced JSON at the API level — more reliable than instructions
        payload["response_format"] = {"type": "json_object"}

    if reasoning_effort and reasoning_effort != "default":
        # Gated per-model inside _sanitize_payload_for_provider(); set it here so
        # the sanitizer is the single place that knows which models accept it.
        payload["reasoning_effort"] = reasoning_effort

    if extra_body:
        # The OpenAI SDK flattens extra_body into the top-level request body; it
        # does NOT send a literal "extra_body" field. Since this node POSTs raw
        # JSON (not via the SDK), we replicate that flattening here so params like
        # chat_template_kwargs land at the top level where LM Studio reads them.
        for k, v in extra_body.items():
            payload[k] = v

    # Per-provider sanitization
    payload = _sanitize_payload_for_provider(provider, payload, keep)
    # The answer comes while it is written, so the timeout counts the seconds without a sign of life.
    payload["stream"] = True
    payload["stream_options"] = {"include_usage": True}

    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    if provider == "Grok (xAI)" and messages and messages[0].get("role") == "system":
        # xAI keeps prompts by itself; one ID per preset leads its requests to the server that has it.
        digest = hashlib.sha256(str(messages[0].get("content")).encode("utf-8")).hexdigest()
        headers["x-grok-conv-id"] = str(uuid.UUID(digest[:32]))

    # Retry once on transient failures (429 rate limit, 503 overloaded)
    busy = False
    while True:
        req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"), method="POST")
        for k, v in headers.items():
            req.add_header(k, v)

        start = time.perf_counter()
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                if _is_stream(resp):
                    data, raw = _read_chat_stream(resp, url), ""
                else:
                    data, raw = None, resp.read().decode("utf-8")
            elapsed = max(time.perf_counter() - start, 1e-6)
            break  # success
        except urllib.error.HTTPError as e:
            if e.code in (429, 503) and not busy:
                print(f"[Luna-LLMPromptAPI] HTTP {e.code} on attempt 1, retrying in 1.5s...")
                time.sleep(1.5)
                busy = True
                continue
            if provider == "Custom" and e.code in (400, 422) and "stream" in payload:
                # An unknown server that cannot send its answer in pieces: ask for it whole.
                print(f"[Luna-LLMPromptAPI] HTTP {e.code} from {url}; asking again without streaming.")
                payload.pop("stream")
                payload.pop("stream_options")
                continue
            try:
                err_body = e.read().decode("utf-8", errors="replace")
            except Exception:
                err_body = ""
            raise RuntimeError(
                f"HTTP {e.code} from {url}: {err_body[:500] or e.reason}"
            ) from None
        except urllib.error.URLError as e:
            raise RuntimeError(f"Cannot reach {url}: {e.reason}") from None
        except TimeoutError:
            raise _late(provider, timeout) from None
        except (OSError, http.client.HTTPException) as e:
            raise RuntimeError(f"Connection to {url} lost: {e!r}") from None

    if data is None:
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            raise RuntimeError(f"Non-JSON response from {url}: {raw[:500]}") from None

    if not isinstance(data, dict):
        raise RuntimeError(f"Unexpected response shape from {url}: {raw[:500]}")

    err = data.get("error")
    if err:
        raise RuntimeError(f"API error: {err.get('message', err) if isinstance(err, dict) else err}")

    choices = data.get("choices")
    if not isinstance(choices, list) or not choices:
        raise RuntimeError(f"No choices in response: {raw[:500]}")

    first = choices[0] or {}
    msg = first.get("message") or {}
    content = msg.get("content", "")

    if isinstance(content, list):
        parts = []
        for block in content:
            if isinstance(block, dict):
                t = block.get("text")
                if isinstance(t, str):
                    parts.append(t)
        content = "".join(parts)

    usage = data.get("usage") or {}
    pt = usage.get("prompt_tokens")
    ct = usage.get("completion_tokens")
    details = usage.get("completion_tokens_details")
    thought = details.get("reasoning_tokens") if isinstance(details, dict) else None
    think_note = (f", reasoning={thought} (effort={payload.get('reasoning_effort', 'model default')})"
                  if thought is not None else "")
    cached = usage.get("prompt_tokens_details", {}).get("cached_tokens") if isinstance(usage.get("prompt_tokens_details"), dict) else None
    cache_note = f", cached={cached}" if cached else ""
    print(
        f"[Luna-LLMPromptAPI] {provider} | {model} | "
        f"prompt={pt}, completion={ct}{cache_note}{think_note}, time={elapsed:.2f}s"
    )
    reasoning = msg.get("reasoning_content") or msg.get("reasoning") or ""
    # Speed, for local servers only (Strata, Custom): the server's own generation rate when it reports one
    # (llama.cpp-style "timings"), else the tokens written over the whole request, prompt reading included, as
    # Luna-LLMPrompt counts it. Cloud APIs count thinking differently (xAI leaves it out of completion_tokens), so
    # a rate from their usage would mislead; none is shown for them.
    timings = data.get("timings") if isinstance(data.get("timings"), dict) else {}
    tok_s = timings.get("predicted_per_second")
    if not tok_s and provider in ("Strata", "Custom") and isinstance(ct, int) and ct > 0 and elapsed > 0:
        tok_s = ct / elapsed
    _note_run(seconds=round(elapsed, 2), tokens_in=pt, tokens_out=ct, tokens_cached=cached, served=data.get("model"),
              tok_s=round(float(tok_s), 1) if tok_s else None,
              finish=str(first.get("finish_reason") or ""),
              reasoning_tokens=thought,
              reasoning=reasoning.strip() if isinstance(reasoning, str) else "")

    return str(content or "").strip()


# ---------------------------------------------------------------------------
# The Anthropic API (official SDK, Messages API)
# ---------------------------------------------------------------------------

def _anthropic_client(api_key: str, base_url: str = "", timeout: float = 120.0, max_retries: int = 2):
    """An anthropic.Anthropic client on this key. The SDK is imported here, so the module loads without it."""
    try:
        import anthropic
    except ImportError:
        raise RuntimeError("The Anthropic provider needs the `anthropic` package in ComfyUI's Python "
                           "(pip install anthropic, see requirements.txt).") from None
    kwargs: dict[str, Any] = {"api_key": api_key, "timeout": float(timeout), "max_retries": int(max_retries)}
    if base_url and base_url.rstrip("/") != PROVIDERS["Anthropic"]["base_url"]:
        kwargs["base_url"] = base_url.rstrip("/")
    return anthropic.Anthropic(**kwargs)


def _anthropic_messages(messages: list[dict], cache_system: bool = False) -> tuple[Any, list[dict]]:
    """OpenAI-style messages (as write_prompt_api builds them) -> (system, Anthropic messages).

    Text and image parts keep their order, so each refs label stays right before its picture.
    system is a string, or one text block with cache_control when cache_system is set; None when empty.
    """
    system_parts: list[str] = []
    out: list[dict] = []
    for m in messages:
        role, content = m.get("role"), m.get("content")
        if role == "system":
            if isinstance(content, str) and content:
                system_parts.append(content)
            continue
        if isinstance(content, str):
            blocks = [{"type": "text", "text": content}]
        else:
            blocks = []
            for part in content or []:
                kind = part.get("type")
                if kind == "text" and part.get("text"):
                    blocks.append({"type": "text", "text": part["text"]})
                elif kind == "image_url":
                    url = (part.get("image_url") or {}).get("url", "")
                    head, _, data = url.partition(",")
                    if data:
                        media = head[5:].split(";")[0] if head.startswith("data:") else "image/png"
                        blocks.append({"type": "image",
                                       "source": {"type": "base64", "media_type": media or "image/png", "data": data}})
        if blocks:
            out.append({"role": "assistant" if role == "assistant" else "user", "content": blocks})
    system_text = "\n\n".join(system_parts)
    if not system_text:
        return None, out
    if cache_system:
        return [{"type": "text", "text": system_text, "cache_control": {"type": "ephemeral"}}], out
    return system_text, out


def _anthropic_request(model: str, messages: list[dict], max_tokens: int, stop_sequences: list[str],
                       reasoning_effort: str, enable_caching: bool) -> dict:
    """The keyword arguments for client.beta.messages.stream(): no sampling (current Claude models reject
    temperature / top_p / top_k), effort and adaptive thinking where the model takes them, refusal fallbacks
    where the API offers them."""
    m = (model or "").lower()
    system, msgs = _anthropic_messages(messages, cache_system=enable_caching)
    effort = _anthropic_effort(m, reasoning_effort)
    off = effort == "none"
    if off:  # thinking is switched off by its own field; the effort still rules the answer
        effort = rules.thinking("Anthropic", m).recommended
    tokens = rules.reply_limit("Anthropic", m, effort or "", int(max_tokens))
    req: dict[str, Any] = {"model": model, "max_tokens": tokens, "messages": msgs}
    if system is not None:
        req["system"] = system
    if stop_sequences:
        req["stop_sequences"] = list(stop_sequences)
    if _ANTHROPIC_ADAPTIVE_RE.match(m):
        # Thinking runs on these models anyway; "summarized" makes it readable for the node face.
        req["thinking"] = {"type": "disabled"} if off else {"type": "adaptive", "display": "summarized"}
    if effort:
        req["output_config"] = {"effort": effort}
    if _ANTHROPIC_FALLBACK_RE.match(m):
        # A declined request is re-run on a model the API picks by refusal category, in the same call.
        req["betas"] = [_ANTHROPIC_FALLBACK_BETA]
        req["fallbacks"] = "default"
    return req


def _send_anthropic(base_url: str, api_key: str, model: str, messages: list[dict], max_tokens: int,
                    stop_sequences: list[str], timeout: float, reasoning_effort: str = "low",
                    enable_caching: bool = False) -> str:
    """One Messages API call through the official SDK, streamed (long prompts and high max_tokens stay clear
    of the SDK's non-streaming limit). Returns the text; figures go to _note_run."""
    if not model or model.startswith("<"):
        raise RuntimeError(f"Invalid model: {model!r}. Pick a real model from the dropdown.")
    req = _anthropic_request(model, messages, max_tokens, stop_sequences, reasoning_effort, enable_caching)
    effort = (req.get("output_config") or {}).get("effort")
    # The SDK would also send a request again that ran out of time, and Anthropic would bill both. A busy API is
    # asked again here.
    client = _anthropic_client(api_key, base_url, timeout=timeout, max_retries=0)  # a clear error without the SDK
    import anthropic
    start = time.perf_counter()
    try:
        for attempt in range(3):
            try:
                with client.beta.messages.stream(**req) as stream:
                    msg = stream.get_final_message()
                break
            except anthropic.APIStatusError as e:
                if attempt == 2 or not (e.status_code == 429 or e.status_code >= 500):
                    raise
                print(f"[Luna-LLMPromptAPI] Anthropic is busy ({e.status_code}), asking again...")
                time.sleep(2.0 * (attempt + 1))
    except anthropic.AuthenticationError:
        raise RuntimeError("Anthropic rejected the API key (401): check ANTHROPIC_API_KEY.") from None
    except anthropic.PermissionDeniedError as e:
        raise RuntimeError(f"Anthropic: the key may not use {model} (403): {e.message}") from None
    except anthropic.NotFoundError as e:
        raise RuntimeError(f"Anthropic: model {model!r} not found (404): {e.message}") from None
    except anthropic.RateLimitError as e:
        raise RuntimeError(f"Anthropic rate limit or credit limit (429): {e.message}") from None
    except anthropic.BadRequestError as e:
        raise RuntimeError(f"Anthropic refused the request (400): {e.message}") from None
    except anthropic.APIStatusError as e:
        raise RuntimeError(f"Anthropic API error {e.status_code}: {e.message}") from None
    except anthropic.APITimeoutError:
        raise _late("Anthropic", timeout) from None
    except anthropic.APIConnectionError as e:
        raise RuntimeError(f"Cannot reach the Anthropic API: {e}") from None
    except Exception as e:  # a connection dropped mid-stream comes up as the HTTP library's own error
        if _is_late(e):
            raise _late("Anthropic", timeout) from None
        raise RuntimeError(f"The Anthropic stream failed: {type(e).__name__}: {e}") from None
    elapsed = max(time.perf_counter() - start, 1e-6)

    texts, thoughts = [], []
    for block in msg.content or []:
        kind = getattr(block, "type", "")
        if kind == "text":
            texts.append(block.text)
        elif kind == "thinking" and getattr(block, "thinking", ""):
            thoughts.append(block.thinking)
        elif kind == "fallback":
            # What came before belongs to the model that declined: keep only what follows the switch.
            texts.clear()
            thoughts.clear()
            print(f"[Luna-LLMPromptAPI] Anthropic: {block.from_.model} declined; {block.to.model} answered.")
    stop = str(msg.stop_reason or "")
    if stop == "refusal":
        details = getattr(msg, "stop_details", None)
        cat = getattr(details, "category", None) or "unspecified"
        why = getattr(details, "explanation", None) or ""
        raise RuntimeError(f"Anthropic declined the request (refusal, category {cat})" + (f": {why}" if why else "."))
    if stop == "max_tokens":
        print(f"[Luna-LLMPromptAPI] Anthropic stopped at max_tokens={req['max_tokens']} (thinking included); "
              "the reply may be cut off.")
    u = msg.usage
    cache_read = getattr(u, "cache_read_input_tokens", None) or 0
    cache_write = getattr(u, "cache_creation_input_tokens", None) or 0
    tokens_in = (u.input_tokens or 0) + cache_read + cache_write
    cache_note = f", cache read={cache_read}, cache write={cache_write}" if (cache_read or cache_write) else ""
    served = getattr(msg, "model", None)
    print(f"[Luna-LLMPromptAPI] Anthropic | {served or 'model not reported'} | effort={effort or 'model default'} | "
          f"input={tokens_in}, output={u.output_tokens}{cache_note}, stop={stop}, time={elapsed:.2f}s")
    _note_run(seconds=round(elapsed, 2), tokens_in=tokens_in, tokens_out=u.output_tokens, tokens_cached=cache_read, served=served,
              finish=stop, reasoning="\n\n".join(thoughts).strip())
    return "".join(texts).strip()


# ---------------------------------------------------------------------------
# Image / video message builders
# ---------------------------------------------------------------------------

def _build_multimodal_user_content(text: str, images_b64: list[str],
                                   labelled_images: list[tuple[str, str]] | None = None) -> list[dict]:
    """Build OpenAI-style multimodal user content array (text + image_url blocks).

    labelled_images: (label, base64 PNG) pairs, after the plain images, each sent as a text
    block with its label and then its image.
    """
    def image_block(b64: str) -> dict:
        return {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{b64}"}}

    parts: list[dict] = [{"type": "text", "text": text}]
    for img_b64 in images_b64:
        if img_b64:
            parts.append(image_block(img_b64))
    for label, img_b64 in labelled_images or []:
        if img_b64:
            parts += [{"type": "text", "text": label}, image_block(img_b64)]
    return parts


# ---------------------------------------------------------------------------
# Subscription CLI routes (Claude Max / Codex ChatGPT / SuperGrok)
# ---------------------------------------------------------------------------

# A picture label from _refs_pictures: "Image N (role, WxH)" or "Image N (WxH)"; a clip still's from _refs_stills:
# "Video K, frame F of N (WxH)".
_IMAGE_LABEL_RE = re.compile(r"^(?:Image \d+|Video \d+, frame \d+ of \d+) \([^()\n]*\)$")


def _cli_parts(messages: list[dict]) -> tuple[str, list[str], list[tuple[str, str]]]:
    """OpenAI-style messages -> (system text, [user text parts], [(label, base64 PNG)]), in order.

    A text part that matches _IMAGE_LABEL_RE and stands right before an image is that
    image's label and is not counted as user text; an image without one has label "".
    """
    system, texts, images = "", [], []
    for m in messages:
        content = m.get("content")
        if m.get("role") == "system":
            system = content if isinstance(content, str) else ""
            continue
        if isinstance(content, str):
            texts.append(content)
            continue
        if not isinstance(content, list):
            continue
        pending = None  # a label text waiting for its image
        for part in content:
            kind = part.get("type")
            if kind == "image_url":
                url = (part.get("image_url") or {}).get("url", "")
                if "," in url:
                    images.append((pending or "", url.split(",", 1)[1]))
                elif pending is not None:
                    texts.append(pending)
                pending = None
                continue
            if pending is not None:
                texts.append(pending)
                pending = None
            if kind == "text":
                t = part.get("text", "")
                if _IMAGE_LABEL_RE.match(t or ""):
                    pending = t
                else:
                    texts.append(t)
        if pending is not None:
            texts.append(pending)
    return system, texts, images


def _cli_image_order(images: list[tuple[str, str]]) -> str:
    """For a route that cannot put text between images: the labels, in the order the
    images are attached. "" when no image has a label."""
    if not any(label for label, _ in images):
        return ""
    lines = [f"{k}. {label or 'an image from the image or video input'}"
             for k, (label, _) in enumerate(images, 1)]
    return "IMAGES, in the order attached:\n" + "\n".join(lines)


def _cli_split_messages(messages: list[dict]) -> tuple[str, str, list[str]]:
    """OpenAI-style messages -> (system text, user text, [base64 PNG]).

    The user text is every text part, in order. When images carry labels, the labels
    follow as an "IMAGES, in the order attached" block, for routes that attach the
    images apart from the text.
    """
    system, texts, images = _cli_parts(messages)
    text = "\n\n".join(t for t in texts if t) if len(texts) > 1 else (texts[0] if texts else "")
    order = _cli_image_order(images)
    if order:
        text = f"{text}\n\n{order}" if text else order
    return system, text, [b for _, b in images]


# Each subscription CLI: how to get it, and where its own installer puts it (for a ComfyUI started before PATH had it).
# The same steps are in docs/README-LLM_Prompt.md, "Using a subscription".
_CLI_SETUP = {
    "claude": "install it in PowerShell with `irm https://claude.ai/install.ps1 | iex`, then run `claude` once and sign in",
    "codex": "install it with `npm install -g @openai/codex` (needs Node.js), then run `codex login`",
    "grok": "install it in PowerShell with `irm https://x.ai/cli/install.ps1 | iex`, then run `grok login`",
    "agy": "install it in PowerShell with `irm https://antigravity.google/cli/install.ps1 | iex`, then run `agy` once "
           "and sign in with Google",
}


def _cli_install_places(name: str) -> list[Path]:
    appdata, local = os.environ.get("APPDATA"), os.environ.get("LOCALAPPDATA")
    places = {
        "claude": [Path.home() / ".local" / "bin" / "claude.exe"],
        "codex": [Path(appdata) / "npm" / "codex.cmd"] if appdata else [],
        "grok": [Path.home() / ".grok" / "bin" / "grok.exe"],
        "agy": [Path(local) / "agy" / "bin" / "agy.exe"] if local else [],
    }
    return places.get(name, [])


def _cli_exe(name: str) -> str:
    import shutil
    found = shutil.which(name)
    if found:
        return found
    for cand in _cli_install_places(name):
        if cand.is_file():
            return str(cand)
    raise RuntimeError(f"The `{name}` CLI was not found. To use this subscription, {_CLI_SETUP.get(name, 'install it')}; "
                       "then restart ComfyUI. Steps: docs/README-LLM_Prompt.md, 'Using a subscription'.")


def _cli_workdir():
    """A throwaway working folder outside every project and git repo, removed afterwards. In the system temp, not
    ComfyUI's: that sits in ComfyUI's git repo, whose 26 KB AGENTS.md Codex and agy read with every call
    (agy: 5,300 tokens a call; MEASURED 2026-12-04)."""
    import tempfile
    root = Path(tempfile.gettempdir()) / "llm_prompt_cli"
    root.mkdir(parents=True, exist_ok=True)
    return tempfile.TemporaryDirectory(dir=str(root), ignore_cleanup_errors=True)


_CLI_PROVIDERS = {"claude": "Claude (Max)", "codex": "Codex (ChatGPT)", "grok": "Grok (SuperGrok)", "agy": "Gemini (Antigravity)"}


def _cli_run(cmd: list[str], *, input_text: str | None, cwd: str, timeout: float,
             env: dict | None = None):
    """Run a program to its end. timeout: seconds without a line from it, on either pipe; a program that keeps writing is
    waited for."""
    import subprocess
    proc = subprocess.Popen(cmd, stdin=None if input_text is None else subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace", cwd=cwd, env=env)
    lines: dict[str, list[str]] = {"out": [], "err": []}
    heard = [time.monotonic()]

    def listen(pipe, into):
        with contextlib.suppress(ValueError, OSError):
            for line in pipe:
                into.append(line)
                heard[0] = time.monotonic()

    def feed():
        with contextlib.suppress(ValueError, OSError):
            proc.stdin.write(input_text)
            heard[0] = time.monotonic()
        with contextlib.suppress(ValueError, OSError):
            proc.stdin.close()
    ears = [threading.Thread(target=listen, args=(proc.stdout, lines["out"]), daemon=True),
            threading.Thread(target=listen, args=(proc.stderr, lines["err"]), daemon=True)]
    for t in ears + ([threading.Thread(target=feed, daemon=True)] if input_text is not None else []):
        t.start()
    try:
        while True:
            try:
                proc.wait(0.1)
                break
            except subprocess.TimeoutExpired:
                if time.monotonic() - heard[0] > timeout:
                    raise TimeoutError from None
        for t in ears:  # a child it left behind may hold the pipes open
            t.join(5)
        out, err = "".join(lines["out"]), "".join(lines["err"])
    except BaseException as e:
        # The CLIs start children (MCP servers); left alive they hold the pipes and the work folder.
        if os.name == "nt":
            subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True)
        proc.kill()
        with contextlib.suppress(subprocess.TimeoutExpired):
            proc.wait(5)
        if isinstance(e, TimeoutError):
            name = Path(cmd[0]).stem.lower()
            raise _late(_CLI_PROVIDERS.get(name, name), timeout) from None
        raise
    return subprocess.CompletedProcess(cmd, proc.returncode, out, err)


# Claude Code takes each of these before its own sign-in, so one of them in ComfyUI's environment would bill an API or a
# cloud account (code.claude.com/docs/en/authentication; three more switches seen in the program, 2026-12-24). The custom
# headers may carry a key. CLAUDE_CODE_OAUTH_TOKEN stays: it is the subscription.
_CLAUDE_DROP_ENV = ("CLAUDE_CODE_USE_BEDROCK", "CLAUDE_CODE_USE_VERTEX", "CLAUDE_CODE_USE_FOUNDRY", "CLAUDE_CODE_USE_ANTHROPIC_AWS",
                    "CLAUDE_CODE_USE_ANTHROPIC_GOOGLE_CLOUD", "CLAUDE_CODE_USE_MANTLE", "ANTHROPIC_CUSTOM_HEADERS", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_API_KEY",
                    "ANTHROPIC_PROFILE", "ANTHROPIC_FEDERATION_RULE_ID", "ANTHROPIC_ORGANIZATION_ID")


def _send_claude_cli(model: str, messages: list[dict], timeout: float, reasoning_effort: str) -> str:
    """Claude Code headless on the Max login. Live-tested 2026-10-04."""
    exe = _cli_exe("claude")
    env = {k: v for k, v in os.environ.items() if k.upper() not in _CLAUDE_DROP_ENV}
    system, texts, pictures = _cli_parts(messages)
    text = "\n\n".join(t for t in texts if t)

    def block(b):
        return {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": b}}
    # Unlabelled images ahead of the text, as before; a labelled image after it, right
    # after its own label (the stream-json content takes text and images in any order).
    content = [block(b) for label, b in pictures if not label]
    content.append({"type": "text", "text": text or "Describe a scene vividly."})
    for label, b in pictures:
        if label:
            content += [{"type": "text", "text": label}, block(b)]
    images = [b for _, b in pictures]
    line = json.dumps({"type": "user", "message": {"role": "user", "content": content}})
    with _cli_workdir() as wd:
        cmd = [exe, "-p", "--model", model, "--tools", "", "--strict-mcp-config",
               "--setting-sources", "", "--no-session-persistence",
               "--input-format", "stream-json", "--output-format", "stream-json", "--verbose",
               "--include-partial-messages"]  # a line for every piece: the sign that it still works
        if system:
            sp = Path(wd) / "system.md"
            sp.write_text(system, encoding="utf-8")
            cmd += ["--system-prompt-file", str(sp)]
        effort = _effort_for("Claude (Max)", model, reasoning_effort)
        if effort:
            cmd += ["--effort", effort]
        t0 = time.perf_counter()
        p = _cli_run(cmd, input_text=line + "\n", cwd=wd, timeout=timeout, env=env)
    result = None
    for ln in p.stdout.splitlines():
        try:
            ev = json.loads(ln)
        except Exception:
            continue
        if ev.get("type") == "result":
            result = ev
    if not result:
        raise RuntimeError(f"Claude CLI returned no result (exit {p.returncode}): "
                           f"{(p.stderr or p.stdout)[-600:]}")
    if result.get("is_error"):
        raise RuntimeError(f"Claude CLI: {result.get('result')}")
    usage_by_model = result.get("modelUsage")
    # Multiple entries describe usage, without identifying which model wrote the answer.
    used = next(iter(usage_by_model)) if isinstance(usage_by_model, dict) and len(usage_by_model) == 1 else None
    elapsed = time.perf_counter() - t0
    print(f"[Luna-LLMPromptAPI] Claude (Max) | {used or 'model unconfirmed'} | effort={effort or 'model default'} | "
          f"{len(images)} image(s) | "
          f"time={elapsed:.2f}s (api {result.get('duration_api_ms', 0) / 1000:.1f}s)")
    u = result.get("usage") or {}
    tokens_in = sum(u.get(k) or 0 for k in ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens"))
    _note_run(seconds=round(elapsed, 2), served=used, tokens_in=tokens_in or None, tokens_out=u.get("output_tokens"),
              tokens_cached=u.get("cache_read_input_tokens"))
    return result.get("result") or ""


# What `codex exec` must not load for a prompt (2026-12-04, codex-cli 0.169.0): the user's config.toml (its MCP
# servers, skills, memories and model defaults), the rules files, project AGENTS.md, the skill list, web search and
# the agent features below. The flags are per run; the user's config is never changed. Luna-Bridge runs Codex the
# same way (its codex_adapter.py).
_CODEX_BARE = ["--ignore-user-config", "--ignore-rules", "-c", "project_doc_max_bytes=0",
               "-c", "skills.max_context_tokens=1", "-c", 'web_search="disabled"']
for _feature in ("memories", "apps", "plugins", "remote_plugin", "browser_use", "browser_use_external",
                 "computer_use", "in_app_browser", "multi_agent", "goals", "hooks", "skill_search",
                 "image_generation", "shell_tool", "sleep_tool"):
    _CODEX_BARE += ["--disable", _feature]
del _feature
# Keys that would put Codex on a paid key instead of the ChatGPT login.
_CODEX_DROP_ENV = ("OPENAI_API_KEY", "CODEX_API_KEY")


def _codex_writer_home() -> str:
    """CODEX_WRITER_HOME, opt-in (environment, else the ComfyUI .env): a Codex home that holds only a login.

    Codex puts its home's global AGENTS.md into every run, and no flag or setting turns that off (codex-cli 0.169.0,
    TESTED 2026-12-12: a check prompt quoted the user's workspace rules from it). With this set, the writer runs in a
    home of its own and the prompt is the preset alone. Unset: "" and Codex's own home, as before."""
    value = (os.environ.get("CODEX_WRITER_HOME") or _load_env_file_keys().get("CODEX_WRITER_HOME") or "").strip()
    if not value:
        return ""
    home = Path(value)
    login = (f"Log in there once: set CODEX_HOME={value} in a terminal and run `codex login`, "
             "or remove CODEX_WRITER_HOME.")
    if not home.is_dir():
        raise RuntimeError(f"CODEX_WRITER_HOME is {value}, which does not exist. Create the folder. {login}")
    if not (home / "auth.json").is_file():
        raise RuntimeError(f"CODEX_WRITER_HOME {value} holds no Codex login. {login}")
    return str(home)


def _send_codex_cli(model: str, messages: list[dict], timeout: float, reasoning_effort: str) -> str:
    """Codex CLI headless on the ChatGPT login. Live-tested 2026-10-04; bare since 2026-12-04.

    Left alone `codex exec` is a coding agent: its own long instructions, the user's config.toml (MCP servers,
    skills, memories), ComfyUI's AGENTS.md (the old work folder sat in ComfyUI's repo) and every tool: 31,700 input
    tokens for the Krea 2 preset. Here the preset replaces Codex's instructions (model_instructions_file), the
    request alone goes on stdin, and _CODEX_BARE drops the rest: 9,500-10,400 tokens (MEASURED 2026-12-04,
    gpt-6-luna at low). Images still go with -i."""
    import base64 as _b64
    exe = _cli_exe("codex")
    system, text, images = _cli_split_messages(messages)
    prompt = text or "Describe a scene vividly."
    env = {k: v for k, v in os.environ.items() if k not in _CODEX_DROP_ENV}
    writer_home = _codex_writer_home()
    if writer_home:
        env["CODEX_HOME"] = writer_home
    with _cli_workdir() as wd:
        out = Path(wd) / "last.txt"
        rules = Path(wd) / "instructions.md"
        rules.write_text((system or "Answer the request.").rstrip() + "\n\nReply with only the final answer text.\n",
                         encoding="utf-8")
        cmd = [exe, "exec", "-m", model, "-s", "read-only", "--skip-git-repo-check",
               "--ephemeral", "--color", "never", "--json", "-C", wd, "-o", str(out),
               *_CODEX_BARE, "-c", f"model_instructions_file={json.dumps(str(rules))}"]
        effort = _effort_for("Codex (ChatGPT)", model, reasoning_effort)
        if effort:
            cmd += ["-c", f'model_reasoning_effort="{effort}"']
        for i, b in enumerate(images):
            ip = Path(wd) / f"image_{i:02d}.png"
            ip.write_bytes(_b64.b64decode(b))
            cmd += ["-i", str(ip)]
        cmd.append("-")  # prompt from stdin
        t0 = time.perf_counter()
        p = _cli_run(cmd, input_text=prompt, cwd=wd, timeout=timeout, env=env)
        answer = out.read_text(encoding="utf-8").strip() if out.is_file() else ""
    if not answer:
        raise RuntimeError(f"Codex CLI returned nothing (exit {p.returncode}): "
                           f"{(p.stderr or p.stdout)[-600:]}")
    elapsed = time.perf_counter() - t0
    usage = {}
    for raw in (p.stdout or "").splitlines():
        try:
            event = json.loads(raw)
        except ValueError:
            continue
        if isinstance(event, dict) and event.get("type") == "turn.completed" and isinstance(event.get("usage"), dict):
            usage = event["usage"]
    thought = usage.get("reasoning_output_tokens")
    print(f"[Luna-LLMPromptAPI] Codex (ChatGPT) | {model} | effort={effort or 'model default'} | {len(images)} image(s) | "
          f"prompt={usage.get('input_tokens')}, completion={usage.get('output_tokens')}, "
          f"reasoning={thought}, time={elapsed:.2f}s")
    _note_run(seconds=round(elapsed, 2), tokens_in=usage.get("input_tokens"), tokens_cached=usage.get("cached_input_tokens"),
              tokens_out=usage.get("output_tokens"), reasoning_tokens=thought or None)
    return answer


# What the Grok CLI must not load for a prompt: Claude's and Cursor's skills, rules and MCP servers, memory, subagents.
# The MCP servers in Grok's own config.toml still start (nothing but that file turns them off); none reaches the model.
_GROK_CLI_ENV = {f"GROK_{v}_{c}_ENABLED": "0" for v in ("CLAUDE", "CURSOR")
                 for c in ("SKILLS", "RULES", "AGENTS", "MCPS", "HOOKS")}
_GROK_CLI_ENV.update(GROK_MEMORY="0", GROK_SUBAGENTS="0", GROK_WEB_FETCH="0", GROK_WORKFLOWS="0",
                     GROK_GOAL="0", GROK_DISABLE_AUTOUPDATER="1")


def _send_grok_cli(model: str, messages: list[dict], timeout: float, reasoning_effort: str) -> str:
    """Grok CLI headless on the grok.com (SuperGrok) login. Live-tested 2026-12-02 on grok 1.0.77.

    The CLI is a coding agent: left alone it puts its own system prompt, 25 tool definitions, every skill and
    CLAUDE.md on the machine (20,000 tokens) around the prompt. The preset goes in as an agent definition whose
    promptMode replaces that system prompt, with no skills and no tools. `--tools ""` removes nothing (an entry
    that names no tool leaves the others), so one tool is allowed and the same one denied."""
    import base64 as _b64
    from PIL import Image as _Image
    import io as _stdio  # module-level `io` is comfy_api.latest.io
    exe = _cli_exe("grok")
    system, texts, pictures = _cli_parts(messages)
    text = "\n\n".join(t for t in texts if t)
    images = [b for _, b in pictures]
    env = {k: v for k, v in os.environ.items() if k not in ("XAI_API_KEY", "GROK_API_KEY")}
    env.update(_GROK_CLI_ENV)
    effort = _effort_for("Grok (SuperGrok)", model, reasoning_effort)
    with _cli_workdir() as wd:
        agent = Path(wd) / "writer.md"
        # ${{ }} and ${% %} are the CLI's own template marks in an agent file.
        rules = (system or "Answer the request.").replace("${{", "$ {{").replace("${%", "$ {%")
        agent.write_text("---\nname: luna-writer\ndescription: Writes one prompt.\npromptMode: full\ntools: []\n"
                         f"discoverSkills: false\nagentsMd: false\n---\n{rules}\n", encoding="utf-8", newline="\n")
        base = [exe, "-m", model, "--output-format", "streaming-json", "--agent", str(agent),
                "--tools", "todo_write", "--disallowed-tools", "todo_write,search_tool,use_tool",
                "--disable-web-search", "--no-plan", "--no-subagents", "--max-turns", "1", "--verbatim",
                "--cwd", wd]
        if effort:
            base += ["--reasoning-effort", effort]
        body = text or "Describe a scene vividly."
        note = ""
        if images:
            # --prompt-file takes the JSON content blocks too (TESTED 2026-11-16 on
            # grok 1.0.77: a solid red and a solid blue image were both named), so
            # images no longer compete with the text for the command line.
            # A labelled image gets its label as a text block right before it.
            blocks = [{"type": "text", "text": body}]
            for label, b in pictures:
                im = _Image.open(_stdio.BytesIO(_b64.b64decode(b))).convert("RGB")
                buf = _stdio.BytesIO()
                im.save(buf, "JPEG", quality=95)
                if label:
                    blocks.append({"type": "text", "text": label})
                blocks.append({"type": "image", "data": _b64.b64encode(buf.getvalue()).decode(),
                               "mimeType": "image/jpeg"})
            pf = Path(wd) / "prompt.json"
            pf.write_text(json.dumps(blocks), encoding="utf-8")
            note = f"{len(images)} image(s)"
        else:
            pf = Path(wd) / "prompt.md"
            pf.write_text(body, encoding="utf-8")
        cmd = base + ["--prompt-file", str(pf)]
        t0 = time.perf_counter()
        p = _cli_run(cmd, input_text=None, cwd=wd, timeout=timeout, env=env)
    # One event a line: thought and text come in pieces, `end` closes with the figures (grok 1.0.77, 2026-12-29).
    payload, said, thoughts = None, "", ""
    for raw in (p.stdout or "").splitlines():
        try:
            event = json.loads(raw)
        except ValueError:
            continue
        kind = event.get("type") if isinstance(event, dict) else None
        if kind == "text":
            said += str(event.get("data") or "")
        elif kind == "thought":
            thoughts += str(event.get("data") or "")
        elif kind == "error":
            raise RuntimeError(f"Grok CLI: {event.get('message')}")
        elif kind == "end":
            payload = event
    if payload is None:
        raise RuntimeError(f"Grok CLI returned no answer (exit {p.returncode}): "
                           f"{(p.stderr or p.stdout)[-600:]}")
    answer = said.strip()
    if not answer:
        raise RuntimeError(f"Grok CLI returned no text (stopReason={payload.get('stopReason')}).")
    elapsed = time.perf_counter() - t0
    u = payload.get("usage")
    u = u if isinstance(u, dict) else {}
    tin = ((u.get("input_tokens") or 0) + (u.get("cache_read_input_tokens") or 0)) or None
    thought = u.get("reasoning_tokens")
    tout = u.get("output_tokens")  # the CLI counts the thinking in it; the API route does not
    if tout is not None:
        tout = max(0, tout - (thought or 0))
    print(f"[Luna-LLMPromptAPI] Grok (SuperGrok) | {model} | {note or 'text only'} | "
          f"prompt={tin}, completion={tout}, reasoning={thought} (effort={effort or 'model default'}), "
          f"time={elapsed:.2f}s")
    _note_run(seconds=round(elapsed, 2), finish=str(payload.get("stopReason") or ""),
              tokens_in=tin, tokens_out=tout, reasoning_tokens=thought, tokens_cached=u.get("cache_read_input_tokens"),
              reasoning=thoughts.strip())
    return answer


def _agy_slug(model: str, reasoning_effort: str) -> str:
    """agy's model name: the level rides in it (gemini-3.8-flash-low / -medium / -high), so there is always one."""
    base = re.sub(r"-(low|medium|high|xhigh|max|none)$", "", model)
    e = (reasoning_effort or "").lower()
    level = rules.resolve(rules.thinking("Gemini (Antigravity)", base), {"none": "off", "default": ""}.get(e, e))[0]
    return f"{base}-{'none' if level == 'off' else level or 'low'}"


# Keys that would put agy on a paid key instead of the Gemini login.
_AGY_DROP_ENV = ("GEMINI_API_KEY", "GOOGLE_API_KEY")


def _send_agy_cli(model: str, messages: list[dict], timeout: float, reasoning_effort: str,
                  audio: list[tuple] | None = None) -> str:
    """Antigravity CLI (`agy`) headless on the Gemini login, as a bare writer (2026-12-04, agy 1.5.24).

    Left alone agy is a coding agent: it loads the user's plugins, skills, MCP servers and hooks from its home
    (~/.gemini), waits for the MCP servers to start, and reads the request from a file with a tool: 22,900 input
    tokens for a 4,000-token preset, 17 s. Here it gets a fresh home of its own (the login comes from the Windows
    keyring, not the home), the preset as a workspace agent file in a folder outside every git repo
    (_cli_workdir) and the request as one stream-json message on stdin: 5,600 tokens, 8 s (MEASURED 2026-12-04,
    gemini-3.8-flash-low, the Krea 2 preset). The agent's `tools: []` sends no tool. stream-json refuses image
    blocks, so images and audio sit in the work folder and the agent gets view_file alone (+140 tokens), which
    looks at a picture and listens to a WAV with no permission flag (TESTED 2026-12-04: a picture's shape and
    colours, a spoken sentence word for word).
    audio: (WAV bytes, extension) or (WAV bytes, extension, label) entries; a labelled one is
    named with its label in the attached-files line, as a labelled image is."""
    import base64 as _b64
    exe = _cli_exe("agy")
    system, texts, pictures = _cli_parts(messages)
    text = "\n\n".join(t for t in texts if t)
    slug = _agy_slug(model, reasoning_effort)
    with _cli_workdir() as wd, _cli_workdir() as home:
        # The files sit apart from the text, so a labelled image is named with its label.
        names = []
        for i, (label, b) in enumerate(pictures):
            (Path(wd) / f"image_{i:02d}.png").write_bytes(_b64.b64decode(b))
            names.append(f"image_{i:02d}.png = {label}" if label else f"image_{i:02d}.png")
        for i, entry in enumerate(audio or []):
            data, ext = entry[0], entry[1]
            label = entry[2] if len(entry) > 2 else ""
            (Path(wd) / f"audio_{i:02d}.{ext}").write_bytes(data)
            names.append(f"audio_{i:02d}.{ext} = {label}" if label else f"audio_{i:02d}.{ext}")
        body = text or "Describe a scene vividly."
        if names:
            body += ("\n\nATTACHED FILES (in this folder): " + ", ".join(names)
                     + ". Look at and listen to each one with view_file before you answer.")
        agents = Path(wd) / ".agents" / "agents"
        agents.mkdir(parents=True)
        rules = (system or "Answer the request.").rstrip() + "\n\nReply with only the final answer text."
        (agents / "luna-writer.md").write_text(
            "---\nname: luna-writer\ndescription: Writes one answer.\n"
            f"tools: {json.dumps(['view_file'] if names else [])}\nmainAgent: true\n---\n\n{rules}\n",
            encoding="utf-8", newline="\n")
        # A fresh check stamp: agy skips its update check (it checks at most every 15 minutes).
        state = Path(home) / ".gemini" / "antigravity-cli"
        state.mkdir(parents=True)
        (state / "last_check.timestamp").touch()
        env = {k: v for k, v in os.environ.items() if k not in _AGY_DROP_ENV}
        env.update(USERPROFILE=home, HOME=home)
        line = json.dumps({"event": "user", "message": {"role": "user",
                                                         "content": [{"type": "text", "text": body}]}})
        cmd = [exe, "--agent", "luna-writer", "--model", slug, "--input-format", "stream-json",
               "--output-format", "stream-json", "--disable-slash-commands",
               "--print-timeout", "3600s"]  # for the whole answer; the silence is counted here
        t0 = time.perf_counter()
        p = _cli_run(cmd, input_text=line + "\n", cwd=wd, timeout=timeout, env=env)
    payload = None
    for raw in reversed((p.stdout or "").splitlines()):
        try:
            event = json.loads(raw)
        except ValueError:
            continue
        if isinstance(event, dict) and event.get("event") == "result":
            payload = event.get("result") if isinstance(event.get("result"), dict) else {}
            break
    if payload is None:
        raise RuntimeError(f"Antigravity CLI returned no result (exit {p.returncode}): "
                           f"{(p.stderr or p.stdout)[-600:]}")
    answer = str(payload.get("response") or "").strip()
    if payload.get("status") != "SUCCESS" or not answer:
        raise RuntimeError(f"Antigravity CLI: status {payload.get('status')}: "
                           f"{payload.get('error') or (p.stderr or p.stdout)[-400:]}")
    elapsed = time.perf_counter() - t0
    u = payload.get("usage") or {}
    print(f"[Luna-LLMPromptAPI] Gemini (Antigravity) | {slug} | {len(names)} file(s) | "
          f"prompt={u.get('input_tokens')}, completion={u.get('output_tokens')}, "
          f"thinking={u.get('thinking_tokens')}, time={elapsed:.2f}s")
    _note_run(seconds=round(elapsed, 2), tokens_in=u.get("input_tokens"),
              tokens_out=u.get("output_tokens"), reasoning_tokens=u.get("thinking_tokens") or None)
    return answer


def _send_lmstudio(base_url: str, api_key: str | None, model: str, messages: list[dict],
                   sampling: dict, timeout: float, reasoning_effort: str, context_length: int,
                   unload_after_run: bool) -> str:
    """LM Studio's native chat (POST /api/v1/chat), with the unload rule.

    Unload rule (2026-10-12): unload only a model this request
    loaded — the reply carries model_load_time_seconds only then. A model that
    was already loaded (by the user or Luna Bridge) is used as it is: no
    context_length is sent for it, because a different one makes LM Studio
    load a second copy and evict the first (TESTED 2026-10-12).
    """
    info = next((m for m in _lmstudio_models(base_url, api_key, wake=True) if m.get("key") == model), None)
    if info is None and not _lmstudio_models(base_url, api_key):
        _lmstudio_request(base_url, "/api/v1/models", api_key)  # raises the plain "not running" error
    loaded = bool(info and info.get("loaded_instances"))

    system, texts, pictures = _cli_parts(messages)
    text = "\n\n".join(t for t in texts if t)
    content = [{"type": "text", "content": text or "Describe a scene vividly."}]
    for label, b in pictures:  # a labelled image right after its own label
        if label:
            content.append({"type": "text", "content": label})
        content.append({"type": "image", "data_url": f"data:image/png;base64,{b}"})
    body: dict[str, Any] = {"model": model, "input": content, "store": False,
                            "max_output_tokens": int(sampling.get("max_tokens") or 4096)}
    if system:
        body["system_prompt"] = system
    # presence_penalty is not in LM Studio's documented /api/v1/chat fields, but it is applied: at temperature 0
    # the same prompt reads differently at 0 and 2, exactly as on /v1/chat/completions, and leaving it out runs at
    # 0 (TESTED 2026-12-12, LM Studio 2.86, qwen3.5-9b). The Qwen cards ask for 1.5 with thinking off.
    for k in ("temperature", "top_p", "top_k", "min_p", "repeat_penalty", "presence_penalty"):
        if k in sampling:
            body[k] = sampling[k]
    if body.get("top_k") == 0:
        body.pop("top_k")
    if not loaded and context_length and context_length > 0:
        body["context_length"] = int(context_length)

    # Reasoning: the model's own options decide (_lmstudio_reasoning, which Auto's thinking check also uses).
    want = _lmstudio_reasoning(info or {}, reasoning_effort)
    if want:
        body["reasoning"] = want

    t0 = time.perf_counter()
    data = _lmstudio_request(base_url, "/api/v1/chat", api_key, body, timeout=timeout, stream=True)
    elapsed = time.perf_counter() - t0
    answer, thoughts = "", ""
    for item in data.get("output") or []:
        if item.get("type") == "message":
            answer += item.get("content") or ""
        elif item.get("type") == "reasoning":
            thoughts += item.get("content") or ""
    st = data.get("stats") or {}
    instance = data.get("model_instance_id") or model
    load_s = st.get("model_load_time_seconds")
    unloaded = False
    if load_s is not None and unload_after_run:
        try:
            _lmstudio_request(base_url, "/api/v1/models/unload", api_key, {"instance_id": instance}, timeout=30)
            unloaded = True
        except Exception as ex:
            print(f"[Luna-LLMPromptAPI] LM Studio unload failed: {ex}")
    state = "unloaded" if unloaded else ("loaded by this run, kept" if load_s is not None else "already loaded, kept")
    print(f"[Luna-LLMPromptAPI] LM Studio | {instance} | reasoning={body.get('reasoning', '-')} | "
          f"out={st.get('total_output_tokens')} tok, {st.get('tokens_per_second') or 0:.0f} tok/s | "
          f"time={elapsed:.2f}s | {state}")
    _note_run(seconds=round(elapsed, 2), served=data.get("model_instance_id"), tokens_in=st.get("input_tokens"),
              tokens_out=st.get("total_output_tokens"), reasoning_tokens=st.get("reasoning_output_tokens") or None,
              tok_s=round(st.get("tokens_per_second") or 0, 1) or None,
              load_s=round(load_s, 1) if load_s is not None else None,
              model_state=state, level=body.get("reasoning"), reasoning=thoughts.strip())
    if not answer.strip():
        ctx = body.get("context_length") or "the loaded model's"
        raise RuntimeError(
            f"LM Studio returned no prompt: {instance} wrote {st.get('total_output_tokens')} tokens "
            f"({st.get('reasoning_output_tokens') or 0} of them thinking) after {st.get('input_tokens')} tokens "
            f"in, and stopped before the answer. Thinking ran into the context ({ctx}) or the max answer "
            f"length ({body['max_output_tokens']}). Use Fast (thinking off), or raise Context and Max answer "
            f"length in the settings.")
    return answer.strip()


# ---------------------------------------------------------------------------
# Strata: the local Qwen4 server, started and stopped by this node (the user,
# 2026-12-12; Luna-Research packs-and-nodes/2026-12-12-local-engines,
# BRIEF-strata-provider.md). From Strata 0.2.29's code:
#   - `strata serve --profile <run config>` is the server in the foreground; it
#     ends with its process. `strata launch --stop` stops only what `launch`
#     started, so the node ends the serve process it started itself.
#   - serve fetches nothing for a prepared run config but remote image URLs
#     (the node sends data: URLs); --offline gives every child Strata's offline
#     environment. Its download lines all begin "Downloading".
# One server at a time: two Qwen4 servers do not fit on the card.
# ---------------------------------------------------------------------------

_STRATA_LOAD_TIMEOUT = 300.0  # seconds to the first /v1/models answer (serve took 7.3-7.7 s warm, 2026-12-12)
_STRATA_STOP_WAIT = 30.0      # seconds the unload waits for the port to go quiet
_STRATA_POLL = 0.5
_STRATA_DOWNLOAD_RE = re.compile(r"\b(downloading|fetching)\b", re.IGNORECASE)
_STRATA_LOCK = threading.RLock()
# The server this node started: its process, job object, profile, base URL, served id and output (run).
_STRATA: dict[str, Any] = {"proc": None, "job": None, "profile": "", "base": "", "model_id": "", "run": None}
_ABS_PATH_RE = re.compile(r"^(?:[A-Za-z]:[\\/]|\\\\|/)")


def _strata_setting(name: str) -> str:
    """A Strata setting from the environment, else from the .env at the ComfyUI root (where the keys live)."""
    value = (os.environ.get(name) or "").strip()
    return value or (_load_env_file_keys().get(name) or "").strip()


def _strata_cli() -> str | None:
    """strata.cmd: STRATA_CMD, else strata.cmd on PATH. Never a fixed path: where Strata lives is the user's call."""
    import shutil
    path = _strata_setting("STRATA_CMD")
    if path:
        return path if Path(path).is_file() else None
    return shutil.which("strata.cmd") or shutil.which("strata")


def _strata_home() -> Path:
    """STRATA_HOME, else Strata's own default (~/.strata)."""
    home = _strata_setting("STRATA_HOME")
    return Path(home) if home else Path.home() / ".strata"


def _strata_env() -> dict[str, str]:
    """Strata's environment: this process's, the STRATA_* folders from the settings, and unbuffered output (a
    download line must reach the node at once, not when a pipe buffer fills)."""
    env = dict(os.environ)
    for name in ("STRATA_HOME", "STRATA_INSTALL_DIR", "STRATA_COMPONENTS_DIR"):
        value = _strata_setting(name)
        if value:
            env[name] = value
    env["PYTHONUNBUFFERED"] = "1"
    return env


def _strata_profiles() -> dict[str, Path]:
    """Model name -> run config: STRATA_HOME's strata-<model>.json, Strata's saved run configs (a .json.bak copy is
    not listed). The name is the profile's model_name and the id its server gives."""
    try:
        files = sorted(_strata_home().glob("strata-*.json"))
    except OSError:
        return {}
    return {f.stem[len("strata-"):]: f for f in files if f.is_file()}


def _strata_profile_cfg(name: str) -> dict:
    """The run config of profile `name`; {} when it is missing or unreadable."""
    path = _strata_profiles().get(name)
    if not path:
        return {}
    try:
        cfg = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}
    return cfg if isinstance(cfg, dict) else {}


def _strata_thinks(name: str, effort: str) -> bool:
    """Does this run think? The level sent decides; "default" sends none, and then the profile's own level does
    (Qwen4's: thinking on, effort high)."""
    level = _strata_effort(name, effort)
    if level:
        return level != "off"
    cfg = _strata_profile_cfg(name)
    return (str(cfg.get("thinking", "on")).lower() not in ("off", "false")
            and str(cfg.get("effort", "high")).lower() not in ("off", "none"))


def _strata_missing_files(cfg: dict) -> list[str]:
    """The model files a run config names that are not on this computer: Strata would fetch them, and the node
    never lets it. Strata's own folders (cwd, the engine exes, the log, lib_dirs) are left out: Strata repairs those
    after an update itself, and the log is written."""
    found: list[str] = []

    def walk(value, key=""):
        if key in ("log", "cwd", "exe", "lib_dirs"):
            return
        if isinstance(value, dict):
            for k, v in value.items():
                walk(v, k)
        elif isinstance(value, list):
            for v in value:
                walk(v, key)
        elif isinstance(value, str) and _ABS_PATH_RE.match(value):
            found.append(value)
    walk(cfg)
    return [p for p in dict.fromkeys(found) if not Path(p).exists()]


def _strata_base(base_url: str) -> str:
    """Strata's OpenAI-style base URL (.../v1); localhost becomes 127.0.0.1, as for LM Studio."""
    base = (base_url or PROVIDERS["Strata"]["base_url"]).strip().rstrip("/")
    base = re.sub(r"^(https?://)localhost(?=[:/]|$)", r"\g<1>127.0.0.1", base, flags=re.I)
    return base if base.endswith("/v1") else base + "/v1"


def _strata_port(base: str) -> int:
    from urllib.parse import urlsplit
    parts = urlsplit(base)
    if (parts.hostname or "").lower() not in ("127.0.0.1", "::1"):
        raise RuntimeError(f"The node starts Strata on this computer: server_url must be "
                           f"http://127.0.0.1:<port>/v1, not {base}.")
    return parts.port or 8093


def _strata_served(base: str, timeout: float = 3.0) -> list[str] | None:
    """The model ids the server at `base` serves ([] = it answers with none); None when nothing answers."""
    try:
        with urllib.request.urlopen(base + "/models", timeout=timeout) as r:
            data = json.loads(r.read().decode("utf-8"))
    except Exception:
        return None
    entries = data.get("data") if isinstance(data, dict) else None
    return [str(m["id"]) for m in entries or [] if isinstance(m, dict) and m.get("id")]


def _strata_own_alive() -> bool:
    proc = _STRATA["proc"]
    return proc is not None and proc.poll() is None


def _strata_job(proc):
    """Put Strata's process in a Windows job object that ends everything in it when its last handle closes. That
    handle is this process's, so the OS closes it however ComfyUI ends (a crash or a restart too) and Strata cannot
    stay on the card; processes Strata starts later join the job. Strata's own serve/winjob.py does the same for its
    engine. None elsewhere, or when the job cannot be made."""
    if os.name != "nt":
        return None
    try:
        import ctypes
        from ctypes import wintypes

        class _Basic(ctypes.Structure):
            _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64),
                        ("LimitFlags", wintypes.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                        ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
                        ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD),
                        ("SchedulingClass", wintypes.DWORD)]

        class _Extended(ctypes.Structure):
            _fields_ = [("BasicLimitInformation", _Basic), ("IoInfo", ctypes.c_uint64 * 6),
                        ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t),
                        ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t)]

        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.CreateJobObjectW.restype = wintypes.HANDLE
        k32.CreateJobObjectW.argtypes = (ctypes.c_void_p, wintypes.LPCWSTR)
        k32.SetInformationJobObject.argtypes = (wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD)
        k32.AssignProcessToJobObject.argtypes = (wintypes.HANDLE, wintypes.HANDLE)
        k32.CloseHandle.argtypes = (wintypes.HANDLE,)
        job = k32.CreateJobObjectW(None, None)
        if not job:
            return None
        info = _Extended()
        info.BasicLimitInformation.LimitFlags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if (k32.SetInformationJobObject(job, 9, ctypes.byref(info), ctypes.sizeof(info))  # extended limits
                and k32.AssignProcessToJobObject(job, int(proc._handle))):
            return job
        k32.CloseHandle(job)
    except Exception as e:
        print(f"[Luna-LLMPromptAPI] Strata: no job object ({e}); if ComfyUI crashes, Strata keeps running.")
    return None


def _strata_close_job(job) -> None:
    """Closing the last handle ends whatever is still in the job (Strata's server and engine)."""
    if not job:
        return
    try:
        import ctypes
        ctypes.windll.kernel32.CloseHandle(ctypes.c_void_p(job))
    except Exception:
        pass


def _strata_kill(proc) -> None:
    """End Strata's process and every process under it (as Luna-Research's bench.py kill_tree)."""
    if proc is None or proc.poll() is not None:
        return
    import subprocess
    if os.name == "nt":
        try:
            subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], stdin=subprocess.DEVNULL,
                           capture_output=True, timeout=30,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except Exception as e:
            print(f"[Luna-LLMPromptAPI] Strata: taskkill failed ({e}).")
    if proc.poll() is None:
        try:
            proc.kill()
        except Exception:
            pass


def _strata_read(proc, run: dict) -> None:
    """Keep Strata's last lines. A download line ends Strata at once: the node never lets one run."""
    try:
        for raw in proc.stdout:
            line = str(raw).rstrip()
            if not line:
                continue
            run["lines"].append(line)
            if not run["download"] and _STRATA_DOWNLOAD_RE.search(line):
                run["download"] = line
                _strata_kill(proc)
    except Exception:
        pass


def _strata_tail(run: dict | None, n: int = 12) -> str:
    lines = list((run or {}).get("lines") or [])[-n:]
    return "\n".join(lines) if lines else "(no output)"


def _strata_download_error(name: str, line: str) -> RuntimeError:
    return RuntimeError(
        f"Strata began to fetch files for {name} ({line.strip()[:200]!r}), and the node stopped it at once. This "
        f"node never downloads: prepare the model outside ComfyUI with `strata launch`, then run again.")


def _strata_stop(wait: bool = True) -> None:
    """End the server this node started (nothing when there is none); with wait, until its port goes quiet, so the
    next node in the graph gets the card."""
    with _STRATA_LOCK:
        proc, job, base = _STRATA["proc"], _STRATA["job"], _STRATA["base"]
        _STRATA.update(proc=None, job=None, profile="", model_id="")
    if proc is None:
        return
    _strata_kill(proc)
    _strata_close_job(job)
    try:
        proc.wait(timeout=10)
    except Exception:
        pass
    if wait and base:
        deadline = time.perf_counter() + _STRATA_STOP_WAIT
        while time.perf_counter() < deadline and _strata_served(base, timeout=1.0) is not None:
            time.sleep(_STRATA_POLL)


atexit.register(_strata_stop, False)  # ComfyUI closing: the job object covers a crash


def _strata_start(name: str, path: Path, cfg: dict, base: str) -> tuple[str, float]:
    """Start `strata serve` for profile `name` and wait for /v1/models. Returns (served model id, seconds)."""
    exe = _strata_cli()
    if not exe:
        configured = _strata_setting("STRATA_CMD")
        raise RuntimeError(
            (f"STRATA_CMD is {configured}, which does not exist. " if configured
             else "Strata's strata.cmd was not found. ")
            + "Set STRATA_CMD to the path of strata.cmd (in Strata's app\\control\\bin) and STRATA_HOME to the folder "
              f"with the strata-<model>.json profiles: in the environment, or in {_comfyui_root() / '.env'}.")
    missing = _strata_missing_files(cfg)
    if missing:
        more = f" and {len(missing) - 5} more" if len(missing) > 5 else ""
        raise RuntimeError(
            f"Strata profile {name} names files that are not on this computer: {', '.join(missing[:5])}{more}. "
            f"Strata would download them, and this node never downloads. Prepare the model outside ComfyUI with "
            f"`strata launch`, then run again.")
    port = _strata_port(base)
    import subprocess
    cmd = [exe, "serve", "--profile", str(path), "--port", str(port), "--offline"]
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    t0 = time.perf_counter()
    proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            env=_strata_env(), creationflags=flags, text=True, encoding="utf-8", errors="replace")
    run: dict[str, Any] = {"lines": deque(maxlen=40), "download": ""}
    _STRATA.update(proc=proc, job=_strata_job(proc), profile=name, base=base, model_id="", run=run)
    reader = threading.Thread(target=_strata_read, args=(proc, run), daemon=True, name="strata-output")
    reader.start()
    print(f"[Luna-LLMPromptAPI] Strata: starting {name} (serve --offline, port {port}) ...")
    want = str(cfg.get("model_name") or name)
    while True:
        if run["download"]:
            _strata_stop(wait=False)
            raise _strata_download_error(name, run["download"])
        served = _strata_served(base, timeout=2.0)
        if served is not None:
            model_id = next((m for m in (want, name) if m in served), served[0] if served else want)
            _STRATA["model_id"] = model_id
            return model_id, time.perf_counter() - t0
        if proc.poll() is not None:
            reader.join(2.0)
            if run["download"]:
                continue
            code = proc.returncode
            _strata_stop(wait=False)
            raise RuntimeError(f"Strata stopped while loading {name} (exit code {code}). Its last lines:\n"
                               f"{_strata_tail(run)}")
        if time.perf_counter() - t0 > _STRATA_LOAD_TIMEOUT:
            _strata_stop(wait=False)
            raise RuntimeError(f"Strata did not answer at {base} within {_STRATA_LOAD_TIMEOUT:.0f} s loading "
                               f"{name}; the node stopped it. Its last lines:\n{_strata_tail(run)}")
        time.sleep(_STRATA_POLL)


def _strata_ensure(name: str, base: str) -> dict:
    """Make profile `name` serve at `base`. {"model_id", "started" (this call started it), "own" (the node's
    server), "load_s"}. A server the node did not start is used when it serves this model, and never stopped."""
    with _STRATA_LOCK:
        path = _strata_profiles().get(name)
        if not path:
            have = ", ".join(_strata_profiles()) or "none"
            raise RuntimeError(f"Strata has no profile {name!r} in {_strata_home()} (strata-{name}.json; "
                               f"profiles there: {have}). Set STRATA_HOME, or save the model's run config with Strata.")
        cfg = _strata_profile_cfg(name)
        if not cfg:
            raise RuntimeError(f"{path} is not a readable Strata run config.")
        if _strata_own_alive():
            if _STRATA["profile"] == name and _STRATA["base"] == base:
                return {"model_id": _STRATA["model_id"] or name, "started": False, "own": True}
            print(f"[Luna-LLMPromptAPI] Strata: stopping {_STRATA['profile']} to load {name}.")
            _strata_stop()
        elif _STRATA["proc"] is not None:
            _strata_stop(wait=False)  # the node's server ended by itself: forget it
        served = _strata_served(base)
        if served is not None:
            want = str(cfg.get("model_name") or name)
            hit = next((m for m in (want, name) if m in served), None)
            if hit:
                return {"model_id": hit, "started": False, "own": False}
            raise RuntimeError(f"A server this node did not start answers at {base} with "
                               f"{', '.join(served) or 'no model'}, not {name}. Stop it, or set server_url to a "
                               f"free port.")
        model_id, secs = _strata_start(name, path, cfg, base)
        return {"model_id": model_id, "started": True, "own": True, "load_s": secs}


def _send_strata(base_url: str, model: str, messages: list[dict], sampling: dict, output_format: str,
                 stop_sequences: list[str], timeout: float, reasoning_effort: str, unload_after_run: bool) -> str:
    """A Strata write: load the profile (or use the server that is up), write through its OpenAI-compatible chat,
    unload. unload_after_run ends the node's own server, whichever of its runs started it (the last shot of a
    batch frees the card), and also when the write fails; a server the node did not start is never stopped."""
    base = _strata_base(base_url)
    up = _strata_ensure(model, base)
    effort, profile = _strata_effort(model, reasoning_effort), _strata_profile_cfg(model)
    budget = rules.strata_budget(model, effort or "", profile)  # Strata closes Qwen4's thinking there
    sampling = dict(sampling)
    extra: dict[str, Any] = {"reasoning_budget_tokens": budget} if budget else {}
    # Its max_tokens counts the thinking too.
    sampling["max_tokens"] = rules.reply_limit("Strata", model, effort or "", int(sampling.get("max_tokens") or 4096),
                                               profile=profile)
    unloaded = False
    try:
        raw = _send_chat_completion(
            provider="Strata", base_url=base, api_key=None, model=up["model_id"], messages=messages,
            sampling=sampling, output_format=output_format, stop_sequences=stop_sequences, timeout=timeout,
            extra_body=extra or None, reasoning_effort=effort or "default")
    finally:
        if up["own"] and unload_after_run:
            _strata_stop()
            unloaded = True
    state = ("unloaded" if unloaded else "loaded by this run, kept" if up["started"]
             else "loaded by this node, kept" if up["own"] else "already running, kept")
    load_s = up.get("load_s")
    print(f"[Luna-LLMPromptAPI] Strata | {up['model_id']} | reasoning={effort or 'profile default'}"
          + (f", budget {budget}" if budget else "") + (f" | load {load_s:.1f}s" if load_s else "") + f" | {state}")
    _note_run(load_s=round(load_s, 1) if load_s else None, model_state=state, level=effort or "profile default")
    if not raw.strip():
        st = _run_stats()
        raise RuntimeError(
            f"Strata returned no prompt: {up['model_id']} wrote {st.get('tokens_out')} tokens "
            f"({st.get('reasoning_tokens') or 0} of them thinking) and stopped ({st.get('finish') or 'no reason'}) "
            f"before the answer. Thinking at {effort or 'the profile level'}"
            + (f" has a {budget}-token budget" if budget else " has no budget")
            + f", and the request allowed {sampling.get('max_tokens')} tokens in all. Use a lower level (Fast = "
              f"thinking off), or raise Max answer length in the settings.")
    return raw


# ---------------------------------------------------------------------------
# The writer core (shared by the node and luna_writer_api)
# ---------------------------------------------------------------------------

# Routes that take audio (2026-10-12: the audio input is required).
# TESTED with a spoken clip 2026-10-12: Gemini API and agy yes; Grok API, OpenAI
# gpt-5.6 / gpt-6 chat and Codex CLI no; LM Studio's chat takes text + image only.
AUDIO_PROTOCOLS = ("gemini", "agy_cli")
_AUDIO_MAX_SECONDS = 15 * 60  # Gemini's limit for all audio in one prompt


def _api_takes_audio(provider: str, model_name: str) -> bool:
    """The route takes sound: its protocol is in AUDIO_PROTOCOLS and the model is a Gemini, no Gemma and none of
    Antigravity's Claude and GPT models (write_prompt_api refuses audio otherwise)."""
    cfg = PROVIDERS.get(provider) or {}
    name = (model_name or "").lower()
    return cfg.get("native_protocol") in AUDIO_PROTOCOLS and "gemma" not in name and not name.startswith(("claude", "gpt"))


def _refs_sounds_encode_note(sounds) -> str:
    """"" when every (label, AUDIO) refs sound encodes to WAV (_audio_to_wav), else one ASCII line naming the first
    that does not. The node checks this before it writes the brief, so a sound that cannot be sent is never named:
    one failure sends none of them (as a sound over the length limit does)."""
    for label, a in sounds:
        try:
            ok = bool(_audio_to_wav(a))
        except Exception as e:
            reason = str(e).encode("ascii", "replace").decode("ascii")
            return (f"The refs sounds are not sent: {label.split(' (')[0]} could not be encoded "
                    f"({type(e).__name__}: {reason}); the brief still names them.")
        if not ok:
            return (f"The refs sounds are not sent: {label.split(' (')[0]} could not be encoded (no samples); "
                    f"the brief still names them.")
    return ""


def _audio_parts(audio) -> list:
    """write_prompt_api's `audio` -> the senders' audio list, in order.

    `audio` is a ComfyUI AUDIO dict (the node's `audio` input, as always), or a list of AUDIO dicts and
    (label, AUDIO dict) pairs (the node adds the `refs` sounds this way, each with its label). An unlabelled
    sound gives its WAV bytes per batch item, as before; a labelled one gives (label, WAV bytes)."""
    if isinstance(audio, (list, tuple)):
        out = []
        for item in audio:
            if isinstance(item, (list, tuple)) and len(item) == 2 and isinstance(item[0], str):
                out += [(item[0], b) for b in _audio_to_wav(item[1])]
            else:
                out += _audio_to_wav(item)
        return out
    return _audio_to_wav(audio)


def _audio_to_wav(audio) -> list[bytes]:
    """A ComfyUI AUDIO dict ({"waveform": [B, C, T], "sample_rate"}) -> 16-bit WAV per batch item."""
    if not audio or not isinstance(audio, dict) or audio.get("waveform") is None:
        return []
    import io as _stdio  # module-level `io` is comfy_api.latest.io
    import wave
    import torch
    wav = audio["waveform"]
    rate = int(audio.get("sample_rate") or 44100)
    if getattr(wav, "ndim", 0) == 2:
        wav = wav.unsqueeze(0)
    clips = []
    for item in wav:
        if item.shape[-1] == 0:
            continue
        if item.shape[-1] / rate > _AUDIO_MAX_SECONDS:
            raise ValueError(f"The audio is {item.shape[-1] / rate / 60:.1f} min long; "
                             f"Gemini takes at most {_AUDIO_MAX_SECONDS // 60} min per prompt.")
        pcm = (item.float().clamp(-1, 1) * 32767).round().to(dtype=torch.int16)
        buf = _stdio.BytesIO()
        with wave.open(buf, "wb") as w:
            w.setnchannels(int(pcm.shape[0]))
            w.setsampwidth(2)
            w.setframerate(rate)
            w.writeframes(pcm.t().contiguous().numpy().tobytes())
        clips.append(buf.getvalue())
    return clips


def _video_route(provider: str, model_name: str, video, video_input_mode: str) -> tuple[dict, bool]:
    """(provider config, native_video). Raises the node's provider / video-mode errors."""
    cfg = PROVIDERS.get(provider)
    if not cfg:
        raise RuntimeError(f"Unknown provider: {provider!r}")
    if video_input_mode not in ("auto", "native_video", "sampled_frames"):
        raise ValueError(f"Unknown video input mode: {video_input_mode!r}")
    native_video = (video is not None and video_input_mode != "sampled_frames"
                    and cfg.get("native_protocol") == "gemini" and not cfg.get("vertex"))  # no Files API on Vertex
    if video is not None and video_input_mode == "native_video" and not native_video:
        raise ValueError("native_video is supported only by the Gemini provider (not Gemini (Vertex)); "
                         "select sampled_frames for this provider.")
    if native_video and "gemini" not in model_name.lower():
        raise ValueError("Native video requires a Gemini video-capable model; select sampled_frames for Gemma.")
    return cfg, native_video


def _local_facts(provider: str, model_name: str, server_url: str = "",
                 wake: bool = True) -> tuple[dict | None, dict | None]:
    """(Strata's run config, LM Studio's entry) for this model; None on every other route. wake: a run starts a stopped
    LM Studio, a question does not."""
    proto = (PROVIDERS.get(provider) or {}).get("native_protocol")
    if proto == "strata":
        return _strata_profile_cfg(model_name), None
    if proto == "lmstudio":
        base = _resolve_base_url(provider, server_url)
        # A question is asked without a press, so another address gets no token. A run sends it, as the user chose.
        own = base.rstrip("/") == str(PROVIDERS[provider].get("base_url") or "").rstrip("/")
        models = _lmstudio_models(base, _resolve_api_key(provider) if wake or own else "", wake=wake)
        return None, next((m for m in models if m.get("key") == model_name), None) or {}
    return None, None


def _lm_reasoning(record: dict | None) -> dict | None:
    return ((record or {}).get("capabilities") or {}).get("reasoning")


def _old_choice(provider: str, reasoning_effort: str, gemini_thinking_level: str) -> str:
    """The level the two old settings ask for, in writer_rules' words; "" = send nothing (effort "default")."""
    if provider in rules.GOOGLE:
        return {"none": "low", "": "low"}.get(str(gemini_thinking_level or "").lower(), str(gemini_thinking_level).lower())
    e = str(reasoning_effort or "").lower()
    return {"none": "off", "default": ""}.get(e, e)


def _failures_in_the_console(write):
    """One console line for a failed write: a caller such as Luna Director shows only part of the reason, and nothing
    else keeps it."""
    @functools.wraps(write)
    def run(**kwargs):
        try:
            return write(**kwargs)
        except Exception as exc:
            reason = " ".join(str(exc).split())
            try:
                key = _resolve_api_key(kwargs.get("provider", ""))
            except Exception:
                key = None
            if key:
                reason = reason.replace(key, "[key]")
            print(f"[Luna-LLMPromptAPI] FAILED | {kwargs.get('provider')} | {kwargs.get('model_name')} | {reason[:300]}")
            raise
    return run


@_failures_in_the_console
def write_prompt_api(
    *,
    provider: str,
    model_name: str,
    system_prompt: str = "None",
    custom_system_prompt: str = "",
    user_prompt: str = "",
    context: str = "",
    style: str = "",
    width: int = 0,
    height: int = 0,
    images_b64: list[str] | None = None,
    output_format: str = "text",
    split_output: bool = True,
    max_tokens: int = 0,
    temperature: float = 0.7,
    top_p: float = 0.9,
    top_k: int = 0,
    presence_penalty: float = 0.0,
    frequency_penalty: float = 0.0,
    seed: int = 0,
    stop_sequences: str = "",
    gemini_thinking_budget: int = 0,
    gemini_thinking_level: str = "None",
    enable_caching: bool = False,
    disable_thinking: bool = True,
    timeout_seconds: int = 120,
    auto_settings: bool = True,
    reasoning_effort: str = "low",
    server_url: str = "",
    validate: str = "off",
    frames: int = 0,
    video=None,
    video_input_mode: str = "auto",
    video_sample_frames: int = 32,
    gemini_video_fps: float = 2.0,
    quality: str = "custom",
    min_p: float = 0.0,
    repeat_penalty: float = 1.0,
    context_length: int = 8192,
    unload_after_run: bool = True,
    audio=None,
    asset_brief: str = "",
    labelled_images: list[tuple[str, str]] | None = None,
    reviewed_system_prompt: str | None = None,
    thinking: str | None = None,
    cache: str = "recommended",
) -> tuple[str, str, str]:
    """The Luna-LLMPromptAPI writer: build the messages, call the provider, clean and split.

    Returns (positive, negative, log). The node's execute() is this call plus its tensor
    work (image / sampled-frame encoding and the image-dims canvas fallback); luna_writer_api
    calls it in-process. Every default equals the node's widget default
    (tests/test_writer_api_core.py pins this).

    images_b64: base64 PNGs (the Claude CLI declares image/png). width/height drive the
    canvas block; no fallback to the images' size is made here. video: a VIDEO object, for
    native Gemini only; sampled frames go in images_b64, so video_sample_frames (the node's
    sampling setting) is not used here. disable_thinking is accepted and unused, as on the
    node. quality: a level from QUALITY_OPTIONS sets the reasoning level over the widgets;
    "custom" (the default here, so luna_writer_api callers are unchanged) keeps them.
    Figures of the run land in _run_stats() for the node face. min_p, repeat_penalty and
    unload_after_run are LM Studio's and Strata's; context_length is LM Studio's (a Strata
    profile carries its own). audio: a ComfyUI AUDIO dict, or a list
    of AUDIO dicts and (label, AUDIO dict) pairs (_audio_parts; the node's `refs` sounds, each
    sent right after its label), for the routes in AUDIO_PROTOCOLS only. labelled_images:
    (label, base64 PNG) pairs (the node's `refs` pictures and clip stills), sent after images_b64,
    each right after its label where the route allows text between images, else with the
    labels listed in attach order. thinking: "recommended" or a level of writer_rules.LEVELS, over
    quality, reasoning_effort and gemini_thinking_level; None leaves those three in charge.
    max_tokens: the longest answer, without the thinking; 0 is this node's own value for the route
    (writer_rules.answer_length). timeout_seconds: how long nothing may arrive. cache: "off" keeps the preset out of
    Claude's and OpenAI's cache; enable_caching is accepted and unused.
    What goes out is in _run_stats()["sent"], in the words the screens show.
    """
    _run_stats().clear()
    _note_run(model=model_name, model_reported=False)
    replacement = _google_retired(provider, model_name)
    if replacement:
        print(f"[Luna-LLMPromptAPI] Google retired {model_name} on {provider}; sending {replacement} instead.")
        model_name = replacement
    cfg, native_video = _video_route(provider, model_name, video, video_input_mode)
    if video is not None and not native_video:
        raise ValueError("write_prompt_api takes `video` only for native Gemini; "
                         "send sampled frames as images_b64 instead.")
    audio_clips = _audio_parts(audio)
    if audio_clips and cfg.get("native_protocol") not in AUDIO_PROTOCOLS:
        raise ValueError(
            f"{provider} cannot take audio. Audio input works with Gemini and Gemini (Antigravity) "
            "(tested 2026-10-12: Grok, OpenAI, Codex and LM Studio reject it). Pick one of those "
            "providers or disconnect the audio input.")
    if audio_clips and "gemma" in (model_name or "").lower():
        raise ValueError("Gemma on the Gemini API does not take audio; pick a Gemini model.")
    if audio_clips and not _api_takes_audio(provider, model_name):
        raise ValueError(f"{model_name} cannot take audio on {provider}; pick one of its Gemini models or disconnect the "
                         "audio input.")
    # The level: one answer for the request, the console, the node face and Luna Director.
    profile, lm_record = _local_facts(provider, model_name, server_url)
    have = rules.thinking(provider, model_name, profile=profile, reasoning=_lm_reasoning(lm_record))
    chosen = thinking
    if thinking is None:
        by_quality = _quality_settings(provider, model_name, quality)
        if by_quality is not None:
            reasoning_effort = by_quality.get("reasoning_effort", reasoning_effort)
            gemini_thinking_level = by_quality.get("gemini_thinking_level", gemini_thinking_level)
        chosen = _old_choice(provider, reasoning_effort, gemini_thinking_level)
    level = rules.resolve(have, chosen)[0] if chosen or thinking is not None else ""
    goes = rules.wire(provider, model_name, level)
    reasoning_effort = goes.get("reasoning_effort", "default")
    gemini_thinking_level = goes.get("gemini_thinking_level", "default")

    # The sampling, on local servers alone: the family's model card for the mode that runs, or the user's own values. An
    # API model gets none, its maker's own applies.
    card = _auto_sampling(provider, model_name, reasoning_effort, server_url,
                          pictures=bool(images_b64) or bool(labelled_images),
                          lmstudio_record=lm_record) if auto_settings and rules.takes_sampling(provider) else None
    own = not auto_settings and rules.takes_sampling(provider)
    if card:
        temperature, top_p, top_k = card["temperature"], card["top_p"], card["top_k"]
        presence_penalty, frequency_penalty = card["presence_penalty"], 0.0
        # min_p / repetition_penalty: only LM Studio and Strata take them, so only their senders read them.
        min_p = card.get("min_p", min_p)
        repeat_penalty = card.get("repetition_penalty", repeat_penalty)
    keep = cache != "off"
    max_tokens = rules.answer_length(provider, max_tokens)
    sent = rules.sent(provider, model_name, chosen, reply=max_tokens, own_sampling=own, card=bool(card),
                      profile=profile, reasoning=_lm_reasoning(lm_record), keep=keep, wait=timeout_seconds)
    timeout = sent["wait_seconds"]
    if not level and have.options:
        sent["thinking"] = "the maker's own"
    _note_run(sent=sent, level=sent["thinking"], quality=(quality or "custom").lower())
    print(f"[Luna-LLMPromptAPI] {provider} | {model_name} | thinking={sent['thinking']}"
          + (f" ({sent['note']})" if sent["note"] else "") + f" | {sent['summary']}"
          + (f" | temp={temperature}, top_p={top_p}, top_k={top_k}, presence_penalty={presence_penalty}"
             if card or own else ""))

    base_url = _resolve_base_url(provider, server_url)
    if cfg.get("needs_auth") and (server_url or "").strip():
        print(f"[Luna-LLMPromptAPI] server_url ignored for {provider}: its key goes only to {base_url}")
    # Keys are NEVER passed via node widgets — read only from env / .env
    resolved_key = _resolve_api_key(provider)
    if cfg.get("needs_auth") and not resolved_key:
        spec = cfg.get("env_var")
        names = spec if isinstance(spec, list) else [spec or "<none>"]
        primary = names[0]
        alt_text = f" (or any of: {', '.join(names[1:])})" if len(names) > 1 else ""
        env_path = _comfyui_root() / ".env"
        raise RuntimeError(
            f"{provider} requires an API key. Two ways to set it:\n"
            f"  1. Set the {primary} environment variable{alt_text} BEFORE launching ComfyUI "
            f"(env vars set after ComfyUI starts are NOT picked up by Easy-Install builds), OR\n"
            f"  2. Create a .env file at {env_path} with the line:\n"
            f"     {primary}=your_key_here\n\n"
            f"The node intentionally has NO api_key widget — widget values are saved to "
            f"workflow JSON and would leak the key if you shared the workflow.\n\n"
            f"Check the ComfyUI startup log for '[Luna-LLMPromptAPI] API key environment check:' "
            f"to see exactly which keys this Python process sees."
        )

    # Resolve system prompt
    if custom_system_prompt and custom_system_prompt.strip():
        sys_prompt = custom_system_prompt.strip()
    elif system_prompt and system_prompt != "None":
        prompts = load_system_prompts()
        sys_prompt = prompts.get(_canonical_preset_title(system_prompt), "")
    else:
        sys_prompt = ""
    # A negative only where the system prompt asks for one (asks_for_negative), read before the tails below add
    # their own [NEGATIVE] marker.
    do_split = bool(split_output) and asks_for_negative(sys_prompt)

    # Grok: use json_schema with strict=true to guarantee positive/negative
    # split — text format instructions are unreliable with Grok.
    # Detected here (before tails are appended) so we can choose the right tail.
    grok_pair_schema: dict | None = None
    # Only for a system prompt that asks for a negative, with split on (do_split): "|" plus the word "negative"
    # also matched MinimaxH3 Image T2I, which says "no negative prompt", and Grok then wrote one (2026-12-05).
    if provider == "Grok (xAI)" and output_format == "text" and do_split:
        grok_pair_schema = {
            "type": "json_schema",
            "json_schema": {
                "name": "prompt_pair",
                "strict": True,
                "schema": {
                    "type": "object",
                    "properties": {
                        "positive": {
                            "type": "string",
                            "description": "The positive image generation prompt",
                        },
                        "negative": {
                            "type": "string",
                            "description": "The negative image generation prompt",
                        },
                    },
                    "required": ["positive", "negative"],
                    "additionalProperties": False,
                },
            },
        }

    # Output-format directive (light hint; JSON is also forced at API level via response_format)
    if reviewed_system_prompt is not None:
        # Preserve the reviewed preset verbatim, including across file changes between review and execution.
        if (not sys_prompt or sys_prompt != reviewed_system_prompt or custom_system_prompt
                or output_format != "text" or split_output):
            raise ValueError("The reviewed text preset changed. Review it again before writing.")
    elif output_format == "json":
        sys_prompt += (
            "\n\nReturn only the final prompt as a valid JSON object. "
            "No preface, no explanations, no markdown fences."
        )
    elif output_format == "list":
        sys_prompt += (
            "\n\nOutput only the numbered list as specified. "
            "No preface, no explanations, no markdown fences. "
            "Keep every item on its own numbered line."
        )
    elif sys_prompt:
        if grok_pair_schema:
            # Tell Grok to fill JSON fields — "no JSON" would contradict the schema
            sys_prompt += (
                "\n\nOutput the positive prompt in the \"positive\" field "
                "and the negative prompt in the \"negative\" field. "
                "No extra text outside the JSON."
            )
        else:
            sys_prompt += (
                "\n\nReturn only the final prompt text. "
                "No preface, no explanations, no JSON, no markdown fences."
            )
            # Authoritative positive/negative delimiter contract (identical to
            # the GGUF node). Labelled markers survive where a bare '|' gets
            # dropped; the shared parser strips them so outputs stay clean.
            if do_split:
                sys_prompt += (
                    "\n\nIf your instructions produce a NEGATIVE prompt, format your entire "
                    "answer EXACTLY like this, each marker on its own line:\n"
                    "[POSITIVE]\n<the full positive prompt>\n[NEGATIVE]\n<the full negative prompt>\n"
                    "Write nothing before [POSITIVE] and nothing after the negative prompt. "
                    "If there is no negative prompt, write [POSITIVE] then your prompt and stop."
                )

    if sys_prompt:  # also behind a reviewed preset: Luna Director shows the note in its review
        sys_prompt += rules.brief_note(provider, model_name, level)

    # Canvas dims. The node's execute() has already applied its image-dims
    # fallback, so composition stays aspect-ratio-driven.
    eff_w, eff_h = width, height

    # Build user prompt — STABLE FIRST, VARIABLE LAST for cache friendliness.
    # LEAD with the aspect-ratio canvas profile, then STYLE -> USER REQUEST.
    stable_parts: list[str] = []
    if eff_w > 0 and eff_h > 0:
        canvas_block = _build_canvas_profile(eff_w, eff_h)
        if canvas_block:
            stable_parts.append(canvas_block)
    if style and style.strip():
        stable_parts.append(f"STYLE:\n{style.strip()}")

    variable_parts: list[str] = []
    # The picture inventory (Luna-H3-AssetLoader's asset_brief): which wired picture
    # is <Picture N>, at its true size. Variable: it changes with the pictures.
    if asset_brief and asset_brief.strip():
        variable_parts.append(f"PICTURES:\n{asset_brief.strip()}")
    # Upstream analysis (stage 1 of a two-stage graph). Variable, not stable: it changes every run.
    if context and context.strip():
        variable_parts.append(f"REFERENCE CONTEXT:\n{context.strip()}")
    if user_prompt and user_prompt.strip():
        variable_parts.append(f"USER REQUEST:\n{user_prompt.strip()}")

    all_parts = stable_parts + variable_parts
    final_user_prompt = "\n\n".join(all_parts) if all_parts else "Describe a scene vividly."

    # Vision content: base64 PNGs, already encoded by the caller. Empty
    # entries are dropped, as the node always did.
    images_b64 = [_limit_base64_picture(b) for b in (images_b64 or []) if b]
    labelled = [(label, _limit_base64_picture(b)) for label, b in (labelled_images or []) if b]
    media_log = ""
    if native_video:
        media_log = f"Video: native Gemini clip with embedded audio if present; sampling {gemini_video_fps:g} fps."

    # Build messages array
    messages: list[dict] = []
    if sys_prompt:
        messages.append({"role": "system", "content": sys_prompt})

    if images_b64 or labelled:
        user_content = _build_multimodal_user_content(final_user_prompt, images_b64, labelled)
        messages.append({"role": "user", "content": user_content})
    else:
        messages.append({"role": "user", "content": final_user_prompt})

    # Build sampling dict
    sampling: dict[str, Any] = {"max_tokens": max_tokens, "seed": int(seed)}
    local_sampling: dict[str, Any] = {}
    if card or own:
        sampling.update(temperature=float(temperature), top_p=float(top_p), top_k=int(top_k),
                        presence_penalty=float(presence_penalty), frequency_penalty=float(frequency_penalty))
        local_sampling = {"min_p": float(min_p), "repeat_penalty": float(repeat_penalty)}

    # Parse stop sequences
    stops: list[str] = []
    if stop_sequences and stop_sequences.strip():
        stops = [s.strip() for s in stop_sequences.split(",") if s.strip()]

    # Send the request — route Gemini through its native API for full
    # feature support (thinking_budget, safety, top_k, caching). Other
    # providers go through the OpenAI-compatible /v1/chat/completions path.
    _cli = cfg.get("native_protocol")
    if _cli in ("claude_cli", "codex_cli", "grok_cli"):
        _send = {"claude_cli": _send_claude_cli, "codex_cli": _send_codex_cli,
                 "grok_cli": _send_grok_cli}[_cli]
        raw = _send(model_name, messages, timeout, reasoning_effort)
    elif _cli == "agy_cli":
        raw = _send_agy_cli(model_name, messages, timeout, reasoning_effort,
                            audio=[(b, "wav") if isinstance(b, bytes) else (b[1], "wav", b[0])
                                   for b in audio_clips])
    elif _cli == "anthropic":
        raw = _send_anthropic(
            base_url=base_url, api_key=resolved_key, model=model_name, messages=messages,
            max_tokens=max_tokens, stop_sequences=stops, timeout=timeout,
            reasoning_effort=reasoning_effort, enable_caching=keep and rules.cache(provider, model_name) == "preset")
    elif _cli == "lmstudio":
        raw = _send_lmstudio(
            base_url=base_url, api_key=resolved_key, model=model_name, messages=messages,
            sampling={**sampling, **local_sampling},
            timeout=timeout, reasoning_effort=reasoning_effort,
            context_length=int(context_length), unload_after_run=bool(unload_after_run))
    elif _cli == "strata":
        raw = _send_strata(
            base_url=base_url, model=model_name, messages=messages,
            sampling={**sampling, **local_sampling},
            output_format=output_format, stop_sequences=stops, timeout=timeout,
            reasoning_effort=reasoning_effort, unload_after_run=bool(unload_after_run))
    elif cfg.get("native_protocol") == "gemini":
        # Google keeps the start of a prompt by itself, on both routes.
        raw = _send_gemini_native(
            base_url=base_url,
            api_key=resolved_key,
            model=model_name,
            messages=messages,
            sampling={**sampling, "max_tokens": sent["reply_limit"]},
            output_format=output_format,
            stop_sequences=stops,
            thinking_budget=gemini_thinking_budget,
            thinking_level=gemini_thinking_level,
            timeout=timeout,
            video=video if native_video else None,
            video_fps=gemini_video_fps,
            include_thoughts=thinking is not None or (quality or "custom").lower() != "custom",
            audio=audio_clips,
            vertex=bool(cfg.get("vertex")),
        )
    else:
        raw = _send_chat_completion(
            provider=provider,
            base_url=base_url,
            api_key=resolved_key,
            model=model_name,
            messages=messages,
            sampling=sampling,
            output_format=output_format,
            stop_sequences=stops,
            timeout=timeout,
            extra_body=None,
            response_format_override=grok_pair_schema,
            reasoning_effort=reasoning_effort,
            keep=keep,
        )

    if grok_pair_schema:
        # Grok returned a guaranteed JSON object — assemble positive|negative directly.
        # No text cleaning needed; the schema enforces clean string fields.
        try:
            pair = json.loads(raw)
            positive = str(pair.get("positive") or "").strip()
            negative = str(pair.get("negative") or "").strip()
            cleaned = f"{positive}|{negative}" if negative else positive
        except Exception as e:
            print(f"[Luna-LLMPromptAPI] Grok JSON parse failed ({e}), falling back to text cleaning")
            cleaned = clean_model_output(raw, OutputCleanConfig(mode="prompt")) or raw
            cleaned = normalize_prompt_separator(cleaned)
    elif output_format == "text":
        # The shared hardened split_positive_negative() below handles markers,
        # labels, pipe and JSON, so the old normalize-to-pipe pre-pass is gone.
        cleaned = clean_model_output(raw, OutputCleanConfig(mode="prompt")) or raw
    else:
        cleaned = raw

    # Split 'positive|negative' into the two outputs (or full text on
    # positive + empty negative when split_output is off / no pipe).
    positive, negative = split_positive_negative(cleaned, do_split)

    log = ""
    if negative_dropped(cleaned, do_split):
        log = NEGATIVE_UNASKED_NOTE if split_output else NEGATIVE_DROPPED_NOTE
        print(f"[Luna-LLMPromptAPI] {log}")
    if validate == "h3":
        positive, findings = validate_h3(positive, frames or None)
        report = format_log(positive, frames or None, findings)
        print(f"[Luna-LLMPromptAPI] {report}")
        log = f"{log}\n{report}" if log else report
    if media_log:
        print(f"[Luna-LLMPromptAPI] {media_log}")
        log = "\n".join(part for part in (media_log, log) if part)

    return positive, negative, log


# ---------------------------------------------------------------------------
# The Node
# ---------------------------------------------------------------------------

class LLMPromptAPINode(io.ComfyNode):
    """Prompt generation via OpenAI-compatible API (Gemini, Grok, Custom).

    Zero llama-cpp-python dependency. Just HTTP.
    """

    # Programmatic calls only. No widget or change to saved workflows.
    SUPPORTS_REVIEWED_PRESET = True

    @classmethod
    def define_schema(cls) -> io.Schema:
        prompts = load_system_prompts()
        prompt_names = ["None", *sorted(prompts, key=str.casefold)]
        providers = list(PROVIDERS.keys())
        default_provider = providers[0]

        # CRITICAL: ComfyUI validates the model_name value against this list
        # server-side. The JS extension changes the *visible* options when the
        # user picks a provider, but the validator uses what's returned here.
        # So we must return a SUPERSET of all possible model names across all
        # providers — otherwise picking e.g. a Grok model fails validation
        # because it isn't in Gemini's list.
        all_models: list[str] = []
        for prov_name, prov_cfg in PROVIDERS.items():
            all_models.extend(prov_cfg.get("fallback_models") or [])
        # The providers' live lists, so the JS dropdown's models pass server-side
        # validation. Cached: ComfyUI calls this on every queue, several times.
        all_models.extend(_schema_live_models())
        # LM Studio's last-seen models, for when its server is down at start.
        all_models.extend((_check_load().get("_lmstudio") or {}).get("models") or [])
        # Dedupe while preserving order
        seen: set[str] = set()
        model_options: list[str] = []
        for m in all_models:
            if m and m not in seen:
                seen.add(m)
                model_options.append(m)
        if not model_options:
            model_options = ["<no models available>"]

        return io.Schema(
            node_id="Luna-LLMPromptAPI",
            display_name="Luna-LLMPromptAPI",
            category="Luna-LLM-Tools",
            description=(
                "Prompt writing with cloud models (Gemini, Grok, OpenAI, Anthropic Claude), local models through "
                "LM Studio or Strata, your subscriptions (Claude Max, Codex, SuperGrok, Gemini via "
                "Antigravity) or any OpenAI-compatible server. Outputs positive / negative."
            ),
            inputs=[
                # ===== BASIC =====
                io.Combo.Input("provider", options=providers, default=default_provider,
                               tooltip="Which backend to call. Gemini / Grok / OpenAI / Anthropic = cloud APIs (need an API key in an env var or a .env at the ComfyUI root; Anthropic reads ANTHROPIC_API_KEY and spends your API credit, not the Claude Max subscription). LM Studio = local models through LM Studio's server (127.0.0.1:1234). Strata = local Qwen4 through Strata: the node starts the chosen profile on the run and stops it after (STRATA_CMD and STRATA_HOME in the environment or the .env; it never downloads). Claude (Max), Codex (ChatGPT), Grok (SuperGrok), Gemini (Antigravity) = your subscriptions through their CLIs. Custom = any OpenAI-compatible endpoint (set server_url)."),
                io.Combo.Input("model_name", options=model_options,
                               tooltip="Available models: the list fetched last, or the built-in names. The refresh button on the node asks the provider for its current models. A saved model that is not in the list still runs."),
                io.String.Input("server_url", default="",
                                tooltip="Server address for LM Studio, Strata and Custom. Cloud providers always use their own address, so your key goes only there."),
                io.Combo.Input("model_filter", options=["all", "text only", "vision", "multimodal"], default="all",
                               tooltip="Filter the model dropdown by capability. 'vision' shows models that accept images. 'multimodal' shows models accepting multiple input types."),
                io.Combo.Input("system_prompt", options=[*prompt_names, *PRESET_ALIASES], default=prompt_names[0],
                               extra_dict={"preset_aliases": PRESET_ALIASES},
                               tooltip="System prompt preset loaded from prompts/*.md. Choose None to use only custom_system_prompt."),
                io.String.Input("custom_system_prompt", multiline=True, default="",
                                tooltip="Override the preset. If non-empty, replaces whatever the preset would have been."),
                io.String.Input("user_prompt", multiline=True, default="",
                                tooltip="Your scene concept, subject, idea. Point at a picture with @image1, @image2 ... "
                                        "(@video1, @audio1 for clips and sounds): N is the card number on "
                                        "Luna-H3-AssetLoader or Luna-ImageLoader, else the place the picture is sent "
                                        "here (image frames, then refs). The PICTURES block shows the model each name's "
                                        "tag; an @ name left in positive or negative is replaced by that tag, and one "
                                        "with no such picture becomes words and a warning on log."),
                io.Combo.Input("output_format", options=["text", "json", "list"], default="text",
                               tooltip="text = plain prompt paragraph. json = forced JSON output. list = numbered multi-scene list (for LTX video tracks)."),
                io.Boolean.Input("split_output", default=True,
                                 tooltip="ON puts the negative on the negative output, but only with a preset that writes one (Prompt Architect (Negative), MOSS, SDXL, Pony, Illustrious). Any other preset gives an empty negative either way."),
                io.Int.Input("max_tokens", default=0, min=0, max=128000,
                             tooltip="The longest answer, in tokens. 0 = the node's own value: 16,384 on an API, 4,096 on a local "
                                     "server. A video prompt is about 1,700, a plan about 235 per scene. The thinking gets its "
                                     "own room on top. Only what is written is billed. The subscriptions do not read it."),
                io.Int.Input("seed", default=0, min=0, max=2**32 - 1,
                             tooltip="Random seed. 0 = non-deterministic (the provider picks). Cloud APIs treat this as best-effort. control after generate: fixed = the node keeps its last prompt while nothing else changes (no new API call); randomize = a new prompt every run."),

                # ===== ADVANCED (collapsed by default) =====
                io.Float.Input("temperature", default=0.7, min=0.0, max=2.0, step=0.05, advanced=True,
                               tooltip="Sampling randomness. Lower = focused, higher = creative. 0.7 is the sane default for prompt writing; 1.0 means the same brief writes a different prompt every run. Overridden when auto_settings is ON and the model family is known."),
                io.Float.Input("top_p", default=0.9, min=0.0, max=1.0, step=0.05, advanced=True,
                               tooltip="Nucleus sampling. Gemma 4: 0.95. Qwen 3 instruct: 0.8. Qwen-VL: 0.9. Overridden when auto_settings is ON."),
                io.Int.Input("top_k", default=0, min=0, max=200, advanced=True,
                             tooltip="Top-K. 0 = disabled. Gemini's native API genuinely honours it — that is why it survived the 2026-08-31 cleanup that removed min_p and repetition_penalty. Grok and OpenAI reject it and it is stripped automatically. OpenAI additionally only accepts sampling at reasoning_effort=none."),
                io.Float.Input("presence_penalty", default=0.0, min=-2.0, max=2.0, step=0.1, advanced=True,
                               tooltip="Discourages reusing tokens. Gemini's native API ignores it. On OpenAI GPT-5.6 it is accepted ONLY at reasoning_effort=none — at any other level it 400s, so the node strips it."),
                io.Float.Input("frequency_penalty", default=0.0, min=-2.0, max=2.0, step=0.1, advanced=True,
                               tooltip="Discourages repeating frequent tokens. 0.0 = disabled. Gemini's native API ignores it. On OpenAI GPT-5.6, same rule as presence_penalty — reasoning_effort=none only."),
                io.String.Input("stop_sequences", default="", advanced=True,
                                tooltip="Comma-separated strings that stop generation. Example: 'END,---,EOF'. Empty = default."),
                io.Int.Input("gemini_thinking_budget", default=0, min=0, max=24576, advanced=True,
                             tooltip="Gemini 2.5 and older only, which Google no longer gives to new users. Not read for any newer model."),
                io.Combo.Input("gemini_thinking_level", options=["None", "low", "medium", "high", "xhigh"], default="None", advanced=True,
                               tooltip="Replaced by `thinking` (2026-12-28) and no longer read. It stays so that saved workflows keep their widget positions."),
                io.Boolean.Input("enable_caching", default=False, advanced=True,
                                 tooltip="No longer read: the node keeps the preset where that pays (OpenAI, Claude), Google and xAI do it by themselves."),
                io.Boolean.Input("disable_thinking", default=True, advanced=True,
                                 tooltip="Strips any <think> reasoning from the OUTPUT as a safety net. For Gemini, set the thinking budget/level to 0/None to disable at the source."),
                io.Int.Input("timeout_seconds", default=120, min=5, max=3600, advanced=True,
                             tooltip="How many seconds may pass without anything arriving. A model that thinks or writes is never "
                                     "cut off, however long it takes."),
                io.Float.Input("vision_mp", default=2.0, min=0.0, max=8.0, step=0.1, advanced=True,
                               tooltip="The size of every picture that is sent, in megapixels. 2 is the most for any model, and 0 means 2. A smaller value saves tokens."),
                io.Combo.Input("validate", options=["off", "h3"], default="off", advanced=True,
                               tooltip="Check the output's format and report findings on the `log` output. 'h3' checks MiniMax H3 prompts: section names and order, no mixing of the 3-field and 6-section formats, shot numbering, cut timestamps, labels, dialogue tags. Only the S.SS in an alignment line is repaired, and only when `frames` is wired."),
                # NEW WIDGETS GO AT THE END OF THIS LIST, NEVER IN THE MIDDLE.
                # Saved workflows store widget values positionally, so inserting
                # one shifts every value after it and corrupts existing graphs.
                io.Boolean.Input("auto_settings", default=True, advanced=True,
                                 tooltip="ON = the node sets temperature / top_p / top_k / presence_penalty to the official values for the chosen model family, every run, ignoring the sliders above. Gemma 4: 1.0 / 0.95 / 64. Qwen 3 instruct: 0.7 / 0.8 / 20. Qwen-VL: 0.7 / 0.9 / 20. Gemini, Grok and OpenAI have no published table - for those the sliders are used as-is and the console says so. OFF = your slider values always."),
                io.Combo.Input("reasoning_effort", options=["none", "low", "medium", "high", "xhigh", "default"], default="low", advanced=True,
                               tooltip="Replaced by `thinking` (2026-12-28) and no longer read. It stays so that saved workflows keep their widget positions."),

                # ===== Optional connections =====
                io.String.Input("style", optional=True, force_input=True,
                                tooltip="Style description from an external node."),
                io.String.Input("context", optional=True, force_input=True,
                                tooltip="Upstream analysis from another node (e.g. a vision-reader Luna-LLMPrompt). Appended as its own labelled block ahead of your request."),
                io.Int.Input("width", optional=True, force_input=True,
                             tooltip="Image width - drives an aspect-ratio composition profile."),
                io.Int.Input("height", optional=True, force_input=True,
                             tooltip="Image height - drives an aspect-ratio composition profile."),
                io.Image.Input("image", optional=True, tooltip="Input image for vision-capable models."),
                io.Video.Input("video", optional=True, tooltip="Gemini native mode sends the clip including its audio. Sampled-frame mode sends still images only."),
                io.Audio.Input("audio", optional=True,
                               tooltip="An audio clip for the model to listen to (up to 15 min). Works with "
                                       "Gemini and Gemini (Antigravity); Grok, OpenAI, Codex, Claude and "
                                       "LM Studio cannot take audio and stop with a message."),
                io.Int.Input("frames", optional=True, force_input=True,
                             tooltip="The clip's real frame count, for `validate`. Lets S.SS and the cut times be checked against the actual duration instead of just their format."),
                io.Combo.Input("video_input_mode", options=["auto", "native_video", "sampled_frames"], default="auto",
                               tooltip="auto: native video with embedded audio for Gemini; sampled stills for other providers. native_video requires Gemini and a VIDEO object. sampled_frames discards audio."),
                io.Int.Input("video_sample_frames", default=32, min=1, max=256,
                             tooltip="Maximum evenly spaced still frames in sampled_frames mode. Separate from the target clip's frames validation input. Higher counts increase request size and cost."),
                io.Float.Input("gemini_video_fps", default=2.0, min=0.1, max=24.0, step=0.1,
                               tooltip="Gemini native video sampling rate, in frames per second. Audio remains in the uploaded clip. Higher rates increase token use; ignored in sampled_frames mode."),
                # Last in the list: saved workflows store widget values by
                # position. Optional so old API-format prompts still validate;
                # a missing value runs as "custom" (the execute() default).
                io.Combo.Input("quality", options=QUALITY_OPTIONS, default="fast", optional=True,
                               tooltip="Replaced by `thinking` (2026-12-28) and no longer read. It stays so that saved workflows keep their widget positions."),
                # LM Studio only (2026-10-12). Cloud providers reject min_p and
                # repeat penalties, so only the LM Studio route sends them.
                io.Float.Input("min_p", default=0.0, min=0.0, max=1.0, step=0.01, advanced=True,
                               tooltip="LM Studio and Strata only (Strata always gets it, 0 included). Minimum token probability. Overridden when auto_settings is ON and the model family is known."),
                io.Float.Input("repeat_penalty", default=1.0, min=1.0, max=2.0, step=0.01, advanced=True,
                               tooltip="LM Studio and Strata only. 1.0 = off. Overridden when auto_settings is ON and the model family is known."),
                io.Int.Input("context_length", default=8192, min=0, max=262144, step=1024, advanced=True,
                             tooltip="LM Studio only: the context to load a model with when this node loads it. 0 = the model's LM Studio default. A model that is already loaded (by you or Luna Bridge) is used as it is - a different value would make LM Studio load a second copy."),
                io.Boolean.Input("unload_after_run", default=True, advanced=True,
                                 tooltip="LM Studio and Strata. Strata: ON = stop the Strata server this node started after the run (the card is free again); OFF = keep it loaded for the next shots. A Strata server you started is never stopped. LM Studio: ON = unload the model after the run, but only if this run loaded it. A model that was already loaded stays loaded."),
                # Added last (2026-11-16): a socket-only input, so saved widget positions are unchanged.
                io.String.Input("asset_brief", optional=True, force_input=True,
                                tooltip="The asset_brief from Luna-H3-AssetLoader, Luna-H3-RefsOut or Luna-ImageLoader: each "
                                        "wired picture with its tag, true size and ratio, and the '@ names:' line mapping each "
                                        "@imageN / @videoN / @audioN to its tag. Sent as a PICTURES block, with that line written "
                                        "in the preset's tags, so the model knows which picture is which and each one's real "
                                        "shape even when the image batch is letterboxed."),
                # Added last (S7): a socket-only input, so saved widget positions are unchanged.
                io.Custom("LUNA_H3_REFS").Input(
                    "refs", optional=True,
                    tooltip="Pictures, clips and sounds to look at and listen to: wire Luna-ImageLoader `refs` or "
                            "Luna-H3-AssetLoader `refs`. Each picture is sent after the image and video media as "
                            "'Image N (role, WxH)' then the picture, each at its own size; vision_mp is the only "
                            "shrink. Each clip goes as 4 stills, first and last included, each after 'Video K, "
                            "frame F of N (WxH)', on every route that takes pictures. Its sounds (clip sounds, "
                            "sounds, song, vocal stem) go only on routes that take audio (Gemini, Gemini (Vertex) "
                            "and Gemini (Antigravity), no Gemma); the others still get their names, so @audioN "
                            "becomes its tag. Without a wired asset_brief, the brief in refs becomes the PICTURES block."),
                # Added last (2026-12-28). A workflow without it gets its level from the old widgets: on loading in
                # web/llm_prompt_api_legacy.mjs, for an API-format prompt in execute().
                io.Combo.Input("thinking", options=[rules.RECOMMENDED, "off", rules.ON, *rules.LEVELS[1:]],
                               default=rules.RECOMMENDED, optional=True,
                               tooltip="How long the model thinks before it writes: the quality cards set it. recommended = the "
                                       "level the model's maker recommends. A level the model does not have "
                                       "becomes the nearest, and the node says so. More thinking takes longer and costs "
                                       "more."),
                # Added last (2026-12-29); enable_caching, which was stored as off in every workflow, is no longer read.
                io.Combo.Input("cache", options=[rules.RECOMMENDED, "off"], default=rules.RECOMMENDED, optional=True,
                               tooltip="Claude's API and OpenAI only. recommended = the preset stays with the maker, 5 minutes "
                                       "at Claude and 30 at OpenAI, and the next run pays a fraction for it. off = nothing is "
                                       "kept. Google, xAI and the subscriptions do it by themselves."),
            ],
            outputs=[
                io.String.Output("positive", display_name="positive"),
                io.String.Output("negative", display_name="negative"),
                io.String.Output("log", display_name="log"),
            ],
        )

    @classmethod
    def fingerprint_inputs(cls, system_prompt: str = "None", custom_system_prompt: str = "", **kwargs):
        """Cached like any node (2026-11-27; it returned NaN and ran on every queue, whatever the seed).
        A fixed seed with the same inputs reuses the last prompt and calls no API; randomize changes the
        seed, so it runs. The preset is read from disk by name, so its text counts too: an edited preset runs."""
        text = (custom_system_prompt or "").strip()
        if not text and system_prompt and system_prompt != "None":
            text = load_system_prompts().get(_canonical_preset_title(system_prompt), "")
        return hashlib.sha256(text.encode("utf-8")).hexdigest()

    # ------------------------------------------------------------------
    # Entry point
    # ------------------------------------------------------------------

    @classmethod
    def validate_inputs(cls, model_name=None):
        """A saved workflow keeps its model, also one that is in no list yet. The provider refuses a name it does not have.
        None is a wired or a missing model: ComfyUI knows the first only during the run and reports the second itself."""
        if model_name is not None and (not model_name or model_name.startswith("<")):
            return "Choose a model first."
        return True

    @classmethod
    def execute(
        cls,
        provider: str,
        model_name: str,
        server_url: str,
        model_filter: str,
        system_prompt: str,
        custom_system_prompt: str,
        user_prompt: str,
        output_format: str,
        split_output: bool,
        max_tokens: int,
        temperature: float,
        top_p: float,
        top_k: int,
        presence_penalty: float,
        frequency_penalty: float,
        seed: int,
        stop_sequences: str,
        gemini_thinking_budget: int,
        gemini_thinking_level: str,
        enable_caching: bool,
        disable_thinking: bool,
        timeout_seconds: int,
        auto_settings: bool = True,
        # "low" so workflows saved BEFORE this widget existed also get the fast
        # path — they send no value, so this Python default is what they use.
        # Renamed from grok_reasoning_effort on 2026-08-31 when OpenAI joined;
        # the widget kept its position, so saved values still map correctly.
        reasoning_effort: str = "low",
        vision_mp: float = 2.0,
        validate: str = "off",
        style: str = "",
        context: str = "",
        width: int = 0,
        height: int = 0,
        image=None,
        video=None,
        frames: int = 0,
        video_input_mode: str = "auto",
        video_sample_frames: int = 32,
        gemini_video_fps: float = 2.0,
        quality: str | None = None,
        min_p: float = 0.0,
        repeat_penalty: float = 1.0,
        context_length: int = 8192,
        unload_after_run: bool = True,
        audio=None,
        asset_brief: str = "",
        refs=None,
        reviewed_system_prompt: str | None = None,
        thinking: str | None = None,
        cache: str | None = None,
    ):
        if cache is None and max_tokens == 4096:  # saved before 2026-12-29: the old default, nobody's choice
            max_tokens = 0
        if thinking is None:  # a prompt saved before the Thinking input
            saved = {"reasoning_effort": reasoning_effort, "gemini_thinking_level": gemini_thinking_level}
            if quality is not None:
                saved["quality"] = quality
            thinking = rules.legacy_thinking(provider, model_name, saved)
        # Provider and video-mode errors first, as before the writer core existed.
        _cfg, native_video = _video_route(provider, model_name, video, video_input_mode)

        # Effective canvas dims: wired width/height, else the input image's dims,
        # so composition is ALWAYS aspect-ratio-driven.
        eff_w, eff_h = width, height
        if (eff_w <= 0 or eff_h <= 0) and image is not None:
            try:
                eff_h, eff_w = int(image.shape[1]), int(image.shape[2])
            except Exception:
                pass

        # Vision content. Guard against a disabled/empty upstream (e.g. a bypassed
        # image loader): treat a missing or zero-length tensor as "no image" -> t2i.
        images_b64: list[str] = []
        if image is not None and getattr(image, "shape", (0,))[0] > 0:
            for i in range(image.shape[0]):
                img = _tensor_to_base64_png(image[i], max_mp=vision_mp)
                if img:
                    images_b64.append(img)
        n_image = len(images_b64)
        sampled_log = ""
        if video is not None and not native_video:
            if not 1 <= int(video_sample_frames) <= 256:
                raise ValueError("video_sample_frames must be between 1 and 256.")
            video_images = video.get_components().images if callable(getattr(video, "get_components", None)) else video
            sampled = _sample_video_frames(video_images, video_sample_frames)
            sampled_log = f"Video: {len(sampled)} sampled still frames; audio is not sent."
            for frame in sampled:
                img = _tensor_to_base64_png(frame, max_mp=vision_mp)
                if img:
                    images_b64.append(img)

        # The pictures in `refs`: each at its own shape (vision_mp is the only shrink),
        # with its "Image N (...)" label; write_prompt_api sends them after the media above.
        labelled_images = [(label, _tensor_to_base64_png(frame, max_mp=vision_mp))
                           for label, frame in _refs_pictures(refs)]
        labelled_images = [(label, b) for label, b in labelled_images if b]
        n_refs_pictures = len(labelled_images)
        pictures_log = ""
        if labelled_images:
            pictures_log = _pictures_log([("image", n_image), ("video", len(images_b64) - n_image),
                                          ("refs", len(labelled_images))])
        # The clips in `refs` as stills, after its pictures, each after its "Video K, frame F of N" label.
        stills = [(label, _tensor_to_base64_png(frame, max_mp=vision_mp)) for label, frame in _refs_stills(refs)]
        stills = [(label, b) for label, b in stills if b]
        labelled_images += stills

        # The sounds in `refs`, each after its label, on a route that takes audio only (the same check as the
        # `audio` input: AUDIO_PROTOCOLS, no Gemma). The refs song is left out when it is the wired `audio` itself.
        ref_sounds, hear_note = [], ""
        if _refs_sounds(refs) and _api_takes_audio(provider, model_name):
            ref_sounds = _refs_sounds(refs, audio)
            hear_note = _sounds_too_long(ref_sounds, _AUDIO_MAX_SECONDS) or _refs_sounds_encode_note(ref_sounds)
            if hear_note:
                ref_sounds = []
        send_audio = audio
        if ref_sounds:
            send_audio = ([audio] if audio is not None else []) + list(ref_sounds)
        refs_media_log = ""
        if stills or ref_sounds:
            refs_media_log = (f"From refs: {len(stills)} still(s) of {len({lab.split(',')[0] for lab, _ in stills})} "
                              f"clip(s), {len(ref_sounds)} sound(s).")

        # The user's @ names. Pictures sent, in order: the `image` frames, then the `refs` pictures (the sampled
        # video frames between them are a clip, not pictures). The PICTURES text with the map in the preset's row
        # goes in as the core's asset_brief; positive / negative are replaced after. The sounds are named on every
        # route: the writer needs their tags, not the sound itself.
        naming = _naming_prepare(asset_brief, refs, user_prompt, _preset_row(system_prompt, custom_system_prompt),
                                 n_image + n_refs_pictures, notes=[hear_note])

        positive, negative, log = write_prompt_api(
            provider=provider, model_name=model_name, system_prompt=system_prompt,
            custom_system_prompt=custom_system_prompt, user_prompt=user_prompt,
            context=context, style=style, width=eff_w, height=eff_h, images_b64=images_b64,
            output_format=output_format, split_output=split_output, max_tokens=max_tokens,
            temperature=temperature, top_p=top_p, top_k=top_k,
            presence_penalty=presence_penalty, frequency_penalty=frequency_penalty, seed=seed,
            stop_sequences=stop_sequences, gemini_thinking_budget=gemini_thinking_budget,
            gemini_thinking_level=gemini_thinking_level, enable_caching=enable_caching,
            disable_thinking=disable_thinking, timeout_seconds=timeout_seconds,
            auto_settings=auto_settings, reasoning_effort=reasoning_effort,
            server_url=server_url, validate=validate, frames=frames,
            video=video if native_video else None, video_input_mode=video_input_mode,
            video_sample_frames=video_sample_frames, gemini_video_fps=gemini_video_fps,
            thinking=thinking, cache=cache or rules.RECOMMENDED, min_p=min_p, repeat_penalty=repeat_penalty,
            context_length=context_length, unload_after_run=unload_after_run, audio=send_audio,
            asset_brief=naming["brief"] if naming["brief"] is not None else _refs_brief(asset_brief, refs),
            labelled_images=labelled_images, reviewed_system_prompt=reviewed_system_prompt,
        )
        if not positive.strip():
            # An empty prompt must not reach the sampler: it renders a picture without the brief.
            raise RuntimeError(f"{provider} returned no prompt ({model_name}). Nothing was passed on; "
                               f"see the console for the run.")
        # Sampled frames and refs pictures are this node's work, so their log lines are
        # added here, ahead of the validation report, as before.
        head = [line for line in (pictures_log, refs_media_log, sampled_log) if line]
        for line in head:
            print(f"[Luna-LLMPromptAPI] {line}")
        if head:
            log = "\n".join(head + ([log] if log else []))
        # The @ names: outputs replaced, and the naming lines lead the log (as on Luna-LLMPrompt).
        positive, negative, log = _naming_finish(naming, positive, negative, log, "Luna-LLMPromptAPI")

        # The node face reads these in onExecuted: the last-run line and its
        # "view thinking" link.
        stats = dict(_run_stats())
        reasoning = stats.pop("reasoning", "")
        stats.update(provider=provider, model=model_name)
        ui = {"llm_stats": [stats]}
        if reasoning:
            ui["llm_reasoning"] = [reasoning]
        return io.NodeOutput(positive, negative, log, ui=ui)


# ---------------------------------------------------------------------------
# ComfyUI registration
# ---------------------------------------------------------------------------

NODE_CLASS_MAPPINGS = {
    "Luna-LLMPromptAPI": LLMPromptAPINode,
}

NODE_DISPLAY_NAME_MAPPINGS = {
    "Luna-LLMPromptAPI": "Luna-LLMPromptAPI",
}
