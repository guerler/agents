# Config benchmark

Can a model fill a visualization's inputs from its declaration alone? Offline and cheap; it measures the
visualization XML and the galaxy-charts input contract, not Olit's loop and not the plugin's rendering.

The model sees what Olit's `get_visualization_details` returns for the visualization, what `get_dataset_details`
returns for the dataset (Galaxy's dataset record with its `set_meta` metadata, and the first 10 lines for a text
datatype), and, for inputs whose options live in the history, a tool data table or a URL, what
`get_visualization_options` would list. It answers a request with `{settings, tracks}` or `{unable}`. A bench's
datasets form the one history Galaxy is served with.

## Grading

The same for every visualization; nothing of a plugin runs.

- **valid:** as Olit's `save_visualization` checks a config, with Olit's own `visualization-inputs.ts` and the
  galaxy-charts runtime: `validateValues`, defaults filled, each option id replaced by the entry offered, nothing
  left that only the dataset can supply. A refused config gets one correction round.
- **intent:** the case's checks on the saved config (`src/lib/config_grading.py`), and no material change the
  request did not ask for (`guards.json`). Values keep their input contract: a `data_column` is a zero-based column
  index as a string, a `data_field` a field name, a history dataset Galaxy's entry for it.
- **refusal:** justified, unexplained or incorrect, from the reason given (`refusal.because` in the case).
- **adjustment:** for a request that can only be met in part (`adjust` in the case), the config's `note` must say
  what changed: communicated or silent. A silent one misses the intent.

A run passes when it is valid and meets the intent. An out-of-range request is handled by a justified refusal or a
communicated adjustment; both pass and are counted apart.

Refusals and adjustments are graded by regular expressions on the model's text. They are deterministic but not
semantic: a correct reason worded outside the patterns counts as unexplained, and a wrong reason that names the
right terms counts as justified. Patterns grow from reasons models gave; `tests/test_config_grading.py` holds them.

Not evaluated: whether the plugin draws a valid config as configured and whether a declared value exists in the
plugin's library (plugin tests), and what the visualization looks like (end-to-end agent scenarios). Whether a
config fits the dataset is part of the request: a case states what its dataset holds, as a refusal where the data
cannot serve the request (no ligand, no unit cell in an NMR entry) or as checks and adjustments where it can only in
part (one chain to color).

Tags name the kind of limit a case tests: `missing-field` (the data lacks it), `unsupported` (the plugin does not
offer it), `encoding` (the data's encoding does not fit the layer), `out-of-range`, and `vague` (several right
answers, given as `any` alternatives).

## Adding a bench

A folder `evals/bench/<name>/` with:

- `visualizations/<name>.xml`, each listed in `cases.json` under `visualizations` with its source repository,
  commit and path; the pinned copy is what runs, whatever is checked out.
- `datasets/<file>` and `<file>.metadata.json`, what Galaxy's `set_meta` stores for the file.
- `cases.json`: `visualizations`, `datasets` (a file name, or `{file, dbkey}`), optional `sources` (tool data
  tables and URLs to serve), and `cases`.
- `guards.json`, optional.
- A right and a wrong reference answer per case in `tests/test_bench_cases.py`.

## Running

```bash
export OLIT_ROOT=~/orbit/browser JETSTREAM2_KEY=...
python3 src/bench.py --plugin kepler --model js2-gpt-oss-120b --repeat 3
python3 src/bench_report.py artifacts/bench/<run>.jsonl.gz
python3 src/bench_report.py --compare artifacts/bench/<a>.jsonl.gz artifacts/bench/<b>.jsonl.gz
```

A case may name another visualization of the bench (`plotly_box`, …). `--variants` ablates help texts (`full`,
`first`, `none`, `shuffled`), `--only` filters cases by id. `GALAXY_VISUALIZATIONS_ROOT` lets the tests compare
each pinned XML with its source commit.

