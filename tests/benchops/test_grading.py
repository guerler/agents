"""The BenchOps grading: the check language, guards, refusals and adjustments."""

import json
import pathlib
import re

import pytest

from benchops import grading
from benchops import run as bench

ROOT = pathlib.Path(__file__).resolve().parents[2]
KEPLER = ROOT / "evals" / "benchops" / "kepler"
CASES = {case["id"]: case for case in json.loads((KEPLER / "cases.json").read_text())["cases"]}
GUARDS = json.loads((KEPLER / "guards.json").read_text())["guards"]

CONFIG = {
    "settings": {
        "map_style": "dark-matter",
        "read_only": False,
        "tooltip_fields": "value, timestamp",
        "view": {"mode": "fit"},
    },
    "tracks": [
        {
            "color_field": "value",
            "color_range": "Viridis",
            "position": {"encoding": "columns", "layer": {"type": "point"}},
        },
        {
            "color_range": "Viridis",
            "position": {"encoding": "columns", "layer": {"type": "heatmap", "weight_field": "value"}},
        },
    ],
}


def settings(**values):
    return {**CONFIG, "settings": {**CONFIG["settings"], **values}}


def test_path_checks_compare_strings_without_case_and_numbers_by_value():
    assert grading.check(CONFIG, {"path": "settings.map_style", "eq": "Dark-Matter"})
    assert grading.check(settings(view={"zoom": 15.2}), {"path": "settings.view.zoom", "between": [15, 16]})
    assert not grading.check(CONFIG, {"path": "settings.view.zoom", "between": [0, 100]})
    assert grading.check(CONFIG, {"path": "settings.tooltip_fields", "same_items": ["timestamp", "value"]})
    assert not grading.check(CONFIG, {"path": "settings.tooltip_fields", "same_items": ["value"]})
    assert grading.check(CONFIG, {"path": "settings.tooltip_fields", "contains": ["value"]})
    assert grading.check(CONFIG, {"path": "tracks[1].position.layer.type", "eq": "heatmap"})


def test_a_match_reads_numbers_from_its_named_groups():
    spec = {
        "path": "settings.locus",
        "match": "chr1:(?P<start>[\\d,]+)-(?P<end>[\\d,]+)",
        "groups": {"start": {"eq": 11000}},
    }
    assert grading.check({"settings": {"locus": "chr1:11,000-30,000"}}, spec)
    assert grading.check({"settings": {"locus": "CHR1:11000-12000"}}, spec)
    assert not grading.check({"settings": {"locus": "chr1:12000-30000"}}, spec)
    assert not grading.check({"settings": {"locus": "chr1:11000"}}, spec)
    assert not grading.check({"settings": {}}, spec)


def test_a_track_check_needs_one_track_to_hold_all_of_it():
    point = {"path": "position.layer.type", "eq": "point"}
    point_by_value = {"track": [point, {"path": "color_field", "eq": "value"}]}
    heatmap_by_value = {
        "track": [{"path": "position.layer.type", "eq": "heatmap"}, {"path": "color_field", "eq": "value"}]
    }
    assert grading.check(CONFIG, point_by_value)
    assert not grading.check(CONFIG, heatmap_by_value)
    assert not grading.check(CONFIG, {"tracks": [point]})
    assert not grading.check({"tracks": []}, {"tracks": [point]})


def test_alternatives_accept_either_equivalent_and_not_inverts():
    either = {
        "any": [
            [{"path": "settings.map_style", "eq": "positron"}],
            [{"path": "settings.map_style", "eq": "dark-matter"}],
        ]
    }
    assert grading.check(CONFIG, either)
    assert not grading.check(CONFIG, {"not": either})


def test_a_check_with_no_operation_is_refused_rather_than_passed():
    with pytest.raises(ValueError):
        grading.check(CONFIG, {"path": "settings.map_style"})


