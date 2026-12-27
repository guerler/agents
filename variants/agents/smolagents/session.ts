import { spawn } from "node:child_process";
import { createHash } from "node:crypto";
import { existsSync, mkdirSync, readFileSync, renameSync, writeFileSync } from "node:fs";
import { basename } from "node:path";
import { createInterface } from "node:readline";
import { fileURLToPath } from "node:url";

import {
  allOperations,
  createGalaxyContext,
  describeOperation,
  laxenLikePydantic,
  runWithEnvelope,
  spellParamNames,
  type AnyOperation,
} from "@galaxyproject/galaxy-ops/browser";
import { loadPyodide, type PyodideInterface } from "pyodide";

import { OLIT_OPERATIONS } from "../../../olit/src/agent/operations";
import { connectGalaxy, connectWeb } from "./galaxy";
import { galaxyTools } from "./galaxy-extras";
import { LOCAL_OPERATIONS } from "./operations";
import { defaultEndpoint, PROVIDERS, resolve, type LlmConfig, type Target } from "./providers";
import { pythonTool } from "./python";
import { nodePython, pyodideDir } from "./python-node";
import { Outcome, rendered, type AgentTool as OwnTool, type Context } from "./tool";

interface Config extends LlmConfig {
  galaxy_root: string;
  galaxy_key?: string;
  capabilities?: string[];
  withhold_tools?: string[];
  history_id?: string;
  dataset_id?: string;
  instructions?: string;
  max_steps?: number;
}

type Design = { name: string; tools?: string[] };

declare const __DESIGN__: Design;

const MAX_STEPS = 100;
const RESULT_CHARACTERS = 100_000;
const RETRIES = 3;
const TRANSIENT = /^(429|5\d\d)\b|fetch failed|ECONNRESET|ETIMEDOUT|socket hang up/i;
const AGENT_PY = new URL("../../variants/agents/smolagents/agent.py", import.meta.url);
const PACKAGES = new URL("../../variants/agents/smolagents/packages.json", import.meta.url);
const WHEELS = fileURLToPath(new URL("../wheels/", import.meta.url));

const OWN: OwnTool[] = [pythonTool(), ...galaxyTools()].filter((t) =>
  (__DESIGN__.tools ?? []).includes(t.name),
);

for (const name of __DESIGN__.tools ?? []) {
  if (!OWN.some((t) => t.name === name)) {
    throw new Error(`a design's tools are among run_python, ${galaxyTools().map((t) => t.name).join(", ")}`);
  }
}

const OPERATIONS: AnyOperation[] = [...allOperations, ...LOCAL_OPERATIONS, ...OLIT_OPERATIONS];

const snake = (key: string) => key.replace(/[A-Z]/g, (c) => `_${c.toLowerCase()}`);
const fields = (op: AnyOperation) =>
  Object.entries(op.input).map(([key, field]) => [snake(key), key, field] as const);
const capability = (op: AnyOperation) => (op.readOnly === false ? "write" : "read");

function parameters(op: AnyOperation) {
  const properties: Record<string, unknown> = {};
  const required: string[] = [];
  for (const [name, , field] of fields(op)) {
    const { $schema: _dialect, ...schema } = field.toJSONSchema({ io: "input" }) as Record<string, unknown>;
    properties[name] = schema;
    if (!field.safeParse(undefined).success) required.push(name);
  }
  return { type: "object", properties, ...(required.length ? { required } : {}) };
}

function offered(config: Config) {
  const granted = new Set(config.capabilities ?? ["read", "write"]);
  const withheld = new Set(config.withhold_tools ?? []);
  return OPERATIONS.filter((op) => granted.has(capability(op)) && !withheld.has(op.name));
}

function ownTools(config: Config) {
  const granted = new Set(config.capabilities ?? ["read", "write", "local"]);
  const withheld = new Set(config.withhold_tools ?? []);
  return OWN.filter((t) => granted.has(t.capability ?? "read") && !withheld.has(t.name));
}

function runner(ops: AnyOperation[], config: Config) {
  const ctx = createGalaxyContext({
    baseUrl: config.galaxy_root.replace(/\/$/, ""),
    apiKey: config.galaxy_key ?? "",
  });
  const byName = new Map(ops.map((op) => [op.name, op]));
  return async (name: string, args: string) => {
    const op = byName.get(name)!;
    const shape = Object.fromEntries(fields(op).map(([n, , field]) => [n, field]));
    const given = laxenLikePydantic(shape, JSON.parse(args) as Record<string, unknown>);
    const parsed = fields(op).map(([n, key, field]) => [n, key, field.safeParse(given[n])] as const);
    const invalid = parsed.filter(([, , result]) => !result.success);
    const envelope = invalid.length
      ? {
          success: false,
          errorKind: "validation",
          message: invalid.map(([n, , result]) => `${n}: ${result.error?.issues[0]?.message}`).join("; "),
        }
      : await runWithEnvelope(
          op,
          Object.fromEntries(parsed.map(([, key, result]) => [key, result.data])) as never,
          ctx,
        );
    const text = JSON.stringify(envelope);
    return text.length > RESULT_CHARACTERS
      ? `${text.slice(0, RESULT_CHARACTERS)}\n[truncated: ${text.length} characters in all]`
      : text;
  };
}

