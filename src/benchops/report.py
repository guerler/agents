#!/usr/bin/env python3
"""Tables for BenchOps runs, read from their records or snapshots without calling a model.

Usage:
    python3 src/benchops/report.py artifacts/benchops/snapshots/<run>.jsonl.gz [...]
    python3 src/benchops/report.py --by dataset artifacts/benchops/snapshots/<run>.jsonl.gz
    python3 src/benchops/report.py --compare <a>.jsonl.gz <b>.jsonl.gz
    python3 src/benchops/report.py --regrade artifacts/benchops/snapshots/<run>.jsonl.gz
    python3 src/benchops/report.py --pair <plotly>.jsonl.gz <vega>.jsonl.gz
    python3 src/benchops/report.py --regraded --chart artifacts/benchops/charts/<name>.html <run>.jsonl.gz [...]
"""

import argparse
import collections
import gzip
import hashlib
import json
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from benchops import grading, stats
from benchops import run as bench
from benchops.grading import ADJUSTMENTS, EXPLANATIONS, REFUSALS
from benchops.grading import OUTCOMES as OUTCOME_KINDS

COLUMNS = (
    "valid@1",
    "valid@2",
    "intent",
    "pass@1",
    "pass",
    "pass^k",
    "unrequested",
    "corrections",
    "seconds",
    "tokens",
)
DEFINITION = ("dataset", "request", "expect", "intent", "refusal", "adjust", "contradicted", "waive")
CATEGORIES = {
    "shared": "shared capabilities",
    "extension": "capability extensions",
    "adapted": "adapted requests",
    "data-limit": "data limitations",
}
OUTCOMES = ("configured", "adjusted", "refused", "failed", "environment")
SIZES = ((1, 2), (3, 5), (6, 10), (11, None))


class Run:
    """One run, from its record or its gzipped snapshot."""

    def __init__(self, path):
        self.path = pathlib.Path(path)
        opener = gzip.open if self.path.suffix == ".gz" else open
        with opener(self.path, "rt") as handle:
            lines = [json.loads(line) for line in handle if line.strip()]
        self.meta = lines[0]["meta"]
        recorded = [line for line in lines[1:] if "case" in line]
        for record in recorded:
            for attempt in record["attempts"]:
                if "outcome" in attempt:
                    attempt["outcome"] = grading.recorded(attempt["outcome"])
        self.errors = [record for record in recorded if record.get("error")]
        self.records = [record for record in recorded if not record["environment"] and not record.get("error")]
        self.environment = [record for record in recorded if record["environment"] and not record.get("error")]
        self.name = self.path.name.split(".jsonl")[0]
        self.model = self.meta["model"]["id"]
        self.repeat = self.meta["run"]["repeat"]
        self.variants = self.meta["run"]["variants"]
        pins = sorted({entry["source"]["commit"][:8] for entry in self.meta["visualizations"].values()})
        self.xml = ", ".join(pins) or "none"

    def definitions(self):
        """Each case as run, with its dataset's hash and Galaxy metadata, or its history as the bench's Galaxy listed
        it."""
        return {
            case["id"]: {**{key: case.get(key) for key in DEFINITION}, **self.subject(case)}
            for case in self.meta["cases"]
        }

    def subject(self, case):
        meta = self.meta
        return (
            {
                "dataset_sha256": meta["datasets"][case["dataset"]]["sha256"],
                "dataset_metadata": meta["grading"]["metadata"].get(case["dataset"]),
            }
            if "dataset" in case
            else {"history": digest(json.dumps(meta["histories"][case["history"]], sort_keys=True))}
        )

    def inputs(self):
        """What the run read: versions, settings, and digests of the larger inputs."""
        meta = self.meta
        flat = {}
        for key, value in meta["versions"].items():
            if isinstance(value, dict):
                flat.update({f"versions.{key}.{part}": item for part, item in value.items()})
            else:
                flat[f"versions.{key}"] = value
        flat.update({f"run.{key}": value for key, value in meta["run"].items()})
        flat.update({f"model.{key}": value for key, value in meta["model"].items()})
        for name, entry in meta["visualizations"].items():
            flat[f"visualizations.{name}"] = digest(entry["xml"])
        flat["prompt.system"] = digest(meta["prompt"]["system"])
        for reference, calls in meta["prompt"]["contexts"].items():
            flat[f"prompt.contexts.{reference}"] = digest(json.dumps(calls, sort_keys=True))
        for reference, text in meta["prompt"]["system_messages"].items():
            flat[f"prompt.system_messages.{reference}"] = digest(text)
        flat["grading.guards"] = digest(json.dumps(meta["grading"]["guards"], sort_keys=True))
        return flat


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()[:12]


