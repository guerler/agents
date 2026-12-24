import { readFileSync } from "node:fs";
import { findPackageJSON } from "node:module";
import { basename, dirname, join, resolve } from "node:path";
import { pathToFileURL } from "node:url";

const [root, source, out, beside] = process.argv.slice(2).map((path) => resolve(path));
const olit = join(root, "olit");
const placed = join(beside ?? join(olit, "src", "agent", "operations"), "__placed__.ts");
const SHARED = /^(@galaxyproject\/galaxy-ops(\/.*)?|vega|vega-lite|pyodide(\/.*)?)$/;

const manifest = findPackageJSON("vite", pathToFileURL(join(olit, "package.json")).href);
const entry = JSON.parse(readFileSync(manifest, "utf8")).exports["."];
const { build } = await import(pathToFileURL(join(dirname(manifest), entry.import ?? entry)).href);

const copied = {
    name: "copied-into-olit",
    enforce: "pre",
    async resolveId(id, importer, options) {
        let found = null;
        if (id === placed) {
            found = placed;
        } else if (SHARED.test(id)) {
            const resolved = await this.resolve(id, importer, { ...options, skipSelf: true });
            found = resolved && { id: resolved.id, external: "absolute" };
        }
        return found;
    },
    load(id) {
        return id === placed ? readFileSync(source, "utf8") : null;
    },
};

await build({
    configFile: false,
    root: olit,
    publicDir: false,
    logLevel: "error",
    plugins: [copied],
    define: { __DESIGN__: process.env.BUNDLE_DESIGN ?? "undefined", "import.meta.main": "false" },
    build: {
        ssr: placed,
        outDir: dirname(out),
        emptyOutDir: false,
        target: "node22",
        rollupOptions: { output: { entryFileNames: basename(out), inlineDynamicImports: true } },
    },
    ssr: { noExternal: true },
});
