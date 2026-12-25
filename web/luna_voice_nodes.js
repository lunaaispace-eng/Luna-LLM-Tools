// Luna-VoiceLibrary & Luna-VoiceDialogue — Luna house UI node faces.
//
// Follows the pack's Luna UI template (LUNA palette from luna_theme.mjs, single DOM
// face widget appended LAST and never serialized, native widgets kept as the stored
// source of truth so saved workflows stay compatible).
//
// Sizing contract (matches llm_prompt_api_face.js):
//   - .lvc-root is position:relative with dynamic minHeight; .lvc-in holds the content.
//   - addDOMWidget receives getMinHeight: faceH, plus w.computeSize and w.computeLayoutSize
//     return the exact measured DOM height so LiteGraph and Nodes 2.0 never clip or overflow.
//   - fitFace() re-measures after every render, mode switch, resize, and async library fetch.

import { app } from "../../scripts/app.js";
import { api } from "../../scripts/api.js";
import { LUNA } from "./luna_theme.mjs";

const LIB_NODE = "Luna-VoiceLibrary";
const DLG_NODE = "Luna-VoiceDialogue";
const FACE = "luna_voice_face";
const NONE = "(none)";
const MIN_W_LIB = 410;
const MIN_W_DLG = 420;
const MIN_FACE_H = 64;

const LIB_USE_PRIMARY = new Set(["voice_1", "voice_2", "ref_length"]);
const LIB_CAST_PRIMARY = new Set([
    "create_character", "create_project", "create_direction",
    "create_sample_text", "save_to_library",
]);
const LIB_DESIGN_PRIMARY = new Set([
    "create_character", "create_project", "design_language", "design_gender",
    "design_prompt", "create_sample_text", "save_to_library",
]);
const LIB_HIDDEN_INTERNAL = new Set(["mode", "extended_voice_id"]);
const LIB_SETTINGS = new Set([
    "create_voice", "create_tags", "create_common_direction", "overwrite_existing",
    "provider", "model", "library_folder",
]);

const DLG_SETTINGS = new Set(["provider", "model", "save_take", "take_name", "library_folder"]);
const DLG_STITCH_2 = new Set(["pause_ms", "voice_1_gain_db", "voice_2_gain_db"]);
const DLG_STITCH_4 = new Set(["voice_3_gain_db", "voice_4_gain_db"]);

const cacheByFolder = new Map();     // folder -> { library_dir, voices: [...], auth: {...} }
const catalogStateByNode = new WeakMap(); // node -> { lang, gender, pitch, q, data, loading, error }
const lastRun = new WeakMap();       // node -> last luna_voice.result payload

let activeAudio = null;
let activeBtn = null;

function stopPlayback() {
    if (activeAudio) {
        try { activeAudio.pause(); } catch { /* ignore */ }
        activeAudio = null;
    }
    if (activeBtn) {
        activeBtn.classList.remove("playing");
        activeBtn.textContent = activeBtn.dataset.idleLabel || "▶";
        activeBtn = null;
    }
}

function togglePlay(url, btn, idleLabel) {
    if (activeBtn === btn && activeAudio && !activeAudio.paused) {
        stopPlayback();
        return;
    }
    stopPlayback();
    const audio = new Audio(url);
    activeAudio = audio;
    activeBtn = btn;
    btn.dataset.idleLabel = idleLabel;
    btn.classList.add("playing");
    btn.textContent = "■ Stop";
    audio.onended = () => stopPlayback();
    audio.onerror = () => stopPlayback();
    audio.play().catch(() => stopPlayback());
}

const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;",
}[c]));

const widgetOf = (node, name) => node.widgets?.find((w) => w.name === name);
const isVue = () => !!window.LiteGraph?.vueNodesMode;

let _ctTimer = null;
function notifyGraphChanged() {
    clearTimeout(_ctTimer);
    _ctTimer = setTimeout(() => {
        try {
            const ct = app?.extensionManager?.workflow?.activeWorkflow?.changeTracker;
            if (typeof ct?.captureCanvasState === "function") ct.captureCanvasState();
            else ct?.checkState?.();
        } catch { /* ignore */ }
    }, 0);
}

function estimateCostLabel(text, model = "gemini-3.8-flash-tts", styleText = "") {
    const cleaned = String(text || "")
        .replace(/\[[^\]]+\]/g, " ")
        .replace(/^\s*[^:\n]{1,32}:\s*/gm, "")
        .trim();
    const words = cleaned ? cleaned.split(/\s+/).filter(Boolean).length : 0;
    if (!words) return "Est. $0";
    const sec = Math.max(1.0, words / 2.4);
    const styleWords = String(styleText || "").trim().split(/\s+/).filter(Boolean).length;
    const inTok = Math.round((words + styleWords) * 1.35) + 16;
    const outTok = Math.round(sec * 25);
    const promo = Date.now() < Date.UTC(2027, 0, 1);
    const isLite = String(model || "").toLowerCase().includes("lite");
    const inRate = promo ? 0.50 : 1.00;
    const outRate = promo ? (isLite ? 6.00 : 9.00) : (isLite ? 12.00 : 18.00);
    const cents = ((inTok / 1e6) * inRate + (outTok / 1e6) * outRate) * 100;
    const cStr = cents < 0.1 ? "<0.1¢" : `${cents.toFixed(1)}¢`;
    return `Est. ~${cStr} · ~${Math.round(sec)}s`;
}

