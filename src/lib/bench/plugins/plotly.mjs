// The plotly side of the config benchmark: runs the plugin's own variant mappers (src/variants/*.js) with the
// plugin's galaxy-charts, against Galaxy's dataset API served from the dataset file and its Galaxy metadata.
// What the mapper returns is the Plotly figure the plugin draws, short of drawing it.
import { existsSync, readFileSync } from "node:fs";
import { register } from "node:module";
import path from "node:path";
import { pathToFileURL } from "node:url";

export const levels = ["mapper"];

const LIMIT = 10000;
const PEEK = 5;
const COLUMN_KEYS = ["label", "labels", "values", "group", "x", "y"];

let root, runtime, mappers;
let served = null;
let counter = 0;

const HOOKS = `
import { existsSync, readFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
let source, charts;
export async function initialize(data) {
    source = data.source;
    charts = data.charts;
}
export async function resolve(specifier, context, next) {
    if (specifier.startsWith("@/")) {
        const file = path.join(source, specifier.slice(2));
        const found = [file, file + ".js", file + ".ts"].find((candidate) => existsSync(candidate));
        return { url: pathToFileURL(found ?? file).href, shortCircuit: true };
    }
    if (specifier === "galaxy-charts") {
        return { url: pathToFileURL(charts).href, shortCircuit: true };
    }
    return next(specifier, context);
}
export async function load(url, context, next) {
    if (url.startsWith("file:") && url.endsWith(".json")) {
        const text = readFileSync(fileURLToPath(url), "utf8");
        return { format: "module", source: "export default " + text + ";", shortCircuit: true };
    }
    return next(url, context);
}
`;

export async function setup(pluginRoot, chartsRuntime) {
    root = pluginRoot;
    runtime = chartsRuntime;
    const charts = path.join(pluginRoot, "node_modules/galaxy-charts/dist/galaxy-charts.js");
    register("data:text/javascript," + encodeURIComponent(HOOKS), {
        parentURL: import.meta.url,
        data: { source: path.join(pluginRoot, "src"), charts },
    });
    globalThis.fetch = galaxyApi;
    mappers = {};
    for (const variant of ["basics", "box", "groups", "heatmap", "histogram", "pie", "surface", "volcano"]) {
        mappers[variant] = (await import(pathToFileURL(path.join(pluginRoot, "src/variants", `${variant}.js`)).href)).default;
    }
}

function metadata(file) {
    return existsSync(`${file}.metadata.json`) ? JSON.parse(readFileSync(`${file}.metadata.json`, "utf8")) : {};
}

function extension(file) {
    return path.extname(file).slice(1);
}

function details(file) {
    const lines = readFileSync(file, "utf8").split("\n");
    return { extension: extension(file), ...metadata(file), peek: lines.slice(0, PEEK).join("\n") };
}

// One CSV line as Python's csv reader with the excel dialect splits it.
function splitCsv(line) {
    const fields = [];
    let field = "";
    let quoted = false;
    for (let index = 0; index < line.length; index++) {
        const char = line[index];
        if (quoted && char === '"' && line[index + 1] === '"') {
            field += '"';
            index++;
        } else if (char === '"') {
            quoted = !quoted;
        } else if (char === "," && !quoted) {
            fields.push(field);
            field = "";
        } else {
            field += char;
        }
    }
    fields.push(field);
    return fields;
}

// A value as Galaxy's ColumnarDataProvider parses it for a column type: int and float through Python's int() and
// float(), None when that fails, anything else as the string.
function parse(value, type) {
    let result = value;
    if (type === "int") {
        result = /^\s*[+-]?\d+(_\d+)*\s*$/.test(value) ? Number(value.replace(/_/g, "")) : null;
    } else if (type === "float") {
        const text = value.trim().toLowerCase();
        const special = { nan: NaN, "+nan": NaN, "-nan": NaN, inf: Infinity, "+inf": Infinity, "-inf": -Infinity, infinity: Infinity, "+infinity": Infinity, "-infinity": -Infinity };
        if (text in special) {
            result = special[text];
        } else {
            result = /^[+-]?(\d+(_\d+)*\.?(\d+(_\d+)*)?|\.\d+(_\d+)*)(e[+-]?\d+)?$/.test(text) ? Number(text.replace(/_/g, "")) : null;
        }
    }
    return result;
}

// Galaxy's dataset-column provider: data lines without blanks and # comments, the requested columns in order,
// each parsed by its metadata type, at most LIMIT rows.
function columnData(file, indeces) {
    const meta = metadata(file);
    const types = meta.metadata_column_types || [];
    const split = extension(file) === "csv" ? splitCsv : (line) => line.split(meta.metadata_delimiter || "\t");
    const rows = [];
    for (const raw of readFileSync(file, "utf8").split("\n")) {
        const line = raw.replace(/\r$/, "");
        if (rows.length < LIMIT && line !== "" && !line.startsWith("#")) {
            const columns = split(line);
            const selected = indeces ?? columns.map((_, index) => index);
            rows.push(selected.map((index) => (index < columns.length ? parse(columns[index], types[index]) : null)));
        }
    }
    return rows;
}

