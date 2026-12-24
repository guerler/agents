#!/usr/bin/env python3
"""BenchAge: Olit and agents from variants/agents/ on the same scenarios, models and checkout, run in turn so that
provider load, quota and drift fall on each alike.

    OLIT_ROOT=~/orbit/browser python3 src/benchage/run.py visualizations-10
    OLIT_ROOT=~/orbit/browser python3 src/benchage/run.py visualizations-10 --model js2-gpt-oss-120b --reruns 2
    python3 src/benchage/run.py visualizations-10 --plan

A set in evals/benchage/sets.json names the scenarios, models, repeats and agents. Each scenario runs as one call of
src/scenarios/run.py per model and agent, the agents taking turns in an order that rotates from one scenario to the
next. Earlier BenchAge runs under the same configuration count towards the repeats, and only the runs still missing
run. Runs the provider or Galaxy stopped run again, up to `--reruns` rounds. The results become one scenario snapshot
per agent and model, and the report definition the set names lists them. See evals/benchage/README.md.
"""

import argparse
import collections
import json
import os
import pathlib
import subprocess
import sys
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from scenarios.ingest_run import run_state
from scenarios.lib.harness import load_scenarios
from scenarios.lib.manifest import configuration, manifest_path
from shared import subject

REPO = pathlib.Path(__file__).resolve().parents[2]
SETS = REPO / "evals" / "benchage" / "sets.json"
SCENARIOS = REPO / "evals" / "scenarios"
MODELS = REPO / "models.json"
REPORTS = REPO / "evals" / "reports"
RECORDS = REPO / "records" / "benchage"
RUNNER = REPO / "src" / "scenarios" / "run.py"
INGEST = REPO / "src" / "scenarios" / "ingest_run.py"
BASELINE = "olit"


def load(name, sets=SETS, scenarios=SCENARIOS, models=MODELS, agents=subject.AGENTS / "agents.json"):
    """The set `name`, refused when it names a scenario, model or agent this repository lacks."""
    table = json.loads(pathlib.Path(sets).read_text())
    if name not in table:
        raise SystemExit(f"{name} is not a set in {sets}; there are {', '.join(sorted(table))}")
    entry = table[name]
    known = {model["id"] for model in json.loads(pathlib.Path(models).read_text())["models"]}
    problems = [
        f"{scenario} does not name exactly one scenario in {scenarios}"
        for scenario in entry["scenarios"]
        if [found["id"] for found in load_scenarios(str(scenarios), [scenario])] != [scenario]
    ]
    problems += [f"no model {model} in {models}" for model in entry["models"] if model not in known]
    named = json.loads(pathlib.Path(agents).read_text())
    problems += [f"no agent {agent} in {agents}" for agent in entry["agents"] if agent not in named]
    if problems:
        raise SystemExit("\n".join(problems))
    return entry


def order(entry):
    """Every (model, scenario, agent) call, Olit and the set's agents in turn, their order rotating per scenario."""
    agents = [BASELINE, *entry["agents"]]
    return [
        (model, scenario, agents[(index + shift) % len(agents)])
        for model in entry["models"]
        for index, scenario in enumerate(entry["scenarios"])
        for shift in range(len(agents))
    ]


def stopped(result):
    """How many runs of a result the provider or Galaxy stopped."""
    return sum(run_state(row) == "environment" for row in json.loads(pathlib.Path(result).read_text()))


def environment(agent):
    """The environment a call of the scenario runner for `agent` runs in."""
    env = {key: value for key, value in os.environ.items() if key != subject.AGENT_ENV}
    if agent != BASELINE:
        env[subject.AGENT_ENV] = agent
    return env


def planned(agent, model, scenarios):
    """The configuration each scenario would run under now with `agent` and `model`, None where it cannot be told."""
    command = [sys.executable, str(RUNNER), *scenarios, "--only-local", "--model", model, "--configuration"]
    done = subprocess.run(command, env=environment(agent), capture_output=True, text=True)
    if done.returncode:
        raise SystemExit(f"the scenario runner could not say what {agent} would run under:\n{done.stdout}{done.stderr}")
    manifest = json.loads(done.stdout.splitlines()[-1])
    return {scenario: configuration(manifest, scenario, model) for scenario in scenarios}


def evidence(records=RECORDS):
    """Earlier BenchAge results by configuration, oldest first: each result whose runs all share one."""
    found = collections.defaultdict(list)
    for path in records.glob("*/*/*/*/*/results.json"):
        described = pathlib.Path(manifest_path(str(path)))
        if described.exists():
            manifest = json.loads(described.read_text())
            keys = {configuration(manifest, row["scenario"], row["model"]) for row in json.loads(path.read_text())}
            if len(keys) == 1 and None not in keys:
                found[keys.pop()].append((manifest["started"], path))
    return {key: [path for _, path in sorted(paths)] for key, paths in found.items()}


def counted(results):
    """How many runs of these results the environment did not stop."""
    return sum(len(json.loads(pathlib.Path(result).read_text())) - stopped(result) for result in results)