def cell(row, column):
    value = row[column]
    return f"{value:.0f}" if column == "tokens" else f"{value:.2f}"


def scores(run, records=None, title=None):
    records = run.records + run.environment + run.errors if records is None else records
    print(f"\n### {title or run.model} ({run.name}, xml {run.xml}, x{run.repeat})\n")
    print(
        "| variant | attempted | environment | provider errors | scored | cases | "
        + " | ".join(COLUMNS)
        + " | pass 95% CI over cases | refusals j/u/i | adjustments c/s | notes consistent/contradicted |"
    )
    print("|---" * (len(COLUMNS) + 10) + "|")
    rows = stats.summarize(records, bench.VARIANTS, outside(run))
    for row in rows:
        if row["runs"]:
            cells = " | ".join(cell(row, column) for column in COLUMNS)
            low, high = row["pass_95ci"]
            refused = "/".join(str(row["refusals"][kind]) for kind in REFUSALS)
            adjusted = "/".join(str(row["adjustments"][kind]) for kind in ADJUSTMENTS)
            explained = "/".join(str(row["explanations"][kind]) for kind in EXPLANATIONS)
            rest = f"{cells} | {low:.2f}–{high:.2f} | {refused} | {adjusted} | {explained}"
        else:
            rest = " | ".join(["–"] * (len(COLUMNS) + 4))
        counted = (row["attempted"], row["environment"], row.get("errors", 0), row["runs"], row.get("cases", "–"))
        counts = " | ".join(str(value) for value in counted)
        print(f"| {row['variant']} | {counts} | {rest} |")
    outcomes(rows, makes(run))
    show_basis(run.name, bench.basis(run.meta["run"].get("tool", {}), run.meta["cases"]))
    unserved = sorted({request for record in run.environment for request in record["environment"]})
    if unserved:
        print("\nNot scored, the bench's Galaxy did not serve: " + ", ".join(f"`{request}`" for request in unserved))


def outcomes(rows, made):
    """The final answers' outcomes against each case's target, over all scenarios and over the common supported ones:
    breadth and reliability apart, a correct answer named by what the tool makes. Coverage counts each underlying case
    once; the pass rate counts each prompt, a phrasing or repeat. Shown only for answers graded with outcomes."""
    graded = [row for row in rows if row["runs"] and row["scopes"]["all"]["outcomes"]]
    if graded:
        labels = [grading.shown(kind, made) for kind in OUTCOME_KINDS]
        print(
            "\n| variant | scope | cases | coverage | coverage 95% CI | prompts | runs | prompt pass | pass 95% CI | "
            + " | ".join(labels)
            + " |"
        )
        print("|---" * (len(OUTCOME_KINDS) + 9) + "|")
        for row in graded:
            for name, scope in row["scopes"].items():
                if scope["runs"]:
                    low, high = scope["pass_95ci"]
                    covered_low, covered_high = scope["coverage_95ci"]
                    shares = " | ".join(f"{scope['outcomes'][kind] / scope['runs']:.2f}" for kind in OUTCOME_KINDS)
                    rest = (
                        f"{scope['coverage']:.2f} | {covered_low:.2f}–{covered_high:.2f} | {scope['cases']} | "
                        f"{scope['runs']} | {scope['pass']:.2f} | {low:.2f}–{high:.2f} | {shares}"
                    )
                else:
                    rest = " | ".join(["–"] * 2 + [str(scope["cases"]), "0"] + ["–"] * (len(OUTCOME_KINDS) + 2))
                print(f"| {row['variant']} | {name} | {scope['underlying']} | {rest} |")