function injectCSS() {
    if (document.getElementById("luna-voice-css")) return;
    const s = document.createElement("style");
    s.id = "luna-voice-css";
    s.textContent = `
.lvc-root{position:relative;width:100%;height:100%;min-height:${MIN_FACE_H}px;font-family:Inter,"Segoe UI",system-ui,sans-serif;color:${LUNA.text};font-size:11.5px;box-sizing:border-box}
.lvc-in{position:absolute;inset:0;display:flex;flex-direction:column;gap:6px;padding:6px 4px 8px;box-sizing:border-box}
.lvc-in>*{flex-shrink:0}
.lvc-bar{display:flex;gap:4px;align-items:center}
.lvc-pills{display:flex;gap:4px;flex:1;min-width:0}
.lvc-pill{flex:1;text-align:center;padding:4px 5px;border:1px solid ${LUNA.border};border-radius:6px;background:${LUNA.bg};color:${LUNA.muted};cursor:pointer;font-size:10.8px;font-weight:500;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;user-select:none}
.lvc-pill:hover{border-color:${LUNA.muted};color:${LUNA.text}}
.lvc-pill.on{border-color:${LUNA.accent};background:${LUNA.accentSoft};color:${LUNA.accent}}
.lvc-icon{width:24px;height:24px;flex:none;border-radius:6px;border:1px solid ${LUNA.border};background:${LUNA.bg};color:${LUNA.muted};cursor:pointer;font-size:12px;display:flex;align-items:center;justify-content:center;padding:0;user-select:none}
.lvc-icon:hover{border-color:${LUNA.accent};color:${LUNA.accent}}
.lvc-icon.on{border-color:${LUNA.accent};background:${LUNA.accentSoft};color:${LUNA.accent}}
.lvc-card{background:${LUNA.bg};border:1px solid ${LUNA.border};border-radius:${LUNA.radius}px;padding:7px 8px;display:flex;flex-direction:column;gap:4px}
.lvc-card.empty{opacity:.65;border-style:dashed}
.lvc-head{display:flex;align-items:center;gap:5px;flex-wrap:wrap}
.lvc-slot{font-size:10px;font-weight:700;padding:1px 5px;border-radius:4px;background:${LUNA.accent}24;color:${LUNA.accent}}
.lvc-name{font-weight:600;color:${LUNA.text};font-size:12px}
.lvc-tag{font-size:10px;padding:1px 5px;border-radius:4px;background:${LUNA.panel};border:1px solid ${LUNA.border};color:${LUNA.muted}}
.lvc-tag.voice{color:#9cc0e8;border-color:#5a8bc444}
.lvc-tag.wired{color:${LUNA.accent};border-color:${LUNA.accent}55;background:${LUNA.accentSoft}}
.lvc-tag.designed{color:#d2a8ff;border-color:#9e78d466;background:#9e78d41a}
.lvc-tag.save{color:#9fd09f;border-color:${LUNA.input}55;background:${LUNA.input}18}
.lvc-desc{font-size:10.5px;color:${LUNA.muted};line-height:1.35;display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden}
.lvc-playrow{display:flex;gap:5px;align-items:center;flex-wrap:wrap;margin-top:2px}
.lvc-play{padding:2px 8px;border-radius:5px;border:1px solid ${LUNA.border};background:${LUNA.panel};color:${LUNA.text};cursor:pointer;font-size:10.5px}
.lvc-play:hover{border-color:${LUNA.accent};color:${LUNA.accent}}
.lvc-play.playing{border-color:${LUNA.accent};background:${LUNA.accentSoft};color:${LUNA.accent}}
.lvc-budget{display:flex;align-items:center;gap:6px;padding:5px 8px;border-radius:6px;background:${LUNA.bg};border:1px solid ${LUNA.border};font-size:10.5px;color:${LUNA.muted};flex-wrap:wrap}
.lvc-budget.ok{border-color:${LUNA.input}55;color:#9fd09f}
.lvc-budget.warn{border-color:${LUNA.danger}88;color:#f0a49a;background:${LUNA.danger}18}
.lvc-budget .sp{flex:1}
.lvc-hint{font-size:10.5px;color:${LUNA.muted};background:${LUNA.bg};border:1px solid ${LUNA.border};border-radius:6px;padding:5px 8px;line-height:1.4}
.lvc-hint b{color:${LUNA.accent};font-weight:600}
.lvc-browser{background:${LUNA.bg};border:1px solid ${LUNA.border};border-radius:${LUNA.radius}px;padding:6px;display:flex;flex-direction:column;gap:5px}
.lvc-filters{display:flex;gap:4px;align-items:center;flex-wrap:wrap}
.lvc-inp,.lvc-sel{background:${LUNA.panel};color:${LUNA.text};border:1px solid ${LUNA.border};border-radius:5px;padding:3px 6px;font-size:10.5px;font-family:inherit;outline:none;box-sizing:border-box}
.lvc-inp{flex:1.4;min-width:95px}
.lvc-sel{flex:0.8;min-width:62px;max-width:92px}
.lvc-inp:focus,.lvc-sel:focus{border-color:${LUNA.accent}}
.lvc-list{max-height:164px;overflow-y:auto;display:flex;flex-direction:column;gap:3px;padding-right:2px}
.lvc-row{padding:5px 7px;border-radius:5px;border:1px solid transparent;background:${LUNA.panel};cursor:pointer;display:flex;flex-direction:column;gap:2px}
.lvc-row:hover{border-color:${LUNA.muted}}
.lvc-row.on{border-color:${LUNA.accent};background:${LUNA.accentSoft}}
.lvc-row-top{display:flex;align-items:center;gap:4px;flex-wrap:wrap}
.lvc-row-name{font-weight:600;color:${LUNA.text};font-size:11px}
.lvc-row-desc{font-size:10px;color:${LUNA.muted};white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.lvc-bfoot{display:flex;align-items:center;gap:6px;font-size:10px;color:${LUNA.muted}}
.lvc-bfoot .sp{flex:1}
`;
    document.head.appendChild(s);
}

function hideWidget(w) {
    if (!w || w.__lvcHidden) return;
    w.__lvcOrig = { computeSize: w.computeSize, hidden: w.hidden, optHidden: w.options?.hidden };
    w.computeSize = () => [0, -4];
    w.hidden = true;
    if (w.options) w.options.hidden = true;
    const el = w.element || w.inputEl;
    if (el) el.style.display = "none";
    w.__lvcHidden = true;
}

function showWidget(w) {
    if (!w || !w.__lvcHidden) return;
    const o = w.__lvcOrig;
    w.computeSize = o.computeSize;
    w.hidden = o.hidden;
    if (w.options) w.options.hidden = o.optHidden;
    const el = w.element || w.inputEl;
    if (el) el.style.display = "";
    w.__lvcHidden = false;
}

function guardHiddenSockets(node) {
    for (const inp of node.inputs || []) {
        if (!inp?.widget) continue;
        const w = widgetOf(node, inp.widget.name ?? inp.name);
        if (inp.link == null && w?.__lvcHidden) inp.isValidTarget = () => false;
        else if (Object.prototype.hasOwnProperty.call(inp, "isValidTarget")) delete inp.isValidTarget;
    }
}

function notifyVue(node) {
    if (!isVue() || !node.widgets?.length) return;
    const snap = [...node.widgets];
    node.widgets = [];
    node.widgets = snap;
}

