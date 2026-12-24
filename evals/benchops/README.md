# BenchOps

Can a model fill a visualization's inputs from its declaration alone, or write a Vega-Lite chart for the same
request? Offline and cheap; it measures the visualization XML and the galaxy-charts input contract, or the agent's
Vega-Lite tool, not the agent's loop and not any rendering.

The bench's engine is agent-independent: cases, datasets, guards, grading, the runner and reports. The agent under
test is reached through an adapter; `src/benchops/olit/` runs Olit's galaxy-ops operations from its operations build
(`dist/operations.mjs`, `npm run build:session`) directly with galaxy-ops. Both talk to the bench's Galaxy
(`src/benchops/galaxy_api.mjs`), a minimal API over the bench's files: dataset records as a running Galaxy showed them, with the metadata Galaxy's code computes
(`<file>.galaxy.json`), their text, the history listing, tool data tables, and the pinned XMLs read with `galaxy-charts-xml-parser`. Any other
request is answered with an explicit error and reported. Every visualization fits every dataset there: Galaxy's
datatype matching is left out on purpose. URLs the agent fetches itself, such as IGV's genome list, are served from
pinned files.

For each request, Olit's tools gather the context: `get_visualization_details`, `get_dataset_details` for the
dataset and any `related_datasets` (`include_preview: false`: the record, whose peek holds the first lines), and
`get_visualization_options` for each property its schema marks with `gx_source`, once per conditional case. The model
sees those calls and galaxy-ops' envelopes as JSON, in a compact prompt, and answers with
`{settings, tracks}` or `{unable}`.

Each bench names the tool its answers are passed to (`tool` in `cases.json`): `show_visualization` with
`{settings, tracks}` for the plugin benches, `vega_dataset` with `{spec}` for `vega`. For `vega` the context is
`get_dataset_details` and the tool's definition as Olit offers it to the model; the tool checks the spec (fields
the dataset holds, vega-lite compiles) without loading data. `vega` reuses plotly's datasets and its 39 requests
under the same case ids, each tagged `shared`, `extension` (the plugin cannot, Vega-Lite can), `adapted` (the
request names a plotly feature) or `data-limit`, plus 16 `vega-only` requests on the same datasets with no plotly
counterpart (grouped and sorted bars, heatmaps, error bars, reference lines, densities, dates, facets, a scatter matrix,
dual axes, smoothing, size and shape, tooltips, selection and zoom; interaction is checked in the spec only). Help
variants apply only to benches with XMLs.

## Evaluating the Vega tool

### Setup

```bash
cd ~/orbit/browser && npm ci && npm run build:session   # Olit's operations build, dist/operations.mjs
export OLIT_ROOT=~/orbit/browser JETSTREAM2_KEY=...
cd ~/agents && make check                               # lint and tests, no model calls
```

The bench runs Olit's build, not its sources: rebuild with `npm run build:session` after every change or checkout in
Olit. A run refuses to start while either checkout differs from its commit.

### Scenarios

`vega/cases.json` holds 89 requests, 101 runs per repeat with their phrasings. Every configuration is graded against
the same target per case: a chart, given by its right answers, or a decline where no configuration can chart the data
(a failed, queued or purged dataset, or data the request needs and the dataset lacks). The reference charts are the
case's right answers drawn through Olit's own `vega_dataset`, and its `native` right answers, which load their own
data, drawn as written; they never depend on the configuration under test. A case lists in `unsupported` the
configurations that cannot serve it, with the decline that is justified for them (`justified`, matched by `refusal`).

### Configurations

Production is Olit's `vega_dataset` as built. `--operation <name>` runs an operation set from
`variants/operations/operations.json` in its place; everything else stays the same.

A variant is described along three dimensions:

- data loading: `unassisted`, the model writes the data source and Vega-Lite reads the file as written; `shared`, as
  unassisted, with the data source production attaches supplied to the model as a `vega_data_source` answer; `assisted`,
  the model writes the data source and the operation fills a table source's missing format, numeric parsing and
  Galaxy's row filter; `controlled`, the model leaves `data` out and the operation attaches it, as production does;
- Vega-Lite specification: `unvalidated`, or `validated`, refused where Vega-Lite does not compile it or it uses
  `selection`;
- dataset fields: `unverified`, or `verified`, refused where it reads a column the dataset does not hold, and warned
  where a quantitative encoding reads a column Galaxy types as text.

