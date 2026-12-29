// Luna-LLMPromptAPI — the node face: provider buttons with a status dot, the
// model card, connected inputs, four quality cards, the last run, and the
// title-bar ⓘ / ⚙. Built like the GGUF node's face (llm_prompt_face.js, accepted
// 2026-10-10) and reusing its settings panel (llm_prompt_panel.mjs); the rules
// that keep saved workflows safe are the same:
//   - the native widgets stay the stored state and are only hidden;
//   - the face is ONE DOM widget, LAST, never serialized (widgets_values is
//     positional, so a widget anywhere else shifts every saved value);
//   - DOM clicks call the change tracker themselves;
//   - title-bar icons are canvas-drawn in the classic renderer, DOM buttons in
//     Nodes 2.0;
//   - the last run lives in a module Map, not in node.properties.
// What the face shows comes from /llm_prompt_api/model_info, which uses the same
// table as the run (writer_rules.py), so a card never promises a level the run
// would not send. Plan: plans/api-node-ui.md (mockup approved 2026-10-12). Since
// 2026-12-28 the cards write the level itself into `thinking`; the look stayed.

import { app } from "/scripts/app.js";
import { api } from "/scripts/api.js";
import { brings, FILE, forget, keyOf, parse, pick, release, save, startOf, stateOf } from "./llm_prompt_api_defaults.mjs";
import { legacyThinking, wasSaved } from "./llm_prompt_api_legacy.mjs";
import { closePanel, isPanelOpenFor, openPanel, recentlyClosed, refreshPanel } from "./llm_prompt_panel.mjs?v=11";

const NODE = "Luna-LLMPromptAPI";
const FACE = "llm_api_face";
const MIN_H = 276;
// Widgets that stay on the face; every other one is a setting (⚙).
const KEEP = new Set(["model_name", "system_prompt", "custom_system_prompt", "user_prompt", "seed",
    "control_after_generate"]);

const C = {
    accent: "#e0a458", accentSoft: "#e0a45814", bg: "#14151a", panel: "#1c1e25",
    border: "#2e313c", text: "#e7e5df", muted: "#8b8e99",
};

// Provider -> short button label and the kind of route behind it.
const PROVIDERS = {
    "Gemini": ["Gemini", "gemini"],
    "Gemini (Vertex)": ["Gemini (Vertex)", "gemini"],
    "Grok (xAI)": ["Grok", "xai"],
    "OpenAI": ["OpenAI", "openai"],
    "Anthropic": ["Claude API", "anthropic"],
    "LM Studio": ["LM Studio", "lmstudio"],
    "Strata": ["Strata", "strata"],
    "Claude (Max)": ["Claude Max", "cli"],
    "Codex (ChatGPT)": ["Codex", "cli"],
    "Grok (SuperGrok)": ["SuperGrok", "cli"],
    "Gemini (Antigravity)": ["Antigravity", "agy"],
    "Custom": ["Custom", "custom"],
};
const kindOf = (p) => (PROVIDERS[p] || [p, "custom"])[1];

const LEVELS = [
    { key: "fast", name: "Fast" }, { key: "normal", name: "Normal" },
    { key: "quality", name: "Quality" }, { key: "ultra", name: "Ultra" },
];

const REC = "recommended";   // stored for the level the model's maker recommends, so it follows the model
const LEVEL_NAMES = { off: "off", on: "on", minimal: "minimal", low: "low", medium: "medium", high: "high",
    xhigh: "extra high", max: "max", ultra: "ultra" };
// Stored for old workflows only: `thinking` replaced the first four, `cache` the fifth; the last one never did anything.
const RETIRED = new Set(["quality", "reasoning_effort", "gemini_thinking_level", "gemini_thinking_budget",
    "enable_caching", "disable_thinking"]);
// Shown until the server has said which settings the chosen model has (writer_rules.settings).
const EVERYBODY = new Set(["output_format", "split_output", "validate", "vision_mp", "model_filter", "video_input_mode",
    "video_sample_frames", "timeout_seconds"]);

const isVue = () => !!window.LiteGraph?.vueNodesMode;
const widget = (node, name) => node.widgets?.find((w) => w.name === name);
const provOf = (node) => String(widget(node, "provider")?.value ?? "Gemini");
const modelOf = (node) => String(widget(node, "model_name")?.value ?? "");

/* ----------------------------------------------------------------- css */

function injectCSS() {
    if (document.getElementById("llma-css")) return;
    const s = document.createElement("style");
    s.id = "llma-css";
    s.textContent = `
.llma-root{position:relative;width:100%;height:100%;min-height:${MIN_H}px;font-family:Inter,system-ui,sans-serif;color:${C.text}}
.llma-in{position:absolute;inset:0;display:flex;flex-direction:column;gap:6px;padding:6px 8px 8px;box-sizing:border-box}
.llma-in>*{flex-shrink:0}
.llma-prov{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:4px}
.llma-pv{font-size:11px;text-align:center;padding:4px 2px;border:1px solid ${C.border};border-radius:6px;background:${C.bg};color:${C.muted};cursor:pointer;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;user-select:none}
.llma-pv:hover{border-color:${C.muted};color:${C.text}}
.llma-pv.on{border-color:${C.accent};background:${C.accentSoft};color:${C.accent}}
.llma-pv i{font-style:normal;display:inline-block;width:6px;height:6px;border-radius:3px;margin-right:5px;vertical-align:1px;background:#555a66}
.llma-pv i.ok{background:#7bb47b}
.llma-row{display:flex;align-items:center;gap:6px;font-size:11px;color:${C.muted}}
.llma-row .sp{flex:1}
.llma-model{display:flex;align-items:center;gap:4px;flex-wrap:wrap;font-size:11px;color:${C.muted};min-height:16px}
.llma-bg{font-size:10px;padding:1px 6px;border-radius:4px;background:${C.border};color:#c9ccd4}
.llma-bg.a{background:${C.accent}22;color:${C.accent}}
.llma-bg.g{background:#7bb47b22;color:#9fd09f}
.llma-bg.b{background:#5a8bc422;color:#9cc0e8}
.llma-bg.off{opacity:.45}
.llma-bg.warn{background:#c0564a33;color:#f0a49a}
.llma-dot{width:7px;height:7px;border-radius:4px;background:${C.border};display:inline-block}
.llma-dot.on{background:#7bb47b}.llma-dot.bad{background:#c0564a}
.llma-btn{display:none;width:20px;height:20px;border-radius:5px;border:1px solid ${C.border};background:${C.bg};color:${C.muted};font-size:12px;line-height:18px;text-align:center;cursor:pointer;padding:0}
.llma-btn:hover{color:${C.accent};border-color:${C.accent}}
.llma-root.vue .llma-btn{display:inline-block}
.llma-btn.all{display:inline-block;width:auto;padding:0 6px;font-size:11px}
.llma-btn.busy{opacity:.5;pointer-events:none}
.llma-cards{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:5px}
.llma-card{background:${C.bg};border:1px solid ${C.border};border-radius:7px;padding:6px 2px;text-align:center;cursor:pointer;user-select:none}
.llma-card:hover{border-color:${C.muted}}
.llma-card b{display:block;font-size:12px;font-weight:600;color:${C.text}}
.llma-card span{font-size:10px;color:${C.muted};white-space:nowrap}
.llma-card.on{border-color:${C.accent};background:${C.accentSoft}}
.llma-card.on b{color:${C.accent}}
.llma-card.same,.llma-card.none{opacity:.45}
.llma-sum{font-size:11px;color:${C.muted};min-height:14px}
.llma-sum.custom{color:${C.accent}}
.llma-last{display:flex;gap:8px;align-items:center;font-size:11px;color:${C.muted};background:${C.bg};border:1px solid ${C.border};border-radius:6px;padding:4px 7px;white-space:nowrap;overflow:hidden}
.llma-last .t{flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis}
.llma-link{color:${C.accent};cursor:pointer;flex:none}
.llma-link:hover{text-decoration:underline}
.llma-pop{position:fixed;z-index:1400;max-width:360px;background:${C.panel};border:1px solid ${C.accent}66;border-radius:8px;padding:10px 12px;font:12px/1.5 Inter,system-ui,sans-serif;color:${C.text};box-shadow:0 8px 24px #0008}
.llma-pop b{color:${C.accent}}
.llma-pop.think{max-width:620px;max-height:60vh;overflow:auto;white-space:pre-wrap;font:12px/1.5 ui-monospace,Consolas,monospace}
.llma-ov{position:fixed;inset:0;z-index:1500;background:#000a;display:flex;align-items:center;justify-content:center}
.llma-ed{width:min(900px,80vw);height:min(640px,75vh);display:flex;flex-direction:column;gap:8px;background:${C.panel};border:1px solid ${C.accent}66;border-radius:10px;padding:12px;font:12px Inter,system-ui,sans-serif;color:${C.text}}
.llma-ed textarea{flex:1;resize:none;background:${C.bg};border:1px solid ${C.border};border-radius:6px;color:${C.text};font:14px/1.6 Inter,system-ui,sans-serif;padding:10px}
.llma-ed textarea:focus{outline:none;border-color:${C.accent}}
.llma-ed .bar{display:flex;gap:8px;align-items:center;color:${C.muted}}
.llma-ed .bar .sp{flex:1}
.llma-ed button{background:${C.bg};border:1px solid ${C.border};border-radius:6px;color:${C.text};padding:4px 12px;cursor:pointer}
.llma-ed button.ok{border-color:${C.accent};color:${C.accent}}
`;
    document.head.appendChild(s);
}

