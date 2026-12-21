"""Shared Voice Library, phrase-boundary trimmer, dialogue stitcher, and Gemini/Vertex TTS client.

Pure Python standard library (plus pack-local `luna_safe_io`), with zero ComfyUI imports so
unit tests and external tools (e.g. Luna Bridge) can use the exact same on-disk format.

On-disk library layout (`luna.voice-card/v1`):
    <library_root>/
      <Slug>/
        card.json      # character, voice, directions, sample metadata, SHA-256 (never API keys)
        full.wav       # clean full reference WAV (24 kHz mono 16-bit PCM)
        trim_5s.wav    # clean phrase-boundary ~5s trim for 2-3 speaker MiniMax H3 scenes
"""

from __future__ import annotations

import base64
from datetime import datetime, timezone
import hashlib
import io
import json
import math
import os
from pathlib import Path
import re
import struct
import tempfile
import urllib.error
import urllib.request
import wave

try:
    from . import luna_safe_io
except ImportError:  # pragma: no cover - direct import from tests
    import luna_safe_io

CARD_SCHEMA = "luna.voice-card/v1"
NONE_OPTION = "(none)"
H3_COMBINED_AUDIO_LIMIT_S = 15.0

TTS_PROVIDERS = ["Gemini (Vertex)", "Gemini"]
TTS_MODELS = ["gemini-3.8-flash-tts", "gemini-3.8-flash-lite-tts"]

# All 30 prebuilt Gemini 3.8 studio voices (no silent remixing).
PREBUILT_VOICES = [
    "Gacrux", "Algieba", "Kore", "Puck", "Zephyr", "Charon",
    "Fenrir", "Leda", "Orus", "Aoede", "Callirrhoe", "Autonoe",
    "Enceladus", "Iapetus", "Umbriel", "Despina", "Erinome", "Algenib",
    "Rasalgethi", "Laomedeia", "Achernar", "Alnilam", "Schedar", "Pulcherrima",
    "Achird", "Zubenelgenubi", "Vindemiatrix", "Sadachbia", "Sadaltager", "Sulafat",
]

DEFAULT_COMMON_DIRECTION = (
    "Cinematic realism, intimate conversational distance, natural breathing, emotionally restrained performance. "
    "Natural conversational delivery, emotionally neutral, intimate, clean studio recording. "
    "No music, ambience, artificial reverb or effects."
)

_SLUG_BAD = re.compile(r"[^A-Za-z0-9._-]+")
_RESERVED_WIN = re.compile(r"^(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\.|$)", re.I)


def slugify(character: str, voice: str) -> str:
    """Build a safe, human-readable folder name like 'Aelira--Gacrux'."""
    def clean(part: str, fallback: str) -> str:
        s = _SLUG_BAD.sub("-", str(part or "").strip()).strip(".-_")
        s = re.sub(r"-{2,}", "-", s)[:40].strip(".-_")
        return s or fallback

    slug = f"{clean(character, 'Voice')}--{clean(voice, 'Prebuilt')}"
    if _RESERVED_WIN.match(slug):
        slug = "_" + slug
    luna_safe_io.require_bare_name(slug)
    return slug


def resolve_library_dir(
    override: str = "",
    comfy_root: Path | None = None,
    env: dict[str, str] | None = None,
) -> Path:
    """Resolve the active voice library directory (override > LUNA_VOICE_LIBRARY > ComfyUI user default)."""
    env_map = env if env is not None else os.environ
    chosen = str(override or "").strip() or str(env_map.get("LUNA_VOICE_LIBRARY") or "").strip()
    if chosen:
        luna_safe_io.refuse_unc(chosen)
        return Path(chosen).expanduser()
    base = Path(comfy_root) if comfy_root is not None else Path(__file__).resolve().parent.parent.parent
    return base / "user" / "default" / "luna_voice_library"


def card_label(card: dict) -> str:
    """Readable dropdown label: 'Aelira · Gacrux [Architect of Souls]'."""
    character = str(card.get("character") or card.get("id") or "Voice").strip()
    voice = str(card.get("voice") or "").strip()
    project = str(card.get("project") or "").strip()
    head = f"{character} · {voice}" if voice else character
    return f"{head} [{project}]" if project else head