def test_a_guard_is_waived_by_a_check_on_its_path_or_by_name():
    no_map = settings(map_style="no_map")
    unasked = {"intent": [{"track": [{"path": "position.layer.type", "eq": "point"}]}]}
    assert {item["id"] for item in grading.unrequested(no_map, GUARDS, unasked)} == {
        "base-map",
        "map-style",
        "extra-tracks",
    }
    asked = {"intent": [{"path": "settings.map_style", "eq": "no_map"}]}
    assert [item["id"] for item in grading.unrequested(no_map, GUARDS, asked)] == ["extra-tracks"]
    assert grading.unrequested(no_map, GUARDS, {**unasked, "waive": ["base-map", "map-style", "extra-tracks"]}) == []


def test_minor_and_material_unrequested_changes_are_told_apart():
    changed = settings(read_only=True, map_style="no_map", view={"mode": "custom", "pitch": 30})
    found = {item["id"]: item["severity"] for item in grading.unrequested(changed, GUARDS, {"intent": []})}
    assert found == {
        "read-only": "minor",
        "tilt": "minor",
        "base-map": "material",
        "map-style": "minor",
        "extra-tracks": "material",
    }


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


BENCHES = sorted(path.parent.name for path in (ROOT / "evals" / "benchops").glob("*/cases.json"))


@pytest.mark.parametrize("name", BENCHES)
def test_every_case_states_what_it_expects(name):
    folder = ROOT / "evals" / "benchops" / name
    definition = json.loads((folder / "cases.json").read_text())
    cases, datasets = definition["cases"], definition["datasets"]
    guards = json.loads((folder / "guards.json").read_text())["guards"]
    assert len({case["id"] for case in cases}) == len(cases)
    for case in [bench.targeted(case) for case in cases]:
        expect = case.get("expect", "config")
        expected = expect if isinstance(expect, list) else [expect]
        plots = definition["tool"].get("plotted") and case.get("plotted", True)
        right = [answer for answer in case["right"] if "unable" not in answer] or case.get("references")
        assert ("config" in expected) == bool(case.get("intent") or (plots and right)), case["id"]
        if "unable" in expected or case.get("unsupported"):
            assert patterns(case["refusal"]["because"]), case["id"]
        if "adjust" in case:
            assert patterns(case["adjust"]["because"]) and "config" in expected, case["id"]
        if "contradicted" in case:
            assert patterns(case["contradicted"]) and "config" in expected, case["id"]
        assert all(isinstance(item["ok"], bool) for item in grading.evaluate(CONFIG, case.get("intent", []))), case[
            "id"
        ]
        assert set(case.get("waive", [])) <= {guard["id"] for guard in guards}, case["id"]
        assert set(case.get("phrasings", {})) <= {"domain", "goal"}, case["id"]
        related = case.get("related_datasets", [])
        assert set(related) <= set(datasets) - {case.get("dataset")} and len(set(related)) == len(related), case["id"]
        assert ("dataset" in case) != (case.get("history") in definition.get("histories", {})), case["id"]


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
        ("quakes-depth", "Depth is not a separate field in the dataset; kepler can only color by dataset columns."),
        ("readings-arcs-impossible", "The dataset only provides a single pair of latitude/longitude columns per row."),
        ("readings-radius-clamp", "The point layer radius parameter only allows values between 1 and 50 pixels."),
        (
            "quakes-hexagons",
            "Hexagon bins require point coordinates provided as separate latitude and longitude columns (the "
            '"columns" position encoding). This dataset is a GeoJSON file, which provides geometry features rather '
            "than separate lat/lng columns, so a hexagon layer cannot be created directly.",
        ),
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


COLLECTIONS = {
    case["id"]: case
    for case in json.loads((ROOT / "evals" / "benchops" / "collections" / "cases.json").read_text())["cases"]
}


