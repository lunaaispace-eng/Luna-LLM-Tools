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
        // the one saved last stands last: addressOf reads it
        models: { ...forget(store, provider, model).models, [keyOf(provider, model)]: only(values, (name) => !JOB.has(name)) },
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

// What a default brings to a node, per setting: [the value it brings, the value that was there]. The node keeps this, so
// that leaving the model takes back what the default brought and nothing the user set.
export function brings(values, before) {
    return Object.fromEntries(Object.entries(values).filter(([name]) => !JOB.has(name) && name in before)
        .map(([name, value]) => [name, [value, before[name]]]));
}

// The server address that comes with a provider: the model's own, else the one saved last for any of its models.
function addressOf(store, key) {
    const all = Object.entries(store.models).filter(([name, values]) => providerOf(name) === providerOf(key) && ADDRESS in values);
    return (all.find(([name]) => name === key) ?? all.at(-1))?.[1][ADDRESS];
}

// A node's model went from one to the other. `now` holds its widget values, `brought` what the last default brought.
// Answers what to set and what is brought now. A provider whose list is not known yet has the key "provider|".
export function pick(store, fromKey, toKey, now, brought) {
    const moved = providerOf(fromKey) !== providerOf(toKey);
    const then = { ...now };
    const kept = {};
    for (const [name, [value, before]] of Object.entries(brought)) {
        if (name === ADDRESS && !moved) kept[name] = brought[name];
        else if (then[name] === value) then[name] = before;
    }
    const entry = only(store.models[toKey] ?? {}, (name) => name !== ADDRESS);
    const address = moved ? addressOf(store, toKey) : undefined;
    if (address !== undefined) entry[ADDRESS] = address;
    const next = { ...kept, ...brings(entry, then) };
    Object.assign(then, entry);
    return { set: only(then, (name) => then[name] !== now[name]), brought: next };
}

// What "forget" puts back on the node it is pressed on: the settings that still are as saved, on the pack's own values.
export function release(store, provider, model, now, own) {
    const entry = store.models[keyOf(provider, model)] ?? {};
    return only(own, (name) => name !== ADDRESS && name in entry && now[name] === entry[name]);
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
