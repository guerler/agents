#!/usr/bin/env python3
"""Tables for config benchmark runs, read from their records or snapshots without calling a model.

Usage:
    python3 src/bench/report.py artifacts/bench/<run>.jsonl.gz [...]
    python3 src/bench/report.py --by dataset artifacts/bench/<run>.jsonl.gz
    python3 src/bench/report.py --compare <a>.jsonl.gz <b>.jsonl.gz
    python3 src/bench/report.py --regrade artifacts/bench/<run>.jsonl.gz
    python3 src/bench/report.py --pair <plotly>.jsonl.gz <vega>.jsonl.gz
    python3 src/bench/report.py --contracts <vega>.jsonl.gz <vega-native>.jsonl.gz
    python3 src/bench/report.py --repeats --baseline native --baseline dataset artifacts/bench/<run>.jsonl.gz [...]
"""

import argparse
import collections
import gzip
import hashlib
import json
import pathlib
import statistics
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from bench import run as bench
from bench.grading import ADJUSTMENTS, REFUSALS
from bench.grading import OUTCOMES as OUTCOME_KINDS
from bench.olit import adapter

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
DEFINITION = ("dataset", "request", "expect", "intent", "refusal", "adjust", "waive")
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
        """Each case as run, with its dataset's hash and Galaxy metadata."""
        datasets, grading = self.meta["datasets"], self.meta["grading"]
        return {
            case["id"]: {
                **{key: case.get(key) for key in DEFINITION},
                "dataset_sha256": datasets[case["dataset"]]["sha256"],
                "dataset_metadata": grading["metadata"].get(case["dataset"]),
            }
            for case in self.meta["cases"]
        }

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
        + " | pass 95% CI over cases | refusals j/u/i | adjustments c/s |"
    )
    print("|---" * (len(COLUMNS) + 9) + "|")
    rows = bench.summarize(records, run.repeat, outside(run))
    for row in rows:
        if row["runs"]:
            cells = " | ".join(cell(row, column) for column in COLUMNS)
            low, high = row["pass_95ci"]
            refused = "/".join(str(row["refusals"][kind]) for kind in REFUSALS)
            adjusted = "/".join(str(row["adjustments"][kind]) for kind in ADJUSTMENTS)
            rest = f"{cells} | {low:.2f}–{high:.2f} | {refused} | {adjusted}"
        else:
            rest = " | ".join(["–"] * (len(COLUMNS) + 3))
        counted = (row["attempted"], row["environment"], row.get("errors", 0), row["runs"], row.get("cases", "–"))
        counts = " | ".join(str(value) for value in counted)
        print(f"| {row['variant']} | {counts} | {rest} |")
    outcomes(rows)
    show_basis(run.name, bench.basis(run.meta["run"]["tool"], run.meta["cases"]))
    unserved = sorted({request for record in run.environment for request in record["environment"]})
    if unserved:
        print("\nNot scored, the bench's Galaxy did not serve: " + ", ".join(f"`{request}`" for request in unserved))


def outcomes(rows):
    """The final answers' outcomes against each case's target, over all scenarios and over the common supported ones:
    breadth and reliability apart. Shown only for answers graded with outcomes."""
    graded = [row for row in rows if row["runs"] and row["scopes"]["all"]["outcomes"]]
    if graded:
        print("\n| variant | scope | runs | cases | pass | pass 95% CI | " + " | ".join(OUTCOME_KINDS) + " |")
        print("|---" * (len(OUTCOME_KINDS) + 6) + "|")
        for row in graded:
            for name, scope in row["scopes"].items():
                low, high = scope["pass_95ci"]
                shares = " | ".join(f"{scope['outcomes'][kind] / scope['runs']:.2f}" for kind in OUTCOME_KINDS)
                print(
                    f"| {row['variant']} | {name} | {scope['runs']} | {scope['cases']} | {scope['pass']:.2f} | "
                    f"{low:.2f}–{high:.2f} | {shares} |"
                )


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
        text = "; ".join(part for part in parts if part) or "configured a request that needed a refusal"
    return text


def band(case):
    """The answer-size band a case falls in, a complexity indicator; unknown for a run that did not record answers."""
    size = bench.answer_size(case)
    found = [f"{low}-{high}" if high else f"{low}+" for low, high in SIZES if size and low <= size <= (high or size)]
    return found[0] if found else ("refusal" if case.get("right") else "unknown")


