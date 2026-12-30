#!/usr/bin/env python3
"""A report page from a definition in evals/reports/: BenchOps snapshots, the comparisons between them, and scenario
results, each named explicitly, so the page shows exactly what its definition lists.

    python3 src/report/build.py evals/reports/<name>.json

Writes artifacts/reports/<name>.html and, beside it in artifacts/reports/<name>/, bench.csv, variants.csv,
failures.csv, agents.csv and scenarios.csv. `variants` compares configurations of one bench, such as operation sets,
each with a baseline. `agents` compares the scenario runs of agents run in place of Olit's session with Olit's. Bench
scores are the grades the snapshots recorded; nothing is graded again. A scenario counts only the runs
graded by its newest definition in the snapshots, and says when that differs from the scenario as it is now.
"""

import argparse
import csv
import fnmatch
import json
import os
import pathlib
import statistics
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from benchops import api
from scenarios.lib import harness
from scenarios.lib.manifest import _declared, _digest

ROOT = pathlib.Path(__file__).resolve().parents[2]
SCENARIO_SNAPSHOTS = ROOT / "artifacts" / "scenarios" / "snapshots"
SCENARIOS = ROOT / "evals" / "scenarios"
OUT = ROOT / "artifacts" / "reports"
TEMPLATE = pathlib.Path(__file__).resolve().parents[1] / "templates" / "report.html"
AGGREGATES = ("best-of", "all")


def bench_snapshots():
    """Where BenchOps keeps its recorded runs, from BENCHOPS_ROOT: a checkout of galaxy-benchops, the bench's own
    repository. Only a report that names bench snapshots asks for it."""
    named = os.environ.get("BENCHOPS_ROOT")
    if not named:
        raise SystemExit("this report names bench snapshots: set BENCHOPS_ROOT to a galaxy-benchops checkout")
    path = pathlib.Path(named).expanduser().resolve() / "artifacts" / "snapshots"
    if not path.is_dir():
        raise SystemExit(f"no bench snapshots in {path}")
    return path


def snapshot(name):
    """A bench snapshot by its name, with or without its suffix."""
    path = bench_snapshots() / (name if name.endswith(".jsonl.gz") else f"{name}.jsonl.gz")
    if not path.exists():
        raise SystemExit(f"no bench snapshot {path.name} in {path.parent}")
    return api.Run(path)


def merged(names):
    """One run from a snapshot and the snapshots that reran some of its cases, oldest first: a later snapshot's
    records replace those of every case it ran, as do its cases' definitions."""
    names = [names] if isinstance(names, str) else names
    runs = [snapshot(name) for name in names]
    run = runs[0]
    for later in runs[1:]:
        if (later.model, later.meta["run"]["plugin"]) != (run.model, run.meta["run"]["plugin"]):
            raise SystemExit(f"{later.name} reruns another bench or model than {run.name}")
        rerun = {record["case"] for record in later.records + later.environment + later.errors}
        for kind in ("records", "environment", "errors"):
            setattr(run, kind, [r for r in getattr(run, kind) if r["case"] not in rerun] + getattr(later, kind))
        defined = {case["id"]: case for case in later.meta["cases"]}
        run.meta["cases"] = [defined.get(case["id"], case) for case in run.meta["cases"]]
    return run, runs


def provenance(run, label):
    versions = run.meta["versions"]
    return {
        "snapshot": run.name,
        "bench": run.meta["run"]["plugin"],
        "label": label,
        "operation": api.configuration(run),
        "model": run.model,
        "date": run.name[:10],
        "repeat": run.repeat,
        "agent": (versions.get("agent") or {}).get("commit"),
        "harness": (versions.get("bench") or {}).get("commit"),
    }


def solved(run, label, variant="full"):
    """How many of a run's cases at least one run passed, under one help variant, as scenarios count best-of; None for
    a run without that variant."""
    cases = {}
    for record in run.records:
        if record["variant"] == variant:
            cases[record["case"]] = cases.get(record["case"], False) or record["attempts"][-1]["passed"]
    found = None
    if cases:
        found = {
            "bench": run.meta["run"]["plugin"],
            "label": label,
            "model": run.model,
            "passed": sum(cases.values()),
            "cases": len(cases),
        }
    return found


