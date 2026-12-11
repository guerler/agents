"""The report's tables over saved runs, read without a model or an Olit checkout."""

import gzip
import json

from bench import report

CASES = [{"id": "bars"}, {"id": "bars~goal"}, {"id": "lines"}, {"id": "refused", "expect": "unable"}]


def attempt(*passes, tokens=100):
    return [
        {"passed_common": value, "usage": {"total_tokens": tokens, "completion_tokens": tokens // 4}}
        for value in passes
    ]


def saved(folder, name, assist, records):
    meta = {
        "model": {"id": "model"},
        "run": {"plugin": "plots", "contract": "native", "assist": assist, "repeat": 2, "variants": ["full"]},
        "visualizations": {},
        "cases": CASES,
    }
    lines = [{"meta": meta}] + [
        {"case": case, "variant": "full", "repeat": repeat, "environment": [], "attempts": attempts, **extra}
        for case, repeat, attempts, extra in records
    ]
    path = folder / f"{name}.jsonl.gz"
    with gzip.open(path, "wt") as handle:
        handle.write("\n".join(json.dumps(line) for line in lines))
    return report.Run(path)


def test_repeats_reports_each_repeat_its_sample_and_what_corrections_and_failures_cost(tmp_path, capsys):
    baseline = saved(
        tmp_path,
        "baseline",
        [],
        [
            (case, repeat, attempt(case == "bars"), {})
            for case in ("bars", "bars~goal", "lines", "refused")
            for repeat in (0, 1)
        ],
    )
    assisted = saved(
        tmp_path,
        "assisted",
        ["validation"],
        [
            ("bars", 0, attempt(True), {}),
            ("bars~goal", 0, attempt(False, True, tokens=50), {}),
            ("lines", 0, attempt(True), {}),
            ("refused", 0, attempt(True), {}),
            ("bars", 1, attempt(True), {}),
            ("bars~goal", 1, attempt(False), {}),
            ("lines", 1, [], {"error": "HTTPError: HTTP Error 500"}),
            ("refused", 1, attempt(False), {}),
        ],
    )
    report.repeats([baseline, assisted], ["native"])
    shown = capsys.readouterr().out
    config = shown.split("### Benchmark cases expecting config: 3 cases")[1].split("###")[0]
    assert "| native+validation | 2 | 5 | 1 | 0 | 0.67 / 0.50 | 0.58 ± 0.12 |" in config
    assert "| 1.00 / 0.50 | 0.75 ± 0.35 |" in config
    assert "| native | 2 | 6 | 0 | 0 | 0.33 / 0.33 | 0.33 ± 0.00 |" in config
    assert "| native+validation | native | 3 | 2 | +0.33 (+0.00 to +1.00) | +0.50 (+0.25 to +1.00) | +0.17" in config
    assert "| native+validation | 0.20 | 0.20 | 1 | 0 | 90 | 100 | 25 |" in config
    assert "### Benchmark cases expecting unable: 1 cases" in shown
