"""Luna-VoiceLibrary and Luna-VoiceDialogue — ComfyUI V3 companion nodes for locked voices & dialogue.

Backed by one plain on-disk Voice Library (`luna.voice-card/v1`) using Google Vertex AI or
Gemini Developer API (`gemini-3.8-flash-tts`, prebuilt studio voices directly, no silent remixing).

Credentials come strictly from environment variables or `<ComfyUI root>/.env` via
`llm_prompt_api_node._load_env_file_keys()` (`VERTEX_API_KEY` + `VERTEX_PROJECT`, or `GEMINI_API_KEY`).
Keys never appear in widgets, workflows, receipts, or logs.
"""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import io as _io
import json
import os
from pathlib import Path
import re
import struct
import time
import wave

import torch
from comfy_api.latest import io

from . import luna_safe_io
from . import voice_library as vl
from .llm_prompt_api_node import _comfyui_root, _load_env_file_keys

try:
    import folder_paths
except Exception:  # pragma: no cover - test fallback
    folder_paths = None

try:
    from aiohttp import web
    import server
except Exception:  # pragma: no cover
    web = None
    server = None

MODES_LIBRARY = ["Use Saved Voice", "Create & Save Voice"]
REF_LENGTHS = ["auto (full solo / 5s duo)", "full", "5s_trim"]
MODES_DIALOGUE = [
    "1 Character",
    "2 Characters (Per-Line Stitch)",
    "2 Characters (Native Multi-Speaker)",
]


def _merged_env() -> dict[str, str]:
    merged = _load_env_file_keys()
    for k, v in os.environ.items():
        if v and v.strip():
            merged[k] = v.strip()
    return merged


def _resolve_tts_credentials(provider: str) -> tuple[str, str]:
    env = _merged_env()
    if provider == "Gemini (Vertex)":
        key = env.get("VERTEX_API_KEY", "").strip()
        project = env.get("VERTEX_PROJECT", "").strip()
        if not key:
            raise RuntimeError("Gemini (Vertex) requires VERTEX_API_KEY in environment or ComfyUI .env.")
        return key, project
    if provider == "Gemini":
        for name in ("GEMINI_API_KEY", "GOOGLE_API_KEY", "GOOGLE_GEMINI_API_KEY"):
            if env.get(name):
                return env[name].strip(), ""
        raise RuntimeError("Gemini requires GEMINI_API_KEY in environment or ComfyUI .env.")
    raise ValueError(f"Unsupported TTS provider: {provider!r}")


def _library_dir(override: str = "") -> Path:
    return vl.resolve_library_dir(override, comfy_root=_comfyui_root(), env=_merged_env())


def _library_options(override: str = "") -> list[str]:
    try:
        cards = vl.list_cards(_library_dir(override))
    except Exception:
        cards = []
    return [vl.NONE_OPTION, *[c["label"] for c in cards]]


def _wav_bytes_to_comfy_audio(raw_wav: bytes) -> dict:
    """Convert 16-bit PCM WAV bytes to a standard ComfyUI AUDIO dict ({waveform: [1, C, N], sample_rate})."""
    with wave.open(_io.BytesIO(raw_wav), "rb") as wf:
        sr = wf.getframerate()
        ch = wf.getnchannels()
        sw = wf.getsampwidth()
        nframes = wf.getnframes()
        raw = wf.readframes(nframes)
    if sw != 2:
        raise ValueError(f"Expected 16-bit PCM WAV, got {sw * 8}-bit.")
    vals = struct.unpack(f"<{nframes * ch}h", raw)
    tensor = torch.tensor(vals, dtype=torch.float32) / 32768.0
    tensor = tensor.reshape(nframes, ch).transpose(0, 1).unsqueeze(0).contiguous()  # [1, C, N]
    return {"waveform": tensor, "sample_rate": int(sr)}


def _preview_dir() -> Path:
    if folder_paths is not None:
        base = Path(folder_paths.get_temp_directory())
    else:
        base = _comfyui_root() / "temp"
    d = base / "luna_voice_previews"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _write_temp_preview(prefix: str, raw_wav: bytes) -> str:
    safe_prefix = re.sub(r"[^A-Za-z0-9_-]+", "_", str(prefix or "take"))[:32].strip("_") or "take"
    digest = hashlib.sha256(raw_wav).hexdigest()[:10]
    name = f"{safe_prefix}_{digest}.wav"
    luna_safe_io.require_bare_name(name)
    target = _preview_dir() / name
    target.write_bytes(raw_wav)
    return name