def show_basis(name, found):
    if found:
        listed = ", ".join(f"`{case}`" for case in found["checks_only"]) or "none"
        total = len(found["plotted"]) + len(found["checks_only"])
        counted = f"{len(found['plotted'])} of {total} config cases graded by plotted data"
        print(f"\n{name}: {counted}; by checks alone: {listed}")


def failures(run):
    table = collections.defaultdict(dict)
    reasons = collections.defaultdict(collections.Counter)
    for record in run.records:
        last = record["attempts"][-1]
        table[record["case"]].setdefault(record["variant"], []).append(last["passed"])
        if not last["passed"]:
            reasons[(record["case"], record["variant"])][reason(last)] += 1
    variants = [variant for variant in bench.VARIANTS if variant in run.variants]
    print(f"\n#### Passing runs per case ({run.model})\n")
    print("| case | " + " | ".join(variants) + " | failures under full help |")
    print("|---" * (len(variants) + 2) + "|")
    for case in sorted(table):
        cells = [fraction(table[case].get(variant, [])) for variant in variants]
        why = "; ".join(f"{text} ×{count}" for text, count in reasons[(case, "full")].most_common(2))
        print(f"| {case} | " + " | ".join(cells) + f" | {why} |")


def verdict(attempt):
    if attempt["environment"]:
        shown = "environment"
    else:
        shown = "pass" if attempt["passed"] else "fail"
    return shown


def reason(attempt):
    if attempt["environment"]:
        text = "not served: " + ", ".join(attempt["environment"])
    elif attempt["answer_kind"] == "invalid_json":
        text = "no JSON"
    elif attempt["answer_kind"] == "unable":
        text = f"{attempt['refusal']} refusal: " + str(attempt["answer"].get("unable", ""))[:60]
    elif not attempt["valid"]:
        text = "invalid: " + str(attempt["issues"])[:120]
    else:
        missed = [item["why"] for item in attempt["checks"] if not item["ok"]]
        changed = [item["id"] for item in attempt["unrequested"] if item["severity"] == "material"]
        parts = [
            "missed " + ", ".join(missed) if missed else "",
            "unrequested " + ", ".join(changed) if changed else "",
        ]
        if attempt.get("adjustment") == "silent":
            parts.append("adjusted silently")
        if attempt.get("explanation") == "contradicted":
            parts.append("note contradicted by the result")
        plotted = attempt.get("plotted") or {}
        if plotted and plotted.get("reference") is None:
            parts.append(
                "plots "
                + (
                    f"nothing: {plotted['error'][:60]}"
                    if plotted.get("error")
                    else "no data" if not plotted.get("items") else "other data"
                )
            )
        built = attempt.get("built") or {}
        if built and built.get("reference") is None:
            parts.append("builds " + "; ".join(built["differences"]))
        text = "; ".join(part for part in parts if part) or "configured a request that needed a refusal"
    return text


def band(case):
    """The answer-size band a case falls in, a complexity indicator; unknown for a run that did not record answers."""
    size = bench.answer_size(case)
    found = [f"{low}-{high}" if high else f"{low}+" for low, high in SIZES if size and low <= size <= (high or size)]
    return found[0] if found else ("refusal" if case.get("right") else "unknown")


def grouped(run, by):
    groups = collections.defaultdict(list)
    subjects = {case["id"]: bench.subject(case) for case in run.meta["cases"]}
    sizes = {case["id"]: band(case) for case in run.meta["cases"]}
    for record in run.records + run.environment + run.errors:
        if by == "tag":
            keys = record.get("tags") or ["untagged"]
        elif by == "size":
            keys = [f"answer size {sizes[record['case']]}"]
        else:
            keys = [subjects[record["case"]]]
        for key in keys:
            groups[key].append(record)
    for key in sorted(groups):
        scores(run, groups[key], title=f"{run.model}, {by} {key}")


