// Loaded into the agent's process with --import: URLs the bench pins, such as a genome list an option source names,
// are answered from their files, as the agent fetches them directly rather than through Galaxy.
import { readFileSync } from "node:fs";

const pinned = JSON.parse(process.env.BENCH_URLS || "{}");
const original = globalThis.fetch;

globalThis.fetch = async (input, init) => {
    const url = typeof input === "string" ? input : input instanceof URL ? input.href : input.url;
    return url in pinned
        ? new Response(readFileSync(pinned[url]), { status: 200, headers: { "content-type": "application/json" } })
        : original(input, init);
};
