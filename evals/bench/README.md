# Config benchmark

Can a model fill a visualization plugin's inputs from the plugin's declaration alone? Offline and cheap; it measures
the plugin XML and the galaxy-charts input contract, not Olit's loop.

The model sees what Olit's `get_visualization_details` returns and a profile of the dataset, and answers a request
with `{settings, tracks}` or `{unable}`.

## Grading

- **valid:** the runtime's `validateValues`, plus fields the dataset's Galaxy metadata offers. A refused config gets
  one correction round.
- **correct:** every configured layer opens as configured (the plugin's mapper, then kepler's reducers in Node).
  Browser drawing is not verified.
- **intent:** the case's checks on kepler's state, and no material change the request did not ask for
  (`guards.json`).
- **refusal:** justified, unexplained or incorrect, from the reason given (`refusal.because` in the case).
- **adjustment:** for a request that can only be met in part (`adjust` in the case), the config's `note` must say
  what changed: communicated or silent. A silent one misses the intent.

A run passes when it is valid, meets the intent and, for a config, is correct.
An out-of-range request is handled by a justified refusal or a communicated adjustment; both pass and are counted
apart. `automatic` is the share of configs whose layers kepler chose itself because the config named none.

Tags name the kind of limit a case tests: `missing-field` (the data lacks it), `unsupported` (the plugin does not
offer it), `encoding` (the data's encoding does not fit the layer), `out-of-range`, and `vague` (several right
answers, given as `any` alternatives).

## Running

```bash
export OLIT_ROOT=~/orbit/browser JETSTREAM2_KEY=...
PLUGIN_ROOT=~/galaxy-visualizations/packages/kepler python3 src/bench.py --model js2-gpt-oss-120b --repeat 3
python3 src/bench_report.py artifacts/bench/<run>.jsonl.gz
python3 src/bench_report.py --compare artifacts/bench/<a>.jsonl.gz artifacts/bench/<b>.jsonl.gz
```

`--variants` ablates help texts (`full`, `first`, `none`, `shuffled`), `--only` filters cases by id.

Each run writes a gzipped snapshot to `artifacts/bench/`: the inputs (plugin XML, prompts and exact system
messages, cases, dataset hashes, model settings, versions, grader-only metadata and options), one line per run with
the conversation and grading, and a summary.

## Datasets

| Dataset | Source | Changes |
|---|---|---|
| `readings` | galaxy-test-data `1.geocsv` | none |
| `irma` | galaxy-test-data `1.geojson` (hurricane Irma track and cone) | none |
| `trips`, `stations` | generated taxi trips and Berlin stations | none |
| `places` | CDC PLACES 2025 cities, WKT `geolocation` column | none |
| `countries` | Natural Earth 110m admin-0 countries, v5.1.2 ([file][ne]) | kept 7 of 168 properties |
| `quakes` | USGS earthquakes M5+, 2025-01-01 to 2025-04-01 ([query][usgs]), fetched 2026-12-07 | kept 8 of 26 properties |

`countries` keeps `NAME CONTINENT SUBREGION POP_EST GDP_MD INCOME_GRP ECONOMY`, `quakes` keeps
`mag place time sig felt tsunami alert magType`. Geometry, names and values are unchanged; one feature per line.
Depth stays where USGS puts it, as the third coordinate. Both sources are public domain.

Each `*.metadata.json` holds what Galaxy's `GeoCSV` or `GeoJson` `set_meta` stores for the file (galaxy#25254);
regenerate it when a dataset changes.

[ne]: https://raw.githubusercontent.com/nvkelso/natural-earth-vector/v5.1.2/geojson/ne_110m_admin_0_countries.geojson
[usgs]: https://earthquake.usgs.gov/fdsnws/event/1/query?format=geojson&starttime=2025-01-01&endtime=2025-04-01&minmagnitude=5

## Files

```
src/bench.py                      runner and grading
src/bench_report.py               reports from snapshots
src/lib/config_grading.py               check language, guards, refusals
src/lib/bench/oracle.mjs          schema, validation, options
src/lib/bench/plugins/kepler.mjs  dataset loading, profile, mapper, kepler state
evals/bench/kepler/               cases.json, guards.json, datasets/
```