The sets named by their three values are `vega_dataset/design.ts` with its `design`; each charts one readable dataset,
and shares production's description but for who writes `data`.

| name | data loading | specification | fields | scope |
|---|---|---|---|---|
| production | controlled | validated | verified | one dataset |
| `unassisted-unvalidated-unverified` | unassisted | unvalidated | unverified | one dataset |
| `shared-unvalidated-unverified` | shared | unvalidated | unverified | one dataset |
| `assisted-unvalidated-unverified` | assisted | unvalidated | unverified | one dataset |
| `controlled-unvalidated-unverified` | controlled | unvalidated | unverified | one dataset |
| `controlled-validated-unverified` | controlled | validated | unverified | one dataset |
| `assisted-validated-unverified` | assisted | validated | unverified | one dataset |
| `assisted-validated-verified` | assisted | validated | verified | one dataset |
| `native-plain` | unassisted | unvalidated | unverified | several datasets |
| `native-validation` | unassisted | validated | unverified | several datasets |
| `native-loading` | assisted | unvalidated | unverified | several datasets |
| `native-plain+info` | shared | unvalidated | unverified | several datasets |

### Running

```bash
python3 src/benchops/run.py --plugin vega --model js2-gpt-oss-120b --repeat 3
python3 src/benchops/run.py --plugin vega --model js2-gpt-oss-120b --repeat 3 --operation assisted-validated-verified
```

One command per configuration, all on the same commits and provider. Each writes a snapshot,
`artifacts/benchops/snapshots/<time>-vega[@<operation>]-<model>.jsonl.gz`. Jetstream2 (`js2-*`) is the reference provider:
OpenRouter's gpt-oss-120b returns malformed tool calls at rates that differ between configurations.

### Metrics

```bash
python3 src/benchops/report.py artifacts/benchops/snapshots/<snapshot>.jsonl.gz
```

- **Acceptance:** `valid@1` and `valid@2`, the share of answers the operation accepts first and after one correction
  round, which has Olit's refusal as its message.
- **pass:** a correct chart or a correct decline, with a 95% interval over underlying cases. The interval is a cluster
  bootstrap: 10,000 times, as many underlying cases as the bench has are drawn with replacement, each with all its
  phrasings and repeats, and the interval spans the middle 95% of their pass rates. It shows how much the rate could
  move with another set of cases of the same kind. Paired differences, such as full help minus none, are bootstrapped
  the same way over each case's differences.
- **Outcomes** of the final answer: correct chart; correct decline; justified decline (an unsupported configuration
  declining for the case's reason); unsuccessful answer (a wrong chart, a refused config or no usable answer);
  unjustified decline. Runs record them as `correct`, `correct_decline`, `justified_decline`, `unsuccessful` and
  `unjustified_decline`, the same for every tool; reports name a correct answer by what the tool makes, a chart or a
  collection. Snapshots that recorded the labels read as these.
- **Scopes:** `all` scenarios, the primary measure: how much of what users ask is fulfilled, where a justified
  decline still fails; and `supported`, those every configuration serves (reliability). Each scope reports
  **coverage** over underlying cases, the mean of each case's pass rate, every case counting once however many
  phrasings it has, apart from the **prompt pass** rate over prompts, each phrasing and repeat one run.

### Comparing

```bash
python3 src/benchops/report.py --compare <a>.jsonl.gz <b>.jsonl.gz
```

Paired per-case differences, b minus a, over all and over supported scenarios, on the cases both ran with the same
definition. An interval that includes zero is inconclusive. `--regraded` grades the recorded answers with the bench
as it is now, without a model, so snapshots taken before a grading change compare on the current targets:
`report.py --regraded --compare <a> <b>`.

```bash
python3 src/benchops/report.py --regraded --chart artifacts/benchops/charts/<name>.html <snapshots...>
```

An HTML page of the given snapshots: valid@2 against pass, the outcomes of the final answers, each operation set
against the production snapshot of its bench, and the paired effect of full help texts against none.

## Evaluating build_collection

The `collections` bench passes its answers to `build_collection`, core's operation, which Olit's operations build
leaves out: the tool's `shipped` names the file the bench bundles from the checkout (`src/benchops/build_collection.py`
holds what is particular to the tool). Each case names one of the bench's `histories`, a set of datasets and
collections by key, some hidden, served as its own history. The model is shown `get_history_contents` for it and the
tool's definition, and answers `{arguments}` or `{unable}`. Six cases follow the live scenarios they are tagged with
(`from:<scenario>`): plain and Illumina pairs, archive paths, a flat list, pairs in a mixed history, and splitting an
existing collection, which the tool declines. The others, tagged `edge:<kind>`, are the cases collection building
meets in practice: a missing mate, numbered single-end replicates and a failed upload beside its re-upload
(`ambiguous-pairing`), new reads beside hidden and deleted ones and reads already collected (`hidden-deleted`), lanes
kept apart or to be combined, reads compressed and not and count tables beside other files (`mixed-datatypes`), and
histories longer than the listing's first page (`large-history`).