/* ------------------------------------------------- change tracker (save) */

let _ctTimer = null;
function notifyGraphChanged() {
    clearTimeout(_ctTimer);
    _ctTimer = setTimeout(() => {
        try {
            const ct = app?.extensionManager?.workflow?.activeWorkflow?.changeTracker;
            if (typeof ct?.captureCanvasState === "function") ct.captureCanvasState();
            else ct?.checkState?.();
        } catch (_) { /* no tracker: nothing to record */ }
    }, 0);
}

/* ------------------------------------------- hide / show native widgets */

function hideWidget(w) {
    if (w.__llmaHidden) return;
    w.__llmaOrig = { computeSize: w.computeSize, hidden: w.hidden, optHidden: w.options?.hidden };
    w.computeSize = () => [0, -4];
    w.hidden = true;
    if (w.options) w.options.hidden = true;
    const el = w.element || w.inputEl;
    if (el) el.style.display = "none";
    w.__llmaHidden = true;
}

function showWidget(w) {
    if (!w.__llmaHidden) return;
    const o = w.__llmaOrig;
    w.computeSize = o.computeSize;
    w.hidden = o.hidden;
    if (w.options) w.options.hidden = o.optHidden;
    const el = w.element || w.inputEl;
    if (el) el.style.display = "";
    w.__llmaHidden = false;
}

// A hidden, unwired widget socket is no valid target (the GGUF node's lesson:
// a hidden socket sat above the idea box and took the idea's wire).
function isHiddenFreeSocket(node, inp) {
    if (!inp?.widget || inp.link != null) return false;
    return !!widget(node, inp.widget.name ?? inp.name)?.__llmaHidden;
}

function guardHiddenSockets(node) {
    for (const inp of node.inputs || []) {
        if (!inp?.widget) continue;
        if (isHiddenFreeSocket(node, inp)) inp.isValidTarget = () => false;
        else if (Object.prototype.hasOwnProperty.call(inp, "isValidTarget")) delete inp.isValidTarget;
    }
}

function notifyVue(node) {
    if (!isVue() || !node.widgets?.length) return;
    const snap = [...node.widgets];
    node.widgets = [];
    node.widgets = snap;
}

function applyVisibility(node, { resize = false } = {}) {
    if (!Array.isArray(node.widgets)) return;
    const showAll = !!node.properties?.llmShowSettings;
    node.__llmaShown = shownKey(node);
    for (const w of node.widgets) {
        if (w.name === FACE || KEEP.has(w.name)) continue;
        // The provider buttons and the quality cards replace these two.
        const own = w.name === "provider" || w.name === "thinking" || RETIRED.has(w.name);
        ((showAll && !own && hasSetting(node, w.name)) ? showWidget : hideWidget)(w);
    }
    guardHiddenSockets(node);
    if (resize) node.setSize([node.size[0], node.computeSize()[1]]);
    node.setDirtyCanvas?.(true, true);
    notifyVue(node);
    node.__llmaRoot?.classList.toggle("vue", isVue());
}

/* ------------------------------------------------------- model facts */

const _info = new Map();   // "provider|model|url" -> info
const _pending = new Map();   // the same key -> its running request: every node that asks waits for the one answer
let _lastProviders = {};   // provider -> ready, from the latest answer (dots stay lit meanwhile)
const ownSampling = (node) => widget(node, "auto_settings")?.value === false;
const cacheOff = (node) => widget(node, "cache")?.value === "off";
const infoKey = (node) => `${provOf(node)}|${modelOf(node)}|${widget(node, "server_url")?.value || ""}|${ownSampling(node)}|${cacheOff(node)}`;
const infoOf = (node) => _info.get(infoKey(node));
// {default, note} of one setting of the chosen model; undefined when the model does not have it.
const settingOf = (node, name) => infoOf(node)?.settings?.[name];
const hasSetting = (node, name) => { const all = infoOf(node)?.settings; return all ? name in all : EVERYBODY.has(name); };
const shownKey = (node) => Object.keys(infoOf(node)?.settings || {}).join();

async function fetchInfo(node, force = false) {
    const key = infoKey(node);
    if (!force && _info.has(key)) return _info.get(key);
    if (!_pending.has(key)) _pending.set(key, askInfo(node, key));
    return _pending.get(key);
}
async function askInfo(node, key) {
    const q = new URLSearchParams({ provider: provOf(node), model: modelOf(node),
        server_url: widget(node, "server_url")?.value || "", own: ownSampling(node) ? "1" : "0",
        cache: cacheOff(node) ? "off" : "" });
    try {
        const r = await fetch(`/llm_prompt_api/model_info?${q}`);
        const j = await r.json();
        _info.set(key, j);
        if (j?.providers) _lastProviders = j.providers;
        return j;
    } catch (_) {
        _info.set(key, { error: "no answer" });
        return null;
    } finally {
        _pending.delete(key);
    }
}
function refreshInfo(node, force = false) {
    node.__llmaAsked = infoKey(node);
    fetchInfo(node, force).then(() => {
        node.__llmaAsked = "";
        // "Show all settings on the node" shows the chosen model's settings too, no others.
        if (node.properties?.llmShowSettings && node.__llmaShown !== shownKey(node)) applyVisibility(node, { resize: true });
        renderFace(node);
        refreshPanel(node);
    });
}

/* ----------------------------------------------- "Save as default" (⚙) */

let _store = parse("");   // what was saved (llm_prompt_api_defaults.mjs), read when the page starts

async function readStore() {
    const r = await api.getUserData(FILE, { timeoutMs: 10000 });
    if (r.status === 404) return parse("");   // nothing saved yet
    if (r.status !== 200) throw new Error(`${r.status} ${r.statusText}`);
    return parse(await r.text());
}

