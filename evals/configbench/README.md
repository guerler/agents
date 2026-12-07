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

Grading is deterministic and keeps four measures apart, so a run can tell a config the runtime refuses from one that
opens wrongly, from one that opens correctly but is not what was asked:

- **valid:** the contract, the runtime's `validateValues`. A field must also be one the dataset's Galaxy metadata
  offers, read from `<dataset>.metadata.json`, as Olit's save requires. A refused config gets one correction round
  with the issues, as a refused save does.
- **correct:** independent of the request, every configured layer opens as configured. Material problems fail it: a
  layer the mapper skips, one kepler does not load or loads without its position columns, or kepler drawing layers of
  its own in place of configured ones. Minor ones are only reported: a field a layer type ignores, an unknown
  palette, an incomplete custom view, layers kepler creates when the config names none.
- **intent:** the case's checks on what the visualization opens with, and no material change the request did not
  ask for. The checks allow equivalent answers (one layer or two, either direction where none was asked, any light
  base map) and leave unasked parameters free.
- **refusal:** a refusal is *justified* when the case allows one and the reason states why the request fails,
  *unexplained* when it gives another reason, and *incorrect* when the request was feasible. Only a justified one
  passes.

A run **passes** when the answer is valid, meets the intent and, for a config, is correct.

**Levels.** The contract runs in the galaxy-charts runtime. The render runs the plugin's mapper and then kepler's
own reducers in Node, with the payload the plugin's `main.jsx` dispatches, and reads kepler's state: its layers,
channels, palettes, tooltip, view, style and read-only flag. That is what the map opens with, short of drawing it;
WebGL drawing in a browser is not verified here, and a snapshot's `grading.levels` says so.

**Cases.** `cases.json` (version 2) states each case's intent as checks on that state, in the language of
`src/lib/config_grading.py`: path checks (`eq`, `in`, `between`, `contains`, `same_items`, ...), `layer` (some layer
holds all), `layers` (every layer holds all), `any` (alternatives) and `not`. A case that allows a refusal lists in
`refusal.because` the patterns its reason must match. `cases.v1.json` holds the path assertions on the mapper's
output that runs up to 2026-12-07T21 were graded with; it is kept for those records and not run.

**Guards.** `guards.json` lists changes a request did not ask for, each material or minor: removing the base map and
a view that shows none of the data are material; another style, a tilt or a hidden panel are minor. A case's own
checks on a guard's paths waive it, as does its `waive` list.

**Grading versions.** Version 1 graded path assertions on the mapper's output; version 2 is the above. Runs graded
differently are not compared. `--regrade` grades an earlier record's stored answers again with the current cases,
guards and grader, without a model, and keeps the record it came from unchanged:

```bash
python3 src/configbench.py --regrade artifacts/configbench/<run>.jsonl.gz   # a <now>-<plugin>-<model>.regraded snapshot
```

## Running

```bash
export OLIT_ROOT=~/orbit/browser JETSTREAM2_KEY=...
PLUGIN_ROOT=~/galaxy-visualizations/packages/kepler \
    python3 src/configbench.py --model js2-gpt-oss-120b --repeat 3
python3 src/configbench.py --model js2-gemma-4-31b-it --variants full,none --only places
```

- `--model` is an id from `evals/models.json`, resolved through Olit's provider registry as the scenario suite does:
  `js2-gpt-oss-120b`, `js2-gemma-4-31b-it` and `js2-qwen-3.8-27b` run free on Jetstream2. A request sends
  `response_format` and, with `--temperature`, a temperature; anything it leaves out takes the provider's default.
- `--variants` ablates the inputs' help texts: `full`, `first` (first sentence only), `none`, and `shuffled`
  between inputs with a fixed seed.
- `--only` runs the cases whose id contains the text.
- `GALAXY_CHARTS_ROOT` points the contract at a galaxy-charts checkout, built with `npm run build`, instead of the
  version installed in `OLIT_ROOT`.

## Snapshots