def _save_dialogue_take(take_name: str, raw_wav: bytes, receipt: dict) -> Path:
    if folder_paths is not None:
        out_root = Path(folder_paths.get_output_directory())
    else:
        out_root = _comfyui_root() / "output"
    folder = out_root / "Luna_Voices"
    folder.mkdir(parents=True, exist_ok=True)
    base = str(take_name or "").strip()
    if base:
        base = re.sub(r"\.wav$", "", base, flags=re.I)
        luna_safe_io.require_bare_name(base)
        stem = re.sub(r"[^A-Za-z0-9._-]+", "_", base).strip("._-") or "dialogue"
    else:
        stem = "dialogue_" + datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    wav_name = f"{stem}.wav"
    json_name = f"{stem}.json"
    luna_safe_io.require_bare_name(wav_name)
    luna_safe_io.require_bare_name(json_name)
    wav_path = folder / wav_name
    json_path = folder / json_name
    if not luna_safe_io.is_inside(wav_path, folder) or not luna_safe_io.is_inside(json_path, folder):
        raise RuntimeError("Refused save path outside ComfyUI output/Luna_Voices.")
    wav_path.write_bytes(raw_wav)
    receipt = {**receipt, "file": wav_name, "sha256": hashlib.sha256(raw_wav).hexdigest()}
    with json_path.open("w", encoding="utf-8") as fh:
        json.dump(receipt, fh, ensure_ascii=False, indent=2)
        fh.write("\n")
    return wav_path


def _emit_result(event_payload: dict) -> None:
    if server is not None and hasattr(server, "PromptServer") and getattr(server.PromptServer, "instance", None):
        try:
            server.PromptServer.instance.send_sync("luna_voice.result", event_payload)
        except Exception:
            pass


def _card_summary(card: dict, lib_dir: Path) -> dict:
    samples = card.get("samples") or {}
    full_info = samples.get("full") or {}
    short_info = samples.get("trim_5s") or {}
    has_full = (lib_dir / card["id"] / "full.wav").is_file()
    has_5s = (lib_dir / card["id"] / "trim_5s.wav").is_file()
    return {
        "id": card["id"],
        "label": card["label"],
        "character": card.get("character", ""),
        "speaker_id": card.get("speaker_id", "S1"),
        "project": card.get("project", "General"),
        "tags": card.get("tags", []),
        "voice": card.get("voice", ""),
        "model": card.get("model", ""),
        "provider": card.get("provider", ""),
        "character_direction": card.get("character_direction", ""),
        "common_direction": card.get("common_direction", ""),
        "has_full": has_full,
        "has_5s": has_5s,
        "full_s": full_info.get("duration_s"),
        "trim_5s_s": short_info.get("duration_s"),
    }


# ---------------------------------------------------------------------------
# Node 1: Luna-VoiceLibrary
# ---------------------------------------------------------------------------

