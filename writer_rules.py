"""What every writer model takes: one table, asked by everybody.

The senders of Luna-LLMPromptAPI, the node's face, luna_writer_api and Luna Director ask this module and nothing else,
so the screen, the log and the request cannot disagree. No torch, no ComfyUI, no network here.

The values are the makers' own recommendations, read on 2026-12-28 and 29:
  OpenAI     developers.openai.com/api/docs/guides/reasoning, .../prompt-caching; Codex's own model list
  Anthropic  platform.claude.com/docs/en/build-with-claude/effort, .../prompt-caching, .../vision
  Google     aistudio.google.com/docs/thinking, .../prompting-strategies, .../caching, the Gemini 4 and 3.8 guides;
             docs.cloud.google.com/vertex-ai/generative-ai/docs/thinking; `agy models` for Antigravity
  xAI        docs.grok.com/docs/guides/reasoning, .../docs/models; the Grok CLI's own model list
A pattern list is read from the top, the first match wins, and its last row is the rule for a name nobody knows yet.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

LEVELS = ("off", "minimal", "low", "medium", "high", "xhigh", "max", "ultra")
ON = "on"  # LM Studio models that only know off and on
RECOMMENDED = "recommended"
NAMES = {"off": "Off", "on": "On", "minimal": "Minimal", "low": "Low", "medium": "Medium", "high": "High",
         "xhigh": "Extra high", "max": "Max", "ultra": "Ultra"}

GOOGLE = ("Gemini", "Gemini (Vertex)")  # Google's own API: thinking_level
_CLIS = ("Claude (Max)", "Codex (ChatGPT)", "Grok (SuperGrok)", "Gemini (Antigravity)")
_LOCAL = ("Strata", "LM Studio", "Custom")
_MAKER = {"OpenAI": "OpenAI", "Codex (ChatGPT)": "OpenAI", "Anthropic": "Anthropic", "Claude (Max)": "Anthropic",
          "Gemini": "Google", "Gemini (Vertex)": "Google", "Gemini (Antigravity)": "Google", "Grok (xAI)": "xAI",
          "Grok (SuperGrok)": "xAI"}


@dataclass(frozen=True)
class Thinking:
    """The levels a model has, lowest first, and the recommended one. No options: the model has no control. Options
    without a recommended one: a rolling name, for which nothing is sent and the maker's own level applies."""
    options: tuple[str, ...] = ()
    recommended: str = ""


_NONE = Thinking()
_L, _M, _H, _X, _MAX = "low", "medium", "high", "xhigh", "max"
_LMH, _LMHX = (_L, _M, _H), (_L, _M, _H, _X)
_TO_MAX = (*_LMHX, _MAX)

_OPENAI = [
    (r"^(gpt-4|gpt-3|chatgpt)", _NONE),
    (r"^(gpt-5($|-)|o\d)", Thinking(_LMH, _M)),
    # "none" exists on the 5.x line and on gpt-6-sol / gpt-6-luna; Astra, 6.1, 6.2 and 6.3 refuse it.
    (r"^gpt-(5\.|6-(sol|luna))", Thinking(("off", *_LMHX), _M)),
    (r"", Thinking(_LMHX, _M)),
]
# Codex's own model list (0.180.0, 2026-12-29). OpenAI's API takes max for Astra on Responses alone; the node asks Chat
# Completions. Codex's "persistent" is for one task of up to 24 hours and is not offered.
_CODEX = [
    (r"^gpt-(6(\.\d)?|5\.6)-luna", Thinking(_TO_MAX, _M)),
    (r"^gpt-6(\.\d)?-(astra|sol|terra)", Thinking((*_TO_MAX, "ultra"), _M)),
    *_OPENAI,
]
# Every model from 4.7 on takes xhigh and max. Only Haiku 5.5 can stop thinking altogether.
_CLAUDE = [
    (r"^claude-(\d|instant)|^claude-(haiku|sonnet)-4-5|^claude-(opus|sonnet)-4-?[01]?($|-2)|^claude-haiku-4", _NONE),
    (r"^claude-opus-4-5", Thinking(_LMH, _H)),
    (r"^claude-(opus|sonnet)-4-6", Thinking((*_LMH, _MAX), _H)),
    (r"^claude-(fable|mythos)", Thinking(_TO_MAX, _H)),
    (r"^claude-(opus-4|opus-5(?!-\d(?!\d))|sonnet-5(?!-[6-9](?!\d)))", Thinking(_TO_MAX, _H)),
    (r"^claude-haiku-5-5", Thinking(("off", *_TO_MAX), _M)),
    (r"", Thinking(_TO_MAX, _M)),
]
# Every Gemini starts on medium, on Google's routes and on Antigravity (the user, 2026-12-29). Google's own start is in
# _GOOGLE_START, for the panel's note.
_GEMINI = [
    (r"gemma|image|banana|^gemini-[12]", _NONE),
    (r"-latest$", Thinking(_LMH, _M)),
    (r"helium", Thinking(("minimal", *_LMHX), _M)),
    (r"^gemini-4-(neon|hydrogen)", Thinking(_LMHX, _M)),
    (r"^gemini-3[.\d]*-flash-lite", Thinking(("minimal", *_LMH), _M)),
    (r"^gemini-3-flash", Thinking(("minimal", *_LMH), _M)),
    (r"^gemini-3\.[1-6]-flash", Thinking(("minimal", *_LMH), _M)),
    (r"^gemini-3-pro", Thinking((_L, _H), _H)),
    (r"^gemini-3[.\d]*-pro", Thinking(_LMH, _M)),
    (r"", Thinking(_LMH, _M)),  # Carbon, Argon, 3.7 and 3.8 Flash, and whatever comes next
]
_GOOGLE_START = ((r"-latest$", ""), (r"helium|^gemini-4-(neon|hydrogen)|^gemini-3-flash|^gemini-3[.\d]*-pro", _H),
                 (r"flash-lite", "minimal"), (r"", _M))