function reply(body) {
    return new Response(JSON.stringify(body), { headers: { "content-type": "application/json" } });
}

async function galaxyApi(url) {
    const address = new URL(String(url), "http://galaxy");
    const match = /\/api\/datasets\/([^/]+)$/.exec(address.pathname);
    let body = { err_msg: `not served: ${address.pathname}` };
    if (match && served && match[1] === served.id) {
        if (address.searchParams.get("data_type") === "raw_data") {
            const indeces = address.searchParams.get("indeces");
            body = { data: columnData(served.file, indeces ? indeces.split(",").map(Number) : null) };
        } else {
            body = { id: served.id, ...details(served.file) };
        }
    }
    return reply(body);
}

export function profile(file) {
    return details(file);
}

function columnName(file, value) {
    const names = metadata(file).metadata_column_names || [];
    let result = value ?? null;
    if (typeof value === "string" && /^\d+$/.test(value)) {
        result = names[Number(value)] || `column ${Number(value) + 1}`;
    }
    return result;
}

function finite(values) {
    return (values || []).filter((value) => value !== null && value !== "" && Number.isFinite(Number(value))).length;
}

function points(trace) {
    return Math.max(...["x", "y", "values", "z"].map((key) => (Array.isArray(trace[key]) ? trace[key].length : 0)), 0);
}

function traceView(trace) {
    return {
        type: trace.type,
        mode: trace.mode ?? null,
        name: trace.name ?? null,
        color: trace.marker?.color ?? null,
        colors: trace.marker?.colors ?? null,
        stackgroup: trace.stackgroup ?? null,
        fill: trace.fill ?? null,
        hole: trace.hole ?? null,
        textinfo: trace.textinfo ?? null,
        hoverinfo: trace.hoverinfo ?? null,
        sort: trace.sort ?? null,
        size: trace.marker?.size ?? null,
        points: points(trace),
        numeric_y: Array.isArray(trace.y) ? finite(trace.y) : null,
    };
}

function axisTitles(layout) {
    const result = {};
    for (const [key, value] of Object.entries(layout)) {
        if (/^[xy]axis\d*$/.test(key)) {
            result[key] = value?.title?.text ?? null;
        }
    }
    return result;
}

function problems(variant, figure, tracks, messages) {
    const result = messages.map((message) => ({ code: "mapper_message", severity: "minor", message: message.slice(0, 300) }));
    const traces = figure?.data || [];
    if (figure?.warning) {
        result.push({ code: "plugin_warning", severity: "minor", message: figure.warning });
    }
    if (!figure) {
        result.push({ code: "mapper_failed", severity: "material", message: "the plugin failed to build the figure" });
    } else if (traces.length === 0) {
        result.push({ code: "nothing_plotted", severity: "material", message: "the figure has no traces; the plugin shows nothing" });
    } else if (traces.every((trace) => points(trace) === 0)) {
        result.push({ code: "no_points", severity: "material", message: "every trace is empty" });
    }
    if (["basics", "box"].includes(variant)) {
        traces.forEach((trace, index) => {
            if (Array.isArray(trace.y) && trace.y.length > 0 && finite(trace.y) === 0) {
                result.push({ code: "no_numeric_values", severity: "material", track: index, message: `track ${index + 1} plots no numeric y values` });
            }
        });
    }
    return result;
}

export async function render(plugin, config, file) {
    const variant = plugin.specs?.variant || "basics";
    const settings = runtime.parseValues(plugin.settings, config.settings ?? {});
    const given = Array.isArray(config.tracks) ? config.tracks : [];
    const tracks = plugin.tracks?.length ? (given.length ? given : [{}]).map((track) => runtime.parseValues(plugin.tracks, track)) : given;
    served = { id: `dataset-${++counter}`, file };
    const messages = [];
    const original = { warn: console.warn, error: console.error, debug: console.debug };
    console.warn = console.error = console.debug = (...args) => messages.push(args.map(String).join(" "));
    let figure = null;
    try {
        figure = await mappers[variant](served.id, settings, tracks);
    } catch (error) {
        messages.push(String(error?.stack || error));
    } finally {
        Object.assign(console, original);
        served = null;
    }
    const traces = figure?.data || [];
    const layers = tracks.map((track) => ({
        name: track.name ?? null,
        type: track.type ?? variant,
        color: track.color ?? null,
        columns: Object.fromEntries(COLUMN_KEYS.filter((key) => key in track).map((key) => [key, columnName(file, track[key])])),
    }));
    const view = {
        variant,
        settings,
        layers,
        traces: traces.map(traceView),
        layout: {
            barmode: figure?.layout?.barmode ?? null,
            grid: figure?.layout?.grid ?? null,
            showlegend: figure?.layout?.showlegend ?? null,
            axes: axisTitles(figure?.layout || {}),
            annotations: (figure?.layout?.annotations || []).map((note) => note.text),
        },
        empty: traces.length === 0,
    };
    return {
        view,
        layers: traces.length === 0 ? "none" : "explicit",
        problems: problems(variant, figure, tracks, messages),
    };
}
