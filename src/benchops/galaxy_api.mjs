// The bench's Galaxy: the few API routes an agent reads while configuring a visualization or a collection, served
// from the bench's files. Anything else is answered with an explicit error and listed under /bench/unserved, so a
// request the bench does not cover is visible rather than guessed at.
//
// Started with the path of a JSON file naming the history, the cases' own histories by id, tool data tables,
// visualizations and text datatypes; it prints {"url": ...} once it listens. Every visualization fits every dataset: Galaxy's datatype matching is not
// emulated, an intentional simplification of the experiment. A bench that records `listings`, what a running Galaxy listed for each dataset, and
// `preferred`, its datatype-to-visualization mappings, is served those in place of the full list.
import { createHash } from "node:crypto";
import { readFileSync, statSync } from "node:fs";
import { createServer } from "node:http";
import { createRequire } from "node:module";
import path from "node:path";

const require = createRequire(path.join(process.env.OLIT_ROOT || process.cwd(), "package.json"));
const { Window } = require("happy-dom");
globalThis.DOMParser = new Window().DOMParser;
console.debug = () => {};
const { parseXML } = require("galaxy-charts-xml-parser");

const PREVIEW_BYTES = 1000000;
const setup = JSON.parse(readFileSync(process.argv[2], "utf8"));
const history = setup.history;
const histories = setup.histories || {};
const tables = Object.fromEntries(Object.entries(setup.tables || {}).map(([name, file]) => [name, { ...JSON.parse(readFileSync(file, "utf8")), table: name }]));
const text = new Set(setup.text || []);
const unserved = [];
const listings = setup.listings || {};
const preferred = setup.preferred || {};
let plugins = {};

function galaxyError(status, message) {
    return { status, body: { err_msg: message, err_code: status * 1000 } };
}

const RECORDED_AT = "2026-01-01T00:00:00.000000";
const FILES = "/galaxy/database/objects";

function stable(kind, id) {
    return createHash("sha256").update(`${kind}/${id}`).digest("hex");
}

// A dataset as /api/datasets/{id} shows it: the record Galaxy returned for the file, in Galaxy's field order, with its
// instance's ids, job, role, uuid, paths and times given stable values, then the fields the bench holds and, where
// the record shows them, what Galaxy's code computes for the file, then what the bench's dataset entry overrides, such
// as a state other than ok.
function record(entry) {
    const uuid = stable("uuid", entry.id);
    const values = {
        id: entry.id,
        dataset_id: entry.id,
        history_id: "history",
        job: stable("job", entry.id).slice(0, 16),
        uuid: `${uuid.slice(0, 8)}-${uuid.slice(8, 12)}-${uuid.slice(12, 16)}-${uuid.slice(16, 20)}-${uuid.slice(20, 32)}`,
        drs_id: `hda-${stable("drs", entry.id).slice(0, 16)}`,
        role: stable("role", "bench").slice(0, 16),
        create_time: RECORDED_AT,
        update_time: RECORDED_AT,
        number: String(entry.hid),
        files: FILES,
    };
    const filled = JSON.parse(JSON.stringify(entry.record).replace(/\{(\w+)\}/g, (whole, name) => values[name] ?? whole));
    filled.hashes = filled.hashes.map((hash) => ({ ...hash, id: entry.hid }));
    return Object.assign(filled, {
        id: entry.id,
        hid: entry.hid,
        name: entry.name,
        extension: entry.extension,
        file_ext: entry.extension,
        state: "ok",
        deleted: false,
        visible: true,
        genome_build: entry.dbkey,
        metadata_dbkey: entry.dbkey,
        file_size: statSync(entry.file).size,
        ...Object.fromEntries(Object.entries(entry.galaxy).filter(([key]) => key in filled)),
        ...(entry.shown || {}),
    });
}

// Galaxy's get_content_as_text: up to a megabyte of a text datatype, nothing for any other.
function contentAsText(entry) {
    const readable = text.has(entry.extension);
    return {
        item_data: readable ? readFileSync(entry.file).subarray(0, PREVIEW_BYTES).toString("utf8") : null,
        truncated: readable && statSync(entry.file).size > PREVIEW_BYTES,
        item_url: `/datasets/${entry.id}/display_by_username_and_slug?preview=False`,
    };
}

const ORDERS = { hid: -1, "hid-dsc": -1, "hid-asc": 1 };

// The history contents listing with the filters and order galaxy-charts sends; Galaxy reads "hid" as newest first.
function contents(address) {
    const filters = address.searchParams.getAll("q");
    const values = address.searchParams.getAll("qv");
    let entries = history;
    filters.forEach((filter, index) => {
        if (filter === "extension-in") {
            const wanted = values[index].split(",");
            entries = entries.filter((entry) => wanted.includes(entry.extension));
        } else if (filter === "name-contains") {
            entries = entries.filter((entry) => entry.name.toLowerCase().includes(values[index].toLowerCase()));
        }
    });
    const direction = ORDERS[address.searchParams.get("order") || "hid-asc"];
    entries = [...entries].sort((a, b) => direction * (a.hid - b.hid));
    const limit = Number(address.searchParams.get("limit") || entries.length);
    return entries.slice(0, limit).map(({ id, hid, name, extension }) => ({ id, hid, name, extension, history_content_type: "dataset" }));
}

const STATS = "application/vnd.galaxy.history.contents.stats+json";