# Antigravity: the level rides in agy's model name (`agy models` 1.6.4). Its app starts Neon on high and the rest on medium.
_AGY = [
    (r"gemma|image|banana", _NONE),
    (r"^claude", Thinking((*_LMH, _MAX), _M)),
    (r"^gpt-.*luna", Thinking(("off", *_TO_MAX), _M)),
    (r"^gpt", Thinking(_TO_MAX, _M)),
    (r"^gemini-4-neon|helium", Thinking(_LMHX, _M)),
    (r"^gemini-3[.\d]*-pro", Thinking((_L, _H), _L)),
    (r"", Thinking(_LMH, _M)),
]
# Grok is only usable with as little thinking as xAI allows (the user, 2026-12-28). xAI's own default is high (4.3:
# low). "none" exists on 4.3 alone; 4.5, 4.6 and 4.7 answer it with a 400.
_GROK = [
    (r"multi-agent", Thinking(_LMHX, _L)),
    (r"^grok-(4\.20|build|[23]|4($|-))", _NONE),
    (r"^grok-4\.3", Thinking(("off", _L, _M), "off")),
    (r"^grok-4\.[67]", Thinking(_LMHX, _L)),
    (r"", Thinking(_LMH, _L)),
]
_TABLES = {"OpenAI": _OPENAI, "Codex (ChatGPT)": _CODEX, "Anthropic": _CLAUDE, "Claude (Max)": _CLAUDE,
           "Gemini": _GEMINI, "Gemini (Vertex)": _GEMINI, "Gemini (Antigravity)": _AGY,
           "Grok (xAI)": _GROK, "Grok (SuperGrok)": _GROK}


def _is_glimmer(model: str, profile: dict | None = None) -> bool:
    cfg = profile or {}
    return "glimmer" in f"{model} {cfg.get('family') or ''} {cfg.get('arch') or ''}".lower()


def _strata(model: str, profile: dict | None) -> Thinking:
    """The levels Strata's template takes, and the level its saved run config names."""
    cfg = profile or {}
    if _is_glimmer(model, cfg):  # strata_control/glimmer_family.py: no off, off runs as low
        own = str(cfg.get("reasoning_effort") or "").lower()
        return Thinking(_LMHX, own if own in _LMHX else _H)
    options = ("off", _L, _H, _X)
    if str(cfg.get("thinking", "on")).lower() in ("off", "false"):
        return Thinking(options, "off")
    own = str(cfg.get("effort") or "").lower()
    return Thinking(options, own if own in options else _H)


def _lm_studio(reasoning: dict | None) -> Thinking:
    """The model's own options. Off is recommended where it exists: the 8k context the node loads a model with has no
    room for long thinking."""
    allowed = [str(x).lower() for x in (reasoning or {}).get("allowed_options") or []]
    options = tuple(x for x in ("off", ON, *LEVELS[1:]) if x in allowed)
    own = str((reasoning or {}).get("default") or "").lower()
    return Thinking(options, "off" if "off" in options else own if own in options else next(iter(options), ""))