def gained(run, variant):
    """The correction's gain, final minus first answer per run, over the runs the bench scores (its Galaxy served them
    and the provider answered), with its 95% interval over underlying cases."""
    differences = [
        (record["case"], int(record["attempts"][-1]["passed"]) - int(record["attempts"][0]["passed"]))
        for record in run.records
        if record["variant"] == variant and not record["environment"] and not record.get("error")
    ]
    low, high = api.cluster_interval(api.clustered(differences))
    return [sum(value for _, value in differences) / len(differences), low, high]


def bench_rows(run, label):
    """A run's scores per help variant, as its snapshot recorded them: the first answers' pass, the pass after the
    correction and its interval, and the correction's gain."""
    return [
        {
            "bench": run.meta["run"]["plugin"],
            "label": label,
            "model": run.model,
            "variant": row["variant"],
            "runs": row["runs"],
            "cases": row["cases"],
            "valid1": row["valid@1"],
            "pass": row["pass"],
            "lo": row["pass_95ci"][0],
            "hi": row["pass_95ci"][1],
            "first": row["pass@1"],
            "d": gained(run, row["variant"]),
        }
        for row in api.summarize(run.records, api.VARIANTS)
        if row["runs"]
    ]


def overall(scored, variant="full"):
    """Each model's scores over every bench together under one help variant, its cases kept apart per bench: a bench
    row and a solved row named "all"."""
    rows, cases = [], []
    for model, records in scored.items():
        mine = [
            (bench_name, record)
            for bench_name, record in records
            if record["variant"] == variant and not record["environment"] and not record.get("error")
        ]
        if mine:
            final = [(f"{name}/{record['case']}", record["attempts"][-1]["passed"]) for name, record in mine]
            first = [record["attempts"][0] for _, record in mine]
            differences = [
                (
                    f"{name}/{record['case']}",
                    int(record["attempts"][-1]["passed"]) - int(record["attempts"][0]["passed"]),
                )
                for name, record in mine
            ]
            low, high = api.cluster_interval(api.clustered(final))
            gain_low, gain_high = api.cluster_interval(api.clustered(differences))
            solved_cases = {}
            for case, passed in final:
                solved_cases[case] = solved_cases.get(case, False) or passed
            rows.append(
                {
                    "bench": "all",
                    "label": "production",
                    "model": model,
                    "variant": variant,
                    "runs": len(mine),
                    "cases": len({case for case, _ in final}),
                    "valid1": sum(attempt["valid"] for attempt in first) / len(first),
                    "pass": sum(passed for _, passed in final) / len(final),
                    "lo": low,
                    "hi": high,
                    "first": sum(attempt["passed"] for attempt in first) / len(first),
                    "d": [sum(value for _, value in differences) / len(differences), gain_low, gain_high],
                }
            )
            cases.append(
                {
                    "bench": "all",
                    "label": "production",
                    "model": model,
                    "passed": sum(solved_cases.values()),
                    "cases": len(solved_cases),
                }
            )
    return rows, cases


def help_effect(run, label):
    """Full help minus no help on the cases both variants ran, or None for a run without both."""
    rates = api.pass_rates(run)
    cases = sorted({case for case, _ in rates if (case, "full") in rates and (case, "none") in rates})
    effect = None
    if cases:
        effect = {
            "label": run.meta["run"]["plugin"] + ("" if label == "production" else f" · {label}"),
            "model": run.model,
            "cases": len(cases),
            "d": api.paired(
                [(case, api.ratio(rates[case, "full"]) - api.ratio(rates[case, "none"])) for case in cases]
            ),
        }
    return effect


def comparison(entry):
    """After minus before per help variant for a pair of snapshots a definition names."""
    return compared(snapshot(entry["before"]), snapshot(entry["after"]), entry.get("title", ""))


