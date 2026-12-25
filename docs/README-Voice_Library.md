# Luna-VoiceLibrary & Luna-VoiceDialogue

Two companion V3 nodes in `Luna-LLM-Tools` for casting, designing, locking, and reusing character voices in a plain on-disk library, and generating clean 1-to-4 character studio dialogue using **Gemini 3.8 TTS** (`gemini-3.8-flash-tts` and `gemini-3.8-flash-lite-tts`) on either **Google Cloud Vertex AI (`Gemini (Vertex)`)** or the **Gemini Developer API (`Gemini`)**.

## Credentials & Library Location

All credentials and paths are read strictly from environment variables or `<ComfyUI>/.env` (never stored in node widgets, workflow JSON, voice cards, receipts, logs, or HTTP responses):

| Provider | What to set in `<ComfyUI>/.env` | Features unlocked |
| :--- | :--- | :--- |
| **`Gemini (Vertex)` — full (recommended for Google Cloud)** | `GOOGLE_APPLICATION_CREDENTIALS=<path-to-service-account.json>` *(Service Account with **Agent Platform User** / `roles/aiplatform.user` role)* + `VERTEX_PROJECT=<project-id>` *(optional if in the JSON)* | All **2,150+ extended voices**, **Voice Design** (custom persistent `voice_...` personas), classic 30 prebuilt voices, 1–4 speaker dialogue (`v1beta1` OAuth2). Also works with `gcloud auth application-default login` ADC. |
| **`Gemini (Vertex)` — API key only** | `VERTEX_API_KEY=<key>` + `VERTEX_PROJECT=<project-id>` | Classic **30 prebuilt studio voices** and 1–4 speaker dialogue (`generateContent`). |
| **`Gemini` (prepaid Gemini Developer API)** | `GEMINI_API_KEY=<key>` | All **2,150+ extended voices**, **Voice Design**, classic 30 voices, and 1–4 speaker dialogue (`v1beta` Voices & Interactions API). |

- **Voice Library folder:** set `LUNA_VOICE_LIBRARY=<local-folder>` in `<ComfyUI>/.env` to share one library across projects and apps (defaults to `<ComfyUI>/user/default/luna_voice_library`, or override per node under **`⚙` → `library_folder`**).
- **Secret hygiene:** credentials are sent only to hardcoded Google hosts (`aiplatform.googleapis.com` / `generativelanguage.googleapis.com`). Logged endpoints redact `<VERTEX_PROJECT>`, error messages scrub tokens/keys/paths, and `/luna_voice/catalog` returns only public voice metadata plus boolean capability flags.

### On-Disk Format (`luna.voice-card/v1`)

Each saved character lives in its own folder so external apps and workflows share the same library without migration:

```text
<library_root>/
  .voices_catalog_vertex.json   # local 24h cache of public voice metadata ($0 browsing, zero secrets)
  .takes/                       # the last 400 recorded lines, so a new pause or volume never records them again
  .audition/                    # the designed voice you listened to last, until you save or replace it
  Character--Voice/
    card.json                   # character, voice, voice_source, voice_id, voice_meta, directions, SHA-256
    full.wav                    # clean full reference WAV (24 kHz, 16-bit mono PCM)
    trim_5s.wav                 # ~5s natural phrase-boundary trim for 2-speaker MiniMax H3 scenes
```

Existing `luna.voice-card/v1` cards (without `voice_source` / `voice_id`) continue to work unchanged.

---

## Node 1: `Luna-VoiceLibrary`

Use the top pills on the node face to switch modes, **`⚙`** to toggle extra settings (`provider`, `model`, `create_voice`, `create_tags`, `create_common_direction`, `overwrite_existing`, `library_folder`), **`↻`** to refresh the library & catalog, and the title-bar **`⌄`** chevron to fold widgets away.

### 1. `Use Saved ($0)` — Offline Library Playback & References
- Select **`voice_1`** (and optionally **`voice_2`**) from your saved characters.
- Audition **`▶ Full`** and **`▶ 5s`** directly on the node face with zero API calls.
- **`ref_length = auto (full solo / 5s duo)`** automatically sends `full.wav` for 1 speaker and `trim_5s.wav` for 2 speakers to keep combined audio within MiniMax H3's **15-second** `ref_audio` ceiling (displayed in the status bar).
- **Wiring:**
  - `voice_1` / `voice_2` (`LUNA_VOICE_CARD`) → `Luna-VoiceDialogue.voice_1` / `voice_2`.
  - `ref_audio_1` / `ref_audio_2` (`AUDIO`) → `MiniMaxH3ReferenceToVideo.ref_audio_0` / `ref_audio_1`, with `prompt_hint` giving copy-ready `<Audio N>` Ref2VA lines.