class LunaVoiceLibrary(io.ComfyNode):
    @classmethod
    def define_schema(cls) -> io.Schema:
        options = _library_options()
        default_v1 = options[1] if len(options) > 1 else vl.NONE_OPTION
        return io.Schema(
            node_id="Luna-VoiceLibrary",
            display_name="Luna-VoiceLibrary",
            category="Luna-LLM-Tools",
            description=(
                "Manage, audition, create, and lock reusable character voices in a shared on-disk Voice Library "
                "(luna.voice-card/v1).\n\n"
                "- **Use Saved Voice ($0 offline):** Pick 1 or 2 saved characters and output their locked "
                "`LUNA_VOICE_CARD` bundles (for `Luna-VoiceDialogue`) plus clean WAV `AUDIO` references "
                "(for `MiniMaxH3ReferenceToVideo.ref_audio_0..1`) and a copy-ready `<Audio N>` Ref2VA prompt hint.\n"
                "- **Create & Save Voice (Vertex / Gemini TTS):** Audition any of the 30 prebuilt Gemini 3.8 studio "
                "voices with your vocal direction and neutral sample text. Automatically detects natural phrase "
                "boundaries for the ~5s multi-speaker trim. Saves to the library only when `save_to_library` is on."
            ),
            inputs=[
                io.Combo.Input(
                    "mode", options=MODES_LIBRARY, default="Use Saved Voice",
                    tooltip="Use Saved Voice runs offline ($0) from your Voice Library. Create & Save Voice calls "
                            "Gemini 3.8 TTS to audition or store a new locked character card.",
                ),
                io.Combo.Input(
                    "voice_1", options=options, default=default_v1,
                    tooltip="Primary saved character voice (S1). Outputs on voice_1 (for Luna-VoiceDialogue) and "
                            "ref_audio_1 (for MiniMaxH3ReferenceToVideo.ref_audio_0).",
                ),
                io.Combo.Input(
                    "voice_2", options=options, default=vl.NONE_OPTION,
                    tooltip="Optional second saved character voice (S2) for 2-character scenes. Outputs on voice_2 "
                            "(for Luna-VoiceDialogue) and ref_audio_2 (for MiniMaxH3ReferenceToVideo.ref_audio_1).",
                ),
                io.Combo.Input(
                    "ref_length", options=REF_LENGTHS, default="auto (full solo / 5s duo)",
                    tooltip="Which WAV to send on ref_audio_1 / ref_audio_2: 'auto' uses full.wav for 1 speaker and "
                            "trim_5s.wav for 2 speakers to stay under MiniMax H3's 15s combined ref_audio ceiling.",
                ),
                io.String.Input(
                    "create_character", default="", optional=True,
                    tooltip="Character display name for Create & Save Voice (e.g. 'Aelira').",
                ),
                io.String.Input(
                    "create_project", default="General", optional=True,
                    tooltip="Project or collection label shown in the library dropdown (e.g. 'Architect of Souls').",
                ),
                io.String.Input(
                    "create_tags", default="", optional=True,
                    tooltip="Optional comma-separated tags (e.g. 'female, warm, intimate').",
                ),
                io.Combo.Input(
                    "create_voice", options=vl.PREBUILT_VOICES, default="Gacrux", optional=True,
                    tooltip="Prebuilt Gemini 3.8 studio voice (used directly with no silent remixing).",
                ),
                io.String.Input(
                    "create_direction", multiline=True, default="", optional=True,
                    tooltip="Locked baseline vocal timbre, pitch, pace, and character delivery description.",
                ),
                io.String.Input(
                    "create_common_direction", multiline=True, default=vl.DEFAULT_COMMON_DIRECTION, optional=True,
                    tooltip="Shared recording cleanliness & cinematic realism direction.",
                ),
                io.String.Input(
                    "create_sample_text", multiline=True,
                    default="I remember the light falling through the windows. The room was quiet, and for a moment, everything felt exactly as it should.",
                    optional=True,
                    tooltip="Neutral ~18-24 word sample text (~7-10s spoken) used to generate the voice reference.",
                ),
                io.Boolean.Input(
                    "save_to_library", default=False, optional=True,
                    tooltip="Off = audition only without writing to the Voice Library. On = save card.json, full.wav, "
                            "and phrase-trimmed trim_5s.wav into the library.",
                ),
                io.Boolean.Input(
                    "overwrite_existing", default=False, optional=True,
                    tooltip="Allow replacing an existing voice card with the same character and Gemini voice.",
                ),
                io.Combo.Input(
                    "provider", options=vl.TTS_PROVIDERS, default="Gemini (Vertex)", optional=True,
                    tooltip="Gemini (Vertex) uses VERTEX_API_KEY + VERTEX_PROJECT (region global). Gemini uses GEMINI_API_KEY.",
                ),
                io.Combo.Input(
                    "model", options=vl.TTS_MODELS, default="gemini-3.8-flash-tts", optional=True,
                    tooltip="Gemini 3.8 TTS model used in Create & Save Voice mode.",
                ),
                io.String.Input(
                    "library_folder", default="", optional=True,
                    tooltip="Optional local folder path for the Voice Library. Blank uses LUNA_VOICE_LIBRARY from "
                            "ComfyUI .env, or <ComfyUI>/user/default/luna_voice_library.",
                ),
            ],
            outputs=[
                io.Custom("LUNA_VOICE_CARD").Output(
                    "voice_1",
                    tooltip="Primary locked voice card (S1). Wire into Luna-VoiceDialogue.voice_1.",
                ),
                io.Custom("LUNA_VOICE_CARD").Output(
                    "voice_2",
                    tooltip="Optional second locked voice card (S2). Wire into Luna-VoiceDialogue.voice_2.",
                ),
                io.Audio.Output(
                    "ref_audio_1",
                    tooltip="Primary clean reference WAV. Wire into MiniMaxH3ReferenceToVideo.ref_audio_0 or SaveAudio.",
                ),
                io.Audio.Output(
                    "ref_audio_2",
                    tooltip="Optional second clean reference WAV (None when voice_2 is unset). Wire into ref_audio_1.",
                ),
                io.String.Output(
                    "prompt_hint",
                    tooltip="Ready-to-paste MiniMax H3 Ref2VA <Audio N> subject_definitions, retention_analysis, and 15s budget status.",
                ),
                io.String.Output(
                    "log",
                    tooltip="Voice card details, durations, H3 ref_audio budget check, and saved library path.",
                ),
            ],
        )

    @classmethod
    def validate_inputs(cls, **kwargs):
        return True

    @classmethod
    def fingerprint_inputs(cls, mode="Use Saved Voice", voice_1="(none)", voice_2="(none)",
                           ref_length="auto (full solo / 5s duo)", library_folder="", save_to_library=False,
                           create_character="", create_voice="Gacrux", create_direction="",
                           create_sample_text="", **kwargs):
        if mode == "Create & Save Voice":
            return f"create|{time.time_ns()}"
        lib = _library_dir(library_folder)
        mtimes = []
        for sel in (voice_1, voice_2):
            if sel and sel != vl.NONE_OPTION:
                try:
                    c = vl.load_card(lib, sel)
                    p = lib / c["id"] / "card.json"
                    mtimes.append(f"{c['id']}:{p.stat().st_mtime_ns}")
                except Exception:
                    mtimes.append(f"missing:{sel}")
        return f"use|{ref_length}|{lib}|{'|'.join(mtimes)}"

    @classmethod
    def execute(
        cls,
        mode: str = "Use Saved Voice",
        voice_1: str = vl.NONE_OPTION,
        voice_2: str = vl.NONE_OPTION,
        ref_length: str = "auto (full solo / 5s duo)",
        create_character: str = "",
        create_project: str = "General",
        create_tags: str = "",
        create_voice: str = "Gacrux",
        create_direction: str = "",
        create_common_direction: str = vl.DEFAULT_COMMON_DIRECTION,
        create_sample_text: str = "",
        save_to_library: bool = False,
        overwrite_existing: bool = False,
        provider: str = "Gemini (Vertex)",
        model: str = "gemini-3.8-flash-tts",
        library_folder: str = "",
    ) -> io.NodeOutput:
        lib = _library_dir(library_folder)

        if mode == "Create & Save Voice":
            char_name = str(create_character or "").strip()
            sample_text = str(create_sample_text or "").strip()
            if not char_name:
                raise ValueError("Enter create_character (character name) in Create & Save Voice mode.")
            if not sample_text:
                raise ValueError("Enter create_sample_text (verbatim neutral sample) in Create & Save Voice mode.")

            api_key, project = _resolve_tts_credentials(provider)
            style = " ".join(p for p in (str(create_direction or "").strip(), str(create_common_direction or "").strip()) if p)
            text_part = {"text": sample_text, **({"speechMetadata": {"style": style}} if style else {})}
            speech_cfg = {"voiceConfig": {"voice": create_voice}}
            req_body = {
                "contents": [{"role": "user", "parts": [text_part]}],
                "generationConfig": {"responseModalities": ["AUDIO"], "speechConfig": speech_cfg},
            }
            raw_wav, mime, usage, endpoint = vl.synthesize_tts(
                provider=provider,
                model=model,
                text_parts=[text_part],
                speech_config=speech_cfg,
                api_key=api_key,
                project=project,
                region="global",
            )
            full_wav, full_meta, short_wav, short_meta = vl.auto_trim_voice_sample(raw_wav)
            tags = [t.strip() for t in str(create_tags or "").split(",") if t.strip()]

            if save_to_library:
                card = vl.save_card(
                    lib,
                    character=char_name,
                    voice=create_voice,
                    project=create_project,
                    tags=tags,
                    character_direction=create_direction,
                    common_direction=create_common_direction,
                    sample_text=sample_text,
                    exact_style=style,
                    request_body=req_body,
                    usage=usage,
                    raw_wav=raw_wav,
                    provider=provider,
                    model=model,
                    overwrite=overwrite_existing,
                    prebuilt_full_wav=full_wav,
                    prebuilt_short_wav=short_wav,
                    prebuilt_short_note=short_meta.get("phrase_boundary", ""),
                )
                status = f"Saved voice card '{card['id']}' to {lib / card['id']}"
            else:
                card = {
                    "schema": vl.CARD_SCHEMA,
                    "id": vl.slugify(char_name, create_voice),
                    "character": char_name,
                    "speaker_id": "S1",
                    "project": str(create_project or "General").strip() or "General",
                    "tags": tags,
                    "provider": provider,
                    "model": model,
                    "region": "global",
                    "remixed": False,
                    "voice": create_voice,
                    "character_direction": str(create_direction or "").strip(),
                    "common_direction": str(create_common_direction or vl.DEFAULT_COMMON_DIRECTION).strip(),
                    "sample_text": sample_text,
                    "exact_style": style,
                    "samples": {"full": full_meta, "trim_5s": short_meta},
                }
                card["label"] = vl.card_label(card)
                status = "Audition only (save_to_library is OFF — nothing written to Voice Library)"

            preview_full = _write_temp_preview(card["id"] + "_full", full_wav)
            preview_5s = _write_temp_preview(card["id"] + "_5s", short_wav)
            pick_short = ref_length == "5s_trim"
            chosen_wav = short_wav if pick_short else full_wav
            chosen_dur = short_meta["duration_s"] if pick_short else full_meta["duration_s"]
            hint, budget = vl.build_ref2va_prompt_hint(card, chosen_dur)
            log = "\n".join([
                status,
                f"Character: {card['character']} ({card['voice']}) | Model: {model} ({provider})",
                f"Full: {full_meta['duration_s']:.2f}s | 5s trim: {short_meta['duration_s']:.2f}s ({short_meta.get('phrase_boundary', '')})",
                f"Endpoint: {endpoint} | Tokens: {usage}",
            ])
            _emit_result({
                "node": "Luna-VoiceLibrary",
                "action": "saved" if save_to_library else "audition",
                "card_id": card["id"],
                "label": card["label"],
                "preview_full": preview_full,
                "preview_5s": preview_5s,
                "full_s": full_meta["duration_s"],
                "trim_5s_s": short_meta["duration_s"],
                "budget": budget,
                "refresh_library": bool(save_to_library),
            })
            return io.NodeOutput(
                card, None, _wav_bytes_to_comfy_audio(chosen_wav), None, hint, log,
            )

        # --- Offline Use Saved Voice mode ($0) ---
        card_1 = vl.load_card(lib, voice_1)
        has_v2 = bool(voice_2 and str(voice_2).strip() and str(voice_2).strip() != vl.NONE_OPTION)
        card_2 = vl.load_card(lib, voice_2) if has_v2 else None

        if ref_length == "full":
            prefer = "full"
        elif ref_length == "5s_trim":
            prefer = "trim_5s"
        else:
            prefer = "trim_5s" if card_2 is not None else "full"

        wav_1, used_1, dur_1 = vl.read_card_audio(lib, card_1, prefer=prefer)
        aud_1 = _wav_bytes_to_comfy_audio(wav_1)
        aud_2 = None
        dur_2 = 0.0
        used_2 = ""
        if card_2 is not None:
            wav_2, used_2, dur_2 = vl.read_card_audio(lib, card_2, prefer=prefer)
            aud_2 = _wav_bytes_to_comfy_audio(wav_2)

        hint, budget = vl.build_ref2va_prompt_hint(card_1, dur_1, card_2, dur_2)
        log_lines = [
            f"Voice Library (offline, $0): {lib}",
            f"S1: {card_1['label']} -> {used_1} ({dur_1:.2f}s)",
        ]
        if card_2 is not None:
            log_lines.append(f"S2: {card_2['label']} -> {used_2} ({dur_2:.2f}s)")
        log_lines.append(f"H3 combined ref_audio: {budget['combined_s']:.2f}s / {budget['limit_s']:.0f}s"
                         + (" [OVER 15s BUDGET]" if budget["over_budget"] else " [OK]"))
        _emit_result({
            "node": "Luna-VoiceLibrary",
            "action": "loaded",
            "v1": card_1["id"],
            "v2": card_2["id"] if card_2 else "",
            "budget": budget,
        })
        return io.NodeOutput(card_1, card_2, aud_1, aud_2, hint, "\n".join(log_lines))


