"""Tests for Luna-VoiceLibrary and Luna-VoiceDialogue ComfyUI V3 nodes and preview routes."""

import asyncio
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import _comfy
import voice_library as vl
from test_voice_library import make_wav


class FakeRequest:
    def __init__(self, query: dict[str, str]):
        self.rel_url = type("U", (), {"query": query})()


class VoiceNodesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mod = _comfy.load("voice_library_nodes")

    def _seed_library(self, root: Path):
        raw1 = make_wav([(0.2, 0.0), (4.6, 0.55), (0.35, 0.0), (2.7, 0.55), (0.2, 0.0)], sr=24000, freq=220.0)
        raw2 = make_wav([(0.2, 0.0), (4.5, 0.55), (0.35, 0.0), (2.4, 0.55), (0.2, 0.0)], sr=24000, freq=160.0)
        c1 = vl.save_card(
            root, character="Aelira", voice="Gacrux", project="Architect of Souls",
            tags=["female", "warm"], character_direction="Mature warm female voice.",
            common_direction=vl.DEFAULT_COMMON_DIRECTION,
            sample_text="I remember the light falling through the windows.",
            exact_style="Mature warm female voice.", request_body={}, usage=None, raw_wav=raw1,
        )
        c2 = vl.save_card(
            root, character="Returned man", voice="Algieba", project="Architect of Souls",
            tags=["male", "deep"], character_direction="Deep warm male voice.",
            common_direction=vl.DEFAULT_COMMON_DIRECTION,
            sample_text="There was a little place beyond the river.",
            exact_style="Deep warm male voice.", request_body={}, usage=None, raw_wav=raw2,
        )
        return c1, c2

    def test_schema_names_category_and_sockets(self):
        lib_schema = self.mod.LunaVoiceLibrary.GET_SCHEMA()
        dlg_schema = self.mod.LunaVoiceDialogue.GET_SCHEMA()
        self.assertEqual(lib_schema.node_id, "Luna-VoiceLibrary")
        self.assertEqual(lib_schema.display_name, "Luna-VoiceLibrary")
        self.assertEqual(lib_schema.category, "Luna-LLM-Tools")
        self.assertEqual(dlg_schema.node_id, "Luna-VoiceDialogue")
        self.assertEqual(dlg_schema.display_name, "Luna-VoiceDialogue")
        self.assertEqual(dlg_schema.category, "Luna-LLM-Tools")
        out_names = [o.display_name or o.id for o in dlg_schema.outputs]
        self.assertIn("seconds", out_names)
        self.assertIn("audio", out_names)

    def test_voice_library_use_saved_solo_and_duo_offline(self):
        with tempfile.TemporaryDirectory() as td:
            lib = Path(td) / "voices"
            c1, c2 = self._seed_library(lib)

            # Solo mode with ref_length=auto -> picks full.wav, zero network calls
            with patch.object(self.mod.vl, "synthesize_tts", side_effect=AssertionError("Must stay offline")):
                res1 = self.mod.LunaVoiceLibrary.execute(
                    mode="Use Saved Voice",
                    voice_1=c1["label"],
                    voice_2="(none)",
                    ref_length="auto (full solo / 5s duo)",
                    library_folder=str(lib),
                ).result
            v1, v2, aud1, aud2, hint1, log1 = res1
            self.assertEqual(v1["voice"], "Gacrux")
            self.assertIsNone(v2)
            self.assertEqual(aud1["sample_rate"], 24000)
            self.assertGreater(aud1["waveform"].shape[-1] / 24000, 6.5)
            self.assertIsNone(aud2)
            self.assertIn("<Audio 1>", hint1)
            self.assertNotIn("<Audio 2>", hint1)

            # Duo mode with ref_length=auto -> auto-selects trim_5s.wav for both (<= 15s H3 budget)
            with patch.object(self.mod.vl, "synthesize_tts", side_effect=AssertionError("Must stay offline")):
                res2 = self.mod.LunaVoiceLibrary.execute(
                    mode="Use Saved Voice",
                    voice_1=c1["label"],
                    voice_2=c2["label"],
                    ref_length="auto (full solo / 5s duo)",
                    library_folder=str(lib),
                ).result
            v1b, v2b, aud1b, aud2b, hint2, log2 = res2
            self.assertEqual(v2b["voice"], "Algieba")
            self.assertLessEqual(aud1b["waveform"].shape[-1] / 24000, 5.8)
            self.assertLessEqual(aud2b["waveform"].shape[-1] / 24000, 5.8)
            self.assertIn("<Audio 2>", hint2)
            self.assertNotIn("WARNING", hint2)

    def test_voice_library_create_audition_vs_save(self):
        with tempfile.TemporaryDirectory() as td:
            lib = Path(td) / "voices"
            fake_wav = make_wav([(0.2, 0.0), (4.5, 0.5), (0.4, 0.0), (2.6, 0.5), (0.2, 0.0)], sr=24000)

            with patch.object(self.mod, "_resolve_tts_credentials", return_value=("fake-key", "fake-proj")), \
                 patch.object(self.mod.vl, "synthesize_tts", return_value=(fake_wav, "audio/wav", {"candidatesTokenCount": 120}, "https://vertex/redacted")):
                # save_to_library=False -> audition only, library stays empty
                aud_res = self.mod.LunaVoiceLibrary.execute(
                    mode="Create & Save Voice",
                    create_character="Lyra",
                    create_project="New Film",
                    create_tags="female, soft",
                    create_voice="Kore",
                    create_direction="Warm clear adult female voice.",
                    create_common_direction=vl.DEFAULT_COMMON_DIRECTION,
                    create_sample_text="We walked down to the harbor before dawn.",
                    save_to_library=False,
                    library_folder=str(lib),
                ).result
                self.assertEqual(vl.list_cards(lib), [])
                self.assertEqual(aud_res[0]["character"], "Lyra")
                self.assertIn("Audition only", aud_res[5])

                # save_to_library=True -> writes card folder
                save_res = self.mod.LunaVoiceLibrary.execute(
                    mode="Create & Save Voice",
                    create_character="Lyra",
                    create_project="New Film",
                    create_tags="female, soft",
                    create_voice="Kore",
                    create_direction="Warm clear adult female voice.",
                    create_common_direction=vl.DEFAULT_COMMON_DIRECTION,
                    create_sample_text="We walked down to the harbor before dawn.",
                    save_to_library=True,
                    library_folder=str(lib),
                ).result
                cards = vl.list_cards(lib)
                self.assertEqual(len(cards), 1)
                self.assertEqual(cards[0]["id"], "Lyra--Kore")
                self.assertEqual(save_res[0]["id"], "Lyra--Kore")

    def test_voice_dialogue_single_and_two_character_modes(self):
        with tempfile.TemporaryDirectory() as td:
            lib = Path(td) / "voices"
            c1, c2 = self._seed_library(lib)
            w1 = make_wav([(1.0, 0.5)], sr=24000, freq=220.0)
            w2 = make_wav([(1.2, 0.5)], sr=24000, freq=160.0)
            calls = []

            def fake_tts(**kw):
                calls.append(kw)
                voice = (kw["speech_config"].get("voiceConfig") or {}).get("voice", "")
                return (w2 if voice == "Algieba" else w1), "audio/wav", {"candidatesTokenCount": 30}, "https://vertex/redacted"

            with patch.object(self.mod, "_resolve_tts_credentials", return_value=("k", "p")), \
                 patch.object(self.mod.vl, "synthesize_tts", side_effect=fake_tts):
                # 1 Character mode using wired voice_1
                r1 = self.mod.LunaVoiceDialogue.execute(
                    mode="1 Character",
                    script="Who are you?",
                    scene_direction="Quiet curiosity.",
                    voice_1_select="(none)",
                    voice_2_select="(none)",
                    library_folder=str(lib),
                    voice_1=c1,
                ).result
                audio1, s1_a, s2_a, secs1, tjson1, log1, s3_a, s4_a = r1
                self.assertAlmostEqual(secs1, 1.0, places=2)
                self.assertIsNotNone(s1_a)
                self.assertIsNone(s2_a)
                self.assertIsNone(s3_a)
                self.assertIsNone(s4_a)
                self.assertEqual(calls[-1]["speech_config"]["voiceConfig"]["voice"], "Gacrux")

                # 2 Characters (Per-Line Stitch)
                calls.clear()
                r2 = self.mod.LunaVoiceDialogue.execute(
                    mode="2 Characters (Per-Line Stitch)",
                    script="Aelira: [softly] Who are you?\nReturned man: [warm smile] Someone who wants to meet you.",
                    scene_direction="Intimate room.",
                    voice_1_select="(none)",
                    voice_2_select="(none)",
                    pause_ms=500,
                    voice_1_gain_db=0.0,
                    voice_2_gain_db=-2.0,
                    library_folder=str(lib),
                    voice_1=c1,
                    voice_2=c2,
                ).result
                audio2, s1_b, s2_b, secs2, tjson2, log2, s3_b, s4_b = r2
                self.assertIsNone(s3_b)
                self.assertIsNone(s4_b)
                self.assertEqual(len(calls), 2)
                self.assertAlmostEqual(secs2, 2.7, places=2)
                self.assertEqual(s1_b["waveform"].shape, audio2["waveform"].shape)
                self.assertEqual(s2_b["waveform"].shape, audio2["waveform"].shape)
                turns = json.loads(tjson2)
                self.assertEqual(len(turns), 2)
                self.assertEqual(turns[0]["character"], "Aelira")
                self.assertEqual(turns[1]["character"], "Returned man")
                self.assertIn("softly", calls[0]["text_parts"][0]["speechMetadata"]["style"])
                self.assertEqual(calls[0]["text_parts"][0]["text"], "Who are you?")

                # 2 Characters (Native Multi-Speaker)
                calls.clear()
                r3 = self.mod.LunaVoiceDialogue.execute(
                    mode="2 Characters (Native Multi-Speaker)",
                    script="S1: Wait.\nS2: I am right here.",
                    scene_direction="Quiet.",
                    voice_1_select=c1["label"],
                    voice_2_select=c2["label"],
                    library_folder=str(lib),
                ).result
                self.assertEqual(len(calls), 1)
                self.assertIn("multiSpeakerVoiceConfig", calls[0]["speech_config"])
                self.assertIsNotNone(r3[0])

    def test_preview_routes_guard_against_traversal_and_unc(self):
        with tempfile.TemporaryDirectory() as td:
            lib = Path(td) / "voices"
            c1, _ = self._seed_library(lib)

            # Valid library listing
            resp = asyncio.run(self.mod._route_library(FakeRequest({"folder": str(lib)})))
            self.assertEqual(resp.status, 200)
            payload = json.loads(resp.text)
            self.assertEqual(len(payload["voices"]), 2)
            self.assertIn(c1["id"], [v["id"] for v in payload["voices"]])

            # Valid audio fetch
            ok_audio = asyncio.run(self.mod._route_audio(FakeRequest({"folder": str(lib), "id": c1["id"], "kind": "full"})))
            self.assertEqual(ok_audio.status, 200)
            self.assertEqual(ok_audio.body[:4], b"RIFF")

            # Traversal & UNC must be refused
            bad_trav = asyncio.run(self.mod._route_audio(FakeRequest({"folder": str(lib), "id": "../voices", "kind": "full"})))
            self.assertGreaterEqual(bad_trav.status, 400)
            bad_unc = asyncio.run(self.mod._route_library(FakeRequest({"folder": r"\\server\share\voices"})))
            self.assertGreaterEqual(bad_unc.status, 400)

    def test_voice_design_extended_cast_and_four_char_dialogue(self):
        with tempfile.TemporaryDirectory() as td:
            lib = Path(td) / "voices"
            c1, c2 = self._seed_library(lib)
            fake_wav = make_wav([(0.2, 0.0), (4.6, 0.5), (0.35, 0.0), (2.4, 0.5), (0.2, 0.0)], sr=24000)

            # 1. Design & Save Voice on Gemini (Vertex) OAuth
            fake_design = {
                "id": "voice_designed_99",
                "display_name": "Oracle",
                "language_code": "en-GB",
                "gender": "female",
                "design_prompt": "Calm older British female storyteller.",
                "stored": True,
                "sample_wav": fake_wav,
                "usage": {"output_tokens": 40},
                "endpoint": "https://aiplatform.googleapis.com/v1beta1/projects/<VERTEX_PROJECT>/locations/global/voices",
                "request_body": {"store": True},
            }
            with patch.object(self.mod, "_resolve_voices_auth", return_value={"provider": "Gemini (Vertex)", "oauth_token": "secret-tok-xyz", "project": "secret-proj-999", "api_key": ""}), \
                 patch.object(self.mod.vl, "create_designed_voice", return_value=fake_design), \
                 patch.object(self.mod.vl, "synthesize_tts", return_value=(fake_wav, "audio/wav", {"output_tokens": 50}, "https://aiplatform.googleapis.com/v1beta1/projects/<VERTEX_PROJECT>/locations/global/publishers/google/models/gemini-3.8-flash-tts:generateContent")):
                d_res = self.mod.LunaVoiceLibrary.execute(
                    mode="Design & Save Voice",
                    create_character="Oracle",
                    create_project="Architect of Souls",
                    design_language="en-GB",
                    design_gender="female",
                    design_prompt="Calm older British female storyteller.",
                    create_sample_text="The lighthouse kept burning long after the ships stopped coming.",
                    save_to_library=True,
                    library_folder=str(lib),
                ).result
            c3 = d_res[0]
            self.assertEqual(c3["voice_source"], "designed")
            self.assertEqual(c3["voice_id"], "voice_designed_99")
            # Zero secrets in card.json or log
            card_txt = (lib / c3["id"] / "card.json").read_text(encoding="utf-8")
            self.assertNotIn("secret-tok-xyz", card_txt)
            self.assertNotIn("secret-proj-999", card_txt)
            self.assertNotIn("secret-tok-xyz", d_res[5])
            self.assertNotIn("secret-proj-999", d_res[5])

            # 1b. Design audition-only must delete temporary voice from project so quota stays clean
            deleted_ids = []
            with patch.object(self.mod, "_resolve_voices_auth", return_value={"provider": "Gemini (Vertex)", "oauth_token": "secret-tok-xyz", "project": "secret-proj-999", "api_key": ""}), \
                 patch.object(self.mod.vl, "create_designed_voice", return_value=fake_design), \
                 patch.object(self.mod.vl, "delete_designed_voice", side_effect=lambda **kw: deleted_ids.append(kw["voice_id"]) or True):
                aud_d = self.mod.LunaVoiceLibrary.execute(
                    mode="Design & Save Voice",
                    create_character="Temp Voice",
                    design_prompt="Warm baritone.",
                    save_to_library=False,
                    library_folder=str(lib),
                ).result
            self.assertEqual(deleted_ids, ["voice_designed_99"])
            self.assertIn("Audition only", aud_d[5])

            # 2. Cast extended voice via prepaid Gemini API key
            with patch.object(self.mod, "_resolve_voices_auth", return_value={"provider": "Gemini", "oauth_token": "", "project": "", "api_key": "prepaid-secret-key"}), \
                 patch.object(self.mod.vl, "synthesize_tts_interactions", return_value=(fake_wav, "audio/wav", {"output_tokens": 45}, "https://generativelanguage.googleapis.com/v1beta/interactions")):
                ext_res = self.mod.LunaVoiceLibrary.execute(
                    mode="Create & Save Voice",
                    provider="Gemini",
                    create_character="Guard",
                    create_project="Architect of Souls",
                    extended_voice_id="en-GB-extended-baritone-01",
                    create_sample_text="State your business at the gate.",
                    save_to_library=True,
                    library_folder=str(lib),
                ).result
            c4 = ext_res[0]
            self.assertEqual(c4["voice_source"], "extended")
            self.assertEqual(c4["voice_id"], "en-GB-extended-baritone-01")
            self.assertNotIn("prepaid-secret-key", ext_res[5])

            # 3. 3-4 Character Stitch mode mixing classic + designed + extended voices
            short_w = make_wav([(0.5, 0.45)], sr=24000)
            with patch.object(self.mod, "_resolve_tts_credentials", return_value=("vkey-secret", "vproj-secret")), \
                 patch.object(self.mod, "_resolve_voices_auth", return_value={"provider": "Gemini (Vertex)", "oauth_token": "tok-secret", "project": "vproj-secret", "api_key": ""}), \
                 patch.object(self.mod, "_auth_capabilities", return_value={"has_vertex_oauth": True, "has_vertex_key": True, "has_gemini_key": False}), \
                 patch.object(self.mod.vl, "synthesize_tts", return_value=(short_w, "audio/wav", {}, "https://vertex/classic")), \
                 patch.object(self.mod.vl, "synthesize_tts_interactions", return_value=(short_w, "audio/wav", {}, "https://vertex/interactions")):
                ens = self.mod.LunaVoiceDialogue.execute(
                    mode="3-4 Characters (Per-Line Stitch)",
                    script="S1: Wait.\nS2: Look.\nOracle: Listen closely.\nGuard: Halt.",
                    pause_ms=250,
                    library_folder=str(lib),
                    voice_1=c1,
                    voice_2=c2,
                    voice_3=c3,
                    voice_4=c4,
                ).result
            audio_m, s1, s2, secs, tjson, log, s3, s4 = ens
            self.assertIsNotNone(s3)
            self.assertIsNotNone(s4)
            self.assertEqual(s3["waveform"].shape, audio_m["waveform"].shape)
            self.assertEqual(s4["waveform"].shape, audio_m["waveform"].shape)
            self.assertEqual(len(json.loads(tjson)), 4)
            self.assertNotIn("vkey-secret", log)
            self.assertNotIn("tok-secret", log)

    def test_catalog_route_exposes_no_secrets_and_supports_fallback(self):
        with tempfile.TemporaryDirectory() as td:
            lib = Path(td) / "voices"
            lib.mkdir()
            # Fallback to 30 classic voices when no OAuth/Gemini key is configured
            with patch.object(self.mod, "_auth_capabilities", return_value={"has_vertex_oauth": False, "has_vertex_key": True, "has_gemini_key": False}):
                resp = asyncio.run(self.mod._route_catalog(FakeRequest({"folder": str(lib), "provider": "Gemini (Vertex)", "q": "gacrux"})))
            self.assertEqual(resp.status, 200)
            data = json.loads(resp.text)
            self.assertEqual(data["catalog_mode"], "classic_30")
            self.assertEqual(data["filtered"], 1)
            self.assertEqual(data["voices"][0]["id"], "Gacrux")
            # Must expose only boolean auth flags, never paths/keys/emails
            self.assertEqual(set(data["auth"].keys()), {"has_vertex_oauth", "has_vertex_key", "has_gemini_key"})
            for v in data["auth"].values():
                self.assertIsInstance(v, bool)


if __name__ == "__main__":
    unittest.main()