def call(out, model, scenario, agent, repeat, round_):
    """One call of the scenario runner, in a folder of its own; returns its results, beside the model traffic."""
    folder = out / agent / model / f"{scenario}--{round_}"
    folder.mkdir(parents=True, exist_ok=True)
    env = environment(agent)
    command = [sys.executable, str(RUNNER), scenario, "--only-local", "--model", model, "--repeat", str(repeat)]
    command += ["--records", str(folder), "--no-pages", "--no-sessions"]
    print(f"=== {agent} {model} {scenario} x{repeat} {time.strftime('%H:%M')}", flush=True)
    done = subprocess.run(command, env=env, capture_output=True, text=True)
    (folder / "run.log").write_text(done.stdout + done.stderr)
    found = sorted(folder.glob("*/results.json"))
    if done.returncode not in (0, 1) or len(found) != 1:
        raise SystemExit(f"the scenario runner stopped with {done.returncode}; see {folder / 'run.log'}")
    return found[0]


def snapshot(results, name, started):
    """The scenario snapshot of one agent's and model's results, oldest first, named by when this run started."""
    done = subprocess.run(
        [sys.executable, str(INGEST), *map(str, results), "--note", f"benchage {name}", "--started", started],
        capture_output=True,
        text=True,
    )
    if done.returncode:
        raise SystemExit(done.stdout + done.stderr)
    print(done.stdout.strip())
    return pathlib.Path(done.stdout.split()[0]).stem


def define(path, entry, snapshots):
    """The report definition at `path` with the set's snapshots: each model's Olit snapshot as the baseline of its
    agents' and as its scenario results. A model this run left out keeps what the definition listed for it, and
    everything else a definition says is kept."""
    path = pathlib.Path(path)
    definition = json.loads(path.read_text()) if path.exists() else {"title": path.stem, "names": {BASELINE: "Olit"}}
    listed = {item["baseline"]: item for item in (definition.get("agents") or {}).get("sets", [])}
    compared = {
        model: listed.get(names[0], {"baseline": names[0], "runs": []})
        for model, names in ((definition.get("scenarios") or {}).get("models") or {}).items()
    }
    for model in entry["models"]:
        if (BASELINE, model) in snapshots:
            compared[model] = {
                "baseline": snapshots[BASELINE, model],
                "runs": [snapshots[agent, model] for agent in entry["agents"] if (agent, model) in snapshots],
            }
    before = [model for model in definition.get("models", []) if model in compared]
    definition["models"] = before + [model for model in compared if model not in before]
    definition.setdefault("agents", {})["sets"] = [compared[model] for model in definition["models"]]
    definition.setdefault("scenarios", {"aggregate": "best-of"})["models"] = {
        model: [compared[model]["baseline"]] for model in definition["models"]
    }
    path.write_text(json.dumps(definition, indent=2) + "\n")
    return path


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("set", help="a set in evals/benchage/sets.json")
    parser.add_argument("--model", action="append", default=[], help="run only these of the set's models")
    parser.add_argument("--reruns", type=int, default=1, help="rounds of rerunning the runs the environment stopped")
    parser.add_argument("--plan", action="store_true", help="print the calls in order and run nothing")
    args = parser.parse_args()
    entry = load(args.set)
    if args.model:
        unknown = sorted(set(args.model) - set(entry["models"]))
        if unknown:
            parser.error(f"{', '.join(unknown)} not in the set's models")
        entry = {**entry, "models": [model for model in entry["models"] if model in args.model]}
    calls = order(entry)
    if args.plan:
        for model, scenario, agent in calls:
            print(f"{agent:24s} {model:24s} {scenario} x{entry['repeat']}")
    else:
        now = time.time()
        started = time.strftime("%Y-%m-%dT%H%M%S", time.localtime(now)) + f"{int(now * 1000) % 1000:03d}"
        out = RECORDS / started
        earlier = evidence()
        keys = {
            (agent, model): planned(agent, model, entry["scenarios"])
            for model in entry["models"]
            for agent in [BASELINE, *entry["agents"]]
        }
        results, pending = {}, {}
        for model, scenario, agent in calls:
            key = keys[agent, model][scenario]
            reused = earlier.get(key, []) if key else []
            results.setdefault((agent, model), []).extend(reused)
            missing = entry["repeat"] - counted(reused)
            if key is None:
                print(f"=== {agent} {model} {scenario}: a checkout has changes, so nothing earlier is reused")
            elif reused:
                print(f"=== {agent} {model} {scenario}: reuses {counted(reused)} run(s) of {len(reused)} result(s)")
            if missing > 0:
                result = call(out, model, scenario, agent, missing, 0)
                results[agent, model].append(result)
                pending[model, scenario, agent] = stopped(result)
        for round_ in range(1, args.reruns + 1):
            for (model, scenario, agent), count in list(pending.items()):
                if count:
                    result = call(out, model, scenario, agent, count, round_)
                    results[agent, model].append(result)
                    pending[model, scenario, agent] = stopped(result)
        snapshots = {key: snapshot(paths, args.set, started) for key, paths in results.items()}
        print(f"wrote {define(REPORTS / (entry['report'] + '.json'), entry, snapshots)}")


if __name__ == "__main__":
    main()