// "<set server_url and refresh>" and the like stand in the list while it is not known: that is no model.
const knownModel = (node) => !!modelOf(node) && !modelOf(node).startsWith("<");
const nodeKey = (node) => keyOf(provOf(node), knownModel(node) ? modelOf(node) : "");
const rawValues = (node) => Object.fromEntries(node.widgets.filter((w) => w.name !== FACE).map((w) => [w.name, w.value]));

// Settings only, without their callbacks. A choice this version of the node does not offer is left out.
function applyValues(node, values) {
    for (const [name, v] of Object.entries(values)) {
        const w = widget(node, name);
        const list = w?.options?.values;
        if (w && !(Array.isArray(list) && !list.includes(v))) w.value = v;
    }
}

// From here on the node's settings belong to the model it holds, and a pick of another one is followed.
function settle(node) {
    node.__llmaKey = nodeKey(node);
    node.__llmaReady = true;
}

// Own sliders saved for the model: llm_prompt_presets.js then leaves them alone.
function markSliders(node) {
    node.__llmaSavedSampling = _store.models[node.__llmaKey]?.auto_settings === false;
}

// What a default brought to this node (llm_prompt_api_defaults.mjs, brings). Saved with the workflow, so that a node opened
// later still knows it; a node no default touched has no such property.
const broughtOf = (node) => node.properties?.llmaDefault || {};
function remember(node, brought) {
    node.properties = node.properties || {};
    if (Object.keys(brought).length) node.properties.llmaDefault = brought;
    else delete node.properties.llmaDefault;
}

// The provider's model list anew; the chosen model stays, unless there is none yet. Never the paid re-check of
// refreshList (↻).
function askList(node, keep = true) {
    const pw = widget(node, "provider");
    node.__llmKeepModel = keep;
    try { pw?.callback?.(pw.value, app.canvas, node); } finally { node.__llmKeepModel = false; }
}

// A new node takes the saved start. The model is written even when no list names it, as in a saved workflow.
function startNode(node) {
    const start = startOf(_store);
    const pw = widget(node, "provider");
    const mw = widget(node, "model_name");
    if (!start || !mw || !pw?.options?.values?.includes(start.provider)) return false;
    pw.value = start.provider;
    const list = mw.options?.values || [];
    if (!list.includes(start.model)) mw.options.values = [start.model, ...list];
    mw.value = start.model;
    applyValues(node, start.values);
    remember(node, brings(start.values, node.__llmaOwn));
    return true;
}

// A new node is one that nothing has filled a moment after it was made: a load, a paste and a clone configure it in the
// same go, an imported API prompt calls every widget's callback (frontend 1.62.3).
function watchBirth(node) {
    node.__llmaOwn = rawValues(node);
    const made = JSON.stringify(node.__llmaOwn);
    queueMicrotask(() => {
        if (node.__llmaReady) return;   // configured
        const started = !node.__llmaPicked && JSON.stringify(rawValues(node)) === made && startNode(node);
        settle(node);
        if (!started) return;
        markSliders(node);
        askList(node);
        renderFace(node);
        notifyGraphChanged();
    });
}

// Another model was picked: its saved settings come, those the last model's default brought go. While the same provider's
// list is on its way (a new server address) there is no other model yet, and nothing changes.
function followModel(node) {
    const key = nodeKey(node);
    const moved = !node.__llmaKey?.startsWith(keyOf(provOf(node), ""));
    if (!node.__llmaReady || key === node.__llmaKey || !(knownModel(node) || moved)) return;
    const address = widget(node, "server_url")?.value;
    const { set, brought } = pick(_store, node.__llmaKey, key, rawValues(node), broughtOf(node));
    applyValues(node, set);
    remember(node, brought);
    settle(node);
    markSliders(node);
    if (widget(node, "server_url")?.value !== address) askList(node, knownModel(node));
    notifyGraphChanged();
}

/* ----------------------------------------------------------------- face */

const chosenOf = (node) => String(widget(node, "thinking")?.value ?? REC);
// What the run will send for the stored choice, from the server's table.
const sentOf = (node) => infoOf(node)?.sent?.[chosenOf(node)];

// The card that is lit: the first one that sends the level in use. "custom" = a level no card has (⚙), "" = not known yet.
function levelOf(node) {
    const used = sentOf(node)?.thinking;
    if (!used) return "";
    const levels = infoOf(node).levels || {};
    return LEVELS.find((l) => levels[l.key] === used)?.key || (infoOf(node).thinking.options.length ? "custom" : "");
}

function setValue(node, name, v) {
    const w = widget(node, name);
    if (!w || w.value === v) return;
    w.value = v;
    w.callback?.(v, app.canvas, node);
    node.setDirtyCanvas?.(true, true);
    notifyGraphChanged();
}

function setThinking(node, level) {
    setValue(node, "thinking", level === infoOf(node)?.thinking?.recommended ? REC : level);
    renderFace(node);
    refreshPanel(node);
}

function setLevel(node, key) {
    const level = infoOf(node)?.levels?.[key];
    if (level) setThinking(node, level);
}

function setProvider(node, p) {
    if (provOf(node) === p) return;
    // Its callback refreshes the model list (llm_prompt_api.js); each model the list sets fires model_name's
    // callback, which re-reads that model's card (refreshInfo).
    setValue(node, "provider", p);
    renderFace(node);
    refreshPanel(node);
}

const _lastRuns = new Map();   // "workflow path|node id" -> { stats, reasoning }
function runKey(node) {
    const wf = app?.extensionManager?.workflow?.activeWorkflow?.path ?? "";
    return `${wf}|${node.id}`;
}
const lastRunOf = (node) => _lastRuns.get(runKey(node));

function lastRunText(s) {
    if (!s) return "No run yet";
    const p = [`${Number(s.seconds || 0).toFixed(1)} s`];
    if (s.load_s) p.push(`load ${s.load_s} s`);
    if (s.tokens_out != null) p.push(s.tokens_in != null ? `in ${s.tokens_in} / out ${s.tokens_out} tok` : `${s.tokens_out} tok`);
    // Speed for the local routes (LM Studio, Strata, Custom): the engine's own figure, recorded by the sender.
    // Cloud APIs count thinking tokens differently, so no rate is shown for them.
    if (s.tok_s && ["LM Studio", "Strata", "Custom"].includes(s.provider)) p.push(`${s.tok_s} tok/s`);
    if (s.reasoning_tokens) p.push(`thought ${s.reasoning_tokens} tok`);
    // What came from the maker's cache, a 0 too: the only way to see that it works.
    if (s.tokens_cached != null && !["none", "off"].includes(s.sent?.cache)) p.push(`cache ${s.tokens_cached} tok`);
    if (s.served && s.model && s.served !== s.model && !String(s.served).startsWith(`${s.model}-`)) p.push(`served by ${s.served}`);
    if (s.model_state) p.push(s.model_state);
    const f = String(s.finish || "").toLowerCase();
    if (f && !["stop", "end_turn", "completed", "end"].includes(f)) p.push(`⚠ ${s.finish}`);
    return `Last run: ${p.join(" · ")}`;
}

const FAMILIES = [
    [/krea/i, "Krea"], [/ideogram/i, "Ideogram"], [/minimax|\bh3\b/i, "MiniMax H3"], [/chroma/i, "Chroma"],
    [/z[-_ ]?image/i, "Z-Image"], [/sdxl|pony|illustrious|juggernaut/i, "SDXL"], [/flux/i, "Flux"],
];
const familyOf = (title) => (FAMILIES.find(([re]) => re.test(title || "")) || [])[1] || "";