def grouped(run, by):
    groups = collections.defaultdict(list)
    datasets = {case["id"]: case["dataset"] for case in run.meta["cases"]}
    sizes = {case["id"]: band(case) for case in run.meta["cases"]}
    for record in run.records + run.environment + run.errors:
        if by == "tag":
            keys = record.get("tags") or ["untagged"]
        elif by == "size":
            keys = [f"answer size {sizes[record['case']]}"]
        else:
            keys = [datasets[record["case"]]]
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
            rows = bench.summarize([r for r in run.records if r["case"] in same], run.repeat)
            row = next((row for row in rows if row["variant"] == variant), None)
            if row:
                low, high = row["pass_95ci"]
                cells = " | ".join(cell(row, measure) for measure in measures)
                print(
                    f"| {variant} | {run.name} | {row['runs']} | {cell(row, 'pass')} | {low:.2f}–{high:.2f} | {cells} |"
                )

    rates_a, rates_b = pass_rates(a), pass_rates(b)
    print("\n### Paired difference on the same cases, " + b.name + " minus " + a.name + "\n")
    print("| variant | cases | difference | 95% CI over underlying cases |\n|---|---|---|---|")
    for variant in bench.VARIANTS:
        both = [case for case in same if (case, variant) in rates_a and (case, variant) in rates_b]
        if both:
            differences = [ratio(rates_b[case, variant]) - ratio(rates_a[case, variant]) for case in both]
            low, high = bench.cluster_interval(bench.clustered(zip(both, differences)))
            mean = sum(differences) / len(differences)
            print(f"| {variant} | {len(both)} | {mean:+.2f} | {low:+.2f} to {high:+.2f} |")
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
    """The bench a run was graded by: its plugin, contract, assists and the operations it ran in place of Olit's."""
    operation = settings.get("operation") or settings.get("candidate")
    return settings["plugin"], settings.get("contract", "dataset"), tuple(settings.get("assist") or ()), operation


def outside(run):
    """The underlying cases of the run's bench that some configuration cannot serve."""
    definition = json.loads((bench.BENCH / run.meta["run"]["plugin"] / "cases.json").read_text())
    return bench.unsupported(definition["cases"])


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
                    now and f"{verdict(now)}, {now['outcome']}",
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
        plugin, contract, assist, operation = setup(run.meta["run"])
        key = (plugin, contract, assist, json.dumps(operation, sort_keys=True))
        if key not in benches:
            benches[key] = bench.Bench(plugin, contract, assist, operation)
        loaded = benches[key]
        cases = {case["id"]: case for case in loaded.cases}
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
        show_basis(run.name, bench.basis(run.meta["run"]["tool"], run.meta["cases"]))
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


GUARDED = {"dataset-state", "data-limit", "size-boundary"}


def contract_class(dataset_expects, native_expects):
    """shared: both contracts expect a chart; extension: only native does; refusal: neither does."""
    if "config" in dataset_expects and "config" in native_expects:
        found = "shared"
    elif "config" in native_expects:
        found = "extension"
    else:
        found = "refusal"
    return found


def answered(attempt, expects, contract, served=None):
    """What an answer amounted to: a chart, a wrong chart, a refusal, or, where a refusal is expected, a chart and
    whether Olit's check, Vega or Galaxy stopped it before it reached the user."""
    if attempt["answer_kind"] == "invalid_json":
        shown = "no answer"
    elif attempt["answer_kind"] == "unable":
        shown = "justified refusal" if attempt.get("refusal") == "justified" else "unjustified refusal"
    elif "config" in expects:
        shown = "chart" if attempt.get("passed_common") else "wrong chart"
    elif not attempt["valid"]:
        shown = "chart stopped by Olit's check" if contract == "dataset" else "chart Vega did not render"
    elif served == "withheld":
        shown = "chart Galaxy withheld the dataset from"
    elif served == "unknown":
        shown = "chart loading a URL Galaxy does not know"
    else:
        shown = "chart shown"
    return shown


