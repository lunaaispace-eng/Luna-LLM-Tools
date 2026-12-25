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
const MIN_W_LIB = 390;
const MIN_W_DLG = 410;
const MIN_FACE_H = 64;

const LIB_USE_PRIMARY = new Set(["voice_1", "voice_2", "ref_length"]);
const LIB_CREATE_PRIMARY = new Set([
    "create_character", "create_project", "create_voice",
    "create_direction", "create_sample_text", "save_to_library",
]);
const LIB_SETTINGS = new Set([
    "create_tags", "create_common_direction", "overwrite_existing",
    "provider", "model", "library_folder",
]);

const DLG_SETTINGS = new Set(["provider", "model", "save_take", "take_name", "library_folder"]);
const DLG_STITCH_ONLY = new Set(["pause_ms", "voice_1_gain_db", "voice_2_gain_db"]);

const cacheByFolder = new Map();   // folder -> { library_dir, voices: [...] }
const lastRun = new WeakMap();     // node -> last luna_voice.result payload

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
.lvc-pill{flex:1;text-align:center;padding:4px 6px;border:1px solid ${LUNA.border};border-radius:6px;background:${LUNA.bg};color:${LUNA.muted};cursor:pointer;font-size:11px;font-weight:500;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;user-select:none}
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
.lvc-tag.save{color:#9fd09f;border-color:${LUNA.input}55;background:${LUNA.input}18}
.lvc-desc{font-size:10.5px;color:${LUNA.muted};line-height:1.35;display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden}
.lvc-playrow{display:flex;gap:5px;align-items:center;flex-wrap:wrap;margin-top:2px}
.lvc-play{padding:2px 8px;border-radius:5px;border:1px solid ${LUNA.border};background:${LUNA.panel};color:${LUNA.text};cursor:pointer;font-size:10.5px}
.lvc-play:hover{border-color:${LUNA.accent};color:${LUNA.accent}}
.lvc-play.playing{border-color:${LUNA.accent};background:${LUNA.accentSoft};color:${LUNA.accent}}
.lvc-budget{display:flex;align-items:center;gap:6px;padding:5px 8px;border-radius:6px;background:${LUNA.bg};border:1px solid ${LUNA.border};font-size:10.5px;color:${LUNA.muted}}
.lvc-budget.ok{border-color:${LUNA.input}55;color:#9fd09f}
.lvc-budget.warn{border-color:${LUNA.danger}88;color:#f0a49a;background:${LUNA.danger}18}
.lvc-budget .sp{flex:1}
.lvc-hint{font-size:10.5px;color:${LUNA.muted};background:${LUNA.bg};border:1px solid ${LUNA.border};border-radius:6px;padding:5px 8px;line-height:1.4}
.lvc-hint b{color:${LUNA.accent};font-weight:600}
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
        return { library_dir: key, voices: [] };
    }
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
        if (e.target.closest("button, .lvc-pill, .lvc-icon")) e.stopPropagation();
    });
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
    if (mode === "Create & Save Voice" && link.origin_slot === 0) {
        const ch = String(widgetOf(src, "create_character")?.value || "").trim();
        const v = String(widgetOf(src, "create_voice")?.value || "").trim();
        return { wired: true, label: "", character: ch || "New voice", voice: v };
    }
    const selWidget = link.origin_slot === 1 ? "voice_2" : "voice_1";
    const sel = String(widgetOf(src, selWidget)?.value || "");
    const folder = String(widgetOf(src, "library_folder")?.value || "").trim();
    return { wired: true, label: sel, folder };
}

/* ----------------------------------------------------- Luna-VoiceLibrary */

