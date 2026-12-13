import { z } from "zod";
import {
  GalaxyValidationError,
  type GalaxyContext,
  type Operation,
} from "@galaxyproject/galaxy-ops/browser";
import { quote, segment, tables } from "@galaxyproject/orbit-browser/agent";

import { read, type Json } from "./common";
import * as vega from "./vega";

const rootPath = (ctx: GalaxyContext) =>
  new URL(`${(ctx.baseUrl ?? "").replace(/\/+$/, "")}/`, "http://localhost").pathname;

export async function vegaDataSource(ctx: GalaxyContext, a: Json): Promise<Json> {
  const datasetId = a.dataset_id;
  const details: Json =
    (await read(ctx, "/api/datasets/{dataset_id}", { path: { dataset_id: datasetId } })) || {};
  if (!details.id) {
    throw new GalaxyValidationError(`No dataset ${quote(datasetId)} is readable.`);
  }
  const root = rootPath(ctx);
  const rows = tables.isTable(details) ? tables.dataRows(details) : null;
  const transform = rows
    ? [
        { filter: rows.test },
        ...rows.numericAfter.map((name) => ({
          calculate: `toNumber(datum[${JSON.stringify(name)}])`,
          as: name,
        })),
      ]
    : [];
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
