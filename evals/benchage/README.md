# BenchAge

Does another agent do better than Olit's on the same tasks? BenchAge runs Olit and agents from
[`variants/agents/`](../../variants/agents/README.md) on the same scenarios, models and checkout, and compares them
in a report.

Each scenario is a Scenario Evals scenario, run and graded by `src/scenarios/run.py` as it is. BenchAge decides the
order: per model and scenario, Olit and each agent take a turn, and the order rotates from one scenario to the next,
so provider load, quota and drift fall on each alike. Runs the provider or Galaxy stopped run again
(`--reruns`, one round by default). The results become one scenario snapshot per agent and model in
`artifacts/scenarios/snapshots/`, and the report definition in `evals/reports/` that the set names is updated to list
them, with each model's Olit snapshot as the baseline.

```bash
python3 src/benchage/run.py visualizations-10 --plan              # the calls in order, nothing run
OLIT_ROOT=~/orbit/browser python3 src/benchage/run.py visualizations-10
OLIT_ROOT=~/orbit/browser python3 src/benchage/run.py visualizations-10 --model js2-gpt-oss-120b
python3 src/report/build.py evals/reports/agent-variants.json
```

Live runs need `GALAXY_URL` and `GALAXY_API_KEY`, as Scenario Evals do. Raw output goes to `records/benchage/`.

## Sets

`sets.json` names each comparison: `scenarios` (exact scenario names), `models`, `repeat`, `agents` (names in
`variants/agents/agents.json`, compared with Olit) and `report` (the definition it writes to). A set is refused when
it names a scenario, model or agent this repository lacks.
