# Config benchmark

Can a model fill a visualization plugin's inputs from the plugin's declaration alone? Offline and cheap, so it
runs at sample sizes the scenarios cannot. It measures the plugin XML and the galaxy-charts input contract, not
Olit's loop.

## Prompt

The model sees what Olit's `get_visualization_details` returns for the plugin: name, description,
`parameters_schema` and the hint, mirrored from Olit. It also sees a profile of the dataset: fields with the
library's own types, three sample rows, and geometry types for GeoJSON. It answers a request with
`{settings, tracks}` or `{unable}`.

## Grading

Each answer is graded in three deterministic stages:

- **Contract:** the runtime's `validateValues`. A field must also be one the dataset's Galaxy metadata offers,
  read from `<dataset>.metadata.json`, as Olit's save requires.
- **Intent:** path assertions in `cases.json` on the parsed config and on the library config the plugin's mapper
  builds.
- **Render:** the mapper's warnings.

A refused config gets one correction round with the issues, as a refused save does. An `unable` answer passes when
the case's `expect` names it.

## Running

```bash
export OLIT_ROOT=~/orbit/browser JETSTREAM2_KEY=...
PLUGIN_ROOT=~/galaxy-visualizations/packages/kepler \
    python3 src/configbench.py --model gpt-oss-120b --repeat 3
python3 src/configbench.py --variants full --only places   # one help variant, cases matching "places"
python3 src/configbench_report.py artifacts/records/configbench/<run>.jsonl
```

- `--variants` ablates the inputs' help texts: `full`, `first` (first sentence only), `none`, and `shuffled`
  between inputs.
- `GALAXY_CHARTS_ROOT` points the contract at a galaxy-charts checkout, built with `npm run build`, instead of the
  version installed in `OLIT_ROOT`.
- Each run writes `artifacts/records/configbench/<timestamp>-<plugin>-<model>.jsonl` and a `.summary.json`, which are local
  and never committed. They record the plugin, Olit and galaxy-charts versions they ran against.

## Files

```
src/configbench.py                   runner: prompt, model calls, grading, summary
src/configbench_report.py            tables per help variant and failures per case
src/lib/configbench/oracle.mjs       deterministic side in Node: schema, validation, profile, render
evals/configbench/kepler/cases.json  requests and assertions
evals/configbench/kepler/datasets/   test datasets and their Galaxy metadata
```

The `*.metadata.json` files hold the column or property names and types Galaxy stores for each dataset. They were
generated with Galaxy's own `GeoCSV` and `GeoJson` `set_meta`, including the GeoJSON metadata of
galaxy#25254. Regenerate them when a dataset changes.

## Datasets

| Dataset | Content |
|---|---|
| `readings` | galaxy-test-data `1.geocsv` |
| `irma` | galaxy-test-data `1.geojson`, the hurricane Irma track and cone |
| `trips` | generated taxi trips with pickup and dropoff pairs |
| `stations` | generated Berlin stations with `lat`/`lon` |
| `places` | CDC PLACES 2025 cities, with a WKT `geolocation` column and no coordinate columns |