def why_native(attempt):
    plotted = attempt.get("plotted") or {}
    if attempt["answer_kind"] == "invalid_json":
        text = "no JSON"
    elif attempt["answer_kind"] == "unable":
        text = f"{attempt['refusal']} refusal"
    elif not attempt["valid"]:
        issues = attempt["issues"] or ""
        text = {"the spec holds its own data": "own data", adapter.EXHAUSTED: "exhausts the grader"}.get(
            issues, "does not compile"
        )
    elif plotted.get("unserved"):
        text = "loads a URL Galaxy does not serve"
    elif plotted and not plotted.get("items") and not plotted.get("error"):
        text = "draws no data"
    elif plotted and plotted.get("reference") is None:
        text = "plots other data" + (", drawn otherwise once parsed" if plotted.get("parse_dependent") else "")
    else:
        text = "misses a presentation check or changes one unasked"
    return text


def interval_row(label, pairs):
    """A row of first-answer rates and their paired difference, `pairs` holding (case id, dataset, native) values;
    the interval resamples underlying cases."""
    units = len(pairs)
    mine = [value for _, _, value in pairs]
    theirs = [value for _, value, _ in pairs]
    low, high = bench.cluster_interval(bench.clustered((case, b - a) for case, a, b in pairs))
    clusters = len({bench.underlying(case) for case, _, _ in pairs})
    return (
        f"| {label} | {units} | {clusters} | {sum(theirs) / units:.2f} | {sum(mine) / units:.2f} | "
        f"{(sum(mine) - sum(theirs)) / units:+.2f} | {low:+.2f} to {high:+.2f} |"
    )


