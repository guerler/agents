#!/usr/bin/env python3
"""Tables for config benchmark runs, read from their records or snapshots without calling a model.

Usage:
    python3 src/configbench_report.py artifacts/configbench/<run>.jsonl.gz [...]
    python3 src/configbench_report.py --by dataset artifacts/configbench/<run>.jsonl.gz
    python3 src/configbench_report.py --compare artifacts/configbench/<a>.jsonl.gz artifacts/configbench/<b>.jsonl.gz

Without options: scores per help variant, then passing runs per case. --by groups the scores by a
case tag or by dataset. --compare sets two runs side by side on the cases whose definitions match,
and lists what changed between them: inputs, versions, settings and case definitions.

Snapshots in format 2 carry their case definitions; earlier ones name cases only by id, so a
comparison with one of them matches cases by id and says so. Runs graded by different grading
versions are not comparable; regrade the earlier one (configbench.py --regrade) to compare them.
A measure a run's grading did not take shows as a dash.
"""

import argparse
import collections
import gzip
import hashlib
import json
import pathlib

import configbench
from lib.config_grading import REFUSALS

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
DEFINITION = ("dataset", "request", "expect", "assert", "intent", "refusal", "waive")


class Run:
    """One run, from a record or its gzipped snapshot, in either format."""

    def __init__(self, path):
        self.path = pathlib.Path(path)
        opener = gzip.open if self.path.suffix == ".gz" else open
        with opener(self.path, "rt") as handle:
            lines = [json.loads(line) for line in handle if line.strip()]
        self.meta = lines[0]["meta"]
        self.records = [line for line in lines[1:] if "case" in line]
        self.summary = next((line for line in lines[1:] if "summary" in line), None)
        self.format = self.meta.get("format", 1)

    @property
    def name(self):
        return self.path.name.split(".jsonl")[0]

    @property
    def model(self):
        model = self.meta["model"]
        return model["id"] if isinstance(model, dict) else model

    @property
    def repeat(self):
        return self.meta["run"]["repeat"] if self.format >= 2 else self.meta["repeat"]

    @property
    def variants(self):
        return self.meta["run"]["variants"] if self.format >= 2 else self.meta["variants"]

    @property
    def grading(self):
        return (self.meta.get("grading") or {}).get("version", 1)

    @property
    def plugin_commit(self):
        return self.meta["versions"]["plugin"]["commit"] if self.format >= 2 else self.meta.get("plugin_commit")

    @property
    def definitions(self):
        """Each case's definition as run, with its dataset's hash; None for a record that kept no inputs."""
        if self.format < 2:
            return None
        datasets, grading = self.meta["datasets"], self.meta["grading"]
        return {
            case["id"]: {
                **{key: case.get(key) for key in DEFINITION},
                "dataset_sha256": datasets[case["dataset"]]["sha256"],
                "dataset_metadata": grading["metadata"].get(case["dataset"]),
                "dataset_options": grading["options"].get(case["dataset"]),
                "tags": case.get("tags", []),
            }
            for case in self.meta["cases"]
        }

    def dataset_of(self, case_id):
        definitions = self.definitions
        return definitions[case_id]["dataset"] if definitions else case_id.split("-")[0]

    def inputs(self):
        """What the run read, for a comparison: versions, settings and digests of the larger inputs.
        A format 1 record names fewer of them, under other keys, mapped here to the same names."""
        meta = self.meta
        if self.format < 2:
            return {
                "versions.plugin.commit": meta.get("plugin_commit"),
                "versions.olit.commit": meta.get("olit_commit"),
                "versions.galaxy_charts": meta.get("galaxy_charts"),
                "versions.kepler_gl": meta.get("kepler_gl"),
                "model.id": meta.get("model"),
                "run.repeat": meta.get("repeat"),
                "run.variants": meta.get("variants"),
            }
        flat = {}
        for key, value in meta["versions"].items():
            if isinstance(value, dict):
                flat.update({f"versions.{key}.{part}": item for part, item in value.items()})
            else:
                flat[f"versions.{key}"] = value
        flat.update({f"run.{key}": value for key, value in meta["run"].items()})
        flat.update({f"model.{key}": value for key, value in meta["model"].items()})
        flat["plugin.xml"] = digest(meta["plugin"]["xml"])
        prompt = meta.get("prompt") or {}
        if prompt:
            flat["prompt.system"] = digest(prompt["system"])
        for variant, details in prompt.get("visualization", {}).items():
            flat[f"prompt.visualization.{variant}"] = digest(json.dumps(details, sort_keys=True))
        for reference, text in prompt.get("system_messages", {}).items():
            flat[f"prompt.system_messages.{reference}"] = digest(text)
        flat["grading.version"] = self.grading
        if "guards" in meta["grading"]:
            flat["grading.guards"] = digest(json.dumps(meta["grading"]["guards"], sort_keys=True))
        if "regraded" in meta:
            flat["regraded.from"] = meta["regraded"]["from"]
        return flat


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()[:12]


def cell(row, column):
    value = row.get(column)
    if value is None:
        text = "–"
    elif column == "tokens":
        text = f"{value:.0f}"
    else:
        text = f"{value:.2f}"
    return text


def refusals(row):
    counts = row.get("refusals") or {}
    return "/".join(str(counts.get(kind, 0)) for kind in REFUSALS) if "justified" in counts else "–"


