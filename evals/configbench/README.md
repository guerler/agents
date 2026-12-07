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
  - `grading`, **what only the grader reads**: each dataset's Galaxy metadata, and the options the runtime resolves
    from it for every field input, by path (a conditional's case in brackets, such as
    `tracks.position[columns].layer[point].lat`).
- **One line per run** of a case: `messages`, the conversation exactly as sent (the system message by its key in
  `prompt.system_messages`, the request, each reply, and the refusal sent before a correction), and `attempts`, each
  with the full reply text, the answer parsed from it, usage, time and the full grading.
- **Last line, `summary`**: the scores per help variant and the finishing time.

Records from before format 2 (up to 2026-12-07T15) are kept as they were, in `artifacts/configbench/` too: their first
line names versions and settings but not the cases, prompts or datasets.

## Reports

```bash
python3 src/configbench_report.py artifacts/configbench/<run>.jsonl.gz [...]   # scores, then runs per case
python3 src/configbench_report.py --by dataset artifacts/configbench/<run>.jsonl.gz   # or --by tag
python3 src/configbench_report.py --compare artifacts/configbench/<a>.jsonl.gz artifacts/configbench/<b>.jsonl.gz
```

Reports read records or snapshots and never call a model. `--compare` lists the inputs, versions and settings that
differ, scores both runs on the cases whose definition (request, dataset and its content, expected answer,
assertions) is the same in both, and names the cases whose definition changed or that only one run has. A format 1
record carries no definitions, so a comparison with it matches cases by id and says so.

## Files

```
src/configbench.py                   runner: prompt, model calls, grading, summary, snapshot
src/configbench_report.py            reports and comparisons from records or snapshots
src/lib/configbench/oracle.mjs       deterministic side in Node: schema, validation, profile, render
evals/configbench/kepler/cases.json  requests and assertions
evals/configbench/kepler/datasets/   test datasets and their Galaxy metadata
artifacts/configbench/               committed snapshots, one per run
```

Another plugin gets its own folder next to `kepler/`. The kepler-specific steps (loading a dataset, profiling it,
rendering through the plugin's mapper) sit in `oracle.mjs` and would move to a per-plugin module then.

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