### 2. `Cast (2,150)` — Browse & Lock from All 2,150+ Studio Voices
- Browse and filter the locally cached catalog by **Search** (name, accent, timbre, persona), **Language** (53 locales), **Gender**, and **Pitch** at \$0.
- Click any row to select it (highlights in accent gold and sets `extended_voice_id`).
- Fill in **`create_character`**, **`create_project`**, optional **`create_direction`**, and a neutral ~18–24 word **`create_sample_text`**.
- Keep **`save_to_library = false`** to audition first (listen via **`▶ Full`** / **`▶ 5s`** on the `LAST` card); each run records a new reading. Toggle **`save_to_library = true`** once approved: it saves the recording you just heard, with no new call, as `card.json`, `full.wav`, and an auto-detected phrase-boundary `trim_5s.wav`.

### 3. `Design Custom` — Invent a Persistent Character Voice
- Describe **permanent vocal traits only** in **`design_prompt`** (*age, vocal texture, pitch, accent, cadence, warmth* — keep temporary emotions for dialogue scenes later), set **`create_character`**, **`create_project`**, **`design_language`**, and **`design_gender`**.
- **Audition (`save_to_library = false`):** designs a voice and plays its preview. That voice waits until you save it or design another one; the one it replaces is removed from your Google project, so at most one unsaved voice counts toward your 200-voice limit.
- **Lock (`save_to_library = true`):** keeps the voice you just heard (a new one is designed only if you changed its description, name, language or gender), with its persistent `voice_...` ID in your Google project, synthesizes your neutral **`create_sample_text`** in that voice (or falls back to the preview audio if blank), and saves `card.json` + `full.wav` + `trim_5s.wav` locally.

---

## Node 2: `Luna-VoiceDialogue`

Accepts locked voices either wired from `Luna-VoiceLibrary` (`voice_1`..`voice_4` — their dropdown selectors hide automatically and show `[wired]` cards on the face) or chosen directly from the library dropdowns.

- **`1 Char`:** Speaks `script` verbatim using `voice_1`'s locked voice + baseline direction + optional `scene_direction`. An optional leading `[acting note]` is stripped into delivery style without being spoken aloud.
- **`2 · Stitch` *(recommended for film & DaVinci Resolve)*:** Write one turn per line prefixed with `S1:` / `S2:` or character names, with optional `[acting note]` right after the colon:
  ```text
  S1: [softly, hesitant] Who are you?
  S2: [warm, restrained smile] Someone who would very much like to meet you.
  ```
  Controls `pause_ms` and per-speaker `voice_1_gain_db` / `voice_2_gain_db`. Outputs the stitched mix (`audio`), timeline-aligned isolated tracks (`speaker_1_audio`, `speaker_2_audio`), exact duration (`seconds`), and per-turn timestamps (`timing_json`).
- **`2 · Multi`:** Sends both speakers in a single native multi-speaker call for rapid banter (outputs `audio`; isolated stems are `None`).
- **`3–4 · Stitch`:** Ensemble scenes using `S1:`..`S4:` or character names (wire a second `Luna-VoiceLibrary` into `voice_3` / `voice_4` or pick from dropdowns), with per-speaker gains and 4 timeline-aligned stems (`speaker_1_audio`..`speaker_4_audio`).
- **`take`:** every recorded line is kept. Change `pause_ms`, a gain or `save_take` and you hear the same performance, with no new call. A line whose words, voice or direction you edit is recorded again by itself. Set another `take` number to record all lines anew; go back to a number to get its recordings back. The log says how many lines were recorded and how many were kept.
- A card that already exists is refused before any paid call, in Cast and in Design (turn on `overwrite_existing` to replace it).
- **Saving takes (`⚙` → `save_take`):** writes the rendered WAV and a JSON receipt (prompts, styles, timings, SHA-256 — never credentials) into `<ComfyUI>/output/Luna_Voices/` using `take_name` or an automatic UTC timestamp.

## Cost Awareness

Both node faces display a live client-side pre-run estimate (`Est. ~0.2¢ · ~9s`) computed from your script and selected model (`gemini-3.8-flash-tts` for studio acting, `gemini-3.8-flash-lite-tts` for lower-cost drafts). Browsing the cached 2,150-voice catalog and playing saved voices in `Use Saved ($0)` make zero paid API calls.
