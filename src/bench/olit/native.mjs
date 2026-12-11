export const ORIGIN = "http://galaxy.invalid";
const ROUTE = /^\/(?:api\/datasets\/([^/]+)|api\/histories\/[^/]+\/contents\/([^/]+)|datasets\/([^/]+))\/(display|download)\/?$/;
const YES = ["true", "yes", "on", "1"];
const HEADED = ["csv", "tsv", "geocsv", "anvio_variability", "intermine_tabular", "sp", "gds", "feff"];
const NUMERIC = ["int", "float"];
const TEXT_FORMATS = ["csv", "tsv", "dsv"];

function route(url) {
  const address = new URL(url, ORIGIN);
  const found = address.origin === ORIGIN ? ROUTE.exec(address.pathname) : null;
  const params = address.searchParams;
  const whole =
    found &&
    (found[4] === "download"
      ? !found[3]
      : !params.has("offset") && (params.has("to_ext") || !YES.includes((params.get("preview") || "").toLowerCase())));
  return whole ? found[1] || found[2] || found[3] : undefined;
}

export function served(url, files) {
  const id = route(url);
  return id ? files[id] : undefined;
}

export function sources(node, found = []) {
  if (Array.isArray(node)) {
    node.forEach((item) => sources(item, found));
  } else if (node && typeof node === "object") {
    if (typeof node.url === "string") {
      found.push(node);
    }
    Object.values(node).forEach((value) => sources(value, found));
  }
  return found;
}

function isTable(record) {
  return Array.isArray(record.metadata_column_types);
}

function formatOf(record) {
  const delimiter = record.metadata_delimiter || "\t";
  const table = delimiter === "," ? { type: "csv" } : delimiter === "\t" ? { type: "tsv" } : { type: "dsv", delimiter };
  return HEADED.includes(record.extension) || isTable(record)
    ? table
    : ["json", "geojson"].includes(record.extension)
      ? { type: "json" }
      : null;
}

function firstLine(text) {
  return (text || "").split(/\r?\n/, 1)[0];
}

function columnNames(record, text) {
  const named = (record.metadata_column_names || []).filter(Boolean);
  const commented = (record.metadata_comment_lines || 0) > 0 && firstLine(text).startsWith("#");
  return HEADED.includes(record.extension) ? named : isTable(record) && commented ? null : [];
}

function loadedParse(vega, format, record, text) {
  let rows = [];
  try {
    rows = vega.read(text || "", format);
  } catch {
    rows = [];
  }
  const loaded = Object.keys(rows[0] || {});
  const names = columnNames(record, text);
  const header = names === null ? loaded : names;
  const types = record.metadata_column_types || [];
  const agrees =
    header.length > 0 &&
    header.length === record.metadata_columns &&
    loaded.length === header.length &&
    loaded.every((name, index) => name === header[index]);
  const marked = !HEADED.includes(record.extension) && (record.metadata_comment_lines || 0) > 0 ? 1 : 0;
  return agrees
    ? Object.fromEntries(
        loaded.filter((_, index) => index >= marked && NUMERIC.includes(types[index])).map((name) => [name, "number"]),
      )
    : {};
}

export function loading(spec, records) {
  const filled = [];
  const plain = new Set();
  const given = new Set();
  const copy = JSON.parse(JSON.stringify(spec));
  for (const source of sources(copy)) {
    const record = records[route(source.url)];
    if (record) {
      const format = source.format && typeof source.format === "object" ? source.format : {};
      const known = formatOf(record);
      if (!format.type && known) {
        source.format = { ...known, ...format };
        filled.push({ url: source.url, format: known });
      }
      (source.format && "parse" in source.format ? given : plain).add(source.url);
    }
  }
  const parsing = [...plain].filter((url) => !given.has(url));
  return { spec: copy, filled, parsing };
}

export function parsed(vega, compiled, records, parsing, text, filled) {
  for (const source of compiled.data || []) {
    const record = records[route(source.url || "")];
    const format = source.format || {};
    if (record && parsing.includes(source.url) && TEXT_FORMATS.includes(format.type)) {
      const { parse, ...plain } = format;
      const given = parse && typeof parse === "object" ? parse : {};
      const numbers = Object.fromEntries(
        Object.entries(loadedParse(vega, plain, record, text(source.url))).filter(([name]) => !(name in given)),
      );
      if (Object.keys(numbers).length) {
        source.format = { ...format, parse: { ...given, ...numbers } };
        filled.push({ url: source.url, parse: numbers });
      }
    }
  }
  return compiled;
}
