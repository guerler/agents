import { readFileSync } from "node:fs";
import { findPackageJSON } from "node:module";
import { dirname, join } from "node:path";
import { createInterface } from "node:readline";
import { pathToFileURL } from "node:url";

const registry = pathToFileURL(process.argv[2]).href;
const manifest = findPackageJSON("@galaxyproject/galaxy-ops", registry);
const browser = join(dirname(manifest), JSON.parse(readFileSync(manifest, "utf8")).exports["./browser"].import);

const { OLIT_OPERATIONS } = await import(registry);
const exported = async (bundles) => {
    const found = [];
    for (const bundle of bundles) {
        found.push(...Object.values(await import(pathToFileURL(bundle).href)));
    }
    return found;
};
const shipped = await exported(JSON.parse(process.argv[3] || "[]"));
const replacing = await exported(process.argv.slice(4));
const { allOperations, createGalaxyContext, describeOperation, laxenLikePydantic, runWithEnvelope, spellParamNames } =
    await import(pathToFileURL(browser).href);
const isOperation = (value) => typeof value?.name === "string" && typeof value.run === "function" && value.input;
const built = new Map(
    [...allOperations, ...OLIT_OPERATIONS, ...shipped.filter(isOperation)].map((op) => [op.name, op]),
);
const operations = new Map([...built, ...replacing.filter(isOperation).map((op) => [op.name, op])]);
const snake = (key) => key.replace(/[A-Z]/g, (c) => `_${c.toLowerCase()}`);
const fields = (op) => Object.entries(op.input).map(([key, field]) => [snake(key), key, field]);

function definition(op) {
    const properties = {};
    const required = [];
    for (const [name, , field] of fields(op)) {
        const { $schema: _dialect, ...schema } = field.toJSONSchema({ io: "input" });
        properties[name] = schema;
        if (!field.safeParse(undefined).success) required.push(name);
    }
    return {
        name: op.name,
        description: spellParamNames(describeOperation(op), op.input, snake),
        parameters: { type: "object", properties, ...(required.length ? { required } : {}), additionalProperties: false },
    };
}

async function run({ operation, arguments: given, galaxy, key, olit, unprojected }) {
    const op = (olit ? built : operations).get(operation);
    if (given === undefined) return { definition: definition(op) };
    const args = laxenLikePydantic(Object.fromEntries(fields(op).map(([name, , field]) => [name, field])), given);
    const parsed = fields(op).map(([name, key, field]) => [name, key, field.safeParse(args[name])]);
    const invalid = parsed.filter(([, , result]) => !result.success);
    let state = null;
    const kept = { ...op, run: async (input, ctx) => (state = await op.run(input, ctx)) };
    const envelope = invalid.length
        ? {
              success: false,
              errorKind: "validation",
              message: invalid.map(([name, , result]) => `${name}: ${result.error.issues[0].message}`).join("; "),
          }
        : await runWithEnvelope(
              kept,
              Object.fromEntries(parsed.map(([, key, result]) => [key, result.data])),
              createGalaxyContext({ baseUrl: galaxy.replace(/\/$/, ""), apiKey: key }),
          );
    return { text: JSON.stringify(envelope), envelope, ...(unprojected ? { state } : {}) };
}

for await (const line of createInterface({ input: process.stdin })) {
    const reply = await run(JSON.parse(line)).catch((error) => ({ error: String(error?.stack ?? error) }));
    process.stdout.write(JSON.stringify(reply) + "\n");
}