const INPUT_CHIPS = [["style", "style"], ["context", "context"], ["width", "size"], ["image", "image"],
    ["video", "video"], ["audio", "audio"], ["asset_brief", "pictures"], ["refs", "refs"]];

function renderProviders(node, root) {
    const info = infoOf(node);
    const cur = provOf(node);
    const names = widget(node, "provider")?.options?.values || Object.keys(PROVIDERS);
    const box = root.querySelector(".llma-prov");
    if (box.dataset.names !== names.join("|")) {
        box.dataset.names = names.join("|");
        box.innerHTML = names.map((p) =>
            `<div class="llma-pv" data-p="${p}" title="${p}"><i></i>${(PROVIDERS[p] || [p])[0]}</div>`).join("");
    }
    box.querySelectorAll(".llma-pv").forEach((el) => {
        el.classList.toggle("on", el.dataset.p === cur);
        el.querySelector("i").classList.toggle("ok", !!(info?.providers || _lastProviders)[el.dataset.p]);
    });
}

function renderModel(node, root) {
    const info = infoOf(node);
    const b = (t, cls = "") => `<span class="llma-bg ${cls}">${t}</span>`;
    let m1 = "";
    if (info && !info.error) {
        const lm = info.lmstudio || {};
        if (lm.quant) m1 += b(lm.quant);
        if (lm.params) m1 += b(lm.params);
        for (const [t, cls] of info.badges || []) m1 += b(t, cls);
        if (lm.size_gb) m1 += `<span style="margin-left:4px">${lm.size_gb} GB</span>`;
        m1 += `<span class="sp" style="flex:1"></span>`;
        const st = info.status || {};
        let state = st.text || "";
        if (kindOf(provOf(node)) === "lmstudio" && st.ok) {
            state += lm.loaded ? ` · loaded${lm.loaded_ctx ? ` ${Math.round(lm.loaded_ctx / 1024)}k` : ""}, kept`
                : " · not loaded: unloads after";
        }
        m1 += `<span style="white-space:nowrap"><span class="llma-dot ${st.ok ? "on" : "bad"}"></span> ${state}</span>`;
    } else {
        m1 = "<span>model info…</span>";
    }
    const hidden = info?.hidden_count ? ` ${info.hidden_count} retired models are hidden.` : "";
    m1 += `<button class="llma-btn all" data-act="refresh" title="${provOf(node) === "Gemini"
        ? `Refresh the model list and re-check every Gemini model (about 20 tiny calls, under $0.01).${hidden}`
        : "Refresh the model list"}">↻</button>`;
    const fam = familyOf(widget(node, "system_prompt")?.value);
    let m2 = fam ? b(fam, "a") : "";
    for (const [inp, label] of INPUT_CHIPS) {
        const slot = node.inputs?.find((i) => i.name === inp);
        if (!slot || slot.link == null) continue;
        if (inp === "audio" && info && !info.audio) m2 += b("audio ✗ not with this provider", "warn");
        else m2 += b(`${label} ✓`);
    }
    for (const inp of node.inputs || []) {
        if (inp.link == null || !inp.widget) continue;
        const w = widget(node, inp.name);
        if (!w?.__llmaHidden || inp.name === "provider" || inp.name === "thinking") continue;
        if (RETIRED.has(inp.name)) {
            m2 += `<span class="llma-bg warn" title="${inp.name} is wired, but the node decides it by itself now">⚠ ${inp.name}: wire no longer read</span>`;
            continue;
        }
        m2 += `<span class="llma-bg warn" title="${inp.name} is wired; it is hidden on the node (⚙ shows it)">⚠ ${inp.name} set by a wire</span>`;
    }
    if (!m2) m2 = `<span>no inputs connected</span>`;
    root.querySelector(".llma-m1").innerHTML = m1;
    root.querySelector(".llma-m2").innerHTML = m2;
}

function cardLabel(k, v) {
    if (!v) return "";
    if (k === "lmstudio") return `reasoning ${v}`;
    if (k === "strata") return v === "off" ? "thinking off" : `thinking ${v}`;
    if (k === "gemini") return `thinking ${v}`;
    return v === "off" ? "no reasoning" : `effort ${v}`;
}

function renderFace(node) {
    const root = node.__llmaRoot;
    if (!root) return;
    // A model restored on load fires no callback, so a missing answer for the
    // current pair is fetched from here.
    if (!infoOf(node) && node.__llmaAsked !== infoKey(node)) refreshInfo(node);
    renderProviders(node, root);
    renderModel(node, root);
    const info = infoOf(node);
    const k = kindOf(provOf(node));
    const key = levelOf(node);
    let prev = null;
    root.querySelectorAll(".llma-card").forEach((c, i) => {
        const v = info?.levels?.[c.dataset.key] || "";
        const same = !!v && prev !== null && v === prev.v;
        c.classList.toggle("on", c.dataset.key === key);
        c.classList.toggle("none", !v && !!info);
        c.classList.toggle("same", same);
        c.querySelector("span").textContent = !info ? "…" : !v ? "no control" : same ? `= ${prev.name}` : cardLabel(k, v);
        if (!same) prev = { v, name: LEVELS[i].name };
    });
    const sum = root.querySelector(".llma-sum");
    const goes = sentOf(node);
    sum.classList.toggle("custom", key === "custom" || !!goes?.note);
    const short = (PROVIDERS[provOf(node)] || [provOf(node)])[0];
    sum.textContent = !goes ? "" : goes.note
        || (key ? `${short}: ${cardLabel(k, goes.thinking)}` : `${short}: this model has no reasoning control`);
    sum.title = goes?.summary || "";
    const last = lastRunOf(node);
    root.querySelector(".llma-last .t").textContent = lastRunText(last?.stats);
    root.querySelector(".llma-last .t").title = last?.stats?.sent ? `Sent: thinking ${last.stats.sent.thinking} · ${last.stats.sent.summary}` : "";
    root.querySelector(".llma-link").style.display = last?.reasoning ? "" : "none";
    root.classList.toggle("vue", isVue());
    fitFace(node, root);
}

// The face's height is its content's, not a fixed number: the provider grid gains a row as providers are added
// (MIN_H alone left the last-run line hanging below the node, 2026-11-27). Measured in layout px, so canvas zoom
// does not matter; the node only grows to fit, it never shrinks here.
function fitFace(node, root) {
    const inner = root.querySelector(".llma-in");
    const last = inner?.lastElementChild;
    if (!last || !last.offsetHeight) return;  // not laid out (hidden, collapsed, off-screen)
    const pad = parseFloat(getComputedStyle(inner).paddingBottom) || 0;
    const need = Math.max(MIN_H, Math.ceil(last.offsetTop + last.offsetHeight + pad));
    if (need === node.__llmaNeed) return;
    node.__llmaNeed = need;
    root.style.minHeight = `${need}px`;
    if (!isVue()) {
        const want = node.computeSize()[1];
        if (node.size[1] < want) node.setSize([node.size[0], want]);
    }
    node.setDirtyCanvas?.(true, true);
}

async function refreshList(node, btn) {
    btn?.classList.add("busy");
    try {
        const q = new URLSearchParams({ provider: provOf(node), server_url: widget(node, "server_url")?.value || "",
            refresh: "1" });
        await fetch(`/llm_prompt_api/models?${q}`);
    } catch (_) { /* the list below still refreshes from what the server has */ }
    askList(node);   // the provider widget's callback (llm_prompt_api.js) reloads the dropdown
    await fetchInfo(node, true);
    btn?.classList.remove("busy");
    renderFace(node);
}

