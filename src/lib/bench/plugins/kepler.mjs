// The kepler side of the config benchmark: loads a dataset as the plugin does, runs the plugin's mapper, then
// hands the mapper's config to kepler's own reducers in Node, with the payload the plugin's main.jsx dispatches.
// What kepler's state then holds is what the map opens with, short of drawing it: WebGL is never run here.
import { copyFileSync, mkdtempSync, readFileSync, symlinkSync } from "node:fs";
import { createRequire } from "node:module";
import { tmpdir } from "node:os";
import path from "node:path";
import { pathToFileURL } from "node:url";

export const levels = ["mapper", "kepler-state"];

const VIEWPORT = { width: 1200, height: 800 };
const CHANNELS = ["colorField", "strokeColorField", "sizeField", "heightField", "weightField"];
const TRACK_FIELDS = ["color_field", "size_field", "height_field", "weight_field"];
const WARNINGS = [
    [/Skipping layer (\d+): no position fields/, "layer_skipped", "material"],
    [/Skipping layer (\d+): unknown layer type/, "layer_unknown", "material"],
    [/Field not found in dataset/, "field_not_found", "minor"],
    [/Unknown color palette/, "palette_unknown", "minor"],
    [/Fitting the view to the data/, "view_incomplete", "minor"],
];

let mapper, kepler, runtime;

export async function setup(pluginRoot, chartsRuntime) {
    runtime = chartsRuntime;
    const dir = mkdtempSync(path.join(tmpdir(), "bench-"));
    symlinkSync(path.join(pluginRoot, "node_modules"), path.join(dir, "node_modules"));
    copyFileSync(path.join(pluginRoot, "src/config.jsx"), path.join(dir, "config.mjs"));
    mapper = await import(pathToFileURL(path.join(dir, "config.mjs")).href);
    const require = createRequire(path.join(dir, "config.mjs"));
    const redux = require("redux");
    kepler = {
        processors: require("@kepler.gl/processors"),
        table: require("@kepler.gl/table"),
        reducers: require("@kepler.gl/reducers"),
        actions: require("@kepler.gl/actions"),
        palettes: require("@kepler.gl/constants").KEPLER_COLOR_PALETTES,
        Viewport: require("@math.gl/web-mercator").WebMercatorViewport,
        redux,
        thunk: require("redux-thunk").default,
    };
}

// The dataset as the plugin's load.jsx returns it, by file extension instead of content type.
function loadDataset(file) {
    const text = readFileSync(file, "utf8");
    const isGeojson = file.endsWith(".geojson");
    const data = isGeojson ? kepler.processors.processGeojson(JSON.parse(text)) : kepler.processors.processCsvData(text);
    return { info: { label: isGeojson ? "GeoJSON Data" : "CSV Data", id: isGeojson ? "geojson" : "csv" }, data };
}