def scores(run, records=None, title=None):
    records = run.records if records is None else records
    print(
        f"\n### {title or run.model} ({run.name}, plugin {run.plugin_commit}, x{run.repeat}, grading {run.grading})\n"
    )
    print("| variant | runs | " + " | ".join(COLUMNS) + " | pass 95% CI | refusals j/u/i |")
    print("|---" * (len(COLUMNS) + 4) + "|")
    for row in configbench.summarize(records, run.repeat):
        cells = [cell(row, column) for column in COLUMNS]
        low, high = row["pass_95ci"]
        print(
            f"| {row['variant']} | {row['runs']} | "
            + " | ".join(cells)
            + f" | {low:.2f}–{high:.2f} | {refusals(row)} |"
        )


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
        cells = [f"{sum(table[case].get(v, []))}/{len(table[case].get(v, []))}" for v in variants]
        why = "; ".join(f"{text} ×{count}" for text, count in reasons[(case, "full")].most_common(2))
        print(f"| {case} | " + " | ".join(cells) + f" | {why} |")


def reason(attempt):
    if attempt["answer_kind"] == "invalid_json":
        text = "no JSON"
    elif attempt["answer_kind"] == "unable":
        refusal = f"{attempt['refusal']} refusal" if attempt.get("refusal") else "declined"
        text = f"{refusal}: " + str(attempt["answer"].get("unable", ""))[:60]
    elif not attempt.get("valid"):
        text = "invalid: " + ", ".join(f"{issue['code']} {issue['path']}" for issue in attempt["issues"][:2])
    elif "checks" in attempt:
        missed = [item["why"] for item in attempt["checks"] if not item["ok"]]
        changed = [item["id"] for item in attempt["unrequested"] if item["severity"] == "material"]
        broken = [item["code"] for item in attempt["problems"] if item["severity"] == "material"]
        parts = [
            "missed " + ", ".join(missed) if missed else "",
            "unrequested " + ", ".join(changed) if changed else "",
            "incorrect " + ", ".join(broken) if broken else "",
        ]
        text = "; ".join(part for part in parts if part) or "configured a request that needed a refusal"
    elif not attempt.get("assertions"):
        text = "configured an impossible request"
    else:
        failed = [str(index) for index, ok in enumerate(attempt["assertions"]) if not ok]
        warning = f"; {attempt['warnings'][0][:50]}" if attempt.get("warnings") else ""
        text = "assertions " + ",".join(failed) + warning
    return text


def grouped(run, by):
    groups = collections.defaultdict(list)
    for record in run.records:
        keys = (record.get("tags") or ["untagged"]) if by == "tag" else [run.dataset_of(record["case"])]
        for key in keys:
            groups[key].append(record)
    for key in sorted(groups):
        scores(run, groups[key], title=f"{run.model}, {by} {key}")


def compare(a, b):
    print(f"\n## {a.name} against {b.name}\n")
    if a.grading != b.grading:
        print(
            f"**Graded differently** (grading {a.grading} and {b.grading}): the scores below are not comparable. "
            "Regrade the earlier run with `configbench.py --regrade` and compare that.\n"
        )
    shared = sorted({r["case"] for r in a.records} & {r["case"] for r in b.records})
    only_a = sorted({r["case"] for r in a.records} - set(shared))
    only_b = sorted({r["case"] for r in b.records} - set(shared))
    definitions_a, definitions_b = a.definitions, b.definitions
    changed = {}
    if definitions_a is None or definitions_b is None:
        legacy = [run.name for run in (a, b) if run.definitions is None]
        print(f"**Case definitions unknown for {', '.join(legacy)}** (format 1): cases are matched by id only.\n")
        same = shared
    else:
        for case in shared:
            fields = [key for key in definitions_a[case] if definitions_a[case][key] != definitions_b[case].get(key)]
            if any(field != "tags" for field in fields):
                changed[case] = fields
        same = [case for case in shared if case not in changed]

    inputs_a, inputs_b = a.inputs(), b.inputs()
    # A format 1 record names few inputs; compare only what both runs recorded.
    keys = set(inputs_a) & set(inputs_b) if 1 in (a.format, b.format) else set(inputs_a) | set(inputs_b)
    differing = [key for key in sorted(keys) if inputs_a.get(key) != inputs_b.get(key)]
    print("### What differs between the runs\n")
    print("| input | " + a.name + " | " + b.name + " |\n|---|---|---|")
    for key in differing:
        print(f"| {key} | {short(inputs_a.get(key))} | {short(inputs_b.get(key))} |")
    if a.format != b.format:
        print(f"| format | {a.format} | {b.format} |")

    print(f"\n### Scores on the {len(same)} cases both ran with the same definition\n")
    print("| variant | run | runs | pass | pass 95% CI | intent | correct | pass^k | valid@1 | corrections | tokens |")
    print("|---|---|---|---|---|---|---|---|---|---|---|")
    rows_a = {
        row["variant"]: row for row in configbench.summarize([r for r in a.records if r["case"] in same], a.repeat)
    }
    rows_b = {
        row["variant"]: row for row in configbench.summarize([r for r in b.records if r["case"] in same], b.repeat)
    }
    for variant in configbench.VARIANTS:
        for run, rows in ((a, rows_a), (b, rows_b)):
            row = rows.get(variant)
            if row:
                low, high = row["pass_95ci"]
                measures = ("intent", "correct", "pass^k", "valid@1", "corrections", "tokens")
                print(
                    f"| {variant} | {run.name} | {row['runs']} | {cell(row, 'pass')} | {low:.2f}–{high:.2f} | "
                    + " | ".join(cell(row, measure) for measure in measures)
                    + " |"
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
