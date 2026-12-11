import fs from "node:fs";
import path from "node:path";
import readline from "node:readline";
import { pathToFileURL } from "node:url";

const modules = path.join(process.argv[2], "node_modules");
const vega = await import(pathToFileURL(path.join(modules, "vega", "build", "vega.module.js")).href);
const vl = await import(pathToFileURL(path.join(modules, "vega-lite", "build", "index.js")).href);
const { served, sources, loading, parsed } = await import("./native.mjs");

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
const ORDERED = ["line", "area", "trail"];
const DISCRETE = new Set(["ordinal", "band", "point"]);
const SHOWN = [
  "x",
  "y",
  "x2",
  "y2",
  "width",
  "height",
  "startAngle",
  "endAngle",
  "innerRadius",
  "outerRadius",
  "angle",
  "size",
  "fill",
  "stroke",
  "opacity",
  "fillOpacity",
  "strokeOpacity",
  "shape",
  "text",
];
const TEXT_FORMATS = ["csv", "tsv", "dsv"];
const HEADLESS = [/^Can not resolve event source: window/];
const MISSING = new Set(["", "NA", "NaN", "nan", "null"]);

function read(datum, field) {
  let value;
  try {
    value = vega.field(field)(datum);
  } catch {
    value = datum[field];
  }
  return value;
}

function unescaped(name) {
  let fields = [];
  try {
    fields = vega.field(name).fields || [];
  } catch {
    fields = [];
  }
  return fields.length === 1 ? fields[0] : name;
}

function geopoints(spec) {
  const found = new Map();
  for (const data of spec.data || []) {
    for (const transform of data.transform || []) {
      if (transform.type === "geopoint" && Array.isArray(transform.as)) {
        transform.as.forEach((name, index) => found.set(name, transform.fields[index]));
      }
    }
  }
  return found;
}

function numeric(rows, column) {
  const values = rows.map((row) => row[column]).filter((value) => !(typeof value === "string" && MISSING.has(value.trim())));
  return values.length > 0 && values.every((value) => typeof value === "string" && Number.isFinite(Number(value)));
}

function typed(compiled, text) {
  for (const source of compiled.data || []) {
    const format = source.format || {};
    if (typeof source.url === "string" && TEXT_FORMATS.includes(format.type)) {
      const { parse, ...plain } = format;
      let rows = [];
      try {
        rows = vega.read(text(source.url) ?? "", plain);
      } catch {
        rows = [];
      }
      const given = parse && typeof parse === "object" ? parse : {};
      const columns = Object.keys(rows[0] || {}).filter((column) => !(column in given) && numeric(rows, column));
      source.format = { ...format, parse: { ...given, ...Object.fromEntries(columns.map((column) => [column, "number"])) } };
    }
  }
  return compiled;
}

function shown(value) {
  return typeof value === "number" ? Number(value.toPrecision(9)) : typeof value === "string" ? value : null;
}

function drawing(root) {
  const marks = [];
  const walk = (mark) => {
    const items = (mark.items || []).map((item) => JSON.stringify(SHOWN.map((name) => shown(item[name]))));
    marks.push([mark.marktype, mark.role, ORDERED.includes(mark.marktype) ? items : items.sort()]);
    for (const item of mark.items || []) {
      for (const child of item.items || []) {
        walk(child);
      }
    }
  };
  walk(root);
  return JSON.stringify(marks);
}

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

let textual = false;

function numericText(value) {
  return typeof value === "string" && value.trim() !== "" && Number.isFinite(Number(value));
}

function scalesOf(node, found = new Map()) {
  for (const scale of node.scales || []) {
    found.set(scale.name, scale.type || "linear");
  }
  for (const mark of node.marks || []) {
    scalesOf(mark, found);
  }
  return found;
}

function scaleOf(entry) {
  const entries = Array.isArray(entry) ? entry : [entry];
  return entries.map((item) => item?.scale).find((name) => typeof name === "string");
}

function numeral(value, entry, field, scales, geo) {
  const continuous = geo.has(field) || !DISCRETE.has(scales.get(scaleOf(entry)) ?? "ordinal");
  return textual && continuous && numericText(value) ? Number(value) : value;
}

function number(value) {
  const plain = value instanceof Date ? value.getTime() : value;
  return typeof plain === "number" && Number.isFinite(plain) ? Number(plain.toPrecision(12)) + 0 : undefined;
}

function drawn(item, update) {
  return DRAWN.every((name) => !(name in update) || item[name] === undefined || Number.isFinite(item[name]));
}

function plot(item, update, labelled, mark, panel, stacks, geo, scales) {
  const labels = [`mark:${mark.marktype}`, ...panel];
  const series = [`layer:${mark.name}`];
  const values = [];
  const used = new Set();
  let size;
  for (const [start, end] of PAIRS) {
    const first = fieldsOf(update[start])[0];
    const second = fieldsOf(update[end])[0];
    if (first && second && stacks.has(unescaped(first)) && stacks.has(unescaped(second))) {
      const a = number(read(item.datum, first));
      const b = number(read(item.datum, second));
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
      .flatMap((field) => [field, stacks.get(unescaped(field))].filter(Boolean)),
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
          const value = numeral(read(item.datum, geo.get(field) ?? field), entry, field, scales, geo);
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
      [...new Set(group.labels.filter((label) => !label.startsWith("mark:")))],
      mark,
      group.items.map((item) => JSON.stringify(item)).sort(),
    ]);
  const lines = new Set(
    groups.filter((group) => group.labels.some((label) => CONNECTED.includes(label))).map((group) => key(group, "")),
  );
  return groups.filter((group) => !(group.labels.includes("mark:symbol") && lines.has(key(group, ""))));
}

