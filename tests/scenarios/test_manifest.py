"""A run's manifest pins where upstream scenarios came from, as written and as translated."""

import os
import subprocess

from scenarios.lib import loom_scenarios
from scenarios.lib.manifest import _declared, _digest, _upstream, manifest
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
