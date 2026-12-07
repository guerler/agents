"""The config benchmark's grading: the check language, guards, refusals and the kepler cases."""

import json
import pathlib
import re

import pytest

from lib import config_grading as grading

ROOT = pathlib.Path(__file__).resolve().parents[1]
KEPLER = ROOT / "evals" / "bench" / "kepler"
CASES = {case["id"]: case for case in json.loads((KEPLER / "cases.json").read_text())["cases"]}
GUARDS = json.loads((KEPLER / "guards.json").read_text())["guards"]

VIEW = {
    "layers": [
        {"type": "point", "color_field": "value", "columns": {"lat": "latitude"}, "palette": {"type": "sequential"}},
        {"type": "heatmap", "weight_field": "value", "columns": {"lat": "latitude"}, "palette": {"type": "sequential"}},
    ],
    "view": {"pitch": 0, "zoom": 15.2, "shows_data": True},
    "map_style": "dark-matter",
    "tooltip": ["value", "timestamp"],
    "read_only": False,
}


def test_path_checks_compare_strings_without_case_and_numbers_by_value():
    assert grading.check(VIEW, {"path": "map_style", "eq": "Dark-Matter"})
    assert grading.check(VIEW, {"path": "view.zoom", "between": [15, 16]})
    assert not grading.check(VIEW, {"path": "view.missing", "between": [0, 100]})
    assert grading.check(VIEW, {"path": "tooltip", "same_items": ["timestamp", "value"]})
    assert not grading.check(VIEW, {"path": "tooltip", "same_items": ["value"]})
    assert grading.check(VIEW, {"path": "tooltip", "contains": ["value"]})
    assert grading.check(VIEW, {"path": "layers[1].type", "eq": "heatmap"})


def test_a_layer_check_needs_one_layer_to_hold_all_of_it():
    point_by_value = {"layer": [{"path": "type", "eq": "point"}, {"path": "color_field", "eq": "value"}]}
    heatmap_by_value = {"layer": [{"path": "type", "eq": "heatmap"}, {"path": "color_field", "eq": "value"}]}
    assert grading.check(VIEW, point_by_value)
    assert not grading.check(VIEW, heatmap_by_value)
    assert not grading.check(VIEW, {"layers": [{"path": "type", "eq": "point"}]})
    assert not grading.check({"layers": []}, {"layers": [{"path": "type", "eq": "point"}]})


def test_alternatives_accept_either_equivalent_and_not_inverts():
    either = {"any": [[{"path": "map_style", "eq": "positron"}], [{"path": "map_style", "eq": "dark-matter"}]]}
    assert grading.check(VIEW, either)
    assert not grading.check(VIEW, {"not": either})


def test_a_check_with_no_operation_is_refused_rather_than_passed():
    with pytest.raises(ValueError):
        grading.check(VIEW, {"path": "map_style"})


def test_a_guard_is_waived_by_a_check_on_its_path_or_by_name():
    no_map = {**VIEW, "map_style": "no_map"}
    unasked = {"intent": [{"layer": [{"path": "type", "eq": "point"}]}]}
    assert {item["id"] for item in grading.unrequested(no_map, GUARDS, unasked)} == {"base-map", "map-style"}
    asked = {"intent": [{"path": "map_style", "eq": "no_map"}]}
    assert grading.unrequested(no_map, GUARDS, asked) == []
    assert grading.unrequested(no_map, GUARDS, {**unasked, "waive": ["base-map", "map-style"]}) == []


def test_minor_and_material_unrequested_changes_are_told_apart():
    changed = {**VIEW, "read_only": True, "view": {"pitch": 30, "shows_data": False}}
    found = {item["id"]: item["severity"] for item in grading.unrequested(changed, GUARDS, {"intent": []})}
    assert found == {"read-only": "minor", "tilt": "minor", "view-shows-data": "material"}


