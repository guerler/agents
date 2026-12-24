"""A run's manifest pins where upstream scenarios came from, as written and as translated."""

import os
import subprocess

from scenarios.lib import loom_scenarios
from scenarios.lib.manifest import _declared, _digest, _upstream, configuration, manifest
from shared import subject


def loaded():
    scenarios, _ = loom_scenarios.load(str(subject.orbit_scenarios()))
    assert scenarios
    return scenarios


def test_each_upstream_file_is_named_by_the_blob_id_git_gives_it():
    for scenario in loaded():
        path = scenario["origin"]["path"]
        expected = subprocess.run(["git", "hash-object", path], capture_output=True, text=True, check=True)
        assert scenario["origin"]["blob"] == expected.stdout.strip(), path


def test_the_translated_digest_leaves_the_origin_out():
    scenario = loaded()[0]
    without = {k: v for k, v in scenario.items() if k != "origin"}
    assert _digest(_declared(scenario)) == _digest(_declared(without))


def test_the_upstream_directory_is_named_with_its_checkout():
    root = str(subject.orbit_scenarios().resolve())
    [upstream] = _upstream(loaded())
    commit = subprocess.run(["git", "-C", root, "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
    assert upstream["path"] == root
    assert upstream["commit"] == commit
    assert isinstance(upstream["dirty"], bool)


def test_local_scenarios_name_no_upstream():
    assert _upstream([{"id": "local", "inputs": ["hi"]}]) == []


class Galaxy:
    def call(self, path):
        return {"version_major": "test"}


def test_the_manifest_carries_both_digests_for_upstream_scenarios_only():
    scenario = loaded()[0]
    local = {"id": "local", "name": "local", "inputs": ["hi"]}
    written = manifest(["run.py"], Galaxy(), [], [scenario, local], [], "now")
    entry = written["scenarios"][scenario["id"]]
    assert entry["fileDigest"] == scenario["origin"]["blob"]
    assert entry["digest"] == _digest(_declared(scenario))
    assert "fileDigest" not in written["scenarios"]["local"]
    assert [u["path"] for u in written["upstream"]] == [os.path.dirname(os.path.dirname(scenario["origin"]["path"]))]


def test_the_scenario_directory_is_read_from_its_new_name_and_its_old_one(monkeypatch):
    monkeypatch.delenv("ORBIT_SCENARIOS", raising=False)
    monkeypatch.setenv("LOOM_SCENARIOS", "/old")
    assert str(subject.orbit_scenarios()) == "/old"
    monkeypatch.setenv("ORBIT_SCENARIOS", "/new")
    assert str(subject.orbit_scenarios()) == "/new"
    monkeypatch.delenv("ORBIT_SCENARIOS")
    monkeypatch.delenv("LOOM_SCENARIOS")
    assert subject.orbit_scenarios() == subject.pathlib.Path(subject.ORBIT_SCENARIOS).expanduser()


def ran(**changes):
    commit = subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True, check=True).stdout.strip()
    found = {
        "harness": {"commit": commit, "dirty": False},
        "agent": {"name": "olit", "commit": "c1", "dirty": False, "description": "d1"},
        "environment": {"OLIT_EVAL_MAX_STEPS": None},
        "models": [{"id": "m1", "provider": "p"}],
        "galaxy": {"url": "http://localhost:8080", "version": {"version_major": "27.0"}},
        "arms": [{"name": "all", "withhold": []}],
        "scenarios": {"s1": {"digest": "x1"}},
        "started": "2026-12-24T000000000",
    }
    return {**found, **changes}


def test_runs_pool_only_under_the_same_configuration():
    same = configuration(ran(started="2026-12-25T000000000"), "s1", "m1")
    assert same and same == configuration(ran(), "s1", "m1")
    differing = [
        ran(agent={"name": "olit", "commit": "c1", "dirty": False, "description": "d2"}),
        ran(agent={"name": "minimal", "commit": "c1", "dirty": False, "description": "d1"}),
        ran(environment={"OLIT_EVAL_MAX_STEPS": "5"}),
        ran(models=[{"id": "m1", "provider": "q"}]),
        ran(galaxy={"url": "http://localhost:8080", "version": {"version_major": "26.1"}}),
        ran(scenarios={"s1": {"digest": "x2"}}),
    ]
    assert all(configuration(other, "s1", "m1") not in (None, same) for other in differing)


def test_a_run_from_a_changed_checkout_or_of_what_the_manifest_lacks_pools_with_nothing():
    harness = ran()["harness"]
    assert configuration(ran(harness={**harness, "dirty": True}), "s1", "m1") is None
    assert configuration(ran(agent={"name": "olit", "commit": "c1", "dirty": True}), "s1", "m1") is None
    assert configuration(ran(harness={"commit": "0" * 40, "dirty": False}), "s1", "m1") is None
    assert configuration(ran(), "s2", "m1") is None
    assert configuration(ran(), "s1", "m2") is None