def thinking(provider: str, model: str, *, profile: dict | None = None, reasoning: dict | None = None) -> Thinking:
    """The levels of this model on this route. profile: a Strata run config. reasoning: LM Studio's
    `capabilities.reasoning` for the model."""
    name = (model or "").strip().lower()
    if not name:
        return _NONE
    if provider == "Strata":
        return _strata(name, profile)
    if provider == "LM Studio":
        return _lm_studio(reasoning)
    found = next((row for pattern, row in _TABLES.get(provider, [(r"", _NONE)]) if re.search(pattern, name)), _NONE)
    if provider in ("Codex (ChatGPT)", "Claude (Max)"):  # neither program has a word for off
        return Thinking(tuple(x for x in found.options if x != "off"), found.recommended)
    return found


# Which names a dropdown shows (the user, 2026-12-29): the newest version of each kind, an older one when it is cheaper, none
# whose end is announced. Prices per 1M tokens in / out: grok-4.3 1.25 / 2.50, grok-4.7 2 / 6.
CHEAPER = ("grok-4.3",)
# Out whole: Hydrogen is newer than the 3 line's Flash and Pro and costs the same or less, Carbon replaced Argon, 2.5 and the
# grok-build / grok-code names ended, and nobody can say which model stands behind "-latest".
_NOT_LISTED = re.compile(r"-latest$|^gemini-[12]|^gemini-3[.\d]*-(flash(?!-lite)|pro)|^gemini-4-argon|^grok-(build|code)")
_VERSIONED = (
    re.compile(r"^claude-(?P<kind>[a-z]+)-(?P<v>\d(?:-\d{1,2})?)(?:-\d{8})?$"),
    re.compile(r"^gpt-(?P<v>\d+(?:\.\d+)?)-(?P<kind>[a-z][a-z-]*?)(?:-\d{4}-\d{2}-\d{2})?$"),
    re.compile(r"^gemini-(?P<v>\d+(?:\.\d+)?)-(?P<kind>[a-z][a-z-]*?)(?:-preview)?$"),
    re.compile(r"^grok-(?P<v>\d+(?:\.\d+)?)(?:(?:-\d{4})?-(?:non-)?reasoning|-multi-agent(?:-\d{4})?|-\d{4})?(?P<kind>-[a-z].*)?$"),
)


def _kind_and_version(name: str) -> tuple[str, float] | None:
    """("claude opus", 5.6); None for a name without a known shape. grok-4.20 is 4.2, older than 4.3."""
    low = name.lower()
    for maker, pattern in zip(("claude", "gpt", "gemini", "grok"), _VERSIONED):
        found = pattern.match(low)
        if found:
            return f"{maker} {found['kind'] or ''}", float(found["v"].replace("-", "."))
    return None


def newest(names: list[str], built_in: list[str] | tuple[str, ...] = ()) -> list[str]:
    """The names a dropdown shows, in the order of the node's own list: a new version stands where the old one stood, a
    kind nobody knows yet comes last and is never hidden."""
    best: dict[str, tuple[float, int, str]] = {}
    for name in names:
        known = None if _NOT_LISTED.search(name.lower()) else _kind_and_version(name)
        if known:  # of two names for one version the shorter one, without a date
            best[known[0]] = max(best.get(known[0], (0.0, 0, "")), (known[1], -len(name), name))
    chosen = {name for *_, name in best.values()}
    kept = [n for n in dict.fromkeys(names) if n in chosen or n in CHEAPER
            or (not _NOT_LISTED.search(n.lower()) and not _kind_and_version(n))]
    places = {n: i for i, n in enumerate(built_in)}
    for i, n in enumerate(built_in):
        known = _kind_and_version(n)
        if known:
            places.setdefault(known[0], i)

    def place(name: str) -> int:
        known = _kind_and_version(name)
        return places.get(name, places.get(known[0], len(places)) if known else len(places))
    return sorted(kept, key=place)


CARDS = ("fast", "normal", "quality", "ultra")


def cards(options: Thinking, provider: str = "") -> dict[str, str]:
    """What the four cards on the node's face send: the model's first four levels, lowest first, the last one repeated
    where it has fewer. The rest is in the node's settings panel, also off on the one Claude and on Antigravity's Luna,
    whose four cards start at low like their neighbours'."""
    have = options.options
    if provider in ("Anthropic", "Gemini (Antigravity)"):
        have = tuple(x for x in have if x != "off")
    return {card: (have[min(i, len(have) - 1)] if have else "") for i, card in enumerate(CARDS)}


