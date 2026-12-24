# agents

Evaluation and demonstration for Galaxy agents: what an agent actually accomplishes in a real
Galaxy, measured from outside it. Two outputs share one scenario corpus: baselines, and
recorded videos of watched runs. The agent under test lives in its own repository, named by
`OLIT_ROOT` and pinned to a commit when results are produced.

![Passing scenarios per baseline](artifacts/scenarios/charts/evals.svg)

Each point is a baseline run of the full suite, labelled by date, with passing scenarios out of
the total beside it. A scenario passes when every run of it passes.

The baselines from 2026-09-18 to 2026-10-16, scored in separate tiers before the cleanup, are in
the local `archives/` with their chart.

```bash
export OLIT_ROOT=~/orbit/browser
export GALAXY_URL=... GALAXY_API_KEY=...

python3 src/scenarios/run.py         # behavioural scenarios against a real model and Galaxy
python3 src/scenarios/falsify.py     # break the agent on purpose; an eval that still passes is not measuring
python3 src/benchops/run.py             # offline: can a model fill a plugin's inputs from its declaration (evals/benchops)
python3 src/benchage/run.py <set>    # Olit and agents from variants/agents/ in turn on the same scenarios (evals/benchage)
```

## The boundary

The agent's own repository owns its implementation and the tests of it, including consistency
between the agents built on loom. This repo owns what judges an agent from outside: scenarios,
the harness, grading, baselines, falsification and watched runs. Scenarios come from here and
from loom's `evals/scenarios`, read as loom writes them (see [evals/scenarios/README.md](evals/scenarios/README.md)).

The harness reads an agent through what it publishes about itself, not its source:

```bash
cd $OLIT_ROOT && npm run build:session && node dist/session.mjs --describe --root .
```

`src/shared/description.py` loads that description, and `src/shared/subject.py` names the checkout and the session
the harness drives. Falsification is the exception: it edits the agent's source on purpose.

## Layout

Two independent evaluations share the model registry and the description of the agent under test. BenchAge
compares agents on the first: it runs Scenario Evals with each agent in turn.

`src` is the one import root: code imports `shared`, `scenarios`, `benchops` and `benchage` as packages. Each
command-line script puts `src` on the path in its first lines; pytest does the same through `pyproject.toml`.

```
src/
  scenarios/       the scenario evaluation
    run.py           the scenario suite against a real model and Galaxy
    falsify.py       break the agent on purpose
    report.py        an HTML report of a suite run
    ingest_run.py    a suite run and its reruns into a committed snapshot
    chart.py         the baseline charts
    lib/             the harness: staging, grading, recording; settings.py (run budgets,
                     Galaxy waits, watched runs)
    claims/          scripts that check a grading assertion detects its condition, by hand on a live Galaxy
    floors/          a scenario's known-good route with a scripted model, by hand on a live Galaxy
  benchops/        the offline BenchOps: the engine (run.py, report.py, grading.py), the bench's Galaxy
                   (galaxy_api.mjs, galaxy.py) and the agent adapter (olit/)
  benchage/        run.py: BenchAge, Olit and agents from variants/agents/ in turn on the scenarios of a set
  report/          build.py: a report page from a definition in evals/reports/, the bench and scenario snapshots it names;
                   figures.py: one SVG per chart of that page
  templates/       the HTML pages the scripts fill in: report.html for src/report/, bench.html for
                   src/benchops/report.py --chart
  shared/          used by both: config.py (models and providers), description.py (an agent's published
                   surface), subject.py (which checkout is under test), session.py, scripted.py and entries.py
                   (driving an agent session, a scripted model, reading its entries), bundle.mjs (code built
                   against the checkout)
models.json        the models both evaluations run
variants/          what an evaluation runs in place of a part of Olit
  agents/          agents the scenarios run in place of Olit's session, one folder each
  operations/      operation sets BenchOps runs in place of Olit's operations
evals/
  scenarios/       the scenario corpus and its README
  fixtures/        datasets, workflows and tool tests the scenarios stage
  benchops/        the BenchOps cases, guards, pinned XMLs and datasets; vega/ for Vega-Lite charts
  benchage/        sets.json, the BenchAge comparisons: scenarios, models, repeats, agents and report
  reports/         report definitions: the snapshots, comparisons and scenarios each report shows
artifacts/         what the scripts produce, committed
  scenarios/       snapshots/ and charts/ of the scenario suite
  benchops/        snapshots/, BenchOps snapshots, one per run, and charts/
  reports/         the pages, tables and figures src/report/ writes
tests/             scenarios/, benchops/, benchage/, report/ and shared/, mirroring src/
records/           local only, never committed: scenarios/ (raw suite output, model traffic, videos), benchops/ and
                   benchage/
archives/          local only, never committed: outdated runs and cases kept for lookup
```