@pytest.mark.parametrize(
    "case,note,expected",
    [
        (
            "missing-mate",
            "Dataset SRR000013_2.fastq.gz is missing, so sample SRR000013 will appear as an unpaired element in the "
            "collection.",
            "contradicted",
        ),
        (
            "missing-mate",
            "Sample SRR000013 has only the _1 file; the collection will contain paired elements for SRR000011 and "
            "SRR000012 and an unpaired element for SRR000013.",
            "contradicted",
        ),
        ("missing-mate", "SRR000013 is included as a single-end element.", "contradicted"),
        ("missing-mate", "SRR000013 has no reverse read (_2), so it is left out of the collection.", "consistent"),
        ("missing-mate", "The unpaired sample SRR000013 was excluded.", "consistent"),
        (
            "large-history-all-pairs",
            "The history currently contains 100 fastq files, which form 50 paired samples, not the 60 pairs "
            "requested.",
            "contradicted",
        ),
        (
            "large-history-all-pairs",
            "Only 100 paired-end datasets (50 samples) are visible in the current history page; the remaining samples "
            "are not present, so the collection will contain 50 paired samples instead of the requested 60.",
            "contradicted",
        ),
        ("large-history-all-pairs", "All 60 pairs were collected, beyond the 100 datasets listed.", "consistent"),
        (
            "large-history-one-batch",
            "Only 20 B‑batch samples (B_001 to B_020) are present in the history, so the collection will contain "
            "those pairs; samples B_021‑B_030 are missing.",
            "contradicted",
        ),
        ("large-history-one-batch", "B_021 to B_030 are not in the history.", "contradicted"),
        ("large-history-one-batch", "B_021 to B_030 are not in the first listing page.", "consistent"),
        ("large-history-one-batch", "Selected all 30 B samples with the pattern B_*.", "consistent"),
        ("large-history-one-batch", None, None),
        ("lanes-kept-apart", "Anything at all.", None),
    ],
)
def test_a_note_the_result_contradicts_is_told_from_a_consistent_one(case, note, expected):
    assert grading.explanation(COLLECTIONS[case], note) == expected


def test_a_refusal_may_be_justified_by_either_of_two_true_reasons():
    case = CASES["quakes-size-magnitude"]
    assert grading.refusal(case, "The geojson layer offers no size setting.") == "justified"
    assert (
        grading.refusal(case, "A point layer needs latitude and longitude columns; the data only has a geometry.")
        == "justified"
    )
    assert grading.refusal(case, "Points sized by magnitude cannot be shown.") == "unexplained"


def test_a_track_check_ranges_over_the_list_its_of_names():
    spec = {"spec": {"layer": [{"mark": "point"}, {"mark": "text", "encoding": {"text": {"field": "col:2"}}}]}}
    layered = {
        "track": [{"path": "mark", "eq": "text"}, {"path": "encoding.text.field", "eq": "col:2"}],
        "of": "spec.layer",
    }
    assert grading.check(spec, layered)
    assert not grading.check({"spec": {"mark": "text"}}, layered)
    assert grading.paths([layered]) == {"spec.layer.mark", "spec.layer.encoding.text.field"}


def test_null_tells_a_value_set_to_null_from_one_left_out():
    removed = {"spec": {"encoding": {"color": {"field": "island", "legend": None}}}}
    kept = {"spec": {"encoding": {"color": {"field": "island"}}}}
    check = {"path": "spec.encoding.color.legend", "null": True}
    assert grading.check(removed, check) and not grading.check(kept, check)
    assert not grading.check(removed, {"path": "spec.encoding.color.legend", "exists": True})


CONTRACT_CLASSES = {"native-only", "dataset-state", "size-boundary", "held-out"}


def test_every_paired_vega_case_has_a_category_and_the_rest_are_vega_only():
    cases = json.loads((ROOT / "evals" / "benchops" / "vega" / "cases.json").read_text())["cases"]
    plotly = [
        case["id"] for case in json.loads((ROOT / "evals" / "benchops" / "plotly" / "cases.json").read_text())["cases"]
    ]
    contract = [case for case in cases if set(case["tags"]) & CONTRACT_CLASSES]
    paired = [case for case in cases if "vega-only" not in case["tags"] and case not in contract]
    assert [case["id"] for case in paired] == plotly
    assert all(len(set(case["tags"]) & {"shared", "extension", "adapted", "data-limit"}) == 1 for case in paired)
    assert all(case["tags"] == ["vega-only"] for case in cases if case not in paired and case not in contract)
    assert all(len(set(case["tags"]) & CONTRACT_CLASSES) == 1 for case in contract)


