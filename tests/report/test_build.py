"""A report shows the snapshots its definition names, and a scenario only the runs graded by its newest definition."""

import json

import pytest

from report import build
from scenarios import ingest_run


def scenario(name, runs, digests, failures=()):
    return {"scenario": name, "runs": runs, "digests": digests, "failures": list(failures)}


@pytest.fixture
def snapshots(tmp_path, monkeypatch):
    monkeypatch.setattr(build, "SCENARIO_SNAPSHOTS", tmp_path)

    def write(name, *entries):
        (tmp_path / f"{name}.json").write_text(json.dumps({"scenarios": list(entries)}))

    return write


def test_a_scenario_counts_only_the_runs_of_its_newest_definition(snapshots):
    snapshots("2026-12-17T024430123", scenario("viz-plotly-pie", ["fail", "pass"], ["old", "old"]))
    snapshots("2026-12-17T111900456", scenario("viz-plotly-pie", ["fail", "fail"], ["new", "new"], ["missed"]))
    section = {"snapshots": ["2026-12-17T024430123", "2026-12-17T111900456"]}
    [row] = build.scenario_rows(section, {"viz-plotly-pie": "new"})["rows"]
    assert (row["passed"], row["runs"], row["superseded"], row["verdict"], row["current"]) == (0, 2, 2, "fail", True)
    assert row["failures"] == ["missed"]


def test_best_of_passes_on_one_run_and_all_needs_every_run(snapshots):
    snapshots("a", scenario("vega-glucose", ["fail", "pass", "fail"], ["d", "d", "d"]))
    best = build.scenario_rows({"snapshots": ["a"]}, {})["rows"][0]
    every = build.scenario_rows({"snapshots": ["a"], "aggregate": "all"}, {})["rows"][0]
    assert (best["verdict"], every["verdict"]) == ("pass", "fail")
    assert best["current"] is False


def test_include_and_exclude_select_scenarios_by_pattern(snapshots):
    snapshots("a", *(scenario(name, ["pass"], ["d"]) for name in ("viz-igv-locus", "vega-dot", "forum-split")))
    section = {"snapshots": ["a"], "include": ["viz-*", "vega-*"], "exclude": ["vega-dot"]}
    assert [row["scenario"] for row in build.scenario_rows(section, {})["rows"]] == ["viz-igv-locus"]


def test_a_missing_snapshot_or_aggregate_is_refused(snapshots):
    with pytest.raises(SystemExit):
        build.scenario_rows({"snapshots": ["nowhere"]}, {})
    snapshots("a", scenario("viz-ngl-surface", ["pass"], ["d"]))
    with pytest.raises(SystemExit):
        build.scenario_rows({"snapshots": ["a"], "aggregate": "most"}, {})


def test_a_scenario_is_grouped_by_its_plugin():
    assert [build.family(name) for name in ("viz-kepler-trips", "vega-glucose", "viz")] == ["kepler", "vega", "viz"]


def test_a_snapshot_is_named_by_when_its_run_started():
    assert ingest_run.stamp("2026-12-17T024430123", None) == "2026-12-17T024430123"
    assert ingest_run.stamp("2026-12-17T02-44-30", None)[:17] == "2026-12-17T024430"
    assert len(ingest_run.stamp("2026-12-17T02-44-30", None)) == 20
    assert ingest_run.stamp(None, "2026-10-17")[:17] == "2026-10-17T000000"


def test_an_agent_is_compared_with_olit_over_the_scenarios_both_ran(snapshots, tmp_path):
    snapshots(
        "olit",
        scenario("viz-igv-locus", ["pass", "pass"], ["d", "d"]),
        scenario("viz-ngl-surface", ["pass", "fail"], ["d", "d"]),
    )
    snapshots(
        "minimal",
        scenario("viz-igv-locus", ["fail", "pass"], ["d", "d"]),
        scenario("viz-ngl-surface", ["fail", "fail"], ["d", "d"]),
    )
    for name, agent in (("olit", None), ("minimal", "minimal")):
        loaded = json.loads((tmp_path / f"{name}.json").read_text())
        (tmp_path / f"{name}.json").write_text(json.dumps({**loaded, "model": "js2-gpt-oss-120b", "agent": agent}))
    olit, minimal = build.agents({"sets": [{"baseline": "olit", "runs": ["minimal"]}]})["rows"]
    assert (olit["agent"], olit["pass"], olit["d"], olit["outcomes"]["passed"]) == ("olit", 0.75, None, 3)
    assert (minimal["agent"], minimal["pass"], minimal["paired"]) == ("minimal", 0.25, 2)
    assert minimal["d"][0] == -0.5