// A case's own history as /api/histories/{id}/contents lists it in Galaxy's dev view, filtered by the q/qv pairs
// Galaxy reads for visible and deleted, oldest first; with Galaxy's stats header, the page and its total.
function listed(items, address, accept) {
    const filters = address.searchParams.getAll("q");
    const values = address.searchParams.getAll("qv");
    let entries = items;
    filters.forEach((filter, index) => {
        if (filter === "visible" || filter === "deleted") {
            entries = entries.filter((entry) => String(Boolean(entry[filter])) === values[index].toLowerCase());
        }
    });
    const offset = Number(address.searchParams.get("offset") || 0);
    const limit = Number(address.searchParams.get("limit") || entries.length);
    const page = entries.slice(offset, offset + limit);
    return accept === STATS ? { contents: page, stats: { total_matches: entries.length } } : page;
}

function pluginSummary(plugin) {
    return { name: plugin.name, description: plugin.description, html: plugin.html, specs: plugin.specs };
}

function answer(method, address, accept) {
    const route = address.pathname;
    const dataset = /^\/api\/datasets\/([^/]+)$/.exec(route);
    const datasetText = /^\/api\/datasets\/([^/]+)\/get_content_as_text$/.exec(route);
    const plugin = /^\/api\/plugins\/([^/]+)$/.exec(route);
    const table = /^\/api\/tool_data\/([^/]+)$/.exec(route);
    const mapped = /^\/api\/datatypes\/([^/]+)\/visualizations$/.exec(route);
    const listing = listings[address.searchParams.get("dataset_id")];
    const entryFor = (id) => history.find((entry) => entry.id === id);
    let result = null;
    const own = /^\/api\/histories\/([^/]+)\/contents$/.exec(route);
    if (method !== "GET") {
        result = null;
    } else if (own && histories[own[1]]) {
        result = { status: 200, body: listed(histories[own[1]], address, accept) };
    } else if (route === "/api/version") {
        result = { status: 200, body: { version_major: "bench", version_minor: "" } };
    } else if (route === "/api/users/current") {
        result = { status: 200, body: { id: "bench", username: "bench" } };
    } else if (route === "/api/plugins" && listing) {
        result = { status: 200, body: listing };
    } else if (mapped && preferred[mapped[1]]) {
        result = { status: 200, body: preferred[mapped[1]] };
    } else if (route === "/api/plugins") {
        result = { status: 200, body: Object.values(plugins).map(pluginSummary) };
    } else if (plugin) {
        result = plugins[plugin[1]] ? { status: 200, body: plugins[plugin[1]] } : galaxyError(404, `no plugin ${plugin[1]}`);
    } else if (dataset) {
        result = entryFor(dataset[1]) ? { status: 200, body: record(entryFor(dataset[1])) } : galaxyError(404, `no dataset ${dataset[1]}`);
    } else if (datasetText) {
        result = entryFor(datasetText[1]) ? { status: 200, body: contentAsText(entryFor(datasetText[1])) } : galaxyError(404, `no dataset ${datasetText[1]}`);
    } else if (/^\/api\/histories\/[^/]+\/contents$/.test(route) && ORDERS[address.searchParams.get("order") || "hid-asc"]) {
        result = { status: 200, body: contents(address) };
    } else if (table && tables[table[1]]) {
        result = { status: 200, body: tables[table[1]] };
    }
    return result;
}

async function body(request) {
    let data = "";
    for await (const chunk of request) {
        data += chunk;
    }
    return data ? JSON.parse(data) : {};
}

// Each visualization's XML as galaxy-charts-xml-parser reads it, with the sections Galaxy shows as null when absent.
async function parsed(visualizations, base) {
    const result = {};
    for (const name of Object.keys(visualizations)) {
        const plugin = await parseXML(`${base}/bench/xml/${encodeURIComponent(name)}`);
        result[name] = { name, html: null, description: null, settings: null, tracks: null, specs: null, ...plugin, name };
    }
    return result;
}

const server = createServer(async (request, response) => {
    const address = new URL(request.url, "http://galaxy");
    if (process.env.BENCH_GALAXY_LOG) {
        process.stderr.write(`${request.method} ${address.pathname}${address.search}\n`);
    }
    const xml = /^\/bench\/xml\/([^/]+)$/.exec(address.pathname);
    let status = 200;
    let reply;
    if (xml) {
        reply = readFileSync(setup.visualizations[decodeURIComponent(xml[1])], "utf8");
    } else if (address.pathname === "/bench/plugins" && request.method === "GET") {
        reply = await parsed(setup.visualizations, `http://127.0.0.1:${server.address().port}`);
    } else if (address.pathname === "/bench/plugins" && request.method === "PUT") {
        plugins = await body(request);
        reply = { plugins: Object.keys(plugins) };
    } else if (address.pathname === "/bench/unserved") {
        reply = unserved;
    } else {
        const answered = answer(request.method, address, request.headers.accept);
        if (answered) {
            status = answered.status;
            reply = answered.body;
        } else {
            unserved.push(`${request.method} ${address.pathname}${address.search}`);
            ({ status, body: reply } = galaxyError(501, `the bench's Galaxy does not serve ${request.method} ${address.pathname}`));
        }
    }
    response.writeHead(status, { "content-type": xml ? "application/xml" : "application/json" });
    response.end(xml ? reply : JSON.stringify(reply));
});

// The bench holds this process's stdin; when it closes, the bench is done with its Galaxy.
process.stdin.on("end", () => process.exit(0));
process.stdin.resume();

server.listen(0, "127.0.0.1", () => {
    process.stdout.write(JSON.stringify({ url: `http://127.0.0.1:${server.address().port}/` }) + "\n");
});