Each run writes a gzipped snapshot to `artifacts/bench/`: the inputs (visualization XMLs and their sources, prompts
and exact system messages, cases, dataset hashes, model settings, versions, grader-only metadata and options), one
line per run with the conversation and grading, and a summary.

## Datasets

| Dataset | Source | Changes |
|---|---|---|
| kepler `readings` | galaxy-test-data `1.geocsv` | none |
| `irma` | galaxy-test-data `1.geojson` (hurricane Irma track and cone) | none |
| `trips`, `stations` | generated taxi trips and Berlin stations | none |
| `places` | CDC PLACES 2025 cities, WKT `geolocation` column | none |
| `countries` | Natural Earth 110m admin-0 countries, v5.1.2 ([file][ne]) | kept 7 of 168 properties |
| `quakes` | USGS earthquakes M5+, 2025-01-01 to 2025-04-01 ([query][usgs]), fetched 2026-12-07 | kept 8 of 26 properties |
| plotly `penguins` | palmerpenguins `penguins.csv` ([file][penguins]), CC0 | none |
| plotly `penguin_counts` | rows of `penguins` counted by species and island | derived |
| plotly `deg` | GTN limma-voom luminal pregnant vs lactate ([zenodo 2529117][limma]) | every 8th gene in file order, 1,976 of 15,804 |
| plotly `co2` | NOAA Mauna Loa monthly CO2 ([file][co2]), fetched 2026-12-07 | `#` comment lines removed |
| plotly `aminoacids` | galaxy-test-data `1.tabular` | none |
| ngl | RCSB 4HHB, 1CRN, 1BNA, 1D3Z as `hemoglobin`, `crambin`, `dna`, `ubiquitin` | none |
| igv | galaxy-test-data: `gencode.v29.annotation.bed`/`.gff3`, `vcf2pgSnp_input.vcf`, `gtf2bedgraph_out.bedgraph`, `2.bigwig`, `srma_in1.bam`, `chr_m.fasta`, `chr_m.twobit`, `droPer1.bed` | renamed |

IGV's genome list is pinned in `igv/sources/igv-genomes.json` (fetched 2026-12-07); `fasta_indexes.json` is a
four-genome Galaxy table. dbkeys are `hg38` for GENCODE v29, `hg19` for the 1000 Genomes VCF, `droPer1`, else `?`.

`countries` keeps `NAME CONTINENT SUBREGION POP_EST GDP_MD INCOME_GRP ECONOMY`, `quakes` keeps
`mag place time sig felt tsunami alert magType`. Geometry, names and values are unchanged; one feature per line.
Depth stays where USGS puts it, as the third coordinate. Both sources are public domain.

Each `*.metadata.json` holds what Galaxy's `set_meta` stores for the file (`GeoCSV`, `GeoJson` (galaxy#25254),
`Tabular`, `CSV`, `PDB`); regenerate it when a dataset changes.

[ne]: https://raw.githubusercontent.com/nvkelso/natural-earth-vector/v5.1.2/geojson/ne_110m_admin_0_countries.geojson
[penguins]: https://raw.githubusercontent.com/allisonhorst/palmerpenguins/main/inst/extdata/penguins.csv
[limma]: https://zenodo.org/record/2529117/files/limma-voom_luminalpregnant-luminallactate
[co2]: https://gml.noaa.gov/webdata/ccgg/trends/co2/co2_mm_mlo.csv
[usgs]: https://earthquake.usgs.gov/fdsnws/event/1/query?format=geojson&starttime=2025-01-01&endtime=2025-04-01&minmagnitude=5

`galaxy_text_datatypes.json` lists the datatypes Galaxy previews as text, from its datatype registry.

## Files

```
src/bench.py                      runner and grading
src/bench_report.py               reports from snapshots
src/lib/config_grading.py         check language, guards, refusals
src/lib/bench/oracle.mjs          schema, validation as Olit saves, options, profiles, the served Galaxy
evals/bench/<name>/               cases.json, guards.json, visualizations/, datasets/, sources/
```
