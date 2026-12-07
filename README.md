# agents

Evaluation and demonstration for Galaxy agents: what an agent actually accomplishes in a real
Galaxy, measured from outside it. Two outputs share one scenario corpus: baselines, and
recorded videos of watched runs. The agent under test lives in its own repository, named by
`OLIT_ROOT` and pinned to a commit when results are produced.

![Passing scenarios per baseline](artifacts/charts/evals.svg)

Each point is a baseline run of the full suite, labelled by date, with passing scenarios out of
the total beside it. A scenario passes when every run of it passes.

![Passing scenarios per baseline up to 2026-10-16](artifacts/charts/evals.last.svg)

The baselines from 2026-09-18 to 2026-10-16, scored in separate tiers before the cleanup, are
kept as they were charted. Their snapshots are in [artifacts/snapshots/archive](artifacts/snapshots/archive).

```bash
export OLIT_ROOT=~/orbit/browser
export GALAXY_URL=... GALAXY_API_KEY=...

python3 src/run.py                   # behavioural scenarios against a real model and Galaxy
python3 src/falsify.py               # break the agent on purpose; an eval that still passes is not measuring
python3 src/configbench.py           # offline: can a model fill a plugin's inputs from its declaration (evals/configbench)
```

## The boundary

The agent's own repository owns its implementation and the tests of it, including consistency
between the agents built on loom. This repo owns what judges an agent from outside: scenarios,
the harness, grading, baselines, falsification and watched runs. Scenarios come from here and
from loom's `evals/scenarios`, read as loom writes them (see [evals/README.md](evals/README.md)).

The harness reads an agent through what it publishes about itself, not its source:

```bash
cd $OLIT_ROOT && npm run build:session && node dist/session.mjs --describe --root .
```

`src/lib/description.py` loads that description, and `src/lib/subject.py` names the checkout and the session
the harness drives. Falsification is the exception: it edits the agent's source on purpose.

## Layout

```
src/             all code; the command-line entry points sit at its top level
  run.py           the scenario suite against a real model and Galaxy
  falsify.py       break the agent on purpose
  report.py        an HTML report of a suite run
  ingest_run.py    a suite run into a committed snapshot
  chart.py         the baseline charts
  configbench.py   the offline config benchmark, and configbench_report.py its tables
  lib/             the harness: sessions, staging, grading, recording; description.py (an agent's
                   published surface), subject.py (which checkout is under test), settings.py (run
                   budgets, Galaxy waits, watched runs); configbench/oracle.mjs
  claims/, floors/ standalone probes run by hand against a live Galaxy
evals/           what is evaluated: scenarios, fixtures, models.json, configbench cases and datasets
artifacts/       what the scripts produce
  snapshots/       committed baseline snapshots of the scenario suite
  charts/          committed charts of those baselines
  configbench/     committed config benchmark snapshots, one per run
  records/         local only, never committed: raw suite output, model traffic, videos,
                   configbench runs
tests/           the harness's own tests
archives/        local only, never committed: outdated runs and cases kept for lookup
```