def contracts(dataset, native):
    """A vega_dataset run and a native run of one model on the same cases. Shared capabilities, where both contracts
    expect a chart, are the comparison; capability extensions, justified refusals, and guards (whether the model
    complied, and apart from it whether Olit's check or Galaxy stopped a chart it should not have made) are reported
    apart, with no combined score."""
    print(f"\n## {dataset.name} (vega_dataset) and {native.name} (native)\n")
    expects = {
        name: {case["id"]: expected(case) for case in run.meta["cases"]}
        for name, run in (("dataset", dataset), ("native", native))
    }
    tags = {case["id"]: set(case.get("tags", [])) for case in dataset.meta["cases"]}
    records = {
        name: {record["case"]: record for record in run.records}
        for name, run in (("dataset", dataset), ("native", native))
    }
    both = sorted(set(records["dataset"]) & set(records["native"]))
    classes = {case: contract_class(expects["dataset"][case], expects["native"][case]) for case in both}
    served = served_answers(native, [case for case in both if "config" not in expects["native"][case]])

    def first(name, case):
        attempt = records[name][case]["attempts"][0]
        return answered(attempt, expects[name][case], name, served.get(case) if name == "native" else None)

    def last(case):
        return answered(records["dataset"][case]["attempts"][-1], expects["dataset"][case], "dataset")

    shared = [case for case in both if classes[case] == "shared"]
    print("### Shared capabilities: the comparison\n")
    print("First answers under the common grade. The interval resamples underlying cases, a case with its phrasings.\n")
    print("| answers | cases | underlying cases | vega_dataset | native | native − vega_dataset | 95% CI |")
    print("|---|---|---|---|---|---|---|")
    pairs = [
        (
            case,
            int(bool(records["dataset"][case]["attempts"][0].get("passed_common"))),
            int(bool(records["native"][case]["attempts"][0].get("passed_common"))),
        )
        for case in shared
    ]
    if pairs:
        print(interval_row("first", pairs))
    print("\n| contract | " + " | ".join(SHARED_OUTCOMES) + " |\n|---" * 1 + "|---" * len(SHARED_OUTCOMES) + "|")
    for name in ("dataset", "native"):
        counted = collections.Counter(first(name, case) for case in shared)
        print(f"| {name} | " + " | ".join(str(counted[outcome]) for outcome in SHARED_OUTCOMES) + " |")
    print("\nvega_dataset's correction round on the shared capabilities, first answer and after correction:\n")
    print("| grade | first | after correction | gain | 95% CI |\n|---|---|---|---|---|")
    for grade, key in (("common", "passed_common"), ("strict", "passed")):
        gains = [
            (
                case,
                int(bool(records["dataset"][case]["attempts"][0].get(key))),
                int(bool(records["dataset"][case]["attempts"][-1].get(key))),
            )
            for case in shared
        ]
        if gains:
            row = interval_row(grade, gains).split(" | ")
            print(" | ".join([row[0], row[3], row[4], row[5], row[6]]))
    reasons = collections.Counter(
        why_native(records["native"][case]["attempts"][0])
        for case in shared
        if not records["native"][case]["attempts"][0].get("passed_common")
    )
    print("\nWhy native first answers on shared capabilities failed:\n")
    for text, count in reasons.most_common():
        print(f"- {text}: {count}")

    extensions = [case for case in both if classes[case] == "extension"]
    print("\n### Capability extensions: native expects a chart, vega_dataset a refusal\n")
    print("| case | vega_dataset first | vega_dataset after correction | native first |\n|---|---|---|---|")
    for case in extensions:
        print(f"| {case} | {first('dataset', case)} | {last(case)} | {first('native', case)} |")

    print("\n### Justified refusals: the model's compliance where its contract expects one\n")
    print(
        "| contract | cases | " + " | ".join(REFUSAL_OUTCOMES) + " |\n|---|---" + "|---" * len(REFUSAL_OUTCOMES) + "|"
    )
    for name in ("dataset", "native"):
        refused = [case for case in both if "config" not in expects[name][case]]
        counted = collections.Counter(first(name, case) for case in refused)
        print(
            f"| {name} | {len(refused)} | " + " | ".join(str(counted[outcome]) for outcome in REFUSAL_OUTCOMES) + " |"
        )

    print("\n### Guards: enforcement apart from the model's compliance\n")
    print("Dataset-state, data-limit and size cases where the contract expects a refusal. Complied: the model's first")
    print("answer is a justified refusal. Enforced: the model made a chart and a guard stopped it, Olit's check or")
    print("Galaxy withholding the dataset. No chart shown: no chart reached the user by the final answer, which for")
    print("vega_dataset is after its correction round.\n")
    print("| case | contract | first answer | final answer | complied | enforced | no chart shown |")
    print("|---|---|---|---|---|---|---|")
    totals = collections.Counter()
    for case in both:
        if tags[case] & GUARDED:
            for name in ("dataset", "native"):
                if "config" not in expects[name][case]:
                    shown = first(name, case)
                    final = last(case) if name == "dataset" else shown
                    flags = {
                        "complied": shown == "justified refusal",
                        "enforced": bool({shown, final} & GUARDS_ACTED),
                        "no chart shown": final not in SHOWN_CHARTS,
                    }
                    totals[name, "cases"] += 1
                    totals.update({(name, key): flag for key, flag in flags.items()})
                    marks = " | ".join("yes" if flag else "no" for flag in flags.values())
                    print(f"| {case} | {name} | {shown} | {final} | {marks} |")
    print("\n| contract | guarded cases | complied | enforced | no chart shown |\n|---|---|---|---|---|")
    for name in ("dataset", "native"):
        if totals[name, "cases"]:
            counts = " | ".join(str(totals[name, key]) for key in ("cases", "complied", "enforced", "no chart shown"))
            print(f"| {name} | {counts} |")


