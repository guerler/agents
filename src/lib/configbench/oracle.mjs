// Deterministic side of the config benchmark, as JSON lines on stdin and stdout.
// Schema and validation use the galaxy-charts runtime of the agent under test, so they match
// what it shows and enforces. Datasets and rendering use the plugin's own kepler packages and mapper.
import { copyFileSync, existsSync, mkdtempSync, readFileSync, symlinkSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import readline from "node:readline";
import { pathToFileURL } from "node:url";

const [olitRoot, pluginRoot] = process.argv.slice(2);
const chartsRoot = process.env.GALAXY_CHARTS_ROOT || path.join(olitRoot, "node_modules/galaxy-charts");
const runtime = await import(pathToFileURL(path.join(chartsRoot, "dist/galaxy-charts.runtime.js")).href);
const { types } = JSON.parse(readFileSync(path.join(chartsRoot, "dist/galaxy-charts.inputs.json"), "utf8"));

const mapperDir = mkdtempSync(path.join(tmpdir(), "configbench-"));
symlinkSync(path.join(pluginRoot, "node_modules"), path.join(mapperDir, "node_modules"));
copyFileSync(path.join(pluginRoot, "src/config.jsx"), path.join(mapperDir, "config.mjs"));
const mapper = await import(pathToFileURL(path.join(mapperDir, "config.mjs")).href);
const require = (await import("node:module")).createRequire(path.join(mapperDir, "config.mjs"));
const processors = require("@kepler.gl/processors");
const { findPointFieldPairs } = require("@kepler.gl/table");

function loadDataset(file) {
    const text = readFileSync(file, "utf8");
    const isGeojson = file.endsWith(".geojson");
    const data = isGeojson ? processors.processGeojson(JSON.parse(text)) : processors.processCsvData(text);
    return { id: isGeojson ? "geojson" : "csv", data };
}

function profile(file) {
    const { data } = loadDataset(file);
    const fields = data.fields.filter((field) => field.name !== "_geojson");
    const result = {
        datatype: file.endsWith(".geojson") ? "geojson" : "geocsv",
        rows: data.rows.length,
        fields: fields.map((field) => ({ name: field.name, type: field.type })),
        sample: data.rows.slice(0, 3).map((row) => Object.fromEntries(fields.map((field) => [field.name, row[field.fieldIdx]]))),
    };
    if (result.datatype === "geojson") {
        const geometry = data.fields.find((field) => field.name === "_geojson");
        result.geometry_types = [...new Set(data.rows.map((row) => row[geometry.fieldIdx]?.geometry?.type))];
    }
    return result;
}

// Galaxy's dataset metadata, as the runtime's dataset_column options read it, from <dataset>.metadata.json.
function metadataClient(file) {
    const metadata = existsSync(`${file}.metadata.json`) ? JSON.parse(readFileSync(`${file}.metadata.json`, "utf8")) : {};
    return { api: async () => metadata };
}

// Values of dataset-derived inputs that the options do not offer, as Olit refuses them on save.
async function notOffered(inputs, values, client, here) {
    const issues = [];
    for (const input of inputs || []) {
        const value = values?.[input.name];
        const at = `${here}.${input.name}`;
        if (input.type === "conditional") {
            const selected = value && typeof value === "object" ? runtime.selectCase(input, value) : undefined;
            issues.push(...(selected ? await notOffered(selected.inputs, value, client, at) : []));
        } else if (value !== undefined && value !== null && types[input.type]?.options?.kind === "dataset_column") {
            const values = await offered(input, client);
            if (!values.includes(value)) {
                issues.push({ code: "not_offered", path: at, name: input.name, offered: values });
            }
        }
    }
    return issues;
}

async function offered(input, client) {
    return (await runtime.getOptions(input, { client, datasetId: "dataset" })).map((option) => option.value);
}

// Every dataset-derived input's resolved options, by path, with a conditional's case value in the path.
async function listOptions(inputs, client, here) {
    const result = {};
    for (const input of inputs || []) {
        const at = `${here}.${input.name}`;
        if (input.type === "conditional") {
            for (const inputCase of input.cases || []) {
                Object.assign(result, await listOptions(inputCase.inputs, client, `${at}[${inputCase.value}]`));
            }
        } else if (types[input.type]?.options?.kind === "dataset_column") {
            result[at] = await offered(input, client);
        }
    }
    return result;
}

async function options(plugin, file) {
    const client = metadataClient(file);
    return { ...(await listOptions(plugin.settings, client, "settings")), ...(await listOptions(plugin.tracks, client, "tracks")) };
}

async function validate(plugin, config, file) {
    const issues = [];
    issues.push(...runtime.validateValues(plugin.settings, config.settings ?? {}).map((issue) => ({ ...issue, path: `settings.${issue.path}` })));
    if (Array.isArray(config.tracks)) {
        config.tracks.forEach((track, index) => {
            issues.push(...runtime.validateValues(plugin.tracks, track).map((issue) => ({ ...issue, path: `tracks[${index}].${issue.path}` })));
        });
    } else if (config.tracks !== undefined) {
        issues.push({ code: "wrong_shape", path: "tracks", message: "tracks must be a list" });
    }
    if (issues.length === 0) {
        const client = metadataClient(file);
        issues.push(...(await notOffered(plugin.settings, config.settings ?? {}, client, "settings")));
        for (const [index, track] of (config.tracks ?? []).entries()) {
            issues.push(...(await notOffered(plugin.tracks, track, client, `tracks[${index}]`)));
        }
    }
    return issues;
}

function render(plugin, config, file) {
    const warnings = [];
    const warn = console.warn;
    console.warn = (message) => warnings.push(String(message));
    try {
        const { id, data } = loadDataset(file);
        const { settings, tracks } = mapper.parseInputs(plugin, config);
        const kepler = mapper.buildKeplerConfig({ dataId: id, fields: data.fields, pairs: findPointFieldPairs(data.fields), settings, tracks });
        return { settings, tracks, kepler: kepler.config, warnings };
    } finally {
        console.warn = warn;
    }
}

const handlers = {
    schema: ({ plugin }) => runtime.parametersSchema(plugin),
    profile: ({ file }) => profile(file),
    options: ({ plugin, file }) => options(plugin, file),
    validate: ({ plugin, config, file }) => validate(plugin, config, file),
    render: ({ plugin, config, file }) => render(plugin, config, file),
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
