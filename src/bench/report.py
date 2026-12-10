#!/usr/bin/env python3
"""Tables for config benchmark runs, read from their records or snapshots without calling a model.

Usage:
    python3 src/bench/report.py artifacts/bench/<run>.jsonl.gz [...]
    python3 src/bench/report.py --by dataset artifacts/bench/<run>.jsonl.gz
    python3 src/bench/report.py --compare <a>.jsonl.gz <b>.jsonl.gz
    python3 src/bench/report.py --regrade artifacts/bench/<run>.jsonl.gz
    python3 src/bench/report.py --pair <plotly>.jsonl.gz <vega>.jsonl.gz
    python3 src/bench/report.py --contracts <vega>.jsonl.gz <vega-native>.jsonl.gz
"""

import argparse
import collections
import gzip
import hashlib
import json
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from bench import run as bench
from bench.grading import ADJUSTMENTS, REFUSALS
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
    for row in bench.summarize(records, run.repeat):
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
    show_basis(run.name, bench.basis(run.meta["run"]["tool"], run.meta["cases"]))
    unserved = sorted({request for record in run.environment for request in record["environment"]})
    if unserved:
        print("\nNot scored, the bench's Galaxy did not serve: " + ", ".join(f"`{request}`" for request in unserved))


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
            parts.append("plots " + (f"nothing: {plotted['error'][:60]}" if plotted.get("error") else "other data"))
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
    print("| variant | cases | difference | 95% CI over cases |\n|---|---|---|---|")
    for variant in bench.VARIANTS:
        both = [case for case in same if (case, variant) in rates_a and (case, variant) in rates_b]
        if both:
            differences = [ratio(rates_b[case, variant]) - ratio(rates_a[case, variant]) for case in both]
            low, high = bench.bootstrap(differences)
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


def regrade(run):
    """The run's final answers graded again with the bench as it is now, and each verdict that changes."""
    loaded = bench.Bench(run.meta["run"]["plugin"], run.meta["run"].get("contract", "dataset"))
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
                    now and verdict(now),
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


CLASSES = {
    "shared": "shared capabilities",
    "native-only": "native only",
    "guards": "guards",
    "size-boundary": "size boundary",
}
KINDS = ("charted", "refused", "failed")


def contract_class(case):
    """A case's class in the contract comparison: guards are the dataset-state and data-limit cases."""
    tags = set(case.get("tags", []))
    if "native-only" in tags or "size-boundary" in tags:
        found = next(tag for tag in ("native-only", "size-boundary") if tag in tags)
    elif tags & {"dataset-state", "data-limit"}:
        found = "guards"
    else:
        found = "shared"
    return found


def kind(attempt):
    """How an attempt fared under the common grade: a chart, a justified refusal, or a failure."""
    if attempt.get("passed_common"):
        shown = "charted" if attempt["answer_kind"] == "config" else "refused"
    else:
        shown = "failed"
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
    elif plotted and plotted.get("reference") is None:
        text = "plots other data" + (", drawn otherwise once parsed" if plotted.get("parse_dependent") else "")
    else:
        text = "misses a presentation check or changes one unasked"
    return text


def contracts(dataset, native):
    """A vega_dataset run and a native run on the same cases: first answers under the common grade by class, with
    charts and justified refusals apart, the paired difference, and apart from it what vega_dataset's correction
    round adds."""
    print(f"\n## {dataset.name} (vega_dataset) and {native.name} (native)\n")
    cases = {case["id"]: case for case in dataset.meta["cases"]}
    expects = {run.name: {case["id"]: expected(case) for case in run.meta["cases"]} for run in (dataset, native)}
    first = {run.name: collections.defaultdict(list) for run in (dataset, native)}
    final = collections.defaultdict(list)
    for run in (dataset, native):
        for record in run.records:
            first[run.name][record["case"]].append(kind(record["attempts"][0]))
            if run is dataset:
                final[record["case"]].append(kind(record["attempts"][-1]))
    both = sorted(set(first[dataset.name]) & set(first[native.name]))
    print(
        "| class | cases | " + " | ".join(f"{name} {kind}@1" for name in ("dataset", "native") for kind in KINDS) + " |"
    )
    print("|---" * (2 + 2 * len(KINDS)) + "|")
    for key, label in CLASSES.items():
        ids = [case for case in both if contract_class(cases[case]) == key]
        if ids:
            counts = [
                str(sum(first[run.name][case].count(kind) for case in ids))
                for run in (dataset, native)
                for kind in KINDS
            ]
            print(f"| {label} | {len(ids)} | " + " | ".join(counts) + " |")
    print("\n### First answers, native minus vega_dataset, paired by case\n")
    print("| class | cases | dataset common@1 | native common@1 | difference | 95% CI over cases |")
    print("|---|---|---|---|---|---|")
    for key, label in [*CLASSES.items(), ("all", "all")]:
        ids = [case for case in both if key == "all" or contract_class(cases[case]) == key]
        if ids:
            rates = [
                [ratio([kind != "failed" for kind in first[run.name][case]]) for case in ids]
                for run in (dataset, native)
            ]
            differences = [mine - theirs for theirs, mine in zip(*rates)]
            low, high = bench.bootstrap(differences)
            shown = " | ".join(f"{sum(values) / len(values):.2f}" for values in rates)
            print(
                f"| {label} | {len(ids)} | {shown} | {sum(differences) / len(ids):+.2f} | {low:+.2f} to {high:+.2f} |"
            )
    print("\n### What vega_dataset's correction round adds\n")
    rows = bench.summarize(dataset.records, dataset.repeat)
    row = next(row for row in rows if row["runs"])
    print("| grade | first answer | after correction |\n|---|---|---|")
    print(f"| common | {row['common@1']:.2f} | {row['common']:.2f} |")
    print(f"| strict | {row['pass@1']:.2f} | {row['pass']:.2f} |")
    print("\n### Why native first answers failed\n")
    reasons = collections.Counter(
        why_native(record["attempts"][0]) for record in native.records if kind(record["attempts"][0]) == "failed"
    )
    for text, count in reasons.most_common():
        print(f"- {text}: {count}")
    print("\n| case | class | dataset expects | dataset first | dataset final | native expects | native |")
    print("|---|---|---|---|---|---|---|")
    for case in both:
        cells = [
            expects[dataset.name][case],
            ", ".join(f"{kind} {count}" for kind, count in collections.Counter(first[dataset.name][case]).items()),
            ", ".join(f"{kind} {count}" for kind, count in collections.Counter(final[case]).items()),
            expects[native.name][case],
            ", ".join(f"{kind} {count}" for kind, count in collections.Counter(first[native.name][case]).items()),
        ]
        print(f"| {case} | {CLASSES[contract_class(cases[case])]} | " + " | ".join(cells) + " |")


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
    args = parser.parse_args()
    runs = [Run(path) for path in args.runs]
    if args.regrade:
        for run in runs:
            regrade(run)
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
