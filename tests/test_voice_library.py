"""Unit tests for voice_library.py — pure Python, no ComfyUI runtime or network calls."""

import base64
import io
import json
import math
import os
import struct
import sys
import tempfile
import unittest
import wave
from pathlib import Path

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import voice_library as vl


def make_wav(segments: list[tuple[float, float]], sr: int = 24000, freq: float = 220.0) -> bytes:
    """Build a 16-bit mono PCM WAV from [(duration_s, amplitude_0_to_1), ...]."""
    samples = []
    t = 0
    for dur, amp in segments:
        n = int(round(dur * sr))
        for _ in range(n):
            v = int(round(amp * 24000 * math.sin(2.0 * math.pi * freq * t / sr)))
            samples.append(max(-32767, min(32767, v)))
            t += 1
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(struct.pack(f"<{len(samples)}h", *samples))
    return buf.getvalue()


def wav_duration(raw: bytes) -> float:
    with wave.open(io.BytesIO(raw), "rb") as wf:
        return wf.getnframes() / wf.getframerate()


class VoiceLibraryTests(unittest.TestCase):
    def test_resolve_library_dir_env_override_and_refuses_unc(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            default = vl.resolve_library_dir("", comfy_root=root, env={})
            self.assertEqual(default, root / "user" / "default" / "luna_voice_library")

            env_path = str(root / "shared_voices")
            from_env = vl.resolve_library_dir("", comfy_root=root, env={"LUNA_VOICE_LIBRARY": env_path})
            self.assertEqual(from_env, Path(env_path))

            override_path = str(root / "custom_voices")
            from_override = vl.resolve_library_dir(override_path, comfy_root=root, env={"LUNA_VOICE_LIBRARY": env_path})
            self.assertEqual(from_override, Path(override_path))

            with self.assertRaises(RuntimeError):
                vl.resolve_library_dir(r"\\server\share\voices", comfy_root=root, env={})
            with self.assertRaises(RuntimeError):
                vl.resolve_library_dir("", comfy_root=root, env={"LUNA_VOICE_LIBRARY": "//server/share/voices"})

    def test_empty_library_and_save_load_roundtrip(self):
        with tempfile.TemporaryDirectory() as td:
            lib = Path(td) / "voices"
            self.assertEqual(vl.list_cards(lib), [])

            raw = make_wav([(0.2, 0.0), (2.5, 0.6), (0.35, 0.0), (1.8, 0.6), (0.4, 0.0), (2.8, 0.6), (0.3, 0.0)])
            saved = vl.save_card(
                lib,
                character="Aelira",
                voice="Gacrux",
                project="Architect of Souls",
                tags=["female", "warm", "intimate"],
                character_direction="Mature adult female voice, warm and velvety.",
                common_direction=vl.DEFAULT_COMMON_DIRECTION,
                sample_text="I remember the light falling through the windows. The room was quiet, and for a moment, everything felt right.",
                exact_style="Mature adult female voice, warm and velvety. " + vl.DEFAULT_COMMON_DIRECTION,
                request_body={"contents": [{"role": "user", "parts": [{"text": "Sample"}]}]},
                usage={"promptTokenCount": 50, "candidatesTokenCount": 180},
                raw_wav=raw,
                provider="Gemini (Vertex)",
                model="gemini-3.8-flash-tts",
                overwrite=False,
            )
            self.assertEqual(saved["schema"], "luna.voice-card/v1")
            self.assertEqual(saved["id"], "Aelira--Gacrux")
            self.assertEqual(saved["voice"], "Gacrux")
            self.assertTrue((lib / "Aelira--Gacrux" / "card.json").is_file())
            self.assertTrue((lib / "Aelira--Gacrux" / "full.wav").is_file())
            self.assertTrue((lib / "Aelira--Gacrux" / "trim_5s.wav").is_file())

            # Duplicate save without overwrite=True must refuse.
            with self.assertRaises(RuntimeError):
                vl.save_card(
                    lib,
                    character="Aelira",
                    voice="Gacrux",
                    project="Architect of Souls",
                    tags=[],
                    character_direction="Warm.",
                    common_direction=vl.DEFAULT_COMMON_DIRECTION,
                    sample_text="Test.",
                    exact_style="Warm.",
                    request_body={},
                    usage=None,
                    raw_wav=raw,
                    provider="Gemini (Vertex)",
                    model="gemini-3.8-flash-tts",
                    overwrite=False,
                )

            cards = vl.list_cards(lib)
            self.assertEqual(len(cards), 1)
            self.assertEqual(cards[0]["id"], "Aelira--Gacrux")
            label = vl.card_label(cards[0])
            self.assertIn("Aelira", label)
            self.assertIn("Gacrux", label)
            self.assertIn("Architect of Souls", label)

            loaded = vl.load_card(lib, label)
            self.assertEqual(loaded["id"], "Aelira--Gacrux")

            # Missing trim_5s.wav falls back cleanly to full.wav.
            (lib / "Aelira--Gacrux" / "trim_5s.wav").unlink()
            wav_bytes, used_kind, dur = vl.read_card_audio(lib, loaded, prefer="trim_5s")
            self.assertEqual(used_kind, "full")
            self.assertGreater(dur, 4.0)
            self.assertEqual(wav_bytes[:4], b"RIFF")

    def test_auto_trim_finds_phrase_pause_and_handles_continuous_speech(self):
        # Clear silence pause at 4.80s..5.20s inside an 8.3s clip
        with_pause = make_wav([(0.25, 0.0), (4.55, 0.6), (0.40, 0.0), (2.80, 0.6), (0.30, 0.0)])
        full_wav, full_meta, short_wav, short_meta = vl.auto_trim_voice_sample(with_pause, target_short_s=5.0)
        self.assertGreater(full_meta["duration_s"], 7.0)
        self.assertLess(full_meta["duration_s"], 8.2)
        self.assertGreaterEqual(short_meta["duration_s"], 4.4)
        self.assertLessEqual(short_meta["duration_s"], 5.2)
        self.assertIn("silence", short_meta["phrase_boundary"].lower())
        self.assertAlmostEqual(wav_duration(short_wav), short_meta["duration_s"], places=2)

        # Continuous tone with no silence gap at all -> graceful RMS dip fallback
        continuous = make_wav([(8.0, 0.5)])
        full_c, full_cm, short_c, short_cm = vl.auto_trim_voice_sample(continuous, target_short_s=5.0)
        self.assertGreater(full_cm["duration_s"], 7.5)
        self.assertGreaterEqual(short_cm["duration_s"], 3.5)
        self.assertLessEqual(short_cm["duration_s"], 5.8)
        self.assertEqual(short_c[:4], b"RIFF")

    def test_parse_dialogue_script_handles_tags_names_acting_notes_and_errors(self):
        c1 = {"id": "Aelira--Gacrux", "character": "Aelira", "speaker_id": "S1", "voice": "Gacrux"}
        c2 = {"id": "ReturnedMan--Algieba", "character": "Returned man", "speaker_id": "S2", "voice": "Algieba"}
        script = (
            "S1: [whispering softly] Who are you?\n"
            "\n"
            "Returned man: [gentle smile] Someone who would very much like to meet you.\n"
            "Aelira: I remember the light.\n"
            "S2: We used to go there.\n"
        )
        turns = vl.parse_dialogue_script(script, c1, c2)
        self.assertEqual(len(turns), 4)
        self.assertEqual(turns[0], {"slot": 1, "speaker_id": "S1", "character": "Aelira", "text": "Who are you?", "note": "whispering softly"})
        self.assertEqual(turns[1]["slot"], 2)
        self.assertEqual(turns[1]["note"], "gentle smile")
        self.assertEqual(turns[1]["text"], "Someone who would very much like to meet you.")
        self.assertEqual(turns[2]["slot"], 1)
        self.assertEqual(turns[2]["note"], "")
        self.assertEqual(turns[3]["slot"], 2)

        # Unlabeled line in 2-character mode must raise a clear error.
        with self.assertRaises(ValueError):
            vl.parse_dialogue_script("This line has no speaker label.", c1, c2)

    def test_stitch_turns_builds_aligned_mix_stems_and_timings(self):
        w1 = make_wav([(1.0, 0.5)], sr=24000, freq=220.0)
        w2 = make_wav([(1.5, 0.5)], sr=24000, freq=330.0)
        mixed, stem1, stem2, timings = vl.stitch_turns(
            [(1, w1, "Hello.", "Aelira", "Gacrux", "warm"), (2, w2, "Hi there.", "Returned man", "Algieba", "calm")],
            pause_ms=500,
            gain_1_db=-3.0,
            gain_2_db=0.0,
        )
        self.assertAlmostEqual(wav_duration(mixed), 3.0, places=3)
        self.assertAlmostEqual(wav_duration(stem1), 3.0, places=3)
        self.assertAlmostEqual(wav_duration(stem2), 3.0, places=3)
        self.assertEqual(len(timings), 2)
        self.assertEqual(timings[0]["start_s"], 0.0)
        self.assertAlmostEqual(timings[0]["end_s"], 1.0, places=3)
        self.assertAlmostEqual(timings[1]["start_s"], 1.5, places=3)
        self.assertAlmostEqual(timings[1]["end_s"], 3.0, places=3)

    def test_build_ref2va_prompt_hint_flags_h3_budget_over_15s(self):
        c1 = {"character": "Aelira", "voice": "Gacrux", "speaker_id": "S1"}
        c2 = {"character": "Returned man", "voice": "Algieba", "speaker_id": "S2"}
        hint_ok, meta_ok = vl.build_ref2va_prompt_hint(c1, 5.1, c2, 4.8)
        self.assertFalse(meta_ok["over_budget"])
        self.assertAlmostEqual(meta_ok["combined_s"], 9.9, places=2)
        self.assertIn("<Audio 1> is the voice-timbre reference for <Subject 1> (S1)", hint_ok)
        self.assertIn("<Audio 2> is the voice-timbre reference for <Subject 2> (S2)", hint_ok)
        self.assertIn("[reference generation + audio reference]", hint_ok)

        hint_over, meta_over = vl.build_ref2va_prompt_hint(c1, 10.1, c2, 6.85)
        self.assertTrue(meta_over["over_budget"])
        self.assertIn("WARNING", hint_over)

    def test_synthesize_tts_vertex_and_gemini_payloads_mocked(self):
        sample_wav = make_wav([(0.5, 0.4)], sr=24000)
        b64 = base64.b64encode(sample_wav).decode("ascii")
        seen = {}

        class FakeResp:
            def __enter__(self): return self
            def __exit__(self, *a): return False
            def read(self):
                return json.dumps({
                    "candidates": [{"content": {"parts": [{"inlineData": {"mimeType": "audio/wav", "data": b64}}]}}],
                    "usageMetadata": {"promptTokenCount": 40, "candidatesTokenCount": 15},
                }).encode("utf-8")

        def fake_urlopen(req, timeout=120):
            seen["url"] = req.full_url
            seen["key"] = req.get_header("X-goog-api-key")
            seen["body"] = json.loads(req.data.decode("utf-8"))
            return FakeResp()

        wav_out, mime, usage, endpoint = vl.synthesize_tts(
            provider="Gemini (Vertex)",
            model="gemini-3.8-flash-tts",
            text_parts=[{"text": "Hello.", "speechMetadata": {"style": "warm"}}],
            speech_config={"voiceConfig": {"voice": "Gacrux"}},
            api_key="test-key-not-real",
            project="my-gcp-proj",
            region="global",
            urlopen=fake_urlopen,
        )
        self.assertEqual(
            seen["url"],
            "https://aiplatform.googleapis.com/v1/projects/my-gcp-proj/locations/global/publishers/google/models/gemini-3.8-flash-tts:generateContent",
        )
        self.assertEqual(seen["key"], "test-key-not-real")
        self.assertEqual(seen["body"]["generationConfig"]["responseModalities"], ["AUDIO"])
        self.assertEqual(wav_out[:4], b"RIFF")
        self.assertEqual(usage["candidatesTokenCount"], 15)
        self.assertNotIn("my-gcp-proj", endpoint)

        # Also test L16 raw PCM wrapping fallback on Gemini Developer API route
        raw_pcm = b"\x00\x01" * 2400
        b64_pcm = base64.b64encode(raw_pcm).decode("ascii")

        class FakePcmResp(FakeResp):
            def read(self):
                return json.dumps({
                    "candidates": [{"content": {"parts": [{"inlineData": {"mimeType": "audio/L16;codec=pcm;rate=24000", "data": b64_pcm}}]}}],
                }).encode("utf-8")

        wav_pcm, mime_pcm, _, ep_dev = vl.synthesize_tts(
            provider="Gemini",
            model="gemini-3.8-flash-tts",
            text_parts=[{"text": "Hi."}],
            speech_config={"voiceConfig": {"voice": "Algieba"}},
            api_key="dev-key",
            urlopen=lambda req, timeout=120: FakePcmResp(),
        )
        self.assertEqual(wav_pcm[:4], b"RIFF")
        self.assertAlmostEqual(wav_duration(wav_pcm), 0.1, places=3)
        self.assertIn("generativelanguage.googleapis.com", ep_dev)


if __name__ == "__main__":
    unittest.main()