function ownRunner(own: OwnTool[], config: Config) {
  const ctx: Context = {
    galaxy: connectGalaxy({ root: config.galaxy_root.replace(/\/$/, ""), key: config.galaxy_key }),
    web: connectWeb(),
    python: nodePython(),
    artifacts: { prior: [], produced: [] },
  };
  const byName = new Map(own.map((t) => [t.name, t]));
  return async (name: string, args: string) => {
    const value = await byName.get(name)!.run(JSON.parse(args), ctx);
    return value instanceof Outcome ? value.text : rendered({ data: value });
  };
}

function completer(target: Target, endpoint: string) {
  const url = `${endpoint.replace(/\/$/, "")}/chat/completions`;
  const headers: Record<string, string> = { "content-type": "application/json" };
  if (target.apiKey) headers.authorization = `Bearer ${target.apiKey}`;
  const once = async (body: string) => {
    let reply: { status: number; text: string };
    try {
      const response = await fetch(url, { method: "POST", headers, body });
      reply = { status: response.status, text: await response.text() };
    } catch (error) {
      reply = { status: 0, text: String((error as Error)?.message ?? error) };
    }
    return reply;
  };
  return async (body: string) => {
    const request = JSON.parse(body);
    if (target.maxTokens) request.max_tokens = target.maxTokens;
    const sent = JSON.stringify(request);
    let reply = await once(sent);
    let retries = 0;
    const failed = () => reply.status !== 200 && TRANSIENT.test(`${reply.status || reply.text}`);
    while (retries < RETRIES && failed()) {
      retries += 1;
      await new Promise((r) => setTimeout(r, 2000 * 2 ** retries));
      reply = await once(sent);
    }
    return reply.status === 200
      ? reply.text
      : JSON.stringify({ error: `${reply.status || ""} ${reply.text}`.trim().slice(0, 2000) });
  };
}

interface Wheel {
  url: string;
  sha256: string;
}

async function wheel({ url, sha256 }: Wheel) {
  const path = `${WHEELS}${basename(url)}`;
  const matches = (data: Uint8Array) => createHash("sha256").update(data).digest("hex") === sha256;
  let data: Uint8Array | undefined = existsSync(path) ? readFileSync(path) : undefined;
  if (!data || !matches(data)) {
    const response = await fetch(url);
    if (!response.ok) throw new Error(`${url} answered ${response.status}`);
    data = new Uint8Array(await response.arrayBuffer());
    if (!matches(data)) throw new Error(`${url} does not match its sha256`);
    mkdirSync(WHEELS, { recursive: true });
    writeFileSync(`${path}.${process.pid}`, data);
    renameSync(`${path}.${process.pid}`, path);
  }
  return { name: basename(url), data };
}

async function install(py: PyodideInterface, messageCallback: (s: string) => void) {
  const packages = JSON.parse(readFileSync(PACKAGES, "utf8")) as { pyodide: string[]; wheels: Wheel[] };
  const wheels = await Promise.all(packages.wheels.map(wheel));
  await py.loadPackage(packages.pyodide, { messageCallback });
  py.FS.mkdirTree("/wheels");
  for (const { name, data } of wheels) py.FS.writeFile(`/wheels/${name}`, data);
  const files = wheels.map(({ name }) => `emfs:/wheels/${name}`);
  await py.pyimport("micropip").install.callKwargs(files, { deps: false });
}

function instructions(config: Config) {
  const lines = [
    "You are an assistant for a user of Galaxy, the data analysis platform. Use the tools to answer the user's " +
      "requests and to carry them out in Galaxy. Galaxy ids are the encoded strings Galaxy returns: pass them back " +
      "exactly. Reply to the user in chat.",
  ];
  if (config.history_id) lines.push(`The user's current history is ${config.history_id}.`);
  if (config.dataset_id) lines.push(`The user opened this from dataset ${config.dataset_id}.`);
  if (config.instructions) lines.push(config.instructions);
  return lines.join("\n\n");
}

class Session {
  private turns = 0;
  private readonly messages: unknown[] = [];
  private readonly id = `smolagents-${Date.now().toString(36)}`;

  private constructor(private readonly py: PyodideInterface) {}