def compared(before, after, title="", outside=()):
    """After minus before per help variant, over the cases both ran with the same definition, leaving out the
    underlying cases in `outside`."""
    defined_before, defined_after = before.definitions(), after.definitions()
    shared = {r["case"] for r in before.records} & {r["case"] for r in after.records}
    shared = {case for case in shared if api.underlying(case) not in outside}
    same = sorted(case for case in shared if defined_before[case] == defined_after.get(case))
    rates_before, rates_after = api.pass_rates(before), api.pass_rates(after)
    variants = []
    for variant in api.VARIANTS:
        cases = [case for case in same if (case, variant) in rates_before and (case, variant) in rates_after]
        if cases:
            differences = [
                (case, api.ratio(rates_after[case, variant]) - api.ratio(rates_before[case, variant])) for case in cases
            ]
            kept = set(cases)
            counts = [
                sum(r["attempts"][-1]["passed"] for r in run.records if r["variant"] == variant and r["case"] in kept)
                for run in (before, after)
            ]
            variants.append(
                {
                    "variant": variant,
                    "cases": len(cases),
                    "d": api.paired(differences),
                    "before": counts[0],
                    "after": counts[1],
                    "runs": sum(r["variant"] == variant and r["case"] in kept for r in after.records),
                }
            )
    return {
        "title": title,
        "before": before.name,
        "after": after.name,
        "model": after.model,
        "changed": len(shared) - len(same),
        "variants": variants,
    }


FAILURES = ("empty", "other data", "rejected", "declined", "other")


def failure(attempt):
    """What went wrong in a failed final answer: a chart with no data or an error, other data than asked, a config the
    tool rejected, a wrong decline, or anything else such as missed checks."""
    plotted = attempt.get("plotted") or {}
    if attempt["answer_kind"] == "unable":
        kind = "declined"
    elif attempt["answer_kind"] == "invalid_json" or not attempt["valid"]:
        kind = "rejected"
    elif plotted and plotted.get("reference") is None:
        kind = "empty" if plotted.get("error") or not plotted.get("items") else "other data"
    else:
        kind = "other"
    return kind


def scored(run, outside=()):
    """A run's records the bench scores, leaving out the underlying cases in `outside`."""
    return [
        record for record in run.records if not record["environment"] and api.underlying(record["case"]) not in outside
    ]


def failures(run, outside=()):
    """How many final answers of a run passed, and how many failed by each kind."""
    counts = dict.fromkeys(("passed", *FAILURES), 0)
    for record in scored(run, outside):
        last = record["attempts"][-1]
        counts["passed" if last["passed"] else failure(last)] += 1
    return counts


def data_blocks(value):
    """The data blocks in a Vega-Lite spec, its views and layers included, that load a URL."""
    found = []
    if isinstance(value, dict):
        data = value.get("data")
        if isinstance(data, dict) and "url" in data:
            found.append(data)
        for key, item in value.items():
            if key != "data":
                found += data_blocks(item)
    elif isinstance(value, list):
        for item in value:
            found += data_blocks(item)
    return found


def assisted(run):
    """Whether a run's operation set fills in the data format the model left out."""
    operation = api.setup(run.meta["run"])[1] or {}
    return (operation.get("design") or {}).get("loading") == "assisted"


def unformatted(run, outside=()):
    """The share of final answers loading the dataset that leave a data format out, where assisted loading fills it
    in, or None when no answer loads it."""
    counted = []
    for record in scored(run, outside):
        answer = record["attempts"][-1].get("answer")
        spec = answer.get("spec") if isinstance(answer, dict) else None
        loaded = data_blocks(spec)
        if loaded:
            counted.append(any(not isinstance(data.get("format"), dict) for data in loaded))
    return sum(counted) / len(counted) if counted else None