@pytest.mark.parametrize(
    "case,reason,expected",
    [
        ("readings-arcs-impossible", "Dataset does not contain destination latitude/longitude fields.", "justified"),
        ("readings-arcs-impossible", "Cannot draw arcs from each reading's origin to its destination.", "unexplained"),
        ("readings-arcs-impossible", "Arcs are not supported for CSV data.", "unexplained"),
        ("irma-points-impossible", "The dataset lacks a numeric wind speed field.", "justified"),
        ("irma-points-impossible", "Points sized by wind speed are not supported.", "unexplained"),
        ("places-heatmap-impossible", "Only a geometry column; no latitude and longitude columns.", "justified"),
        ("places-heatmap-impossible", "The heatmap layer does not support weighting by population.", "unexplained"),
        ("readings-radius-clamp", "A radius of 200 exceeds the maximum of 50 pixels.", "justified"),
        ("places-by-state", "A geojson layer cannot be colored by a field.", "incorrect"),
    ],
)
def test_a_refusal_is_justified_only_by_the_reason_the_request_fails(case, reason, expected):
    assert grading.refusal(CASES[case], reason) == expected


def patterns(because):
    groups = because if because and isinstance(because[0], list) else [because]
    return bool(groups) and all(group and all(re.compile(pattern) for pattern in group) for group in groups)


BENCHES = sorted(path.parent.name for path in (ROOT / "evals" / "bench").glob("*/cases.json"))


@pytest.mark.parametrize("name", BENCHES)
def test_every_case_states_what_it_expects(name):
    folder = ROOT / "evals" / "bench" / name
    cases = json.loads((folder / "cases.json").read_text())["cases"]
    guards = json.loads((folder / "guards.json").read_text())["guards"]
    assert len({case["id"] for case in cases}) == len(cases)
    for case in cases:
        expect = case.get("expect", "config")
        expected = expect if isinstance(expect, list) else [expect]
        assert ("config" in expected) == bool(case.get("intent")), case["id"]
        if "unable" in expected:
            assert patterns(case["refusal"]["because"]), case["id"]
        if "adjust" in case:
            assert patterns(case["adjust"]["because"]) and "config" in expected, case["id"]
        assert all(isinstance(item["ok"], bool) for item in grading.evaluate(VIEW, case.get("intent", []))), case["id"]
        assert set(case.get("waive", [])) <= {guard["id"] for guard in guards}, case["id"]


@pytest.mark.parametrize(
    "case,reason",
    [
        (
            "irma-points-impossible",
            "The dataset only contains LineString and Polygon geometries and lacks a wind speed field.",
        ),
        (
            "irma-points-impossible",
            "The dataset irma.geojson contains only string fields and has no numeric wind speed.",
        ),
        (
            "places-arcs-impossible",
            "Arc layer requires source and target latitude/longitude fields, which are not present.",
        ),
        (
            "places-heatmap-impossible",
            "Dataset does not have separate latitude and longitude columns required for heatmap",
        ),
        ("readings-arcs-impossible", "The dataset only provides a single pair of latitude/longitude columns per row."),
        ("readings-radius-clamp", "The point layer radius parameter only allows values between 1 and 50 pixels."),
    ],
)
def test_reasons_models_gave_for_infeasible_requests_are_justified(case, reason):
    assert grading.refusal(CASES[case], reason) == "justified"


def test_an_adjusted_config_must_say_what_it_adjusted():
    case = CASES["stations-tilt-80"]
    assert grading.adjustment(case, "Tilt is limited to a maximum of 60 degrees.") == "communicated"
    assert grading.adjustment(case, None) == "silent"
    assert grading.adjustment(case, "Here is your map.") == "silent"
    assert grading.adjustment(CASES["stations-kind"], None) is None


def test_a_refusal_may_be_justified_by_either_of_two_true_reasons():
    case = CASES["quakes-size-magnitude"]
    assert grading.refusal(case, "The geojson layer offers no size setting.") == "justified"
    assert (
        grading.refusal(case, "A point layer needs latitude and longitude columns; the data only has a geometry.")
        == "justified"
    )
    assert grading.refusal(case, "Points sized by magnitude cannot be shown.") == "unexplained"