Each run writes its record to `artifacts/records/configbench/` (local, never committed) and a gzipped copy to
`artifacts/configbench/`, the snapshot that is committed. One JSON object per line:

- **First line, `meta`** (format 2): every input the run used, so a later report needs nothing else.
  - `run`: plugin, help variants, repeats, case filter, help seed, correction rounds, workers, pacing.
  - `model`: the models.json id, provider, model name, endpoint, the key's variable name (never the key) and the
    request settings as sent.
  - `versions`: this repository, the plugin and Olit (commit, and whether the checkout differed from it),
    galaxy-charts and where it came from, kepler.gl, node, python.
  - `plugin`: the plugin XML in full.
  - `datasets`: each file by path, sha256 and size; the files stay in this repository.
  - `cases`: the case definitions as run. The request reaches the model; `expect` and `assert` only the grader.
  - `prompt`, **what the model was shown**: the system text, the visualization details per help variant (the
    resolved `parameters_schema` and the hint), the dataset profiles, and `system_messages`, each distinct system
    message exactly as sent, keyed `<variant>/<dataset>`.
  - `grading`, **what only the grader reads**: the grading version, the levels the render reached and what it did
    not verify, the guards, each dataset's Galaxy metadata, and the options the runtime resolves from it for every
    field input, by path (a conditional's case in brackets, such as `tracks.position[columns].layer[point].lat`).
  - `regraded`, in a regraded record only: the record it came from (name, sha256, format, start, versions) and any
    of its cases no longer defined.
- **One line per run** of a case: `messages`, the conversation exactly as sent (the system message by its key in
  `prompt.system_messages`, the request, each reply, and the refusal sent before a correction), and `attempts`, each
  with the full reply text, the answer parsed from it, usage, time and the full grading: the view kepler's state
  gave, the problems, each check by name, the unrequested changes and the refusal class.
- **Last line, `summary`**: the scores per help variant and the finishing time.

Records from before format 2 (up to 2026-12-07T15) are kept as they were, in `artifacts/configbench/` too: their first
line names versions and settings but not the cases, prompts or datasets.

## Reports

```bash
python3 src/configbench_report.py artifacts/configbench/<run>.jsonl.gz [...]   # scores, then runs per case
python3 src/configbench_report.py --by dataset artifacts/configbench/<run>.jsonl.gz   # or --by tag
python3 src/configbench_report.py --compare artifacts/configbench/<a>.jsonl.gz artifacts/configbench/<b>.jsonl.gz
```

Reports read records or snapshots and never call a model. Scores show valid@1 and valid@2, intent, correct (of valid
configs), pass with its 95% interval, pass^k (every repeat of a case passes), the share of configs with a material
unrequested change, refusals as justified/unexplained/incorrect, and cost; a measure a run's grading did not take is a
dash. `--compare` lists the inputs, versions and settings that
differ, scores both runs on the cases whose definition (request, dataset and its content, expected answer,
assertions) is the same in both, and names the cases whose definition changed or that only one run has. A format 1
record carries no definitions, so a comparison with it matches cases by id and says so.

## Files

```
src/configbench.py                   runner: prompt, model calls, grading, summary, snapshot
src/configbench_report.py            reports and comparisons from records or snapshots
src/lib/config_grading.py            checks, guards and refusals, for any plugin
src/lib/configbench/oracle.mjs       deterministic side in Node: schema, validation, options
src/lib/configbench/plugins/kepler.mjs  kepler: dataset loading, profile, mapper, kepler state, problems
evals/configbench/kepler/cases.json  requests, intent checks and refusal reasons (version 2)
evals/configbench/kepler/cases.v1.json  the version 1 assertions, kept for earlier records
evals/configbench/kepler/guards.json changes a request did not ask for
evals/configbench/kepler/datasets/   test datasets and their Galaxy metadata
artifacts/configbench/               committed snapshots, one per run
```

Another plugin gets its own folder next to `kepler/`, with its cases and guards, and its own
`src/lib/configbench/plugins/<plugin>.mjs` that loads a dataset, profiles it, and renders a config to a view of what
the visualization opens with, with its problems.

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