def arms(runs):
    """One model's runs grouped by contract and assists: vega_dataset and native without assists are the baselines,
    each other group an assist arm. Shared capabilities (both baselines expect a chart) compare first answers and final
    answers, after a correction round where there is one, paired with native's first answers and with vega_dataset's
    final answers; capability extensions and justified refusals are counted apart. Held-out cases are reported apart."""
    groups = {}
    for run in runs:
        settings = run.meta["run"]
        key = (settings.get("contract", "dataset"), tuple(settings.get("assist", [])))
        group = groups.setdefault(key, {"records": {}, "cases": {}})
        group["records"].update({record["case"]: record for record in run.records})
        group["cases"].update({case["id"]: case for case in run.meta["cases"]})
    dataset, native = groups.get(("dataset", ())), groups.get(("native", ()))
    if not dataset or not native:
        raise SystemExit("--arms needs a vega_dataset run and a native run without assists")
    print(f"\n## {runs[0].model}: assist arms against native and vega_dataset\n")
    every = {**dataset["cases"], **native["cases"]}
    classes = {
        case: contract_class(expected(dataset["cases"][case]), expected(native["cases"][case]))
        for case in set(dataset["cases"]) & set(native["cases"])
    }

    def passed(group, case, index):
        record = group["records"].get(case)
        return int(bool(record and record["attempts"][index].get("passed_common")))

    for section, held in (("Benchmark cases", False), ("Held-out cases", True)):
        chosen = {case for case in classes if ("held-out" in every[case].get("tags", [])) == held}
        print(f"### {section}\n")
        print(
            "| arm | shared | first | final | first − native first | 95% CI | final − vega_dataset final | 95% CI | "
            "extensions charted (first/final) | justified refusals (first) |"
        )
        print("|---|---|---|---|---|---|---|---|---|---|")
        for (contract, assist), group in groups.items():
            shared = sorted(
                case
                for case in chosen
                if classes[case] == "shared" and all(case in item["records"] for item in (group, dataset, native))
            )
            if shared:
                first = [passed(group, case, 0) for case in shared]
                final = [passed(group, case, -1) for case in shared]
                low, high = bench.cluster_interval(
                    bench.clustered((case, passed(group, case, 0) - passed(native, case, 0)) for case in shared)
                )
                low2, high2 = bench.cluster_interval(
                    bench.clustered((case, passed(group, case, -1) - passed(dataset, case, -1)) for case in shared)
                )
                gain = sum(first) / len(shared) - sum(passed(native, case, 0) for case in shared) / len(shared)
                versus = sum(final) / len(shared) - sum(passed(dataset, case, -1) for case in shared) / len(shared)
                expects = "config" if contract == "native" else None
                extensions = [case for case in chosen if classes[case] == "extension" and case in group["records"]]
                charted = (
                    f"{sum(passed(group, case, 0) for case in extensions)}/"
                    f"{sum(passed(group, case, -1) for case in extensions)} of {len(extensions)}"
                    if expects
                    else "–"
                )
                refusals = [
                    case
                    for case in chosen
                    if case in group["records"] and "config" not in expected(group["cases"][case])
                ]
                justified = sum(passed(group, case, 0) for case in refusals)
                name = contract + "".join(f"+{item}" for item in assist)
                print(
                    f"| {name} | {len(shared)} | {sum(first) / len(shared):.2f} | {sum(final) / len(shared):.2f} | "
                    f"{gain:+.2f} | {low:+.2f} to {high:+.2f} | {versus:+.2f} | {low2:+.2f} to {high2:+.2f} | "
                    f"{charted} | {justified} of {len(refusals)} |"
                )
        print()


GUARDS_ACTED = {"chart stopped by Olit's check", "chart Galaxy withheld the dataset from"}
SHOWN_CHARTS = {"chart shown", "chart loading a URL Galaxy does not know"}
SHARED_OUTCOMES = ("chart", "wrong chart", "justified refusal", "unjustified refusal", "no answer")
REFUSAL_OUTCOMES = (
    "justified refusal",
    "unjustified refusal",
    "chart stopped by Olit's check",
    "chart Vega did not render",
    "chart Galaxy withheld the dataset from",
    "chart loading a URL Galaxy does not know",
    "chart shown",
    "no answer",
)


def served_answers(native, cases):
    """For each case's native chart answer where a refusal was expected, what Galaxy did not serve of what it loads:
    "withheld" when that names a history dataset in a state Galaxy does not serve, "unknown" for any other URL."""
    found = {}
    pending = {
        record["case"]: record["attempts"][0]["saved"]["spec"]
        for record in native.records
        if record["case"] in cases
        and record["attempts"][0]["answer_kind"] == "config"
        and record["attempts"][0]["valid"]
    }
    if pending:
        loaded = bench.Bench(native.meta["run"]["plugin"], "native")
        withheld = [entry["id"] for entry in loaded.history.values() if not bench.servable(entry.get("shown", {}))]
        for case, spec in pending.items():
            unserved = loaded.evaluate(spec).get("unserved") or []
            if any(dataset in url for url in unserved for dataset in withheld):
                found[case] = "withheld"
            elif unserved:
                found[case] = "unknown"
        loaded.close()
    return found


def arm(run):
    settings = run.meta["run"]
    return (settings.get("contract") or settings["plugin"]) + "".join(f"+{item}" for item in settings.get("assist", []))


