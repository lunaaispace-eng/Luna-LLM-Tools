"""Shared Voice Library, phrase-boundary trimmer, dialogue stitcher, and Gemini/Vertex TTS client.

Pure Python standard library (plus pack-local `luna_safe_io`), with zero ComfyUI imports so
unit tests and external tools (e.g. Luna Bridge) can use the exact same on-disk format.

On-disk library layout (`luna.voice-card/v1`):
    <library_root>/
      <Slug>/
        card.json      # character, voice, directions, sample metadata, SHA-256 (never API keys)
        full.wav       # clean full reference WAV (24 kHz mono 16-bit PCM)
        trim_5s.wav    # clean phrase-boundary ~5s trim for 2-3 speaker MiniMax H3 scenes
      .takes/          # every line recorded so far, so a new pause or volume never records it again
      .audition/       # the designed voice listened to last, until it is saved or replaced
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
import time
import urllib.error
import urllib.parse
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
CATALOG_CACHE_TTL_S = 86400  # 24 hours
RECORDINGS_KEPT = 400        # in <library>/.takes, the least recently used go first

DESIGN_LANGUAGES = [
    "en-US", "en-GB", "en-AU", "en-IN", "de-DE", "fr-FR", "es-ES", "es-419",
    "it-IT", "pt-BR", "ro-RO", "ja-JP", "ko-KR", "zh-CN", "hi-IN", "ar-EG",
    "nl-NL", "pl-PL", "sv-SE", "tr-TR",
]
DESIGN_GENDERS = ["female", "male", "neutral"]

# All 30 classic prebuilt Gemini 3.8 studio voices (work on both API key and OAuth).
PREBUILT_VOICES = [
    "Gacrux", "Algieba", "Kore", "Puck", "Zephyr", "Charon",
    "Fenrir", "Leda", "Orus", "Aoede", "Callirrhoe", "Autonoe",
    "Enceladus", "Iapetus", "Umbriel", "Despina", "Erinome", "Algenib",
    "Rasalgethi", "Laomedeia", "Achernar", "Alnilam", "Schedar", "Pulcherrima",
    "Achird", "Zubenelgenubi", "Vindemiatrix", "Sadachbia", "Sadaltager", "Sulafat",
]
_PREBUILT_LOWER = {v.lower() for v in PREBUILT_VOICES}

_SECRET_PATTERNS = [
    re.compile(r"Bearer\s+[A-Za-z0-9._~+/=-]+", re.I),
    re.compile(r"ya29\.[A-Za-z0-9._-]+"),
    re.compile(r"AIza[A-Za-z0-9_-]{10,}"),
    re.compile(r"-----BEGIN [^-]+-----[\s\S]*?-----END [^-]+-----"),
]


def scrub_secrets(text: str, secrets: list[str] | tuple[str, ...] = ()) -> str:
    """Remove tokens, API keys, private key material, and credential paths from error/log text."""
    out = str(text or "")
    for secret in secrets:
        s = str(secret or "").strip()
        if s and len(s) >= 4:
            out = out.replace(s, "[REDACTED]")
    for pat in _SECRET_PATTERNS:
        out = pat.sub("[REDACTED]", out)
    return out


def is_classic_prebuilt_voice(voice_id: str) -> bool:
    return str(voice_id or "").strip().lower() in _PREBUILT_LOWER


def card_voice_id(card: dict) -> str:
    """Return the exact voice identifier to send to Gemini/Vertex TTS synthesis."""
    return str(card.get("voice_id") or card.get("voice") or "").strip()


def estimate_tts_cost_usd(
    text: str,
    model: str = "gemini-3.8-flash-tts",
    *,
    style_text: str = "",
    as_of_utc: datetime | None = None,
) -> dict:
    """Estimate TTS audio length and token cost using published Gemini 3.8 TTS rates."""
    spoken = re.sub(r"\[[^\]]+\]", " ", str(text or ""))
    spoken = re.sub(r"(?m)^\s*[^:\n]{1,32}:\s*", "", spoken).strip()
    words = [w for w in re.split(r"\s+", spoken) if w]
    if not words:
        return {"est_seconds": 0.0, "est_input_tokens": 0, "est_audio_tokens": 0, "est_usd": 0.0, "est_cents": 0.0}
    est_seconds = max(1.0, len(words) / 2.4)
    style_words = len([w for w in re.split(r"\s+", str(style_text or "").strip()) if w])
    est_in = int(round((len(words) + style_words) * 1.35)) + 16
    est_audio = int(round(est_seconds * 25.0))
    now = as_of_utc or datetime.now(timezone.utc)
    promo = now < datetime(2027, 1, 1, tzinfo=timezone.utc)
    is_lite = "lite" in str(model or "").lower()
    if promo:
        in_rate = 0.50
        out_rate = 6.00 if is_lite else 9.00
    else:
        in_rate = 1.00
        out_rate = 12.00 if is_lite else 18.00
    usd = (est_in / 1_000_000.0) * in_rate + (est_audio / 1_000_000.0) * out_rate
    return {
        "est_seconds": round(est_seconds, 1),
        "est_input_tokens": est_in,
        "est_audio_tokens": est_audio,
        "est_usd": round(usd, 6),
        "est_cents": round(usd * 100.0, 3),
    }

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


def recording_key(**what) -> str:
    """The file name of one recording: the same words, voice, style, model and take give the same key."""
    return hashlib.sha256(json.dumps(what, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()


def read_recording(library_dir: Path, key: str) -> bytes | None:
    """The WAV recorded before under `key`, or None."""
    path = library_dir / ".takes" / f"{key}.wav"
    try:
        raw = path.read_bytes()
        os.utime(path)
    except OSError:
        return None
    return raw if raw[:4] == b"RIFF" else None


def write_recording(library_dir: Path, key: str, raw_wav: bytes) -> None:
    """Keep a recording, and drop the least recently used past RECORDINGS_KEPT. A disk error only costs the keeping."""
    folder = library_dir / ".takes"
    path = folder / f"{key}.wav"
    try:
        folder.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_bytes(raw_wav)
        os.replace(tmp, path)
        kept = sorted((p for p in folder.glob("*.wav") if p != path), key=lambda p: p.stat().st_mtime_ns, reverse=True)
        for old in kept[max(0, RECORDINGS_KEPT - 1):]:
            old.unlink(missing_ok=True)
    except OSError as exc:
        print(f"[Luna-Voice] This recording could not be kept on disk: {type(exc).__name__}")


def keep_audition(library_dir: Path, key: str, provider: str, designed: dict) -> None:
    """Remember the designed voice that was listened to, so saving keeps that voice. No credentials are in it."""
    folder = library_dir / ".audition"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "voice.wav").write_bytes(designed.get("sample_wav") or b"")
    _atomic_write_json(folder / "voice.json", {
        **{k: v for k, v in designed.items() if k != "sample_wav"}, "key": key, "provider": provider})


def kept_audition(library_dir: Path) -> dict | None:
    """The designed voice listened to last and not saved yet, as create_designed_voice returned it, or None."""
    folder = library_dir / ".audition"
    try:
        kept = json.loads((folder / "voice.json").read_text(encoding="utf-8"))
        kept["sample_wav"] = (folder / "voice.wav").read_bytes()
    except (OSError, ValueError, TypeError):
        return None
    return kept if kept.get("key") else None


def forget_audition(library_dir: Path) -> None:
    folder = library_dir / ".audition"
    try:
        for name in ("voice.json", "voice.wav"):
            (folder / name).unlink(missing_ok=True)
        folder.rmdir()
    except OSError:
        pass


def refuse_existing_card(library_dir: Path, character: str, voice: str, overwrite: bool) -> None:
    """Raise when this character and voice have a card already. The nodes ask before a paid call."""
    slug = slugify(str(character or "").strip(), str(voice or "").strip())
    if (library_dir / slug / "card.json").exists() and not overwrite:
        raise RuntimeError(
            f"Voice card '{slug}' already exists in {library_dir}. Enable overwrite_existing to replace it."
        )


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
    voice_source: str = "prebuilt",
    voice_id: str = "",
    voice_meta: dict | None = None,
) -> dict:
    """Create and persist a locked `luna.voice-card/v1` folder (card.json + full.wav + trim_5s.wav)."""
    char_clean = str(character or "").strip()
    voice_clean = str(voice or "").strip()
    vid_clean = str(voice_id or "").strip() or voice_clean
    if not char_clean:
        raise ValueError("Enter a character name before saving a voice.")
    if not voice_clean:
        raise ValueError("Choose a Gemini voice or design a custom voice.")

    slug = slugify(char_clean, voice_clean)
    library_dir.mkdir(parents=True, exist_ok=True)
    folder = library_dir / slug
    if not luna_safe_io.is_inside(folder, library_dir):
        raise RuntimeError(f"Refused folder outside voice library: {slug}")
    refuse_existing_card(library_dir, char_clean, voice_clean, overwrite)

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

    src_clean = str(voice_source or "prebuilt").strip() or "prebuilt"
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
        "voice_source": src_clean,
        "voice_id": vid_clean,
        **({"voice_meta": dict(voice_meta)} if isinstance(voice_meta, dict) and voice_meta else {}),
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


def parse_dialogue_script(
    script: str,
    card_1: dict,
    card_2: dict | None = None,
    card_3: dict | None = None,
    card_4: dict | None = None,
) -> list[dict]:
    """Parse 1-to-4 character script lines (`S1: [note] text` / `Aelira: text` / `S2..S4: ...`)."""
    raw_lines = [ln.strip() for ln in str(script or "").replace("\r", "\n").splitlines() if ln.strip()]
    if not raw_lines:
        raise ValueError("Enter at least one line of dialogue in script.")

    slot_cards = [(1, card_1), (2, card_2), (3, card_3), (4, card_4)]
    active: list[tuple[int, str, str, set[str]]] = []
    for slot, card in slot_cards:
        if not card:
            continue
        cname = str(card.get("character") or f"Speaker {slot}").strip()
        keys = {
            f"s{slot}", f"speaker {slot}", f"speaker{slot}", str(slot),
            cname.lower(), str(card.get("voice") or "").lower(), card_voice_id(card).lower(),
        }
        keys.discard("")
        active.append((slot, f"S{slot}", cname, keys))

    expected_str = ", ".join(f"{sid} / {cname}" for _, sid, cname, _ in active)

    turns: list[dict] = []
    for idx, line in enumerate(raw_lines, 1):
        m = re.match(r"^([^:]{1,48}):\s*(.+)$", line)
        if not m:
            raise ValueError(
                f"Line {idx} is missing a speaker prefix. Start each line with a speaker tag ({expected_str})."
            )
        who_raw, rest = m.group(1).strip(), m.group(2).strip()
        who_key = who_raw.lower()
        matched = None
        for slot, sid, cname, keys in active:
            if who_key in keys:
                matched = (slot, sid, cname)
                break
        if matched is None:
            raise ValueError(f"Line {idx}: unknown speaker {who_raw!r}. Expected {expected_str}.")

        slot, speaker_id, char_name = matched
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
    gain_3_db: float = 0.0,
    gain_4_db: float = 0.0,
    return_four_stems: bool = False,
):
    """Assemble per-turn WAVs into one clean timeline mix + aligned speaker stems + timing list.

    Each tuple in `turns_wavs` is `(slot, wav_bytes, text, character, voice, style)` with `slot` in 1..4.
    When `return_four_stems=False` (default), returns `(mix_wav, stem1_wav, stem2_wav, timings)`.
    When `return_four_stems=True`, returns `(mix_wav, [stem1_wav, stem2_wav, stem3_wav, stem4_wav], timings)`.
    """
    if not turns_wavs:
        raise ValueError("No audio turns to stitch.")

    sr = 24000
    gains = {
        1: 10.0 ** (float(gain_1_db) / 20.0),
        2: 10.0 ** (float(gain_2_db) / 20.0),
        3: 10.0 ** (float(gain_3_db) / 20.0),
        4: 10.0 ** (float(gain_4_db) / 20.0),
    }
    gap_samples = max(0, int(round(max(0, int(pause_ms)) * sr / 1000.0)))

    decoded: list[tuple[int, list[int], str, str, str, str]] = []
    for slot, raw_wav, text, character, voice, style in turns_wavs:
        samples, t_sr = _read_wav_pcm16_mono(raw_wav)
        if t_sr != sr and decoded:
            raise ValueError(f"Sample rate mismatch across turns: expected {sr} Hz, got {t_sr} Hz.")
        sr = t_sr
        gap_samples = max(0, int(round(max(0, int(pause_ms)) * sr / 1000.0)))
        gain = gains.get(int(slot), 1.0)
        if abs(gain - 1.0) > 1e-4:
            samples = [max(-32767, min(32767, int(round(x * gain)))) for x in samples]
        decoded.append((int(slot), samples, text, character, voice, style))

    total_len = sum(len(d[1]) for d in decoded) + gap_samples * max(0, len(decoded) - 1)
    mix = [0] * total_len
    stems = {s: [0] * total_len for s in (1, 2, 3, 4)}
    timings: list[dict] = []

    cursor = 0
    for idx, (slot, samples, text, character, voice, style) in enumerate(decoded):
        n = len(samples)
        target_stem = stems.get(slot)
        for i in range(n):
            val = samples[i]
            mix[cursor + i] = max(-32767, min(32767, mix[cursor + i] + val))
            if target_stem is not None:
                target_stem[cursor + i] = val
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

    mix_wav = _encode_wav_pcm16_mono(mix, sr)
    encoded = [_encode_wav_pcm16_mono(stems[s], sr) for s in (1, 2, 3, 4)]
    if return_four_stems:
        return mix_wav, encoded, timings
    return mix_wav, encoded[0], encoded[1], timings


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
    api_key: str = "",
    oauth_token: str = "",
    project: str = "",
    region: str = "global",
    timeout: float = 120.0,
    urlopen=None,
) -> tuple[bytes, str, dict, str]:
    """Call Google Vertex AI (OAuth2 or API key) or Gemini Developer API TTS directly using stdlib HTTPS.

    Credentials are sent ONLY to hardcoded Google endpoints.
    Returns `(wav_bytes, mime_type, usage_dict, redacted_endpoint)`.
    """
    tok = str(oauth_token or "").strip()
    key = str(api_key or "").strip()
    proj = str(project or "").strip()
    secrets = [s for s in (tok, key, proj) if s]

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
        if tok and proj:
            urls = [(
                f"https://aiplatform.googleapis.com/v1beta1/projects/{proj}/locations/{region}/publishers/google/models/{model}:generateContent",
                f"https://aiplatform.googleapis.com/v1beta1/projects/<VERTEX_PROJECT>/locations/{region}/publishers/google/models/{model}:generateContent",
                {"Content-Type": "application/json", "Authorization": f"Bearer {tok}"},
            )]
        else:
            if not key:
                raise RuntimeError("Gemini (Vertex) requires GOOGLE_APPLICATION_CREDENTIALS or VERTEX_API_KEY in your environment or ComfyUI .env.")
            urls = []
            if proj:
                urls.append((
                    f"https://aiplatform.googleapis.com/v1/projects/{proj}/locations/{region}/publishers/google/models/{model}:generateContent",
                    f"https://aiplatform.googleapis.com/v1/projects/<VERTEX_PROJECT>/locations/{region}/publishers/google/models/{model}:generateContent",
                    {"Content-Type": "application/json", "x-goog-api-key": key},
                ))
            urls.append((
                f"https://aiplatform.googleapis.com/v1/publishers/google/models/{model}:generateContent",
                f"https://aiplatform.googleapis.com/v1/publishers/google/models/{model}:generateContent",
                {"Content-Type": "application/json", "x-goog-api-key": key},
            ))
    elif provider == "Gemini":
        if not key:
            raise RuntimeError("Gemini requires GEMINI_API_KEY in your environment or ComfyUI .env.")
        u = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
        urls = [(u, u, {"Content-Type": "application/json", "x-goog-api-key": key})]
    else:
        raise ValueError(f"Unsupported TTS provider: {provider!r}")

    last_error = None
    for url, redacted, req_headers in urls:
        req = urllib.request.Request(url, data=data, method="POST", headers=req_headers)
        try:
            with opener(req, timeout=timeout) as resp:
                payload = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            detail = ""
            try:
                detail = exc.read().decode("utf-8", errors="replace")[:400]
            except Exception:
                pass
            last_error = RuntimeError(
                scrub_secrets(f"{provider} TTS HTTP {exc.code}: {detail}", secrets)
            )
            continue
        except Exception as exc:
            last_error = RuntimeError(
                scrub_secrets(f"{provider} TTS request failed: {exc}", secrets)
            )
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


# ---------------------------------------------------------------------------
# Dual-provider Voices API (Extended 2,150+ catalog, Voice Design) &
# Interactions API TTS — works on BOTH Google Cloud Vertex OAuth2 AND
# prepaid Gemini Developer API (GEMINI_API_KEY).
# ---------------------------------------------------------------------------

def get_vertex_oauth_token(
    creds_path: str = "",
    project_override: str = "",
) -> tuple[str, str]:
    """Acquire a short-lived Google Cloud OAuth2 bearer token from Service Account JSON or ADC.

    Never includes credentials, private keys, emails, or local paths in raised errors.
    """
    raw_path = str(creds_path or "").strip()
    secrets_to_scrub = [raw_path] if raw_path else []
    try:
        import google.auth
        import google.auth.transport.requests
        from google.oauth2 import service_account
    except Exception as exc:
        raise RuntimeError(
            "Vertex OAuth2 requires google-auth (already included in ComfyUI Python)."
        ) from exc

    scopes = ["https://www.googleapis.com/auth/cloud-platform"]
    project = str(project_override or "").strip()

    try:
        if raw_path:
            luna_safe_io.refuse_unc(raw_path)
            p = Path(raw_path).expanduser()
            if not p.is_file():
                raise RuntimeError(
                    "GOOGLE_APPLICATION_CREDENTIALS file was not found. Check your ComfyUI .env setting."
                )
            info = json.loads(p.read_text(encoding="utf-8"))
            if not isinstance(info, dict) or info.get("type") != "service_account":
                raise RuntimeError(
                    "GOOGLE_APPLICATION_CREDENTIALS must point to a Google Cloud Service Account JSON "
                    "(with \"type\": \"service_account\"), not an OAuth Client ID JSON."
                )
            secrets_to_scrub.extend([
                str(info.get("private_key") or ""),
                str(info.get("private_key_id") or ""),
                str(info.get("client_email") or ""),
            ])
            if not project:
                project = str(info.get("project_id") or "").strip()
            creds = service_account.Credentials.from_service_account_info(info, scopes=scopes)
        else:
            creds, detected_project = google.auth.default(scopes=scopes)
            if not project and detected_project:
                project = str(detected_project).strip()

        creds.refresh(google.auth.transport.requests.Request())
        token = str(getattr(creds, "token", "") or "").strip()
        if not token:
            raise RuntimeError("Google Cloud OAuth2 returned an empty access token.")
        if not project:
            raise RuntimeError("Vertex OAuth2 requires VERTEX_PROJECT or project_id in the Service Account JSON.")
        return token, project
    except RuntimeError:
        raise
    except Exception as exc:
        raise RuntimeError(
            scrub_secrets(f"Vertex OAuth2 authentication failed: {exc}", secrets_to_scrub)
        ) from None


def _voices_endpoint_and_headers(
    *,
    provider: str,
    suffix: str = "voices",
    api_key: str = "",
    oauth_token: str = "",
    project: str = "",
    region: str = "global",
) -> tuple[str, str, dict[str, str], list[str]]:
    """Build hardcoded Google Voices/Interactions endpoint, redacted label, auth headers, and secret scrub list."""
    if provider == "Gemini (Vertex)":
        tok = str(oauth_token or "").strip()
        proj = str(project or "").strip()
        if not tok or not proj:
            raise RuntimeError(
                "Gemini (Vertex) Extended Voices and Voice Design require GOOGLE_APPLICATION_CREDENTIALS "
                "(Service Account JSON with Agent Platform User role) or gcloud ADC in your environment / ComfyUI .env."
            )
        url = f"https://aiplatform.googleapis.com/v1beta1/projects/{proj}/locations/{region}/{suffix}"
        redacted = f"https://aiplatform.googleapis.com/v1beta1/projects/<VERTEX_PROJECT>/locations/{region}/{suffix}"
        headers = {"Authorization": f"Bearer {tok}"}
        return url, redacted, headers, [tok, proj]

    if provider == "Gemini":
        key = str(api_key or "").strip()
        if not key:
            raise RuntimeError("Gemini requires GEMINI_API_KEY in your environment or ComfyUI .env.")
        url = f"https://generativelanguage.googleapis.com/v1beta/{suffix}"
        headers = {"x-goog-api-key": key}
        return url, url, headers, [key]

    raise ValueError(f"Unsupported TTS provider: {provider!r}")


def _normalize_catalog_voice(item: dict) -> dict | None:
    if not isinstance(item, dict):
        return None
    vid = str(item.get("id") or item.get("name") or "").strip()
    if not vid:
        return None
    vtype_raw = str(item.get("type") or "").strip()
    vtype_low = vtype_raw.lower()
    if "prompted" in vtype_low:
        vtype = "prompted"
    elif "replicated" in vtype_low:
        vtype = "replicated"
    else:
        vtype = "prebuilt"
    pitch_raw = str(item.get("pitch") or "").strip().upper()
    if pitch_raw.startswith("PITCH_"):
        pitch_raw = pitch_raw[6:]
    pitch = pitch_raw.lower() if pitch_raw else ""
    return {
        "id": vid,
        "display_name": str(item.get("display_name") or item.get("displayName") or vid).strip(),
        "type": vtype,
        "language_code": str(item.get("language_code") or item.get("languageCode") or "").strip(),
        "region_code": str(item.get("region_code") or item.get("regionCode") or "").strip(),
        "accent": str(item.get("accent") or "").strip(),
        "persona": str(item.get("persona") or "").strip(),
        "context": str(item.get("context") or "").strip(),
        "gender": str(item.get("gender") or "").strip().lower(),
        "pitch": pitch,
        "description": str(item.get("description") or "").strip(),
    }


def fetch_voices_catalog(
    *,
    provider: str = "Gemini (Vertex)",
    api_key: str = "",
    oauth_token: str = "",
    project: str = "",
    region: str = "global",
    timeout: float = 25.0,
    max_pages: int = 30,
    urlopen=None,
) -> list[dict]:
    """Fetch the full free Voices catalog (prebuilt + stored custom voices) from Vertex AI or Gemini API."""
    base_url, _, base_headers, secrets = _voices_endpoint_and_headers(
        provider=provider,
        suffix="voices",
        api_key=api_key,
        oauth_token=oauth_token,
        project=project,
        region=region,
    )
    opener = urlopen or urllib.request.urlopen
    voices: list[dict] = []
    seen: set[str] = set()
    page_token = ""

    for _ in range(max_pages):
        params = {"pageSize": "200"}
        if page_token:
            params["pageToken"] = page_token
        url = base_url + "?" + urllib.parse.urlencode(params)
        req = urllib.request.Request(url, headers=dict(base_headers), method="GET")
        try:
            with opener(req, timeout=timeout) as resp:
                payload = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            detail = ""
            try:
                detail = exc.read().decode("utf-8", errors="replace")[:400]
            except Exception:
                pass
            raise RuntimeError(
                scrub_secrets(f"{provider} Voices catalog HTTP {exc.code}: {detail}", secrets)
            ) from None
        except Exception as exc:
            raise RuntimeError(
                scrub_secrets(f"{provider} Voices catalog fetch failed: {exc}", secrets)
            ) from None

        batch = payload.get("voices") or []
        for raw_item in batch:
            norm = _normalize_catalog_voice(raw_item)
            if norm and norm["id"] not in seen:
                seen.add(norm["id"])
                voices.append(norm)

        page_token = str(payload.get("next_page_token") or payload.get("nextPageToken") or "").strip()
        if not page_token or not batch:
            break

    voices.sort(key=lambda v: (0 if v["type"] == "prompted" else 1, v["language_code"].lower(), v["display_name"].lower()))
    return voices


def _catalog_cache_path(library_dir: Path, provider: str) -> Path:
    slug = "vertex" if provider == "Gemini (Vertex)" else "gemini"
    fname = f".voices_catalog_{slug}.json"
    luna_safe_io.require_bare_name(fname)
    return library_dir / fname


def load_cached_catalog(
    library_dir: Path,
    *,
    provider: str = "Gemini (Vertex)",
    api_key: str = "",
    oauth_token: str = "",
    project: str = "",
    region: str = "global",
    force_refresh: bool = False,
    ttl_s: float = CATALOG_CACHE_TTL_S,
    urlopen=None,
) -> tuple[list[dict], bool]:
    """Return `(voices, from_cache)` using a 24h local JSON cache inside library_dir (zero secrets stored)."""
    cache_path = _catalog_cache_path(library_dir, provider)
    if not force_refresh and cache_path.is_file():
        try:
            cached = json.loads(cache_path.read_text(encoding="utf-8"))
            fetched_at = float(cached.get("fetched_at") or 0.0)
            items = cached.get("voices")
            if isinstance(items, list) and items and (time.time() - fetched_at) < ttl_s:
                return items, True
        except Exception:
            pass

    voices = fetch_voices_catalog(
        provider=provider,
        api_key=api_key,
        oauth_token=oauth_token,
        project=project,
        region=region,
        urlopen=urlopen,
    )
    try:
        library_dir.mkdir(parents=True, exist_ok=True)
        _atomic_write_json(cache_path, {
            "schema": "luna.voice-catalog/v1",
            "provider": provider,
            "fetched_at": time.time(),
            "count": len(voices),
            "voices": voices,
        })
    except Exception:
        pass
    return voices, False


def filter_catalog(
    voices: list[dict],
    *,
    lang: str = "",
    gender: str = "",
    pitch: str = "",
    q: str = "",
    voice_type: str = "",
    limit: int = 80,
) -> dict:
    """Filter cached voices cleanly and return facet options + matching slice."""
    lang_f = str(lang or "").strip().lower()
    gender_f = str(gender or "").strip().lower()
    pitch_f = str(pitch or "").strip().lower()
    type_f = str(voice_type or "").strip().lower()
    q_tokens = [tok for tok in re.split(r"\s+", str(q or "").strip().lower()) if tok]

    lang_counts: dict[str, int] = {}
    genders: set[str] = set()
    pitches: set[str] = set()
    for v in voices:
        lc = str(v.get("language_code") or "").strip()
        if lc:
            lang_counts[lc] = lang_counts.get(lc, 0) + 1
        g = str(v.get("gender") or "").strip().lower()
        if g:
            genders.add(g)
        p = str(v.get("pitch") or "").strip().lower()
        if p:
            pitches.add(p)

    matched: list[dict] = []
    for v in voices:
        if lang_f and lang_f != "all" and str(v.get("language_code") or "").lower() != lang_f:
            continue
        if gender_f and gender_f != "all" and str(v.get("gender") or "").lower() != gender_f:
            continue
        if pitch_f and pitch_f != "all" and str(v.get("pitch") or "").lower() != pitch_f:
            continue
        if type_f and type_f != "all" and str(v.get("type") or "").lower() != type_f:
            continue
        if q_tokens:
            hay = " ".join([
                str(v.get("id") or ""),
                str(v.get("display_name") or ""),
                str(v.get("accent") or ""),
                str(v.get("persona") or ""),
                str(v.get("context") or ""),
                str(v.get("description") or ""),
                str(v.get("language_code") or ""),
            ]).lower()
            if not all(tok in hay for tok in q_tokens):
                continue
        matched.append(v)

    langs_sorted = [k for k, _ in sorted(lang_counts.items(), key=lambda kv: (-kv[1], kv[0].lower()))]
    lim = max(1, min(300, int(limit or 80)))
    return {
        "total": len(voices),
        "filtered": len(matched),
        "voices": matched[:lim],
        "facets": {
            "languages": langs_sorted,
            "genders": sorted(genders),
            "pitches": [p for p in ("low", "medium", "high") if p in pitches] + sorted(pitches - {"low", "medium", "high"}),
        },
    }


def create_designed_voice(
    *,
    provider: str = "Gemini (Vertex)",
    model: str = "gemini-3.8-flash-tts",
    display_name: str,
    design_prompt: str,
    language_code: str = "en-US",
    gender: str = "female",
    store: bool = True,
    api_key: str = "",
    oauth_token: str = "",
    project: str = "",
    region: str = "global",
    timeout: float = 120.0,
    urlopen=None,
) -> dict:
    """Design a custom voice persona from natural language via Vertex AI or Gemini Voices API."""
    prompt_clean = str(design_prompt or "").strip()
    name_clean = str(display_name or "").strip()
    if not name_clean:
        raise ValueError("Enter a character / display name before designing a custom voice.")
    if not prompt_clean:
        raise ValueError("Enter a vocal description in design_prompt before designing a custom voice.")

    url, redacted, headers, secrets = _voices_endpoint_and_headers(
        provider=provider,
        suffix="voices",
        api_key=api_key,
        oauth_token=oauth_token,
        project=project,
        region=region,
    )
    voice_obj: dict = {
        "type": "prompted",
        "display_name": name_clean,
        "gender": str(gender or "female").strip().lower(),
        "language_code": str(language_code or "en-US").strip(),
        "prompted": {"input": prompt_clean},
    }
    # Vertex v1beta1 requires store=True for prompted voices and rejects voice.model when store=True.
    effective_store = True if provider == "Gemini (Vertex)" else bool(store)
    if not effective_store and model:
        voice_obj["model"] = model
    body = {"store": effective_store, "voice": voice_obj}
    req = urllib.request.Request(
        url,
        data=json.dumps(body).encode("utf-8"),
        method="POST",
        headers={**headers, "Content-Type": "application/json"},
    )
    opener = urlopen or urllib.request.urlopen
    try:
        with opener(req, timeout=timeout) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = ""
        try:
            detail = exc.read().decode("utf-8", errors="replace")[:500]
        except Exception:
            pass
        raise RuntimeError(
            scrub_secrets(f"{provider} Voice Design HTTP {exc.code}: {detail}", secrets)
        ) from None
    except Exception as exc:
        raise RuntimeError(
            scrub_secrets(f"{provider} Voice Design failed: {exc}", secrets)
        ) from None

    v_obj = payload.get("voice") if isinstance(payload.get("voice"), dict) else payload
    voice_id = str(v_obj.get("id") or payload.get("id") or v_obj.get("name") or "").strip()
    sample_obj = v_obj.get("sample_audio") or v_obj.get("sampleAudio") or payload.get("sample_audio") or payload.get("sampleAudio") or {}
    sample_wav = b""
    if isinstance(sample_obj, dict) and sample_obj.get("data"):
        mime = str(sample_obj.get("mime_type") or sample_obj.get("mimeType") or "audio/wav")
        sample_wav = wrap_pcm_if_needed(base64.b64decode(sample_obj["data"]), mime)

    if not voice_id and not sample_wav:
        raise RuntimeError(f"{provider} Voice Design returned neither voice ID nor sample_audio (keys: {list(payload.keys())}).")

    return {
        "id": voice_id,
        "display_name": str(v_obj.get("display_name") or v_obj.get("displayName") or name_clean).strip(),
        "language_code": str(v_obj.get("language_code") or v_obj.get("languageCode") or language_code).strip(),
        "gender": str(v_obj.get("gender") or gender).strip().lower(),
        "design_prompt": prompt_clean,
        "stored": bool(effective_store),
        "sample_wav": sample_wav,
        "usage": payload.get("usage") or payload.get("usageMetadata") or {},
        "endpoint": redacted,
        "request_body": body,
    }


def delete_designed_voice(
    *,
    provider: str = "Gemini (Vertex)",
    voice_id: str,
    api_key: str = "",
    oauth_token: str = "",
    project: str = "",
    region: str = "global",
    timeout: float = 30.0,
    urlopen=None,
) -> bool:
    """Delete a stored designed voice (used to clean up audition-only voices so they don't use project quota)."""
    vid = str(voice_id or "").strip()
    if not vid:
        return False
    luna_safe_io.require_bare_name(vid)
    url, _, headers, secrets = _voices_endpoint_and_headers(
        provider=provider,
        suffix=f"voices/{vid}",
        api_key=api_key,
        oauth_token=oauth_token,
        project=project,
        region=region,
    )
    req = urllib.request.Request(url, method="DELETE", headers=dict(headers))
    opener = urlopen or urllib.request.urlopen
    try:
        with opener(req, timeout=timeout):
            return True
    except Exception as exc:
        raise RuntimeError(
            scrub_secrets(f"{provider} Voice delete failed: {exc}", secrets)
        ) from None


def _extract_interactions_audio(payload: dict) -> tuple[bytes, str]:
    """Extract WAV audio bytes from any Interactions API response shape."""
    # Direct output_audio convenience field
    oa = payload.get("output_audio") or payload.get("outputAudio")
    if isinstance(oa, dict) and oa.get("data"):
        mime = str(oa.get("mime_type") or oa.get("mimeType") or "audio/wav")
        return wrap_pcm_if_needed(base64.b64decode(oa["data"]), mime), mime

    # Outputs array (v1beta/v1beta1 interactions)
    for out in reversed(payload.get("outputs") or []):
        if not isinstance(out, dict):
            continue
        if out.get("type") == "audio" and out.get("data"):
            mime = str(out.get("mime_type") or out.get("mimeType") or "audio/wav")
            return wrap_pcm_if_needed(base64.b64decode(out["data"]), mime), mime
        for part in reversed(out.get("content") or []):
            if isinstance(part, dict) and part.get("type") == "audio" and part.get("data"):
                mime = str(part.get("mime_type") or part.get("mimeType") or "audio/wav")
                return wrap_pcm_if_needed(base64.b64decode(part["data"]), mime), mime

    # Steps array (model_output steps)
    for step in reversed(payload.get("steps") or []):
        if not isinstance(step, dict):
            continue
        for part in reversed(step.get("content") or []):
            if isinstance(part, dict) and part.get("type") == "audio" and part.get("data"):
                mime = str(part.get("mime_type") or part.get("mimeType") or "audio/wav")
                return wrap_pcm_if_needed(base64.b64decode(part["data"]), mime), mime

    raise RuntimeError(f"Interactions TTS returned no audio data (keys: {list(payload.keys())}).")


def synthesize_tts_interactions(
    *,
    provider: str,
    model: str,
    turns: list[dict],
    speakers: list[dict],
    api_key: str = "",
    oauth_token: str = "",
    project: str = "",
    region: str = "global",
    timeout: float = 120.0,
    urlopen=None,
) -> tuple[bytes, str, dict, str]:
    """Synthesize TTS via Vertex AI v1beta1 or Gemini v1beta Interactions API.

    Supports classic 30 prebuilt voices, all 2,150+ extended voices, and designed `voice_...` IDs,
    for both single-speaker (`speakers=[{"voice": id}]`) and multi-speaker (`[{"speaker": "S1", "voice": id}, ...]`).
    """
    url, redacted, headers, secrets = _voices_endpoint_and_headers(
        provider=provider,
        suffix="interactions",
        api_key=api_key,
        oauth_token=oauth_token,
        project=project,
        region=region,
    )

    content_items: list[dict] = []
    for t in turns:
        item: dict = {"type": "text", "text": str(t.get("text") or "")}
        meta: dict = {"type": "speech_metadata"}
        if t.get("speaker"):
            meta["speaker"] = str(t["speaker"])
        if t.get("style"):
            meta["style"] = str(t["style"])
        if len(meta) > 1:
            item["annotations"] = [meta]
        content_items.append(item)

    if len(speakers) == 1 and not speakers[0].get("speaker"):
        speech_cfg: dict | list = [{"voice": str(speakers[0]["voice"])}]
    else:
        speech_cfg = {
            "speakers": [
                {"speaker": str(s["speaker"]), "voice": str(s["voice"])}
                for s in speakers
            ]
        }

    body = {
        "model": model,
        "input": [{"type": "user_input", "content": content_items}],
        "response_format": {"type": "audio"},
        "generation_config": {"speech_config": speech_cfg},
    }
    req = urllib.request.Request(
        url,
        data=json.dumps(body).encode("utf-8"),
        method="POST",
        headers={**headers, "Content-Type": "application/json"},
    )
    opener = urlopen or urllib.request.urlopen
    try:
        with opener(req, timeout=timeout) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = ""
        try:
            detail = exc.read().decode("utf-8", errors="replace")[:500]
        except Exception:
            pass
        raise RuntimeError(
            scrub_secrets(f"{provider} Interactions TTS HTTP {exc.code}: {detail}", secrets)
        ) from None
    except Exception as exc:
        raise RuntimeError(
            scrub_secrets(f"{provider} Interactions TTS request failed: {exc}", secrets)
        ) from None

    wav_bytes, mime = _extract_interactions_audio(payload)
    usage = payload.get("usage") or payload.get("usageMetadata") or {}
    return wav_bytes, mime, usage, redacted
