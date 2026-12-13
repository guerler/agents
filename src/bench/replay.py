#!/usr/bin/env python3
"""Grade a snapshot's recorded answers again, through two operation sets, and report every attempt graded differently.

Each recorded attempt's answer goes through Bench.grade twice: the way the snapshot was graded, with its own contract
and assists (or with the operations given with --base), and with the operations given with --operation in place of
Olit's operation of the same name. No model is called.

Usage:
    OLIT_ROOT=~/orbit/browser python3 src/bench/replay.py artifacts/bench/<snapshot>.jsonl.gz \\
        --operation operations/vega_dataset/native-plain.ts
"""

import argparse
import collections
import gzip
import json
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from bench.run import Bench, operation_entry

FIELDS = ("valid", "intent", "common", "passed", "passed_common", "issues", "refusal", "saved", "checks", "plotted")


def records(snapshot):
    with gzip.open(snapshot, "rt") as lines:
        meta = json.loads(next(lines))["meta"]
        return meta, [run for run in map(json.loads, lines) if "case" in run]


def graded(bench, record):
    case = next(case for case in bench.cases if case["id"] == record["case"])
    return [bench.grade(case, attempt["answer"]) for attempt in record["attempts"] if "answer" in attempt]


def differences(first, second):
    return {key: [first.get(key), second.get(key)] for key in FIELDS if first.get(key) != second.get(key)}


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("snapshot", type=pathlib.Path)
    parser.add_argument("--operation", required=True, help="an operation set's name, or an operation file")
    parser.add_argument("--base", help="an operation set or file to grade against, in place of the snapshot's way")
    parser.add_argument("--show", type=int, default=5, help="how many differing attempts to print")
    args = parser.parse_args()

    meta, runs = records(args.snapshot)
    setup = meta["run"]
    if args.base:
        base = Bench(setup["plugin"], operation=operation_entry(args.base))
    else:
        base = Bench(setup["plugin"], setup.get("contract", "dataset"), tuple(setup.get("assist") or ()))
    other = Bench(setup["plugin"], operation=operation_entry(args.operation))
    try:
        attempts = 0
        differing = []
        passed = [0, 0]
        for record in runs:
            for first, second in zip(graded(base, record), graded(other, record)):
                attempts += 1
                passed[0] += first["passed"]
                passed[1] += second["passed"]
                found = differences(first, second)
                if found:
                    differing.append({"case": record["case"], "repeat": record["repeat"], **found})
        print(f"{attempts} attempts, {len(differing)} graded differently; passed {passed[0]} vs {passed[1]}")
        fields = collections.Counter(key for entry in differing for key in entry if key in FIELDS)
        print("differing fields: " + ", ".join(f"{key} {count}" for key, count in fields.most_common()))
        for entry in differing[: args.show]:
            print(json.dumps(entry)[:1500])
    finally:
        base.close()
        other.close()


if __name__ == "__main__":
    main()
