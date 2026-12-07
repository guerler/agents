// The IGV side of the config benchmark: the settings and tracks as Olit stores them, after galaxy-charts fills
// defaults and each option id becomes the entry offered. The plugin's Plugin.vue, which hands them to igv.js, is
// not run. Track types follow the plugin's own src/config.yml, the table Plugin.vue reads for "auto".
import { readFileSync } from "node:fs";
import path from "node:path";

export const levels = ["charts-config"];

const PEEK = 5;
const DEFAULT_TYPE = "annotation";
const BINARY = new Set(["bam", "bigwig", "bigbed", "twobit", "cram", "bcf", "vcf_bgzip"]);

let formats = {};

export async function setup(pluginRoot) {
    formats = parseConfig(readFileSync(path.join(pluginRoot, "src/config.yml"), "utf8"));
}

// src/config.yml is a flat two-level map: format, then type and index.
function parseConfig(text) {
    const result = {};
    let current = null;
    for (const line of text.split("\n")) {
        const top = /^(\w+):\s*$/.exec(line);
        const inner = /^\s+(\w+):\s*(\S+)\s*$/.exec(line);
        if (top) {
            current = result[top[1]] = {};
        } else if (inner && current) {
            current[inner[1]] = inner[2];
        }
    }
    return result;
}

export function profile(file, dataset) {
    const peek = BINARY.has(dataset.extension)
        ? `Binary ${dataset.extension} file`
        : readFileSync(file, "utf8").split("\n").slice(0, PEEK).join("\n");
    return {
        id: dataset.id,
        hid: dataset.hid,
        name: dataset.name,
        extension: dataset.extension,
        metadata_dbkey: dataset.dbkey,
        peek,
    };
}

// A locus as IGV reads one: a whole-genome keyword, a chromosome, a range, or a name to search for.
function locusView(text) {
    const value = String(text ?? "").trim();
    const range = /^([\w.-]+):([\d,]+)-([\d,]+)$/.exec(value);
    const position = /^([\w.-]+):([\d,]+)$/.exec(value);
    const result = { text: value, chr: null, start: null, end: null, name: null };
    if (range) {
        Object.assign(result, { chr: range[1], start: Number(range[2].replace(/,/g, "")), end: Number(range[3].replace(/,/g, "")) });
    } else if (position) {
        const at = Number(position[2].replace(/,/g, ""));
        Object.assign(result, { chr: position[1], start: at, end: at });
    } else if (/^(chr)?([\dXYM]+|[\w.]+_\w+)$/i.test(value) && !/^all$/i.test(value)) {
        result.chr = value;
    } else if (value && !/^all$/i.test(value)) {
        result.name = value;
    }
    return result;
}

function genomeView(source, history) {
    const genome = source?.genome;
    const origin = source?.origin ?? null;
    let result = { origin, id: null, name: null, dbkey: null };
    if (genome && typeof genome === "object") {
        if (origin === "history") {
            const dataset = history.find((entry) => entry.id === genome.id);
            result = { origin, id: dataset?.name ?? genome.id, name: dataset?.name ?? genome.name ?? null, dbkey: dataset?.dbkey ?? null };
        } else {
            result = { origin, id: genome.id ?? null, name: genome.name ?? null, dbkey: genome.id ?? null };
        }
    }
    return result;
}

function trackView(track, history) {
    const dataset = history.find((entry) => entry.id === track.urlDataset?.id);
    const index = history.find((entry) => entry.id === track.indexUrlDataset?.id);
    const type = track.type && track.type !== "auto" ? track.type : formats[dataset?.extension]?.type ?? DEFAULT_TYPE;
    return {
        dataset: dataset?.name ?? null,
        extension: dataset?.extension ?? null,
        dbkey: dataset?.dbkey ?? null,
        type: track.type ?? null,
        resolved_type: type,
        display_mode: track.displayMode ?? null,
        color: track.color ?? null,
        name: track.name || null,
        index: index?.name ?? null,
    };
}

function known(dbkey) {
    return Boolean(dbkey) && dbkey !== "?";
}

export async function render(plugin, config, file, context) {
    const history = context.history;
    const settings = config.settings ?? {};
    const tracks = (config.tracks ?? []).map((track) => trackView(track, history));
    const genome = genomeView(settings.source, history);
    const problems = [];
    tracks.forEach((track, index) => {
        if (!track.dataset) {
            problems.push({ code: "track_without_dataset", severity: "material", track: index, message: `track ${index + 1} names no dataset, so the plugin skips it` });
        } else if (known(track.dbkey) && known(genome.dbkey) && track.dbkey !== genome.dbkey) {
            problems.push({ code: "genome_mismatch", severity: "material", track: index, message: `track ${index + 1} is on ${track.dbkey}, the genome is ${genome.dbkey}` });
        }
    });
    if (!genome.id) {
        problems.push({ code: "genome_missing", severity: "material", message: "no genome is set" });
    }
    const locus = locusView(settings.locus);
    if (locus.start !== null && locus.end !== null && locus.start >= locus.end) {
        problems.push({ code: "locus_reversed", severity: "material", message: `the locus ${locus.text} ends before it starts` });
    }
    const view = { locus, genome, layers: tracks };
    return { view, layers: tracks.length ? "explicit" : "none", problems };
}
