#!/usr/bin/env python3
"""Tables for config benchmark runs, read from their records or snapshots without calling a model.

Usage:
    python3 src/configbench_report.py artifacts/configbench/<run>.jsonl.gz [...]
    python3 src/configbench_report.py --by dataset artifacts/configbench/<run>.jsonl.gz
    python3 src/configbench_report.py --compare artifacts/configbench/<a>.jsonl.gz artifacts/configbench/<b>.jsonl.gz
"""

import argparse
import collections
import gzip
import hashlib
import json
import pathlib

import configbench
from lib.config_grading import ADJUSTMENTS, REFUSALS

COLUMNS = (
    "valid@1",
    "valid@2",
    "intent",
    "correct",
    "pass",
    "pass^k",
    "unrequested",
    "corrections",
    "seconds",
    "tokens",
)
DEFINITION = ("dataset", "request", "expect", "intent", "refusal", "waive")


class Run:
    """One run, from its record or its gzipped snapshot."""

    def __init__(self, path):
        self.path = pathlib.Path(path)
        opener = gzip.open if self.path.suffix == ".gz" else open
        with opener(self.path, "rt") as handle:
            lines = [json.loads(line) for line in handle if line.strip()]
        self.meta = lines[0]["meta"]
        self.records = [line for line in lines[1:] if "case" in line]
        self.name = self.path.name.split(".jsonl")[0]
        self.model = self.meta["model"]["id"]
        self.repeat = self.meta["run"]["repeat"]
        self.variants = self.meta["run"]["variants"]
        self.plugin_commit = self.meta["versions"]["plugin"]["commit"]

    def definitions(self):
        """Each case as run, with its dataset's hash, metadata and resolved options."""
        datasets, grading = self.meta["datasets"], self.meta["grading"]
        return {
            case["id"]: {
                **{key: case.get(key) for key in DEFINITION},
                "dataset_sha256": datasets[case["dataset"]]["sha256"],
                "dataset_metadata": grading["metadata"].get(case["dataset"]),
                "dataset_options": grading["options"].get(case["dataset"]),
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
        flat["plugin.xml"] = digest(meta["plugin"]["xml"])
        flat["prompt.system"] = digest(meta["prompt"]["system"])
        for variant, details in meta["prompt"]["visualization"].items():
            flat[f"prompt.visualization.{variant}"] = digest(json.dumps(details, sort_keys=True))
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
    records = run.records if records is None else records
    print(f"\n### {title or run.model} ({run.name}, plugin {run.plugin_commit}, x{run.repeat})\n")
    print("| variant | runs | " + " | ".join(COLUMNS) + " | pass 95% CI | refusals j/u/i | adjustments c/s |")
    print("|---" * (len(COLUMNS) + 5) + "|")
    for row in configbench.summarize(records, run.repeat):
        cells = " | ".join(cell(row, column) for column in COLUMNS)
        low, high = row["pass_95ci"]
        refused = "/".join(str(row["refusals"][kind]) for kind in REFUSALS)
        adjusted = "/".join(str(row["adjustments"][kind]) for kind in ADJUSTMENTS)
        print(f"| {row['variant']} | {row['runs']} | {cells} | {low:.2f}–{high:.2f} | {refused} | {adjusted} |")


def failures(run):
    table = collections.defaultdict(dict)
    reasons = collections.defaultdict(collections.Counter)
    for record in run.records:
        last = record["attempts"][-1]
        table[record["case"]].setdefault(record["variant"], []).append(last["passed"])
        if not last["passed"]:
            reasons[(record["case"], record["variant"])][reason(last)] += 1
    variants = [variant for variant in configbench.VARIANTS if variant in run.variants]
    print(f"\n#### Passing runs per case ({run.model})\n")
    print("| case | " + " | ".join(variants) + " | failures under full help |")
    print("|---" * (len(variants) + 2) + "|")
    for case in sorted(table):
        cells = [fraction(table[case].get(variant, [])) for variant in variants]
        why = "; ".join(f"{text} ×{count}" for text, count in reasons[(case, "full")].most_common(2))
        print(f"| {case} | " + " | ".join(cells) + f" | {why} |")


def reason(attempt):
    if attempt["answer_kind"] == "invalid_json":
        text = "no JSON"
    elif attempt["answer_kind"] == "unable":
        text = f"{attempt['refusal']} refusal: " + str(attempt["answer"].get("unable", ""))[:60]
    elif not attempt["valid"]:
        text = "invalid: " + ", ".join(f"{issue['code']} {issue['path']}" for issue in attempt["issues"][:2])
    else:
        missed = [item["why"] for item in attempt["checks"] if not item["ok"]]
        changed = [item["id"] for item in attempt["unrequested"] if item["severity"] == "material"]
        broken = [item["code"] for item in attempt["problems"] if item["severity"] == "material"]
        parts = [
            "missed " + ", ".join(missed) if missed else "",
            "unrequested " + ", ".join(changed) if changed else "",
            "incorrect " + ", ".join(broken) if broken else "",
        ]
        if attempt.get("adjustment") == "silent":
            parts.append("adjusted silently")
        text = "; ".join(part for part in parts if part) or "configured a request that needed a refusal"
    return text


def grouped(run, by):
    groups = collections.defaultdict(list)
    datasets = {case["id"]: case["dataset"] for case in run.meta["cases"]}
    for record in run.records:
        keys = (record.get("tags") or ["untagged"]) if by == "tag" else [datasets[record["case"]]]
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
    measures = ("intent", "correct", "pass^k", "valid@1", "corrections", "tokens")
    print("| variant | run | runs | pass | pass 95% CI | " + " | ".join(measures) + " |")
    print("|---" * (len(measures) + 5) + "|")
    for variant in configbench.VARIANTS:
        for run in (a, b):
            rows = configbench.summarize([r for r in run.records if r["case"] in same], run.repeat)
            row = next((row for row in rows if row["variant"] == variant), None)
            if row:
                low, high = row["pass_95ci"]
                cells = " | ".join(cell(row, measure) for measure in measures)
                print(
                    f"| {variant} | {run.name} | {row['runs']} | {cell(row, 'pass')} | {low:.2f}–{high:.2f} | {cells} |"
                )

    rates_a, rates_b = pass_rates(a), pass_rates(b)
    moved = [
        (case, variant)
        for case in same
        for variant in configbench.VARIANTS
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
    print("\n### Cases in one run only\n")
    print(f"- {a.name}: {', '.join(only_a) or 'none'}")
    print(f"- {b.name}: {', '.join(only_b) or 'none'}")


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
    parser.add_argument("--by", choices=("tag", "dataset"), help="group the scores by case tag or by dataset")
    parser.add_argument("--compare", action="store_true", help="compare exactly two runs")
    args = parser.parse_args()
    runs = [Run(path) for path in args.runs]
    if args.compare:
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