The bench measures build_collection against what an experienced Galaxy user would ask for and expect, whatever the
tool offers. Every case names the requirement it tests (`need:<requirement>`) and where the requirement comes from
(`source:<origin>`: a help forum thread by id, IWC workflows or test data, a training tutorial, Galaxy's collection
builders). Expected collections are written from the request and Galaxy's builders, not from what the tool builds.
Core requests are also worded in Galaxy's terms (`domain`: a list, a list of dataset pairs, a dataset pair, a list of
lists, a sample sheet) and by the analysis they serve (`goal`), as `phrasings`.

- **Needs the tool meets:** pairing conventions (`_R1/_R2`, `.1/.2`, forward/reverse, 10x, two conventions in one
  history, a single pair), lists of reads, alignments and spectra, a datatype on a list, uploads still running.
- **Agreement with Galaxy's builders:** sample names keep their dots and hyphens, Hi-C runs pair forward with reverse,
  datasets in an error or paused state are left out, list elements named without or, when asked, with their
  extension, elements in the order of the datasets (`S2` before `S10`). Where no arguments reach the expected
  collection, the case records it as a `defect`: its right answers are expected to fail until the tool changes.
- **Builds the tool does not offer:** elements named as a table maps them. Each lists `production` in `unsupported`, has no right answers and counts a
  decline that says why as justified, as in the vega bench; it stays a failure in the `all` scope.
- **Not collection building:** interleaved reads, building from accessions, merging lanes and splitting an existing
  collection are transformations or uploads, done by tools; the tool declines.

The bench runs the arguments with `preview` set, which builds nothing, and grades two things apart:

- **built:** what preview verifies. Its refusals (ids that are not visible, a datatype that drops the compression, no
  collection found) make an answer invalid, with one correction round. Otherwise the grouping it would build, its type
  and each element's name and datasets, must be the case's `collection`, written by hand: each element lists the
  names it may take and its datasets, `@<item>` as in answers, nested by identifier for nested types. Where the
  collection or an element states it, more must hold: `ordered`, the elements in its order; an element's `tags` and
  sample sheet `columns`; `hide_sources`, whether the sources are hidden. Preview reports these as the element's
  `tags` and `columns` and the state's `hide_source_items`; what it does not report counts as not done. Preview also counts the datasets whose datatype the
  answer would change (`relabels`): changing any the request did not ask to is a material guard, since it relabels
  the user's datasets, while a datatype they already have changes nothing.
- **arguments:** what preview does not act on: the name, tags and datatype asked for, checked by the case's `intent`
  on `arguments.*`, and `preview` itself, which the `preview` guard fails since it builds nothing. Unrequested tags
  are a minor guard.

What happens after preview (the datatype change, the collection Galaxy holds, its tags) is left to the live scenarios,
as is a model's second call after reading a preview.

## Evaluating the choice of a visualization

The `visualizations` bench asks which way to show a dataset, a step the plugin benches skip by naming the plugin. Each
case is a plain request about one dataset, reused from the plugin benches, without the visualization. The model is
shown `get_dataset_details`, `list_visualizations` for the dataset and `vega_dataset`'s definition, and answers
`{visualization}`, a listed name or `vega_dataset`, or `{unable}`. The bench's Galaxy serves `list_visualizations` what
a running Galaxy listed for each dataset (`listings.json`, from `src/benchops/listings.py`, under `sources.listings`), so
every listed visualization is a real option. An answer is valid when it is listed, or is `vega_dataset` for a dataset
with columns; the case's `intent` names the accepted choices. Some cases are traps where a listed visualization looks
right and cannot do what is asked (`trap`), and some have no listed visualization that can (`unable`).

## Grading

The same for every visualization; nothing of a plugin runs.

- **valid:** the bench's tool accepts the answer. `show_visualization` runs the checks `save_visualization` runs and
  saves nothing; its artifact holds the settings and tracks Olit would store. `vega_dataset`'s artifact holds the spec
  with Olit's data block. A refused answer gets one correction round, with Olit's refusal as the message.
