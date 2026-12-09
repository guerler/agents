import fs from "node:fs";
import path from "node:path";
import readline from "node:readline";
import { pathToFileURL } from "node:url";

const modules = path.join(process.argv[2], "node_modules");
const vega = await import(pathToFileURL(path.join(modules, "vega", "build", "vega.module.js")).href);
const vl = await import(pathToFileURL(path.join(modules, "vega-lite", "build", "index.js")).href);

const SEED = 0;
const ROLES = {
  x: "x",
  x2: "x",
  xc: "x",
  y: "y",
  y2: "y",
  yc: "y",
  innerRadius: "radius",
  outerRadius: "radius",
  fill: "color",
  stroke: "color",
  size: "size",
  opacity: "opacity",
  fillOpacity: "opacity",
  strokeOpacity: "opacity",
  angle: "angle",
  shape: "shape",
  strokeDash: "dash",
  text: "text",
};
const PAIRS = [
  ["x", "x2"],
  ["y", "y2"],
];
const DRAWN = ["x", "x2", "xc", "y", "y2", "yc", "startAngle", "endAngle"];
const VISUAL = ["fill", "stroke", "shape", "strokeDash"];
const SUMMED = ["rect", "arc"];
const POSITIONS = ["x", "y"];
const CONNECTED = ["mark:line", "mark:area", "mark:trail"];

function fieldsOf(entry) {
  const found = [];
  const visit = (value) => {
    if (Array.isArray(value)) {
      value.forEach(visit);
    } else if (value && typeof value === "object") {
      if (typeof value.field === "string") {
        found.push(value.field);
      } else if (value.field && typeof value.field === "object") {
        visit(value.field);
      }
      if (value.offset) {
        visit(value.offset);
      }
    }
  };
  visit(entry);
  return found;
}

function constant(entry) {
  const value = entry && !Array.isArray(entry) && entry.scale ? entry.value : undefined;
  return typeof value === "number" ? value : undefined;
}

function definitions(marks, found = {}) {
  for (const mark of marks || []) {
    if (mark.name) {
      found[mark.name] = mark;
    }
    definitions(mark.marks, found);
  }
  return found;
}

function stacked(spec) {
  const found = new Map();
  const visit = (node) => {
    if (Array.isArray(node)) {
      node.forEach(visit);
    } else if (node && typeof node === "object") {
      if (node.type === "stack" && Array.isArray(node.as)) {
        node.as.forEach((name) => found.set(name, node.field));
      }
      Object.values(node).forEach(visit);
    }
  };
  visit(spec);
  return found;
}

function number(value) {
  const plain = value instanceof Date ? value.getTime() : value;
  return typeof plain === "number" && Number.isFinite(plain) ? Number(plain.toPrecision(12)) + 0 : undefined;
}

function drawn(item, update) {
  return DRAWN.every((name) => !(name in update) || item[name] === undefined || Number.isFinite(item[name]));
}

function plot(item, update, labelled, mark, panel, stacks) {
  const labels = [`mark:${mark.marktype}`, ...panel];
  const series = [`layer:${mark.name}`];
  const values = [];
  const used = new Set();
  let size;
  for (const [start, end] of PAIRS) {
    const first = fieldsOf(update[start])[0];
    const second = fieldsOf(update[end])[0];
    if (first && second && stacks.has(first) && stacks.has(second)) {
      const a = number(item.datum[first]);
      const b = number(item.datum[second]);
      size = a !== undefined && b !== undefined ? [ROLES[start], Number(Math.abs(a - b).toPrecision(12))] : null;
      used.add(start);
      used.add(end);
    }
  }
  if (mark.marktype === "arc") {
    const span = Math.abs(item.endAngle - item.startAngle) / (2 * Math.PI);
    size = Number.isFinite(span) ? ["theta", Number(span.toPrecision(12))] : null;
  }
  const positional = new Set(
    Object.entries(update)
      .filter(([channel]) => POSITIONS.includes(ROLES[channel]))
      .flatMap(([, entry]) => fieldsOf(entry))
      .flatMap((field) => [field, stacks.get(field)].filter(Boolean)),
  );
  const encoded = new Set();
  for (const [channel, entry] of Object.entries(update)) {
    const role = ROLES[channel];
    if (role && !used.has(channel)) {
      if (channel === "text") {
        const text = String(item.text ?? "");
        if (labelled.has(text)) {
          labels.push(`text:${text}`);
        }
      } else {
        const fields = fieldsOf(entry);
        const repeated = (field) => !POSITIONS.includes(role) && (positional.has(field) || encoded.has(field));
        const distinct = fields.filter((field) => !repeated(field));
        if (!POSITIONS.includes(role)) {
          distinct.forEach((field) => encoded.add(field));
        }
        for (const field of distinct) {
          const value = item.datum[field];
          const plain = number(value);
          if (plain !== undefined) {
            values.push([role, plain]);
          } else if (typeof value === "string" && labelled.has(value)) {
            labels.push(`${POSITIONS.includes(role) ? role : "group"}:${value}`);
          } else if (typeof value === "string" || typeof value === "boolean") {
            series.push(`${role}:${value}`);
          }
        }
        const baseline = mark.marktype === "rect" && ["x2", "y2"].includes(channel) && constant(entry) === 0;
        if (!fields.length && constant(entry) !== undefined && !baseline) {
          values.push([role, number(constant(entry))]);
        }
        if (!fields.length && VISUAL.includes(channel) && Array.isArray(entry)) {
          series.push(`${channel}:${item[channel]}`);
        }
      }
    }
  }
  return { labels: labels.sort(), series: series.sort(), values, size, summed: SUMMED.includes(mark.marktype) };
}