def compare(a, b):
    print(f"\n## {a.name} against {b.name}\n")
    shared = sorted({r["case"] for r in a.records} & {r["case"] for r in b.records})
    only_a = sorted({r["case"] for r in a.records} - set(shared))
    only_b = sorted({r["case"] for r in b.records} - set(shared))
    definitions_a, definitions_b = a.definitions(), b.definitions()
    changed = {}
    for case in shared:
        fields = [key for key in definitions_a[case] if definitions_a[case][key] != definitions_b[case].get(key)]
        if fields:
            changed[case] = fields
    same = [case for case in shared if case not in changed]

    inputs_a, inputs_b = a.inputs(), b.inputs()
    differing = [key for key in sorted(set(inputs_a) | set(inputs_b)) if inputs_a.get(key) != inputs_b.get(key)]
    print("### What differs between the runs\n")
    print("| input | " + a.name + " | " + b.name + " |\n|---|---|---|")
    for key in differing:
        print(f"| {key} | {short(inputs_a.get(key))} | {short(inputs_b.get(key))} |")

    print(f"\n### Scores on the {len(same)} cases both ran with the same definition\n")
    measures = ("intent", "pass^k", "valid@1", "corrections", "tokens")
    print("| variant | run | runs | pass | pass 95% CI | " + " | ".join(measures) + " |")
    print("|---" * (len(measures) + 5) + "|")
    for variant in bench.VARIANTS:
        for run in (a, b):
            rows = stats.summarize([r for r in run.records if r["case"] in same], bench.VARIANTS)
            row = next((row for row in rows if row["variant"] == variant), None)
            if row:
                low, high = row["pass_95ci"]
                cells = " | ".join(cell(row, measure) for measure in measures)
                print(
                    f"| {variant} | {run.name} | {row['runs']} | {cell(row, 'pass')} | {low:.2f}–{high:.2f} | {cells} |"
                )

    rates_a, rates_b = pass_rates(a), pass_rates(b)
    excluded = outside(a) | outside(b)
    print("\n### Paired difference on the same cases, " + b.name + " minus " + a.name + "\n")
    print("| variant | scope | cases | difference | 95% CI over underlying cases |\n|---|---|---|---|---|")
    for variant in bench.VARIANTS:
        both = [case for case in same if (case, variant) in rates_a and (case, variant) in rates_b]
        supported = [case for case in both if stats.underlying(case) not in excluded]
        for scope, cases in (("all", both), ("supported", supported)):
            if cases:
                mean, low, high = paired(
                    [(case, ratio(rates_b[case, variant]) - ratio(rates_a[case, variant])) for case in cases]
                )
                print(f"| {variant} | {scope} | {len(cases)} | {mean:+.2f} | {low:+.2f} to {high:+.2f} |")
    moved = [
        (case, variant)
        for case in same
        for variant in bench.VARIANTS
        if (case, variant) in rates_a
        and (case, variant) in rates_b
        and ratio(rates_a[case, variant]) != ratio(rates_b[case, variant])
    ]
    print(f"\n### Cases whose pass rate moved ({len(moved)})\n")
    print("| case | variant | " + a.name + " | " + b.name + " |\n|---|---|---|---|")
    for case, variant in moved:
        print(f"| {case} | {variant} | {fraction(rates_a[case, variant])} | {fraction(rates_b[case, variant])} |")

    print(f"\n### Cases whose definition changed ({len(changed)}), not scored together\n")
    for case, fields in changed.items():
        print(f"- `{case}`: {', '.join(fields)} differ")
    print("\n### Environment failures, not scored\n")
    for run in (a, b):
        print(f"- {run.name}: {len(run.environment)} of {len(run.records) + len(run.environment)} runs")
    print("\n### Cases in one run only\n")
    print(f"- {a.name}: {', '.join(only_a) or 'none'}")
    print(f"- {b.name}: {', '.join(only_b) or 'none'}")


def setup(settings):
    """The bench a run was graded by: its plugin and the operation set it ran in place of Olit's operations."""
    return settings["plugin"], settings.get("operation") or settings.get("candidate")