def _read_wav_pcm16_mono(raw_wav: bytes) -> tuple[list[int], int]:
    """Decode WAV bytes to mono 16-bit signed integer samples and sample rate."""
    with wave.open(io.BytesIO(raw_wav), "rb") as wf:
        sr = wf.getframerate()
        ch = wf.getnchannels()
        sw = wf.getsampwidth()
        nframes = wf.getnframes()
        frames = wf.readframes(nframes)
    if sw != 2:
        raise ValueError(f"Expected 16-bit PCM WAV, got {sw * 8}-bit.")
    vals = struct.unpack(f"<{nframes * ch}h", frames)
    if ch == 1:
        return list(vals), sr
    mono = [int(round(sum(vals[i:i + ch]) / ch)) for i in range(0, len(vals), ch)]
    return mono, sr


def _encode_wav_pcm16_mono(samples: list[int], sr: int) -> bytes:
    clamped = [max(-32767, min(32767, int(x))) for x in samples]
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(int(sr))
        wf.writeframes(struct.pack(f"<{len(clamped)}h", *clamped))
    return buf.getvalue()


def wrap_pcm_if_needed(raw: bytes, mime: str = "audio/wav") -> bytes:
    """Wrap raw 16-bit signed little-endian PCM (audio/L16) in a WAV header if needed."""
    if raw[:4] == b"RIFF":
        return raw
    sr = 24000
    for token in str(mime or "").split(";"):
        token = token.strip().lower()
        if token.startswith("rate="):
            try:
                sr = int(token.split("=", 1)[1])
            except ValueError:
                pass
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(raw)
    return buf.getvalue()


def wav_stats(raw_wav: bytes) -> dict:
    samples, sr = _read_wav_pcm16_mono(raw_wav)
    n = len(samples)
    peak = max((abs(x) for x in samples), default=0) / 32768.0
    rms = math.sqrt(sum(x * x for x in samples) / n) / 32768.0 if n else 0.0
    return {
        "duration_s": round(n / sr, 4) if sr else 0.0,
        "sample_rate": sr,
        "channels": 1,
        "bit_depth": 16,
        "peak_dbfs": round(20.0 * math.log10(max(peak, 1e-7)), 2),
        "rms_dbfs": round(20.0 * math.log10(max(rms, 1e-7)), 2),
        "size_bytes": len(raw_wav),
        "sha256": hashlib.sha256(raw_wav).hexdigest(),
    }