function setWidgetValue(node, name, value) {
    const w = widgetOf(node, name);
    if (!w || w.value === value) return;
    w.value = value;
    w.callback?.(value, app.canvas, node, [0, 0], null);
    notifyGraphChanged();
}

function fitFace(node, { shrink = false } = {}) {
    const root = node._lvcRoot;
    const inner = node._lvcInner;
    if (!root || !inner || node.flags?.collapsed) return;
    const last = inner.lastElementChild;
    if (!last || !last.offsetHeight) return;
    const pad = parseFloat(getComputedStyle(inner).paddingBottom) || 8;
    const need = Math.max(MIN_FACE_H, Math.ceil(last.offsetTop + last.offsetHeight + pad + 6));
    const changed = need !== node._lvcNeed;
    if (changed) {
        node._lvcNeed = need;
        root.style.minHeight = `${need}px`;
    }
    if (!isVue()) {
        const minW = node.type === LIB_NODE ? MIN_W_LIB : MIN_W_DLG;
        const want = node.computeSize()[1] + 6;
        const w = Math.max(node.size[0], minW);
        const h = shrink ? want : Math.max(node.size[1], want);
        if (w !== node.size[0] || h !== node.size[1] || changed) {
            node.setSize([w, h]);
            node.setDirtyCanvas?.(true, true);
        }
    } else if (changed) {
        node.setDirtyCanvas?.(true, true);
    }
}

function scheduleFit(node, opts = {}) {
    requestAnimationFrame(() => {
        fitFace(node, opts);
        requestAnimationFrame(() => fitFace(node, opts));
    });
}

async function fetchLibrary(folder = "", force = false) {
    const key = String(folder || "").trim();
    if (!force && cacheByFolder.has(key)) return cacheByFolder.get(key);
    try {
        const q = key ? "?folder=" + encodeURIComponent(key) : "";
        const res = await api.fetchApi("/luna_voice/library" + q);
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        const data = await res.json();
        cacheByFolder.set(key, data);
        return data;
    } catch (e) {
        console.warn("[Luna-Voice] library fetch failed:", e);
        return { library_dir: key, voices: [], auth: {} };
    }
}

async function fetchCatalog(node, { refresh = false } = {}) {
    let st = catalogStateByNode.get(node);
    if (!st) {
        st = { lang: "en-US", gender: "all", pitch: "all", q: "", data: null, loading: false, error: "" };
        catalogStateByNode.set(node, st);
    }
    const folder = String(widgetOf(node, "library_folder")?.value || "").trim();
    const provider = String(widgetOf(node, "provider")?.value || "Gemini (Vertex)").trim();
    const p = new URLSearchParams({
        provider,
        lang: st.lang || "all",
        gender: st.gender || "all",
        pitch: st.pitch || "all",
        q: st.q || "",
        limit: "80",
    });
    if (folder) p.set("folder", folder);
    if (refresh) p.set("refresh", "1");
    st.loading = true;
    st.error = "";
    try {
        const res = await api.fetchApi("/luna_voice/catalog?" + p.toString());
        const data = await res.json();
        if (!res.ok) throw new Error(data.error || `HTTP ${res.status}`);
        st.data = data;
    } catch (e) {
        st.error = String(e?.message || e);
    } finally {
        st.loading = false;
    }
    return st;
}

function syncComboOptions(node, widgetNames, voices) {
    const labels = [NONE, ...voices.map((v) => v.label)];
    for (const name of widgetNames) {
        const w = widgetOf(node, name);
        if (!w || !w.options) continue;
        w.options.values = labels;
        if (w.value && !labels.includes(w.value)) {
            w.options.values = [w.value, ...labels];
        }
    }
}

function findVoice(voices, sel) {
    if (!sel || sel === NONE) return null;
    return voices.find((v) => v.label === sel || v.id === sel || v.character === sel) || null;
}

function audioUrl(folder, cardId, kind) {
    const p = new URLSearchParams({ id: cardId, kind });
    if (folder) p.set("folder", folder);
    return "/luna_voice/audio?" + p.toString();
}

function previewUrl(file) {
    return "/luna_voice/preview?" + new URLSearchParams({ file }).toString();
}

function stopDomEvents(root) {
    for (const ev of ["keydown", "keyup", "keypress"]) {
        root.addEventListener(ev, (e) => e.stopPropagation());
    }
    root.addEventListener("pointerdown", (e) => {
        if (e.target.closest("button, input, select, .lvc-pill, .lvc-icon, .lvc-row, .lvc-list")) {
            e.stopPropagation();
        }
    });
    root.addEventListener("wheel", (e) => {
        const list = e.target.closest(".lvc-list");
        if (list && list.scrollHeight > list.clientHeight) e.stopPropagation();
    }, { passive: true });
}

function wiredSource(node, inputName) {
    const inp = (node.inputs || []).find((i) => i.name === inputName);
    if (!inp || inp.link == null) return null;
    const g = node.graph || app.graph;
    const link = g?.getLink?.(inp.link) ?? g?.links?.[inp.link] ?? g?._links?.get?.(inp.link);
    if (!link) return { wired: true, label: "" };
    const src = g?.getNodeById?.(link.origin_id);
    if (!src || src.type !== LIB_NODE) return { wired: true, label: "" };
    const mode = String(widgetOf(src, "mode")?.value || "Use Saved Voice");
    if ((mode === "Create & Save Voice" || mode === "Design & Save Voice") && link.origin_slot === 0) {
        const ch = String(widgetOf(src, "create_character")?.value || "").trim();
        const v = mode === "Design & Save Voice"
            ? `Designed (${widgetOf(src, "design_language")?.value || "en-US"})`
            : String(widgetOf(src, "extended_voice_id")?.value || widgetOf(src, "create_voice")?.value || "").trim();
        return { wired: true, label: "", character: ch || "New voice", voice: v, voice_source: mode === "Design & Save Voice" ? "designed" : "extended" };
    }
    const selWidget = link.origin_slot === 1 ? "voice_2" : "voice_1";
    const sel = String(widgetOf(src, selWidget)?.value || "");
    const folder = String(widgetOf(src, "library_folder")?.value || "").trim();
    return { wired: true, label: sel, folder };
}

/* ----------------------------------------------------- Luna-VoiceLibrary */