  static async open(config: Config) {
    const target = resolve(config, process.env);
    const endpoint = target.baseUrl ?? (await defaultEndpoint(target.provider));
    if (!endpoint) throw new Error(`${target.provider.id} has no OpenAI-compatible endpoint`);
    const ops = offered(config);
    const own = ownTools(config);
    const runOperation = runner(ops, config);
    const runOwn = ownRunner(own, config);
    const call = (name: string, args: string) =>
      own.some((t) => t.name === name) ? runOwn(name, args) : runOperation(name, args);
    const write = (s: string) => process.stderr.write(`${s}\n`);
    const py = await loadPyodide({ indexURL: `${pyodideDir()}/`, stdout: write, stderr: write });
    py.registerJsModule("bridge", { complete: completer(target, endpoint), call });
    await install(py, write);
    py.runPython(readFileSync(AGENT_PY, "utf8"));
    const tools = [
      ...ops.map((op) => ({
        name: op.name,
        description: spellParamNames(describeOperation(op), op.input, snake),
        parameters: parameters(op),
      })),
      ...own.map((t) => ({ name: t.name, description: t.description, parameters: t.parameters })),
    ];
    py.globals.get("open_session")(
      JSON.stringify(tools),
      target.model,
      instructions(config),
      config.max_steps || MAX_STEPS,
    );
    return new Session(py);
  }

  async turn(text: string) {
    this.py.globals.set("task", text);
    this.py.globals.set("first", this.turns === 0);
    this.turns += 1;
    const out = JSON.parse(await this.py.runPythonAsync("turn(task, first)"));
    this.messages.push(...out.messages);
    const from = this.messages.length - out.messages.length;
    const entries = out.messages.map((m: unknown, i: number) => ({ id: from + i + 1, kind: "message", model: [m] }));
    return out.status === "answered"
      ? { status: "answered", entries }
      : { status: "unanswered", reason: out.reason, entries };
  }

  settle() {
    return { settled: [], pending: 0, entries: [] };
  }

  export() {
    return {
      session: { id: this.id, title: "" },
      messages: [
        { role: "system", content: this.py.runPython("system_prompt()") },
        ...this.messages,
      ],
    };
  }
}

function describe() {
  return {
    schema: 1,
    agent: __DESIGN__.name,
    tools: Object.fromEntries([
      ...OPERATIONS.map((op) => [op.name, { capability: capability(op), params: Object.keys(op.input).map(snake) }]),
      ...OWN.map((t) => [
        t.name,
        {
          capability: t.capability ?? "read",
          params: Object.keys((t.parameters as { properties?: object }).properties ?? {}),
        },
      ]),
    ]),
    policy: { loop: { max_steps: MAX_STEPS, tool_execution: "sequential" } },
    providers: Object.fromEntries(
      PROVIDERS.map((p) => [p.id, { base_url: p.baseUrl ?? null, auth_env: p.authEnv ?? null }]),
    ),
    record: { starter: "", resume_tool: null },
    session_config: { withhold_tools: "names of tools the session leaves out" },
    prompt: instructions({ galaxy_root: "" }),
  };
}

const write = (value: unknown) => process.stdout.write(`${JSON.stringify(value)}\n`);

async function serve() {
  let session: Session | undefined;
  for await (const line of createInterface({ input: process.stdin })) {
    if (!line.trim()) continue;
    const request = JSON.parse(line);
    try {
      if (request.op === "create") {
        session = await Session.open(request.config);
        write({ result: {} });
      } else if (request.op === "turn") {
        write({ result: await session!.turn(request.text) });
      } else if (request.op === "settle") {
        write({ result: session!.settle() });
      } else if (request.op === "restart" || request.op === "recover") {
        write({ error: `the smolagents agent keeps no record to ${request.op} from` });
      } else if (request.op === "export") {
        write({ result: session!.export() });
      } else if (request.op === "close") {
        break;
      }
    } catch (error) {
      write({ error: String((error as Error)?.message ?? error) });
    }
  }
}

function withSuspension() {
  return new Promise<number>((done) => {
    const child = spawn(
      process.execPath,
      ["--experimental-wasm-jspi", ...process.execArgv, ...process.argv.slice(1)],
      { stdio: "inherit" },
    );
    child.on("exit", (code) => done(code ?? 1));
  });
}

async function main() {
  console.log = console.info = (...parts: unknown[]) => console.error(...parts);
  let code = 0;
  if (process.argv.includes("--describe")) {
    write(describe());
  } else if (typeof (WebAssembly as { Suspending?: unknown }).Suspending === "function") {
    await serve();
  } else {
    code = await withSuspension();
  }
  return code;
}

main().then((code) => process.stdout.write("", () => process.exit(code)));
