> Carried over from LLM_Prompt (README.md) into Luna-LLM-Tools (2026-10-28), node names updated. Install for the whole pack: see the root README.md.

# Luna-LLMPrompt

ComfyUI nodes for local and API-based prompt generation, built around a Markdown system-prompt library and reliable positive/negative output splitting.

This pack is aimed at image and video generation workflows where an LLM turns a short idea, style block, image, video, or reference input into a cleaner generation prompt.

### API video input

- Connect a ComfyUI **VIDEO** output to `Luna-LLMPromptAPI`'s `video` socket.
- To assemble frames and a soundtrack, use **Create Video** with images, audio, and the correct source frame rate.
- An image batch alone contains no audio.

- `video_input_mode = auto` sends native video to Gemini, including embedded
  audio; other providers receive sampled still images. `native_video` explicitly
  requires Gemini. `sampled_frames` sends silent stills with any provider.
- `gemini_video_fps` controls Gemini's native visual sampling rate (default **2
  fps**, range 0.1–24). It does not change playback speed or remove audio.
- `video_sample_frames` caps the evenly spaced still frames in sampled mode
  (default **32**, range 1–256). `vision_mp` applies to these stills and reference
  images, not the native video.
- The existing `frames` socket still describes the **target clip length for H3
  validation**; it does not control input sampling.

- Native mode exports the logical clip as MP4/H.264, retaining its audio and trim, uploads it through Gemini Files,
  waits for processing, and deletes that temporary upload after generation (including error paths).
- Higher sampling rates/counts increase token use and cost.
- Sending the clip and Google's reading of it may take 15 minutes. From then on the timeout in ⚙ counts, as for any request.
- The `log` output identifies native video versus silent sampled frames.
- Image batches remain supported alongside video, in their original image order.