def trim_wav_bytes(
    raw_wav: bytes,
    start_s: float,
    end_s: float,
    fade_in_ms: float = 15.0,
    fade_out_ms: float = 20.0,
) -> tuple[bytes, dict]:
    """Trim WAV bytes to [start_s, end_s] with gentle cosine fades in silence margins."""
    samples, sr = _read_wav_pcm16_mono(raw_wav)
    nframes = len(samples)
    i0 = max(0, min(nframes, int(round(start_s * sr))))
    i1 = max(i0, min(nframes, int(round(end_s * sr))))
    seg = list(samples[i0:i1])
    n = len(seg)
    fi = min(n // 2, int(round(fade_in_ms * sr / 1000.0)))
    fo = min(n // 2, int(round(fade_out_ms * sr / 1000.0)))
    for k in range(fi):
        gain = 0.5 * (1.0 - math.cos(math.pi * k / fi))
        seg[k] = int(round(seg[k] * gain))
    for k in range(fo):
        gain = 0.5 * (1.0 - math.cos(math.pi * k / fo))
        idx = n - 1 - k
        seg[idx] = int(round(seg[idx] * gain))
    out_bytes = _encode_wav_pcm16_mono(seg, sr)
    meta = wav_stats(out_bytes)
    meta["source_start_s"] = round(i0 / sr, 4)
    meta["source_end_s"] = round(i1 / sr, 4)
    return out_bytes, meta


def auto_trim_voice_sample(raw_wav: bytes, target_short_s: float = 5.0) -> tuple[bytes, dict, bytes, dict]:
    """Trim excess leading/trailing silence for full.wav and cut a ~5s trim at a natural phrase pause."""
    samples, sr = _read_wav_pcm16_mono(raw_wav)
    nframes = len(samples)
    total_s = nframes / sr if sr else 0.0
    if nframes == 0 or total_s <= 0.2:
        stats = wav_stats(raw_wav)
        return raw_wav, stats, raw_wav, {**stats, "phrase_boundary": "Source shorter than 0.2s"}

    win = max(1, int(sr * 0.02))
    hop = max(1, int(sr * 0.01))
    rms_frames: list[tuple[float, float]] = []
    for pos in range(0, max(1, nframes - win + 1), hop):
        seg = samples[pos:pos + win]
        r = math.sqrt(sum(x * x for x in seg) / len(seg)) / 32768.0
        rms_frames.append((pos / sr, r))

    # Speech threshold: -38 dBFS (~0.0126)
    speech_thresh = 0.0126
    active = [t for t, r in rms_frames if r >= speech_thresh]
    if active:
        full_start = max(0.0, active[0] - 0.06)
        full_end = min(total_s, active[-1] + 0.14)
    else:
        full_start, full_end = 0.0, total_s

    full_wav, full_meta = trim_wav_bytes(raw_wav, full_start, full_end)

    # If the full clip is already <= target_short_s + 0.35s, reuse it cleanly.
    if full_meta["duration_s"] <= target_short_s + 0.35:
        short_meta = {**full_meta, "phrase_boundary": "Full clip already fits within 5s target."}
        return full_wav, full_meta, full_wav, short_meta

    # Find quiet runs (>= 0.10s below speech_thresh) inside full_wav coordinates.
    full_samples, _ = _read_wav_pcm16_mono(full_wav)
    fn = len(full_samples)
    f_dur = fn / sr
    f_rms: list[tuple[float, float]] = []
    for pos in range(0, max(1, fn - win + 1), hop):
        seg = full_samples[pos:pos + win]
        r = math.sqrt(sum(x * x for x in seg) / len(seg)) / 32768.0
        f_rms.append((pos / sr, r))

    pauses: list[tuple[float, float, float]] = []
    in_q = False
    q0 = 0.0
    for t, r in f_rms:
        if r < speech_thresh and not in_q:
            in_q = True
            q0 = t
        elif r >= speech_thresh and in_q:
            in_q = False
            if t - q0 >= 0.10:
                pauses.append((q0, t, t - q0))

    # Prefer a real silence pause whose cut point (start + 0.08s or midpoint) sits in [3.5s, 5.8s].
    candidates = []
    for p0, p1, plen in pauses:
        cut = min(p1 - 0.03, p0 + max(0.08, plen * 0.35))
        if 3.5 <= cut <= 5.8:
            candidates.append((abs(cut - target_short_s), cut, p0, p1, plen))

    if candidates:
        candidates.sort(key=lambda c: c[0])
        _, cut, p0, p1, plen = candidates[0]
        note = f"Natural silence pause ({p0:.2f}s-{p1:.2f}s, {plen:.2f}s gap)"
    else:
        # Fallback: lowest-RMS valley inside [3.5s, min(5.8s, f_dur - 0.1s)].
        hi = min(5.8, f_dur - 0.1)
        band = [(r, t) for t, r in f_rms if 3.5 <= t <= hi]
        if band:
            band.sort(key=lambda x: (x[0], abs(x[1] - target_short_s)))
            cut = band[0][1]
            note = f"Lowest-energy valley fallback at {cut:.2f}s (no clear silence pause in 3.5s-5.8s)"
        else:
            cut = min(target_short_s, f_dur)
            note = f"Direct {cut:.2f}s boundary fallback"

    short_wav, short_meta = trim_wav_bytes(full_wav, 0.0, cut, fade_in_ms=0.0, fade_out_ms=20.0)
    short_meta["source_start_s"] = full_meta["source_start_s"]
    short_meta["source_end_s"] = round(full_meta["source_start_s"] + cut, 4)
    short_meta["phrase_boundary"] = note
    return full_wav, full_meta, short_wav, short_meta


def list_cards(library_dir: Path) -> list[dict]:
    """Scan `<library_dir>/*/card.json` and return valid `luna.voice-card/v1` cards sorted by label."""
    if not library_dir.is_dir():
        return []
    cards: list[dict] = []
    for entry in sorted(library_dir.iterdir(), key=lambda p: p.name.lower()):
        if not entry.is_dir() or entry.name.startswith("."):
            continue
        card_file = entry / "card.json"
        if not card_file.is_file():
            continue
        try:
            data = json.loads(card_file.read_text(encoding="utf-8"))
        except Exception:
            continue
        if not isinstance(data, dict) or not data.get("voice"):
            continue
        data.setdefault("schema", CARD_SCHEMA)
        data["id"] = entry.name
        data["label"] = card_label(data)
        data["_dir"] = str(entry)
        cards.append(data)
    cards.sort(key=lambda c: c["label"].lower())
    return cards


def load_card(library_dir: Path, selector: str) -> dict:
    """Resolve a card by dropdown label, folder id, or character name."""
    sel = str(selector or "").strip()
    if not sel or sel == NONE_OPTION:
        raise ValueError("No voice selected.")
    cards = list_cards(library_dir)
    for card in cards:
        if sel in (card["label"], card["id"], card.get("character")):
            return card
    low = sel.lower()
    for card in cards:
        if low in (card["label"].lower(), card["id"].lower(), str(card.get("character", "")).lower()):
            return card
    raise ValueError(f"Voice {sel!r} was not found in {library_dir}.")


def safe_card_audio_path(library_dir: Path, card_id: str, kind: str = "full") -> Path:
    """Resolve a voice card's WAV safely inside library_dir (refuses traversal/non-audio)."""
    luna_safe_io.require_bare_name(card_id)
    fname = "trim_5s.wav" if kind in ("trim_5s", "5s_trim", "5s") else "full.wav"
    luna_safe_io.require_bare_name(fname)
    target = library_dir / card_id / fname
    if not luna_safe_io.is_inside(target, library_dir):
        raise RuntimeError(f"Refused path outside voice library: {card_id}/{fname}")
    luna_safe_io.require_media(str(target), ("audio",))
    return target


def read_card_audio(library_dir: Path, card: dict, prefer: str = "full") -> tuple[bytes, str, float]:
    """Read a card's WAV bytes, falling back to full.wav when trim_5s.wav is missing."""
    card_id = str(card["id"])
    wanted = "trim_5s" if prefer in ("trim_5s", "5s_trim", "5s") else "full"
    path = safe_card_audio_path(library_dir, card_id, wanted)
    used = wanted
    if not path.is_file() and wanted == "trim_5s":
        path = safe_card_audio_path(library_dir, card_id, "full")
        used = "full"
    if not path.is_file():
        raise FileNotFoundError(f"Voice audio file missing for {card_id}: {path.name}")
    raw = path.read_bytes()
    return raw, used, wav_stats(raw)["duration_s"]


def _atomic_write_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".card-", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, ensure_ascii=False, indent=2)
            fh.write("\n")
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def save_card(
    library_dir: Path,
    *,
    character: str,
    voice: str,
    project: str,
    tags: list[str],
    character_direction: str,
    common_direction: str,
    sample_text: str,
    exact_style: str,
    request_body: dict,
    usage: dict | None,
    raw_wav: bytes,
    provider: str = "Gemini (Vertex)",
    model: str = "gemini-3.8-flash-tts",
    region: str = "global",
    speaker_id: str = "S1",
    overwrite: bool = False,
    prebuilt_full_wav: bytes | None = None,
    prebuilt_short_wav: bytes | None = None,
    prebuilt_short_note: str = "",
) -> dict:
    """Create and persist a locked `luna.voice-card/v1` folder (card.json + full.wav + trim_5s.wav)."""
    char_clean = str(character or "").strip()
    voice_clean = str(voice or "").strip()
    if not char_clean:
        raise ValueError("Enter a character name before saving a voice.")
    if not voice_clean:
        raise ValueError("Choose a prebuilt Gemini voice.")

    slug = slugify(char_clean, voice_clean)
    library_dir.mkdir(parents=True, exist_ok=True)
    folder = library_dir / slug
    if not luna_safe_io.is_inside(folder, library_dir):
        raise RuntimeError(f"Refused folder outside voice library: {slug}")
    if (folder / "card.json").exists() and not overwrite:
        raise RuntimeError(
            f"Voice card '{slug}' already exists in {library_dir}. Enable overwrite_existing to replace it."
        )

    if prebuilt_full_wav is not None and prebuilt_short_wav is not None:
        full_wav, full_meta = prebuilt_full_wav, wav_stats(prebuilt_full_wav)
        short_wav, short_meta = prebuilt_short_wav, wav_stats(prebuilt_short_wav)
        if prebuilt_short_note:
            short_meta["phrase_boundary"] = prebuilt_short_note
    else:
        full_wav, full_meta, short_wav, short_meta = auto_trim_voice_sample(raw_wav)

    folder.mkdir(parents=True, exist_ok=True)
    (folder / "full.wav").write_bytes(full_wav)
    (folder / "trim_5s.wav").write_bytes(short_wav)

    card = {
        "schema": CARD_SCHEMA,
        "id": slug,
        "created_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "character": char_clean,
        "speaker_id": str(speaker_id or "S1").strip() or "S1",
        "project": str(project or "").strip() or "General",
        "tags": [t.strip() for t in (tags or []) if str(t).strip()],
        "provider": provider,
        "model": model,
        "region": region,
        "remixed": False,
        "voice": voice_clean,
        "character_direction": str(character_direction or "").strip(),
        "common_direction": str(common_direction or "").strip() or DEFAULT_COMMON_DIRECTION,
        "sample_text": str(sample_text or "").strip(),
        "exact_style": str(exact_style or "").strip(),
        "exact_request_body": request_body,
        "usage": usage,
        "samples": {
            "full": {**full_meta, "file": "full.wav", "spoken_text": str(sample_text or "").strip()},
            "trim_5s": {**short_meta, "file": "trim_5s.wav"},
        },
    }
    _atomic_write_json(folder / "card.json", card)
    card["label"] = card_label(card)
    card["_dir"] = str(folder)
    return card


def compose_style(card: dict, scene_direction: str = "", line_note: str = "") -> str:
    """Merge locked character timbre + common direction + optional scene & line acting notes."""
    parts = [
        str(card.get("character_direction") or "").strip(),
        str(card.get("common_direction") or "").strip(),
        str(scene_direction or "").strip(),
        str(line_note or "").strip(),
    ]
    return " ".join(p for p in parts if p)


def parse_dialogue_script(script: str, card_1: dict, card_2: dict | None = None) -> list[dict]:
    """Parse 2-character script lines (`S1: [note] text` / `Aelira: text` / `S2: ...`)."""
    raw_lines = [ln.strip() for ln in str(script or "").replace("\r", "\n").splitlines() if ln.strip()]
    if not raw_lines:
        raise ValueError("Enter at least one line of dialogue in script.")

    c1_name = str(card_1.get("character") or "Speaker 1").strip()
    c1_keys = {"s1", "speaker 1", "speaker1", "1", c1_name.lower(), str(card_1.get("voice") or "").lower()}
    c2_name = str(card_2.get("character") or "Speaker 2").strip() if card_2 else ""
    c2_keys = (
        {"s2", "speaker 2", "speaker2", "2", c2_name.lower(), str(card_2.get("voice") or "").lower()}
        if card_2 else set()
    )

    turns: list[dict] = []
    for idx, line in enumerate(raw_lines, 1):
        m = re.match(r"^([^:]{1,48}):\s*(.+)$", line)
        if not m:
            raise ValueError(
                f"Line {idx} is missing a speaker prefix. Start each line with 'S1:', 'S2:', '{c1_name}:'"
                + (f" or '{c2_name}:'." if c2_name else ".")
            )
        who_raw, rest = m.group(1).strip(), m.group(2).strip()
        who_key = who_raw.lower()
        if who_key in c1_keys:
            slot, speaker_id, char_name = 1, "S1", c1_name
        elif card_2 and who_key in c2_keys:
            slot, speaker_id, char_name = 2, "S2", c2_name
        else:
            expected = f"S1 / {c1_name}" + (f" or S2 / {c2_name}" if card_2 else "")
            raise ValueError(f"Line {idx}: unknown speaker {who_raw!r}. Expected {expected}.")

        note = ""
        nm = re.match(r"^\[([^\]]+)\]\s*(.+)$", rest)
        if nm:
            note, rest = nm.group(1).strip(), nm.group(2).strip()
        if not rest:
            raise ValueError(f"Line {idx} for {char_name} has no spoken words.")
        turns.append({
            "slot": slot,
            "speaker_id": speaker_id,
            "character": char_name,
            "text": rest,
            "note": note,
        })
    return turns


def stitch_turns(
    turns_wavs: list[tuple[int, bytes, str, str, str, str]],
    *,
    pause_ms: int = 450,
    gain_1_db: float = 0.0,
    gain_2_db: float = 0.0,
) -> tuple[bytes, bytes, bytes, list[dict]]:
    """Assemble per-turn WAVs into one clean timeline mix + aligned speaker stems + timing list.

    Each tuple in `turns_wavs` is `(slot, wav_bytes, text, character, voice, style)`.
    """
    if not turns_wavs:
        raise ValueError("No audio turns to stitch.")

    sr = 24000
    g1 = 10.0 ** (float(gain_1_db) / 20.0)
    g2 = 10.0 ** (float(gain_2_db) / 20.0)
    gap_samples = max(0, int(round(max(0, int(pause_ms)) * sr / 1000.0)))

    decoded: list[tuple[int, list[int], str, str, str, str]] = []
    for slot, raw_wav, text, character, voice, style in turns_wavs:
        samples, t_sr = _read_wav_pcm16_mono(raw_wav)
        if t_sr != sr and decoded:
            raise ValueError(f"Sample rate mismatch across turns: expected {sr} Hz, got {t_sr} Hz.")
        sr = t_sr
        gap_samples = max(0, int(round(max(0, int(pause_ms)) * sr / 1000.0)))
        gain = g1 if slot == 1 else g2
        if abs(gain - 1.0) > 1e-4:
            samples = [max(-32767, min(32767, int(round(x * gain)))) for x in samples]
        decoded.append((slot, samples, text, character, voice, style))

    total_len = sum(len(d[1]) for d in decoded) + gap_samples * max(0, len(decoded) - 1)
    mix = [0] * total_len
    stem1 = [0] * total_len
    stem2 = [0] * total_len
    timings: list[dict] = []

    cursor = 0
    for idx, (slot, samples, text, character, voice, style) in enumerate(decoded):
        n = len(samples)
        for i in range(n):
            val = samples[i]
            mix[cursor + i] = max(-32767, min(32767, mix[cursor + i] + val))
            if slot == 1:
                stem1[cursor + i] = val
            else:
                stem2[cursor + i] = val
        timings.append({
            "turn": idx + 1,
            "speaker": f"S{slot}",
            "character": character,
            "voice": voice,
            "start_s": round(cursor / sr, 4),
            "end_s": round((cursor + n) / sr, 4),
            "duration_s": round(n / sr, 4),
            "text": text,
            "style": style,
        })
        cursor += n + (gap_samples if idx < len(decoded) - 1 else 0)

    return (
        _encode_wav_pcm16_mono(mix, sr),
        _encode_wav_pcm16_mono(stem1, sr),
        _encode_wav_pcm16_mono(stem2, sr),
        timings,
    )


def build_ref2va_prompt_hint(
    card_1: dict,
    dur_1: float,
    card_2: dict | None = None,
    dur_2: float = 0.0,
) -> tuple[str, dict]:
    """Build copy-ready MiniMax H3 Ref2VA <Audio N> subject/retention snippet and budget status."""
    c1 = str(card_1.get("character") or "Speaker 1")
    v1 = str(card_1.get("voice") or "")
    combined = round(float(dur_1) + (float(dur_2) if card_2 else 0.0), 2)
    over = combined > H3_COMBINED_AUDIO_LIMIT_S

    defs = [f"<Audio 1> is the voice-timbre reference for <Subject 1> (S1) ({c1}, {v1}, {dur_1:.2f}s)."]
    rets = [f"<Audio 1>: reference - <Subject 1> follows <Audio 1>'s vocal timbre and delivery without copying its words."]
    if card_2:
        c2 = str(card_2.get("character") or "Speaker 2")
        v2 = str(card_2.get("voice") or "")
        defs.append(f"<Audio 2> is the voice-timbre reference for <Subject 2> (S2) ({c2}, {v2}, {dur_2:.2f}s).")
        rets.append("<Audio 2>: reference - <Subject 2> follows <Audio 2>'s vocal timbre and delivery without copying its words.")

    lines = [
        "summary prefix: [reference generation + audio reference]",
        "",
        "subject_definitions:",
        *defs,
        "",
        "retention_analysis:",
        *rets,
        "",
        f"H3 ref_audio budget: {combined:.2f}s / {H3_COMBINED_AUDIO_LIMIT_S:.0f}s"
        + (" — WARNING: exceeds H3's 15s combined ref_audio ceiling; switch ref_length to '5s_trim' or 'auto'." if over else " (OK)"),
    ]
    return "\n".join(lines), {"combined_s": combined, "limit_s": H3_COMBINED_AUDIO_LIMIT_S, "over_budget": over}


def synthesize_tts(
    *,
    provider: str,
    model: str,
    text_parts: list[dict],
    speech_config: dict,
    api_key: str,
    project: str = "",
    region: str = "global",
    timeout: float = 120.0,
    urlopen=None,
) -> tuple[bytes, str, dict, str]:
    """Call Google Vertex AI or Gemini Developer API TTS directly using stdlib HTTPS.

    API keys are sent ONLY to hardcoded Google endpoints.
    Returns `(wav_bytes, mime_type, usage_dict, redacted_endpoint)`.
    """
    if not api_key or not str(api_key).strip():
        need = "VERTEX_API_KEY" if provider == "Gemini (Vertex)" else "GEMINI_API_KEY"
        raise RuntimeError(f"{provider} requires {need} in your environment or ComfyUI .env.")

    body = {
        "contents": [{"role": "user", "parts": text_parts}],
        "generationConfig": {
            "responseModalities": ["AUDIO"],
            "speechConfig": speech_config,
        },
    }
    data = json.dumps(body).encode("utf-8")
    opener = urlopen or urllib.request.urlopen

    if provider == "Gemini (Vertex)":
        urls: list[tuple[str, str]] = []
        if project and str(project).strip():
            proj = str(project).strip()
            urls.append((
                f"https://aiplatform.googleapis.com/v1/projects/{proj}/locations/{region}/publishers/google/models/{model}:generateContent",
                f"https://aiplatform.googleapis.com/v1/projects/<VERTEX_PROJECT>/locations/{region}/publishers/google/models/{model}:generateContent",
            ))
        urls.append((
            f"https://aiplatform.googleapis.com/v1/publishers/google/models/{model}:generateContent",
            f"https://aiplatform.googleapis.com/v1/publishers/google/models/{model}:generateContent",
        ))
    elif provider == "Gemini":
        u = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
        urls = [(u, u)]
    else:
        raise ValueError(f"Unsupported TTS provider: {provider!r}")

    last_error = None
    for url, redacted in urls:
        req = urllib.request.Request(
            url,
            data=data,
            method="POST",
            headers={
                "Content-Type": "application/json",
                "x-goog-api-key": str(api_key).strip(),
            },
        )
        try:
            with opener(req, timeout=timeout) as resp:
                payload = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            detail = ""
            try:
                detail = exc.read().decode("utf-8", errors="replace")[:400]
            except Exception:
                pass
            last_error = RuntimeError(f"{provider} TTS HTTP {exc.code}: {detail}")
            continue
        except Exception as exc:
            last_error = RuntimeError(f"{provider} TTS request failed: {exc}")
            continue

        for cand in payload.get("candidates") or []:
            for part in (cand.get("content") or {}).get("parts") or []:
                inline = part.get("inlineData") or part.get("inline_data")
                if inline and inline.get("data"):
                    mime = inline.get("mimeType") or inline.get("mime_type") or "audio/wav"
                    raw = base64.b64decode(inline["data"])
                    wav_bytes = wrap_pcm_if_needed(raw, mime)
                    usage = payload.get("usageMetadata") or payload.get("usage") or {}
                    return wav_bytes, mime, usage, redacted
        raise RuntimeError(f"{provider} TTS returned no audio data (keys: {list(payload.keys())}).")

    raise last_error or RuntimeError(f"{provider} TTS failed.")
