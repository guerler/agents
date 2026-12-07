// The NGL side of the config benchmark: the settings as galaxy-charts resolves them, checked against NGL itself.
// The plugin hands its settings to NGL in Plugin.vue; this module does not run that code. It parses the structure
// with the plugin's NGL in Node and asks NGL's registries whether the chosen representation, color scheme and
// assembly exist. WebGL drawing is not run.
import { existsSync, readFileSync } from "node:fs";
import { createRequire } from "node:module";
import path from "node:path";

export const levels = ["charts-config", "ngl-structure"];

const PEEK = 5;
const DEFAULT_ASSEMBLIES = ["default", ""];

let runtime, ngl;
const structures = new Map();

globalThis.FileReader ??= class {
    readAsArrayBuffer(blob) {
        blob.arrayBuffer().then((result) => {
            this.result = result;
            this.onload?.({ target: this });
        });
    }
    readAsText(blob) {
        blob.text().then((result) => {
            this.result = result;
            this.onload?.({ target: this });
        });
    }
};

export async function setup(pluginRoot, chartsRuntime) {
    runtime = chartsRuntime;
    const require = createRequire(path.join(pluginRoot, "package.json"));
    const module = await import(require.resolve("ngl"));
    ngl = module.default ?? module;
}

function metadata(file) {
    return existsSync(`${file}.metadata.json`) ? JSON.parse(readFileSync(`${file}.metadata.json`, "utf8")) : {};
}

export function profile(file) {
    const lines = readFileSync(file, "utf8").split("\n");
    return { extension: path.extname(file).slice(1), ...metadata(file), peek: lines.slice(0, PEEK).join("\n") };
}

async function structure(file) {
    if (!structures.has(file)) {
        structures.set(file, await ngl.autoLoad(new Blob([readFileSync(file)]), { ext: "pdb" }));
    }
    return structures.get(file);
}

export async function render(plugin, config, file) {
    const settings = runtime.parseValues(plugin.settings, config.settings ?? {});
    const loaded = await structure(file);
    const assemblies = Object.keys(loaded.biomolDict);
    const problems = [];
    if (!ngl.RepresentationRegistry.get(settings.mode)) {
        problems.push({ code: "representation_unknown", severity: "material", message: `NGL has no representation ${JSON.stringify(settings.mode)}` });
    }
    if (!ngl.ColormakerRegistry.hasScheme(settings.colorscheme)) {
        problems.push({ code: "color_scheme_unknown", severity: "material", message: `NGL has no color scheme ${JSON.stringify(settings.colorscheme)}` });
    }
    if (!DEFAULT_ASSEMBLIES.includes(settings.assembly) && !assemblies.includes(settings.assembly)) {
        problems.push({ code: "assembly_missing", severity: "material", message: `the structure defines no assembly ${JSON.stringify(settings.assembly)}` });
    }
    const view = {
        settings,
        representation: {
            type: settings.mode,
            color: settings.colorscheme,
            radius: settings.radius,
            opacity: settings.opacity,
            assembly: settings.assembly,
        },
        stage: {
            background: settings.backcolor,
            quality: settings.quality,
            spin: String(settings.spin).toLowerCase() === "true",
        },
    };
    return { view, layers: "explicit", problems };
}
