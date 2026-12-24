import { z } from "zod";
import {
  GalaxyValidationError,
  type GalaxyContext,
  type Operation,
} from "@galaxyproject/galaxy-ops/browser";
import { quote, tables } from "@galaxyproject/orbit-browser/agent";

import { isObject, read, type Json } from "./common";
import * as vega from "./vega";

const DISPLAY = /\/api\/datasets\/([^/?#]+)\/display(?:[?#]|$)/;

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

const VIEWS = ["mark", "layer", "facet", "repeat", "concat", "hconcat", "vconcat", "spec"];

function holders(node: unknown, found: Json[] = []): Json[] {
  if (Array.isArray(node)) {
    node.forEach((item) => holders(item, found));
  } else if (isObject(node)) {
    if (isObject(node.data) && typeof node.data.url === "string") found.push(node);
    Object.values(node).forEach((value) => holders(value, found));
  }
  return found;
}

function rowsKept(details: Json): Json[] {
  const rows = tables.dataRows(details);
  return rows
    ? [
        { filter: rows.test },
        ...rows.numericAfter.map((name) => ({
          calculate: `toNumber(datum[${JSON.stringify(name)}])`,
          as: name,
        })),
      ]
    : [];
}

async function loaded(ctx: GalaxyContext, spec: Json): Promise<Json> {
  const filled = structuredClone(spec);
  for (const holder of holders(filled)) {
    const source = holder.data;
    const id = DISPLAY.exec(source.url)?.[1];
    const details: Json = id
      ? await read(ctx, "/api/datasets/{dataset_id}", { path: { dataset_id: id } }).catch(
          () => ({}),
        )
      : {};
    if (id && details.id && tables.isTable(details)) {
      const { format } = vega.dataBlock(id, details);
      const view = holder === filled || VIEWS.some((key) => key in holder);
      if (!isObject(source.format) && view) {
        source.format = format;
        holder.transform = [...rowsKept(details), ...(holder.transform ?? [])];
      } else if (!isObject(source.format)) {
        source.format = format;
      } else if (!source.format.parse && format.parse && source.format.type === format.type) {
        source.format.parse = format.parse;
      }
    }
  }
  return filled;
}

export async function vegaDataset(ctx: GalaxyContext, a: Json): Promise<Json> {
  const datasetId = a.dataset_id;
  const details: Json =
    (await read(ctx, "/api/datasets/{dataset_id}", { path: { dataset_id: datasetId } })) || {};
  if (!details.id) {
    throw new GalaxyValidationError(`No dataset ${quote(datasetId)} is readable.`);
  }
  if (!isObject(a.spec) || !Object.keys(a.spec).length) {
    throw new GalaxyValidationError("Refused: `spec` has to be a Vega-Lite specification object.");
  }
  if (holdsData(a.spec)) {
    throw new GalaxyValidationError(
      "Refused: the spec holds data values of its own. Load each dataset from the URL Galaxy " +
        "serves it at instead.",
    );
  }
  const title = a.title || details.name || "Chart";
  return {
    charted: true,
    title,
    columns: tables.columnNames(details),
    artifact: { kind: "vega-lite", title, spec: await loaded(ctx, a.spec) },
  };
}

const vegaInput = {
  datasetId: z.string(),
  spec: z.looseObject({}),
  title: z.string().optional(),
};

export const vegaDatasetOp: Operation<typeof vegaInput, unknown> = {
  name: "vega_dataset",
  domain: "datasets",
  summary:
    "Chart Galaxy datasets with a complete Vega-Lite specification you write, rendered inline " +
    "as written and placeable in the record with {{artifact}}. The spec loads its data from the " +
    "URL Galaxy serves each dataset's content at, /api/datasets/<dataset_id>/display, and " +
    "parses, filters and transforms it with Vega-Lite itself; it does not hold data values of " +
    "its own. Where a source loading a tabular dataset gives no format, it is read as Galaxy " +
    "reads it: a csv or tsv dataset's columns by its header names, any other table's by " +
    "position, `col:1`, `col:2` and so on, keeping only the rows Galaxy counts as data; where " +
    "it gives no parse, the columns Galaxy types as numbers are read as numbers. `dataset_id` " +
    "names the dataset the chart is about; the spec " +
    "may load other datasets of the history the same way.",
  input: vegaInput,
  run: (input, ctx) =>
    vegaDataset(ctx, { dataset_id: input.datasetId, spec: input.spec, title: input.title }),
};
