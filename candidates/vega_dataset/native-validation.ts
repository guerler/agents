import { z } from "zod";
import {
  GalaxyValidationError,
  type GalaxyContext,
  type Operation,
} from "@galaxyproject/galaxy-ops/browser";
import { quote, tables } from "@galaxyproject/orbit-browser/agent";

import { isObject, read, type Json } from "./common";
import * as vega from "./vega";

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
  const { problems } = vega.compiled(a.spec);
  if (problems.length) {
    throw new GalaxyValidationError(
      "Refused: vega-lite rejects this spec: " + problems.slice(0, 3).join("; "),
    );
  }
  const title = a.title || details.name || "Chart";
  return {
    charted: true,
    title,
    columns: tables.columnNames(details),
    artifact: { kind: "vega-lite", title, spec: a.spec },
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
    "its own. `dataset_id` names the dataset the chart is about; the spec may load other " +
    "datasets of the history the same way.",
  input: vegaInput,
  run: (input, ctx) =>
    vegaDataset(ctx, { dataset_id: input.datasetId, spec: input.spec, title: input.title }),
};
