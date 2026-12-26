import { createInterface } from "node:readline";

import { olitFlavor } from "../../../olit/src/agent/flavor";
import { olitLayout } from "../../../olit/src/agent/layout";
import { describe } from "./describe";
import { Headless } from "./headless";
import { nodePython } from "./python-node";

type Design = { name: string; withhold?: string[] };

declare const __DESIGN__: Design;

const WITHHELD = __DESIGN__.withhold ?? [];

const write = (value: unknown) => process.stdout.write(`${JSON.stringify(value)}\n`);

console.log = console.info = (...parts: unknown[]) => console.error(...parts);

let session: Headless | undefined;
let accepted: string[] = [];

async function described() {
  const root = process.argv[process.argv.indexOf("--root") + 1] ?? process.cwd();
  const full = await describe(olitLayout(root), olitFlavor);
  const tools = Object.fromEntries(Object.entries(full.tools).filter(([name]) => !WITHHELD.includes(name)));
  return { ...full, tools };
}

async function main() {
  if (process.argv.includes("--describe")) {
    process.stdout.write(`${JSON.stringify(await described(), null, 2)}\n`);
    return;
  }
  for await (const line of createInterface({ input: process.stdin })) {
    if (!line.trim()) {
      continue;
    }
    const request = JSON.parse(line);
    try {
      if (request.op === "create") {
        const withhold = [...new Set([...(request.config.withhold_tools ?? []), ...WITHHELD])];
        session = await Headless.open(
          { ...request.config, withhold_tools: withhold },
          {
            python: nodePython(),
            env: process.env,
            flavor: olitFlavor,
            confirm: (title) => accepted.includes(title),
          },
        );
        write({ result: {} });
      } else if (request.op === "turn") {
        accepted = Array.isArray(request.confirm) ? request.confirm : [];
        try {
          write({ result: await session!.turn(request.text) });
        } finally {
          accepted = [];
        }
      } else if (request.op === "settle") {
        write({ result: await session!.settle(Number(request.timeout) || 600) });
      } else if (request.op === "restart") {
        write({ result: { records: await session!.restart() } });
      } else if (request.op === "recover") {
        await session!.recover(request.page_id ?? undefined);
        write({ result: {} });
      } else if (request.op === "export") {
        write({ result: await session!.export(request.title ?? "") });
      } else if (request.op === "close") {
        break;
      }
    } catch (err) {
      write({ error: String((err as Error)?.message ?? err) });
    }
  }
  await session?.close();
}

void main().then(() => {
  process.stdout.write("", () => process.exit(0));
});
