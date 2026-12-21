# Luna-VoiceLibrary & Luna-VoiceDialogue

Two companion V3 nodes in `Luna-LLM-Tools` for locking character voices in a plain on-disk library and generating clean 1-character or 2-character studio dialogue using **Gemini 3.8 Flash TTS** (`gemini-3.8-flash-tts`) via **Gemini (Vertex)** or **Gemini Developer API** — using only Python's standard library (no extra packages, no ComfyUI credits).

## Credentials & Library Location

All settings are read from environment variables or `<ComfyUI>/ .env` (never stored in workflow JSON):

- **Gemini (Vertex) (default):** `VERTEX_API_KEY` and `VERTEX_PROJECT` (region `global`)
- **Gemini Developer API:** `GEMINI_API_KEY`
- **Voice Library folder:** `LUNA_VOICE_LIBRARY` (optional; defaults to `<ComfyUI>/user/default/luna_voice_library`, or override per node with `library_folder`)

### On-Disk Format (`luna.voice-card/v1`)

Each saved character lives in its own clearly named folder so external apps and future workflows can share the same library without migration:

```text
<library_root>/
  Character--Voice/
    card.json       # character name, voice, locked baseline direction, common direction, sample metadata, SHA-256
    full.wav        # clean full reference WAV (24 kHz, 16-bit mono PCM)
    trim_5s.wav     # ~5s phrase-boundary trim for 2-3 speaker MiniMax H3 Ref2VA scenes
```

## Node 1: `Luna-VoiceLibrary`

- **Use Saved Voice ($0 offline):**
  - Pick `voice_1` (and optionally `voice_2`) from the library.
  - Audition `▶ Full` and `▶ 5s` directly on the node face without queuing ComfyUI.
  - `ref_length = auto (full solo / 5s duo)` outputs `full.wav` for 1 speaker and `trim_5s.wav` for both speakers when 2 are selected, keeping combined audio within MiniMax H3's 15-second `ref_audio` budget.
  - Wire `voice_1` / `voice_2` (`LUNA_VOICE_CARD`) into `Luna-VoiceDialogue`, or wire `ref_audio_1` / `ref_audio_2` (`AUDIO`) straight into `MiniMaxH3ReferenceToVideo.ref_audio_0..1`.
- **Create & Save Voice:**
  - Pick any of the 30 prebuilt Gemini studio voices (used directly with no silent remixing), enter character name, project label, tags, baseline vocal direction, and a neutral ~18-24 word sample text.
  - Leave `save_to_library` **off** while auditioning; turn it **on** once approved to save `card.json`, `full.wav`, and an auto-detected phrase-boundary `trim_5s.wav` into the library.

## Node 2: `Luna-VoiceDialogue`

Takes locked voices either wired from `Luna-VoiceLibrary` (`voice_1` / `voice_2`) or selected directly from the library dropdowns.

- **1 Character:** Speaks `script` verbatim using the locked voice + baseline direction + optional `scene_direction`.
- **2 Characters (Per-Line Stitch):** Write one turn per line prefixed with `S1:` / `S2:` or the characters' names. Put optional per-line acting notes in square brackets right after the colon — they are stripped from the spoken text and merged into that turn's `speechMetadata.style`:
  ```text
  S1: [softly, hesitant] Who are you?
  S2: [warm, restrained smile] Someone who would very much like to meet you.
  ```
  Outputs the stitched mix (`audio`), timeline-aligned isolated tracks (`speaker_1_audio`, `speaker_2_audio`), exact duration (`seconds`), and per-turn timestamps (`timing_json`).
- **2 Characters (Native Multi-Speaker):** Sends both locked speakers in a single Gemini multi-speaker call.
- Enable `save_take` to write the WAV and a full JSON receipt (prompts, styles, timings, SHA-256 — never API keys) to ComfyUI `output/Luna_Voices/`.