function applyLibraryVisibility(node, { shrink = false } = {}) {
    const mode = String(widgetOf(node, "mode")?.value || "Use Saved Voice");
    const isCast = mode === "Create & Save Voice";
    const isDesign = mode === "Design & Save Voice";
    const showSettings = !!node.properties?.lunaVoiceSettings;
    const foldedByChevron = !!node.properties?.lunaSettingsCollapsed;

    for (const w of node.widgets || []) {
        if (w.name === FACE) continue;
        if (foldedByChevron) continue;
        if (LIB_HIDDEN_INTERNAL.has(w.name)) { hideWidget(w); continue; }
        if (LIB_USE_PRIMARY.has(w.name)) {
            ((!isCast && !isDesign) ? showWidget(w) : hideWidget(w));
        } else if (isCast && LIB_CAST_PRIMARY.has(w.name)) {
            showWidget(w);
        } else if (isDesign && LIB_DESIGN_PRIMARY.has(w.name)) {
            showWidget(w);
        } else if (LIB_CAST_PRIMARY.has(w.name) || LIB_DESIGN_PRIMARY.has(w.name)) {
            // create_direction is in CAST_PRIMARY; in Design mode tuck it behind settings.
            if (isDesign && w.name === "create_direction") {
                (showSettings ? showWidget(w) : hideWidget(w));
            } else {
                hideWidget(w);
            }
        } else if (LIB_SETTINGS.has(w.name)) {
            const relevant = isCast || isDesign || w.name === "library_folder";
            const hideCreateVoiceInDesign = isDesign && w.name === "create_voice";
            ((showSettings && relevant && !hideCreateVoiceInDesign) ? showWidget(w) : hideWidget(w));
        }
    }
    guardHiddenSockets(node);
    notifyVue(node);
    scheduleFit(node, { shrink });
}

function renderVoiceCardHTML(slotLabel, card, folder, preferKind, extraTag = "") {
    if (!card) {
        return `<div class="lvc-card empty"><div class="lvc-head"><span class="lvc-slot">${esc(slotLabel)}</span>` +
            `<span class="lvc-name">None selected</span></div></div>`;
    }
    const fullDur = card.full_s != null ? `${Number(card.full_s).toFixed(1)}s` : "";
    const shortDur = card.trim_5s_s != null ? `${Number(card.trim_5s_s).toFixed(1)}s` : "";
    const playBtns = [];
    if (card.has_full) {
        const mark = preferKind === "full" ? " · active" : "";
        playBtns.push(`<button class="lvc-play" data-url="${esc(audioUrl(folder, card.id, "full"))}" data-lbl="▶ Full ${esc(fullDur)}">▶ Full ${esc(fullDur)}${mark}</button>`);
    }
    if (card.has_5s) {
        const mark = preferKind === "trim_5s" ? " · active" : "";
        playBtns.push(`<button class="lvc-play" data-url="${esc(audioUrl(folder, card.id, "trim_5s"))}" data-lbl="▶ 5s ${esc(shortDur)}">▶ 5s ${esc(shortDur)}${mark}</button>`);
    }
    const dir = card.character_direction ? `<div class="lvc-desc">${esc(card.character_direction)}</div>` : "";
    const srcTag = card.voice_source === "designed"
        ? `<span class="lvc-tag designed">designed</span>`
        : (card.voice_source === "extended" ? `<span class="lvc-tag">extended</span>` : "");
    const extra = extraTag ? `<span class="lvc-tag wired">${esc(extraTag)}</span>` : "";
    return `<div class="lvc-card">` +
        `<div class="lvc-head"><span class="lvc-slot">${esc(slotLabel)}</span>` +
        `<span class="lvc-name">${esc(card.character)}</span>` +
        `<span class="lvc-tag voice">${esc(card.voice)}</span>` +
        `<span class="lvc-tag">${esc(card.project || "General")}</span>${srcTag}${extra}</div>` +
        `${dir}${playBtns.length ? `<div class="lvc-playrow">${playBtns.join("")}</div>` : ""}</div>`;
}

function renderCatalogBrowserHTML(node, st) {
    const selectedId = String(widgetOf(node, "extended_voice_id")?.value || widgetOf(node, "create_voice")?.value || "Gacrux").trim();
    const data = st?.data;
    const facets = data?.facets || { languages: ["en-US", "en-GB"], genders: ["female", "male", "neutral"], pitches: ["low", "medium", "high"] };
    const langs = ["all", ...(facets.languages || [])];
    const genders = ["all", ...(facets.genders || ["female", "male", "neutral"])];
    const pitches = ["all", ...(facets.pitches || ["low", "medium", "high"])];

    const optHTML = (vals, cur, allLbl) => vals.map((v) =>
        `<option value="${esc(v)}" ${String(cur || "all").toLowerCase() === String(v).toLowerCase() ? "selected" : ""}>${esc(v === "all" ? allLbl : v)}</option>`
    ).join("");

    let rowsHTML = "";
    if (st?.loading && !data) {
        rowsHTML = `<div class="lvc-row-desc" style="padding:8px 4px">Loading voice catalog…</div>`;
    } else if (st?.error) {
        rowsHTML = `<div class="lvc-row-desc" style="padding:6px 4px;color:#f0a49a">${esc(st.error)}</div>`;
    } else if (!data?.voices?.length) {
        rowsHTML = `<div class="lvc-row-desc" style="padding:8px 4px">No matching voices. Try changing filters or search.</div>`;
    } else {
        rowsHTML = data.voices.map((v) => {
            const on = selectedId.toLowerCase() === String(v.id || "").toLowerCase();
            const isPrompted = v.type === "prompted";
            return `<div class="lvc-row ${on ? "on" : ""}" data-vid="${esc(v.id)}" data-vname="${esc(v.display_name || v.id)}">` +
                `<div class="lvc-row-top">` +
                `<span class="lvc-row-name">${esc(v.display_name || v.id)}</span>` +
                (v.language_code ? `<span class="lvc-tag voice">${esc(v.language_code)}</span>` : "") +
                (v.gender ? `<span class="lvc-tag">${esc(v.gender)}</span>` : "") +
                (v.pitch ? `<span class="lvc-tag">${esc(v.pitch)}</span>` : "") +
                (v.accent ? `<span class="lvc-tag">${esc(v.accent)}</span>` : "") +
                (isPrompted ? `<span class="lvc-tag designed">custom</span>` : "") +
                `</div>` +
                (v.description ? `<div class="lvc-row-desc" title="${esc(v.description)}">${esc(v.description)}</div>` : "") +
                `</div>`;
        }).join("");
    }

    const totalTxt = data ? `${data.filtered} / ${data.total} voices` : "Catalog";
    const noticeHTML = data?.notice ? `<div class="lvc-row-desc" style="color:${LUNA.accent};white-space:normal">${esc(data.notice)}</div>` : "";

    return `<div class="lvc-browser">` +
        `<div class="lvc-filters">` +
        `<input class="lvc-inp" data-flt="q" type="text" placeholder="Search accent, timbre, name…" value="${esc(st?.q || "")}" />` +
        `<select class="lvc-sel" data-flt="lang" title="Language / Accent">${optHTML(langs, st?.lang || "en-US", "All langs")}</select>` +
        `<select class="lvc-sel" data-flt="gender" title="Gender">${optHTML(genders, st?.gender || "all", "Gender")}</select>` +
        `<select class="lvc-sel" data-flt="pitch" title="Pitch">${optHTML(pitches, st?.pitch || "all", "Pitch")}</select>` +
        `</div>` +
        `<div class="lvc-list">${rowsHTML}</div>` +
        `${noticeHTML}` +
        `<div class="lvc-bfoot"><span>Selected: <b style="color:${LUNA.accent}">${esc(selectedId)}</b></span><span class="sp"></span><span>${esc(totalTxt)}</span></div>` +
        `</div>`;
}