function buildFace(node) {
    injectCSS();
    const root = document.createElement("div");
    root.className = "llma-root";
    const inner = document.createElement("div");
    inner.className = "llma-in";
    inner.innerHTML = `
<div class="llma-prov"></div>
<div class="llma-model llma-m1"></div>
<div class="llma-model llma-m2"></div>
<div class="llma-row"><span>Prompt quality</span><span class="sp"></span>
<button class="llma-btn all" data-act="edit" title="Edit your idea in a large editor">✎ idea</button>
<button class="llma-btn" data-act="help" title="Help">i</button>
<button class="llma-btn" data-act="gear" title="Settings">⚙</button></div>
<div class="llma-cards">${LEVELS.map((l) =>
        `<div class="llma-card" data-key="${l.key}"><b>${l.name}</b><span>…</span></div>`).join("")}</div>
<div class="llma-sum"></div>
<div class="llma-last"><span class="t"></span><span class="llma-link" data-act="think">view thinking</span></div>`;
    root.appendChild(inner);
    inner.addEventListener("pointerdown", (e) => e.stopPropagation());
    inner.addEventListener("click", (e) => {
        const pv = e.target.closest(".llma-pv");
        if (pv) { e.stopPropagation(); setProvider(node, pv.dataset.p); return; }
        const card = e.target.closest(".llma-card");
        if (card) { e.stopPropagation(); setLevel(node, card.dataset.key); return; }
        if (e.target.closest(".llma-link")) {
            e.stopPropagation();
            const r = e.target.getBoundingClientRect();
            openThinking(node, r.left, r.bottom + 6);
            return;
        }
        const btn = e.target.closest(".llma-btn");
        if (!btn) return;
        e.stopPropagation();
        const act = btn.dataset.act;
        if (act === "edit") openEditor(node);
        else if (act === "refresh") refreshList(node, btn);
        else if (act === "help") { const r = btn.getBoundingClientRect(); openHelp(r.left, r.bottom + 6); }
        else openSettings(node);
    });

    const faceH = () => node.__llmaNeed || MIN_H;  // fitFace measures it after each render
    const w = node.addDOMWidget(FACE, FACE, root, { serialize: false, hideOnZoom: false, getMinHeight: faceH });
    w.serialize = false;
    w.computeLayoutSize = () => ({ minHeight: faceH(), minWidth: 1 });
    try {
        Object.defineProperty(w.options, "canvasOnly", {
            configurable: true, enumerable: true, get: () => !window.LiteGraph?.vueNodesMode,
        });
    } catch (_) { w.options.canvasOnly = !isVue(); }
    node.__llmaRoot = root;
    renderFace(node);
}

/* -------------------------------------------------------- the ⚙ panel */

const SECTIONS = [
    { title: "Reasoning", icon: "✦", rows: [
        ["thinking", "Reasoning effort", "combo"],
    ] },
    { title: "Sampling", icon: "◐", rows: [
        ["auto_settings", "Auto for this model", "toggle"],
        ["temperature", "Creativity", "slider"],
        ["top_p", "Top p", "slider"],
        ["top_k", "Top k", "slider"],
        ["min_p", "Min p", "slider"],
        ["repeat_penalty", "Repeat penalty", "slider"],
        ["presence_penalty", "Presence penalty", "slider"],
        ["frequency_penalty", "Frequency penalty", "slider"],
    ] },
    { title: "Cache", icon: "◷", rows: [
        ["cache", "Keep the preset", "combo"],
    ] },
    { title: "Output", icon: "≡", rows: [
        ["output_format", "Format", "combo-chips"],
        ["split_output", "Split positive / negative", "toggle"],
        ["max_tokens", "Max answer length", "number"],
        ["validate", "Check output", "combo-chips"],
        ["stop_sequences", "Stop at (comma-separated)", "line", "empty = none"],
    ] },
    { title: "Vision · video", icon: "◉", folded: true, rows: [
        ["model_filter", "Model list shows", "combo-chips"],
        ["vision_mp", "Picture size in MP (2 is the most)", "slider"],
        ["video_input_mode", "Video", "combo"],
        ["video_sample_frames", "Sampled frames", "number"],
        ["gemini_video_fps", "Video frames per second", "slider"],
    ] },
    { title: "Local model", icon: "⚡", rows: [
        ["context_length", "Context (when this node loads)", "chips",
            [["model default", 0], ["4k", 4096], ["8k", 8192], ["16k", 16384], ["32k", 32768]]],
        ["unload_after_run", "Unload after the run (only what this node loaded)", "toggle"],
    ] },
    { title: "Connection", icon: "⇄", rows: [
        ["server_url", "Server URL", "line", "empty = the provider's default"],
        ["timeout_seconds", "Timeout (seconds)", "number"],
    ] },
];

const SAMPLING = ["auto_settings", "temperature", "top_p", "top_k", "min_p", "repeat_penalty", "presence_penalty",
    "frequency_penalty"];
// Whether this node sends pictures: an image-carrying input is wired. Qwen3-VL's card has one sampling set with
// pictures and one without (llm_prompt_node.py, _resolve_model_settings).
const PICTURE_INPUTS = ["image", "reference_image", "refs", "video"];
const sendsPictures = (node) => (node.inputs || []).some((i) => PICTURE_INPUTS.includes(i.name) && i.link != null);
const AUTO_KEY = { repeat_penalty: "repetition_penalty" };

// What "Save as default" would save: the settings the model has, as the words and numbers they stand for, so a later change
// in the pack does not move them. null until the server has answered for the model.
function valuesOf(node) {
    if (!infoOf(node)?.settings) return null;
    const out = {};
    for (const [name] of SECTIONS.flatMap((s) => s.rows)) {
        const w = widget(node, name);
        const has = settingOf(node, name)?.default;
        if (!w || has === undefined || node.inputs?.some((i) => i.name === name && i.link != null)) continue;
        if (SAMPLING.indexOf(name) > 0 && !ownSampling(node)) continue;   // Auto sends the card's, not the sliders
        out[name] = name === "thinking" ? sentOf(node)?.thinking : name === "max_tokens" ? w.value || has : w.value;
    }
    return out;
}

// Reads the file anew (another tab may have saved), changes it, writes it. The node keeps how that went for the footer.
async function changeStore(node, change, what) {
    const values = JSON.stringify(valuesOf(node));
    node.__llmaSaving = { busy: true };
    refreshPanel(node);
    try {
        const store = change(await readStore());
        await api.storeUserData(FILE, store, { overwrite: true, stringify: true, throwOnError: true, timeoutMs: 10000 });
        _store = store;
        node.__llmaSaving = null;
        markSliders(node);
        return true;
    } catch (e) {
        console.warn(`[Luna-LLMPromptAPI] ${what} the default failed:`, e);
        node.__llmaSaving = { failed: values, what };
        return false;
    } finally {
        refreshPanel(node);
    }
}

