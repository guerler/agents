// Deterministic side of the config benchmark, as JSON lines on stdin and stdout.
// Schema, options and validation use the galaxy-charts runtime of the agent under test, and a config is checked as
// Olit's save_visualization checks it, with Olit's own visualization-inputs module. Galaxy is served from the
// bench's files: its datasets as one history, and any tool data tables and URLs the bench pins.
import { readFileSync, statSync } from "node:fs";
import { createRequire } from "node:module";
import path from "node:path";
import readline from "node:readline";
import { pathToFileURL } from "node:url";

// stdout carries the replies; anything a library logs goes to stderr.
console.log = (...args) => process.stderr.write(args.map(String).join(" ") + "\n");

const ROW_CAP = 100;
const PREVIEW_LINES = 10;
const PREVIEW_BYTES = 1000000;
const PROMPT_KINDS = new Set(["history_dataset", "data_table", "data_json"]);

const [olitRoot] = process.argv.slice(2);
const chartsRoot = process.env.GALAXY_CHARTS_ROOT || path.join(olitRoot, "node_modules/galaxy-charts");
const runtime = await import(pathToFileURL(path.join(chartsRoot, "dist/galaxy-charts.runtime.js")).href);
const { types } = JSON.parse(readFileSync(path.join(chartsRoot, "dist/galaxy-charts.inputs.json"), "utf8"));
const olit = await olitInputs();

let galaxy = { history: [], tables: {}, urls: {}, text: new Set() };

// Olit's visualization-inputs.ts, bundled with Olit's esbuild, so offered values and completeness are Olit's.
async function olitInputs() {
    const require = createRequire(path.join(olitRoot, "package.json"));
    const esbuild = require("esbuild");
    const built = await esbuild.build({
        entryPoints: [path.join(olitRoot, "olit/src/agent/visualization-inputs.ts")],
        absWorkingDir: path.join(olitRoot, "olit"),
        bundle: true,
        format: "esm",
        platform: "node",
        write: false,
        logLevel: "error",
    });
    return import("data:text/javascript," + encodeURIComponent(built.outputFiles[0].text));
}

// Galaxy's dataset record: what /api/datasets/{id} returns for the fields the bench holds, with the metadata
// Galaxy's set_meta stored for the file.
function record(entry) {
    return {
        id: entry.id,
        hid: entry.hid,
        name: entry.name,
        extension: entry.extension,
        state: "ok",
        history_id: "history",
        genome_build: entry.dbkey,
        file_size: statSync(entry.file).size,
        metadata_dbkey: entry.dbkey,
        ...entry.metadata,
    };
}

// get_dataset_details' preview: Galaxy's text route for a text datatype, sliced to its default line count.
function preview(entry) {
    let result = { lines: null, error: "No text preview: Galaxy previews text datatypes only", content_truncated_by_galaxy: false };
    if (galaxy.text.has(entry.extension)) {
        const all = readFileSync(entry.file).subarray(0, PREVIEW_BYTES).toString("utf8").split("\n");
        result = {
            lines: all.slice(0, PREVIEW_LINES).join("\n"),
            preview_lines: Math.min(PREVIEW_LINES, all.length),
            truncated: all.length > PREVIEW_LINES,
            content_truncated_by_galaxy: statSync(entry.file).size > PREVIEW_BYTES,
        };
    }
    return result;
}

// What get_dataset_details returns to Olit for a dataset.
function profile(entry) {
    return { dataset: record(entry), dataset_id: entry.id, preview: preview(entry) };
}

// Galaxy's history contents listing, with the filters galaxy-charts sends.
function contents(address) {
    const filters = address.searchParams.getAll("q");
    const values = address.searchParams.getAll("qv");
    let entries = galaxy.history;
    filters.forEach((filter, index) => {
        if (filter === "extension-in") {
            const wanted = values[index].split(",");
            entries = entries.filter((entry) => wanted.includes(entry.extension));
        } else if (filter === "name-contains") {
            entries = entries.filter((entry) => entry.name.toLowerCase().includes(values[index].toLowerCase()));
        }
    });
    const limit = Number(address.searchParams.get("limit") || entries.length);
    return entries.slice(0, limit).map(({ id, hid, name, extension }) => ({ id, hid, name, extension, history_content_type: "dataset" }));
}

const client = {
    api: async (route) => {
        const address = new URL(route, "http://galaxy/");
        const dataset = /^\/api\/datasets\/([^/]+)$/.exec(address.pathname);
        const history = /^\/api\/histories\/[^/]+\/contents$/.exec(address.pathname);
        const table = /^\/api\/tool_data\/([^/]+)$/.exec(address.pathname);
        let result;
        if (dataset) {
            const entry = entryFor(dataset[1]);
            if (!entry) {
                throw new Error(`no dataset ${dataset[1]}`);
            }
            result = record(entry);
        } else if (history) {
            result = contents(address);
        } else if (table && galaxy.tables[table[1]]) {
            result = galaxy.tables[table[1]];
        } else {
            throw new Error(`not served: ${route}`);
        }
        return result;
    },
    url: async (url) => {
        if (!(url in galaxy.urls)) {
            throw new Error(`not served: ${url}`);
        }
        return galaxy.urls[url];
    },
};

function lookup(input, datasetId) {
    return runtime.getOptions(input, { client, datasetId });
}