async function renderLibraryFace(node, { forceFetch = false, refreshCatalog = false, shrink = false } = {}) {
    const inner = node._lvcInner;
    if (!inner) return;
    const folder = String(widgetOf(node, "library_folder")?.value || "").trim();
    const data = await fetchLibrary(folder, forceFetch);
    const voices = data.voices || [];
    syncComboOptions(node, ["voice_1", "voice_2"], voices);

    const mode = String(widgetOf(node, "mode")?.value || "Use Saved Voice");
    const isCast = mode === "Create & Save Voice";
    const isDesign = mode === "Design & Save Voice";
    const showSettings = !!node.properties?.lunaVoiceSettings;
    const refLen = String(widgetOf(node, "ref_length")?.value || "auto (full solo / 5s duo)");
    const c1 = findVoice(voices, widgetOf(node, "voice_1")?.value);
    const c2 = findVoice(voices, widgetOf(node, "voice_2")?.value);
    const prefer = refLen === "full" ? "full" : (refLen === "5s_trim" ? "trim_5s" : (c2 ? "trim_5s" : "full"));

    let catState = catalogStateByNode.get(node);
    if (isCast && (!catState?.data || refreshCatalog)) {
        catState = await fetchCatalog(node, { refresh: refreshCatalog });
    }

    let bodyHTML = "";
    if (!isCast && !isDesign) {
        bodyHTML += renderVoiceCardHTML("S1", c1, folder, prefer);
        if (c2) bodyHTML += renderVoiceCardHTML("S2", c2, folder, prefer);
        if (c1) {
            const d1 = Number((prefer === "trim_5s" && c1.trim_5s_s != null ? c1.trim_5s_s : c1.full_s) || 0);
            const d2 = c2 ? Number((prefer === "trim_5s" && c2.trim_5s_s != null ? c2.trim_5s_s : c2.full_s) || 0) : 0;
            const total = d1 + d2;
            const ok = total <= 15.0;
            bodyHTML += `<div class="lvc-budget ${ok ? "ok" : "warn"}">` +
                `<span>H3 ref_audio · ${total.toFixed(2)}s / 15s</span><span class="sp"></span>` +
                `<span>${ok ? "Ready" : "Over 15s — use 5s_trim"}</span></div>`;
        } else {
            bodyHTML += `<div class="lvc-hint"><b>Voice Library (${voices.length} saved):</b> Choose a character above, cast from <b>Cast (2,150)</b>, or build one in <b>Design Custom</b>.</div>`;
        }
    } else if (isCast) {
        const saving = !!widgetOf(node, "save_to_library")?.value;
        const prov = String(widgetOf(node, "provider")?.value || "Gemini (Vertex)");
        const mdl = String(widgetOf(node, "model")?.value || "gemini-3.8-flash-tts");
        const sampleTxt = String(widgetOf(node, "create_sample_text")?.value || "");
        const dirTxt = String(widgetOf(node, "create_direction")?.value || "");
        const est = estimateCostLabel(sampleTxt, mdl, dirTxt);
        bodyHTML += renderCatalogBrowserHTML(node, catState);
        bodyHTML += `<div class="lvc-budget ${saving ? "ok" : ""}">` +
            `<span>${esc(est)} · ${esc(prov)}</span><span class="sp"></span>` +
            `<span>${saving ? "Will save" : "Audition only"}</span></div>`;
    } else {
        const saving = !!widgetOf(node, "save_to_library")?.value;
        const prov = String(widgetOf(node, "provider")?.value || "Gemini (Vertex)");
        const mdl = String(widgetOf(node, "model")?.value || "gemini-3.8-flash-tts");
        const dLang = String(widgetOf(node, "design_language")?.value || "en-US");
        const dGen = String(widgetOf(node, "design_gender")?.value || "female");
        const sampleTxt = String(widgetOf(node, "create_sample_text")?.value || "");
        const est = saving && sampleTxt ? estimateCostLabel(sampleTxt, mdl) : "Design ~0.3¢";
        bodyHTML += `<div class="lvc-hint"><b>Voice Design:</b> Describe permanent traits (age, texture, warmth, accent). Run to listen, then turn on <b>save_to_library</b> and run again: it keeps the voice you heard, as a persistent <b>voice_...</b> ID in your project (up to 200) + clean WAV refs on disk.</div>`;
        bodyHTML += `<div class="lvc-budget ${saving ? "ok" : ""}">` +
            `<span><b>${esc(dLang)} · ${esc(dGen)}</b> · ${esc(est)} · ${esc(prov)}</span><span class="sp"></span>` +
            `<span>${saving ? "Will save" : "Audition only"}</span></div>`;
    }

    if (isCast || isDesign) {
        const run = lastRun.get(node);
        if (run?.preview_full) {
            const fDur = run.full_s != null ? `${Number(run.full_s).toFixed(1)}s` : "";
            const sDur = run.trim_5s_s != null ? `${Number(run.trim_5s_s).toFixed(1)}s` : "";
            bodyHTML += `<div class="lvc-card"><div class="lvc-head"><span class="lvc-slot">LAST</span>` +
                `<span class="lvc-name">${esc(run.label || run.card_id)}</span>` +
                (run.voice_id ? `<span class="lvc-tag designed">${esc(run.voice_id.slice(0, 18))}</span>` : "") +
                `<span class="lvc-tag">${run.action === "saved" ? "Saved" : "Audition"}</span></div>` +
                `<div class="lvc-playrow">` +
                `<button class="lvc-play" data-url="${esc(previewUrl(run.preview_full))}" data-lbl="▶ Full ${esc(fDur)}">▶ Full ${esc(fDur)}</button>` +
                (run.preview_5s ? `<button class="lvc-play" data-url="${esc(previewUrl(run.preview_5s))}" data-lbl="▶ 5s ${esc(sDur)}">▶ 5s ${esc(sDur)}</button>` : "") +
                `</div></div>`;
        }
    }

    const activeSearch = document.activeElement?.dataset?.flt === "q" && inner.contains(document.activeElement);
    const caretPos = activeSearch ? document.activeElement.selectionStart : null;

    inner.innerHTML =
        `<div class="lvc-bar">` +
        `<div class="lvc-pills">` +
        `<div class="lvc-pill ${!isCast && !isDesign ? "on" : ""}" data-mode="Use Saved Voice">Use Saved ($0)</div>` +
        `<div class="lvc-pill ${isCast ? "on" : ""}" data-mode="Create & Save Voice">Cast (2,150)</div>` +
        `<div class="lvc-pill ${isDesign ? "on" : ""}" data-mode="Design & Save Voice">Design Custom</div>` +
        `</div>` +
        `<button class="lvc-icon ${showSettings ? "on" : ""}" data-act="settings" title="Toggle extra settings (provider, model, classic voice, library folder)">⚙</button>` +
        `<button class="lvc-icon" data-act="refresh" title="Refresh Voice Library & 2,150-voice catalog">↻</button>` +
        `</div>${bodyHTML}`;

    inner.querySelectorAll(".lvc-pill[data-mode]").forEach((el) => {
        el.onclick = () => {
            setWidgetValue(node, "mode", el.dataset.mode);
            applyLibraryVisibility(node, { shrink: true });
            renderLibraryFace(node, { shrink: true });
        };
    });
    const setBtn = inner.querySelector('[data-act="settings"]');
    if (setBtn) {
        setBtn.onclick = () => {
            node.properties = node.properties || {};
            node.properties.lunaVoiceSettings = !node.properties.lunaVoiceSettings;
            applyLibraryVisibility(node, { shrink: true });
            renderLibraryFace(node, { shrink: true });
        };
    }
    const refBtn = inner.querySelector('[data-act="refresh"]');
    if (refBtn) refBtn.onclick = () => refreshAllVoiceNodes(true, true);
    inner.querySelectorAll(".lvc-play[data-url]").forEach((btn) => {
        btn.onclick = () => togglePlay(btn.dataset.url, btn, btn.dataset.lbl || "▶");
    });

    // Wire in-node catalog browser controls
    if (isCast) {
        const qInp = inner.querySelector('[data-flt="q"]');
        if (qInp) {
            if (activeSearch) {
                qInp.focus();
                if (caretPos != null) {
                    try { qInp.setSelectionRange(caretPos, caretPos); } catch { /* ignore */ }
                }
            }
            let debounce = null;
            qInp.oninput = () => {
                const st = catalogStateByNode.get(node) || { lang: "en-US", gender: "all", pitch: "all", q: "" };
                st.q = qInp.value;
                catalogStateByNode.set(node, st);
                clearTimeout(debounce);
                debounce = setTimeout(async () => {
                    await fetchCatalog(node, { refresh: false });
                    renderLibraryFace(node, { shrink: false });
                }, 160);
            };
        }
        for (const key of ["lang", "gender", "pitch"]) {
            const sel = inner.querySelector(`[data-flt="${key}"]`);
            if (!sel) continue;
            sel.onchange = async () => {
                const st = catalogStateByNode.get(node) || { lang: "en-US", gender: "all", pitch: "all", q: "" };
                st[key] = sel.value;
                catalogStateByNode.set(node, st);
                await fetchCatalog(node, { refresh: false });
                renderLibraryFace(node, { shrink: false });
            };
        }
        inner.querySelectorAll(".lvc-row[data-vid]").forEach((row) => {
            row.onclick = () => {
                const vid = row.dataset.vid;
                setWidgetValue(node, "extended_voice_id", vid);
                renderLibraryFace(node, { shrink: false });
                for (const other of app.graph?._nodes || []) {
                    if (other.type === DLG_NODE) renderDialogueFace(other);
                }
            };
        });
    }

    scheduleFit(node, { shrink });
}