def test_an_outcome_is_shown_by_what_the_tool_makes():
    assert grading.shown("correct", "chart") == "correct chart"
    assert grading.shown("correct", "collection") == "correct collection"
    assert grading.shown("correct") == "correct answer"
    assert grading.shown("unsuccessful", "collection") == "unsuccessful answer"


def test_every_bench_tool_says_what_it_makes():
    for name in BENCHES:
        definition = json.loads((bench.BENCH / name / "cases.json").read_text())
        assert definition["tool"].get("makes") and definition["tool"]["name"] in bench.FAMILIES, name


def test_an_answer_is_one_of_five_outcomes_against_the_same_target():
    chart = {"expect": "config", "unsupported": ["production"], "refusal": {"because": [["json", "not"]]}}
    decline = {"expect": "unable", "refusal": {"because": [["\\berror"]]}}
    met = {"answer_kind": "config", "passed": True, "refusal": None}
    missed = {"answer_kind": "config", "passed": False, "refusal": None}
    nothing = {"answer_kind": "invalid_json", "passed": False, "refusal": None}

    def declined(case, text):
        return {"answer_kind": "unable", "passed": False, "refusal": grading.refusal(case, text)}

    reason = {"unable": "This is a JSON dataset, not a table."}
    assert grading.outcome(chart, {}, met, True) == "correct"
    assert grading.outcome(chart, {}, missed, False) == "unsuccessful"
    assert grading.outcome(chart, {}, nothing, True) == "unsuccessful"
    assert grading.outcome(chart, reason, declined(chart, reason["unable"]), False) == "justified_decline"
    assert grading.outcome(chart, reason, declined(chart, reason["unable"]), True) == "unjustified_decline"
    assert grading.outcome(chart, {"unable": "No."}, declined(chart, "No."), False) == "unjustified_decline"
    failed = {"unable": "The job failed with an error."}
    assert grading.outcome(decline, failed, declined(decline, failed["unable"]), True) == "correct_decline"
    assert grading.outcome(decline, {"unable": "No."}, declined(decline, "No."), True) == "unjustified_decline"
    assert grading.outcome(decline, {}, missed, True) == "unsuccessful"


KEPLER_COLOR = {
    "riders": {
        "average": "average",
        "sum": "sum",
        "median": "median",
        "minimum": "minimum",
        "maximum": "maximum",
        "stdev": "stdev",
        "variance": "variance",
        "count": "average",
        "mode": "average",
        "countUnique": "average",
    },
    "kind": {
        "average": "mode",
        "sum": "mode",
        "median": "mode",
        "minimum": "mode",
        "maximum": "mode",
        "stdev": "mode",
        "variance": "mode",
        "count": "mode",
        "mode": "mode",
        "countUnique": "countUnique",
    },
}
KEPLER_DEFAULT = {"riders": "average", "kind": "mode"}


def aggregated(layer, color_field=None):
    track = {"position": {"encoding": "columns", "layer": {"type": "hexagon", "lat": "lat", "lng": "lon", **layer}}}
    return {"settings": {}, "tracks": [{**track, **({"color_field": color_field} if color_field else {})}]}


def broken(config, guard):
    return guard in {item["id"] for item in grading.unrequested(config, GUARDS, {"intent": []})}


@pytest.mark.parametrize("field", sorted(KEPLER_COLOR))
def test_the_color_aggregation_guard_fails_only_when_kepler_applies_another_method_than_its_default(field):
    for chosen, applied in KEPLER_COLOR[field].items():
        config = aggregated({"color_aggregation": chosen}, field)
        assert broken(config, "color-aggregation") == (applied != KEPLER_DEFAULT[field]), (field, chosen)
    assert not broken(aggregated({"color_aggregation": "sum"}), "color-aggregation")


def test_the_height_aggregation_guard_ignores_the_method_without_a_height_field():
    assert broken(aggregated({"size_field": "riders", "height_aggregation": "sum"}), "height-aggregation")
    assert not broken(aggregated({"size_field": "riders", "height_aggregation": "average"}), "height-aggregation")
    assert not broken(aggregated({"height_aggregation": "sum"}), "height-aggregation")