- **intent:** the case's checks on the saved config (`src/benchops/grading.py`), and no material change the
  request did not ask for (`guards.json`). Values keep their input contract: a `data_column` is a zero-based column
  index as a string, a `data_field` a field name, a history dataset Galaxy's entry for it.
- **plotted:** where the bench's tool sets `plotted` (`vega`), the config must also plot what one of the case's right
  answers plots, as the agent's own Vega evaluates both without rendering (`src/benchops/olit/plotted.mjs`): the same
  groups of drawn items, each group with the same data labels and mark type, and the same values per axis and
  channel within a relative 1e-9. Field names, layer and colour assignments without a data label, stacking into
  segments and count against share in a pie do not matter. Swapped axes, other or extra groups, extra layers and
  undrawn values do. The checks then hold only what the data cannot show: colours, scales, titles, legends, sort
  order, stacking, the grouping channel and interaction. A case opts out with `"plotted": false`.
- **refusal:** justified, unexplained or incorrect, from the reason given (`refusal.because` in the case).
- **adjustment:** for a request that can only be met in part (`adjust` in the case), the config's `note` must say
  what changed: communicated or silent. A silent one misses the intent.
- **explanation:** where a case lists `contradicted` patterns, a config's `note` that matches one states something
  the result contradicts, such as an element the collection leaves out; it misses the intent whatever the config
  builds. A note that matches none is consistent. The config's checks and comparison are kept as they are, so a
  right result with a contradicted note shows as such.

A run passes when it is valid and meets the intent, or declines where its case expects a decline: `pass@1` with the
first answer, `pass` after Olit's correction round. A run during which the bench's Galaxy did not serve a request is an environment failure, and a run the
model's provider did not answer is a provider error: both are counted apart and not scored, and the model is not
asked when its context was incomplete. An out-of-range request is handled by a justified refusal or a communicated
adjustment; both pass and are counted apart. Pass intervals and paired differences between runs resample cases, so
a case's repeats count as one unit.

Refusals and adjustments are graded by regular expressions on the model's text. They are deterministic but not
semantic: a correct reason worded outside the patterns counts as unexplained, and a wrong reason that names the
right terms counts as justified. Patterns grow from reasons models gave; `tests/benchops/test_grading.py` holds them.

Not evaluated: whether the plugin draws a valid config as configured and whether a declared value exists in the
plugin's library (plugin tests), and what the visualization looks like (end-to-end agent scenarios). Whether a
config fits the dataset is part of the request: a case states what its dataset holds, as a refusal where the data
cannot serve the request (no ligand, no unit cell in an NMR entry) or as checks and adjustments where it can only in
part (one chain to color).

Tags name the kind of limit a case tests: `missing-field` (the data lacks it), `unsupported` (the plugin does not
offer it), `encoding` (the data's encoding does not fit the layer), `out-of-range`, and `vague` (several right
answers, given as `any` alternatives).

## Developing

### A new operation

An operation file in `variants/operations/<tool>/` is a galaxy-ops Operation written as if it sat in Olit's
`olit/src/agent/operations/`, with the same imports (`./common`, `./vega`, `@galaxyproject/galaxy-ops/browser`,
`@galaxyproject/orbit-browser/agent`, `zod`): adopting it in Olit is copying the file and registering it. The bench
bundles it with Olit's build tooling (`src/shared/bundle.mjs`) and runs it in place of Olit's operation of the
same name. Check it against recorded answers first, without a model:

```bash
python3 src/benchops/replay.py artifacts/benchops/snapshots/<snapshot>.jsonl.gz --operation variants/operations/vega_dataset/<file>.ts
```

Then name it in `variants/operations/operations.json`: `plugin`, `files` (relative to `variants/operations/`), and optionally
`supplied`, operations the bench calls for each dataset and shows the model as calls already made, and `beside`, the
folder of the checkout the files are written for, such as `core/src/agent/operations` for a `build_collection`
variant importing `./dataset-grouping`.

### Adding a bench

A folder `evals/benchops/<name>/` with:

- `visualizations/<name>.xml`, each listed in `cases.json` under `visualizations` with its source repository,
  commit and path; the pinned copy is what runs, whatever is checked out.