# ---------------------------------------------------------------------------
# Node 2: Luna-VoiceDialogue
# ---------------------------------------------------------------------------

class LunaVoiceDialogue(io.ComfyNode):
    @classmethod
    def define_schema(cls) -> io.Schema:
        options = _library_options()
        default_v1 = options[1] if len(options) > 1 else vl.NONE_OPTION
        return io.Schema(
            node_id="Luna-VoiceDialogue",
            display_name="Luna-VoiceDialogue",
            category="Luna-LLM-Tools",
            description=(
                "Generate clean studio dialogue WAVs for 1 character or 2 characters using locked voices from "
                "`Luna-VoiceLibrary` (wired `voice_1`/`voice_2` cards) or standalone library dropdowns.\n\n"
                "- **1 Character:** Speaks `script` verbatim in `voice_1`'s locked Gemini voice + baseline direction + `scene_direction`.\n"
                "- **2 Characters (Per-Line Stitch):** Write turns as `S1: [acting note] Line` / `S2: Line` (or character names). "
                "Renders each turn in its locked voice, merges into one clean timeline WAV with `pause_ms` and per-speaker `gain_db`, "
                "and outputs isolated speaker stems + exact `timing_json`.\n"
                "- **2 Characters (Native Multi-Speaker):** Sends both locked speakers in a single Gemini multi-speaker call."
            ),
            inputs=[
                io.Combo.Input(
                    "mode", options=MODES_DIALOGUE, default="1 Character",
                    tooltip="1 Character for solo lines/monologues; 2 Characters (Per-Line Stitch) for exact pause/gain "
                            "control and isolated stems; 2 Characters (Native Multi-Speaker) for single-call banter.",
                ),
                io.String.Input(
                    "script", multiline=True,
                    default="S1: [softly] Who are you?\nS2: [warm smile] Someone who would very much like to meet you.",
                    tooltip="1 Character: plain spoken text (optional leading [acting note] stripped into style). "
                            "2 Characters: one turn per line prefixed with S1:/S2: or character names, with optional [acting note].",
                ),
                io.String.Input(
                    "scene_direction", multiline=True, default="", optional=True,
                    tooltip="Scene-specific emotion, distance, or pacing appended cleanly to each character's locked baseline direction.",
                ),
                io.Combo.Input(
                    "voice_1_select", options=options, default=default_v1,
                    tooltip="Primary locked voice from Voice Library (ignored when voice_1 socket is wired from Luna-VoiceLibrary).",
                ),
                io.Combo.Input(
                    "voice_2_select", options=options, default=vl.NONE_OPTION,
                    tooltip="Second locked voice from Voice Library for 2-character modes (ignored when voice_2 socket is wired).",
                ),
                io.Int.Input(
                    "pause_ms", default=450, min=0, max=5000, step=50, optional=True,
                    tooltip="Silence gap in milliseconds inserted between turns in Per-Line Stitch mode.",
                ),
                io.Float.Input(
                    "voice_1_gain_db", default=0.0, min=-18.0, max=12.0, step=0.5, optional=True,
                    tooltip="Speaker 1 level adjustment in dB for Per-Line Stitch mode.",
                ),
                io.Float.Input(
                    "voice_2_gain_db", default=0.0, min=-18.0, max=12.0, step=0.5, optional=True,
                    tooltip="Speaker 2 level adjustment in dB for Per-Line Stitch mode.",
                ),
                io.Combo.Input(
                    "provider", options=vl.TTS_PROVIDERS, default="Gemini (Vertex)", optional=True,
                    tooltip="Gemini (Vertex) uses VERTEX_API_KEY + VERTEX_PROJECT (region global). Gemini uses GEMINI_API_KEY.",
                ),
                io.Combo.Input(
                    "model", options=vl.TTS_MODELS, default="gemini-3.8-flash-tts", optional=True,
                    tooltip="Gemini 3.8 TTS model.",
                ),
                io.Boolean.Input(
                    "save_take", default=False, optional=True,
                    tooltip="Save the rendered WAV and JSON prompt/timing receipt (no keys) into ComfyUI output/Luna_Voices/.",
                ),
                io.String.Input(
                    "take_name", default="", optional=True,
                    tooltip="Optional filename stem (no folders) when save_take is enabled. Blank auto-timestamps.",
                ),
                io.String.Input(
                    "library_folder", default="", optional=True,
                    tooltip="Optional local Voice Library folder path (blank uses LUNA_VOICE_LIBRARY or ComfyUI default).",
                ),
                # Optional wired card inputs appended last so saved widget positions stay stable.
                io.Custom("LUNA_VOICE_CARD").Input(
                    "voice_1", optional=True,
                    tooltip="Optional locked voice card from Luna-VoiceLibrary.voice_1 (overrides voice_1_select).",
                ),
                io.Custom("LUNA_VOICE_CARD").Input(
                    "voice_2", optional=True,
                    tooltip="Optional second locked voice card from Luna-VoiceLibrary.voice_2 (overrides voice_2_select).",
                ),
            ],
            outputs=[
                io.Audio.Output(
                    "audio",
                    tooltip="Final clean dialogue WAV. Wire into SaveAudio, CreateVideo, or MiniMax H3 external audio lock.",
                ),
                io.Audio.Output(
                    "speaker_1_audio",
                    tooltip="Isolated Speaker 1 track (timeline-aligned in Per-Line Stitch; same as audio in 1 Character; None in Native Multi-Speaker).",
                ),
                io.Audio.Output(
                    "speaker_2_audio",
                    tooltip="Isolated Speaker 2 track (timeline-aligned in Per-Line Stitch; None in 1 Character or Native Multi-Speaker).",
                ),
                io.Float.Output(
                    "seconds",
                    tooltip="Exact rendered audio duration in seconds (wires into Luna-H3-Canvas or video duration sockets).",
                ),
                io.String.Output(
                    "timing_json",
                    tooltip="JSON list of turns with speaker, character, voice, start_s, end_s, duration_s, text, and style.",
                ),
                io.String.Output(
                    "log",
                    tooltip="Locked voice summary, turn count, exact duration, token usage, and saved path.",
                ),
            ],
        )

    @classmethod
    def validate_inputs(cls, **kwargs):
        return True

    @classmethod
    def execute(
        cls,
        mode: str = "1 Character",
        script: str = "",
        scene_direction: str = "",
        voice_1_select: str = vl.NONE_OPTION,
        voice_2_select: str = vl.NONE_OPTION,
        pause_ms: int = 450,
        voice_1_gain_db: float = 0.0,
        voice_2_gain_db: float = 0.0,
        provider: str = "Gemini (Vertex)",
        model: str = "gemini-3.8-flash-tts",
        save_take: bool = False,
        take_name: str = "",
        library_folder: str = "",
        voice_1: dict | None = None,
        voice_2: dict | None = None,
    ) -> io.NodeOutput:
        lib = _library_dir(library_folder)
        card_1 = voice_1 if isinstance(voice_1, dict) and voice_1.get("voice") else vl.load_card(lib, voice_1_select)
        need_v2 = mode != "1 Character"
        if need_v2:
            card_2 = voice_2 if isinstance(voice_2, dict) and voice_2.get("voice") else vl.load_card(lib, voice_2_select)
        else:
            card_2 = None

        api_key, project = _resolve_tts_credentials(provider)
        total_usage: list[dict] = []
        endpoint = ""

        if mode == "1 Character":
            line = str(script or "").strip()
            if not line:
                raise ValueError("Enter spoken text in script.")
            note = ""
            # Strip optional leading S1:/Name: or [acting note] if pasted from a 2-char script
            sm = re.match(r"^(?:S1|Speaker\s*1|" + re.escape(str(card_1.get("character", ""))) + r")\s*:\s*(.+)$", line, re.I | re.S)
            if sm and str(card_1.get("character", "")):
                line = sm.group(1).strip()
            nm = re.match(r"^\[([^\]]+)\]\s*(.+)$", line, re.S)
            if nm:
                note, line = nm.group(1).strip(), nm.group(2).strip()
            style = vl.compose_style(card_1, scene_direction, note)
            text_part = {"text": line, **({"speechMetadata": {"style": style}} if style else {})}
            raw_wav, _, usage, endpoint = vl.synthesize_tts(
                provider=provider,
                model=model,
                text_parts=[text_part],
                speech_config={"voiceConfig": {"voice": card_1["voice"]}},
                api_key=api_key,
                project=project,
                region="global",
            )
            total_usage.append(usage)
            final_wav, meta, _, _ = vl.auto_trim_voice_sample(raw_wav)
            dur = meta["duration_s"]
            audio_out = _wav_bytes_to_comfy_audio(final_wav)
            s1_out, s2_out = audio_out, None
            timings = [{
                "turn": 1, "speaker": "S1", "character": card_1.get("character", "Speaker 1"),
                "voice": card_1["voice"], "start_s": 0.0, "end_s": dur, "duration_s": dur,
                "text": line, "style": style,
            }]

        elif mode == "2 Characters (Per-Line Stitch)":
            turns = vl.parse_dialogue_script(script, card_1, card_2)
            rendered: list[tuple[int, bytes, str, str, str, str]] = []
            for turn in turns:
                card = card_1 if turn["slot"] == 1 else card_2
                style = vl.compose_style(card, scene_direction, turn["note"])
                text_part = {"text": turn["text"], **({"speechMetadata": {"style": style}} if style else {})}
                raw_wav, _, usage, endpoint = vl.synthesize_tts(
                    provider=provider,
                    model=model,
                    text_parts=[text_part],
                    speech_config={"voiceConfig": {"voice": card["voice"]}},
                    api_key=api_key,
                    project=project,
                    region="global",
                )
                total_usage.append(usage)
                clean_wav, _, _, _ = vl.auto_trim_voice_sample(raw_wav)
                rendered.append((turn["slot"], clean_wav, turn["text"], card.get("character", turn["character"]), card["voice"], style))
            final_wav, stem1_wav, stem2_wav, timings = vl.stitch_turns(
                rendered, pause_ms=int(pause_ms), gain_1_db=float(voice_1_gain_db), gain_2_db=float(voice_2_gain_db),
            )
            dur = vl.wav_stats(final_wav)["duration_s"]
            audio_out = _wav_bytes_to_comfy_audio(final_wav)
            s1_out = _wav_bytes_to_comfy_audio(stem1_wav)
            s2_out = _wav_bytes_to_comfy_audio(stem2_wav)

        else:  # 2 Characters (Native Multi-Speaker)
            turns = vl.parse_dialogue_script(script, card_1, card_2)
            text_parts = []
            for turn in turns:
                card = card_1 if turn["slot"] == 1 else card_2
                style = vl.compose_style(card, scene_direction, turn["note"])
                text_parts.append({
                    "text": turn["text"],
                    "speechMetadata": {"speaker": turn["speaker_id"], **({"style": style} if style else {})},
                })
            speech_cfg = {
                "multiSpeakerVoiceConfig": {
                    "speakerVoiceConfigs": [
                        {"speaker": "S1", "voiceConfig": {"voice": card_1["voice"]}},
                        {"speaker": "S2", "voiceConfig": {"voice": card_2["voice"]}},
                    ]
                }
            }
            raw_wav, _, usage, endpoint = vl.synthesize_tts(
                provider=provider,
                model=model,
                text_parts=text_parts,
                speech_config=speech_cfg,
                api_key=api_key,
                project=project,
                region="global",
            )
            total_usage.append(usage)
            final_wav, meta, _, _ = vl.auto_trim_voice_sample(raw_wav)
            dur = meta["duration_s"]
            audio_out = _wav_bytes_to_comfy_audio(final_wav)
            s1_out, s2_out = None, None
            timings = [
                {
                    "turn": i + 1, "speaker": t["speaker_id"], "character": t["character"],
                    "voice": (card_1 if t["slot"] == 1 else card_2)["voice"],
                    "start_s": None, "end_s": None, "duration_s": None,
                    "text": t["text"], "note": t["note"],
                }
                for i, t in enumerate(turns)
            ]

        timing_json = json.dumps(timings, ensure_ascii=False, indent=2)
        preview_name = _write_temp_preview(take_name or "dialogue", final_wav)
        saved_path = ""
        if save_take:
            receipt = {
                "schema": "luna.voice-dialogue/v1",
                "created_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                "mode": mode,
                "provider": provider,
                "model": model,
                "region": "global",
                "endpoint": endpoint,
                "voice_1": {"id": card_1.get("id", ""), "character": card_1.get("character", ""), "voice": card_1["voice"]},
                **({"voice_2": {"id": card_2.get("id", ""), "character": card_2.get("character", ""), "voice": card_2["voice"]}} if card_2 else {}),
                "scene_direction": str(scene_direction or "").strip(),
                "pause_ms": int(pause_ms),
                "voice_1_gain_db": float(voice_1_gain_db),
                "voice_2_gain_db": float(voice_2_gain_db),
                "duration_s": dur,
                "turns": timings,
                "usage": total_usage,
            }
            saved_path = str(_save_dialogue_take(take_name, final_wav, receipt))

        log_lines = [
            f"Mode: {mode} | Model: {model} ({provider}) | Duration: {dur:.2f}s",
            f"S1: {card_1.get('character', 'S1')} ({card_1['voice']})"
            + (f" | S2: {card_2.get('character', 'S2')} ({card_2['voice']})" if card_2 else ""),
            f"Turns: {len(timings)} | Endpoint: {endpoint}",
        ]
        if saved_path:
            log_lines.append(f"Saved: {saved_path}")
        _emit_result({
            "node": "Luna-VoiceDialogue",
            "mode": mode,
            "preview_take": preview_name,
            "duration_s": dur,
            "turns": len(timings),
            "saved_path": saved_path,
        })
        return io.NodeOutput(audio_out, s1_out, s2_out, float(dur), timing_json, "\n".join(log_lines))