def _note(options: tuple[str, ...], chosen: str, level: str) -> str:
    if chosen == "off":
        return f"This model always thinks. {NAMES[level]} is the least."
    return f"{NAMES[chosen]} is not on this model. {NAMES[level]} is used."


def resolve(options: Thinking, chosen: str | None) -> tuple[str, str]:
    """(the level that is sent, a note when it is not the chosen one)."""
    have, want = options.options, (chosen or "").strip().lower()
    if not have or want in ("", RECOMMENDED):
        return options.recommended, ""
    if want in have:
        return want, ""
    if ON in have:
        return (ON, "") if want in LEVELS and want != "off" else (options.recommended, "")
    if want not in LEVELS:
        return options.recommended, ""
    if want == _M and _H in have:  # only low and high exist: Strata itself runs Qwen4's medium as high
        return _H, _note(have, want, _H)
    lower = [x for x in have if LEVELS.index(x) < LEVELS.index(want)]
    level = lower[-1] if lower else have[0]
    return level, _note(have, want, level)


def wire(provider: str, model: str, level: str) -> dict:
    """The level as the senders' own setting. {} sends nothing."""
    if not level:
        return {}
    if provider in GOOGLE:
        return {"gemini_thinking_level": level}
    return {"reasoning_effort": "none" if level == "off" else level}


def takes_sampling(provider: str) -> bool:
    """Temperature, top_p and the rest are for local servers alone (the user, 2026-12-29). Claude refuses them, Google
    ignores them, OpenAI refuses them while the model thinks: on an API the maker's own values apply."""
    return provider in _LOCAL


_ROOM = {_H: 60000, _X: 60000, _MAX: 60000}   # thinking counts against the reply limit: OpenAI "at least 25,000", Anthropic 64,000
_ROOM_ELSE = 28000
_MOST = 128000
_GOOGLE_MOST = 65536   # Google's own default and most for one answer, the thinking included
_ANSWER, _ANSWER_LOCAL = 16384, 4096  # the user, 2026-12-29; local models load with a small context
_STRATA_BUDGET = {_L: 2048, _H: 4096, _X: 8192}  # the user, 2026-12-12; Strata closes Qwen4's thinking there


def strata_budget(model: str, level: str, profile: dict | None = None) -> int:
    """Strata's reasoning_budget_tokens; 0 = none is sent. Glimmer gets none: a small one cut its thinking."""
    return 0 if _is_glimmer(model, profile) else _STRATA_BUDGET.get(level, 0)


def answer_length(provider: str, chosen: int | None = None) -> int:
    """The longest answer: what the user set, else this node's own value for the route. The thinking comes on top."""
    return int(chosen or 0) or (_ANSWER_LOCAL if provider in _LOCAL else _ANSWER)


def reply_limit(provider: str, model: str, level: str, reply: int, *, profile: dict | None = None) -> int | None:
    """The token limit that goes out: the reply plus room for the thinking. None = nothing is sent. Only the tokens
    that are written are billed."""
    reply = int(reply)
    if provider in _CLIS or (provider in GOOGLE and "gemma" in (model or "").lower()):
        return None  # The programs have limits of their own, and Gemma's is not known here.
    if provider in GOOGLE:
        # From high up the room is what is left beside this node's own answer length, so a shorter one still counts.
        return min(reply + (_GOOGLE_MOST - _ANSWER if level in _ROOM else _ROOM_ELSE), _GOOGLE_MOST)
    if provider == "Strata":
        if _is_glimmer(model, profile):
            return reply + _ROOM_ELSE
        return reply + strata_budget(model, level, profile)
    if provider in _LOCAL:
        return reply
    if not thinking(provider, model).options and not re.search(r"^grok.*(?<!non)-reasoning", (model or "").lower()):
        return reply
    return max(min(reply + _ROOM.get(level, _ROOM_ELSE), _MOST), min(reply, _MOST))


WAIT_SECONDS = 120.0  # without a sign of life (the user, 2026-12-29)
# Measured 2026-12-29: these three send nothing at all while the model thinks, so nobody can tell it from a dead one.
_SILENT_THINKING = ("OpenAI", "Codex (ChatGPT)", "Gemini (Antigravity)")
_LONG_THINKING = (_H, _X, _MAX, "ultra")