/* ----------------------------------------------------- Luna-VoiceDialogue */

function applyDialogueVisibility(node, { shrink = false } = {}) {
    const mode = String(widgetOf(node, "mode")?.value || "1 Character");
    const isOne = mode === "1 Character";
    const isStitch2 = mode === "2 Characters (Per-Line Stitch)";
    const isStitch4 = mode === "3-4 Characters (Per-Line Stitch)";
    const isAnyStitch = isStitch2 || isStitch4;
    const showSettings = !!node.properties?.lunaVoiceSettings;
    const foldedByChevron = !!node.properties?.lunaSettingsCollapsed;
    const wired = [
        !!wiredSource(node, "voice_1"),
        !!wiredSource(node, "voice_2"),
        !!wiredSource(node, "voice_3"),
        !!wiredSource(node, "voice_4"),
    ];

    for (const w of node.widgets || []) {
        if (w.name === FACE) continue;
        if (foldedByChevron) continue;
        if (w.name === "mode") { hideWidget(w); continue; }
        if (w.name === "voice_1_select") {
            (wired[0] ? hideWidget(w) : showWidget(w));
        } else if (w.name === "voice_2_select") {
            ((!isOne && !wired[1]) ? showWidget(w) : hideWidget(w));
        } else if (w.name === "voice_3_select") {
            ((isStitch4 && !wired[2]) ? showWidget(w) : hideWidget(w));
        } else if (w.name === "voice_4_select") {
            ((isStitch4 && !wired[3]) ? showWidget(w) : hideWidget(w));
        } else if (DLG_STITCH_2.has(w.name)) {
            (isAnyStitch ? showWidget(w) : hideWidget(w));
        } else if (DLG_STITCH_4.has(w.name)) {
            (isStitch4 ? showWidget(w) : hideWidget(w));
        } else if (DLG_SETTINGS.has(w.name)) {
            (showSettings ? showWidget(w) : hideWidget(w));
        }
    }
    guardHiddenSockets(node);
    notifyVue(node);
    scheduleFit(node, { shrink });
}