function entryFor(datasetId) {
    return galaxy.history.find((entry) => entry.id === datasetId);
}

// Every option-bearing input's resolved options, by path, with a conditional's case value in the path.
async function listOptions(inputs, datasetId, here) {
    const result = {};
    for (const input of inputs || []) {
        const at = `${here}.${input.name}`;
        if (input.type === "conditional") {
            for (const inputCase of input.cases || []) {
                Object.assign(result, await listOptions(inputCase.inputs, datasetId, `${at}[${inputCase.value}]`));
            }
        } else if (types[input.type]?.options && types[input.type].options.kind !== "declared") {
            result[at] = (await lookup(input, datasetId)).map((option) => olit.identity(option.value));
        }
    }
    return result;
}

async function options(xml, datasetId) {
    return { ...(await listOptions(xml.settings, datasetId, "settings")), ...(await listOptions(xml.tracks, datasetId, "tracks")) };
}

// What get_visualization_options returns for each input whose options live in the history, a tool data table or a
// URL, as the model would read them before configuring: the parameter path, the source, and up to ROW_CAP entries.
async function offered(inputs, datasetId, here, when) {
    const result = [];
    for (const input of inputs || []) {
        if (input.type === "conditional") {
            for (const inputCase of input.cases || []) {
                const selected = { ...when, [`${here}.${input.name}.${input.test_param?.name}`]: inputCase.value };
                result.push(...(await offered(inputCase.inputs, datasetId, `${here}.${input.name}`, selected)));
            }
        } else if (PROMPT_KINDS.has(types[input.type]?.options?.kind)) {
            const entries = (await lookup(input, datasetId)).map((option) => ({ id: olit.identity(option.value), name: option.label }));
            result.push({
                parameter: `${here}.${input.name}`,
                ...(when ? { case: when } : {}),
                source: types[input.type].options.kind,
                total: entries.length,
                options: entries.slice(0, ROW_CAP),
            });
        }
    }
    return result;
}

async function prompted(xml, datasetId) {
    return [...(await offered(xml.settings, datasetId, "settings")), ...(await offered(xml.tracks, datasetId, "tracks"))];
}

// Olit's save_visualization: the values as sent against the declaration, then the config as galaxy-charts resolves
// it, each option-bearing value replaced by the entry offered, and nothing left that only the dataset can supply.
async function validate(xml, config, datasetId) {
    const issues = [];
    issues.push(...runtime.validateValues(xml.settings, config.settings ?? {}).map((issue) => ({ ...issue, path: `settings.${issue.path}` })));
    if (Array.isArray(config.tracks)) {
        config.tracks.forEach((track, index) => {
            issues.push(...runtime.validateValues(xml.tracks, track).map((issue) => ({ ...issue, path: `tracks[${index}].${issue.path}` })));
        });
    } else if (config.tracks !== undefined) {
        issues.push({ code: "wrong_shape", path: "tracks", message: "tracks must be a list" });
    }
    let resolved = null;
    if (issues.length === 0) {
        resolved = structuredClone(olit.resolveConfig(xml, structuredClone(config)));
        const levels = [
            [resolved.settings, xml.settings, "settings"],
            ...(resolved.tracks || []).map((track, index) => [track, xml.tracks, `tracks[${index}]`]),
        ];
        for (const [entry, declared, where] of levels) {
            for (const { path: at, param, value } of olit.optionBearing(entry, declared, types)) {
                const choices = await lookup(param, datasetId);
                const stored = olit.offeredValue(value, choices, param);
                if (stored === undefined) {
                    issues.push({ code: "not_offered", path: `${where}.${at}`, name: param.name, offered: choices.map((option) => olit.identity(option.value)) });
                } else {
                    const steps = at.split(".");
                    steps.slice(0, -1).reduce((held, step) => held[step], entry)[steps.at(-1)] = stored;
                }
            }
        }
        if (issues.length === 0) {
            issues.push(...olit.unresolved(xml, resolved, types).map((at) => ({ code: "incomplete", path: at, message: "only the dataset can supply it" })));
        }
    }
    return { issues, config: issues.length === 0 ? resolved : null };
}

function init({ history, tables, urls, text }) {
    galaxy = {
        history,
        tables: Object.fromEntries(Object.entries(tables || {}).map(([name, file]) => [name, { ...JSON.parse(readFileSync(file, "utf8")), table: name }])),
        urls: Object.fromEntries(Object.entries(urls || {}).map(([url, file]) => [url, JSON.parse(readFileSync(file, "utf8"))])),
        text: new Set(text),
    };
    return { datasets: history.length };
}

const handlers = {
    init,
    schema: ({ plugin: xml }) => runtime.parametersSchema(xml),
    profile: ({ dataset }) => profile(entryFor(dataset)),
    options: ({ plugin: xml, dataset }) => options(xml, dataset),
    offered: ({ plugin: xml, dataset }) => prompted(xml, dataset),
    validate: ({ plugin: xml, config, dataset }) => validate(xml, config, dataset),
};

for await (const line of readline.createInterface({ input: process.stdin })) {
    const request = JSON.parse(line);
    let reply;
    try {
        reply = { result: await handlers[request.op](request) };
    } catch (error) {
        reply = { error: String(error?.stack || error) };
    }
    process.stdout.write(JSON.stringify(reply) + "\n");
}
