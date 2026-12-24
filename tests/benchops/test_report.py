"""The report's tables over saved runs, read without a model or an Olit checkout."""

import gzip
import json

from benchops import report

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


def saved(folder, name, passed, operation=None):
    meta = {
        "model": {"id": "model"},
        "run": {
            "plugin": "vega",
            "tool": {"name": "vega_dataset"},
            "repeat": 1,
            "variants": ["full"],
            "operation": operation,
        },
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


def test_chart_draws_each_run_and_pairs_an_operation_set_with_production(tmp_path):
    runs = [saved(tmp_path, "production", False), saved(tmp_path, "operation", True, {"name": "native-plain"})]
    page = tmp_path / "chart.html"
    report.chart(runs, page)
    data = json.loads(page.read_text().split("const DATA = ")[1].split(";\nconst ROWS")[0])
    assert [row["config"] for row in data["rows"]] == ["production", "native-plain"]
    assert data["rows"][1]["outcomes"][0] == 1.0
    assert data["outcomes"][0] == "correct chart"
    assert data["differences"] == [
        {"label": "vega · native-plain", "all": [1.0, 1.0, 1.0], "supported": [1.0, 1.0, 1.0]}
    ]
    assert data["help"] == []


def test_a_snapshot_that_recorded_outcome_labels_reads_as_the_outcomes_runs_record_now(tmp_path):
    run = saved(tmp_path, "labelled", True)
    assert {record["attempts"][-1]["outcome"] for record in run.records} == {"correct"}


def test_a_collection_built_otherwise_is_reported_by_what_differs():
    attempt = {
        "environment": [],
        "answer_kind": "config",
        "valid": True,
        "checks": [],
        "unrequested": [],
        "built": {"reference": None, "differences": ["type list, not list:paired"]},
    }
    assert report.reason(attempt) == "builds type list, not list:paired"


def test_a_case_about_a_history_is_defined_by_the_history_listed(tmp_path):
    run = saved(tmp_path, "histories", True)
    run.meta["histories"] = {"reads": {"id": "h", "rows": [{"name": "a_1.fastq.gz"}]}}
    listed = run.subject({"history": "reads"})
    run.meta["histories"]["reads"]["rows"].append({"name": "a_2.fastq.gz"})
    assert set(listed) == {"history"} and run.subject({"history": "reads"}) != listed


def test_a_run_that_did_not_record_its_tool_is_reported_without_a_grading_basis(tmp_path, capsys):
    run = saved(tmp_path, "untooled", True)
    del run.meta["run"]["tool"]
    report.scores(run)
    shown = capsys.readouterr().out
    assert "| full | all | 2 | 1.00 | 1.00–1.00 | 2 | 2 | 1.00 |" in shown
    assert "graded by plotted data" not in shown


def test_a_group_without_supported_cases_reports_no_supported_results(tmp_path, capsys):
    run = saved(tmp_path, "unsupported", True)
    report.scores(run, [record for record in run.records if record["case"] == "stations-riders"])
    shown = capsys.readouterr().out
    assert "| full | all | 1 | 1.00 | 1.00–1.00 | 1 | 1 | 1.00 |" in shown
    assert "| full | supported | 0 | – | – | 0 | 0 | – | – | – | – | – | – | – |" in shown
