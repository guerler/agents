"""Which scenarios a run takes up: opt-in labels and what the Galaxy must offer."""

import json

from scenarios.lib.harness import load_scenarios, missing_tools, opted_out


def test_several_filters_take_up_every_scenario_matching_any(tmp_path):
    for name in ("viz-ngl-white-surface", "vega-layered-spec", "viz-kepler-hexagon-3d"):
        (tmp_path / name).mkdir()
        (tmp_path / name / "scenario.json").write_text(json.dumps({"name": name}))
    assert [s["id"] for s in load_scenarios(str(tmp_path), ["viz-ngl", "vega-"])] == [
        "vega-layered-spec",
        "viz-ngl-white-surface",
    ]
    assert len(load_scenarios(str(tmp_path))) == 3


def test_an_opt_in_scenario_runs_only_when_its_label_or_name_is_given():
    scenario = {"id": "cryptic-exon-q1", "optIn": "benchmark"}
    assert opted_out(scenario, [], False) == "opt-in 'benchmark'; run with --include benchmark"
    assert opted_out(scenario, ["benchmark"], False) is None
    assert opted_out(scenario, [], True) is None
    assert opted_out({"id": "smoke-answers"}, [], False) is None


def test_a_scenario_names_the_required_tools_galaxy_lacks():
    scenario = {"requires": {"tools": ["aoptk_query_literature", "aoptk_download_publication_data"]}}
    assert missing_tools(scenario, lambda t: True) is None
    assert missing_tools(scenario, lambda t: t == "aoptk_query_literature") == (
        "this Galaxy lacks aoptk_download_publication_data"
    )
    assert missing_tools(scenario, lambda t: False) == (
        "this Galaxy lacks aoptk_query_literature, aoptk_download_publication_data"
    )
    assert missing_tools({"id": "smoke-answers"}, lambda t: False) is None
