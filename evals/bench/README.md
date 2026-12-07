# Config benchmark

Can a model fill a visualization plugin's inputs from the plugin's declaration alone? Offline and cheap; it measures
the plugin XML and the galaxy-charts input contract, not Olit's loop.

The model sees what Olit's `get_visualization_details` returns, a profile of the dataset, and, for inputs whose
options live in the history, a tool data table or a URL, what `get_visualization_options` would list. It answers a
request with `{settings, tracks}` or `{unable}`. A bench's datasets form the one history Galaxy is served with.

## Grading

- **valid:** as Olit's `save_visualization` checks a config, with Olit's own `visualization-inputs.ts`: the runtime's
  `validateValues`, defaults filled, each option id replaced by the entry offered, nothing left that only the dataset
  can supply. A refused config gets one correction round.
- **correct:** the resolved config opens as configured. Browser drawing is not verified. Per plugin:
  - kepler: the plugin's mapper, then kepler's reducers in Node.
  - plotly: the plugin's variant mappers with its galaxy-charts, Galaxy's dataset API served from the files.
  - ngl: the settings against NGL's registries and the structure NGL parses; the plugin's code is not run.
  - igv: the config only; track types from the plugin's `src/config.yml`, tracks checked against the genome.
- **intent:** the case's checks on that view, and no material change the request did not ask for (`guards.json`).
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
PLUGIN_ROOT=~/galaxy-visualizations/packages/plotly python3 src/bench.py --plugin plotly --model js2-gpt-oss-120b
python3 src/bench_report.py artifacts/bench/<run>.jsonl.gz
python3 src/bench_report.py --compare artifacts/bench/<a>.jsonl.gz artifacts/bench/<b>.jsonl.gz
```

A case may name another visualization of the same package (`plotly_box`, …). `--variants` ablates help texts (`full`, `first`, `none`, `shuffled`), `--only` filters cases by id.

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

## Files

```
src/bench.py                      runner and grading
src/bench_report.py               reports from snapshots
src/lib/config_grading.py         check language, guards, refusals
src/lib/bench/oracle.mjs          schema, validation as Olit saves, options, the served Galaxy
src/lib/bench/plugins/<name>.mjs  profile and render per plugin: kepler, plotly, ngl, igv
evals/bench/<name>/               cases.json, guards.json, datasets/, sources/
```
