// Luna-LLMPromptAPI: "Save as default". What is saved, what a new node starts with, and what a model picked by hand
// changes. No ComfyUI in here, so tests/test_save_as_default.py runs it in node; no function changes its arguments.
//
// The file: { version, start: { provider, model, job }, models: { "provider|model": settings } }. A model's own settings
// come back whenever it is picked. The job's (JOB) come back on a new node only: trying another model in a finished
// workflow must not turn its JSON output into text.

export const FILE = "luna_llm_api_defaults.json";   // in ComfyUI's folder for the user's own files

export const JOB = new Set(["output_format", "split_output", "validate", "stop_sequences", "model_filter", "vision_mp",
    "video_input_mode", "video_sample_frames", "gemini_video_fps"]);

const ADDRESS = "server_url";   // belongs to the provider: another model on the same server keeps it

export const keyOf = (provider, model) => `${provider}|${model}`;
const providerOf = (key) => String(key ?? "").split("|")[0];
const isObject = (x) => !!x && typeof x === "object" && !Array.isArray(x);
const only = (values, keep) => Object.fromEntries(Object.entries(values).filter(([name]) => keep(name)));
const empty = () => ({ version: 1, start: null, models: {} });

// Anything that is not such a file counts as nothing saved.
export function parse(text) {
    let got;
    try { got = JSON.parse(text); } catch (_) { return empty(); }
    if (!isObject(got) || !isObject(got.models)) return empty();
    const { start } = got;
    const known = isObject(start) && typeof start.provider === "string" && typeof start.model === "string";
    return {
        version: 1,
        start: known ? { provider: start.provider, model: start.model, job: isObject(start.job) ? start.job : {} } : null,
        models: Object.fromEntries(Object.entries(got.models).filter(([, values]) => isObject(values))),
    };
}

export function save(store, provider, model, values) {
    return {
        version: 1,
        start: { provider, model, job: only(values, (name) => JOB.has(name)) },
        models: { ...store.models, [keyOf(provider, model)]: only(values, (name) => !JOB.has(name)) },
    };
}

export function forget(store, provider, model) {
    const key = keyOf(provider, model);
    const { start } = store;
    return {
        version: 1,
        start: start && keyOf(start.provider, start.model) === key ? null : start,
        models: only(store.models, (name) => name !== key),
    };
}

export function startOf(store) {
    if (!store.start) return null;
    const { provider, model, job } = store.start;
    return { provider, model, values: { ...store.models[keyOf(provider, model)], ...job } };
}

// The settings that still are as they were saved, on the pack's own values.
function backToOwn(entry, now, own) {
    const back = {};
    for (const [name, value] of Object.entries(entry || {})) {
        if (now[name] === value && name in own) back[name] = own[name];
    }
    return back;
}

// What to change on a node whose model went from one to the other. `now` holds its widget values, `own` the pack's.
export function pick(store, fromKey, toKey, now, own) {
    const change = { ...backToOwn(store.models[fromKey], now, own), ...store.models[toKey] };
    if (providerOf(fromKey) === providerOf(toKey)) delete change[ADDRESS];
    return change;
}

// What "forget" puts back on the node it is pressed on.
export function release(store, provider, model, now, own) {
    const back = backToOwn(store.models[keyOf(provider, model)], now, own);
    delete back[ADDRESS];
    return back;
}

// `plain` holds the pack's values: a new node has them where nothing was saved (a wired setting, one of a later version).
export function stateOf(store, provider, model, values, plain = {}) {
    const start = startOf(store);
    const isStart = !!start && start.provider === provider && start.model === model;
    const fresh = { ...plain, ...start?.values };
    return {
        isDefault: isStart && Object.entries(values).every(([name, value]) => fresh[name] === value),
        saved: keyOf(provider, model) in store.models,
    };
}
