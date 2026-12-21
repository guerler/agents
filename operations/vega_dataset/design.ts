import { z } from "zod";
import {
  GalaxyValidationError,
  type GalaxyContext,
  type Operation,
} from "@galaxyproject/galaxy-ops/browser";
import { quote, segment, tables } from "@galaxyproject/orbit-browser/agent";
import { accessPathDepth, removePathFromField } from "vega-lite";

import { vegaDatasetOp as production } from "./chart";
import { isObject, read, type Json } from "./common";
import * as vega from "./vega";

type Design = {
  loading: "unassisted" | "shared" | "assisted" | "controlled";
  specification: "unvalidated" | "validated";
  fields: "unverified" | "verified";
};

declare const __DESIGN__: Design;

const DIMENSIONS = {
  loading: ["unassisted", "shared", "assisted", "controlled"],
  specification: ["unvalidated", "validated"],
  fields: ["unverified", "verified"],
};

for (const [dimension, values] of Object.entries(DIMENSIONS)) {
  if (!values.includes(__DESIGN__[dimension as keyof Design])) {
    throw new Error(`a design's ${dimension} is one of ${values.join(", ")}`);
  }
}

const controlled = __DESIGN__.loading === "controlled";
const shared = __DESIGN__.loading === "shared";
const assisted = __DESIGN__.loading === "assisted" || controlled;
const validated = __DESIGN__.specification === "validated";
const verified = __DESIGN__.fields === "verified";