export function profile(file) {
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

function captured(run) {
    const messages = [];
    const original = { warn: console.warn, error: console.error };
    console.warn = (...args) => messages.push(args.map(String).join(" "));
    console.error = (...args) => messages.push(args.map(String).join(" "));
    return Promise.resolve()
        .then(run)
        .then((value) => ({ value, messages }))
        .finally(() => Object.assign(console, original));
}

async function keplerState(dataset, config, settings) {
    const { redux, reducers, actions } = kepler;
    const store = redux.createStore(
        redux.combineReducers({ keplerGl: reducers.keplerGlReducer }),
        {},
        redux.applyMiddleware(...reducers.enhanceReduxMiddleware([kepler.thunk])),
    );
    store.dispatch(actions.registerEntry({ id: "map", mint: true }));
    const payload = {
        datasets: [dataset],
        config,
        options: {
            autoCreateLayers: config.config.visState.layers.length === 0,
            centerMap: config.config.mapState?.latitude === undefined,
            readOnly: settings.read_only === true,
        },
    };
    store.dispatch(actions.wrapTo("map", actions.addDataToMap(payload)));
    // The dataset is created by a task; the layers, the view fit and the tooltip follow once it lands.
    for (let tries = 0; tries < 200 && !store.getState().keplerGl.map.visState.datasets[dataset.info.id]; tries++) {
        await new Promise((resolve) => setTimeout(resolve, 10));
    }
    for (let turns = 0; turns < 5; turns++) {
        await new Promise((resolve) => setTimeout(resolve, 0));
    }
    return store.getState().keplerGl.map;
}

function hex(rgb) {
    return Array.isArray(rgb) ? "#" + rgb.slice(0, 3).map((value) => value.toString(16).padStart(2, "0").toUpperCase()).join("") : null;
}

function layerView(layer) {
    const visConfig = layer.config.visConfig;
    const palette = kepler.palettes.find((entry) => entry.name === visConfig.colorRange?.name);
    const columns = Object.fromEntries(Object.entries(layer.config.columns).map(([key, column]) => [key, column?.value ?? null]));
    return {
        id: layer.id,
        type: layer.type,
        label: layer.config.label,
        visible: layer.config.isVisible,
        complete: layer.hasAllColumns(),
        columns,
        color: hex(layer.config.color),
        opacity: visConfig.opacity,
        color_field: layer.config.colorField?.name ?? null,
        stroke_color_field: layer.config.strokeColorField?.name ?? null,
        size_field: layer.config.sizeField?.name ?? null,
        height_field: layer.config.heightField?.name ?? null,
        weight_field: layer.config.weightField?.name ?? null,
        palette: palette
            ? { name: palette.name, type: palette.type, color_blind_safe: palette.colorBlindSafe }
            : { name: visConfig.colorRange?.name ?? null, type: visConfig.colorRange?.type ?? null, color_blind_safe: null },
        radius: visConfig.radius ?? null,
        thickness: visConfig.thickness ?? null,
        world_unit_size: visConfig.worldUnitSize ?? null,
        cluster_radius: visConfig.clusterRadius ?? null,
        enable_3d: visConfig.enable3d ?? null,
        bounds: layer.meta?.bounds ?? null,
    };
}

// The point positions a layer draws: coordinate column pairs, or point geometries (GeoJSON or WKT).
function points(layer, data) {
    const index = (name) => data.fields.find((field) => field.name === name)?.fieldIdx;
    const result = [];
    [["lat", "lng"], ["lat0", "lng0"], ["lat1", "lng1"]]
        .filter(([lat, lng]) => layer.columns[lat] && layer.columns[lng])
        .forEach(([lat, lng]) => {
            const [latIndex, lngIndex] = [index(layer.columns[lat]), index(layer.columns[lng])];
            data.rows.forEach((row) => result.push([Number(row[lngIndex]), Number(row[latIndex])]));
        });
    if (layer.columns.geojson) {
        const geometryIndex = index(layer.columns.geojson);
        data.rows.forEach((row) => {
            const value = row[geometryIndex];
            const geometry = value?.geometry ?? value;
            const wkt = typeof value === "string" && /^\s*POINT\s*\(\s*(\S+)\s+(\S+)\s*\)/i.exec(value);
            if (geometry?.type === "Point") {
                result.push(geometry.coordinates.slice(0, 2));
            } else if (wkt) {
                result.push([Number(wkt[1]), Number(wkt[2])]);
            }
        });
    }
    return result.filter(([lng, lat]) => Number.isFinite(lng) && Number.isFinite(lat));
}

// Whether the opening view shows any of the data: a point on screen for point data, else overlapping bounds.
function shown(mapState, layers, data) {
    const viewport = new kepler.Viewport({ ...VIEWPORT, ...mapState });
    const positions = layers.flatMap((layer) => points(layer, data));
    const bounds = layers.map((layer) => layer.bounds).filter(Boolean);
    let result = null;
    if (positions.length > 0) {
        result = positions.some((position) => {
            const [x, y] = viewport.project(position);
            return x >= 0 && x <= VIEWPORT.width && y >= 0 && y <= VIEWPORT.height;
        });
    } else if (bounds.length > 0) {
        const data = [
            Math.min(...bounds.map((b) => b[0])),
            Math.min(...bounds.map((b) => b[1])),
            Math.max(...bounds.map((b) => b[2])),
            Math.max(...bounds.map((b) => b[3])),
        ];
        const corners = viewport.getBounds();
        const view = [
            Math.min(...corners.map((c) => c[0])),
            Math.min(...corners.map((c) => c[1])),
            Math.max(...corners.map((c) => c[0])),
            Math.max(...corners.map((c) => c[1])),
        ];
        result = data[0] <= view[2] && data[2] >= view[0] && data[1] <= view[3] && data[3] >= view[1];
    }
    return result;
}

function classify(message) {
    const match = WARNINGS.find(([pattern]) => pattern.test(message));
    const track = match ? Number(match[0].exec(message)[1]) - 1 : undefined;
    return {
        code: match ? match[1] : "kepler_message",
        severity: match ? match[2] : "minor",
        message: message.slice(0, 300),
        ...(Number.isInteger(track) ? { track } : {}),
    };
}

// A track that holds only defaults, as galaxy-charts writes one for a config with no tracks: it asks for no layer.
function implicit(plugin, track) {
    return JSON.stringify(track) === JSON.stringify(runtime.parseValues(plugin.tracks, {}));
}

// Request-independent: does each configured track open as a kepler layer, with the fields it names in effect?
// A track of defaults only is not configured: kepler skipping it and choosing layers itself is not a failure.
function problems(plugin, config, mapperMessages, stateMessages, built, layers) {
    const tracks = config.tracks || [];
    const unset = new Set(tracks.map((track, index) => (implicit(plugin, track) ? index : -1)).filter((index) => index >= 0));
    const result = [...mapperMessages, ...stateMessages].map(classify).map((problem) => (unset.has(problem.track) ? { ...problem, severity: "minor" } : problem));
    const byId = Object.fromEntries(layers.map((layer) => [layer.id, layer]));
    built.forEach((layer) => {
        const index = Number(layer.id.replace("galaxy_layer_", ""));
        const loaded = byId[layer.id];
        if (!loaded) {
            result.push({ code: "layer_rejected", severity: "material", track: index, message: `kepler did not load the layer for track ${index + 1}` });
        } else if (!loaded.complete) {
            result.push({ code: "layer_incomplete", severity: "material", track: index, message: `the layer for track ${index + 1} lacks position columns` });
        } else {
            const track = tracks[index] || {};
            const inner = track.position?.layer || {};
            const named = TRACK_FIELDS.map((key) => [key, key === "color_field" ? track.color_field : inner[key]]).filter(([, name]) => name);
            const used = new Set(CHANNELS.map((channel) => loaded[channel.replace(/[A-Z]/g, (c) => "_" + c.toLowerCase())]).filter(Boolean));
            named
                .filter(([, name]) => !used.has(name))
                .forEach(([key, name]) => {
                    result.push({ code: "field_unused", severity: "minor", track: index, message: `${key} ${name} has no effect on a ${loaded.type} layer` });
                });
        }
    });
    const substitutes = layers.filter((layer) => !layer.id.startsWith("galaxy_layer_"));
    if (substitutes.length > 0) {
        const severity = tracks.length > unset.size ? "material" : "minor";
        result.push({ code: "layers_auto_created", severity, message: `kepler created ${substitutes.length} layer(s) of its own` });
    }
    return result;
}

export async function render(plugin, config, file) {
    const dataset = loadDataset(file);
    const fields = dataset.data.fields;
    const built = await captured(() => {
        const { settings, tracks } = mapper.parseInputs(plugin, config);
        const keplerConfig = mapper.buildKeplerConfig({
            dataId: dataset.info.id,
            fields,
            pairs: kepler.table.findPointFieldPairs(fields),
            settings,
            tracks,
        });
        return { settings, keplerConfig };
    });
    const { settings, keplerConfig } = built.value;
    const state = await captured(() => keplerState(dataset, keplerConfig, settings));
    const map = state.value;
    const layers = map.visState.layers.map(layerView);
    const tooltip = map.visState.interactionConfig.tooltip;
    const fitted = keplerConfig.config.mapState?.latitude === undefined;
    const mapState = {
        latitude: map.mapState.latitude,
        longitude: map.mapState.longitude,
        zoom: map.mapState.zoom,
        pitch: map.mapState.pitch,
        bearing: map.mapState.bearing,
    };
    const view = {
        layers: layers.map(({ bounds, ...layer }) => layer),
        view: { ...mapState, fitted, shows_data: shown(mapState, layers, dataset.data) },
        map_style: map.mapStyle.styleType,
        tooltip: tooltip.enabled ?(tooltip.config.fieldsToShow[dataset.info.id] || []).map((field) => field.name) : [],
        read_only: map.uiState.readOnly === true,
    };
    const automatic = layers.some((layer) => !layer.id.startsWith("galaxy_layer_"));
    return {
        view,
        layers: layers.length === 0 ? "none" : automatic ? "automatic" : "explicit",
        problems: problems(plugin, config, built.messages, state.messages, keplerConfig.config.visState.layers, layers),
    };
}