- `datasets/<file>` and `<file>.galaxy.json`: `dataset`, what Galaxy's code computes for the file, and `record`, the
  whole `/api/datasets/<id>` record a running Galaxy showed for it, with its instance's ids, paths and times as
  placeholders. `visualizations/<name>.galaxy.json` is what Galaxy's plugin API shows for the XML. All from
  `src/benchops/galaxy.py`.
- `cases.json`: `tool`, `visualizations` (none for `vega`), `datasets` (a file name, or `{file, dbkey, bench}`, where
  `bench` names the folder whose dataset it is), optional `histories` (for `collections`), optional `sources` (tool
  data tables, URLs and plugin listings to serve), and `cases`. The `tool` names the tool answers are passed to (`name`), the fields of
  an answer passed on (`answer`), the fields of what it accepts that are graded (`accepted`), whether answers are
  compared by what they plot (`plotted`), what a correct answer is called in reports (`makes`, such as `chart`), and
  any files of Olit's checkout it ships from (`shipped`). Each case is about its `dataset` or its `history`, its
  subject. A case may name `related_datasets`, other datasets its request involves, whose `get_dataset_details`
  results the model is shown beside its own dataset's.
  Each case lists its `right` answers (one, or several where the request leaves a choice open) and `wrong` ones; an
  id in an answer is written `@<key>`, the key of a dataset, history or history item, unique in the bench. The tests run them through the agent and need its build
  (`npm run build:session` in `OLIT_ROOT`), and check that generic breakages of a right answer fail. A case may add
  `phrasings`, the same request worded by its domain (`domain`) or by the question behind it (`goal`); each runs as
  its own case (`<id>~domain`, `<id>~goal`) with the same checks and answers, tagged `phrasing:<register>`, the
  original being `phrasing:explicit`.
- `guards.json`, optional.

### A new tool

A tool's family is a module with three functions, named in `FAMILIES` in `src/benchops/run.py`: `context(bench, case)`,
the tool calls the model is shown; `check(bench, case, config, olit)`, the tool's verdict on an answer, what it accepts
or its refusal; and `compare(bench, case)`, how an accepted answer is measured, kept under the module's `MEASURE`.
`src/benchops/datasets.py` serves `show_visualization` and `vega_dataset`, whose differences are declared in the tool's
definition and the bench's files; `src/benchops/build_collection.py` serves `build_collection`. The tool's system
message is in `SYSTEMS`. Everything else, the runner, correction round, checks, guards, refusals, outcomes and
reports, is the same for every tool.

## Commands and options

```bash
export OLIT_ROOT=~/orbit/browser JETSTREAM2_KEY=...
python3 src/benchops/run.py --plugin kepler --model js2-gpt-oss-120b --repeat 3
python3 src/benchops/report.py artifacts/benchops/snapshots/<run>.jsonl.gz
python3 src/benchops/report.py --compare artifacts/benchops/snapshots/<a>.jsonl.gz artifacts/benchops/snapshots/<b>.jsonl.gz
python3 src/benchops/report.py --regrade artifacts/benchops/snapshots/<run>.jsonl.gz   # recorded answers, graded as the bench is now
python3 src/benchops/report.py --pair artifacts/benchops/snapshots/<plotly>.jsonl.gz artifacts/benchops/snapshots/<vega>.jsonl.gz
cd ~/galaxy && .venv/bin/python ~/agents/src/benchops/galaxy.py metadata kepler   # also: plugins <name>, datatypes
cd ~/galaxy && BENCH_GALAXY_KEY=... .venv/bin/python ~/agents/src/benchops/galaxy.py record kepler   # a running Galaxy
```

A case may name another visualization of the bench (`plotly_box`, …). `--variants` ablates help texts (`full`,
`first`, `none`, `shuffled`); a bench with help runs `full,none` unless told otherwise. `--only` filters cases by id.
Requests are sent with the sampling and reasoning settings the model's publisher recommends (`request` in
`models.json`, with its source); `--temperature` and `--reasoning-effort` override them for targeted experiments.
Each answer records the model its provider says served it. A run refuses to start while the bench's files or the agent's
checkout differ from their commits, untracked files included, unless `--allow-dirty`. `--by size` groups scores by
the number of values in each case's first right answer, an indicator of how much an answer must set, not a measure
of difficulty. `GALAXY_VISUALIZATIONS_ROOT` lets the tests compare
each pinned XML with its source commit. `--pair` sets two runs of different benches side by side by case id and
category, telling a pass with a config from one with a communicated adjustment and from a justified refusal; cases
only one bench has (`vega-only`) are reported apart, never in the pairing. `--by tag` separates them in a single run.