def configurations(section):
    """Each configuration of a bench, such as an operation set in place of production, with its pass rate and, for
    all but a set's baseline, the paired difference from that baseline; and the runs shown."""
    rows, sources = [], []
    supported = section.get("scope") == "supported"
    for group in section.get("sets", []):
        baseline = snapshot(group["baseline"])
        runs = [baseline, *(snapshot(name) for name in group["runs"])]
        outside = set()
        if supported:
            for run in runs:
                outside |= api.unsupported(run.meta["cases"])
        for run in runs:
            label = api.configuration(run)
            sources.append(provenance(run, label))
            first = next(row for row in api.summarize(run.records, api.VARIANTS, outside) if row["runs"])
            scoped = first["scopes"]["supported" if supported else "all"]
            paired = None if run is baseline else compared(baseline, run, label, outside)
            shared = None
            if paired:
                shared = next((item for item in paired["variants"] if item["variant"] == first["variant"]), None)
            rows.append(
                {
                    "configuration": label,
                    "model": run.model,
                    "variant": first["variant"],
                    "runs": scoped["runs"],
                    "cases": scoped["cases"],
                    "pass": scoped["pass"],
                    "lo": scoped["pass_95ci"][0],
                    "hi": scoped["pass_95ci"][1],
                    "d": shared["d"] if shared else None,
                    "paired": shared["cases"] if shared else 0,
                    "changed": paired["changed"] if paired else 0,
                    "failures": failures(run, outside),
                    "unformatted": unformatted(run, outside) if assisted(run) else None,
                }
            )
    return {"title": section.get("title", ""), "note": section.get("note", ""), "rows": rows}, sources


def selected(name, include, exclude):
    included = not include or any(fnmatch.fnmatch(name, pattern) for pattern in include)
    return included and not any(fnmatch.fnmatch(name, pattern) for pattern in exclude)


def family(name, groups=None):
    """A scenario's group: the first of `groups`, a name for each list of patterns, that matches it, and "other" when
    none does; without groups, its plugin for a visualization scenario, otherwise its first word."""
    parts = name.split("-")
    found = parts[1] if parts[0] == "viz" and len(parts) > 1 else parts[0]
    if groups:
        found = next(
            (group for group, patterns in groups.items() if any(fnmatch.fnmatch(name, p) for p in patterns)), "other"
        )
    return found


def scenario_snapshot(name):
    """A scenario snapshot by its name, with or without `.json`."""
    path = SCENARIO_SNAPSHOTS / (name if name.endswith(".json") else f"{name}.json")
    if not path.exists():
        raise SystemExit(f"no scenario snapshot {path.name} in {SCENARIO_SNAPSHOTS}")
    return json.loads(path.read_text())


def current_digests():
    return {scenario["id"]: _digest(_declared(scenario)) for scenario in harness.load_scenarios(str(SCENARIOS))}


def scenario_rows(section, current):
    """Each selected scenario per model over the runs graded by its newest definition across the model's snapshots."""
    aggregate = section.get("aggregate", "best-of")
    if aggregate not in AGGREGATES:
        raise SystemExit(f"aggregate {aggregate!r} is not one of {', '.join(AGGREGATES)}")
    rows = []
    for model, names in (section.get("models") or {None: section.get("snapshots", [])}).items():
        runs = {}
        for name in names:
            for entry in scenario_snapshot(name)["scenarios"]:
                digests = entry.get("digests") or [None] * len(entry["runs"])
                runs.setdefault(entry["scenario"], []).extend(
                    {"state": state, "digest": digest, "failures": entry["failures"]}
                    for state, digest in zip(entry["runs"], digests)
                )
        for name in sorted(runs):
            if selected(name, section.get("include", []), section.get("exclude", [])):
                newest = runs[name][-1]["digest"]
                counted = [run for run in runs[name] if run["digest"] == newest and run["state"] != "environment"]
                states = [run["state"] for run in counted]
                passed = states.count("pass")
                verdict = (passed > 0) if aggregate == "best-of" else (passed == len(states))
                rows.append(
                    {
                        "scenario": name,
                        "model": model,
                        "family": family(name, section.get("groups")),
                        "passed": passed,
                        "runs": len(states),
                        "verdict": "pass" if verdict else "fail",
                        "superseded": sum(run["digest"] != newest for run in runs[name]),
                        "current": None if newest is None else newest == current.get(name),
                        "failures": counted[-1]["failures"][:3] if counted and not verdict else [],
                    }
                )
    order = list(section.get("groups") or {}) + ["other"]
    rows.sort(
        key=lambda row: (
            order.index(row["family"]) if row["family"] in order else len(order),
            row["scenario"],
            row["model"] or "",
        )
    )
    return {"aggregate": aggregate, "rows": rows}