async function renderDialogueFace(node, { forceFetch = false, shrink = false } = {}) {
    const inner = node._lvcInner;
    if (!inner) return;
    const folder = String(widgetOf(node, "library_folder")?.value || "").trim();
    const data = await fetchLibrary(folder, forceFetch);
    const voices = data.voices || [];
    syncComboOptions(node, ["voice_1_select", "voice_2_select", "voice_3_select", "voice_4_select"], voices);

    const mode = String(widgetOf(node, "mode")?.value || "1 Character");
    const isOne = mode === "1 Character";
    const isEnsemble = mode === "3-4 Characters (Per-Line Stitch)";
    const showSettings = !!node.properties?.lunaVoiceSettings;

    const cardFor = async (inputName, selectName) => {
        const wiredInfo = wiredSource(node, inputName);
        if (wiredInfo) {
            if (wiredInfo.label) {
                const srcData = wiredInfo.folder !== folder ? await fetchLibrary(wiredInfo.folder || "", false) : data;
                const found = findVoice(srcData.voices || [], wiredInfo.label);
                if (found) return { card: found, folder: wiredInfo.folder || "", wired: true };
            }
            if (wiredInfo.character) {
                return {
                    card: {
                        character: wiredInfo.character,
                        voice: wiredInfo.voice,
                        voice_source: wiredInfo.voice_source || "prebuilt",
                        project: "New",
                        has_full: false,
                        has_5s: false,
                    },
                    folder: "",
                    wired: true,
                };
            }
            return { card: null, folder: "", wired: true };
        }
        return { card: findVoice(voices, widgetOf(node, selectName)?.value), folder, wired: false };
    };

    const slotsNeeded = isOne ? 1 : (isEnsemble ? 4 : 2);
    const slots = [];
    for (let i = 1; i <= slotsNeeded; i++) {
        slots.push({ idx: i, ...(await cardFor(`voice_${i}`, `voice_${i}_select`)) });
    }

    let bodyHTML = "";
    for (const s of slots) {
        // In 3-4 char mode, hide empty S4 card if unassigned so 3-speaker scenes stay compact.
        if (s.idx === 4 && !s.card && !s.wired) continue;
        if (s.wired && !s.card) {
            bodyHTML += `<div class="lvc-card"><div class="lvc-head"><span class="lvc-slot">S${s.idx}</span>` +
                `<span class="lvc-name">Wired voice card</span><span class="lvc-tag wired">wired</span></div></div>`;
        } else {
            bodyHTML += renderVoiceCardHTML(`S${s.idx}`, s.card, s.folder, "", s.wired ? "wired" : "");
        }
    }

    if (!isOne) {
        const prefixHint = isEnsemble ? "<b>S1:</b>–<b>S4:</b>" : "<b>S1:</b> / <b>S2:</b>";
        bodyHTML += `<div class="lvc-hint"><b>Script:</b> Start each turn with ${prefixHint} or character names. Optional <b>[acting note]</b> sets style without being spoken.</div>`;
    }

    const prov = String(widgetOf(node, "provider")?.value || "Gemini (Vertex)");
    const mdl = String(widgetOf(node, "model")?.value || "gemini-3.8-flash-tts");
    const saving = !!widgetOf(node, "save_take")?.value;
    const scriptTxt = String(widgetOf(node, "script")?.value || "");
    const sceneTxt = String(widgetOf(node, "scene_direction")?.value || "");
    const est = estimateCostLabel(scriptTxt, mdl, sceneTxt);

    const run = lastRun.get(node);
    if (run?.preview_take) {
        const dur = run.duration_s != null ? `${Number(run.duration_s).toFixed(2)}s` : "";
        bodyHTML += `<div class="lvc-budget ok">` +
            `<span>Last take · ${esc(dur)} (${run.turns || 1} turn${run.turns === 1 ? "" : "s"}) · ${run.recorded === 0 ? "same recordings, $0" : esc(est)}</span>` +
            `<span class="sp"></span>` +
            `<button class="lvc-play" data-url="${esc(previewUrl(run.preview_take))}" data-lbl="▶ Play Take">▶ Play Take</button>` +
            `</div>`;
    } else {
        bodyHTML += `<div class="lvc-budget">` +
            `<span>${esc(est)} · ${esc(prov)} · ${esc(mdl.replace("gemini-", ""))}</span><span class="sp"></span>` +
            (saving ? `<span class="lvc-tag save">Save ON</span>` : `<span>Preview only</span>`) +
            `</div>`;
    }

    inner.innerHTML =
        `<div class="lvc-bar">` +
        `<div class="lvc-pills">` +
        `<div class="lvc-pill ${mode === "1 Character" ? "on" : ""}" data-mode="1 Character">1 Char</div>` +
        `<div class="lvc-pill ${mode === "2 Characters (Per-Line Stitch)" ? "on" : ""}" data-mode="2 Characters (Per-Line Stitch)">2 · Stitch</div>` +
        `<div class="lvc-pill ${mode === "2 Characters (Native Multi-Speaker)" ? "on" : ""}" data-mode="2 Characters (Native Multi-Speaker)">2 · Multi</div>` +
        `<div class="lvc-pill ${mode === "3-4 Characters (Per-Line Stitch)" ? "on" : ""}" data-mode="3-4 Characters (Per-Line Stitch)">3–4 · Stitch</div>` +
        `</div>` +
        `<button class="lvc-icon ${showSettings ? "on" : ""}" data-act="settings" title="Toggle settings (provider, model, save take, library folder)">⚙</button>` +
        `<button class="lvc-icon" data-act="refresh" title="Refresh Voice Library from disk">↻</button>` +
        `</div>${bodyHTML}`;

    inner.querySelectorAll(".lvc-pill[data-mode]").forEach((el) => {
        el.onclick = () => {
            setWidgetValue(node, "mode", el.dataset.mode);
            applyDialogueVisibility(node, { shrink: true });
            renderDialogueFace(node, { shrink: true });
        };
    });
    const setBtn = inner.querySelector('[data-act="settings"]');
    if (setBtn) {
        setBtn.onclick = () => {
            node.properties = node.properties || {};
            node.properties.lunaVoiceSettings = !node.properties.lunaVoiceSettings;
            applyDialogueVisibility(node, { shrink: true });
            renderDialogueFace(node, { shrink: true });
        };
    }
    const refBtn = inner.querySelector('[data-act="refresh"]');
    if (refBtn) refBtn.onclick = () => refreshAllVoiceNodes(true, false);
    inner.querySelectorAll(".lvc-play[data-url]").forEach((btn) => {
        btn.onclick = () => togglePlay(btn.dataset.url, btn, btn.dataset.lbl || "▶");
    });

    scheduleFit(node, { shrink });
}