function labels(spec, text) {
  const found = new Set();
  for (const source of sources(spec)) {
    let rows = [];
    try {
      rows = vega.read(text(source.url), source.format || {});
    } catch {
      rows = [];
    }
    (Array.isArray(rows) ? rows : [])
      .flatMap((row) => Object.values(row))
      .forEach((value) => typeof value === "string" && !(textual && numericText(value)) && found.add(value));
  }
  return found;
}

async function render(spec, text, unserved, prepare) {
  vega.setRandom(vega.randomLCG(SEED));
  const labelled = labels(spec, text);
  const loader = vega.loader();
  loader.load = async (url) => {
    const content = text(url);
    if (content === undefined) {
      unserved.add(url);
      throw new Error(`not served: ${url}`);
    }
    return content;
  };
  const compiled = prepare(vl.compile(spec).spec);
  const marks = definitions(compiled.marks);
  const stacks = stacked(compiled);
  const geo = geopoints(compiled);
  const scales = scalesOf(compiled);
  const failures = [];
  const logger = vega.logger(vega.Warn);
  logger.error = (...args) => failures.push(args.map((arg) => String(arg?.message ?? arg)).join(" "));
  const view = new vega.View(vega.parse(compiled), { renderer: "none", loader, logger });
  await view.runAsync();
  const failed = failures.find((message) => !message.startsWith("not served:"));
  if (failed) {
    view.finalize();
    throw new Error(failed);
  }
  const items = [];
  const walk = (mark, panel) => {
    const definition = marks[mark.name];
    if (mark.role === "mark" && mark.marktype !== "group" && definition) {
      const update = { ...(definition.encode?.enter || {}), ...(definition.encode?.update || {}) };
      for (const item of mark.items || []) {
        if (item.datum && drawn(item, update)) {
          items.push(plot(item, update, labelled, mark, panel, stacks, geo, scales));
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
  const picture = drawing(view.scenegraph().root);
  view.finalize();
  return { groups: unmarked(grouped(items)), picture };
}

const UNREAD = /^(Loading failed|Data ingestion failed)/;

async function checked(spec, text, prepare) {
  const warnings = [];
  const errors = [];
  const logger = vega.logger(vega.Warn);
  logger.warn = (...args) => warnings.push(args.map((arg) => String(arg?.message ?? arg)).join(" "));
  logger.error = (...args) => errors.push(args.map((arg) => String(arg?.message ?? arg)).join(" "));
  const loader = vega.loader();
  loader.load = async (url) => {
    const content = text(url);
    if (content === undefined) {
      throw new Error(`not served: ${url}`);
    }
    return content;
  };
  let view;
  try {
    view = new vega.View(vega.parse(prepare(vl.compile(spec, { logger }).spec)), { renderer: "none", loader, logger });
    await view.runAsync();
  } catch (error) {
    errors.push(String(error?.message || error));
  }
  view?.finalize();
  const shown = warnings.filter((message) => !HEADLESS.some((pattern) => pattern.test(message)));
  return {
    errors: [...errors, ...shown.filter((message) => UNREAD.test(message))],
    warnings: shown.filter((message) => !UNREAD.test(message)),
  };
}

async function evaluate(spec, files, native, assist) {
  const texts = new Map();
  const text = (url) => {
    const file = served(url, files);
    if (file && !texts.has(file)) {
      texts.set(file, fs.readFileSync(file, "utf8"));
    }
    return file ? texts.get(file) : undefined;
  };
  const records = assist?.records || {};
  const filled = [];
  const loaded = assist?.loading ? loading(spec, records) : { spec, filled: [], parsing: [] };
  const unmatched = new Set();
  const prepare = (compiled) => {
    const urls = new Set((compiled.data || []).map((source) => source.url));
    loaded.parsing.filter((url) => !urls.has(url)).forEach((url) => unmatched.add(url));
    return assist?.loading ? parsed(vega, compiled, records, loaded.parsing, text, filled) : compiled;
  };
  const unserved = new Set();
  const answer = {};
  if (assist?.checking) {
    answer.checks = await checked(loaded.spec, text, prepare);
  }
  textual = Boolean(native);
  try {
    const plain = await render(loaded.spec, text, unserved, prepare);
    answer.groups = plain.groups;
    if (native) {
      const again = await render(loaded.spec, text, new Set(), (compiled) => typed(prepare(compiled), text));
      answer.parse_dependent = again.picture !== plain.picture;
    }
  } catch (error) {
    answer.error = String(error?.message || error);
  } finally {
    textual = false;
  }
  if (assist?.loading) {
    answer.loading = [...new Set([...loaded.filled, ...filled].map((entry) => JSON.stringify(entry)))].map((entry) => JSON.parse(entry));
    answer.unmatched = [...unmatched];
  }
  return unserved.size ? { ...answer, unserved: [...unserved] } : answer;
}

const lines = readline.createInterface({ input: process.stdin });
for await (const line of lines) {
  const { spec, files, native, assist } = JSON.parse(line);
  let answer;
  try {
    answer = await evaluate(spec, files, native, assist);
  } catch (error) {
    answer = { error: String(error?.message || error) };
  }
  process.stdout.write(JSON.stringify(answer) + "\n");
}