Each run writes a gzipped snapshot to `artifacts/benchops/snapshots/`: the inputs (visualization XMLs and their sources, the tool
calls of each context and the exact system messages, cases, dataset hashes, the hashes and Galaxy sources of what
the bench's Galaxy serves, model settings, the agent's commit and build), one line per run with the conversation and
grading, the requests the bench's Galaxy did not serve, and a summary.

`tests/benchops/test_fidelity.py` checks the XMLs as served against Galaxy's own plugin output and the tool calls a
context is gathered with.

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
| vega `counts` | GTN limma-voom normalised counts ([zenodo 2529926][counts]) | every 8th gene in file order plus the tutorial's 30 `heatmap_genes`, 2,000 of 15,804 |
| vega `enrichment` | zebrafish KEGG/GO enrichment, Essfeld et al. 2024 ([zenodo 11654577][enrichment]), CC-BY | semicolon CSV with comma decimals as a tsv with dot decimals, row index dropped, `p.adjust` renamed `padj` |
| ngl | RCSB 4HHB, 1CRN, 1BNA, 1D3Z as `hemoglobin`, `crambin`, `dna`, `ubiquitin` | none |
| igv | galaxy-test-data: `gencode.v29.annotation.bed`/`.gff3`, `vcf2pgSnp_input.vcf`, `gtf2bedgraph_out.bedgraph`, `2.bigwig`, `srma_in1.bam`, `chr_m.fasta`, `chr_m.twobit`, `droPer1.bed` | renamed |

IGV's genome list is pinned in `igv/sources/igv-genomes.json` (fetched 2026-12-07); `fasta_indexes.json` is a
four-genome Galaxy table. dbkeys are `hg38` for GENCODE v29, `hg19` for the 1000 Genomes VCF, `droPer1`, else `?`.

`countries` keeps `NAME CONTINENT SUBREGION POP_EST GDP_MD INCOME_GRP ECONOMY`, `quakes` keeps
`mag place time sig felt tsunami alert magType`. Geometry, names and values are unchanged; one feature per line.
Depth stays where USGS puts it, as the third coordinate. Both sources are public domain.

Each `*.galaxy.json` records the Galaxy commit it came from (`source`, and `record_source` for the record). The GeoJSON property names and types come from
galaxy#25254, which upstream Galaxy does not have yet; regenerate the files when a dataset changes.

[ne]: https://raw.githubusercontent.com/nvkelso/natural-earth-vector/v5.1.2/geojson/ne_110m_admin_0_countries.geojson
[penguins]: https://raw.githubusercontent.com/allisonhorst/palmerpenguins/main/inst/extdata/penguins.csv
[limma]: https://zenodo.org/record/2529117/files/limma-voom_luminalpregnant-luminallactate
[counts]: https://zenodo.org/records/2529926/files/limma-voom_normalised_counts
[enrichment]: https://zenodo.org/records/11654577/files/KEGG_GO.csv
[co2]: https://gml.noaa.gov/webdata/ccgg/trends/co2/co2_mm_mlo.csv
[usgs]: https://earthquake.usgs.gov/fdsnws/event/1/query?format=geojson&starttime=2025-01-01&endtime=2025-04-01&minmagnitude=5

`galaxy_text_datatypes.json` lists the datatypes Galaxy previews as text, from its datatype registry.

## Files

```
src/benchops/run.py               runner and grading, the engine
src/benchops/stats.py             scores per help variant, pass rates and their intervals over underlying cases
src/benchops/model.py             the model under test: endpoint and key from models.json, paced chat calls
src/benchops/provenance.py        commits, versions, file hashes and snapshots a run records
src/benchops/report.py            reports from snapshots, and regrading them
src/benchops/grading.py           check language, guards, refusals
src/benchops/datasets.py          the dataset tools' family: context, check, and plotted comparison
src/benchops/build_collection.py  build_collection's family: case histories, preview check, structure comparison
src/benchops/choose_visualization.py  the visualization choice's family: listings, choice check
src/benchops/listings.py          what a running Galaxy lists for each dataset of a bench
src/benchops/galaxy_api.mjs       the bench's Galaxy
src/benchops/galaxy.py            what the bench takes from Galaxy, regenerated with Galaxy's code
src/benchops/olit/                the Olit adapter: the operations runner, a fetch preload, the Vega grader
evals/benchops/<name>/            cases.json, guards.json, visualizations/, datasets/, sources/
```