SCENARIO_OUTCOMES = ("passed", "timed out", "no visualization", "wrong result", "error")
UNSAVED = ("visualization.exists", "artifacts.kind")


def scenario_outcome(state, assertions):
    """A run's outcome: passed; timed out when the agent ran past its budget; no visualization when the run ended
    without saving one; wrong result when a saved visualization, the reply or the history failed a check; else error."""
    if state == "pass":
        found = "passed"
    elif state == "timeout":
        found = "timed out"
    elif state == "fail" and any(assertion in UNSAVED for assertion in assertions):
        found = "no visualization"
    elif state == "fail":
        found = "wrong result"
    else:
        found = "error"
    return found


def scenario_runs(names):
    """Each scenario's runs graded by its newest definition across the named snapshots, without the runs the
    environment stopped, as their outcomes."""
    runs = {}
    for name in names:
        for entry in scenario_snapshot(name)["scenarios"]:
            digests = entry.get("digests") or [None] * len(entry["runs"])
            details = entry.get("details") or [{"state": state} for state in entry["runs"]]
            called = entry.get("tools") or [None] * len(entry["runs"])
            runs.setdefault(entry["scenario"], []).extend(zip(details, digests, called))
    counted = {}
    for name, found in runs.items():
        newest = found[-1][1]
        counted[name] = [
            {
                "outcome": scenario_outcome(
                    detail["state"], [failure["assertion"] for failure in detail.get("failures") or []]
                ),
                "seconds": active(detail),
                "exchanges": detail.get("exchanges"),
                "tokens": tokens(detail),
                "tools": None if tools is None or detail["state"] == "timeout" else len(tools),
            }
            for detail, digest, tools in found
            if digest == newest and detail["state"] != "environment"
        ]
    return counted


def active(detail):
    """A run's time without Galaxy's waiting, or None when either was not recorded."""
    seconds, waited = detail.get("seconds"), detail.get("waited")
    return None if seconds is None or waited is None else round(seconds - waited, 1)


def tokens(detail):
    prompt, completion = detail.get("prompt_tokens"), detail.get("completion_tokens")
    return None if prompt is None or completion is None else prompt + completion


def quartiles(values):
    """The median and the middle half of `values`, or None for none."""
    values = sorted(values)
    found = None
    if values:
        found = (
            [statistics.median(values), *statistics.quantiles(values, n=4)[::2]] if len(values) > 1 else [values[0]] * 3
        )
    return found


def scenario_rates(section):
    """Each model's share of passing runs per scenario group and over all scenarios, with its interval over
    scenarios, how many scenarios passed at least once, and how its runs ended."""
    rows = []
    for model, names in (section.get("models") or {}).items():
        runs = {
            name: outcomes
            for name, outcomes in scenario_runs(names).items()
            if outcomes and selected(name, section.get("include", []), section.get("exclude", []))
        }
        groups = {"all": list(runs.values())}
        for name, outcomes in runs.items():
            groups.setdefault(family(name, section.get("groups")), []).append(outcomes)
        for group, found in groups.items():
            clusters = [[run["outcome"] == "passed" for run in outcomes] for outcomes in found]
            low, high = api.cluster_interval(clusters)
            ended = [run["outcome"] for outcomes in found for run in outcomes]
            passing = [run for outcomes in found for run in outcomes if run["outcome"] == "passed"]
            timed = [run["seconds"] for run in passing if run["seconds"] is not None]
            rows.append(
                {
                    "model": model,
                    "family": group,
                    "pass": sum(map(sum, clusters)) / sum(map(len, clusters)),
                    "lo": low,
                    "hi": high,
                    "runs": sum(map(len, clusters)),
                    "scenarios": len(clusters),
                    "solved": sum(map(any, clusters)),
                    "outcomes": {outcome: ended.count(outcome) for outcome in SCENARIO_OUTCOMES},
                    "seconds": quartiles(timed),
                    "timed": len(timed),
                    "exchanges": quartiles([run["exchanges"] for run in passing if run["exchanges"] is not None]),
                    "tokens": quartiles([run["tokens"] for run in passing if run["tokens"] is not None]),
                }
            )
    return rows


