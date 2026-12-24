"""A BenchAge set runs Olit and its agents in turn, reruns what the environment stopped and lists its snapshots."""

import json

import pytest

from benchage import run


@pytest.fixture
def repo(tmp_path):
    for name in ("viz-ngl-white-surface", "viz-ngl-white-surface-twice", "vega-layered-spec"):
        (tmp_path / "scenarios" / name).mkdir(parents=True)
        (tmp_path / "scenarios" / name / "scenario.json").write_text("{}")
    (tmp_path / "agents.json").write_text(json.dumps({"minimal": {"session": "minimal/session.ts"}}))
    (tmp_path / "models.json").write_text(json.dumps({"models": [{"id": "js2-gpt-oss-120b"}]}))

    def sets(**entry):
        path = tmp_path / "sets.json"
        path.write_text(json.dumps({"small": entry}))
        return dict(
            sets=path,
            scenarios=tmp_path / "scenarios",
            models=tmp_path / "models.json",
            agents=tmp_path / "agents.json",
        )

    return sets


def entry(**changes):
    found = {
        "scenarios": ["vega-layered-spec"],
        "models": ["js2-gpt-oss-120b"],
        "repeat": 3,
        "agents": ["minimal"],
        "report": "r",
    }
    return {**found, **changes}


def test_a_set_names_only_what_the_repository_has(repo):
    assert run.load("small", **repo(**entry()))["repeat"] == 3
    with pytest.raises(SystemExit, match="viz-ngl-white-surface does not name exactly one scenario"):
        run.load("small", **repo(**entry(scenarios=["viz-ngl-white-surface"])))
    with pytest.raises(SystemExit, match="no model js2-qwen"):
        run.load("small", **repo(**entry(models=["js2-qwen"])))
    with pytest.raises(SystemExit, match="no agent tiny"):
        run.load("small", **repo(**entry(agents=["tiny"])))
    with pytest.raises(SystemExit, match="not a set"):
        run.load("large", **repo(**entry()))


def test_olit_and_the_agents_take_turns_in_an_order_that_rotates_per_scenario():
    calls = run.order(entry(scenarios=["a", "b", "c"], models=["m1", "m2"], agents=["x", "y"]))
    assert [agent for model, scenario, agent in calls if model == "m1"] == [
        *("olit", "x", "y"),
        *("x", "y", "olit"),
        *("y", "olit", "x"),
    ]
    assert len(calls) == 18


def test_only_runs_the_environment_stopped_count_as_stopped(tmp_path):
    result = tmp_path / "results.json"
    rows = [{"statusCode": 429}, {"stalled": True}, {"failures": ["x"]}, {}, {"statusCode": 503}]
    result.write_text(json.dumps(rows))
    assert run.stopped(result) == 3


def test_the_definition_lists_each_models_olit_snapshot_as_the_baseline_and_keeps_the_rest(tmp_path):
    path = tmp_path / "r.json"
    path.write_text(json.dumps({"title": "Agents", "agents": {"title": "By agent"}, "scenarios": {"groups": {}}}))
    snapshots = {("olit", "m1"): "o1", ("minimal", "m1"): "n1", ("olit", "m2"): "o2"}
    run.define(path, entry(models=["m1", "m2", "m3"]), snapshots)
    written = json.loads(path.read_text())
    assert written["title"] == "Agents" and written["agents"]["title"] == "By agent"
    assert written["models"] == ["m1", "m2"]
    assert written["agents"]["sets"] == [{"baseline": "o1", "runs": ["n1"]}, {"baseline": "o2", "runs": []}]
    assert written["scenarios"] == {"groups": {}, "models": {"m1": ["o1"], "m2": ["o2"]}}


def test_a_model_the_run_left_out_keeps_its_comparison(tmp_path):
    path = tmp_path / "r.json"
    kept = {"baseline": "o2-old", "runs": ["n2-old"]}
    path.write_text(
        json.dumps({"models": ["m2", "m1"], "agents": {"sets": [kept]}, "scenarios": {"models": {"m2": ["o2-old"]}}})
    )
    run.define(path, entry(models=["m1"]), {("olit", "m1"): "o1", ("minimal", "m1"): "n1"})
    written = json.loads(path.read_text())
    assert written["models"] == ["m2", "m1"]
    assert written["agents"]["sets"] == [kept, {"baseline": "o1", "runs": ["n1"]}]
    assert written["scenarios"]["models"] == {"m2": ["o2-old"], "m1": ["o1"]}


def test_earlier_results_are_found_by_configuration_and_counted_without_stopped_runs(tmp_path, monkeypatch):
    def result(started, rows, key):
        folder = tmp_path / started / "olit" / "m1" / "s1--0" / started
        folder.mkdir(parents=True)
        (folder / "results.json").write_text(json.dumps(rows))
        (folder / "results.manifest.json").write_text(json.dumps({"started": started, "key": key}))
        return folder / "results.json"

    monkeypatch.setattr(run, "configuration", lambda manifest, scenario, model: manifest["key"])
    rows = [{"scenario": "s1", "model": "m1"}, {"scenario": "s1", "model": "m1", "statusCode": 429}]
    later = result("2026-12-25T000000000", rows, "k1")
    earlier = result("2026-12-24T000000000", rows[:1], "k1")
    result("2026-12-24T010000000", rows, None)
    result("2026-12-24T020000000", rows, "k2")
    found = run.evidence(tmp_path)
    assert found["k1"] == [earlier, later] and set(found) == {"k1", "k2"}
    assert run.counted(found["k1"]) == 2