# ---------------------------------------------------------------------------
# Guarded ComfyUI HTTP routes for inline audio audition & library refresh
# ---------------------------------------------------------------------------

async def _route_library(request):
    try:
        folder = str(request.rel_url.query.get("folder", "") or "").strip()
        lib = _library_dir(folder)
        cards = vl.list_cards(lib)
        return web.json_response({
            "library_dir": str(lib),
            "voices": [_card_summary(c, lib) for c in cards],
            "prebuilt_voices": vl.PREBUILT_VOICES,
            "default_common_direction": vl.DEFAULT_COMMON_DIRECTION,
        })
    except Exception as exc:
        return web.json_response({"error": str(exc)}, status=400)


async def _route_audio(request):
    try:
        q = request.rel_url.query
        folder = str(q.get("folder", "") or "").strip()
        card_id = str(q.get("id", "") or "").strip()
        kind = str(q.get("kind", "full") or "full").strip()
        lib = _library_dir(folder)
        path = vl.safe_card_audio_path(lib, card_id, kind)
        if not path.is_file():
            return web.json_response({"error": "Audio file not found."}, status=404)
        return web.Response(body=path.read_bytes(), content_type="audio/wav")
    except Exception as exc:
        return web.json_response({"error": str(exc)}, status=400)


async def _route_preview(request):
    try:
        name = str(request.rel_url.query.get("file", "") or "").strip()
        luna_safe_io.require_bare_name(name)
        pdir = _preview_dir()
        target = pdir / name
        if not luna_safe_io.is_inside(target, pdir):
            return web.json_response({"error": "Refused path outside preview directory."}, status=403)
        luna_safe_io.require_media(str(target), ("audio",))
        if not target.is_file():
            return web.json_response({"error": "Preview file not found."}, status=404)
        return web.Response(body=target.read_bytes(), content_type="audio/wav")
    except Exception as exc:
        return web.json_response({"error": str(exc)}, status=400)


def _register_routes() -> None:
    if web is None or server is None or not hasattr(server, "PromptServer"):
        return
    inst = getattr(server.PromptServer, "instance", None)
    if inst is None or not hasattr(inst, "routes"):
        return
    existing = {getattr(r, "path", None) for r in inst.routes}
    if "/luna_voice/library" not in existing:
        inst.routes.get("/luna_voice/library")(_route_library)
    if "/luna_voice/audio" not in existing:
        inst.routes.get("/luna_voice/audio")(_route_audio)
    if "/luna_voice/preview" not in existing:
        inst.routes.get("/luna_voice/preview")(_route_preview)


_register_routes()

NODE_CLASS_MAPPINGS = {
    "Luna-VoiceLibrary": LunaVoiceLibrary,
    "Luna-VoiceDialogue": LunaVoiceDialogue,
}
NODE_DISPLAY_NAME_MAPPINGS = {
    "Luna-VoiceLibrary": "Luna-VoiceLibrary",
    "Luna-VoiceDialogue": "Luna-VoiceDialogue",
}
