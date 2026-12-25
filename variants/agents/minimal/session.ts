import { createInterface } from "node:readline";

import { Agent, type AgentMessage, type AgentTool } from "@earendil-works/pi-agent-core";
import { createAssistantMessageEventStream } from "@earendil-works/pi-ai";
import {
  allOperations,
  createGalaxyContext,
  describeOperation,
  laxenLikePydantic,
  runWithEnvelope,
  spellParamNames,
  type AnyOperation,
} from "@galaxyproject/galaxy-ops/browser";

import { OLIT_OPERATIONS } from "../../../olit/src/agent/operations";
import { VISUALIZATION_TERM } from "../../../olit/src/agent/prompt";
import { galaxyTools } from "./galaxy-extras";
import { connectGalaxy, connectWeb } from "./galaxy";
import { connect } from "./model";
import { LOCAL_OPERATIONS } from "./operations";
import { pythonTool } from "./python";
import { nodePython } from "./python-node";
import { Outcome, rendered, type AgentTool as OwnTool, type Context } from "./tool";
import { PROVIDERS, resolve, type LlmConfig } from "./providers";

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

const MAX_STEPS = 100;
const RESULT_CHARACTERS = 100_000;
const RETRIES = 3;
const TRANSIENT = /^(429|5\d\d)\b|fetch failed|ECONNRESET|ETIMEDOUT|socket hang up/i;

type Design = { name: string; prompt?: string[]; tools?: string[] };

declare const __DESIGN__: Design;

const SECTIONS: Record<string, string> = { visualizations: VISUALIZATION_TERM };

for (const section of __DESIGN__.prompt ?? []) {
  if (!(section in SECTIONS)) {
    throw new Error(`a design's prompt sections are among ${Object.keys(SECTIONS).join(", ")}`);
  }
}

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
    const { $schema: _dialect, ...schema } = field.toJSONSchema({
      io: "input",
    }) as Record<string, unknown>;
    properties[name] = schema;
    if (!field.safeParse(undefined).success) required.push(name);
  }
  return {
    type: "object",
    properties,
    ...(required.length ? { required } : {}),
  };
}

function offered(config: Config) {
  const granted = new Set(config.capabilities ?? ["read", "write"]);
  const withheld = new Set(config.withhold_tools ?? []);
  return OPERATIONS.filter((op) => granted.has(capability(op)) && !withheld.has(op.name));
}

function tool(op: AnyOperation, config: Config): AgentTool<any> {
  const shape = Object.fromEntries(fields(op).map(([name, , field]) => [name, field]));
  const ctx = createGalaxyContext({
    baseUrl: config.galaxy_root.replace(/\/$/, ""),
    apiKey: config.galaxy_key ?? "",
  });
  return {
    name: op.name,
    label: op.name,
    description: spellParamNames(describeOperation(op), op.input, snake),
    parameters: parameters(op),
    async execute(_id, params) {
      const given = laxenLikePydantic(shape, (params ?? {}) as Record<string, unknown>);
      const parsed = fields(op).map(
        ([name, key, field]) => [name, key, field.safeParse(given[name])] as const,
      );
      const invalid = parsed.filter(([, , result]) => !result.success);
      const envelope = invalid.length
        ? {
            success: false,
            errorKind: "validation",
            message: invalid
              .map(([name, , result]) => `${name}: ${result.error?.issues[0]?.message}`)
              .join("; "),
          }
        : await runWithEnvelope(
            op,
            Object.fromEntries(parsed.map(([, key, result]) => [key, result.data])) as never,
            ctx,
          );
      const text = JSON.stringify(envelope);
      const artifact = (envelope as { data?: { artifact?: unknown } }).data?.artifact;
      return {
        content: [
          {
            type: "text",
            text:
              text.length > RESULT_CHARACTERS
                ? `${text.slice(0, RESULT_CHARACTERS)}\n[truncated: ${text.length} characters in all]`
                : text,
          },
        ],
        details: artifact ? { artifacts: [artifact] } : {},
      };
    },
  };
}

function own(t: OwnTool, ctx: Context): AgentTool<any> {
  return {
    name: t.name,
    label: t.name,
    description: t.description,
    parameters: t.parameters as never,
    async execute(_id, params) {
      const value = await t.run(params ?? {}, ctx);
      const text = value instanceof Outcome ? value.text : rendered({ data: value });
      return { content: [{ type: "text", text }], details: {} };
    },
  };
}

function ownTools(config: Config): AgentTool<any>[] {
  const granted = new Set(config.capabilities ?? ["read", "write", "local"]);
  const withheld = new Set(config.withhold_tools ?? []);
  const offered = OWN.filter((t) => granted.has(t.capability ?? "read") && !withheld.has(t.name));
  if (!offered.length) return [];
  const ctx: Context = {
    galaxy: connectGalaxy({ root: config.galaxy_root.replace(/\/$/, ""), key: config.galaxy_key }),
    web: connectWeb(),
    python: nodePython(),
    artifacts: { prior: [], produced: [] },
  };
  return offered.map((t) => own(t, ctx));
}