COSTS = ("exchanges", "tools", "tokens", "seconds")


def agents(section):
    """Each agent's share of passing scenario runs per model, with its interval over scenarios, how its runs ended,
    the median and middle half of its model requests, tool calls, tokens and active seconds over all its runs, and,
    for all but a set's baseline, the paired change from the baseline over the scenarios both ran."""
    rows = []
    for group in section.get("sets", []):
        found = {}
        for name in [group["baseline"], *group["runs"]]:
            found[name] = {
                scenario: outcomes
                for scenario, outcomes in scenario_runs([name]).items()
                if outcomes and selected(scenario, section.get("include", []), section.get("exclude", []))
            }
        baseline = {
            scenario: [run["outcome"] == "passed" for run in outcomes]
            for scenario, outcomes in found[group["baseline"]].items()
        }
        for name, runs in found.items():
            loaded = scenario_snapshot(name)
            clusters = {
                scenario: [run["outcome"] == "passed" for run in outcomes] for scenario, outcomes in runs.items()
            }
            shared = sorted(set(clusters) & set(baseline)) if name != group["baseline"] else []
            low, high = api.cluster_interval(list(clusters.values()))
            ended = [run["outcome"] for outcomes in runs.values() for run in outcomes]
            rows.append(
                {
                    "agent": loaded.get("agent") or "olit",
                    "model": loaded["model"],
                    "pass": sum(map(sum, clusters.values())) / sum(map(len, clusters.values())),
                    "lo": low,
                    "hi": high,
                    "runs": sum(map(len, clusters.values())),
                    "scenarios": len(clusters),
                    "outcomes": {outcome: ended.count(outcome) for outcome in SCENARIO_OUTCOMES},
                    "d": (
                        api.paired(
                            [
                                (scenario, api.rate(clusters[scenario]) - api.rate(baseline[scenario]))
                                for scenario in shared
                            ]
                        )
                        if shared
                        else None
                    ),
                    "paired": len(shared),
                    **{
                        cost: quartiles(
                            [run[cost] for outcomes in runs.values() for run in outcomes if run[cost] is not None]
                        )
                        for cost in COSTS
                    },
                }
            )
    return {"title": section.get("title", ""), "note": section.get("note", ""), "rows": rows}