- Requires a video-capable Gemini model and `google-genai` with `VideoMetadata.fps` support.
- See [Google's video input
  documentation](https://ai.google.dev/gemini-api/docs/generate-content/video-understanding).

## Nodes

| Node | What it does |
| --- | --- |
| `Luna-LLMPrompt` | Local GGUF prompt generation through `llama-cpp-python`. Supports Qwen, Gemma, Llama-style models, vision projectors, image/reference/video/audio inputs, model-family presets, and model caching. |
| `Luna-LLMPromptAPI` | Prompt generation with cloud models (Gemini, Grok, OpenAI), local models through LM Studio or Strata, your subscriptions (Claude Max, Codex, SuperGrok, Gemini through Antigravity) or any OpenAI-compatible server. Same presets and output splitter as the local node; quality levels, a ⚙ panel, audio input on Gemini. |
| `Luna-GeminiImage` | Google Gemini image generation and editing (Nano Banana Pro / Nano Banana 2.1 / Nano Banana 2) using your own `GEMINI_API_KEY`. Live model list, up to 4K, reference-image editing, multimodal text + thought-image outputs. |
| `Luna-GeminiOmniVideo` | Google Gemini Omni (`gemini-omni-1.2-flash`) text/image-to-video, video edit and extend over the Interactions API, 3–15 s, with your own `GEMINI_API_KEY`. |
| `Luna-GPTImage` | OpenAI GPT Image generation and editing (gpt-image-2.6 and 2.5 flare / sunburst, gpt-image-2) with your own `OPENAI_API_KEY`: free sizes up to 3840x2160, multi-image edit, MASK inpainting, transparent background. |
| `Luna-GrokImage` | Direct xAI Grok Imagine text-to-image using your own `XAI_API_KEY`. |
| `Luna-GrokImageEdit` | Direct xAI Grok Imagine image edit. |
| `Luna-GrokVideo` | Direct xAI Grok Imagine text/image-to-video. |
| `Luna-GrokVideoReference` | Direct xAI Grok Imagine video generation from up to 14 reference images and up to 3 voices. |
| `Luna-GrokVideoFrames` | Direct xAI Grok Imagine video from a first frame, last frame and/or keyframes. |
| `Luna-GrokVideoEdit` | Direct xAI Grok Imagine video edit. |
| `Luna-GrokVideoExtend` | Direct xAI Grok Imagine video extension. |
| `Luna-LoadImageForCaption` | Dataset captioning: loads the next uncaptioned image from a folder, one per run. |
| `Luna-SaveCaption` | Writes the caption next to its image as `<filename>.<ext>`. |

## Highlights

- Local GGUF and cloud/API prompt generation in one pack.
- Shared `prompts/*.md` preset library.
- Hardened `[POSITIVE]` / `[NEGATIVE]` output contract.
- Robust output cleaner for thinking blocks, code fences, role prefixes, planning text, JSON wrappers, and prompt labels.
- Automatic local model scanning from ComfyUI `models/LLM`.
- Automatic mmproj pairing for local vision GGUF models.
- Model family detected from the GGUF `general.architecture` header, not the filename, so repackaged quants route correctly.
- Model-card sampling for every local model family, per mode (see Model-card sampling).
- Reasoning is surfaced on the `log` output when thinking is enabled, instead of being silently discarded.
- Guarded `llama_cpp` import so API/Grok nodes can still load if the local GGUF wheel is missing or broken.
- API keys are read from environment variables or `.env`; they are not saved in workflow JSON.
- Basic/Advanced UI split for both local and API nodes.
- No SAM/bbox input workflow in the LLM nodes. That feature was intentionally removed.

## Installation

Clone into your ComfyUI custom nodes folder:

```bash
cd ComfyUI/custom_nodes
git clone https://github.com/lunaaispace-eng/Luna-LLM-Tools.git
```

- Restart ComfyUI after installing or updating Python files.
- Hard-refresh the browser after frontend JavaScript changes.

## Requirements

| Package | Needed for | Notes |
| --- | --- | --- |
| `llama-cpp-python` | `Luna-LLMPrompt` local GGUF node | Recommended: JamePeng's fork/build with Gemma4, Qwen35, and Qwen3VL handlers; 0.3.48+ for MTP, 0.4.x for Gemma 4 drafters (tested: 0.4.2). |
| `torch`, `numpy`, `Pillow` | Tensor/image handling | Usually already present in ComfyUI. |
| `soundfile`, `torchaudio` | Audio input | Optional; used only when audio is connected. |
| `PyYAML` | Prompt preset frontmatter | Optional; without it, filenames become preset labels. |
| `google-genai` | Gemini native API | Needed by `Luna-LLMPromptAPI` when using Gemini. |

- Windows users who want the local GGUF node should read the dedicated install guide:
  [docs/llama_cpp_windows_install.md](docs/llama_cpp_windows_install.md).
- The repo also includes a read-only doctor / explicit installer script: `tools/llama_cpp_windows_doctor.py`.

## Model Folder

Local GGUF models should live under a folder ComfyUI exposes as `LLM`, usually:

```text
ComfyUI/models/LLM/
|-- model.gguf
|-- mmproj-model.gguf
|-- vendor/
|   |-- another-model.gguf
|   `-- mmproj-another-model.gguf
```

- The node scans recursively.
- Files with `mmproj` in the name are treated as projectors, not model entries.
- When several projectors are in the same folder, the closest filename match is preferred.

## Luna-LLMPrompt

The local node runs GGUF models through `llama-cpp-python`.

### The node face

- The node shows only what you change for every prompt: the model, the preset, your own instructions
  (`custom_system_prompt`, replaces the preset when filled), your idea and the seed.

Below them:

- **Model card** - the model's quant, whether it has MTP (its own heads, or `MTP drafter` for a Gemma 4 with a
  matching drafter) and a vision projector, its size, and whether it
  is loaded (with the context size). The preset's family (Krea, Ideogram, MiniMax H3...) and a chip for every
  connected input. A red chip warns when a setting that is hidden on the node is fed by a wire.
- **Prompt quality** - four buttons. Each sets thinking, the thinking budget and MTP for you:

  | Level | Thinking | MTP | Time (Qwen3.6 27B Q4, Krea preset, RTX 4090) |
  | --- | --- | --- | --- |
  | Fast (default) | off | 3 | ~10 s |
  | Normal | up to 1024 tokens | 3 | ~25 s |
  | Quality | up to 2048 tokens | 3 | ~35 s (estimate) |
  | Ultra | unlimited | 3 | ~50 s |

  MTP does not change the text, only the speed; a model without MTP heads skips it, except Gemma 4, which uses
  its drafter (2 draft tokens) at a context of 16k or less - see `mtp_draft_tokens` below. With thinking on and
  `auto_settings` on, the model card's thinking-mode sampling is used (see Model-card sampling below).
- **Last run** - time, tokens, tokens per second, how long it thought, and a `view thinking` link.
- **✎ idea** - a large editor for your idea (Ctrl+Enter saves, Esc cancels).

- **⚙ Settings** (the gear in the title bar; in Nodes 2.0 on the face) opens a panel with every other setting:
  sampling, thinking, speed and memory, output, vision, debug.
- The panel is attached to the node's right edge: it pans, zooms and moves with the node, and stays open while you
  work on the canvas; the gear, ✕, `Done` or Esc close it.
- It shows what the run will really use.
- Changing thinking, the budget or MTP there switches the level to `custom` (your own values); `reset` goes back to
  the level.
- A setting fed by a wire is marked `set by a wire`.
- **ⓘ** explains the levels.

Hidden settings keep their input sockets for existing wires, but a new wire cannot be dropped on them; open
`Show all settings on the node` in the panel to wire one.

- Workflows saved with an older version of the node load with their values in the right settings, also when they were
  re-saved while the values were shifted (`web/llm_prompt_compat.js`); such a node runs as `custom`, exactly as it was
  saved.
- A node saved taller than its content (from the old layout) shrinks to fit on load.

All settings (the ones not on the face are in the ⚙ panel):

| Widget | Purpose |
| --- | --- |
| `model_name` | Local `.gguf` model from `models/LLM`. |
| `system_prompt` | Preset loaded from `prompts/*.md`. |
| `custom_system_prompt` | Overrides the selected preset when non-empty. |
| `user_prompt` | The idea, subject, or request to transform. It may point at pictures as `@image1`, `@image2`… (see [@ names](#-names)). |
| `output_format` | `text`, `json`, or `list`. |
| `split_output` | Splits model output into `positive` and `negative`. |
| `auto_settings` | Sends the model card's sampling for the mode that runs (Model-card sampling, below); the dimmed sliders show it. |
| `disable_thinking` | Disables/strips reasoning where supported. |
| `temperature`, `max_tokens`, `n_ctx`, `seed`, `keep_model_loaded` | Main generation/runtime controls. `n_ctx` defaults to 16384: a preset, images at `vision_mp` 2 and a 4096-token answer fit; 8192 is enough for a text run (Krea with thinking ~7k) and costs the Gemma drafter less VRAM; use 32k with several images or video. Defaults: `split_output` off, `keep_model_loaded` off, `max_tokens` 4096. |
| `load_mmproj` | Whether to pair the model with its vision projector. `auto` (default) loads it only when image/video/audio is connected, which frees ~0.6-1.1 GB of VRAM and the reserved image-token budget on text-only runs. `always` keeps it loaded so bypassing an image node does not change the load signature and force a full model reload. `never` is text-only regardless. VL models always keep their projector. |

Advanced widgets:

```text
top_p
top_k
min_p
repetition_penalty
presence_penalty
frequency_penalty
reasoning_budget
preserve_thinking
device
n_gpu_layers
mtp_draft_tokens
image_min_tokens
image_max_tokens
video_fps
verbose_logging
vision_mp
validate
```

- `vision_mp` downscales input images to at most that many megapixels before encoding (2.0 is the default and the most, 0
  means 2.0; about 2000 tokens
  per image on Qwen VL).
- `validate = h3` checks MiniMax H3 prompt format and reports on `log`.

- `mtp_draft_tokens` turns on MTP (multi-token prediction): the model's own MTP heads guess 2-3 tokens ahead and the
  model verifies them, so quality is unchanged and writing is about 2x faster (Qwen3.6 27B Q4_K_M on an RTX 4090: 21.5
  -> 42-45 tok/s). 0 = off, 2-3 recommended.
- It needs llama-cpp-python 0.3.48+, a GGUF that still carries its MTP heads (an `...-MTP-GGUF` build; most quants and
  fine-tunes strip them), and a text-only run - it is skipped while a vision projector is loaded.
- The console says when it is skipped and why.

- Gemma 4 has no MTP heads of its own; Google publishes separate drafters (`mtp-gemma-4-12b-it.gguf`,
  `mtp-gemma-4-26B-A4B-it.gguf`, `mtp-gemma-4-E4B-it.gguf`, architecture `gemma4-assistant`).
- Put them anywhere in your LLM folders (e.g. `LLM/_mtp_drafters/`): they are hidden from the model list and paired
  automatically with any Gemma 4 model of the same width, fine-tunes included.
- The drafter needs llama-cpp-python 0.4.x and a context of 16k or less (the default), because it turns on `swa_full`,
  whose VRAM grows with the context.
- Measured on Gemma4 26B-A4B Q4_K_P, RTX 4090: 157 -> 184 tok/s for +1.4 GB at 8k (+0.6 GB at 4k, +2.9 GB at 16k,
  where the node leaves it off).
- The model card shows `MTP drafter` when one is found.

- `reasoning_budget` caps the thinking when thinking is on, like LM Studio's budget: -1 = unlimited, 0 = no thinking,
  N = after N reasoning tokens the model is told to stop and writes the prompt.
- Qwen 3.5+ and Gemma 4 only.
- Measured with the Krea2 General preset (since removed) on Qwen3.6 27B + MTP 3: unlimited thinking ran ~4,500 tokens
  (56 s); 2048 gave a near-identical prompt in 32 s, 1024 a slightly shorter one in 21 s, 512 a complete but less
  detailed one in 15 s.

Optional inputs:

| Input | Purpose |
| --- | --- |
| `style` | Style text from another node. |
| `context` | Upstream analysis from another node, added as its own block ahead of the prompt. |
| `width` / `height` | Adds a canvas-format hint to the prompt context. |
| `image` | Vision input. |
| `reference_image` | Style/reference image input. |
| `video` | Frame batch input. |
| `audio` | Audio input for compatible Gemma-style models. |
| `frames` | The clip's real frame count, used by `validate = h3`. |
| `asset_brief` | The picture inventory from Luna-H3-AssetLoader or Luna-ImageLoader, sent as a `PICTURES` block. |
| `refs` | The bundle from Luna-ImageLoader, Luna-H3-AssetLoader or Luna-H3-RefsOut. Pictures go each at its own shape after the label `Image N (role, WxH)`; `vision_mp` is the only shrink. Each clip goes as 4 stills, first and last included, after `Video K, frame F of N (WxH)`. Its sounds (each clip's sound, the standalone sounds, the song, the vocal stem) go only where the model takes audio (Gemma 4 with its projector); a refs song that is the same audio as the wired `audio` is not sent twice. Where the model takes no sound, or a sound fails to encode, no refs sound is sent; the brief still names each one, so `@audioN` becomes its tag. Without a wired `asset_brief`, the brief inside `refs` becomes the `PICTURES` block. |
| `fps` | Optional socket, last: the frame rate of the `video` frames; unwired 24. |

Outputs:

| Output | Type |
| --- | --- |
| `positive` | `STRING` |
| `negative` | `STRING` |
| `log` | `STRING` - h3 validation report when `validate=h3`, and the model's reasoning when thinking is enabled. Empty otherwise. |

## Luna-LLMPromptAPI

The API node uses the same prompt library and splitter, but sends requests to cloud APIs, your
subscriptions, LM Studio or Strata.

### The node face

Like the local node, the API node shows a compact face; every other setting lives in the **⚙** panel.

- **Provider buttons** with a dot: green means ready (key found, LM Studio's server up, CLI found; for Strata,
  `strata.cmd` and at least one profile found).
- **Model card**: what the model can do (vision, video + audio, reasoning options); for LM Studio also the
  quant, size and whether it is loaded. **↻** asks the provider for its models — for Gemini it also re-checks every
  listed model (about 20 tiny calls, under $0.01) and hides retired ones. Nothing else asks a cloud provider for its
  models: see [When a provider is contacted](#when-a-provider-is-contacted).
- **Prompt quality**: `Fast`, `Normal`, `Quality`, `Ultra` are the thinking levels of the chosen model, lowest first. Each
  card shows what it sends; a dimmed card is the same as the one before it. A new node starts on the level the model's
  maker recommends. The line below says what is sent; hold the mouse on it for the rest. See
  [What each model gets](#what-each-model-gets).
- **⚙** shows the settings the chosen model has, and no others: every level, the cache, the answer length and the timeout.
  They start on the right value for that model and can be changed. The sampling sliders belong to local servers.
- **Save as default** (at the bottom of ⚙) saves the provider, the model and the settings as they are now:
  - A new node starts with what was saved last; with nothing saved, on Claude Opus through the Claude API. Your idea, the seed and the
    system prompt are not saved.
  - A model you pick by hand, on any node, brings the settings saved for it: thinking, sampling, cache, answer length, timeout, context
    and unload. Format, split, check, stop words and the picture and video settings stay as they are on the node.
  - Picking a model with nothing saved takes back what the last model's default brought. What you had set before returns.
  - A server address belongs to its provider: it comes and goes with the provider, not with the model.
  - Workflows, copies and imported prompts open as they were saved.
  - **forget** deletes what was saved for the chosen model. **✓ default** means that new nodes start exactly like this one.
  - The file is `ComfyUI/user/default/luna_llm_api_defaults.json`. It holds no keys.
- **Last run**: time, tokens, how much came from the maker's cache, the model that actually answered, and **view thinking**
  when the provider returns its reasoning.
- **✎ idea** opens a large editor; **ⓘ** shows a short help.

Workflows saved before 28 December 2026 keep the level they were set to. `Fast`, the old default, becomes the recommended
level: slower and better.

### What each model gets

Every value starts where one table ([`writer_rules.py`](../writer_rules.py)) puts it, read from the makers' own pages on 28 and
29 December 2026. The face, the settings panel, the console and the request use the same answer.

| Provider · model | Thinking levels | Recommended |
| --- | --- | --- |
| Claude API · Opus 5.6, Sonnet 5.6 | low, medium, high, extra high, max | medium |
| Claude API · Haiku 5.5 | also off | medium |
| Claude API · Fable 5.2 | low, medium, high, extra high, max | high |
| Claude Max · the same four | low, medium, high, extra high, max | the same |
| OpenAI · gpt-6.3-astra, 6.2-sol, 6.1-terra | low, medium, high, extra high | medium |
| OpenAI · gpt-6-luna | also off | medium |
| Codex · gpt-6.3-astra, 6.2-sol, 6.1-terra | low, medium, high, extra high, max, ultra | medium |
| Codex · gpt-6-luna | low, medium, high, extra high, max | medium |
| Gemini, Vertex · Neon, Hydrogen | low, medium, high, extra high | medium (Google: high) |
| Gemini, Vertex · Helium | also minimal | medium (Google: high) |
| Gemini, Vertex · Carbon | low, medium, high | medium |
| Gemini, Vertex · 3.5 Flash-Lite | minimal, low, medium, high | medium (Google: minimal) |
| Antigravity · Neon | low, medium, high, extra high | medium (its app: high) |
| Antigravity · Helium | low, medium, high, extra high | medium |
| Antigravity · Carbon, Hydrogen | low, medium, high | medium |
| Antigravity · Claude Opus 5.5, Sonnet 5.5 | low, medium, high, max | medium |
| Antigravity · gpt-6.2-sol | low, medium, high, extra high, max | medium |
| Antigravity · gpt-6-luna | also off | medium |
| Grok, SuperGrok · 4.7 | low, medium, high, extra high | low (xAI: high) |
| Grok · 4.3 | off, low, medium | off (xAI: low) |
| Strata · Glimmer | low, medium, high, extra high | the profile's own |
| Strata · Qwen4 | off, low, high, extra high | the profile's own |
| LM Studio | the model's own | off, because of the 8k context |

- **The lists** hold the newest model of each kind, and an older one only when it is cheaper (Grok 4.3). A model whose end is
  announced is left out. **↻** follows the same rule: a new version takes the old one's place. A workflow saved with an older
  model keeps it and runs on it, with that model's own settings.
- A level the model does not have becomes the nearest one, and the node says so. Gemma, Claude Haiku 4.5, Grok 4.20 and
  Custom servers have no control.
- **Grok** cannot stop thinking, except 4.3. The node sends the lowest level and tells it to write at once. Measured on
  grok-4.7 with a long preset, average of 3 (2 December 2026): API low 13 s, medium 30 s; SuperGrok low 35 s, medium
  64 s; high 1 to 4 minutes.
- **Sampling.** Models on an API or a subscription get no temperature or top_p: Google ignores them, OpenAI and Claude refuse
  them while the model thinks, and the maker's own values apply. Local models get their model card's values
  ([below](#model-card-sampling-auto_settings)) or, with `auto_settings` off, your sliders.
- **Pictures** go out with at most 2 megapixels on every route. Claude refuses a picture above 10 MB.
- **Cache.** OpenAI keeps the preset for 30 minutes, Claude's API for 5; ⚙ can switch it off. A preset that is written again
  within that time costs 5 to 10 % of its price. Google, xAI and the subscriptions do it by themselves. The last-run line says
  how much came from the cache.
- **Answer length.** 16,384 tokens on every API, 4,096 on a local server. The thinking gets its own room on top: 28,000 tokens,
  from high on 60,000 (Google counts both together and stops at 65,536). Only what is written is billed. The subscriptions'
  programs have limits of their own.
- **Waiting.** The timeout, 120 seconds, counts the time in which nothing arrives. A model that thinks or writes is never cut
  off, however long it takes. OpenAI, Codex and Antigravity send nothing while they think (measured 29 December 2026), so from
  high up the node waits at least 10 minutes for them. A request that ran out of time is never sent again, because both would
  be billed.
- A call that fails leaves one line with the maker's reason in ComfyUI's console.

### Providers

| Provider | Endpoint behavior | Auth |
| --- | --- | --- |
| `Gemini` | Native Gemini REST through `google-genai`. Default provider. | `GEMINI_API_KEY`, `GOOGLE_API_KEY`, or `GOOGLE_GEMINI_API_KEY`. |
| `Grok (xAI)` | xAI OpenAI-compatible chat endpoint. | `XAI_API_KEY` or `GROK_API_KEY`. |
| `OpenAI` | OpenAI Chat Completions. | `OPENAI_API_KEY`. |
| `Anthropic` | The Anthropic Messages API (Claude Opus, Sonnet, Haiku, Fable) through the official `anthropic` SDK, on your **API credit** (not the Max subscription). | `ANTHROPIC_API_KEY`. |
| `LM Studio` | Local models through LM Studio's own REST API (`http://127.0.0.1:1234`). | None (or `LM_API_TOKEN` if the server requires one). |
| `Strata` | Local Qwen4 and Glimmer through [Strata](https://github.com/Niko1221/Strata): the node starts the chosen profile on the run (`strata serve`, OpenAI-compatible at `http://127.0.0.1:8093/v1`) and stops it after. | None. Needs `STRATA_CMD` and `STRATA_HOME` (below). |
| `Claude (Max)` | Your Claude Max **subscription** through the Claude Code CLI (`claude -p`) — no API key. If ComfyUI's environment holds `ANTHROPIC_API_KEY`, this route starts without it, so the key is never billed here. | The CLI's own login. |
| `Codex (ChatGPT)` | Your ChatGPT **subscription** through the Codex CLI (`codex exec`), read-only sandbox, as a bare writer: the preset replaces Codex's own instructions, and your Codex config, skills, memories and web search stay out; the OpenAI API key is hidden from it. | The CLI's own login. |
| `Grok (SuperGrok)` | Your SuperGrok **subscription** through the Grok CLI, as a bare writer: the preset is its whole instructions, no tools, no skills, no CLAUDE.md; the API key is hidden from it so it bills the grok.com login. | The CLI's own login. |
| `Gemini (Antigravity)` | Your Gemini **subscription** through the Antigravity CLI (`agy`), as a bare writer with no tools (only `view_file` for images and audio); the Gemini API key is hidden from it. | The CLI's own login. |
| `Custom` | User-supplied OpenAI-compatible `server_url`. Use this for OpenRouter, llama.cpp server, vLLM, Ollama-compatible gateways, etc. | Optional, depending on server. |

- The subscription providers run the vendor's own CLI headless (the CLI must be installed and logged in).
- They use that subscription's quota and take a few seconds of CLI start-up per call. The quality cards work on all of
  them, and so do images.
- Each runs as a bare writer in a throwaway folder outside every git repo, without your skills, plugins and rules. Measured
  with the Krea 2 preset: Antigravity 5,700 input tokens in place of 22,900, Codex 9,500 in place of 31,700.

**Using a subscription (Claude Max, ChatGPT, SuperGrok, Gemini).** Nothing goes into the node: no key, no login field.
The node runs the vendor's CLI, and the CLI uses the account you signed in with. Once per computer:

| Provider | 1. Install the CLI (PowerShell) | 2. Sign in once (in a terminal) |
| --- | --- | --- |
| `Grok (SuperGrok)` | `irm https://x.ai/cli/install.ps1 \| iex` | `grok login`: a browser opens, sign in with the account that has SuperGrok (`grok login --device-auth` on a computer without a browser) |
| `Gemini (Antigravity)` | `irm https://antigravity.google/cli/install.ps1 \| iex` | `agy`, choose Google sign-in, then `/exit` |
| `Codex (ChatGPT)` | `npm install -g @openai/codex` (needs Node.js) | `codex login`, sign in with ChatGPT |
| `Claude (Max)` | `irm https://claude.ai/install.ps1 \| iex` | `claude`, sign in with your Claude account, then `/exit` |

3. Restart ComfyUI, so it sees the new CLI.
4. In the node, choose the provider and a model. The dot beside the provider says `grok CLI found` (or `codex`,
   `agy`, `claude`); `not found` means ComfyUI cannot see the CLI: check that the command runs in a new terminal, then
   restart ComfyUI.

- Do not set the provider's API key for this: the node hides `XAI_API_KEY`, `OPENAI_API_KEY` and the Gemini keys from the
  CLI, so the call always goes to the subscription, never to API credit.
- **Codex and your global `AGENTS.md` (optional, `CODEX_WRITER_HOME`).** Codex puts the `AGENTS.md` in its home folder
  (`~/.codex`, or `CODEX_HOME`) into every run, and no option turns that off, so whatever you keep there reaches the
  prompt writer too. To keep it out, give the node a Codex home of its own that holds only a login:
  1. Create a folder, for example `D:\codex-writer`.
  2. In a terminal: `$env:CODEX_HOME = "D:\codex-writer"; codex login` (a separate sign-in, so your normal Codex login
     is never touched).
  3. Add `CODEX_WRITER_HOME=D:\codex-writer` to the `.env` at the ComfyUI root (or set it in the environment).
  Without the setting nothing changes: the node uses Codex's own home, as before.
- Which plans the vendor lets use its CLI is the vendor's call (xAI lists SuperGrok and X Premium+ for the Grok CLI).

**LM Studio.**
- The model list, vision and reasoning options and load state come from LM Studio.
- When LM Studio is the chosen provider and its server on this computer is stopped, the node starts it with LM Studio's
  own CLI (`lms server start`, about 5 s), at most once a minute. A server on another computer is never started.
- A model this node loads is unloaded after the run (`unload_after_run`, on by default); a model you or another app
  (e.g. Luna Bridge) already loaded is used as it is and stays loaded.
- `context_length` (default 8k) applies only when this node loads the model — LM Studio would otherwise load a second
  copy.
- `min_p` and `repeat_penalty` are sent only to LM Studio and Strata.

### Model-card sampling (`auto_settings`)
With `auto_settings` on, both writers send each local model's own model-card values (Hugging Face, read 2026-12-12 and
2026-12-28)
for the mode that runs: thinking on or off as the request actually sends it, with or without pictures. A fine-tune's
own card wins for every value it states; the rest comes from its base model's card. MTP and the Gemma 4 drafter do not
change these values. The dimmed sliders in ⚙ show the values the chosen level sends.

| Family (models on this PC) | Thinking on | Thinking off |
|---|---|---|
| Qwen4-35B-A3B (Unsloth, ISTA) | 1.0 / 0.95 / 20 / 0 / presence 0 / rep 1.0 | 0.7 / 0.80 / 20 / 0 / presence 1.5 / rep 1.0 |
| Qwen4 Unbound v1.3 (nokeepai) | 0.7 / 0.95 / 20 / 0 / presence 0 / rep 1.0 | 0.7 / 0.95 / 20 / 0 / presence 1.5 / rep 1.0 |
| Qwen3.6-35B-A3B (HauhauCS, llmfan46) | 1.0 / 0.95 / 20 / 0 / presence 1.5 / rep 1.0 | 0.7 / 0.80 / 20 / 0 / presence 1.5 / rep 1.0 |
| Qwen3.5-9B (HauhauCS) | 1.0 / 0.95 / 20 / 0 / presence 1.5 / rep 1.0 | 0.7 / 0.80 / 20 / 0 / presence 1.5 / rep 1.0 |
| Qwen3.6-27B, Qwen3.8-27B (llmfan46, SuperQwen) | 1.0 / 0.95 / 20 / 0 / presence 0 / rep 1.0 | 0.7 / 0.80 / 20 / 0 / presence 1.5 / rep 1.0 |
| Qwen3-VL-8B-Instruct (no thinking) | with pictures: 0.7 / 0.80 / 20 / 0 / presence 1.5 / rep 1.0 | text only: 1.0 / 1.0 / 40 / 0 / presence 2.0 / rep 1.0 |
| Gemma 4 (Google, HauhauCS, llmfan46, Goetia, SuperGemma) | 1.0 / 0.95 / 64 / 0 / 0 / 1.0 | same |
| Orion 26B-A4B v1.1 (TheDrummer: "low temp like 0.9") | 0.9 / 0.95 / 64 / 0 / 0 / 1.0 | same |
| Melody1437 26B-A4B v2.0 (ReadyArt) | 0.8 / 0.95 / 64 / min_p 0.03 / 0 / 1.0 | same |
| Muse Glimmer 1.5 30B (Meta, Unsloth) | 1.0 / 0.95 / 64 / 0 / 0 / 1.0 | it always thinks |

Values: temperature / top_p / top_k / min_p / presence / repetition. Notes:
- Unbound's card gives temperature ranges (0.6-0.8 at low, 0.6-1.0 at high) and uses 0.7 in every example; 0.7 is sent.
- HauhauCS's Qwen3.5-9B card quotes temperature 0.6 for thinking "from the official Qwen authors"; the current
  Qwen3.5-9B card says 1.0 with presence 1.5, which is sent.
- LM Studio applies `presence_penalty` on its native chat API although its docs do not list it (TESTED 2026-12-12); the
  node sends it. Leaving it out runs at 0.
- A family not in the table: Luna-LLMPrompt uses its sliders, Luna-LLMPromptAPI sends nothing and the server's own values
  apply.

**Strata.**
- Set two values in the environment, or in the `.env` at the ComfyUI root, then restart ComfyUI:
  - `STRATA_CMD`: the path to Strata's `strata.cmd` (in its `app\control\bin` folder);
  - `STRATA_HOME`: the folder with Strata's saved run configs. Without it, Strata's default `~\.strata` is used.
  - `STRATA_INSTALL_DIR` and `STRATA_COMPONENTS_DIR` are passed on to Strata when set.
- **The model list** is Strata's run configs, `STRATA_HOME\strata-<model>.json`. Make one with `strata launch` (for
  example `--save-preset`) outside ComfyUI.
- **Load and unload.** On the run, the node starts the chosen profile with `strata serve --profile <run config> --port
  <port> --offline` and waits until it answers.
  - With `unload_after_run` on (the default) it stops the Strata server it started after the run, so the card is free
    for the next node.
  - Off keeps it loaded for the next shots. The last run with it on stops it.
  - Choosing another profile stops the first.
  - If ComfyUI closes or crashes, Strata ends with it.
  - A Strata server you started yourself is used as it is and never stopped, when it serves the chosen model.
- **It never downloads.**
  - A run config that names a model file that is not on this computer is refused before Strata starts.
  - If Strata prints that it is downloading or fetching anything, the node stops it at once and says so.
  - Prepare the model outside ComfyUI with `strata launch`.

- **Sampling and thinking.**
  - For a family in the table above Strata gets every value, `min_p 0` and repetition `1.0` included, so its own
    defaults never apply.
  - Qwen4 has a thinking budget of 2,048 / 4,096 / 8,192 tokens at low / high / extra high, added to `max_tokens`, because
    Strata counts the thinking in it. Glimmer has no budget and gets 28,000 tokens on top.
- **Pictures** need a run config with a `vision` section, which names Strata's picture reader and the model's
  `mmproj` file.

**Audio input.**
- Connect a ComfyUI **AUDIO** output to the `audio` socket (up to 15 minutes).
- It works with `Gemini` and `Gemini (Antigravity)`; Grok, OpenAI, Codex, Claude and LM Studio reject audio (tested
  2026-10-12), so the node stops with a plain message on those.

**Gemini model check.**
- Google keeps listing retired models.
- The node probes each listed Gemini model once a week (new ones at once) with a tiny call, and hides models that no
  longer answer or are answered by a newer model (on 2026-10-12: the three `gemini-2.5` models, `gemini-3.7-flash` →
  3.8, `gemini-3.5-flash` → 3.6).
- A run that is answered by another model marks it the same way.
- Results live in `.api_models_check.json`.
- Google's announced retirement dates are in the node (read 2026-12-04): on the Gemini API `gemini-4-argon` →
  `gemini-4-carbon` from 2026-12-15 and `gemini-3.1-flash-lite` → `gemini-3.5-flash-lite` from 2027-05-07; on Vertex
  `gemini-3.7-flash` and `gemini-3.6-flash` → `gemini-4-hydrogen` from 2027-01-28. From that day the model leaves the
  list, and a saved workflow that still names it runs on the replacement. The Vertex key cannot list models, so its
  list is fixed: Gemini 4 Neon, Hydrogen, Carbon and Argon, and Gemini 3.8 down to 3.1 Flash-Lite.

- The node intentionally has no `api_key` widget.
- Keys are read from process environment variables or `.env` files so workflow JSON does not leak credentials.

Preferred `.env` location:

```text
ComfyUI/.env
```

Fallback `.env` location:

```text
ComfyUI/custom_nodes/Luna-LLM-Tools/.env
```

#### When a provider is contacted

- A cloud provider is contacted when you run the node, press **↻**, or turn on `refresh_models` on `Luna-GeminiImage`.
  Starting ComfyUI and opening a workflow contact nobody. LM Studio and other servers on this computer are asked as needed.
- A fetched list is remembered in `.api_models_check.json` in the node folder. Until the first **↻** the built-in names show.
- A saved workflow keeps its model, also one that is in no list.
- `LUNA_MODEL_LISTS=auto`, in the environment or in `ComfyUI/.env`, asks every provider you have a key for at each start,
  and the chosen one whenever a workflow opens. This was the behaviour before.

API-specific controls (in ⚙, shown per provider) include:

`server_url` shows only for LM Studio, Strata and Custom. Cloud providers (Gemini, Vertex, Grok, OpenAI, Anthropic) always use their own address, so your key goes only there.

| Setting | Shown for |
| --- | --- |
| `thinking` | every model with levels |
| `cache` | Claude API, OpenAI (elsewhere a line says who does it) |
| `max_tokens` | every API, LM Studio, Strata, Custom |
| `stop_sequences` | Gemini, Vertex, Claude API, Strata, Custom |
| `auto_settings` and the sampling sliders | LM Studio, Strata, Custom |
| `gemini_video_fps` | Gemini |
| `context_length`, `unload_after_run`, `server_url` | the local routes that use them |
| format, split, check, picture size, video, the list filter, `timeout_seconds` | everybody |

- Optional inputs: `style`, `context`, `width` / `height`, `image`, `video`, `audio`, `frames`, `asset_brief`, `refs`
  (same meaning as on the local node).
- Every provider gets the `refs` labels: next to each picture where it takes text and pictures in turn, as an
  attach-order list on Codex, and in the file names on Antigravity. The clip stills go on every provider; the refs sounds only
  to the Gemini models on Gemini, Gemini (Vertex) and Gemini (Antigravity). Every
  provider gets their names, so `@audioN` becomes its tag with any writer.

- `quality`, `reasoning_effort`, `gemini_thinking_level`, `gemini_thinking_budget`, `enable_caching` and `disable_thinking` stay
  in saved workflows, so that no value moves, and are no longer read. `thinking` and `cache` replaced the first five.
- An answer length of 4,096 in a workflow saved before 29 December 2026 was the old default and becomes the node's own value.

## Luna-GeminiImage

- One node for every Google Gemini image model, calling Google directly with the same `GEMINI_API_KEY` the
  `Luna-LLMPromptAPI` node uses — no ComfyUI credits, no proxy, and the key is never stored in the workflow.
- The `prompt` input is a plain string, so the text output of `Luna-LLMPromptAPI` wires straight into it: write the
  prompt with Gemini, render it with Gemini.

**Model list.**
- `refresh_models` asks Google for the image models your key can see and keeps them in `.gemini_models.json`. Until then the
  built-in names show. With `LUNA_MODEL_LISTS=auto` the list is fetched anew once a day.
- After a refresh, reload the browser page to see new names, and `model: auto` picks the best one your key can see.

Google's current image models (image-generation, pricing and deprecations pages, read 2026-12-04):

| Model | Sizes | Reference images | Thinking | Price per image |
| --- | --- | --- | --- | --- |
| `gemini-3-pro-image` (Nano Banana Pro) | 1K / 2K / 4K | 14 | always on | 1K/2K $0.134, 4K $0.24 |
| `gemini-nano-banana-2.1` (Nano Banana 2.1, current) | 1K / 2K / 4K | 14 | `minimal` / `medium` / `high` | 1K $0.034, 2K $0.050, 4K $0.113 |
| `gemini-3.1-flash-image` (Nano Banana 2, previous generation) | 0.5K / 1K / 2K / 4K | 14 | `minimal` / `high` | 0.5K $0.045 … 4K $0.151 |
| `gemini-3.1-flash-lite-image` (Nano Banana 2 Lite) | 1K | 14 | `minimal` / `high` | 1K $0.034 |
| `gemini-2.5-flash-image` (Nano Banana, legacy; shuts down 2027-03-15 → Flash Lite) | 1K | 3 | none | $0.039 |

- The `-preview` ids (`gemini-3-pro-image-preview`, `nano-banana-pro-preview`, `gemini-3.1-flash-image-preview`) were
  shut down 2026-06-25. If your key still lists one, it sits last in the dropdown and runs on its replacement, with a
  note in `info`.
- Aspect ratios: `1:1 2:3 3:2 3:4 4:3 4:5 5:4 9:16 16:9 21:9`, plus `1:4 4:1 1:8 8:1` on Nano Banana 2.1 and 3.1 Flash
  Image (another model gets the nearest ratio, with a note), or `auto` to let the model decide (which also lets an
  edit inherit the aspect of its reference image).
- Asking a model for a size it does not support is clamped down with a console note instead of failing the run.

**Safety.**
- `safety` defaults to `block_none`, sending `BLOCK_NONE` on all four configurable categories — the same setting the
  `Luna-LLMPromptAPI` node uses for Gemini.
- Google's hard server-side filter still applies and cannot be changed from here; when it fires, the error carries
  `block_reason` (the prompt was rejected) and/or `finish_reason` (the image was).

**Editing and reference images.**
- `reference_images` is a growing list of sockets: connect one and the next appears, up to 14 — the documented
  per-request ceiling.
- Each slot also accepts a batch, so a Batch Images node still works and its frames are expanded in place.
- References are sent before the instruction, which is the order Google's own editing examples use.

- The 14 above is the *total*; Google publishes tighter budgets per reference kind, inside that total.
- Exceeding one of these does not error — the result just degrades:

| Model | Objects (high-fidelity) | Character consistency | Style references |
| --- | --- | --- | --- |
| `gemini-3-pro-image` | 6 | 5 | 3 |
| `gemini-nano-banana-2.1` | 10 | 4 | not listed |
| `gemini-3.1-flash-image` | 10 | 4 | 3 |
| `gemini-3.1-flash-lite-image` | not tuned for several references | | |

**Multimodal outputs.**
- A Gemini image response is a stream of parts, not an image: one call can return interleaved text and several images,
  and on the thinking models some of those images are interim drafts the model made while composing.
- They come out separately:

| Output | Contents |
| --- | --- |
| `image` | The final render(s). |
| `thought_images` | The interim composition drafts. Requires `include_thought_images` — without it the API sends none at all. Black 64×64 placeholder when empty. |
| `text` | Anything the model said alongside the image. |
| `info` | Model, settings actually sent, sizes, timings, and every clamp/ignore note. |

`batch_count` is N sequential calls with the seed stepped by one, because Gemini returns one
image per call — so N images cost N times as much.

## Luna-GPTImage

- OpenAI's Images API called directly with `OPENAI_API_KEY` — no Codex CLI, no ComfyUI credits.
- With no reference image it generates; connect any image to `reference_images` and it edits.
- The inputs follow `Luna-GeminiImage`: `prompt`, `model`, `aspect_ratio`, `resolution`, `batch_count`, `seed`,
  growing `reference_images`, plus optional `width` / `height` from a size node (the output is then resized to exactly
  that size).

| Model | Sizes | Quality | Transparent |
| --- | --- | --- | --- |
| `gpt-image-2.6-flare` (fast default, 2026-11) | any WxH, /16, up to 3840 | low … high, `xhigh`, `max` | yes |
| `gpt-image-2.6-sunburst` (detailed work) | any WxH, /16, up to 3840 | low … high, `xhigh`, `max` | yes |
| `gpt-image-2.5-flare` / `-sunburst` | any WxH, /16, up to 3840 | low … high, `xhigh`, `max` | yes |
| `gpt-image-2` (shuts down 2027-02-10 → 2.6) | any WxH, /16, up to 3840 | low … high | **no** |

- OpenAI shut down `gpt-image-1` (2026-10-23), `gpt-image-1.5`, `gpt-image-1-mini` and `chatgpt-image-latest`
  (2026-12-01). They stay in the dropdown so saved workflows load, and run on `gpt-image-2.6-flare` (`gpt-image-1` on
  `gpt-image-2.5-flare`), with a note in `info`. `input_fidelity` was theirs, so it is no longer sent.
- `resolution` is a pixel budget (1K ≈ 1 MP, 2K ≈ 4 MP, 4K = 3840x2160); sizes are snapped to the API's rules.
- `batch_count` goes up to 10 (the API's `n`).
- Settings a model cannot take are lowered or dropped with a note in `info`, not failed.

**Editing.**
- Every connected image goes to `/v1/images/edits` (live: 101 images accepted on the 2.x models).
- The first image is the one being edited; the rest are references.
- Connect a ComfyUI `MASK` — from the mask editor, SAM or any segmentation node — to repaint only the white area of
  the first image (`invert_mask` flips it). That area plus a margin is sent and blended back; the rest of the picture
  stays exactly as it was, at its own size, so `aspect_ratio` and `resolution` are not used. An empty mask edits the
  whole picture.
- The `alpha` output carries the transparency when `background` is `transparent`.
- There is no seed in the API; `seed` only re-runs the node.

**Billing is by tokens, not per image.**
- `info` prints the cost computed from the response's `usage` (text in $5, image in $8, image out $30 per 1M on 2.6,
  2.5 and gpt-image-2).
- Output tokens are fixed per size and quality. At 1024x1024:

| Quality | 2.6 | 2.5 |
| --- | --- | --- |
| low | 824 (~$0.025) | 196 (~$0.006) |
| medium | 1449 (~$0.043) | 439 (~$0.013) |
| high | 1756 (~$0.053) | 1756 (~$0.053) |
| xhigh | 3122 (~$0.094) | 3122 (~$0.094) |
| max | 7024 (~$0.21) | 7024 (~$0.21) |

- Reference images bill as image input tokens.
- `xhigh` / `max` (2.5 and 2.6) are just more tokens and time, not a reasoning mode: the Images API rejects every
  reasoning/thinking parameter.

- **`prompt_rewriter` (opt-in, off by default)** sends the job through the Responses API: a mainline model
  (`gpt-6.3-astra`, `gpt-6.2-sol`, `gpt-6.1-sol`, `gpt-6-sol`, …) reasons at `rewriter_effort` (up to `max` on Sol
  and Astra), rewrites the prompt and calls the image model as a tool; the rewrite is shown in `info`.
- In a side-by-side on a text-heavy infographic it gave no measurable gain in text accuracy over a direct call and
  sometimes added unrequested detail, for extra mainline tokens and ~10 s — so it is a prompt expander, not a quality
  switch.
- Mask edits and the 2.6 models always go direct: OpenAI's image tool does not take 2.6.

## Luna-GeminiOmniVideo

- Google's Omni video model (`gemini-omni-1.2-flash`, 2026-11) through the Interactions API (Omni rejects
  `generateContent`). `gemini-omni-1.1-flash` was shut down 2026-12-03; a saved workflow that names it runs on 1.2.
- Omni outputs **video only** — 24 fps, with audio; there is no image output.
- `duration`: 3–15 s on generate (Google's default 10); on extend it is the seconds added, 3–10. A wired `seconds`
  wins over it. It is not sent on edit.
- Aspect `16:9` / `9:16`; resolution `360p` / `720p` / `1080p` / `4k` (1080p and 4k are upscaled). On 1.2 a 10 s clip
  costs about $0.23 at 360p, $0.70 at 720p, $1.04 at 1080p, $2.09 at 4k.

- `generate` — text, or up to 6 `reference_images`: one image = image-to-video, two with a prompt that describes the
  move = first and last frame (3–10 s), more = references (up to 3 per character, 2 characters).
- `edit video` — wire an earlier Omni node's `interaction_id` into `previous_interaction_id` to
  edit that clip server-side. Editing an *uploaded* clip is not offered in the EEA, Switzerland
  or the UK and comes back as `content_blocked` there.
- `extend video` — needs the uploaded clip (Google rejects `previous_interaction_id` for
  extend), so the same regional limit applies. The whole clip is capped at 30 s; edit takes clips up to 15 s.

## Grok Imagine API Key Nodes

These nodes call xAI directly with your own key:

```text
XAI_API_KEY=xai-...
```

or:

```text
GROK_API_KEY=xai-...
```

They do not use ComfyUI credits or a proxy.

Available Grok media nodes:

- `Luna-GrokImage`
- `Luna-GrokImageEdit`
- `Luna-GrokVideo`
- `Luna-GrokVideoReference`
- `Luna-GrokVideoFrames`
- `Luna-GrokVideoEdit`
- `Luna-GrokVideoExtend`

Per-model limits (checked against the live API 2026-10-04; model list, voices and docs rechecked 2026-12-04):

| Model | Notes |
| --- | --- |
| `grok-imagine-image` | $0.02. Edit takes up to 5 input images. |
| `grok-imagine-image-2.0` | Resolution 1K / 1.5K / 2K, `quality` low / medium / auto; $0.04–0.08 by quality × resolution. Edit up to 5 images. |
| `grok-imagine-image-quality` (alias `-pro`) | Retired by xAI. Kept for saved workflows; sent as 2.0 at quality low. |
| `grok-imagine-video-1.5` | Text/image-to-video up to 1080p ($0.08/s at 480p). Reference-to-video with up to **14** images and up to 3 voices, first/last frame and keyframes — all capped at 720p. |
| `grok-imagine-video-1.5-lite` | Cheaper 1.5 tier (measured $0.02/s 480p, $0.03/s 720p, $0.14/s 1080p, upscaled from 720p): text/image-to-video only. |
| `grok-imagine-video` | $0.05/s, 480p / 720p. The only model xAI accepts for video edit (output ≤ 8.7 s, ≤ 720p) and extend (adds 2–10 s). |

- Video aspect ratios: `16:9 4:3 3:2 1:1 2:3 3:4 9:16 21:9 5:2` or `auto` (an image-to-video clip follows its image).

- `Luna-GrokVideoFrames` (1.5): pin a `first_frame`, a `last_frame` (interpolates between
  the two) and up to 4 keyframes at given times (strictly inside the clip, 1/3 s grid).
- `Grok Reference-to-Video`: `voice_1..3` pick from xAI's 28 preset voices (or
  `custom_voice_ids`), referenced in the prompt as `<AUDIO_0>`…; images are `<IMAGE_0>`…; an
  optional `first_frame` is pinned as `<IMAGE_0>`.
- Every Grok node turns `@image1`, `@image2`… in its prompt into `<IMAGE_0>`, `<IMAGE_1>`… in the order it sends
  the images (each node's `prompt` tooltip states it); see [@ names](#-names).
- Video nodes have `generate_audio` (off strips the audio track). The console prints each job's
  cost from xAI's `cost_in_usd_ticks`. `seed` is not an xAI field; it only re-runs the node.

## Prompt Presets

Preset files live in:

```text
prompts/*.md
```

Current library size: 25 Markdown presets.

Each file can include YAML frontmatter:

```markdown
---
title: My Preset Name
labels: minimax
---

System prompt text...
```

If no title is provided, the filename is converted into a display label. When renaming a preset, set `previous_title:` to the old title so saved workflows still select it.

`labels:` is optional: the tags the preset writes for pictures, clips and sounds — `minimax` (`<Picture N>`,
`<Video N>`, `<Audio N>`), `qwen` (`<imageN>`), `cloud` (`Image N`) or `grok` (`<IMAGE_n>`). Four `MinimaxH3_*`
presets (I2V, Image Edit, Ref2VA, Ref2VA Song) carry `minimax` and `Qwen_Image_2.1_Edit.md` carries `qwen`; see [@ names](#-names).

Current preset files:

```text
Backgrounds.md
Ideogram4 Architect v4.md
Ideogram_Prompt.md
illustrious.md
image_caption.md
image_edit.md
Krea2_Architect.md
Krea2_Character_Sheet.md
Krea2_Location_Plate.md
Krea2_Prop_Sheet.md
MinimaxH3_I2V_Architect.md
MinimaxH3_Image_Edit.md
MinimaxH3_Image_T2I.md
MinimaxH3_Ref2VA_Architect.md
MinimaxH3_Ref2VA_Song_Architect.md
MinimaxH3_T2V_Architect.md
MOSS_Image_Architect.md
multi_image_compose.md
pony.md
prompt Architect.md
prompt_architect_negative.md
Qwen_Image_2.1_Edit.md
reverse_engineered_prompt.md
sdxl.md
style_transfer_prompt.md
tags.md
```

## Dataset Captioning

- `Luna-LoadImageForCaption` reads a folder (`directory`, `extensions`, `sort`) and outputs the next image with its
  `filename`, `directory` and the `remaining` count; `skip_existing` skips images that already have a caption file.
- Wire the image into `Luna-LLMPrompt` or `Luna-LLMPromptAPI` with a caption preset, then into `Luna-SaveCaption` with
  the same `filename` and `directory`.
- Each run captions one image; queue it as many times as `remaining` shows.

## Writer requests

Both writers use the selected preset and the supplied brief. They do not classify ages or screen the request and reply with a local keyword list. External services apply their own policies.

## @ names

- Point at a picture, clip or sound in a prompt with `@image1`, `@video1`, `@audio1`. With Luna-H3-AssetLoader or
  Luna-ImageLoader wired in, the number is the card number shown on the loader; anywhere else it is the item's place
  among what the node sends. Nothing happens to a prompt without them.
- No @ name reaches a model: each one becomes the tag of the model the prompt goes to — `<Picture N>` / `<Video N>` /
  `<Audio N>` (MiniMax), `<imageN>` (Qwen-Image 2.1), `Image N` (GPT Image, Gemini), `<IMAGE_n>` from 0 (Grok).
- An @ name with no such item (or an item that is not sent, or a kind the model takes no tag for) is written as
  words ("the picture", "the clip", "the sound") and warns.
- **The writers** (`Luna-LLMPrompt`, `Luna-LLMPromptAPI`): the `PICTURES` block carries an `@ names:` line
  (`@image1 = <Picture 2>; …`) in the chosen preset's tags. The line comes from the brief (Luna-H3-RefsOut's brief
  carries it after its switches), else from `refs`, else, when `user_prompt` holds an @ name, from the pictures the
  writer sends: `image` frames, `reference_image` (local node), then the `refs` pictures. Your `user_prompt` is sent as
  typed. Every @ name left in `positive` or `negative` is replaced with that tag. `log` lists each warning once, and a
  line when the preset's tags differ from the loader's ⚙ Target.
- **The image and video nodes** (`Luna-GPTImage`, `Luna-GeminiImage`, `Luna-GeminiOmniVideo`, the seven Grok nodes)
  replace the @ names in their own `prompt` before sending it, counting the images they really send (Omni: after its
  cut to 3). The warnings go to the console with the node id.

## Positive / Negative Split

When `split_output` is enabled, the node appends an output contract asking the model to use:

```text
[POSITIVE]
...
[NEGATIVE]
...
```

The parser accepts:

- `[POSITIVE]` / `[NEGATIVE]` markers
- `Positive prompt:` / `Negative prompt:` labels
- JSON objects with `positive` and `negative` fields
- legacy pipe-separated `positive|negative`

- All markers and labels are stripped from the final outputs.
- If no split is found, the whole response goes to `positive` and `negative` is empty.

## Advanced UI

- Both prompt nodes have their own face and ⚙ panel (see Luna-LLMPrompt and Luna-LLMPrompt API above), in the classic
  canvas and in Nodes 2.0.
- The old `Advanced` fold is retired.
- The face is the last widget and is never saved, so saved widget positions stay intact.

## Frontend Helpers

| File | Purpose |
| --- | --- |
| `web/llm_prompt_face.js` | GGUF node face: model card, quality buttons, last run, ⓘ / ⚙, idea editor. |
| `web/llm_prompt_api_legacy.mjs` | The thinking level a workflow saved before 28 December 2026 meant. |
| `writer_rules.py` | What each model gets: thinking levels, sampling, cache, reply room, waiting time, picture size. |
| `web/llm_prompt_api_face.js` | API node face: provider buttons, model card, quality cards, last run, ⓘ / ⚙, idea editor; loads old saved API nodes with their values in the right settings. |
| `web/llm_prompt_panel.mjs` | The ⚙ settings panel of both nodes. |
| `web/llm_prompt_api_defaults.mjs` | The rules of "Save as default": what is saved, what a new node gets, what a picked model changes. |
| `web/llm_prompt_compat.js` | Loads workflows saved with older GGUF node layouts with their values in the right settings. |
| `web/llm_prompt_advanced.js` | Retired (kept empty so an old cached copy does nothing). |
| `web/llm_prompt_presets.js` | Model-family sampler autofill and callback self-healing. |
| `web/llm_prompt_api.js` | API provider/model dropdown refresh. |

## Removed Feature

The former SAM/bbox input workflow was removed from both LLM nodes.

Removed from `Luna-LLMPrompt` and `Luna-LLMPromptAPI`:

- `bboxes` input
- `bbox_min_score` input
- `_sam_region_block` prompt injection

Ideogram-style bbox generation/output in other node packs is unrelated and unaffected.

## Troubleshooting

**No GGUF models found**
- Check that `.gguf` files are in `ComfyUI/models/LLM` or another folder registered with ComfyUI as an LLM model path.

**Local node fails because llama-cpp is missing or broken**
- The pack should still load API/Grok nodes.
- The local node raises a clear error only when it needs to load a GGUF model.

**API key not found**
- Set the key before launching ComfyUI, or add it to `ComfyUI/.env`.

**Advanced button looks stale after update**
- Hard-refresh the browser with `Ctrl+Shift+R`.

**Python node changes do not appear**
- Restart ComfyUI fully.
- Browser refresh is not enough for Python changes.

**Prompt output still contains labels or markers**
- That should be stripped by `output_cleaner.py`.
- Keep the raw model output for debugging if it happens.

## Credits

Special thanks to:

- [Duffy Nodes](https://github.com/elmarkrueger/Duffy_Nodes) for the architecture reference around multimodal handlers, thinking controls, V3 schema patterns, reference image handling, and audio input design.
- [JamePeng llama-cpp-python](https://github.com/JamePeng/llama-cpp-python) for the Gemma/Qwen handler support this node relies on.
- Unsloth for Qwen sampling recommendations.
- [ComfyUI-Pixaroma](https://github.com/pixaroma/ComfyUI-Pixaroma) (MIT) for the techniques behind the GGUF node's face and ⚙ settings panel (DOM face in both renderers, floating panel, undo guard).
- Google for Gemma/Gemini model defaults and APIs.

## License

- MIT.
- See [LICENSE](LICENSE).

- This project depends on ComfyUI.
- If redistributed as a bundled package with ComfyUI, the combined distribution may be subject to ComfyUI's GPL-3.0
  license terms.