const DEFAULTS = {
    view(node) {
        const model = modelOf(node);
        const values = valuesOf(node);
        if (!values || !knownModel(node)) return null;
        const { settings, sent } = infoOf(node);
        const plain = Object.fromEntries(Object.entries(settings).map(([name, has]) => [name, has.default]));
        plain.thinking = sent?.[REC]?.thinking;
        const { isDefault, saved } = stateOf(_store, provOf(node), model, values, plain);
        const { busy, failed, what } = node.__llmaSaving || {};
        if (busy) return { label: "saving…", title: "", press: false, forget: false };
        if (failed === JSON.stringify(values)) {
            return { label: `could not ${what}`, title: "ComfyUI did not take it. What was saved before is still there. Press to try again.",
                press: true, forget: saved && what !== "forget" };
        }
        if (isDefault) return { label: "✓ default", title: `New nodes start with ${model} and these settings.`, press: false, forget: true };
        return { label: "Save as default", title: `New nodes start with ${model} and these settings. Picking ${model} brings them too.`,
            press: true, forget: saved };
    },
    // The word in the footer: save, or once more what has just failed.
    press(node) {
        const { failed, what } = node.__llmaSaving || {};
        return what === "forget" && failed === JSON.stringify(valuesOf(node)) ? DEFAULTS.forget(node) : DEFAULTS.save(node);
    },
    async save(node) {
        const which = [provOf(node), modelOf(node)];
        const values = valuesOf(node);
        if (!await changeStore(node, (store) => save(store, ...which, values), "save") || nodeKey(node) !== keyOf(...which)) return;
        const before = Object.fromEntries(Object.entries(broughtOf(node)).map(([name, pair]) => [name, pair[1]]));
        remember(node, brings(values, { ...node.__llmaOwn, ...before }));
        notifyGraphChanged();
    },
    async forget(node) {
        const which = [provOf(node), modelOf(node)];
        let old;
        const done = await changeStore(node, (store) => { old = store; return forget(store, ...which); }, "forget");
        if (!done || nodeKey(node) !== keyOf(...which)) return;
        applyValues(node, release(old, ...which, rawValues(node), node.__llmaOwn));
        const { server_url } = broughtOf(node);
        remember(node, server_url ? { server_url } : {});
        refreshInfo(node);
        notifyGraphChanged();
    },
};

const PANEL_API = {
    defaults: DEFAULTS,
    C, widget, setLevel,
    setValue: (n, name, v) => (name === "thinking" ? setThinking(n, v) : setValue(n, name, v)),
    autoValue(n, name) {
        const row = infoOf(n)?.sampling?.[chosenOf(n)];
        const set = row && (sendsPictures(n) ? row.pictures : row.text);
        return set ? set[AUTO_KEY[name] || name] : undefined;
    },
    levelOf: (n) => LEVEL_NAMES[sentOf(n)?.thinking] || "", renderFace: (n) => renderFace(n),
    title: "Settings",
    sections: SECTIONS,
    levelOwned: new Set(),
    autoOwned: new Set(SAMPLING.slice(1)),
    rowVisible: hasSetting,
    // The levels the chosen model has, and no others. Where the maker keeps the prompt by itself there is nothing to choose.
    choices(n, name) {
        if (name === "cache") {
            return settingOf(n, name)?.default === undefined ? [] : [["on", REC, (v) => v !== "off"], ["off", "off"]];
        }
        if (name === "video_input_mode") {   // a video as it is goes to Gemini alone; everybody else gets frames
            const all = widget(n, name)?.options?.values || [];
            return all.filter((v) => v !== "native_video" || hasSetting(n, "gemini_video_fps") || widget(n, name).value === v)
                .map((v) => [v, v]);
        }
        if (name !== "thinking") return undefined;
        const { options = [], recommended } = infoOf(n)?.thinking || {};
        return options.map((v) => [LEVEL_NAMES[v] + (v === recommended ? " (recommended)" : ""), v, () => sentOf(n)?.thinking === v]);
    },
    // Where a value comes from, or what it means, beside its control.
    note(n, name) {
        const wait = sentOf(n)?.wait_seconds;   // the server answers for a timeout of 120: more is a silent route's minimum
        if (name === "timeout_seconds" && wait > 120 && wait > Number(widget(n, name)?.value)) {
            return `at this level the node waits ${wait} s: ${(PROVIDERS[provOf(n)] || [provOf(n)])[0]} is silent while it thinks`;
        }
        return name === "thinking" ? "" : settingOf(n, name)?.note || "";   // the section's own line says it for thinking
    },
    // 0 = the node's own value for this model, shown as that value.
    shown: (n, name, v) => (name === "max_tokens" && !v ? settingOf(n, name)?.default ?? v : v),
    sectionNote(n, title, val) {
        const k = kindOf(provOf(n));
        if (title === "Sampling") {
            return !val("auto_settings") ? "Auto is off: these values are used as set."
                : infoOf(n)?.sampling ? "Auto is on: the dimmed sliders show the model card's values this level sends."
                    : "Auto is on: no values are sent, the server's own apply.";
        }
        if (title === "Reasoning") {
            const from = settingOf(n, "thinking")?.note;
            return `The cards on the node set this too.${from ? ` Recommended: ${from}.` : ""}`;
        }
        if (title === "Local model" && k === "strata") {
            return "The node starts the chosen Strata profile on the run and stops it after; off keeps it for the next shots. A Strata server you started is used as it is.";
        }
        if (title === "Local model") return "A model you or Luna Bridge already loaded is used as it is.";
        if (title === "Connection" && k === "custom") return "Custom needs the server URL (OpenAI-compatible, …/v1).";
        return undefined;
    },
    showOnNode: (n) => toggleSettings(n),
    onOpen: (n) => n.setDirtyCanvas?.(true, false),
    onClose: (n) => n.setDirtyCanvas?.(true, false),
};

function openSettings(node) {
    if (recentlyClosed(node)) return;
    openPanel(node, PANEL_API);
}

function toggleSettings(node) {
    node.properties = node.properties || {};
    node.properties.llmShowSettings = !node.properties.llmShowSettings;
    applyVisibility(node, { resize: true });
    notifyGraphChanged();
}

/* ------------------------------------------------------ help + popups */

let _pop = null;
function closePop() {
    _pop?.remove();
    _pop = null;
    document.removeEventListener("pointerdown", onOutside, true);
    document.removeEventListener("keydown", onEsc, true);
}
function onOutside(e) { if (_pop && !_pop.contains(e.target)) closePop(); }
function onEsc(e) { if (e.key === "Escape") { e.stopPropagation(); closePop(); } }

function openPop(x, y, cls, fill) {
    closePop();
    injectCSS();
    _pop = document.createElement("div");
    _pop.className = `llma-pop ${cls}`;
    fill(_pop);
    document.body.appendChild(_pop);
    const r = _pop.getBoundingClientRect();
    _pop.style.left = `${Math.max(8, Math.min(x, innerWidth - r.width - 8))}px`;
    _pop.style.top = `${Math.max(8, Math.min(y, innerHeight - r.height - 8))}px`;
    _pop.addEventListener("wheel", (e) => e.stopPropagation(), { passive: true });
    setTimeout(() => {
        document.addEventListener("pointerdown", onOutside, true);
        document.addEventListener("keydown", onEsc, true);
    }, 0);
}

function openThinking(node, x, y) {
    const text = lastRunOf(node)?.reasoning || "";
    openPop(x, y, "think", (el) => { el.textContent = text; });
}

function openHelp(x, y) {
    openPop(x, y, "", (el) => { el.innerHTML = HELP_HTML; });
}

const HELP_HTML = `<b>Luna-LLMPromptAPI</b><br>Turns your idea into a finished prompt with a cloud model, your
subscriptions, LM Studio or Strata.<br><br>
<b>Providers</b>: a green dot means ready (key found, server up, CLI found).<br>
<b>Fast</b> asks for little reasoning; <b>Normal</b>, <b>Quality</b> and <b>Ultra</b> ask for
more. Each card shows what it sends for the chosen model; a dimmed card is the same as the one before it. A new node starts
on the level the model's maker recommends (Grok: the least).<br><br>
<b>↻</b> refreshes the model list. For Gemini it also re-checks every model and hides retired ones.<br>
<b>LM Studio</b>: a stopped server is started (<code>lms server start</code>). A model this node loads is unloaded
after the run; one you or Luna Bridge loaded stays.<br>
<b>Strata</b>: the node starts the chosen profile on the run and stops it after (<b>Unload after the run</b> in ⚙).
It never downloads: a profile that lacks files is refused.<br>
<b>Audio</b> works with the Gemini models, on Google's routes and Antigravity.<br><br>
<b>⚙</b> opens the settings the chosen model has. The timeout there counts the seconds without a sign of life: a model that
thinks or writes is never cut off.<br>
<b>Save as default</b> in ⚙: new nodes start with this model and these settings, and picking the model brings them.
Saved workflows stay as they are.<br>
<b>✎ idea</b> opens a large editor (Ctrl+Enter saves, Esc cancels).`;