def defined(run):
    """The run's bench as it is now, its cases.json."""
    return json.loads((bench.BENCH / run.meta["run"]["plugin"] / "cases.json").read_text())


def makes(run):
    """What the run's tool makes, as its bench declares it now, which also names it for runs recorded before."""
    return defined(run)["tool"].get("makes")


def outside(run):
    """The underlying cases of the run's bench that some configuration cannot serve."""
    return stats.unsupported(defined(run)["cases"])


def regrade(run):
    """The run's final answers graded again with the bench as it is now, and each verdict that changes."""
    loaded = bench.Bench(*setup(run.meta["run"]))
    cases = {case["id"]: case for case in loaded.cases}
    changed = []
    for record in run.records:
        last = record["attempts"][-1]
        case = cases.get(record["case"])
        now = loaded.grade(case, last["answer"]) if case else None
        if now is None or now["passed"] != last["passed"] or now["environment"]:
            changed.append(
                (
                    record["case"],
                    record["variant"],
                    last["passed"],
                    now and f"{verdict(now)}, {grading.shown(now['outcome'], loaded.tool.get('makes'))}",
                    now and not now["passed"] and reason({**now, "answer": last["answer"]}),
                )
            )
    found = bench.basis(loaded.tool, loaded.cases)
    loaded.close()
    print(f"\n### {run.name} graded again: {len(changed)} of {len(run.records)} verdicts change\n")
    show_basis("graded now", found)
    if changed:
        print("| case | variant | recorded | now | why now |\n|---|---|---|---|---|")
        for case, variant, before, after, why in sorted(changed):
            shown = "case removed" if after is None else after
            print(f"| {case} | {variant} | {'pass' if before else 'fail'} | {shown} | {why or ''} |")


def regraded(runs):
    """The runs with every attempt graded again by the bench as it is now, each answer as recorded."""
    benches = {}
    for run in runs:
        plugin, operation = setup(run.meta["run"])
        key = (plugin, json.dumps(operation, sort_keys=True))
        if key not in benches:
            benches[key] = bench.Bench(plugin, operation)
        loaded = benches[key]
        cases = {case["id"]: case for case in loaded.cases}
        run.meta["cases"] = [{**case, **cases.get(case["id"], {})} for case in run.meta["cases"]]
        for record in run.records:
            record["attempts"] = [
                {**attempt, **loaded.grade(cases[record["case"]], attempt["answer"])} for attempt in record["attempts"]
            ]
    for loaded in benches.values():
        loaded.close()
    return runs


def outcome(record):
    """For a pass, configured, adjusted (a config with a communicated adjustment) or refused (a justified refusal)."""
    last = record["attempts"][-1] if record["attempts"] else {}
    if record["environment"]:
        shown = "environment"
    elif not last["passed"]:
        shown = "failed"
    elif last["answer_kind"] != "config":
        shown = "refused"
    else:
        shown = "adjusted" if last.get("adjustment") == "communicated" else "configured"
    return shown


def category(*cases):
    tags = {tag for case in cases if case for tag in case.get("tags", [])}
    return next((key for key in CATEGORIES if key in tags), "uncategorized")


def expected(case):
    expect = case.get("expect", "config")
    return "/".join(expect) if isinstance(expect, list) else expect


