"""The report's tables over saved runs, read without a model or an Olit checkout."""

import gzip
import json

from bench import report

CASES = [
    {"id": "penguins-scatter-bills", "dataset": "penguins"},
    {"id": "stations-riders", "dataset": "stations"},
]


def attempt(passed):
    return {
        "answer_kind": "config",
        "valid": True,
        "intent": passed,
        "passed": passed,
        "passed_common": passed,
        "unrequested": [],
        "seconds": 1,
        "usage": {"total_tokens": 10},
        "outcome": "correct chart" if passed else "unsuccessful answer",
    }


def saved(folder, name, passed):
    meta = {
        "model": {"id": "model"},
        "run": {"plugin": "vega", "repeat": 1, "variants": ["full"]},
        "versions": {"bench": {"commit": name}},
        "visualizations": {},
        "prompt": {"system": "", "contexts": {}, "system_messages": {}},
        "datasets": {key: {"sha256": key} for key in ("penguins", "stations")},
        "grading": {"metadata": {}, "guards": []},
        "cases": CASES,
    }
    lines = [{"meta": meta}] + [
        {"case": case["id"], "variant": "full", "repeat": 0, "environment": [], "attempts": [attempt(passed)]}
        for case in CASES
    ]
    path = folder / f"{name}.jsonl.gz"
    with gzip.open(path, "wt") as handle:
        handle.write("\n".join(json.dumps(line) for line in lines))
    return report.Run(path)


def test_compare_pairs_cases_over_all_scenarios_and_over_the_supported_ones(tmp_path, capsys):
    report.compare(saved(tmp_path, "before", False), saved(tmp_path, "after", True))
    shown = capsys.readouterr().out
    assert "| full | all | 2 | +1.00 |" in shown
    assert "| full | supported | 1 | +1.00 |" in shown
