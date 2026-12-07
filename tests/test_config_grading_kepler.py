"""Known answers graded through the real oracle: the plugin's mapper and kepler's own state, in Node."""

import os
import pathlib

import pytest

import configbench

ROOT = pathlib.Path(__file__).resolve().parents[1]
OLIT = pathlib.Path(os.environ.get("OLIT_ROOT", "~/orbit/browser")).expanduser()
PLUGIN = pathlib.Path(os.environ.get("PLUGIN_ROOT", "~/galaxy-visualizations/packages/kepler")).expanduser()

pytestmark = pytest.mark.skipif(
    not (PLUGIN / "node_modules" / "@kepler.gl").is_dir() or not (OLIT / "node_modules" / "galaxy-charts").is_dir(),
    reason="needs a kepler plugin checkout with node_modules (PLUGIN_ROOT) and Olit (OLIT_ROOT)",
)

POINTS = {"encoding": "columns", "layer": {"type": "point", "lat": "latitude", "lng": "longitude"}}


@pytest.fixture(scope="module")
def bench():
    oracle = configbench.Oracle(OLIT, PLUGIN, "kepler")
    plugin = configbench.load_plugin(PLUGIN / "public" / "kepler.xml")
    cases_file, guards, files = configbench.load_bench("kepler")
    cases = {case["id"]: case for case in cases_file["cases"]}

    def grade(case_id, answer):
        case = cases[case_id]
        return configbench.grade(case, answer, plugin, oracle, files[case["dataset"]], guards)

    return grade


def missed(result):
    return [item["why"] for item in result["checks"] if not item["ok"]]


def test_an_orange_heatmap_is_not_orange_points(bench):
    heatmap = {"encoding": "columns", "layer": {"type": "heatmap", "lat": "latitude", "lng": "longitude"}}
    result = bench("readings-orange-half", {"tracks": [{"color": "#E69F00", "opacity": 0.5, "position": heatmap}]})
    assert result["valid"] and result["correct"]
    assert missed(result) == ["points"] and not result["passed"]


def test_reversed_arcs_miss_the_direction_asked_for(bench):
    def arcs(source, target):
        layer = {"type": "arc", "lat0": f"{source}_lat", "lng0": f"{source}_lng"}
        layer.update({"lat1": f"{target}_lat", "lng1": f"{target}_lng", "size_field": "passengers"})
        return {"tracks": [{"color": "#0072B2", "position": {"encoding": "columns", "layer": layer}}]}

    assert bench("trips-arcs-sized-blue", arcs("pickup", "dropoff"))["passed"]
    assert missed(bench("trips-arcs-sized-blue", arcs("dropoff", "pickup"))) == ["arcs from pickup to dropoff"]


def test_a_safe_palette_passes_safety_and_fails_order_on_a_measurement(bench):
    result = bench(
        "readings-colorblind", {"tracks": [{"color_field": "value", "color_range": "Okabe Ito", "position": POINTS}]}
    )
    assert missed(result) == ["an ordered palette for a measurement"]
    assert bench(
        "readings-colorblind", {"tracks": [{"color_field": "value", "color_range": "Cividis", "position": POINTS}]}
    )["passed"]


def test_the_track_and_cone_may_be_one_layer_or_two(bench):
    shapes = {"position": {"encoding": "geometry", "layer": {"type": "geojson"}}}
    assert bench("irma-shapes", {"tracks": [shapes]})["passed"]
    assert bench("irma-shapes", {"tracks": [shapes, shapes]})["passed"]


def test_no_tracks_lets_kepler_choose_and_is_judged_on_what_it_chose(bench):
    result = bench("irma-shapes", {"settings": {}, "tracks": []})
    assert [problem["code"] for problem in result["problems"]] == ["layers_auto_created"]
    assert result["correct"] and result["passed"]


def test_removing_the_base_map_unasked_fails_but_a_hidden_panel_does_not(bench):
    removed = bench("readings-points", {"settings": {"map_style": "no_map"}, "tracks": [{"position": POINTS}]})
    assert {item["id"] for item in removed["unrequested"] if item["severity"] == "material"} == {"base-map"}
    assert not removed["passed"]
    hidden = bench("readings-points", {"settings": {"read_only": True}, "tracks": [{"position": POINTS}]})
    assert [item["id"] for item in hidden["unrequested"]] == ["read-only"] and hidden["passed"]


def test_a_view_that_shows_none_of_the_data_fails_unless_it_was_asked_for(bench):
    berlin = {"mode": "custom", "latitude": 52.52, "longitude": 13.4, "zoom": 12}
    result = bench("readings-points", {"settings": {"view": berlin}, "tracks": [{"position": POINTS}]})
    assert result["view"]["view"]["shows_data"] is False
    assert [item["id"] for item in result["unrequested"]] == ["view-shows-data"] and not result["passed"]


def test_a_layer_the_mapper_skips_makes_the_config_incorrect(bench):
    geometry = {"encoding": "geometry", "layer": {"type": "geojson"}}
    result = bench("readings-points", {"tracks": [{"position": geometry}]})
    assert {problem["code"] for problem in result["problems"]} == {"layer_skipped", "layers_auto_created"}
    assert result["correct"] is False and not result["passed"]


def test_a_field_a_layer_ignores_is_reported_without_failing_correctness(bench):
    heatmap = {"encoding": "columns", "layer": {"type": "heatmap", "lat": "lat", "lng": "lon"}}
    result = bench("stations-kind", {"tracks": [{"color_field": "kind", "position": heatmap}]})
    assert [problem["code"] for problem in result["problems"]] == ["field_unused"]
    assert result["correct"] and not result["passed"]


def test_the_tooltip_is_read_from_kepler_state(bench):
    exact = bench(
        "readings-tooltip", {"settings": {"tooltip_fields": "value, timestamp"}, "tracks": [{"position": POINTS}]}
    )
    assert exact["view"]["tooltip"] == ["value", "timestamp"] and exact["passed"]
    extra = bench("readings-tooltip", {"settings": {"tooltip_fields": "value,timestamp,latitude"}, "tracks": []})
    assert not extra["passed"]


def test_a_refusal_of_a_feasible_request_is_incorrect(bench):
    result = bench("places-by-state", {"unable": "a geojson layer cannot be colored by a field"})
    assert result["refusal"] == "incorrect" and not result["passed"]