def silence_seconds(provider: str, level: str, chosen: float) -> float:
    """How long nothing may arrive before the run stops: what the user set, on a silent route at least 10 minutes from
    high up. A model that writes or thinks aloud is never cut off."""
    chosen = float(chosen or WAIT_SECONDS)
    return max(chosen, 600.0) if provider in _SILENT_THINKING and level in _LONG_THINKING else chosen


def cache(provider: str, model: str) -> str:
    """"preset": the node marks the system prompt to be kept. "automatic": the maker does it alone. "none": nothing is
    billed."""
    if provider == "Anthropic":
        return "preset"
    if provider == "OpenAI":
        old = re.search(r"^(gpt-[34]|gpt-5($|-|\.[0-5])|o\d|chatgpt)", (model or "").lower())
        return "automatic" if old else "preset"
    return "none" if provider in _LOCAL else "automatic"


def _thinking_note(provider: str, model: str, recommended: str) -> str:
    """Where the recommended level comes from, for the panel."""
    if provider == "Strata":
        return "from its profile"
    if provider == "LM Studio":
        return "this node's choice"
    if provider == "Gemini (Antigravity)":
        return "this node's choice, Antigravity: high" if model.lower().startswith("gemini-4-neon") else "Antigravity's default"
    if provider in GOOGLE:
        own = next(level for pattern, level in _GOOGLE_START if re.search(pattern, model.lower()))
        return "Google's default" if own == recommended else f"this node's choice{f', Google: {own}' if own else ''}"
    maker = _MAKER.get(provider, "")
    if maker == "xAI":
        return f"this node's choice, xAI: {'low' if 'grok-4.3' in model.lower() else 'high'}"
    return f"{maker}'s default"


def settings(provider: str, model: str, *, profile: dict | None = None, reasoning: dict | None = None) -> dict[str, dict]:
    """The settings this model has on this route: the node's input name -> {"default": value, "note": where it is from}.
    The panel shows these and no others; each one changes the request. An entry without a default is a line of text."""
    name = (model or "").lower()
    have = thinking(provider, model, profile=profile, reasoning=reasoning)
    google, local = provider in GOOGLE, provider in _LOCAL
    out: dict[str, dict] = {}

    def add(names: str, default, note: str = "") -> None:
        for key in names.split():
            out[key] = {"default": default, "note": note}
    if have.options:
        add("thinking", RECOMMENDED, _thinking_note(provider, model, have.recommended))
    if local:
        add("auto_settings", True)
        for key, value, routes in (("temperature", 0.7, _LOCAL), ("top_p", 0.9, _LOCAL), ("top_k", 0, _LOCAL),
                                   ("min_p", 0.0, _LOCAL[:2]), ("repeat_penalty", 1.0, _LOCAL[:2]),
                                   ("presence_penalty", 0.0, _LOCAL), ("frequency_penalty", 0.0, ("Strata", "Custom"))):
            if provider in routes:
                add(key, value)
    keeps = cache(provider, model)
    if keeps == "preset":
        add("cache", RECOMMENDED, f"kept {5 if provider == 'Anthropic' else 30} minutes")
    elif keeps == "automatic":
        out["cache"] = {"note": "automatic" if provider == "Gemini (Antigravity)" else f"automatic, done by {_MAKER[provider]}"}
    if provider not in _CLIS and not (google and "gemma" in name):
        add("max_tokens", answer_length(provider),
            "plus room to think" if have.options and provider not in ("LM Studio", "Custom") else "")
    if google or provider in ("Anthropic", "Strata", "Custom") or (provider == "Grok (xAI)" and "grok-4.20" in name):
        add("stop_sequences", "")  # OpenAI and the thinking Groks refuse stop words
    add("output_format", "text")
    add("split_output", True)
    add("validate", "off")
    add("model_filter", "all")
    add("vision_mp", PICTURE_MP, "2 is the most")
    add("video_input_mode", "auto")
    add("video_sample_frames", 32)
    if provider == "Gemini" and "gemma" not in name:  # the only route that takes a video as it is
        add("gemini_video_fps", 2.0)
    if provider == "LM Studio":
        add("context_length", 8192)
    if provider in ("LM Studio", "Strata"):
        add("unload_after_run", True)
    if local:
        add("server_url", "")
    add("timeout_seconds", int(WAIT_SECONDS), "without a sign of life")
    return out


PICTURE_MP = 2.0


def picture_mp(value) -> float:
    """The picture size in megapixels: never above 2, and 0 (once "full size") is 2 (the user, 2026-12-28)."""
    try:
        mp = float(value)
    except (TypeError, ValueError):
        return PICTURE_MP
    return mp if 0 < mp < PICTURE_MP else PICTURE_MP


