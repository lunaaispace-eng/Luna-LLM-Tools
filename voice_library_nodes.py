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

MODES_LIBRARY = ["Use Saved Voice", "Create & Save Voice", "Design & Save Voice"]
REF_LENGTHS = ["auto (full solo / 5s duo)", "full", "5s_trim"]
MODES_DIALOGUE = [
    "1 Character",
    "2 Characters (Per-Line Stitch)",
    "2 Characters (Native Multi-Speaker)",
    "3-4 Characters (Per-Line Stitch)",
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


def _auth_capabilities() -> dict[str, bool]:
    """Return safe boolean credential capabilities — never returns paths, keys, emails, or project IDs."""
    env = _merged_env()
    has_vertex_key = bool(env.get("VERTEX_API_KEY", "").strip())
    has_gemini_key = any(bool(env.get(k, "").strip()) for k in ("GEMINI_API_KEY", "GOOGLE_API_KEY", "GOOGLE_GEMINI_API_KEY"))
    has_vertex_oauth = False
    creds_path = env.get("GOOGLE_APPLICATION_CREDENTIALS", "").strip()
    if creds_path:
        try:
            luna_safe_io.refuse_unc(creds_path)
            p = Path(creds_path).expanduser()
            if p.is_file():
                meta = json.loads(p.read_text(encoding="utf-8"))
                has_vertex_oauth = isinstance(meta, dict) and meta.get("type") == "service_account"
        except Exception:
            has_vertex_oauth = False
    if not has_vertex_oauth:
        appdata = os.environ.get("APPDATA", "")
        if appdata and (Path(appdata) / "gcloud" / "application_default_credentials.json").is_file():
            has_vertex_oauth = True
    return {
        "has_vertex_oauth": has_vertex_oauth,
        "has_vertex_key": has_vertex_key,
        "has_gemini_key": has_gemini_key,
    }


def _resolve_voices_auth(provider: str) -> dict[str, str]:
    """Resolve auth credentials for Voices API / Interactions API on Vertex OAuth2 or prepaid Gemini API."""
    env = _merged_env()
    if provider == "Gemini (Vertex)":
        creds_path = env.get("GOOGLE_APPLICATION_CREDENTIALS", "").strip()
        project = env.get("VERTEX_PROJECT", "").strip()
        token, resolved_proj = vl.get_vertex_oauth_token(creds_path=creds_path, project_override=project)
        return {"provider": provider, "oauth_token": token, "project": resolved_proj, "api_key": ""}
    if provider == "Gemini":
        key, _ = _resolve_tts_credentials("Gemini")
        return {"provider": provider, "oauth_token": "", "project": "", "api_key": key}
    raise ValueError(f"Unsupported TTS provider: {provider!r}")


def _synthesize_single_or_multi(
    *,
    provider: str,
    model: str,
    turns: list[dict],
    speakers: list[dict],
    region: str = "global",
) -> tuple[bytes, str, dict, str]:
    """Route TTS synthesis cleanly across Vertex OAuth2, Vertex API key, and prepaid Gemini API key.

    - Vertex AI (`Gemini (Vertex)`): `v1beta1` `generateContent` with OAuth2 supports ALL voices
      (classic 30, extended 2,150+, and designed `voice_...` IDs); falls back to `VERTEX_API_KEY`
      for classic 30 prebuilt voices when no Service Account / ADC is configured.
    - Prepaid Gemini API (`Gemini`): uses `v1beta/interactions` for extended/designed voices and
      `v1beta/models/...:generateContent` for classic 30 voices.
    """
    all_classic = all(vl.is_classic_prebuilt_voice(str(s.get("voice") or "")) for s in speakers)
    caps = _auth_capabilities()

    text_parts: list[dict] = []
    for t in turns:
        meta: dict[str, str] = {}
        if t.get("speaker"):
            meta["speaker"] = str(t["speaker"])
        if t.get("style"):
            meta["style"] = str(t["style"])
        text_parts.append({"text": str(t.get("text") or ""), **({"speechMetadata": meta} if meta else {})})

    if len(speakers) == 1 and not speakers[0].get("speaker"):
        speech_cfg: dict = {"voiceConfig": {"voice": str(speakers[0]["voice"])}}
    else:
        speech_cfg = {
            "multiSpeakerVoiceConfig": {
                "speakerVoiceConfigs": [
                    {"speaker": str(s["speaker"]), "voiceConfig": {"voice": str(s["voice"])}}
                    for s in speakers
                ]
            }
        }

    if provider == "Gemini (Vertex)":
        use_oauth = (not all_classic) or (not caps["has_vertex_key"] and caps["has_vertex_oauth"])
        if use_oauth:
            auth = _resolve_voices_auth(provider)
            return vl.synthesize_tts(
                provider=provider,
                model=model,
                text_parts=text_parts,
                speech_config=speech_cfg,
                oauth_token=auth["oauth_token"],
                project=auth["project"],
                region=region,
            )
        api_key, project = _resolve_tts_credentials(provider)
        return vl.synthesize_tts(
            provider=provider,
            model=model,
            text_parts=text_parts,
            speech_config=speech_cfg,
            api_key=api_key,
            project=project,
            region=region,
        )

    # Prepaid Gemini Developer API ("Gemini")
    if not all_classic:
        auth = _resolve_voices_auth(provider)
        return vl.synthesize_tts_interactions(
            provider=provider,
            model=model,
            turns=turns,
            speakers=speakers,
            api_key=auth["api_key"],
            region=region,
        )
    api_key, _ = _resolve_tts_credentials(provider)
    return vl.synthesize_tts(
        provider=provider,
        model=model,
        text_parts=text_parts,
        speech_config=speech_cfg,
        api_key=api_key,
        region=region,
    )


def _record(lib: Path, *, provider: str, model: str, turns: list[dict], speakers: list[dict], take: str,
            reuse: bool = True) -> tuple[bytes, dict, str, bool]:
    """(WAV, usage, endpoint, kept): the recording made before for exactly this, else a new paid one, which is kept.

    reuse False records again and keeps the new one in its place."""
    key = vl.recording_key(provider=provider, model=model, turns=turns, speakers=speakers, take=take)
    before = vl.read_recording(lib, key) if reuse else None
    if before is not None:
        return before, {}, "", True
    raw_wav, _, usage, endpoint = _synthesize_single_or_multi(
        provider=provider, model=model, turns=turns, speakers=speakers, region="global")
    vl.write_recording(lib, key, raw_wav)
    return raw_wav, usage, endpoint, False


def _remove_unsaved_voice(lib: Path, kept: dict) -> str:
    """Remove a designed voice nobody saved from the Google project; "" or a log line when Google did not.

    It cannot be undone, so a voice that any card of the library uses is never removed."""
    if any(vl.card_voice_id(card) == kept["id"] for card in vl.list_cards(lib)):
        return ""
    try:
        auth = _resolve_voices_auth(kept["provider"])
        vl.delete_designed_voice(
            provider=kept["provider"], voice_id=kept["id"], api_key=auth["api_key"],
            oauth_token=auth["oauth_token"], project=auth["project"], region="global")
        return ""
    except Exception as exc:
        return (f"The earlier, unsaved voice {kept['id']} was not removed from your Google project: "
                f"{vl.scrub_secrets(str(exc))}")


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
        "voice_id": vl.card_voice_id(card),
        "voice_source": card.get("voice_source", "prebuilt"),
        "voice_meta": card.get("voice_meta") if isinstance(card.get("voice_meta"), dict) else {},
        "model": card.get("model", ""),
        "provider": card.get("provider", ""),
        "character_direction": card.get("character_direction", ""),
        "common_direction": card.get("common_direction", ""),
        "has_full": has_full,
        "has_5s": has_5s,
        "full_s": full_info.get("duration_s"),
        "trim_5s_s": short_info.get("duration_s"),
    }