function grouped(items) {
  const groups = new Map();
  for (const item of items) {
    if (item.values.length || item.size) {
      const key = JSON.stringify([item.labels, item.series]);
      const group = groups.get(key) || { labels: item.labels, totals: new Map(), items: [] };
      if (item.size && item.summed) {
        const rest = JSON.stringify(item.values.slice().sort());
        group.totals.set(rest, { values: item.values, role: item.size[0], total: (group.totals.get(rest)?.total || 0) + item.size[1] });
      } else {
        group.items.push(item.size ? [...item.values, item.size] : item.values);
      }
      groups.set(key, group);
    }
  }
  return [...groups.values()].map((group) => ({
    labels: group.labels,
    items: [
      ...group.items,
      ...[...group.totals.values()].map((entry) => [...entry.values, [entry.role, Number(entry.total.toPrecision(12))]]),
    ]
      .map((values) => values.slice().sort((a, b) => (a[0] === b[0] ? a[1] - b[1] : a[0] < b[0] ? -1 : 1))),
  }));
}

function unmarked(groups) {
  const key = (group, mark) =>
    JSON.stringify([
      group.labels.filter((label) => !label.startsWith("mark:")),
      mark,
      group.items.map((item) => JSON.stringify(item)).sort(),
    ]);
  const lines = new Set(
    groups.filter((group) => group.labels.some((label) => CONNECTED.includes(label))).map((group) => key(group, "")),
  );
  return groups.filter((group) => !(group.labels.includes("mark:symbol") && lines.has(key(group, ""))));
}

async function evaluate(spec, files) {
  vega.setRandom(vega.randomLCG(SEED));
  const file = files[spec.data?.url];
  const text = file ? fs.readFileSync(file, "utf8") : "";
  const labelled = new Set(
    vega
      .read(text, spec.data?.format || {})
      .flatMap((row) => Object.values(row))
      .filter((value) => typeof value === "string"),
  );
  const loader = vega.loader();
  loader.load = async (url) => fs.readFileSync(files[url], "utf8");
  const compiled = vl.compile(spec).spec;
  const marks = definitions(compiled.marks);
  const stacks = stacked(compiled);
  const view = new vega.View(vega.parse(compiled), { renderer: "none", loader });
  await view.runAsync();
  const items = [];
  const walk = (mark, panel) => {
    const definition = marks[mark.name];
    if (mark.role === "mark" && mark.marktype !== "group" && definition) {
      const update = { ...(definition.encode?.enter || {}), ...(definition.encode?.update || {}) };
      for (const item of mark.items || []) {
        if (item.datum && drawn(item, update)) {
          items.push(plot(item, update, labelled, mark, panel, stacks));
        }
      }
    }
    const facet = Boolean(definition?.from?.facet);
    for (const item of mark.items || []) {
      const here = facet
        ? Object.values(item.datum || {})
            .filter((value) => typeof value === "string" && labelled.has(value))
            .map((value) => `group:${value}`)
        : [];
      for (const child of item.items || []) {
        walk(child, [...panel, ...here]);
      }
    }
  };
  walk(view.scenegraph().root, []);
  view.finalize();
  return unmarked(grouped(items));
}

const lines = readline.createInterface({ input: process.stdin });
for await (const line of lines) {
  const { spec, files } = JSON.parse(line);
  let answer;
  try {
    answer = { groups: await evaluate(spec, files) };
  } catch (error) {
    answer = { error: String(error?.message || error) };
  }
  process.stdout.write(JSON.stringify(answer) + "\n");
}
