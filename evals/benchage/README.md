# BenchAge

What does each part of an agent contribute? BenchAge runs Olit and agents from
[`variants/agents/`](../../variants/agents/README.md) on the same scenarios, models and checkout, and compares them
in a report. Olit as it ships is the reference every set compares with, and `minimal` is the reference loop. A
variant changes one part and keeps the rest: its context (prompt and the hints added to results), its operations,
its orchestration (the loop and what guards, recovers or follows up), or its runtime.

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

## Reuse

Runs accumulate. Before a set runs, BenchAge asks the scenario runner what each call would run under
(`run.py --configuration`) and counts the earlier runs in `records/benchage/` with the same configuration towards the
set's repeats. Only the missing runs run. A snapshot lists every run it pools, each with the result it came from and
when that started. Runs pool when they agree on the agent's name, commit and description (prompt and tools), its
environment, the model, Galaxy's address and version, the arms, the scenario as declared, and this repository's
runner, grading, session, agents, operations, models and fixtures as committed. A run from a checkout with changes
pools with nothing.

## Sets

`sets.json` names each comparison: `scenarios` (exact scenario names), `models`, `repeat`, `agents` (names in
`variants/agents/agents.json`, compared with Olit) and `report` (the definition it writes to). A set is refused when
it names a scenario, model or agent this repository lacks.

## Kinds of set

- Targeted: a handful of scenarios chosen from traces where the part under test acts, one model, a few repeats.
  Answers one question in minutes.
- Exploratory: a broader set, one repeat, to see where differences appear at all. Its findings are preliminary.
- Confirmation: more repeats or more models, for a finding a smaller set already showed.

Capability sets ask for a task to be done (`visualizations-10`, `broad-8`). Mechanics sets need scenarios built to
trigger the mechanism they test, such as recovering from a failed upload or resuming a closed session, and compare
only agents that have it.

Each run records its model requests, tool calls, tokens and active seconds, and a run that reaches its step or time
budget counts as a budget failure apart from wrong answers.