function openEditor(node) {
    const w = widget(node, "user_prompt");
    if (!w) return;
    injectCSS();
    const ov = document.createElement("div");
    ov.className = "llma-ov";
    ov.innerHTML = `<div class="llma-ed"><div class="bar"><b style="color:${C.accent}">Your idea</b><span class="sp"></span>
<span>Ctrl+Enter saves · Esc cancels</span></div><textarea spellcheck="true"></textarea>
<div class="bar"><span class="cnt"></span><span class="sp"></span><button data-act="cancel">Cancel</button>
<button class="ok" data-act="save">Save</button></div></div>`;
    const ta = ov.querySelector("textarea");
    const cnt = ov.querySelector(".cnt");
    ta.value = w.value ?? "";
    const count = () => { cnt.textContent = `${ta.value.trim() ? ta.value.trim().split(/\s+/).length : 0} words`; };
    count();
    const C0 = app.constructor;
    const prevHook = C0?.maskeditor_is_opended;
    const hook = () => true;
    if (C0) C0.maskeditor_is_opended = hook;
    const close = (save) => {
        if (save) { setValue(node, "user_prompt", ta.value); renderFace(node); }
        if (C0 && C0.maskeditor_is_opended === hook) C0.maskeditor_is_opended = prevHook;
        ov.remove();
    };
    ta.addEventListener("input", count);
    ov.addEventListener("keydown", (e) => {
        e.stopPropagation();
        if (e.key === "Escape") close(false);
        else if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) { e.preventDefault(); close(true); }
    });
    ov.addEventListener("pointerdown", (e) => { e.stopPropagation(); if (e.target === ov) close(false); });
    ov.addEventListener("wheel", (e) => e.stopPropagation(), { passive: true });
    ov.querySelector('[data-act="save"]').addEventListener("click", () => close(true));
    ov.querySelector('[data-act="cancel"]').addEventListener("click", () => close(false));
    document.body.appendChild(ov);
    ta.focus();
}

// Every API node saved before 2026-08-31 (all of Peter's, checked 2026-10-12)
// stores its first 25 values in the order of the time, with min_p and
// repetition_penalty: 740802c removed both from the middle of the list and
// every later value has loaded one or two places off since (validate got the
// timeout, 120, and ComfyUI refuses the run). Later widgets were appended
// after those 25 by re-saves. The old order is recognised by position 17: a
// number (frequency_penalty) where the current order has the stop_sequences
// text. Values after the first 25 are placed by their type.
const OLD_PREFIX = ["provider", "model_name", "server_url", "model_filter", "system_prompt",
    "custom_system_prompt", "user_prompt", "output_format", "split_output", "max_tokens", "seed",
    "control_after_generate", "temperature", "top_p", "top_k", "min_p", "presence_penalty",
    "frequency_penalty", "repeat_penalty", "stop_sequences", "gemini_thinking_budget",
    "gemini_thinking_level", "enable_caching", "disable_thinking", "timeout_seconds"];
const EFFORTS = new Set(["none", "low", "medium", "high", "xhigh", "default"]);
// Defaults of the widgets added after the old 25 (the Python schema's).
const LATER_DEFAULTS = { vision_mp: 0, validate: "off", auto_settings: true, reasoning_effort: "low",
    video_input_mode: "auto", video_sample_frames: 32, gemini_video_fps: 2.0 };

function repairOldLayout(node, values) {
    if (!Array.isArray(values) || values.length < 25) return false;
    if (typeof values[17] === "string" || typeof values[19] !== "string") return false;
    const set = (name, v) => { const w = widget(node, name); if (w && v !== undefined && v !== null) w.value = v; };
    // Widgets the old order had no value for got stray ones from the positional
    // load (validate = 120): back to their defaults first.
    for (const [name, v] of Object.entries(LATER_DEFAULTS)) set(name, v);
    OLD_PREFIX.forEach((name, i) => set(name, values[i]));
    const rest = values.slice(25);
    let numbers = 0;
    for (const v of rest) {
        if (typeof v === "boolean") set("auto_settings", v);
        else if (v === "off" || v === "h3") set("validate", v);
        else if (EFFORTS.has(v)) set("reasoning_effort", v);
        else if (["auto", "native_video", "sampled_frames"].includes(v)) set("video_input_mode", v);
        else if (typeof v === "number") {
            // vision_mp comes first; after the video mode: sample frames, then fps.
            const name = ["vision_mp", "video_sample_frames", "gemini_video_fps"][numbers++];
            if (name) set(name, v);
        }
    }
    console.log(`[Luna-LLMPromptAPI] node ${node.id}: values saved in the pre-2026-08-31 order were placed by name.`);
    return true;
}

// A workflow saved before `thinking` (2026-12-28) keeps the level it was set to; "fast", which was the default, becomes the
// recommended one. A node saved before the quality cards has no quality either.
function takeOverThinking(node, info) {
    const w = widget(node, "thinking");
    if (!w || wasSaved(node.widgets, info, "thinking")) return;
    const saved = { reasoning_effort: widget(node, "reasoning_effort")?.value,
        gemini_thinking_level: widget(node, "gemini_thinking_level")?.value };
    if (wasSaved(node.widgets, info, "quality")) saved.quality = widget(node, "quality")?.value;
    w.value = legacyThinking(provOf(node), modelOf(node), saved);
}

// A workflow saved before 2026-12-29 has the old default answer length, 4,096, which nobody chose: 0 is the node's own value
// for the model. The same rule as execute() in llm_prompt_api_node.py.
function takeOverAnswer(node, info) {
    const w = widget(node, "max_tokens");
    if (w && Number(w.value) === 4096 && widget(node, "cache") && !wasSaved(node.widgets, info, "cache")) w.value = 0;
}

// A size saved before the face (every widget visible) leaves the node far too
// tall; on load it shrinks to fit (the GGUF node's fix, 2026-10-10).
function shrinkIfOversized(node) {
    if (isVue() || node.properties?.llmShowSettings || node.flags?.collapsed) return;
    const need = node.computeSize()[1];
    if (need > 0 && node.size[1] > need * 1.35) {
        node.setSize([node.size[0], need]);
        node.setDirtyCanvas?.(true, true);
    }
}

/* ------------------------------------------- title-bar icons (classic) */

const ICON_R = 7;
const ICONS = [{ act: "help", inset: 16 }, { act: "gear", inset: 36 }];

function iconCentre(node, inset) {
    const h = window.LiteGraph?.NODE_TITLE_HEIGHT ?? 30;
    return [node.size[0] - inset, -h / 2];
}

function hitIcon(node, pos) {
    if (isVue() || node.flags?.collapsed) return null;
    for (const ic of ICONS) {
        const [cx, cy] = iconCentre(node, ic.inset);
        if (Math.hypot(pos[0] - cx, pos[1] - cy) <= ICON_R + 3) return ic.act;
    }
    return null;
}

