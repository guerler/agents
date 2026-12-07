#!/usr/bin/env python3
"""Tables for one or more config benchmark records: scores per variant, then failures per case.

Usage:
    python3 src/configbench_report.py artifacts/records/configbench/<run>.jsonl [...]
"""

import collections
import json
import pathlib
import sys

import configbench

COLUMNS = ("valid@1", "valid@2", "intent", "pass^k", "render_clean", "corrections", "seconds", "tokens")


def load(path):
    lines = [json.loads(line) for line in pathlib.Path(path).read_text().splitlines() if line.strip()]
    return lines[0]["meta"], lines[1:]


def scores(meta, records):
    print(f"\n### {meta['model']} (plugin {meta['plugin_commit']}, {meta['cases']} cases x {meta['repeat']})\n")
    print("| variant | " + " | ".join(COLUMNS) + " | intent 95% CI |")
    print("|---" * (len(COLUMNS) + 2) + "|")
    for row in configbench.summarize(records, meta["repeat"]):
        cells = [f"{row[column]:.2f}" if column != "tokens" else f"{row[column]:.0f}" for column in COLUMNS]
        low, high = row["intent_95ci"]
        print(f"| {row['variant']} | " + " | ".join(cells) + f" | {low:.2f}–{high:.2f} |")


def failures(meta, records):
    table = collections.defaultdict(dict)
    reasons = collections.defaultdict(collections.Counter)
    for record in records:
        last = record["attempts"][-1]
        key = (record["case"], record["variant"])
        table[record["case"]].setdefault(record["variant"], []).append(last["passed"])
        if not last["passed"]:
            reasons[key][reason(last)] += 1
    variants = [variant for variant in configbench.VARIANTS if variant in meta["variants"]]
    print(f"\n#### Passing runs per case ({meta['model']})\n")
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
        text = "declined: " + str(attempt["answer"].get("unable", ""))[:60]
    elif not attempt.get("valid"):
        text = "invalid: " + ", ".join(f"{issue['code']} {issue['path']}" for issue in attempt["issues"][:2])
    elif not attempt.get("assertions"):
        text = "configured an impossible request"
    else:
        failed = [str(index) for index, ok in enumerate(attempt["assertions"]) if not ok]
        warning = f"; {attempt['warnings'][0][:50]}" if attempt.get("warnings") else ""
        text = "assertions " + ",".join(failed) + warning
    return text


def main():
    for path in sys.argv[1:]:
        meta, records = load(path)
        scores(meta, records)
        failures(meta, records)


if __name__ == "__main__":
    main()
