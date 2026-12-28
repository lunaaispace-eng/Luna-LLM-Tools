// Luna-LLMPromptAPI: the level a workflow saved before `thinking` (2026-12-28) meant. The same rule as
// writer_rules.legacy_thinking (by_hand false); tests/legacy_thinking_cases.json holds both to it. Frozen: it says what
// the four cards sent then, not what they send now.

const CARDS = ["fast", "normal", "quality", "ultra"];
const FOUR = ["low", "medium", "high", "xhigh"];
const SENT = {
    "OpenAI": ["off", "low", "medium", "high"], "LM Studio": ["off", "low", "medium", "high"],
    "Strata": ["off", "low", "high", "xhigh"], "Anthropic": FOUR, "Claude (Max)": FOUR, "Codex (ChatGPT)": FOUR,
    "Grok (xAI)": FOUR, "Grok (SuperGrok)": FOUR,
};
const GOOGLE = new Set(["Gemini", "Gemini (Vertex)"]);
const LEVELS = new Set(["off", "minimal", "low", "medium", "high", "xhigh"]);

function cardLevels(provider, model) {
    const top = /^gemini-4-(neon|hydrogen)/.test(model) ? "xhigh" : "high";
    if (GOOGLE.has(provider)) {
        const minimal = /flash-lite|^gemini-3-flash|^gemini-3\.[1-6]-flash|helium/.test(model);
        return minimal ? ["minimal", "low", "medium", "high"] : ["low", "medium", "high", top];
    }
    if (provider === "Gemini (Antigravity)") return ["low", "medium", "high", model.startsWith("gemini-4-neon") ? "xhigh" : "high"];
    return SENT[provider];
}

// Was a value stored for this widget? widgets_values is positional over every widget that serializes; only the widget's
// own `serialize` counts ("control after generate" is stored although its options say otherwise). A newer ComfyUI also
// stores the values by name.
export function wasSaved(widgets, info, name) {
    const named = info?.widgets_values_named;
    if (named && typeof named === "object") return name in named;
    const at = widgets.filter((w) => w.serialize !== false).findIndex((w) => w.name === name);
    return at >= 0 && Array.isArray(info?.widgets_values) && info.widgets_values.length > at;
}

export function legacyThinking(provider, model, saved) {
    const google = GOOGLE.has(provider);
    const unset = google ? "none" : "low";   // what the old setting held when nobody touched it
    const effort = String((google ? saved.gemini_thinking_level : saved.reasoning_effort) ?? unset).toLowerCase();
    const word = !google && effort === "none" ? "off" : effort;
    const own = LEVELS.has(word) ? word : "recommended";
    if (saved.quality === "custom") return own;
    if (saved.quality == null) return effort === unset ? "recommended" : own;
    const card = CARDS.indexOf(saved.quality);
    return (card > 0 && cardLevels(provider, String(model ?? "").toLowerCase())?.[card]) || "recommended";
}