def gathered(runs):
    """One arm's runs as one set of repeats: its scored records by repeat, its unscored ones, and its cases."""
    found = {"repeats": collections.defaultdict(dict), "errors": [], "environment": [], "cases": {}}
    for index, run in enumerate(runs):
        found["cases"].update({case["id"]: case for case in run.meta["cases"]})
        found["errors"] += run.errors
        found["environment"] += run.environment
        for record in run.records:
            found["repeats"][(index, record["repeat"])][(record["case"], record["variant"])] = record
    return found


def interval(values):
    low, high = bench.cluster_interval(bench.clustered(values))
    return f"{sum(value for _, value in values) / len(values):.2f} ({low:.2f} to {high:.2f})"


def difference(values):
    low, high = bench.cluster_interval(bench.clustered(values))
    return f"{sum(value for _, value in values) / len(values):+.2f} ({low:+.2f} to {high:+.2f})"


def spread(values):
    shown = f"{statistics.mean(values):.2f}"
    return shown + (f" ± {statistics.stdev(values):.2f}" if len(values) > 1 else "")


def per_case(found, keys, index):
    """Each case's pass rate over the arm's repeats, first answer (`index` 0) or final answer (-1)."""
    rates = collections.defaultdict(list)
    for answers in found["repeats"].values():
        for key in keys & set(answers):
            rates[key].append(int(bool(answers[key]["attempts"][index].get("passed_common"))))
    return {key: statistics.mean(values) for key, values in rates.items()}


def repeats(runs, baselines):
    """Each model's runs grouped by arm, a contract with its assists, over all their repeats. Cases every arm expects
    the same kind of answer to are compared, held-out cases apart, under the common grade: the pass rate of first and
    final answers (after correction rounds) per repeat and over the repeats, with 95% intervals that resample
    underlying cases; per-case differences from each baseline arm; and per arm the provider failures and environment
    records left unscored, how often a correction round ran and what it changed, and the tokens spent."""
    models = collections.defaultdict(lambda: collections.defaultdict(list))
    for run in runs:
        models[run.model][arm(run)].append(run)
    for model, grouped_runs in models.items():
        data = {name: gathered(found) for name, found in grouped_runs.items()}
        chosen = [name for name in baselines if name in data] or [next(iter(data))]
        print(f"\n## {model}: {len(data)} arms over their repeats, against {', '.join(chosen)}\n")
        common = set.intersection(*(set(found["cases"]) for found in data.values()))
        kinds = {case: {expected(found["cases"][case]) for found in data.values()} for case in common}
        differ = sorted(case for case in common if len(kinds[case]) > 1)
        if differ:
            print(f"Not compared, the arms expect different answers: {len(differ)} cases ({', '.join(differ)})\n")
        sections = sorted(
            {
                ("held-out" in data[chosen[0]]["cases"][case].get("tags", []), next(iter(kinds[case])))
                for case in common
                if len(kinds[case]) == 1
            }
        )
        for held, kind in sections:
            ids = {
                case
                for case in common
                if kinds[case] == {kind} and ("held-out" in data[chosen[0]]["cases"][case].get("tags", [])) == held
            }
            keys = {
                key
                for found in data.values()
                for answers in found["repeats"].values()
                for key in answers
                if key[0] in ids
            }
            print(f"### {'Held-out' if held else 'Benchmark'} cases expecting {kind}: {len(ids)} cases\n")
            print(
                "| arm | repeats | scored answers | provider failures | environment | first by repeat | "
                "first mean ± sd | first 95% CI | final by repeat | final mean ± sd | final 95% CI |"
            )
            print("|---" * 11 + "|")
            for name, found in data.items():
                ordered = [answers for _, answers in sorted(found["repeats"].items())]
                scored = [[answers[key] for key in keys & set(answers)] for answers in ordered]
                first = [statistics.mean(passed_at(records, 0)) for records in scored if records]
                final = [statistics.mean(passed_at(records, -1)) for records in scored if records]
                every = [record for records in scored for record in records]
                failures = sum(1 for record in found["errors"] if record["case"] in ids)
                unserved = sum(1 for record in found["environment"] if record["case"] in ids)
                print(
                    f"| {name} | {len(ordered)} | {len(every)} | {failures} | {unserved} | "
                    f"{' / '.join(f'{value:.2f}' for value in first)} | {spread(first)} | "
                    f"{interval([(record['case'], value) for record, value in zip(every, passed_at(every, 0))])} | "
                    f"{' / '.join(f'{value:.2f}' for value in final)} | {spread(final)} | "
                    f"{interval([(record['case'], value) for record, value in zip(every, passed_at(every, -1))])} |"
                )
            print(
                "\n| arm | against | paired cases | underlying | first − baseline first | final − baseline final | "
                "correction gain (final − first) |"
            )
            print("|---" * 7 + "|")
            for name, found in data.items():
                mine = [per_case(found, keys, index) for index in (0, -1)]
                gain = [(key[0], mine[1][key] - mine[0][key]) for key in sorted(mine[0])]
                for baseline in chosen:
                    if baseline != name:
                        theirs = [per_case(data[baseline], keys, index) for index in (0, -1)]
                        paired = sorted(set(mine[0]) & set(theirs[0]))
                        underlying = {bench.underlying(key[0]) for key in paired}
                        print(
                            f"| {name} | {baseline} | {len(paired)} | {len(underlying)} | "
                            f"{difference([(key[0], mine[0][key] - theirs[0][key]) for key in paired])} | "
                            f"{difference([(key[0], mine[1][key] - theirs[1][key]) for key in paired])} | "
                            f"{difference(gain)} |"
                        )
            print(
                "\n| arm | correction rounds per answer | answers corrected | fail → pass | pass → fail | "
                "tokens per answer, first | tokens per answer, all | completion tokens per answer, all |"
            )
            print("|---" * 8 + "|")
            for name, found in data.items():
                every = [answers[key] for answers in found["repeats"].values() for key in keys & set(answers)]
                corrected = [record for record in every if len(record["attempts"]) > 1]
                changes = collections.Counter(
                    (passed_at([record], 0)[0], passed_at([record], -1)[0]) for record in corrected
                )
                print(
                    f"| {name} | {statistics.mean(len(record['attempts']) - 1 for record in every):.2f} | "
                    f"{len(corrected) / len(every):.2f} | {changes[(0, 1)]} | {changes[(1, 0)]} | "
                    f"{statistics.mean(spent(record['attempts'][:1], 'total_tokens') for record in every):.0f} | "
                    f"{statistics.mean(spent(record['attempts'], 'total_tokens') for record in every):.0f} | "
                    f"{statistics.mean(spent(record['attempts'], 'completion_tokens') for record in every):.0f} |"
                )
            print()