def pair(a, b):
    """Two runs of different benches on cases with the same ids, such as plotly configs and Vega-Lite specs, under
    the help variants both ran, by the category of each case and by how each run passed: with a config or with a
    justified refusal, or with a config that says what it adjusted."""
    cases_a = {case["id"]: case for case in a.meta["cases"]}
    cases_b = {case["id"]: case for case in b.meta["cases"]}
    for run in (a, b):
        show_basis(run.name, bench.basis(run.meta["run"].get("tool", {}), run.meta["cases"]))
    shared = sorted(set(cases_a) & set(cases_b))
    variants = [variant for variant in a.variants if variant in b.variants]
    seen = {run.name: collections.defaultdict(list) for run in (a, b)}
    for run in (a, b):
        for record in run.records + run.environment:
            if record["variant"] in variants:
                seen[run.name][record["case"]].append(outcome(record))
    print(f"\n## {a.name} paired with {b.name}: {len(shared)} cases by id, help variants {', '.join(variants)}\n")
    print(
        "| category | cases | "
        + " | ".join(f"{run.meta['run']['plugin']} {kind}" for run in (a, b) for kind in OUTCOMES)
        + " |"
    )
    print("|---" * (2 + 2 * len(OUTCOMES)) + "|")
    for key in [*CATEGORIES, "uncategorized"]:
        ids = [case for case in shared if category(cases_a[case], cases_b[case]) == key]
        if ids:
            counts = [str(sum(seen[run.name][case].count(kind) for case in ids)) for run in (a, b) for kind in OUTCOMES]
            label = CATEGORIES.get(key, key)
            print(f"| {label} | {len(ids)} | " + " | ".join(counts) + " |")
    names = [run.meta["run"]["plugin"] for run in (a, b)]
    print(f"\n| case | category | {names[0]} expects | {names[0]} | {names[1]} expects | {names[1]} |")
    print("|---|---|---|---|---|---|")
    for case in shared:
        cells = []
        for run, cases in ((a, cases_a), (b, cases_b)):
            counts = collections.Counter(seen[run.name][case])
            shown = ", ".join(f"{kind} {counts[kind]}" for kind in OUTCOMES if counts[kind]) or "not run"
            cells += [expected(cases[case]), shown]
        print(
            f"| {case} | {CATEGORIES.get(category(cases_a[case], cases_b[case]), 'uncategorized')} | "
            + " | ".join(cells)
            + " |"
        )
    for run, cases, others in ((a, cases_a, cases_b), (b, cases_b, cases_a)):
        only = sorted(set(cases) - set(others))
        if only:
            unpaired(run, [cases[case] for case in only], seen[run.name])


def unpaired(run, cases, seen):
    """Cases one bench has and the other has not, such as Vega-only requests, reported apart from the pairing."""
    name = run.meta["run"]["plugin"]
    print(f"\n### {name} only, not paired: {len(cases)} cases\n")
    print("| tag | cases | " + " | ".join(OUTCOMES) + " |")
    print("|---" * (2 + len(OUTCOMES)) + "|")
    tags = sorted({tag for case in cases for tag in case.get("tags", [])} or {"untagged"})
    for tag in tags:
        ids = [case["id"] for case in cases if tag in case.get("tags", ["untagged"])]
        counts = [str(sum(seen[case].count(kind) for case in ids)) for kind in OUTCOMES]
        print(f"| {tag} | {len(ids)} | " + " | ".join(counts) + " |")
    print(f"\n| case | {name} expects | {name} |\n|---|---|---|")
    for case in cases:
        counts = collections.Counter(seen[case["id"]])
        shown = ", ".join(f"{kind} {counts[kind]}" for kind in OUTCOMES if counts[kind]) or "not run"
        print(f"| {case['id']} | {expected(case)} | {shown} |")


def pass_rates(run):
    rates = collections.defaultdict(list)
    for record in run.records:
        rates[(record["case"], record["variant"])].append(record["attempts"][-1]["passed"])
    return rates


def ratio(results):
    return sum(results) / len(results)


def paired(differences):
    """The mean of (case, difference) pairs and its 95% interval over underlying cases."""
    low, high = stats.cluster_interval(stats.clustered(differences))
    return [sum(value for _, value in differences) / len(differences), low, high]


def configuration(run):
    """The operation set a run used in place of Olit's, or production."""
    return (setup(run.meta["run"])[1] or {}).get("name") or "production"


