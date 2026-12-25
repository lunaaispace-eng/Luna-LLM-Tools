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

    def test_scrub_secrets_redacts_keys_tokens_paths_and_pem(self):
        fake_bearer = "ya29." + "fake_tok_9999"
        fake_gkey = "AIza" + "SyFakeTestKey123456789"
        fake_path = r"C:\fake\creds.json"
        fake_pem = "-----BEGIN " + "PRIVATE KEY-----abc-----END " + "PRIVATE KEY-----"
        raw = f"Error calling with Bearer {fake_bearer} and {fake_gkey} using path {fake_path} {fake_pem}"
        cleaned = vl.scrub_secrets(raw, [fake_path])
        self.assertNotIn(fake_bearer, cleaned)
        self.assertNotIn(fake_gkey, cleaned)
        self.assertNotIn(fake_path, cleaned)
        self.assertNotIn("PRIVATE KEY", cleaned)
        self.assertIn("[REDACTED]", cleaned)

    def test_four_speaker_script_and_four_stem_stitch(self):
        cards = [
            {"character": "Aelira", "voice": "Gacrux"},
            {"character": "Returned man", "voice": "Algieba"},
            {"character": "Archivist", "voice": "Orus", "voice_id": "voice_custom_3"},
            {"character": "Child", "voice": "Leda"},
        ]
        script = (
            "S1: First line.\n"
            "Returned man: [softly] Second line.\n"
            "Archivist: Third line.\n"
            "S4: Fourth line.\n"
        )
        turns = vl.parse_dialogue_script(script, *cards)
        self.assertEqual([t["slot"] for t in turns], [1, 2, 3, 4])
        self.assertEqual(turns[2]["character"], "Archivist")

        wavs = [make_wav([(0.5, 0.4)], sr=24000, freq=200.0 + i * 40) for i in range(4)]
        mix, stems, timings = vl.stitch_turns(
            [
                (1, wavs[0], "First", "Aelira", "Gacrux", ""),
                (2, wavs[1], "Second", "Returned man", "Algieba", ""),
                (3, wavs[2], "Third", "Archivist", "Orus", ""),
                (4, wavs[3], "Fourth", "Child", "Leda", ""),
            ],
            pause_ms=250,
            gain_3_db=-1.0,
            gain_4_db=1.0,
            return_four_stems=True,
        )
        self.assertEqual(len(stems), 4)
        self.assertAlmostEqual(wav_duration(mix), 2.75, places=2)
        for st in stems:
            self.assertAlmostEqual(wav_duration(st), 2.75, places=2)
        self.assertEqual([t["speaker"] for t in timings], ["S1", "S2", "S3", "S4"])

    def test_dual_provider_catalog_cache_and_filter(self):
        pages = [
            {
                "voices": [
                    {"id": "achernar", "display_name": "Achernar", "type": "VOICE_TYPE_PREBUILT", "language_code": "en-US", "gender": "female", "pitch": "PITCH_HIGH", "accent": "General American", "persona": "Storyteller", "description": "Soft warm voice."},
                    {"id": "uk_baritone", "display_name": "Arthur", "type": "VOICE_TYPE_PREBUILT", "language_code": "en-GB", "gender": "male", "pitch": "PITCH_LOW", "accent": "British", "persona": "Narrator", "description": "Deep gravelly narrator."},
                ],
                "next_page_token": "p2",
            },
            {
                "voices": [
                    {"id": "voice_custom_1", "display_name": "Elena Custom", "type": "prompted", "language_code": "ro-RO", "gender": "female", "pitch": "medium", "description": "Custom cinematic voice."},
                ],
            },
        ]
        seen_urls = []
        seen_headers = []

        class FakeResp:
            def __init__(self, payload):
                self._payload = payload
            def __enter__(self): return self
            def __exit__(self, *a): return False
            def read(self): return json.dumps(self._payload).encode("utf-8")

        def fake_open(req, timeout=25):
            seen_urls.append(req.full_url)
            seen_headers.append(dict(req.header_items()))
            idx = 1 if "pageToken=p2" in req.full_url else 0
            return FakeResp(pages[idx])

        with tempfile.TemporaryDirectory() as td:
            lib = Path(td)
            voices, from_cache = vl.load_cached_catalog(
                lib, provider="Gemini (Vertex)", oauth_token="tok-123", project="proj-xyz", urlopen=fake_open,
            )
            self.assertFalse(from_cache)
            self.assertEqual(len(voices), 3)
            self.assertTrue(seen_urls[0].startswith("https://aiplatform.googleapis.com/v1beta1/projects/proj-xyz/locations/global/voices"))
            self.assertEqual(seen_headers[0]["Authorization"], "Bearer tok-123")

            # Cache file must contain zero secrets or project IDs
            cache_text = (lib / ".voices_catalog_vertex.json").read_text(encoding="utf-8")
            self.assertNotIn("tok-123", cache_text)
            self.assertNotIn("proj-xyz", cache_text)

            # Second call reads from cache with zero HTTP calls
            voices2, from_cache2 = vl.load_cached_catalog(
                lib, provider="Gemini (Vertex)", oauth_token="tok-123", project="proj-xyz",
                urlopen=lambda *a, **kw: (_ for _ in ()).throw(AssertionError("Should use cache")),
            )
            self.assertTrue(from_cache2)
            self.assertEqual(len(voices2), 3)

            # Prepaid Gemini API key works with the exact same function
            seen_urls.clear()
            seen_headers.clear()
            g_voices, g_cached = vl.load_cached_catalog(
                lib, provider="Gemini", api_key="prepaid-key-1", urlopen=fake_open,
            )
            self.assertFalse(g_cached)
            self.assertEqual(len(g_voices), 3)
            self.assertTrue(seen_urls[0].startswith("https://generativelanguage.googleapis.com/v1beta/voices"))
            self.assertEqual(seen_headers[0]["X-goog-api-key"], "prepaid-key-1")

            # Filter test
            res = vl.filter_catalog(voices, lang="en-GB", gender="male", pitch="low", q="gravelly")
            self.assertEqual(res["total"], 3)
            self.assertEqual(res["filtered"], 1)
            self.assertEqual(res["voices"][0]["id"], "uk_baritone")

    def test_dual_provider_voice_design_and_interactions_tts(self):
        sample_wav = make_wav([(0.6, 0.5)], sr=24000)
        b64 = base64.b64encode(sample_wav).decode("ascii")
        calls = []

        class FakeResp:
            def __init__(self, payload):
                self._payload = payload
            def __enter__(self): return self
            def __exit__(self, *a): return False
            def read(self): return json.dumps(self._payload).encode("utf-8")

        def fake_design_open(req, timeout=120):
            calls.append((req.full_url, dict(req.header_items()), json.loads(req.data.decode("utf-8"))))
            return FakeResp({
                "id": "voice_abc123",
                "display_name": "Old Astronomer",
                "language_code": "en-GB",
                "gender": "male",
                "sample_audio": {"mime_type": "audio/wav", "data": b64},
            })

        designed = vl.create_designed_voice(
            provider="Gemini (Vertex)",
            model="gemini-3.8-flash-tts",
            display_name="Old Astronomer",
            design_prompt="Warm British astronomer in his 60s.",
            language_code="en-GB",
            gender="male",
            store=True,
            oauth_token="tok-secret",
            project="proj-secret",
            urlopen=fake_design_open,
        )
        self.assertEqual(designed["id"], "voice_abc123")
        self.assertEqual(designed["sample_wav"][:4], b"RIFF")
        self.assertNotIn("proj-secret", designed["endpoint"])
        self.assertEqual(calls[0][1]["Authorization"], "Bearer tok-secret")

        # Prepaid Gemini Developer API Voice Design
        calls.clear()
        designed_g = vl.create_designed_voice(
            provider="Gemini",
            model="gemini-3.8-flash-tts",
            display_name="Old Astronomer",
            design_prompt="Warm British astronomer in his 60s.",
            api_key="gkey-secret",
            urlopen=fake_design_open,
        )
        self.assertEqual(designed_g["id"], "voice_abc123")
        self.assertEqual(calls[0][0], "https://generativelanguage.googleapis.com/v1beta/voices")
        self.assertEqual(calls[0][1]["X-goog-api-key"], "gkey-secret")

        # Interactions TTS (multi-speaker on Vertex + single-speaker on Gemini)
        calls.clear()
        def fake_inter_open(req, timeout=120):
            calls.append((req.full_url, dict(req.header_items()), json.loads(req.data.decode("utf-8"))))
            return FakeResp({
                "steps": [{"type": "model_output", "content": [{"type": "audio", "mime_type": "audio/wav", "data": b64}]}],
                "usage": {"output_tokens": 20},
            })

        wav_v, _, usage_v, ep_v = vl.synthesize_tts_interactions(
            provider="Gemini (Vertex)",
            model="gemini-3.8-flash-tts",
            turns=[{"text": "Hello.", "speaker": "S1", "style": "softly"}, {"text": "Hi.", "speaker": "S2"}],
            speakers=[{"speaker": "S1", "voice": "voice_abc123"}, {"speaker": "S2", "voice": "achernar"}],
            oauth_token="tok-secret",
            project="proj-secret",
            urlopen=fake_inter_open,
        )
        self.assertEqual(wav_v[:4], b"RIFF")
        self.assertNotIn("proj-secret", ep_v)
        self.assertEqual(calls[0][2]["generation_config"]["speech_config"]["speakers"][0]["voice"], "voice_abc123")

        wav_g, _, _, ep_g = vl.synthesize_tts_interactions(
            provider="Gemini",
            model="gemini-3.8-flash-tts",
            turns=[{"text": "Hello.", "style": "warm"}],
            speakers=[{"voice": "voice_abc123"}],
            api_key="gkey-secret",
            urlopen=fake_inter_open,
        )
        self.assertEqual(wav_g[:4], b"RIFF")
        self.assertEqual(ep_g, "https://generativelanguage.googleapis.com/v1beta/interactions")
        self.assertEqual(calls[1][2]["generation_config"]["speech_config"], [{"voice": "voice_abc123"}])

    def test_cost_estimator_returns_reasonable_pennies(self):
        est = vl.estimate_tts_cost_usd("I remember the light falling through the windows. The room was quiet.", "gemini-3.8-flash-tts")
        self.assertGreater(est["est_seconds"], 3.0)
        self.assertGreater(est["est_cents"], 0.05)
        self.assertLess(est["est_cents"], 2.0)


if __name__ == "__main__":
    unittest.main()
