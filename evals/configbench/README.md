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

A run passes when it is valid, meets the intent and, for a config, is correct.

## Running

```bash
export OLIT_ROOT=~/orbit/browser JETSTREAM2_KEY=...
PLUGIN_ROOT=~/galaxy-visualizations/packages/kepler python3 src/configbench.py --model js2-gpt-oss-120b --repeat 3
python3 src/configbench_report.py artifacts/configbench/<run>.jsonl.gz
python3 src/configbench_report.py --compare artifacts/configbench/<a>.jsonl.gz artifacts/configbench/<b>.jsonl.gz
```

`--variants` ablates help texts (`full`, `first`, `none`, `shuffled`), `--only` filters cases by id.

Each run writes a gzipped snapshot to `artifacts/configbench/`: the inputs (plugin XML, prompts and exact system
messages, cases, dataset hashes, model settings, versions, grader-only metadata and options), one line per run with
the conversation and grading, and a summary.

## Files

```
src/configbench.py                      runner and grading
src/configbench_report.py               reports from snapshots
src/lib/config_grading.py               check language, guards, refusals
src/lib/configbench/oracle.mjs          schema, validation, options
src/lib/configbench/plugins/kepler.mjs  dataset loading, profile, mapper, kepler state
evals/configbench/kepler/               cases.json, guards.json, datasets/
```