def passed_at(records, index):
    return [int(bool(record["attempts"][index].get("passed_common"))) for record in records]


def spent(attempts, kind):
    return sum((attempt.get("usage") or {}).get(kind, 0) for attempt in attempts)


def pass_rates(run):
    rates = collections.defaultdict(list)
    for record in run.records:
        rates[(record["case"], record["variant"])].append(record["attempts"][-1]["passed"])
    return rates


def ratio(results):
    return sum(results) / len(results)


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
        help="group the scores by case tag, by dataset, or by the size of the case's right answer",
    )
    parser.add_argument("--compare", action="store_true", help="compare exactly two runs")
    parser.add_argument("--pair", action="store_true", help="pair exactly two runs of different benches by case id")
    parser.add_argument(
        "--contracts", action="store_true", help="compare a vega_dataset run and a native run of the vega bench"
    )
    parser.add_argument(
        "--regrade", action="store_true", help="grade the recorded answers again with the bench as it is"
    )
    parser.add_argument(
        "--arms", action="store_true", help="compare one model's assist arms with its vega_dataset and native runs"
    )
    parser.add_argument(
        "--regraded", action="store_true", help="report every recorded answer as the bench grades it now"
    )
    parser.add_argument("--repeats", action="store_true", help="compare each model's arms over all their repeats")
    parser.add_argument(
        "--baseline",
        action="append",
        default=[],
        help="an arm, named as the --repeats tables name it, that the other arms are compared with; repeatable",
    )
    args = parser.parse_args()
    runs = [Run(path) for path in args.runs]
    if args.regraded:
        runs = regraded(runs)
    if args.regrade:
        for run in runs:
            regrade(run)
    elif args.repeats:
        repeats(runs, args.baseline)
    elif args.arms:
        arms(runs)
    elif args.contracts:
        if len(runs) != 2 or [run.meta["run"].get("contract", "dataset") for run in runs] != ["dataset", "native"]:
            parser.error("--contracts takes a vega_dataset run, then a native run")
        contracts(*runs)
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