const DISPLAY = /\/api\/datasets\/([^/?#]+)\/display(?:[?#]|$)/;
const VIEWS = ["mark", "layer", "facet", "repeat", "concat", "hconcat", "vconcat", "spec"];

const LEAVE =
  "Leave `data` out of the spec: it is pointed at the dataset here, so the chart reads the file " +
  "rather than carrying a copy of it. ";
const NAMES =
  "A csv or tsv dataset's columns go by its header names, as `metadata_column_names` lists " +
  "them; any other table's go by position, `col:1`, `col:2` and so on, even where its first " +
  "line looks like a header. ";
const LOAD =
  "Load the dataset in the spec's `data` from the URL Galaxy serves its content at, " +
  "/api/datasets/<dataset_id>/display, so the chart reads the file rather than carrying a copy " +
  "of it. ";
const LOADED =
  "Where a `data` gives no `format`, the dataset is read as Galaxy reads it, keeping only the " +
  "rows Galaxy counts as data and reading the columns Galaxy types as numbers as numbers: a csv " +
  "or tsv dataset's columns go by its header names, as `metadata_column_names` lists them; any " +
  "other table's go by position, `col:1`, `col:2` and so on, even where its first line looks " +
  "like a header. ";
const RAW =
  "Vega-Lite reads the file as it is, so give the `format` and `parse` that match its content. ";
const SHARED =
  "vega_data_source has given the `data` that reads the dataset as Galaxy reads it, and the " +
  "`transform` that keeps only the rows Galaxy counts as data, to put first in the view that " +
  "loads it. ";

function summary(): string {
  if (!production.summary.includes(LEAVE + NAMES)) {
    throw new Error("production's vega_dataset description no longer holds the replaced sentences");
  }
  return production.summary.replace(
    LEAVE + NAMES,
    controlled ? LEAVE + NAMES : LOAD + (assisted ? LOADED : shared ? SHARED : RAW),
  );
}

const asField = (name: string) => name.replace(/[.[\]'"]/g, "\\$&");

function columnOf(name: string): string {
  try {
    return removePathFromField(name);
  } catch {
    return name;
  }
}

function readsAsPath(name: string): boolean {
  try {
    return accessPathDepth(name) > 1;
  } catch {
    return true;
  }
}

function convertedLater(details: Json): string[] {
  const later = tables.dataRows(details)?.numericAfter ?? [];
  return tables
    .numericColumns(details)
    .filter((name) => later.includes(name) || asField(name) !== name);
}

function selections(value: unknown, path = "spec"): string[] {
  if (Array.isArray(value)) return value.flatMap((v, i) => selections(v, `${path}[${i}]`));
  if (!isObject(value)) return [];
  return Object.entries(value).flatMap(([key, v]) =>
    key === "selection"
      ? [`${path}.${key}`]
      : key === "data" || key === "config"
        ? []
        : selections(v, `${path}.${key}`),
  );
}

const placeholder = (data: unknown) =>
  isObject(data) && Object.keys(data).length === 1 && typeof data.name === "string";

function refuse(reason: string): never {
  throw new GalaxyValidationError(`Refused: ${reason}`);
}

function kept(details: Json): Json[] {
  const rows = tables.dataRows(details);
  return [
    ...(rows ? [{ filter: rows.test }] : []),
    ...convertedLater(details).map((name) => ({
      calculate: `toNumber(datum[${JSON.stringify(name)}])`,
      as: name,
    })),
  ];
}

function validateSpecification(spec: Json): void {
  const outdated = selections(spec);
  if (outdated.length) {
    refuse(
      `the spec uses \`selection\` at ${outdated.join(", ")}, which Vega-Lite 5 replaced and ` +
        "now ignores. Declare interactions as `params` with a `select` and refer to one with " +
        "`param`.",
    );
  }
}

const TRANSFORM_DEFAULTS: Record<string, string[]> = {
  density: ["value", "density"],
  quantile: ["prob", "value"],
  fold: ["key", "value"],
};

function steps(node: unknown): Json[] {
  const out: Json[] = [];
  if (isObject(node)) {
    for (const step of Array.isArray(node.transform) ? node.transform : []) {
      if (isObject(step)) {
        out.push(step);
      }
    }
    for (const [key, value] of Object.entries(node)) {
      if (key !== "transform") {
        out.push(...steps(value));
      }
    }
  } else if (Array.isArray(node)) {
    for (const item of node) {
      out.push(...steps(item));
    }
  }
  return out;
}

function producedFields(node: unknown): Set<string> {
  const made = new Set<string>();
  for (const step of steps(node)) {
    const alias = step.as;
    if (typeof alias === "string") {
      made.add(alias);
    } else if (Array.isArray(alias)) {
      alias.filter((a) => typeof a === "string").forEach((a) => made.add(a));
    }
    for (const [kind, defaults] of Object.entries(TRANSFORM_DEFAULTS)) {
      if (kind in step && !("as" in step)) {
        defaults.forEach((d) => made.add(d));
      }
    }
    for (const nested of ["aggregate", "joinaggregate", "window"]) {
      for (const item of Array.isArray(step[nested]) ? step[nested] : []) {
        if (isObject(item) && typeof item.as === "string") {
          made.add(item.as);
        }
      }
    }
    if ("bin" in step && typeof step.field === "string") {
      made.add(`${columnOf(step.field)}_start`);
      made.add(`${columnOf(step.field)}_end`);
    }
  }
  return made;
}

function verifyFields(spec: Json, details: Json): void {
  const available = tables.columnNames(details);
  if (!vega.namesAreOpaque(spec)) {
    const produced = producedFields(spec);
    const known = (name: string) => available.includes(name) || produced.has(name);
    const names = [...vega.readFields(spec)].sort();
    const paths = names.filter(readsAsPath);
    const unknown = names.filter((f) => !known(paths.includes(f) ? f : columnOf(f)));
    if (unknown.length) {
      refuse(
        `the spec reads ${unknown.map(quote).join(", ")}, which this dataset does ` +
          `not hold. Its columns are ${available.map(quote).join(", ")}.`,
      );
    }
    if (paths.length) {
      refuse(
        `Vega-Lite reads a dot, bracket or quote in a field as a path, so name these columns ` +
          `as ${paths.map((f) => quote(asField(f))).join(", ")}, not ` +
          `${paths.map(quote).join(", ")}.`,
      );
    }
  }
}

function checkReadable(details: Json): void {
  const reason = vega.unreferenceable(details);
  if (reason) {
    refuse(reason);
  }
}

function controlledSpec(datasetId: string, given: Json, details: Json, root: string): Json {
  if ("transform" in given && !Array.isArray(given.transform)) {
    refuse("`transform` has to be a list of transform steps.");
  }
  if (validated) {
    validateSpecification(given);
  }
  const { data, ...unnamed } = given;
  const spec = placeholder(data) ? unnamed : given;
  const named = vega.dataPaths(spec);
  if (named.length) {
    refuse(
      `the spec names its own data at ${named.sort().join(", ")}. Leave \`data\` out ` +
        "entirely: this tool points the spec at the dataset, and a chart of anything else " +
        "has to become a Galaxy dataset first.",
    );
  }
  checkReadable(details);
  if (verified) {
    verifyFields(spec, details);
  }
  const { $schema: _, ...rest } = spec;
  const transform = [...kept(details), ...((rest.transform as Json[] | undefined) ?? [])];
  return {
    $schema: vega.SCHEMA,
    ...rest,
    data: vega.dataBlock(datasetId, details, root),
    ...(transform.length ? { transform } : {}),
  };
}

function holdsData(node: unknown): boolean {
  let held = false;
  if (Array.isArray(node)) {
    held = node.some(holdsData);
  } else if (isObject(node)) {
    held =
      "datasets" in node ||
      Object.entries(node).some(
        ([key, value]) =>
          (key === "data" && isObject(value) && "values" in value) || holdsData(value),
      );
  }
  return held;
}

function holders(node: unknown, found: Json[] = []): Json[] {
  if (Array.isArray(node)) {
    node.forEach((item) => holders(item, found));
  } else if (isObject(node)) {
    if (isObject(node.data) && typeof node.data.url === "string") found.push(node);
    Object.values(node).forEach((value) => holders(value, found));
  }
  return found;
}

function readByColumnNames(format: Json, details: Json): boolean {
  const delimiter = tables.delimiter(details);
  const headed = tables.isHeaded(details) && !("header" in format);
  return (
    headed &&
    ((format.type === "csv" && delimiter === ",") ||
      (format.type === "tsv" && delimiter === "\t") ||
      (format.type === "dsv" && format.delimiter === delimiter))
  );
}

function writtenSpec(
  datasetId: string,
  given: Json,
  details: Json,
  root: string,
): { spec: Json; byColumnNames: boolean } {
  if (holdsData(given)) {
    refuse(
      "the spec holds data values of its own. Load the dataset from the URL Galaxy serves it at " +
        "instead.",
    );
  }
  if (validated) {
    validateSpecification(given);
  }
  checkReadable(details);
  const { $schema: _, ...rest } = structuredClone(given);
  const spec: Json = { $schema: vega.SCHEMA, ...rest };
  const sources = holders(spec);
  const url = `${root}api/datasets/${segment(datasetId)}/display`;
  if (!sources.length) {
    refuse(`the spec loads no data. Load the dataset from ${url}.`);
  }
  const elsewhere = sources
    .map((holder) => holder.data.url as string)
    .filter((source) => DISPLAY.exec(source)?.[1] !== datasetId);
  if (elsewhere.length) {
    refuse(
      `the spec loads ${elsewhere.map(quote).join(", ")}. It charts this one dataset, loaded ` +
        `from ${url}.`,
    );
  }
  let byColumnNames = assisted && tables.isTable(details);
  if (byColumnNames) {
    const { format } = vega.dataBlock(datasetId, details, root);
    for (const holder of sources) {
      const source = holder.data;
      const view = holder === spec || VIEWS.some((key) => key in holder);
      if (isObject(source.format)) {
        byColumnNames &&= readByColumnNames(source.format, details);
        if (!source.format.parse && format.parse && source.format.type === format.type) {
          source.format.parse = format.parse;
        }
      } else {
        source.format = structuredClone(format);
        if (view) {
          if ("transform" in holder && !Array.isArray(holder.transform)) {
            refuse("`transform` has to be a list of transform steps.");
          }
          holder.transform = [...kept(details), ...(holder.transform ?? [])];
        }
      }
    }
  }
  if (verified && byColumnNames) {
    verifyFields(given, details);
  }
  return { spec, byColumnNames };
}

const rootPath = (ctx: GalaxyContext) =>
  new URL(`${(ctx.baseUrl ?? "").replace(/\/+$/, "")}/`, "http://localhost").pathname;

export async function vegaDataset(ctx: GalaxyContext, a: Json): Promise<Json> {
  const datasetId = a.dataset_id;
  const details: Json =
    (await read(ctx, "/api/datasets/{dataset_id}", { path: { dataset_id: datasetId } })) || {};
  if (!details.id) {
    throw new GalaxyValidationError(`No dataset ${quote(datasetId)} is readable.`);
  }
  if (!isObject(a.spec) || !Object.keys(a.spec).length) {
    refuse("`spec` has to be a Vega-Lite specification object.");
  }
  const root = rootPath(ctx);
  const { spec, byColumnNames } = controlled
    ? { spec: controlledSpec(datasetId, a.spec, details, root), byColumnNames: true }
    : writtenSpec(datasetId, a.spec, details, root);
  if (validated) {
    const { problems } = vega.compiled(spec);
    if (problems.length) {
      refuse("vega-lite rejects this spec: " + problems.slice(0, 3).join("; "));
    }
  }
  const title = a.title || details.name || "Chart";
  const result: Json = {
    charted: true,
    title,
    columns: tables.columnNames(details),
    artifact: { kind: "vega-lite", title, spec },
  };
  const suspect = verified && byColumnNames ? vega.unsatisfiableTypes(spec, details) : [];
  if (suspect.length) {
    result.note =
      `Galaxy types ${suspect.map(quote).join(", ")} as text, so a quantitative ` +
      "encoding on it plots only the rows that parse as numbers, and none if it holds no " +
      "numbers at all. Check the chart says what you meant.";
  }
  return result;
}

const vegaInput = {
  datasetId: z.string(),
  spec: z.looseObject({}),
  title: z.string().optional(),
};

export const vegaDatasetOp: Operation<typeof vegaInput, unknown> = {
  name: "vega_dataset",
  domain: "datasets",
  summary: summary(),
  input: vegaInput,
  run: (input, ctx) =>
    vegaDataset(ctx, { dataset_id: input.datasetId, spec: input.spec, title: input.title }),
};

export async function vegaDataSource(ctx: GalaxyContext, a: Json): Promise<Json> {
  const datasetId = a.dataset_id;
  const details: Json =
    (await read(ctx, "/api/datasets/{dataset_id}", { path: { dataset_id: datasetId } })) || {};
  if (!details.id) {
    throw new GalaxyValidationError(`No dataset ${quote(datasetId)} is readable.`);
  }
  const root = rootPath(ctx);
  const transform = tables.isTable(details) ? kept(details) : [];
  return {
    data: tables.isTable(details)
      ? vega.dataBlock(datasetId, details, root)
      : { url: `${root}api/datasets/${segment(datasetId)}/display` },
    ...(transform.length ? { transform } : {}),
  };
}

const sourceInput = {
  datasetId: z.string(),
};

export const vegaDataSourceOp: Operation<typeof sourceInput, unknown> = {
  name: "vega_data_source",
  domain: "datasets",
  summary:
    "The Vega-Lite data source that loads one Galaxy dataset as Galaxy reads it: the URL Galaxy " +
    "serves its content at and, for a table, the format and numeric parsing its datatype and " +
    "column types give, and the transform that keeps only the rows Galaxy counts as data, to " +
    "put first in the view that loads it.",
  input: sourceInput,
  run: (input, ctx) => vegaDataSource(ctx, { dataset_id: input.datasetId }),
};