function prompt(config: Config) {
  const lines = [
    "You are an assistant for a user of Galaxy, the data analysis platform. Use the tools to answer the user's " +
      "requests and to carry them out in Galaxy. Galaxy ids are the encoded strings Galaxy returns: pass them back " +
      "exactly. Reply to the user in chat.",
    ...(__DESIGN__.prompt ?? []).map((section) => SECTIONS[section]),
  ];
  if (config.history_id) lines.push(`The user's current history is ${config.history_id}.`);
  if (config.dataset_id) lines.push(`The user opened this from dataset ${config.dataset_id}.`);
  if (config.instructions) lines.push(config.instructions);
  return lines.join("\n\n");
}

const transient = (message: { stopReason?: string; errorMessage?: string }) =>
  message.stopReason === "error" && TRANSIENT.test(message.errorMessage ?? "");

async function retried(attempt: () => Promise<any>) {
  let result = await attempt();
  let retries = 0;
  while (retries < RETRIES && transient(result.final)) {
    retries += 1;
    await new Promise((r) => setTimeout(r, 2000 * 2 ** retries));
    result = await attempt();
  }
  return result;
}

class Session {
  private handed = 0;
  private readonly id = `minimal-${Date.now().toString(36)}`;

  private constructor(
    private readonly agent: Agent,
    private readonly maxSteps: number,
  ) {}

  static async open(config: Config) {
    const target = resolve(config, process.env);
    const connection = await connect(target, process.env);
    const model = connection.models.getModel(connection.model.provider, connection.model.modelId);
    const stream = connection.models.streamSimple;
    const agent = new Agent({
      initialState: {
        systemPrompt: prompt(config),
        model,
        tools: [...offered(config).map((op) => tool(op, config)), ...ownTools(config)],
        messages: [],
      },
      toolExecution: "sequential",
      streamFn: async (m: any, context: any, options: any) => {
        const { events, final } = await retried(async () => {
          const s = stream(m, context, options);
          const seen: unknown[] = [];
          for await (const event of s) seen.push(event);
          return { events: seen, final: await s.result() };
        });
        const out = createAssistantMessageEventStream();
        for (const event of events) out.push(event as never);
        out.end(final);
        return out;
      },
    } as any);
    return new Session(agent, config.max_steps || MAX_STEPS);
  }

  private fresh() {
    const from = this.handed;
    const messages = this.agent.state.messages.slice(from);
    this.handed = this.agent.state.messages.length;
    return messages
      .map((m: AgentMessage, i: number) => ({
        id: from + i + 1,
        kind: "message",
        model: [m],
      }))
      .filter((entry) => (entry.model[0] as { role?: string }).role !== "system");
  }

  async turn(text: string) {
    let steps = 0;
    let limited = false;
    this.agent.finishTurn = async () => {
      steps += 1;
      limited = steps >= this.maxSteps;
      return limited ? { action: "end" } : undefined;
    };
    await this.agent.prompt(text);
    const last = [...this.agent.state.messages]
      .reverse()
      .find((m) => (m as { role?: string }).role === "assistant") as
      { stopReason?: string; content?: { type: string }[] } | undefined;
    const pending = last?.content?.some((c) => c.type === "toolCall");
    const entries = this.fresh();
    if (last?.stopReason === "error" || last?.stopReason === "aborted") {
      return { status: "unanswered", reason: last.stopReason, entries };
    }
    if (limited && pending) return { status: "unanswered", reason: "turn_limit", entries };
    return { status: "answered", entries };
  }

  settle() {
    return { settled: [], pending: 0, entries: [] };
  }

  export() {
    return {
      session: { id: this.id, title: "" },
      messages: this.agent.state.messages,
    };
  }
}

function describe() {
  return {
    schema: 1,
    agent: __DESIGN__.name,
    tools: Object.fromEntries([
      ...OPERATIONS.map((op) => [
        op.name,
        {
          capability: capability(op),
          params: Object.keys(op.input).map(snake),
        },
      ]),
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
    prompt: prompt({ galaxy_root: "" }),
  };
}

const write = (value: unknown) => process.stdout.write(`${JSON.stringify(value)}\n`);

async function main() {
  console.log = console.info = (...parts: unknown[]) => console.error(...parts);
  if (process.argv.includes("--describe")) {
    write(describe());
    return;
  }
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
        write({
          error: `the minimal agent keeps no record to ${request.op} from`,
        });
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

main().then(() => process.stdout.write("", () => process.exit(0)));