def write_csv(path, rows, fields):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def build(definition_path, out=OUT):
    """The page and its tables for one definition; returns the page's path."""
    definition_path = pathlib.Path(definition_path)
    definition = json.loads(definition_path.read_text())
    section = definition.get("bench") or {}
    rows, helped, sources, cases = [], [], [], []
    scored = {}
    for entry in section.get("runs", []):
        run, parts = merged(entry["snapshot"])
        label = entry.get("label") or api.configuration(run)
        rows += bench_rows(run, label)
        scored.setdefault(run.model, []).extend((run.meta["run"]["plugin"], record) for record in run.records)
        count = solved(run, label)
        if count:
            cases.append(count)
        sources += [provenance(part, label) for part in parts]
        effect = help_effect(run, label) if section.get("help", True) else None
        if effect:
            helped.append(effect)
    total, total_solved = overall(scored)
    rows = total + rows
    cases = total_solved + cases
    compared = section.get("comparisons") or {}
    if isinstance(compared, list):
        compared = {"pairs": compared}
    comparisons = {
        "title": compared.get("title", "Comparisons: after minus before"),
        "note": compared.get("note", ""),
        "pairs": [comparison(entry) for entry in compared.get("pairs", [])],
    }
    variants, shown = configurations(definition["variants"]) if definition.get("variants") else (None, [])
    sources += shown
    scenarios = scenario_rows(definition["scenarios"], current_digests()) if definition.get("scenarios") else None
    if scenarios:
        scenarios["rates"] = scenario_rates(definition["scenarios"])
    compared_agents = agents(definition["agents"]) if definition.get("agents") else None
    data = {
        "title": definition["title"],
        "subtitle": definition.get("subtitle", ""),
        "description": definition.get("description", ""),
        "sections": definition.get("sections", {}),
        "names": definition.get("names", {}),
        "notes": definition.get("notes", []),
        "models": definition.get("models") or sorted({row["model"] for row in rows}),
        "bench": rows,
        "solved": cases,
        "help": helped,
        "comparisons": comparisons,
        "variants": variants,
        "sources": sources,
        "scenarios": scenarios,
        "agents": compared_agents,
    }
    name = definition_path.stem
    page = pathlib.Path(out) / f"{name}.html"
    page.parent.mkdir(parents=True, exist_ok=True)
    page.write_text(
        TEMPLATE.read_text().replace("__TITLE__", definition["title"]).replace("__DATA__", json.dumps(data))
    )
    tables = pathlib.Path(out) / name
    write_csv(
        tables / "bench.csv",
        rows,
        ["bench", "label", "model", "variant", "runs", "cases", "valid1", "first", "pass", "lo", "hi"],
    )
    if variants:
        write_csv(
            tables / "variants.csv",
            [
                {**row, **dict(zip(("change", "change_lo", "change_hi"), row["d"] or (None, None, None)))}
                for row in variants["rows"]
            ],
            [
                "configuration",
                "model",
                "variant",
                "runs",
                "cases",
                "pass",
                "lo",
                "hi",
                "paired",
                "change",
                "change_lo",
                "change_hi",
                "unformatted",
            ],
        )
        write_csv(
            tables / "failures.csv",
            [
                {"configuration": row["configuration"], "model": row["model"], **row["failures"]}
                for row in variants["rows"]
            ],
            ["configuration", "model", "passed", *FAILURES],
        )
    if compared_agents:
        write_csv(
            tables / "agents.csv",
            [
                {
                    **row,
                    **row["outcomes"],
                    **dict(zip(("change", "change_lo", "change_hi"), row["d"] or (None,) * 3)),
                    **{f"{cost}_median": (row[cost] or [None])[0] for cost in COSTS},
                }
                for row in compared_agents["rows"]
            ],
            [
                "agent",
                "model",
                "runs",
                "scenarios",
                "pass",
                "lo",
                "hi",
                *SCENARIO_OUTCOMES,
                "paired",
                "change",
                "change_lo",
                "change_hi",
                *(f"{cost}_median" for cost in COSTS),
            ],
        )
    if scenarios:
        write_csv(
            tables / "scenarios.csv",
            scenarios["rows"],
            ["scenario", "model", "family", "verdict", "passed", "runs", "superseded", "current"],
        )
        write_csv(
            tables / "scenario-rates.csv",
            [
                {
                    **row,
                    **row["outcomes"],
                    **dict(zip(("seconds_median", "seconds_q1", "seconds_q3"), row["seconds"] or (None, None, None))),
                    "exchanges_median": (row["exchanges"] or [None])[0],
                    "tokens_median": (row["tokens"] or [None])[0],
                }
                for row in scenarios["rates"]
            ],
            [
                "family",
                "model",
                "runs",
                "scenarios",
                "solved",
                "pass",
                "lo",
                "hi",
                *SCENARIO_OUTCOMES,
                "timed",
                "seconds_median",
                "seconds_q1",
                "seconds_q3",
                "exchanges_median",
                "tokens_median",
            ],
        )
    return page


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("definition", help="a report definition, evals/reports/<name>.json")
    args = parser.parse_args()
    print(f"wrote {build(args.definition)}")


if __name__ == "__main__":
    main()