function applyLibraryVisibility(node, { shrink = false } = {}) {
    const mode = String(widgetOf(node, "mode")?.value || "Use Saved Voice");
    const isCreate = mode === "Create & Save Voice";
    const showSettings = !!node.properties?.lunaVoiceSettings;
    const foldedByChevron = !!node.properties?.lunaSettingsCollapsed;
    for (const w of node.widgets || []) {
        if (w.name === FACE) continue;
        if (foldedByChevron) continue;
        if (w.name === "mode") { hideWidget(w); continue; }
        if (LIB_USE_PRIMARY.has(w.name)) {
            (isCreate ? hideWidget(w) : showWidget(w));
        } else if (LIB_CREATE_PRIMARY.has(w.name)) {
            (isCreate ? showWidget(w) : hideWidget(w));
        } else if (LIB_SETTINGS.has(w.name)) {
            const relevant = isCreate || w.name === "library_folder";
            ((showSettings && relevant) ? showWidget(w) : hideWidget(w));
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
    const extra = extraTag ? `<span class="lvc-tag wired">${esc(extraTag)}</span>` : "";
    return `<div class="lvc-card">` +
        `<div class="lvc-head"><span class="lvc-slot">${esc(slotLabel)}</span>` +
        `<span class="lvc-name">${esc(card.character)}</span>` +
        `<span class="lvc-tag voice">${esc(card.voice)}</span>` +
        `<span class="lvc-tag">${esc(card.project || "General")}</span>${extra}</div>` +
        `${dir}<div class="lvc-playrow">${playBtns.join("")}</div></div>`;
}

async function renderLibraryFace(node, { forceFetch = false, shrink = false } = {}) {
    const inner = node._lvcInner;
    if (!inner) return;
    const folder = String(widgetOf(node, "library_folder")?.value || "").trim();
    const data = await fetchLibrary(folder, forceFetch);
    const voices = data.voices || [];
    syncComboOptions(node, ["voice_1", "voice_2"], voices);

    const mode = String(widgetOf(node, "mode")?.value || "Use Saved Voice");
    const isCreate = mode === "Create & Save Voice";
    const showSettings = !!node.properties?.lunaVoiceSettings;
    const refLen = String(widgetOf(node, "ref_length")?.value || "auto (full solo / 5s duo)");
    const c1 = findVoice(voices, widgetOf(node, "voice_1")?.value);
    const c2 = findVoice(voices, widgetOf(node, "voice_2")?.value);
    const prefer = refLen === "full" ? "full" : (refLen === "5s_trim" ? "trim_5s" : (c2 ? "trim_5s" : "full"));

    let bodyHTML = "";
    if (!isCreate) {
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
            bodyHTML += `<div class="lvc-hint"><b>Voice Library (${voices.length} saved):</b> Choose a character above or switch to <b>Create &amp; Save</b> to lock a new voice.</div>`;
        }
    } else {
        const saving = !!widgetOf(node, "save_to_library")?.value;
        const voice = String(widgetOf(node, "create_voice")?.value || "Gacrux");
        const prov = String(widgetOf(node, "provider")?.value || "Gemini (Vertex)");
        const mdl = String(widgetOf(node, "model")?.value || "gemini-3.8-flash-tts");
        bodyHTML += `<div class="lvc-budget ${saving ? "ok" : ""}">` +
            `<span><b>${esc(voice)}</b> · ${esc(prov)} · ${esc(mdl)}</span><span class="sp"></span>` +
            `<span>${saving ? "Will save" : "Audition only"}</span></div>`;
        const run = lastRun.get(node);
        if (run?.preview_full) {
            const fDur = run.full_s != null ? `${Number(run.full_s).toFixed(1)}s` : "";
            const sDur = run.trim_5s_s != null ? `${Number(run.trim_5s_s).toFixed(1)}s` : "";
            bodyHTML += `<div class="lvc-card"><div class="lvc-head"><span class="lvc-slot">LAST</span>` +
                `<span class="lvc-name">${esc(run.label || run.card_id)}</span>` +
                `<span class="lvc-tag">${run.action === "saved" ? "Saved" : "Audition"}</span></div>` +
                `<div class="lvc-playrow">` +
                `<button class="lvc-play" data-url="${esc(previewUrl(run.preview_full))}" data-lbl="▶ Full ${esc(fDur)}">▶ Full ${esc(fDur)}</button>` +
                (run.preview_5s ? `<button class="lvc-play" data-url="${esc(previewUrl(run.preview_5s))}" data-lbl="▶ 5s ${esc(sDur)}">▶ 5s ${esc(sDur)}</button>` : "") +
                `</div></div>`;
        }
    }

    inner.innerHTML =
        `<div class="lvc-bar">` +
        `<div class="lvc-pills">` +
        `<div class="lvc-pill ${!isCreate ? "on" : ""}" data-mode="Use Saved Voice">Use Saved ($0)</div>` +
        `<div class="lvc-pill ${isCreate ? "on" : ""}" data-mode="Create & Save Voice">Create &amp; Save</div>` +
        `</div>` +
        `<button class="lvc-icon ${showSettings ? "on" : ""}" data-act="settings" title="Toggle extra settings (provider, model, library folder)">⚙</button>` +
        `<button class="lvc-icon" data-act="refresh" title="Refresh Voice Library from disk">↻</button>` +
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
    if (refBtn) refBtn.onclick = () => refreshAllVoiceNodes(true);
    inner.querySelectorAll(".lvc-play[data-url]").forEach((btn) => {
        btn.onclick = () => togglePlay(btn.dataset.url, btn, btn.dataset.lbl || "▶");
    });

    scheduleFit(node, { shrink });
}

/* ----------------------------------------------------- Luna-VoiceDialogue */

function applyDialogueVisibility(node, { shrink = false } = {}) {
    const mode = String(widgetOf(node, "mode")?.value || "1 Character");
    const isTwo = mode !== "1 Character";
    const isStitch = mode === "2 Characters (Per-Line Stitch)";
    const showSettings = !!node.properties?.lunaVoiceSettings;
    const foldedByChevron = !!node.properties?.lunaSettingsCollapsed;
    const w1Wired = !!wiredSource(node, "voice_1");
    const w2Wired = !!wiredSource(node, "voice_2");

    for (const w of node.widgets || []) {
        if (w.name === FACE) continue;
        if (foldedByChevron) continue;
        if (w.name === "mode") { hideWidget(w); continue; }
        if (w.name === "voice_1_select") {
            (w1Wired ? hideWidget(w) : showWidget(w));
        } else if (w.name === "voice_2_select") {
            ((isTwo && !w2Wired) ? showWidget(w) : hideWidget(w));
        } else if (DLG_STITCH_ONLY.has(w.name)) {
            (isStitch ? showWidget(w) : hideWidget(w));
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
    syncComboOptions(node, ["voice_1_select", "voice_2_select"], voices);

    const mode = String(widgetOf(node, "mode")?.value || "1 Character");
    const isTwo = mode !== "1 Character";
    const showSettings = !!node.properties?.lunaVoiceSettings;
    const w1 = wiredSource(node, "voice_1");
    const w2 = wiredSource(node, "voice_2");

    const cardFor = async (wiredInfo, selectName) => {
        if (wiredInfo) {
            if (wiredInfo.label) {
                const srcData = wiredInfo.folder !== folder ? await fetchLibrary(wiredInfo.folder || "", false) : data;
                const found = findVoice(srcData.voices || [], wiredInfo.label);
                if (found) return { card: found, folder: wiredInfo.folder || "", wired: true };
            }
            if (wiredInfo.character) {
                return { card: { character: wiredInfo.character, voice: wiredInfo.voice, project: "New", has_full: false, has_5s: false }, folder: "", wired: true };
            }
            return { card: null, folder: "", wired: true };
        }
        return { card: findVoice(voices, widgetOf(node, selectName)?.value), folder, wired: false };
    };

    const s1 = await cardFor(w1, "voice_1_select");
    const s2 = isTwo ? await cardFor(w2, "voice_2_select") : null;

    let bodyHTML = "";
    if (s1.wired && !s1.card) {
        bodyHTML += `<div class="lvc-card"><div class="lvc-head"><span class="lvc-slot">S1</span>` +
            `<span class="lvc-name">Wired voice card</span><span class="lvc-tag wired">wired</span></div></div>`;
    } else {
        bodyHTML += renderVoiceCardHTML("S1", s1.card, s1.folder, "", s1.wired ? "wired" : "");
    }

    if (isTwo && s2) {
        if (s2.wired && !s2.card) {
            bodyHTML += `<div class="lvc-card"><div class="lvc-head"><span class="lvc-slot">S2</span>` +
                `<span class="lvc-name">Wired voice card</span><span class="lvc-tag wired">wired</span></div></div>`;
        } else {
            bodyHTML += renderVoiceCardHTML("S2", s2.card, s2.folder, "", s2.wired ? "wired" : "");
        }
        bodyHTML += `<div class="lvc-hint"><b>Script:</b> Start each turn with <b>S1:</b> / <b>S2:</b> or character names. Optional <b>[acting note]</b> sets style without being spoken.</div>`;
    }

    const prov = String(widgetOf(node, "provider")?.value || "Gemini (Vertex)");
    const mdl = String(widgetOf(node, "model")?.value || "gemini-3.8-flash-tts");
    const saving = !!widgetOf(node, "save_take")?.value;
    const run = lastRun.get(node);
    if (run?.preview_take) {
        const dur = run.duration_s != null ? `${Number(run.duration_s).toFixed(2)}s` : "";
        bodyHTML += `<div class="lvc-budget ok">` +
            `<span>Last take · ${esc(dur)} (${run.turns || 1} turn${run.turns === 1 ? "" : "s"})</span>` +
            `<span class="sp"></span>` +
            `<button class="lvc-play" data-url="${esc(previewUrl(run.preview_take))}" data-lbl="▶ Play Take">▶ Play Take</button>` +
            `</div>`;
    } else {
        bodyHTML += `<div class="lvc-budget">` +
            `<span>${esc(prov)} · ${esc(mdl)}</span><span class="sp"></span>` +
            (saving ? `<span class="lvc-tag save">Save ON</span>` : `<span>Preview only</span>`) +
            `</div>`;
    }

    inner.innerHTML =
        `<div class="lvc-bar">` +
        `<div class="lvc-pills">` +
        `<div class="lvc-pill ${mode === "1 Character" ? "on" : ""}" data-mode="1 Character">1 Char</div>` +
        `<div class="lvc-pill ${mode === "2 Characters (Per-Line Stitch)" ? "on" : ""}" data-mode="2 Characters (Per-Line Stitch)">2 Chars · Stitch</div>` +
        `<div class="lvc-pill ${mode === "2 Characters (Native Multi-Speaker)" ? "on" : ""}" data-mode="2 Characters (Native Multi-Speaker)">2 Chars · Multi</div>` +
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
    if (refBtn) refBtn.onclick = () => refreshAllVoiceNodes(true);
    inner.querySelectorAll(".lvc-play[data-url]").forEach((btn) => {
        btn.onclick = () => togglePlay(btn.dataset.url, btn, btn.dataset.lbl || "▶");
    });

    scheduleFit(node, { shrink });
}

function refreshAllVoiceNodes(forceFetch = false) {
    for (const n of app.graph?._nodes || []) {
        if (n.type === LIB_NODE) renderLibraryFace(n, { forceFetch });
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
        ? ["mode", "voice_1", "voice_2", "ref_length", "create_voice", "save_to_library", "provider", "model", "library_folder"]
        : ["mode", "voice_1_select", "voice_2_select", "provider", "model", "save_take", "library_folder"];

    for (const name of watchNames) {
        const target = widgetOf(node, name);
        if (!target) continue;
        const orig = target.callback;
        target.callback = function () {
            const r = orig?.apply(this, arguments);
            if (kind === "library") {
                if (name === "mode") applyLibraryVisibility(node, { shrink: true });
                renderLibraryFace(node, { forceFetch: name === "library_folder", shrink: name === "voice_2" || name === "mode" });
                // Any Luna-VoiceDialogue wired to this library node updates its S1/S2 preview immediately.
                for (const other of app.graph?._nodes || []) {
                    if (other.type === DLG_NODE) renderDialogueFace(other);
                }
            } else {
                if (name === "mode") applyDialogueVisibility(node, { shrink: true });
                renderDialogueFace(node, { forceFetch: name === "library_folder", shrink: name === "mode" });
            }
            return r;
        };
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
            refreshAllVoiceNodes(!!d.refresh_library);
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