def chart(runs, path):
    """An HTML page of the runs' acceptance, outcomes, operation sets against production and help-text effects."""
    rows, differences, helped = [], [], []
    baselines = {run.meta["run"]["plugin"]: run for run in runs if configuration(run) == "production"}
    for run in runs:
        plugin, named = run.meta["run"]["plugin"], configuration(run)
        rates = pass_rates(run)
        for row in stats.summarize(run.records, bench.VARIANTS):
            counts = row["scopes"]["all"]["outcomes"]
            total = sum(counts.values()) or 1
            rows.append(
                {
                    "bench": plugin,
                    "config": " · ".join(
                        ([named] if named != "production" or len(run.variants) == 1 else [])
                        + ([row["variant"]] if len(run.variants) > 1 else [])
                    ),
                    "model": run.model,
                    "date": run.name[:10],
                    "repeat": run.repeat,
                    "runs": row["runs"],
                    "valid1": row["valid@1"],
                    "valid2": row["valid@2"],
                    "pass": row["pass"],
                    "lo": row["pass_95ci"][0],
                    "hi": row["pass_95ci"][1],
                    "outcomes": [counts[kind] / total for kind in OUTCOME_KINDS],
                }
            )
        base = baselines.get(plugin)
        if base is not None and base is not run:
            base_rates, excluded = pass_rates(base), outside(run) | outside(base)
            for variant in run.variants:
                both = sorted({case for case, kind in rates if kind == variant and (case, variant) in base_rates})
                supported = [case for case in both if stats.underlying(case) not in excluded]
                entry: dict = {"label": f"{plugin} · {named}" + (f" · {variant}" if len(run.variants) > 1 else "")}
                for scope, cases in (("all", both), ("supported", supported)):
                    if cases:
                        entry[scope] = paired(
                            [(case, ratio(rates[case, variant]) - ratio(base_rates[case, variant])) for case in cases]
                        )
                differences.append(entry)
        if {"full", "none"} <= set(run.variants):
            cases = sorted({case for case, _ in rates if (case, "full") in rates and (case, "none") in rates})
            if cases:
                helped.append(
                    {
                        "label": plugin + (f" · {named}" if named != "production" else ""),
                        "cases": len(cases),
                        "d": paired(
                            [(case, ratio(rates[case, "full"]) - ratio(rates[case, "none"])) for case in cases]
                        ),
                    }
                )
    made = {makes(run) for run in runs}
    making = made.pop() if len(made) == 1 else None
    data = {
        "outcomes": [grading.shown(kind, making) for kind in OUTCOME_KINDS],
        "rows": rows,
        "differences": differences,
        "help": helped,
    }
    template = (pathlib.Path(__file__).parents[1] / "templates" / "bench.html").read_text()
    pathlib.Path(path).write_text(template.replace("__DATA__", json.dumps(data, indent=1)))
    print(f"wrote {path}: {len(rows)} rows, {len(differences)} paired differences, {len(helped)} help effects")


def fraction(results):
    return f"{sum(results)}/{len(results)}"


def short(value):
    text = json.dumps(value) if not isinstance(value, str) else value
    return text if len(text) <= 60 else text[:57] + "..."


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("runs", nargs="+", help="records or snapshots")
    parser.add_argument(
        "--by",
        choices=("tag", "dataset", "size"),
        help="group the scores by case tag, by dataset or history, or by the size of the case's right answer",
    )
    parser.add_argument("--compare", action="store_true", help="compare exactly two runs")
    parser.add_argument("--pair", action="store_true", help="pair exactly two runs of different benches by case id")
    parser.add_argument(
        "--regrade", action="store_true", help="grade the recorded answers again with the bench as it is"
    )
    parser.add_argument(
        "--regraded", action="store_true", help="report every recorded answer as the bench grades it now"
    )
    parser.add_argument("--chart", metavar="HTML", help="write an HTML page charting the runs")
    args = parser.parse_args()
    runs = [Run(path) for path in args.runs]
    if args.regraded:
        runs = regraded(runs)
    if args.regrade:
        for run in runs:
            regrade(run)
    elif args.chart:
        chart(runs, args.chart)
    elif args.pair:
        if len(runs) != 2:
            parser.error("--pair takes exactly two runs")
        pair(*runs)
    elif args.compare:
        if len(runs) != 2:
            parser.error("--compare takes exactly two runs")
        compare(*runs)
    else:
        for run in runs:
            if args.by:
                grouped(run, args.by)
            else:
                scores(run)
                failures(run)


if __name__ == "__main__":
    main()