function drawIcons(node, ctx) {
    if (isVue() || node.flags?.collapsed) return;
    for (const ic of ICONS) {
        const [cx, cy] = iconCentre(node, ic.inset);
        const on = node.__llmaHover === ic.act || (ic.act === "gear" && (isPanelOpenFor(node) || node.properties?.llmShowSettings));
        ctx.save();
        ctx.strokeStyle = ctx.fillStyle = on ? C.accent : C.muted;
        ctx.lineWidth = 1.4;
        if (ic.act === "help") {
            ctx.beginPath(); ctx.arc(cx, cy, ICON_R, 0, Math.PI * 2); ctx.stroke();
            ctx.font = "bold 10px sans-serif"; ctx.textAlign = "center"; ctx.textBaseline = "middle";
            ctx.fillText("i", cx, cy + 0.5);
        } else {
            ctx.beginPath(); ctx.arc(cx, cy, 4.2, 0, Math.PI * 2); ctx.stroke();
            ctx.beginPath(); ctx.arc(cx, cy, 1.6, 0, Math.PI * 2); ctx.fill();
            for (let k = 0; k < 8; k++) {
                const a = (k * Math.PI) / 4;
                ctx.beginPath();
                ctx.moveTo(cx + Math.cos(a) * 4.2, cy + Math.sin(a) * 4.2);
                ctx.lineTo(cx + Math.cos(a) * 6.6, cy + Math.sin(a) * 6.6);
                ctx.stroke();
            }
        }
        ctx.restore();
    }
}

/* ------------------------------------------------- renderer flip watch */

function onVueModeChange(cb) {
    const KEY = "__comfy_vueModeCallbacks", LOCK = "__comfy_vueModeWatcherInstalled";
    if (!window[KEY]) window[KEY] = new Set();
    window[KEY].add(cb);
    if (window[LOCK]) return;
    window[LOCK] = true;
    try {
        let v = !!LiteGraph.vueNodesMode;
        Object.defineProperty(LiteGraph, "vueNodesMode", {
            get() { return v; },
            set(nv) {
                const prev = v; v = !!nv;
                if (prev !== v) for (const f of window[KEY]) { try { f(v, prev); } catch (e) { console.error(e); } }
            },
            configurable: true, enumerable: true,
        });
    } catch (_) { /* swallow */ }
}

/* ---------------------------------------------------------- extension */

app.registerExtension({
    name: "Luna-LLMPrompt.APIFace",
    async init() {
        try { _store = await readStore(); } catch (e) { console.warn("[Luna-LLMPromptAPI] the saved defaults could not be read:", e); }
    },
    async setup() {
        onVueModeChange(() => {
            for (const n of app.graph?._nodes || []) {
                if (n?.type === NODE) setTimeout(() => { applyVisibility(n); renderFace(n); }, 50);
            }
        });
    },
    async beforeRegisterNodeDef(nodeType, nodeData) {
        if (nodeData.name !== NODE || nodeType.prototype.__llmaWrapped) return;
        const P = nodeType.prototype;
        P.__llmaWrapped = true;
        P.__llmaFace = true;   // llm_prompt_api.js leaves widget visibility to this face

        const onCreated = P.onNodeCreated;
        P.onNodeCreated = function () {
            const r = onCreated?.apply(this, arguments);
            this.properties = this.properties || {};
            buildFace(this);
            for (const name of ["model_name", "system_prompt", "server_url"]) {
                const mw = widget(this, name);
                if (!mw) continue;
                const cb = mw.callback;
                mw.callback = (...a) => {
                    const rr = cb?.apply(mw, a);
                    if (name === "model_name") { this.__llmaPicked = true; followModel(this); }
                    refreshInfo(this);
                    return rr;
                };
            }
            const pw = widget(this, "provider");
            if (pw) {   // two providers can have a model of the same name: then only this callback runs
                const cb = pw.callback;
                pw.callback = (...a) => { this.__llmaPicked = true; const rr = cb?.apply(pw, a); followModel(this); return rr; };
            }
            for (const [name, after] of [["thinking", renderFace], ["auto_settings", refreshInfo], ["cache", refreshInfo]]) {
                const tw = widget(this, name);
                if (!tw) continue;
                const cb = tw.callback;
                tw.callback = (...a) => { const rr = cb?.apply(tw, a); after(this); return rr; };
            }
            applyVisibility(this);
            watchBirth(this);
            this.__llmaFresh = true;
            setTimeout(() => refreshInfo(this), 150);
            setTimeout(() => applyVisibility(this, { resize: !!this.__llmaFresh }), 100);
            return r;
        };

        const onConfigure = P.onConfigure;
        P.onConfigure = function (info) {
            const r = onConfigure?.apply(this, arguments);
            this.__llmaFresh = false;
            try {
                // Also with named values: a re-save stored the shifted values under
                // the wrong names, so the positional list is the reliable one.
                repairOldLayout(this, info?.widgets_values);
                takeOverThinking(this, info);
                takeOverAnswer(this, info);
            } catch (e) { console.error("[Luna-LLMPromptAPI] old workflow load", e); }
            settle(this);
            renderFace(this);
            setTimeout(() => refreshInfo(this), 200);
            setTimeout(() => {
                applyVisibility(this);
                renderFace(this);
                shrinkIfOversized(this);
            }, 150);
            return r;
        };

        const onExecuted = P.onExecuted;
        P.onExecuted = function (out) {
            const r = onExecuted?.apply(this, arguments);
            const s = out?.llm_stats?.[0];
            if (s) {
                _lastRuns.set(runKey(this), { stats: s, reasoning: out?.llm_reasoning?.[0] || "" });
                renderFace(this);
                refreshInfo(this, true);   // LM Studio load state changed
            }
            return r;
        };

        const onDraw = P.onDrawForeground;
        P.onDrawForeground = function (ctx) {
            const r = onDraw?.apply(this, arguments);
            drawIcons(this, ctx);
            return r;
        };

        const onDown = P.onMouseDown;
        P.onMouseDown = function (e, pos, canvas) {
            const act = hitIcon(this, pos);
            if (act && canvas?.pointer) delete canvas.pointer.onDoubleClick;
            if (act === "help") { openHelp(e.clientX, e.clientY + 12); return true; }
            if (act === "gear") { openSettings(this); return true; }
            return onDown?.apply(this, arguments);
        };

        const onMove = P.onMouseMove;
        P.onMouseMove = function (e, pos) {
            const act = hitIcon(this, pos);
            if (act !== this.__llmaHover) { this.__llmaHover = act; this.setDirtyCanvas(true, false); }
            return onMove?.apply(this, arguments);
        };

        const onLeave = P.onMouseLeave;
        P.onMouseLeave = function () {
            if (this.__llmaHover) { this.__llmaHover = null; this.setDirtyCanvas(true, false); }
            return onLeave?.apply(this, arguments);
        };

        const onConn = P.onConnectionsChange;
        P.onConnectionsChange = function () {
            const r = onConn?.apply(this, arguments);
            guardHiddenSockets(this);
            renderFace(this);
            return r;
        };

        const onConnectInput = P.onConnectInput;
        P.onConnectInput = function (slot) {
            if (isHiddenFreeSocket(this, this.inputs?.[slot])) return false;
            return onConnectInput ? onConnectInput.apply(this, arguments) : true;
        };

        const onRemoved = P.onRemoved;
        P.onRemoved = function () {
            if (isPanelOpenFor(this)) closePanel();
            return onRemoved?.apply(this, arguments);
        };

        const onDbl = P.onDblClick;
        P.onDblClick = function (e, pos) {
            if (hitIcon(this, pos)) return true;
            return onDbl?.apply(this, arguments);
        };
    },
});
