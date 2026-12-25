# Luna-LLM-Tools

- The LLM, prompt and API-generator nodes of the Luna packs, 18 in one pack: a local GGUF prompt writer, a prompt writer
  for cloud, LM Studio, Strata and subscription models, a style library, dataset-caption nodes, image and video generators
  for GPT Image, Gemini and Grok, and voice library / dialogue nodes for Gemini 3.8 TTS.
- Every node's id is its display name, and every node sits in the category `Luna-LLM-Tools`.
- Each node has an (i) help button on its title bar, built from the node's own description and tooltips, and a chevron
  that folds the settings away.

## Install

Clone or copy this folder into `ComfyUI/custom_nodes/`, then restart ComfyUI:

```
cd ComfyUI/custom_nodes
git clone https://github.com/lunaaispace-eng/Luna-LLM-Tools
```

- Python dependencies are in `requirements.txt` (`pip install -r requirements.txt` with ComfyUI's Python).
- Each node needs only its own part:
  - **Luna-LLMPrompt** needs `llama-cpp-python`. On Windows use the JamePeng build; the guide is
    [docs/llama_cpp_windows_install.md](docs/llama_cpp_windows_install.md), and `tools/llama_cpp_windows_doctor.py`
    checks the install.
  - **Luna-LLMPromptAPI**, **Luna-GeminiImage**, **Luna-GeminiOmniVideo** need `google-genai` for Gemini, and
    Luna-LLMPromptAPI needs `anthropic` for its Anthropic provider.
- API keys go in a text file named `.env` in the main ComfyUI folder (`ComfyUI/.env`, next to `custom_nodes`), one per
  line, for example `GEMINI_API_KEY=your_key`. Copy the blank [.env.example](.env.example) there, rename the copy to
  `.env` and paste your keys; if you already have a `.env`, add the lines to it. The names are `GEMINI_API_KEY`,
  `OPENAI_API_KEY`, `XAI_API_KEY`, `ANTHROPIC_API_KEY`, `VERTEX_API_KEY`, `VERTEX_PROJECT`, and (optionally for
  Vertex AI extended voices & Voice Design) `GOOGLE_APPLICATION_CREDENTIALS`; they also work as environment variables.
  Keys and credentials are never saved in a workflow.

## Node tree

- **Luna-LLMPrompt**: Writes prompts with a local GGUF model (llama-cpp); reads `refs` from Luna-ImageLoader,
  Luna-H3-AssetLoader or Luna-H3-RefsOut; turns your @image1, @video1, @audio1 into the target model's tags. `fps`
  (optional, last): the frame rate of the `video` frames, unwired 24.
- **Luna-LLMPromptAPI**: Writes prompts with cloud, LM Studio, Strata or subscription models; reads the same `refs` and turns @ names
  into tags too. Subscriptions (Claude Max, ChatGPT, SuperGrok, Gemini) need the vendor's CLI installed and signed in
  once, no key: [Using a subscription](docs/README-LLM_Prompt.md#providers).
- Both writers send `refs` pictures each at its own size after `Image N (role, WxH)`, and each clip as 4 stills (first and
  last included) after `Video K, frame F of N (WxH)`. The clip sounds, standalone sounds, song and vocal stem go only where the
  model takes audio (Gemini, Gemini (Vertex) and Gemini (Antigravity) without Gemma; Gemma 4 with its projector on
  Luna-LLMPrompt). Elsewhere the brief names no sound and `@audioN` becomes words with a warning.
- **Luna-StylePrompt**: Picks an image style from a categorized library.
- **Luna-CombineStyles**: Blends up to 3 styles; the first one leads.
- **Luna-LoadImageForCaption**: Loads the next uncaptioned image in a folder, one per run.
- **Luna-SaveCaption**: Writes the caption as a text file next to the image.
- **Luna-GPTImage**: GPT Image generate and edit with your OpenAI API key.
- **Luna-GeminiImage**: Gemini image generate and edit with your API key (Gemini, or Vertex with `VERTEX_API_KEY`);
  Nano Banana 3 up to 8K.
- **Luna-GeminiOmniVideo**: Gemini Omni video: make, edit and extend, with your API key.
- **Luna-GrokImage**: Grok image generation with your API key.
- **Luna-GrokImageEdit**: Grok image edit with your API key.
- **Luna-GrokVideo**: Grok video generation with your API key.
- **Luna-GrokVideoReference**: Grok video from reference images.
- **Luna-GrokVideoFrames**: Grok video from start and end frames.
- **Luna-GrokVideoEdit**: Grok video edit with your API key.
- **Luna-GrokVideoExtend**: Grok video extension with your API key.
- **Luna-VoiceLibrary**: Manages, casts, designs, auditions and locks reusable character voice cards
  (`luna.voice-card/v1`) on disk using **Gemini 3.8 TTS** (`Gemini (Vertex)` OAuth2/API key or prepaid `Gemini` API key).
  Includes **`Use Saved ($0)`** offline playback, **`Cast (2,150)`** searchable in-node browser across all 2,150+ studio
  voices, and **`Design Custom`** persistent custom `voice_...` personas with automatic audition cleanup. Outputs
  `LUNA_VOICE_CARD`, clean WAV `AUDIO` references (`ref_audio_1`/`ref_audio_2`, auto-selecting ~5s phrase trims for
  2-speaker MiniMax H3 scenes), and copy-ready `<Audio N>` Ref2VA prompt hints.
- **Luna-VoiceDialogue**: Generates clean 1-to-4 character studio dialogue WAVs (**`1 Char`**, **`2 · Stitch`**,
  **`2 · Multi`**, **`3–4 · Stitch`**) from wired `LUNA_VOICE_CARD` inputs or standalone library dropdowns, with
  `[acting note]` per-line direction, live pre-run cost estimates, up to 4 timeline-aligned speaker stems
  (`speaker_1_audio`..`speaker_4_audio`), exact `seconds`, and `timing_json`. Guide:
  [docs/README-Voice_Library.md](docs/README-Voice_Library.md).
- The image and video nodes above also turn an @image1 typed into their `prompt` into the tag their model reads
  (details: [docs/README-LLM_Prompt.md](docs/README-LLM_Prompt.md), @ names).
- Each of them takes `refs` (last input, from Luna-ImageLoader, Luna-H3-AssetLoader or Luna-H3-RefsOut). Luna-GPTImage,
  Luna-GeminiImage, Luna-GeminiOmniVideo, Luna-GrokVideoReference and Luna-GrokVideoFrames send its pictures first in their
  reference list, then the wired ones, up to the node's limit; @imageN stays the loader's card N. Luna-GrokImage,
  -GrokImageEdit, -GrokVideo, -GrokVideoEdit and -GrokVideoExtend send no picture from it and warn.
- Luna-GrokVideo, -GrokVideoReference, -GrokVideoFrames and -GrokVideoExtend take an optional `seconds` socket (from
  Luna-H3-Canvas `seconds` or Luna-LoadVideo `duration`): rounded up to whole seconds, it wins over `duration`.

## Replaces

- Luna-LLM-Tools replaces **LLM_Prompt** and **ComfyUI-StylePromptLibrary**.
- Parts of ComfyUI-LunaBrowser and ComfyUI-GPTImage2 also went into it.
- Agent Chat and GPT Image Codex are not part of this pack.
- Node ids changed with the rename (for example `LLMPromptAPI` is now `Luna-LLMPromptAPI`), so workflows saved with the
  old nodes need those nodes swapped for the new ones.
- Server routes (`/llm_prompt/...`, `/llm_prompt_api/...`, the style library's), API-key variable names and model folders
  are unchanged, and the `luna_writer_api` module that ComfyUI-LunaStudio imports is still registered.
- Remove the old folders from `custom_nodes` when you install this pack.

## More documentation

The `docs/` folder keeps the long guides of the two packs it replaces, with the node names updated:
- `README-LLM_Prompt.md` (both prompt writers, presets, image and video nodes);
- `README-StylePromptLibrary.md`;
- `STYLE-CREATOR.md` (how to add styles);
- `README-Voice_Library.md` (`Luna-VoiceLibrary` and `Luna-VoiceDialogue`).

## Tests

```
python -m pytest tests
```

- Run with ComfyUI's Python; the tests import ComfyUI from the folder set in `tests/_comfy.py`
  (`tests/test_registration.py` also reads `COMFYUI_DIR`) and skip when it is missing.
- None calls a paid API.
- `tools/test_gemini_video.py` is a unittest file run with `python -m unittest discover -s tools -p "test_*.py"`; it needs
  `google-genai` and has a known failure.

## Licence

- MIT, see [LICENSE](LICENSE).
- Code adapted from other projects and its licences: [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
- The three `luna_*.mjs` frontend kit files are Apache-2.0.