function refreshAllVoiceNodes(forceFetch = false, refreshCatalog = false) {
    for (const n of app.graph?._nodes || []) {
        if (n.type === LIB_NODE) renderLibraryFace(n, { forceFetch, refreshCatalog });
        else if (n.type === DLG_NODE) renderDialogueFace(n, { forceFetch });
    }
}

function attachFace(node, kind) {
    if (node._lvcRoot) return;
    injectCSS();

    const root = document.createElement("div");
    root.className = "lvc-root";
    const inner = document.createElement("div");
    inner.className = "lvc-in";
    root.appendChild(inner);
    stopDomEvents(root);

    node._lvcRoot = root;
    node._lvcInner = inner;
    node._lvcNeed = MIN_FACE_H;

    const faceH = () => node._lvcNeed || MIN_FACE_H;
    const w = node.addDOMWidget(FACE, FACE, root, {
        serialize: false,
        hideOnZoom: false,
        getMinHeight: faceH,
    });
    w.serialize = false;
    w.serializeValue = () => undefined;
    w.computeSize = (width) => [width, faceH()];
    w.computeLayoutSize = () => ({ minHeight: faceH(), minWidth: 1 });
    try {
        Object.defineProperty(w.options, "canvasOnly", {
            configurable: true, enumerable: true, get: () => !window.LiteGraph?.vueNodesMode,
        });
    } catch { w.options.canvasOnly = !isVue(); }

    if (typeof ResizeObserver !== "undefined") {
        const ro = new ResizeObserver(() => fitFace(node));
        ro.observe(inner);
        node._lvcRO = ro;
        const onRem = node.onRemoved;
        node.onRemoved = function () {
            try { this._lvcRO?.disconnect(); } catch { /* ignore */ }
            return onRem?.apply(this, arguments);
        };
    }

    const watchNames = kind === "library"
        ? [
            "mode", "voice_1", "voice_2", "ref_length", "create_voice", "extended_voice_id",
            "design_language", "design_gender", "save_to_library", "provider", "model", "library_folder",
        ]
        : [
            "mode", "voice_1_select", "voice_2_select", "voice_3_select", "voice_4_select",
            "provider", "model", "save_take", "library_folder",
        ];

    for (const name of watchNames) {
        const target = widgetOf(node, name);
        if (!target) continue;
        const orig = target.callback;
        target.callback = function () {
            const r = orig?.apply(this, arguments);
            if (kind === "library") {
                if (name === "mode") applyLibraryVisibility(node, { shrink: true });
                const reloadCat = name === "provider" || name === "library_folder";
                renderLibraryFace(node, {
                    forceFetch: name === "library_folder",
                    refreshCatalog: reloadCat,
                    shrink: name === "voice_2" || name === "mode",
                });
                for (const other of app.graph?._nodes || []) {
                    if (other.type === DLG_NODE) renderDialogueFace(other);
                }
            } else {
                if (name === "mode") applyDialogueVisibility(node, { shrink: true });
                renderDialogueFace(node, {
                    forceFetch: name === "library_folder",
                    shrink: name === "mode" || name === "voice_4_select",
                });
            }
            return r;
        };
    }

    // Live cost estimate updates when typing into multiline script / sample text boxes.
    const textWatch = kind === "library" ? ["create_sample_text"] : ["script", "scene_direction"];
    for (const tname of textWatch) {
        const tw = widgetOf(node, tname);
        const inp = tw?.inputEl;
        if (inp) {
            let timer = null;
            inp.addEventListener("input", () => {
                clearTimeout(timer);
                timer = setTimeout(() => {
                    if (kind === "library") renderLibraryFace(node, { shrink: false });
                    else renderDialogueFace(node, { shrink: false });
                }, 220);
            });
        }
    }

    if (kind === "library") {
        applyLibraryVisibility(node, { shrink: true });
        renderLibraryFace(node, { shrink: true });
    } else {
        applyDialogueVisibility(node, { shrink: true });
        renderDialogueFace(node, { shrink: true });
    }
}

app.registerExtension({
    name: "LunaLLMTools.VoiceNodes",
    setup() {
        api.addEventListener("luna_voice.result", (ev) => {
            const d = ev?.detail;
            if (!d) return;
            for (const n of app.graph?._nodes || []) {
                if (n.type === d.node) lastRun.set(n, d);
            }
            refreshAllVoiceNodes(!!d.refresh_library, false);
        });
    },
    async beforeRegisterNodeDef(nodeType, nodeData) {
        const name = nodeData?.name;
        if (name !== LIB_NODE && name !== DLG_NODE) return;
        const kind = name === LIB_NODE ? "library" : "dialogue";

        const onCreated = nodeType.prototype.onNodeCreated;
        nodeType.prototype.onNodeCreated = function () {
            const r = onCreated?.apply(this, arguments);
            attachFace(this, kind);
            return r;
        };

        const onConfigure = nodeType.prototype.onConfigure;
        nodeType.prototype.onConfigure = function () {
            const r = onConfigure?.apply(this, arguments);
            attachFace(this, kind);
            if (kind === "library") {
                applyLibraryVisibility(this, { shrink: false });
                renderLibraryFace(this, { shrink: false });
            } else {
                applyDialogueVisibility(this, { shrink: false });
                renderDialogueFace(this, { shrink: false });
            }
            return r;
        };

        const onResize = nodeType.prototype.onResize;
        nodeType.prototype.onResize = function () {
            const r = onResize?.apply(this, arguments);
            scheduleFit(this);
            return r;
        };

        if (kind === "dialogue") {
            const onConn = nodeType.prototype.onConnectionsChange;
            nodeType.prototype.onConnectionsChange = function () {
                const r = onConn?.apply(this, arguments);
                applyDialogueVisibility(this, { shrink: true });
                renderDialogueFace(this, { shrink: true });
                return r;
            };
        }
    },
});