def _lookup_cached_voice_meta(lib_dir: Path, provider: str, voice_id: str) -> dict | None:
    """Look up voice metadata from local cache (zero network calls) when casting an extended voice."""
    vid = str(voice_id or "").strip()
    if not vid:
        return None
    for prov in (provider, "Gemini (Vertex)", "Gemini"):
        try:
            cache_path = vl._catalog_cache_path(lib_dir, prov)
            if not cache_path.is_file():
                continue
            cached = json.loads(cache_path.read_text(encoding="utf-8"))
            for item in cached.get("voices") or []:
                if str(item.get("id") or "").lower() == vid.lower():
                    return item
        except Exception:
            continue
    return None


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
                "Manage, cast, design, audition, and lock reusable character voices in a shared on-disk Voice Library "
                "(luna.voice-card/v1).\n\n"
                "- **Use Saved Voice ($0 offline):** Pick 1 or 2 saved characters and output their locked "
                "`LUNA_VOICE_CARD` bundles (for `Luna-VoiceDialogue`) plus clean WAV `AUDIO` references "
                "(for `MiniMaxH3ReferenceToVideo.ref_audio_0..1`) and a copy-ready `<Audio N>` Ref2VA prompt hint.\n"
                "- **Create & Save Voice (Cast from 2,150+ voices):** Browse & filter all 2,150+ Vertex/Gemini studio "
                "voices (or the 30 classic prebuilt voices) by language, gender, pitch, and description, audition with "
                "your direction & sample text, and save to the library when `save_to_library` is on.\n"
                "- **Design & Save Voice (Custom persona):** Describe permanent vocal traits (age, texture, accent, "
                "warmth) to create a persistent custom `voice_...` ID on Vertex AI or Gemini API, audition immediately, "
                "and lock into your local Voice Library."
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
                # Appended optional inputs for Extended 2,150+ Voice Browser & Voice Design (keeps existing widget order stable).
                io.String.Input(
                    "extended_voice_id", default="", optional=True,
                    tooltip="Selected voice ID from the in-node 2,150-voice catalog browser (overrides create_voice when set).",
                ),
                io.Combo.Input(
                    "design_language", options=vl.DESIGN_LANGUAGES, default="en-US", optional=True,
                    tooltip="Language & regional accent code for Design & Save Voice (e.g. en-US, en-GB, ro-RO).",
                ),
                io.Combo.Input(
                    "design_gender", options=vl.DESIGN_GENDERS, default="female", optional=True,
                    tooltip="Gender trait for Design & Save Voice.",
                ),
                io.String.Input(
                    "design_prompt", multiline=True, default="", optional=True,
                    tooltip="Permanent vocal traits for Design & Save Voice (age, timbre, pitch, warmth, cadence, accent).",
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
                           create_sample_text="", extended_voice_id="", design_prompt="", **kwargs):
        if mode in ("Create & Save Voice", "Design & Save Voice"):
            return f"gen|{mode}|{time.time_ns()}"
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
        extended_voice_id: str = "",
        design_language: str = "en-US",
        design_gender: str = "female",
        design_prompt: str = "",
    ) -> io.NodeOutput:
        lib = _library_dir(library_folder)

        if mode == "Design & Save Voice":
            char_name = str(create_character or "").strip()
            d_prompt = str(design_prompt or "").strip() or str(create_direction or "").strip()
            if not char_name:
                raise ValueError("Enter create_character (character name) in Design & Save Voice mode.")
            if not d_prompt:
                raise ValueError("Enter design_prompt (permanent vocal traits) in Design & Save Voice mode.")

            v_label = f"Designed ({design_language})"
            if save_to_library:
                vl.refuse_existing_card(lib, char_name, v_label, overwrite_existing)

            # Saving keeps the voice that was listened to. A new one is designed only when none was, or the words changed.
            language = str(design_language or "en-US").strip()
            gender = str(design_gender or "female").strip().lower()
            key = vl.recording_key(provider=provider, model=model, name=char_name, prompt=d_prompt,
                                   language=language, gender=gender)
            earlier = vl.kept_audition(lib)
            note = ""
            if save_to_library and earlier and earlier["key"] == key:
                designed = earlier
            else:
                auth = _resolve_voices_auth(provider)
                designed = vl.create_designed_voice(
                    provider=provider,
                    model=model,
                    display_name=char_name,
                    design_prompt=d_prompt,
                    language_code=language,
                    gender=gender,
                    store=True,
                    api_key=auth["api_key"],
                    oauth_token=auth["oauth_token"],
                    project=auth["project"],
                    region="global",
                )
                vl.keep_audition(lib, key, provider, designed)
                if earlier and earlier.get("id") and earlier["id"] != designed["id"]:
                    note = _remove_unsaved_voice(lib, earlier)   # one unsaved voice in the project at most
            voice_id = designed["id"]
            sample_text = str(create_sample_text or "").strip()
            style = " ".join(p for p in (str(create_direction or "").strip(), str(create_common_direction or "").strip()) if p)
            raw_wav = designed["sample_wav"]
            usage = designed["usage"]
            endpoint = designed["endpoint"]

            # When locking to library and a neutral sample script is given, synthesize that exact sample in the new voice.
            if save_to_library and voice_id and sample_text:
                synth_wav, _, synth_usage, synth_ep = _synthesize_single_or_multi(
                    provider=provider,
                    model=model,
                    turns=[{"text": sample_text, **({"style": style} if style else {})}],
                    speakers=[{"voice": voice_id}],
                    region="global",
                )
                raw_wav = synth_wav
                usage = {"design": usage, "sample": synth_usage}
                endpoint = synth_ep

            if not raw_wav:
                raise RuntimeError("Voice Design returned no preview audio.")

            full_wav, full_meta, short_wav, short_meta = vl.auto_trim_voice_sample(raw_wav)
            tags = [t.strip() for t in str(create_tags or "").split(",") if t.strip()]
            v_meta = {
                "display_name": designed["display_name"],
                "language_code": designed["language_code"],
                "gender": designed["gender"],
                "design_prompt": d_prompt,
            }

            if save_to_library:
                card = vl.save_card(
                    lib,
                    character=char_name,
                    voice=v_label,
                    voice_source="designed",
                    voice_id=voice_id or v_label,
                    voice_meta=v_meta,
                    project=create_project,
                    tags=tags,
                    character_direction=str(create_direction or "").strip() or d_prompt,
                    common_direction=create_common_direction,
                    sample_text=sample_text or "(Voice Design preview)",
                    exact_style=style,
                    request_body=designed["request_body"],
                    usage=usage,
                    raw_wav=raw_wav,
                    provider=provider,
                    model=model,
                    overwrite=overwrite_existing,
                    prebuilt_full_wav=full_wav,
                    prebuilt_short_wav=short_wav,
                    prebuilt_short_note=short_meta.get("phrase_boundary", ""),
                )
                vl.forget_audition(lib)
                status = f"Designed & saved voice card '{card['id']}' ({voice_id}) to {lib / card['id']}"
            else:
                card = {
                    "schema": vl.CARD_SCHEMA,
                    "id": vl.slugify(char_name, "Designed"),
                    "character": char_name,
                    "speaker_id": "S1",
                    "project": str(create_project or "General").strip() or "General",
                    "tags": tags,
                    "provider": provider,
                    "model": model,
                    "region": "global",
                    "remixed": False,
                    "voice": v_label,
                    "voice_source": "designed",
                    "voice_id": voice_id or v_label,
                    "voice_meta": v_meta,
                    "character_direction": str(create_direction or "").strip() or d_prompt,
                    "common_direction": str(create_common_direction or vl.DEFAULT_COMMON_DIRECTION).strip(),
                    "sample_text": sample_text or "(Voice Design preview)",
                    "exact_style": style,
                    "samples": {"full": full_meta, "trim_5s": short_meta},
                }
                card["label"] = vl.card_label(card)
                status = ("Audition only (save_to_library is OFF — nothing written to Voice Library). "
                          "Turn it on to save exactly this voice; design again to replace it.")

            preview_full = _write_temp_preview(card["id"] + "_full", full_wav)
            preview_5s = _write_temp_preview(card["id"] + "_5s", short_wav)
            pick_short = ref_length == "5s_trim"
            chosen_wav = short_wav if pick_short else full_wav
            chosen_dur = short_meta["duration_s"] if pick_short else full_meta["duration_s"]
            hint, budget = vl.build_ref2va_prompt_hint(card, chosen_dur)
            log = "\n".join([
                status,
                *([note] if note else []),
                f"Character: {card['character']} | Voice ID: {voice_id or '(audition)'} | Model: {model} ({provider})",
                f"Full: {full_meta['duration_s']:.2f}s | 5s trim: {short_meta['duration_s']:.2f}s ({short_meta.get('phrase_boundary', '')})",
                f"Endpoint: {endpoint}",
            ])
            _emit_result({
                "node": "Luna-VoiceLibrary",
                "action": "saved" if save_to_library else "audition",
                "card_id": card["id"],
                "label": card["label"],
                "voice_id": voice_id,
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

        if mode == "Create & Save Voice":
            char_name = str(create_character or "").strip()
            sample_text = str(create_sample_text or "").strip()
            if not char_name:
                raise ValueError("Enter create_character (character name) in Create & Save Voice mode.")
            if not sample_text:
                raise ValueError("Enter create_sample_text (verbatim neutral sample) in Create & Save Voice mode.")

            chosen_voice_id = str(extended_voice_id or "").strip() or str(create_voice or "Gacrux").strip()
            catalog_meta = _lookup_cached_voice_meta(lib, provider, chosen_voice_id)
            voice_display = (
                str(catalog_meta.get("display_name") or "").strip()
                if isinstance(catalog_meta, dict) and catalog_meta.get("display_name")
                else chosen_voice_id
            )
            voice_source = (
                "designed"
                if (isinstance(catalog_meta, dict) and catalog_meta.get("type") == "prompted") or chosen_voice_id.startswith("voice_")
                else ("prebuilt" if vl.is_classic_prebuilt_voice(chosen_voice_id) else "extended")
            )
            style = " ".join(p for p in (str(create_direction or "").strip(), str(create_common_direction or "").strip()) if p)
            req_body = {
                "voice": chosen_voice_id,
                "model": model,
                "text": sample_text,
                **({"style": style} if style else {}),
            }
            if save_to_library:
                vl.refuse_existing_card(lib, char_name, voice_display, overwrite_existing)
            # Listening records; saving keeps the recording that was listened to.
            raw_wav, usage, endpoint, kept = _record(
                lib,
                provider=provider,
                model=model,
                turns=[{"text": sample_text, **({"style": style} if style else {})}],
                speakers=[{"voice": chosen_voice_id}],
                take="cast",
                reuse=bool(save_to_library),
            )
            full_wav, full_meta, short_wav, short_meta = vl.auto_trim_voice_sample(raw_wav)
            tags = [t.strip() for t in str(create_tags or "").split(",") if t.strip()]

            if save_to_library:
                card = vl.save_card(
                    lib,
                    character=char_name,
                    voice=voice_display,
                    voice_source=voice_source,
                    voice_id=chosen_voice_id,
                    voice_meta=catalog_meta if isinstance(catalog_meta, dict) else None,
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
                    "id": vl.slugify(char_name, voice_display),
                    "character": char_name,
                    "speaker_id": "S1",
                    "project": str(create_project or "General").strip() or "General",
                    "tags": tags,
                    "provider": provider,
                    "model": model,
                    "region": "global",
                    "remixed": False,
                    "voice": voice_display,
                    "voice_source": voice_source,
                    "voice_id": chosen_voice_id,
                    **({"voice_meta": catalog_meta} if isinstance(catalog_meta, dict) else {}),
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
                f"Character: {card['character']} ({voice_display} / {chosen_voice_id}) | Model: {model} ({provider})",
                f"Full: {full_meta['duration_s']:.2f}s | 5s trim: {short_meta['duration_s']:.2f}s ({short_meta.get('phrase_boundary', '')})",
                "The recording you listened to, no new call." if kept else f"Endpoint: {endpoint} | Tokens: {usage}",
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
                "Generate clean studio dialogue WAVs for 1 to 4 characters using locked voices from "
                "`Luna-VoiceLibrary` (wired `voice_1..voice_4` cards) or standalone library dropdowns.\n\n"
                "- **1 Character:** Speaks `script` verbatim in `voice_1`'s locked voice + baseline direction + `scene_direction`.\n"
                "- **2 Characters (Per-Line Stitch):** Write turns as `S1: [acting note] Line` / `S2: Line` (or character names). "
                "Renders each turn in its locked voice, merges into one clean timeline WAV with `pause_ms` and per-speaker `gain_db`, "
                "and outputs isolated speaker stems + exact `timing_json`.\n"
                "- **2 Characters (Native Multi-Speaker):** Sends both locked speakers in a single Gemini multi-speaker call.\n"
                "- **3-4 Characters (Per-Line Stitch):** Ensemble scenes using `S1:`..`S4:` (or character names) with per-speaker gains "
                "and 4 timeline-aligned audio stems (`speaker_1_audio`..`speaker_4_audio`)."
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
                # Appended optional inputs for 3-4 Character Stitch mode (preserves all existing widget positions).
                io.Combo.Input(
                    "voice_3_select", options=options, default=vl.NONE_OPTION, optional=True,
                    tooltip="Third locked voice from Voice Library for 3-4 Character Stitch mode (ignored when voice_3 socket is wired).",
                ),
                io.Combo.Input(
                    "voice_4_select", options=options, default=vl.NONE_OPTION, optional=True,
                    tooltip="Optional fourth locked voice from Voice Library for 3-4 Character Stitch mode (ignored when voice_4 socket is wired).",
                ),
                io.Float.Input(
                    "voice_3_gain_db", default=0.0, min=-18.0, max=12.0, step=0.5, optional=True,
                    tooltip="Speaker 3 level adjustment in dB for 3-4 Character Stitch mode.",
                ),
                io.Float.Input(
                    "voice_4_gain_db", default=0.0, min=-18.0, max=12.0, step=0.5, optional=True,
                    tooltip="Speaker 4 level adjustment in dB for 3-4 Character Stitch mode.",
                ),
                io.Custom("LUNA_VOICE_CARD").Input(
                    "voice_3", optional=True,
                    tooltip="Optional third locked voice card from a second Luna-VoiceLibrary node (overrides voice_3_select).",
                ),
                io.Custom("LUNA_VOICE_CARD").Input(
                    "voice_4", optional=True,
                    tooltip="Optional fourth locked voice card from a second Luna-VoiceLibrary node (overrides voice_4_select).",
                ),
                # Appended last (2026-12-25), so saved widget positions stay stable.
                io.Int.Input(
                    "take", default=1, min=1, max=9999, step=1, optional=True,
                    tooltip="Every recorded line is kept: change the pause, a volume or save_take and you hear the same "
                            "performance, with no new call. A line whose words, voice or direction change is recorded "
                            "again by itself. Another number records all lines anew; going back to a number brings its "
                            "recordings back.",
                ),
            ],
            outputs=[
                io.Audio.Output(
                    "audio",
                    tooltip="Final clean dialogue WAV. Wire into SaveAudio, CreateVideo, or MiniMax H3 external audio lock.",
                ),
                io.Audio.Output(
                    "speaker_1_audio",
                    tooltip="Isolated Speaker 1 track (timeline-aligned in Stitch modes; same as audio in 1 Character; None in Native Multi-Speaker).",
                ),
                io.Audio.Output(
                    "speaker_2_audio",
                    tooltip="Isolated Speaker 2 track (timeline-aligned in Stitch modes; None in 1 Character or Native Multi-Speaker).",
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
                io.Audio.Output(
                    "speaker_3_audio",
                    tooltip="Isolated Speaker 3 track (timeline-aligned in 3-4 Character Stitch; None in 1-2 Character modes).",
                ),
                io.Audio.Output(
                    "speaker_4_audio",
                    tooltip="Isolated Speaker 4 track (timeline-aligned in 3-4 Character Stitch when S4 is active; otherwise None).",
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
        voice_3_select: str = vl.NONE_OPTION,
        voice_4_select: str = vl.NONE_OPTION,
        voice_3_gain_db: float = 0.0,
        voice_4_gain_db: float = 0.0,
        voice_3: dict | None = None,
        voice_4: dict | None = None,
        take: int = 1,
    ) -> io.NodeOutput:
        lib = _library_dir(library_folder)
        card_1 = voice_1 if isinstance(voice_1, dict) and vl.card_voice_id(voice_1) else vl.load_card(lib, voice_1_select)
        need_v2 = mode != "1 Character"
        if need_v2:
            card_2 = voice_2 if isinstance(voice_2, dict) and vl.card_voice_id(voice_2) else vl.load_card(lib, voice_2_select)
        else:
            card_2 = None

        is_ensemble = mode == "3-4 Characters (Per-Line Stitch)"
        card_3 = None
        card_4 = None
        if is_ensemble:
            if isinstance(voice_3, dict) and vl.card_voice_id(voice_3):
                card_3 = voice_3
            elif voice_3_select and str(voice_3_select).strip() != vl.NONE_OPTION:
                card_3 = vl.load_card(lib, voice_3_select)
            if isinstance(voice_4, dict) and vl.card_voice_id(voice_4):
                card_4 = voice_4
            elif voice_4_select and str(voice_4_select).strip() != vl.NONE_OPTION:
                card_4 = vl.load_card(lib, voice_4_select)

        total_usage: list[dict] = []
        endpoint = ""
        n_new = n_kept = 0
        spoken: dict[str, int] = {}

        def record(turns: list[dict], speakers: list[dict]) -> bytes:
            """The kept recording of these words, or a new one. The same words said twice are two recordings."""
            nonlocal endpoint, n_new, n_kept
            said = json.dumps([turns, speakers], sort_keys=True)
            spoken[said] = spoken.get(said, 0) + 1
            raw, usage, used, kept = _record(
                lib, provider=provider, model=model, turns=turns, speakers=speakers, take=f"{int(take)}.{spoken[said]}")
            if kept:
                n_kept += 1
            else:
                n_new += 1
                endpoint = used
                total_usage.append(usage)
            return raw

        s3_out = None
        s4_out = None

        if mode == "1 Character":
            line = str(script or "").strip()
            if not line:
                raise ValueError("Enter spoken text in script.")
            note = ""
            # Strip optional leading S1:/Name: or [acting note] if pasted from a multi-char script
            sm = re.match(r"^(?:S1|Speaker\s*1|" + re.escape(str(card_1.get("character", ""))) + r")\s*:\s*(.+)$", line, re.I | re.S)
            if sm and str(card_1.get("character", "")):
                line = sm.group(1).strip()
            nm = re.match(r"^\[([^\]]+)\]\s*(.+)$", line, re.S)
            if nm:
                note, line = nm.group(1).strip(), nm.group(2).strip()
            style = vl.compose_style(card_1, scene_direction, note)
            raw_wav = record([{"text": line, **({"style": style} if style else {})}], [{"voice": vl.card_voice_id(card_1)}])
            final_wav, meta, _, _ = vl.auto_trim_voice_sample(raw_wav)
            dur = meta["duration_s"]
            audio_out = _wav_bytes_to_comfy_audio(final_wav)
            s1_out, s2_out = audio_out, None
            timings = [{
                "turn": 1, "speaker": "S1", "character": card_1.get("character", "Speaker 1"),
                "voice": card_1.get("voice", vl.card_voice_id(card_1)),
                "start_s": 0.0, "end_s": dur, "duration_s": dur,
                "text": line, "style": style,
            }]

        elif mode in ("2 Characters (Per-Line Stitch)", "3-4 Characters (Per-Line Stitch)"):
            turns = vl.parse_dialogue_script(script, card_1, card_2, card_3, card_4)
            cards_by_slot = {1: card_1, 2: card_2, 3: card_3, 4: card_4}
            rendered: list[tuple[int, bytes, str, str, str, str]] = []
            for turn in turns:
                card = cards_by_slot[turn["slot"]]
                style = vl.compose_style(card, scene_direction, turn["note"])
                raw_wav = record([{"text": turn["text"], **({"style": style} if style else {})}],
                                 [{"voice": vl.card_voice_id(card)}])
                clean_wav, _, _, _ = vl.auto_trim_voice_sample(raw_wav)
                rendered.append((
                    turn["slot"], clean_wav, turn["text"],
                    card.get("character", turn["character"]),
                    card.get("voice", vl.card_voice_id(card)),
                    style,
                ))
            final_wav, stems, timings = vl.stitch_turns(
                rendered,
                pause_ms=int(pause_ms),
                gain_1_db=float(voice_1_gain_db),
                gain_2_db=float(voice_2_gain_db),
                gain_3_db=float(voice_3_gain_db),
                gain_4_db=float(voice_4_gain_db),
                return_four_stems=True,
            )
            dur = vl.wav_stats(final_wav)["duration_s"]
            audio_out = _wav_bytes_to_comfy_audio(final_wav)
            s1_out = _wav_bytes_to_comfy_audio(stems[0])
            s2_out = _wav_bytes_to_comfy_audio(stems[1])
            s3_out = _wav_bytes_to_comfy_audio(stems[2]) if card_3 is not None else None
            s4_out = _wav_bytes_to_comfy_audio(stems[3]) if card_4 is not None else None

        else:  # 2 Characters (Native Multi-Speaker)
            turns = vl.parse_dialogue_script(script, card_1, card_2)
            req_turns = []
            for turn in turns:
                card = card_1 if turn["slot"] == 1 else card_2
                style = vl.compose_style(card, scene_direction, turn["note"])
                req_turns.append({
                    "text": turn["text"],
                    "speaker": turn["speaker_id"],
                    **({"style": style} if style else {}),
                })
            raw_wav = record(req_turns, [
                {"speaker": "S1", "voice": vl.card_voice_id(card_1)},
                {"speaker": "S2", "voice": vl.card_voice_id(card_2)},
            ])
            final_wav, meta, _, _ = vl.auto_trim_voice_sample(raw_wav)
            dur = meta["duration_s"]
            audio_out = _wav_bytes_to_comfy_audio(final_wav)
            s1_out, s2_out = None, None
            timings = [
                {
                    "turn": i + 1, "speaker": t["speaker_id"], "character": t["character"],
                    "voice": (card_1 if t["slot"] == 1 else card_2).get("voice", ""),
                    "start_s": None, "end_s": None, "duration_s": None,
                    "text": t["text"], "note": t["note"],
                }
                for i, t in enumerate(turns)
            ]

        timing_json = json.dumps(timings, ensure_ascii=False, indent=2)
        preview_name = _write_temp_preview(take_name or "dialogue", final_wav)
        saved_path = ""
        if save_take:
            def _card_ref(c: dict) -> dict:
                return {"id": c.get("id", ""), "character": c.get("character", ""), "voice": c.get("voice", ""), "voice_id": vl.card_voice_id(c)}
            receipt = {
                "schema": "luna.voice-dialogue/v1",
                "created_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                "mode": mode,
                "provider": provider,
                "model": model,
                "region": "global",
                "endpoint": endpoint,
                "take": int(take),
                "voice_1": _card_ref(card_1),
                **({"voice_2": _card_ref(card_2)} if card_2 else {}),
                **({"voice_3": _card_ref(card_3)} if card_3 else {}),
                **({"voice_4": _card_ref(card_4)} if card_4 else {}),
                "scene_direction": str(scene_direction or "").strip(),
                "pause_ms": int(pause_ms),
                "voice_1_gain_db": float(voice_1_gain_db),
                "voice_2_gain_db": float(voice_2_gain_db),
                **({"voice_3_gain_db": float(voice_3_gain_db)} if card_3 else {}),
                **({"voice_4_gain_db": float(voice_4_gain_db)} if card_4 else {}),
                "duration_s": dur,
                "turns": timings,
                "usage": total_usage,
            }
            saved_path = str(_save_dialogue_take(take_name, final_wav, receipt))

        cast_parts = [f"S1: {card_1.get('character', 'S1')} ({card_1.get('voice', '')})"]
        for slot_i, c in ((2, card_2), (3, card_3), (4, card_4)):
            if c is not None:
                cast_parts.append(f"S{slot_i}: {c.get('character', f'S{slot_i}')} ({c.get('voice', '')})")
        log_lines = [
            f"Mode: {mode} | Model: {model} ({provider}) | Duration: {dur:.2f}s",
            " | ".join(cast_parts),
            f"Turns: {len(timings)} | Take {int(take)}: {n_new} recorded now, {n_kept} kept from before"
            + (f" | Endpoint: {endpoint}" if endpoint else ""),
        ]
        if saved_path:
            log_lines.append(f"Saved: {saved_path}")
        _emit_result({
            "node": "Luna-VoiceDialogue",
            "mode": mode,
            "preview_take": preview_name,
            "duration_s": dur,
            "turns": len(timings),
            "recorded": n_new,
            "kept": n_kept,
            "take": int(take),
            "saved_path": saved_path,
        })
        return io.NodeOutput(audio_out, s1_out, s2_out, float(dur), timing_json, "\n".join(log_lines), s3_out, s4_out)


# ---------------------------------------------------------------------------
# Guarded ComfyUI HTTP routes for inline audio audition, catalog & refresh
# ---------------------------------------------------------------------------

def _classic_catalog_fallback() -> list[dict]:
    return [
        {
            "id": name,
            "display_name": name,
            "type": "prebuilt",
            "language_code": "en-US",
            "region_code": "US",
            "accent": "Classic Studio",
            "persona": "Prebuilt Studio",
            "context": "",
            "gender": "",
            "pitch": "",
            "description": "Classic 30 Gemini 3.8 studio voice (works with VERTEX_API_KEY, Service Account, or GEMINI_API_KEY).",
        }
        for name in vl.PREBUILT_VOICES
    ]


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
            "auth": _auth_capabilities(),
        })
    except Exception as exc:
        return web.json_response({"error": vl.scrub_secrets(str(exc))}, status=400)


async def _route_catalog(request):
    """Return filtered 2,150+ Google Voices catalog (cached locally, zero secrets exposed)."""
    try:
        q = request.rel_url.query
        folder = str(q.get("folder", "") or "").strip()
        provider = str(q.get("provider", "Gemini (Vertex)") or "Gemini (Vertex)").strip()
        if provider not in vl.TTS_PROVIDERS:
            provider = "Gemini (Vertex)"
        refresh = str(q.get("refresh", "0") or "0").strip().lower() in ("1", "true", "yes")
        lang = str(q.get("lang", "") or "").strip()
        gender = str(q.get("gender", "") or "").strip()
        pitch = str(q.get("pitch", "") or "").strip()
        vtype = str(q.get("type", "") or "").strip()
        search = str(q.get("q", "") or "").strip()
        limit = int(q.get("limit", "80") or "80")

        lib = _library_dir(folder)
        caps = _auth_capabilities()
        can_extended = (
            (provider == "Gemini (Vertex)" and caps["has_vertex_oauth"])
            or (provider == "Gemini" and caps["has_gemini_key"])
        )

        notice = ""
        from_cache = True
        catalog_mode = "extended"

        if can_extended:
            # Prefer cache without acquiring a token when valid cache exists and refresh is not requested.
            cache_path = vl._catalog_cache_path(lib, provider)
            cached_voices = None
            if not refresh and cache_path.is_file():
                try:
                    raw_c = json.loads(cache_path.read_text(encoding="utf-8"))
                    if isinstance(raw_c.get("voices"), list) and raw_c["voices"] and (time.time() - float(raw_c.get("fetched_at") or 0)) < vl.CATALOG_CACHE_TTL_S:
                        cached_voices = raw_c["voices"]
                except Exception:
                    cached_voices = None

            if cached_voices is not None:
                all_voices = cached_voices
                from_cache = True
            else:
                auth = _resolve_voices_auth(provider)
                all_voices, from_cache = vl.load_cached_catalog(
                    lib,
                    provider=provider,
                    api_key=auth["api_key"],
                    oauth_token=auth["oauth_token"],
                    project=auth["project"],
                    force_refresh=refresh,
                )
        else:
            all_voices = _classic_catalog_fallback()
            catalog_mode = "classic_30"
            if provider == "Gemini (Vertex)":
                notice = "Showing 30 classic voices. Add GOOGLE_APPLICATION_CREDENTIALS (Service Account JSON) in ComfyUI .env to unlock all 2,150+ Vertex voices & Voice Design."
            else:
                notice = "Showing 30 classic voices. Add GEMINI_API_KEY in ComfyUI .env to unlock all 2,150+ Gemini voices & Voice Design."

        result = vl.filter_catalog(all_voices, lang=lang, gender=gender, pitch=pitch, voice_type=vtype, q=search, limit=limit)
        return web.json_response({
            **result,
            "provider": provider,
            "catalog_mode": catalog_mode,
            "from_cache": from_cache,
            "notice": notice,
            "auth": caps,
        })
    except Exception as exc:
        return web.json_response({"error": vl.scrub_secrets(str(exc))}, status=400)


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
    if "/luna_voice/catalog" not in existing:
        inst.routes.get("/luna_voice/catalog")(_route_catalog)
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