# grok-4.6 and 4.7 write the whole prompt in their thinking and re-check it against every rule of a long preset: 7,000
# to 11,000 thinking tokens at medium for a 400-token answer (measured 2026-12-02).
_BRIEF = {_L: "\n\nDo not think. Write the prompt at once.",
          _M: "\n\nThink briefly: settle the scene once, then write the prompt. Do not draft, count words, revise or "
              "re-check it in your thinking."}


def brief_note(provider: str, model: str, level: str) -> str:
    """The sentence at the end of Grok's system prompt that keeps its thinking short, "" when it gets none."""
    return _BRIEF.get(level, "") if provider in ("Grok (xAI)", "Grok (SuperGrok)") else ""


# What the four quality cards sent until 2026-12-28, for choices saved before the Thinking control. Frozen, and the same
# in web/llm_prompt_api_legacy.mjs.
_CARD_LEVELS = {"OpenAI": ("off", _L, _M, _H), "LM Studio": ("off", _L, _M, _H), "Strata": ("off", _L, _H, _X)}


def _card_level(provider: str, model: str, card: str) -> str:
    name = (model or "").lower()
    if provider in GOOGLE:
        if re.search(r"flash-lite|^gemini-3-flash|^gemini-3\.[1-6]-flash|helium", name):
            levels = ("minimal", _L, _M, _H)
        else:
            levels = (_L, _M, _H, _X if re.search(r"^gemini-4-(neon|hydrogen)", name) else _H)
    elif provider == "Gemini (Antigravity)":
        levels = (_L, _M, _H, _X if name.startswith("gemini-4-neon") else _H)
    elif provider == "Custom" or provider not in (*_TABLES, *_LOCAL):
        return RECOMMENDED
    else:
        levels = _CARD_LEVELS.get(provider, _LMHX)
    return levels[CARDS.index(card)]


def legacy_thinking(provider: str, model: str, saved: dict, *, by_hand: bool = False) -> str:
    """The Thinking choice in settings saved before 2026-12-28. `quality` won over the effort then without saying so.
    by_hand: the caller drew the effort as a field of its own (Luna Director), so one that is not the old default was
    set by the user and counts now."""
    google = provider in GOOGLE
    unset = "none" if google else "low"
    effort = str(saved.get("gemini_thinking_level" if google else "reasoning_effort") or unset).lower()
    word = "off" if effort == "none" and not google else effort
    own = word if word in LEVELS else RECOMMENDED
    quality = saved.get("quality")
    if quality == "custom":
        return own
    if quality is None or (by_hand and effort != unset):
        return RECOMMENDED if effort == unset else own
    if quality not in CARDS or quality == "fast":  # fast was the default, nobody chose it
        return RECOMMENDED
    return _card_level(provider, model, quality)


def sent(provider: str, model: str, chosen: str | None, *, reply: int = 0, picture: float = 0.0,
         own_sampling: bool = False, card: bool = False, profile: dict | None = None,
         reasoning: dict | None = None, keep: bool = True, wait: float = WAIT_SECONDS) -> dict:
    """Everything a request gets, in words the screens show as they are. card: the model card's sampling is known.
    keep: the user left the cache on."""
    have = thinking(provider, model, profile=profile, reasoning=reasoning)
    level, note = resolve(have, chosen)
    if note and provider in ("Grok (xAI)", "Grok (SuperGrok)") and level == _L:
        note = "xAI does not allow off here. Low is the least."
    own = own_sampling and takes_sampling(provider)
    sampling = "your own" if own else "the model card's" if card else "the maker's own"
    keeps, mp = cache(provider, model), picture_mp(picture)
    if keeps == "preset" and not keep:
        keeps = "off"
    maker = _MAKER.get(provider)
    words = [f"Pictures up to {mp:g} MP"]
    if keeps == "preset":
        words.append(f"preset kept {5 if provider == 'Anthropic' else 30} minutes")
    elif keeps == "off":
        words.append("nothing kept")
    words.append("your own sampling" if own else "the model card's sampling" if card else
                 f"{maker}'s own sampling" if maker else "the server's own sampling")
    return {"thinking": level or ("the maker's own" if have.options else "no control"), "note": note,
            "sampling": sampling,
            "reply_limit": reply_limit(provider, model, level, answer_length(provider, reply), profile=profile),
            "wait_seconds": silence_seconds(provider, level, wait), "picture_mp": mp, "cache": keeps, "summary": " · ".join(words)}
