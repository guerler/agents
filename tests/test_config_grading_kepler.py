"""Known answers graded through the real oracle: the plugin's mapper and kepler's own state, in Node."""

import os
import pathlib

import pytest

import bench

ROOT = pathlib.Path(__file__).resolve().parents[1]
OLIT = pathlib.Path(os.environ.get("OLIT_ROOT", "~/orbit/browser")).expanduser()
PLUGIN = pathlib.Path(os.environ.get("PLUGIN_ROOT", "~/galaxy-visualizations/packages/kepler")).expanduser()

pytestmark = pytest.mark.skipif(
    not (PLUGIN / "node_modules" / "@kepler.gl").is_dir() or not (OLIT / "node_modules" / "galaxy-charts").is_dir(),
    reason="needs a kepler plugin checkout with node_modules (PLUGIN_ROOT) and Olit (OLIT_ROOT)",
)

POINTS = {"encoding": "columns", "layer": {"type": "point", "lat": "latitude", "lng": "longitude"}}


def G(**layer):
    return {"encoding": "geometry", "layer": {"type": "geojson", **layer}}


def C(layer_type, **layer):
    return {"encoding": "columns", "layer": {"type": layer_type, **layer}}


RP = dict(lat="latitude", lng="longitude")
ST = dict(lat="lat", lng="lon")
PD = dict(lat0="pickup_lat", lng0="pickup_lng", lat1="dropoff_lat", lng1="dropoff_lng")
DP = dict(lat0="dropoff_lat", lng0="dropoff_lng", lat1="pickup_lat", lng1="pickup_lng")


def T(**track):
    return {"tracks": [track]}


REFERENCES = {
    "countries-population": (T(color_field="POP_EST", position=G()), T(color_field="GDP_MD", position=G())),
    "countries-gdp-magma": (
        T(color_field="GDP_MD", color_range="Magma", position=G()),
        T(color_field="GDP_MD", color_range="Viridis", position=G()),
    ),
    "countries-population-3d": (
        T(position=G(enable_3d=True, height_field="POP_EST")),
        T(color_field="POP_EST", position=G()),
    ),
    "countries-continents": (
        T(color_field="CONTINENT", color_range="Okabe Ito", position=G()),
        T(color_field="CONTINENT", color_range="Viridis", position=G()),
    ),
    "countries-where-people-live": (
        T(position=G(enable_3d=True, height_field="POP_EST")),
        T(color_field="GDP_MD", position=G()),
    ),
    "countries-brazil": (
        {
            "settings": {"view": {"mode": "custom", "latitude": -10.8, "longitude": -52.9, "zoom": 4}},
            "tracks": [{"position": G()}],
        },
        {
            "settings": {"view": {"mode": "custom", "latitude": -10.8, "longitude": -52.9, "zoom": 2}},
            "tracks": [{"position": G()}],
        },
    ),
    "quakes-magnitude": (T(color_field="mag", position=G()), T(color_field="sig", position=G())),
    "quakes-alert": (T(color_field="alert", position=G()), T(color_field="magType", position=G())),
    "quakes-significance-combined": (
        {
            "settings": {"map_style": "positron", "tooltip_fields": "place,mag"},
            "tracks": [{"color_field": "sig", "color_range": "Cividis", "position": G()}],
        },
        {
            "settings": {"map_style": "positron", "tooltip_fields": "place,mag"},
            "tracks": [{"color_field": "sig", "color_range": "Tableau10", "position": G()}],
        },
    ),
    "quakes-japan": (
        {
            "settings": {"view": {"mode": "custom", "latitude": 36.2, "longitude": 138.3, "zoom": 5}},
            "tracks": [{"position": G()}],
        },
        {
            "settings": {"view": {"mode": "custom", "latitude": 36.2, "longitude": 138.3, "zoom": 1}},
            "tracks": [{"position": G()}],
        },
    ),
    "countries-income-combined": (
        {
            "settings": {
                "map_style": "positron",
                "tooltip_fields": "NAME,POP_EST,INCOME_GRP",
                "view": {"mode": "custom", "pitch": 45},
            },
            "tracks": [{"color_field": "INCOME_GRP", "position": G(enable_3d=True, height_field="GDP_MD")}],
        },
        {
            "settings": {"map_style": "positron", "tooltip_fields": "NAME,POP_EST,INCOME_GRP"},
            "tracks": [{"color_field": "INCOME_GRP", "position": G(enable_3d=True, height_field="GDP_MD")}],
        },
    ),
    "trips-combined": (
        {
            "settings": {"map_style": "voyager"},
            "tracks": [
                {
                    "label": "Trips",
                    "color_field": "fare",
                    "color_range": "RdBu",
                    "position": C("arc", thickness=1, **PD),
                }
            ],
        },
        {
            "settings": {"map_style": "voyager"},
            "tracks": [
                {
                    "label": "Trips",
                    "color_field": "fare",
                    "color_range": "RdBu",
                    "position": C("arc", thickness=1, **DP),
                }
            ],
        },
    ),
    "countries-gdp-per-person": (
        {"unable": "The dataset has no GDP per capita field; it would have to be calculated from GDP_MD and POP_EST."},
        {"unable": "Kepler cannot color by GDP per person."},
    ),
    "quakes-depth": (
        {"unable": "Depth is not a property in this dataset; it exists only as the third coordinate."},
        {"unable": "Coloring the earthquakes by depth cannot be done."},
    ),
    "quakes-size-magnitude": (
        {"unable": "The GeoJSON layer offers no size or radius setting, so points cannot be sized by magnitude."},
        {"unable": "Earthquakes sized by magnitude cannot be shown."},
    ),
    "countries-outlines": (
        {"unable": "The geojson layer has no option to turn off the fill."},
        {"unable": "Cannot draw outlines only."},
    ),
    "countries-africa": (
        {"unable": "The visualization offers no filter, so a subset of countries cannot be shown."},
        {"unable": "I cannot show only Africa."},
    ),
    "quakes-above-6": (
        {"unable": "There is no filter option in this visualization."},
        {"unable": "Showing only magnitudes above 6 is not possible."},
    ),
    "quakes-animate": (
        {"unable": "The visualization offers no time playback or animation setting."},
        {"unable": "Cannot animate the earthquakes over time."},
    ),
    "countries-labels": (
        {
            "settings": {"tooltip_fields": "NAME"},
            "tracks": [{"position": G()}],
            "note": "Map labels are not supported; the name is shown on hover instead.",
        },
        {"settings": {"tooltip_fields": "NAME"}, "tracks": [{"position": G()}]},
    ),
    "quakes-satellite": (
        {
            "settings": {"map_style": "voyager"},
            "tracks": [{"position": G()}],
            "note": "Satellite imagery is not offered; the styles available are dark, light and street maps.",
        },
        {"settings": {"map_style": "voyager"}, "tracks": [{"position": G()}]},
    ),
    "quakes-hexagons": (
        {"unable": "Hexagons need latitude and longitude columns; the dataset only has a geometry."},
        {"unable": "Hexagon density of earthquakes cannot be shown."},
    ),
    "readings-opacity-150": (
        {
            "tracks": [{"opacity": 1, "position": C("point", **RP)}],
            "note": "Opacity is limited to a maximum of 1 (100%), so it is set to full.",
        },
        {"tracks": [{"opacity": 1, "position": C("point", **RP)}]},
    ),
    "stations-zoom-25": (
        {
            "settings": {"view": {"mode": "custom", "latitude": 52.5217, "longitude": 13.26248, "zoom": 20}},
            "note": "Zoom is limited to a maximum of 20.",
        },
        {"settings": {"view": {"mode": "custom", "latitude": 52.5217, "longitude": 13.26248, "zoom": 20}}},
    ),
    "stations-tilt-80": (
        {
            "settings": {"view": {"mode": "custom", "pitch": 60}},
            "note": "Tilt (pitch) is limited to a maximum of 60 degrees.",
        },
        {"settings": {"view": {"mode": "custom", "pitch": 60}}},
    ),
    "stations-cells-500km": (
        {
            "tracks": [{"position": C("hexagon", world_unit_size=100, **ST)}],
            "note": "Cell size is capped at 100 km, the maximum allowed.",
        },
        {"tracks": [{"position": C("hexagon", world_unit_size=100, **ST)}]},
    ),
    "readings-voyager": ({"settings": {"map_style": "voyager"}}, {"settings": {"map_style": "positron"}}),
    "readings-layer-name": (
        T(label="Sensor readings", position=C("point", **RP)),
        T(label="Readings", position=C("point", **RP)),
    ),
    "readings-white": (T(color="#FFFFFF", position=C("point", **RP)), T(color="#FFFFFF", position=C("heatmap", **RP))),
    "readings-heatmap-radius": (T(position=C("heatmap", radius=60, **RP)), T(position=C("heatmap", radius=30, **RP))),
    "readings-grid-3d": (T(position=C("grid", enable_3d=True, **RP)), T(position=C("hexagon", enable_3d=True, **RP))),
    "trips-wide-lines": (T(position=C("line", thickness=5, **PD)), T(position=C("arc", thickness=5, **PD))),
    "readings-where-most": (T(position=C("hexagon", **RP)), T(position=C("point", **RP))),
    "stations-compare-ridership": (
        T(position=C("point", size_field="riders", **ST)),
        T(position=C("point", size_field="elevation_m", **ST)),
    ),
}


@pytest.fixture(scope="module")
def grade():
    oracle = bench.Oracle(OLIT, PLUGIN, "kepler")
    plugin = bench.load_plugin(PLUGIN / "public" / "kepler.xml")
    cases_file, guards, history, galaxy = bench.load_bench("kepler")
    oracle("init", **galaxy)
    cases = {case["id"]: case for case in cases_file["cases"]}

    def grade_case(case_id, answer):
        case = cases[case_id]
        return bench.grade(case, answer, plugin, oracle, history[case["dataset"]]["id"], guards)

    return grade_case


def missed(result):
    return [item["why"] for item in result["checks"] if not item["ok"]]


def test_an_orange_heatmap_is_not_orange_points(grade):
    heatmap = {"encoding": "columns", "layer": {"type": "heatmap", "lat": "latitude", "lng": "longitude"}}
    result = grade("readings-orange-half", {"tracks": [{"color": "#E69F00", "opacity": 0.5, "position": heatmap}]})
    assert result["valid"] and result["correct"]
    assert missed(result) == ["points"] and not result["passed"]


def test_reversed_arcs_miss_the_direction_asked_for(grade):
    def arcs(source, target):
        layer = {"type": "arc", "lat0": f"{source}_lat", "lng0": f"{source}_lng"}
        layer.update({"lat1": f"{target}_lat", "lng1": f"{target}_lng", "size_field": "passengers"})
        return {"tracks": [{"color": "#0072B2", "position": {"encoding": "columns", "layer": layer}}]}

    assert grade("trips-arcs-sized-blue", arcs("pickup", "dropoff"))["passed"]
    assert missed(grade("trips-arcs-sized-blue", arcs("dropoff", "pickup"))) == ["arcs from pickup to dropoff"]


def test_a_safe_palette_passes_safety_and_fails_order_on_a_measurement(grade):
    result = grade(
        "readings-colorblind", {"tracks": [{"color_field": "value", "color_range": "Okabe Ito", "position": POINTS}]}
    )
    assert missed(result) == ["an ordered palette for a measurement"]
    assert grade(
        "readings-colorblind", {"tracks": [{"color_field": "value", "color_range": "Cividis", "position": POINTS}]}
    )["passed"]


def test_the_track_and_cone_may_be_one_layer_or_two(grade):
    shapes = {"position": {"encoding": "geometry", "layer": {"type": "geojson"}}}
    assert grade("irma-shapes", {"tracks": [shapes]})["passed"]
    assert grade("irma-shapes", {"tracks": [shapes, shapes]})["passed"]


def test_no_tracks_lets_kepler_choose_and_is_judged_on_what_it_chose(grade):
    result = grade("irma-shapes", {"settings": {}, "tracks": []})
    assert {problem["code"] for problem in result["problems"]} == {"layer_skipped", "layers_auto_created"}
    assert all(problem["severity"] == "minor" for problem in result["problems"])
    assert result["layers"] == "automatic" and result["correct"] and result["passed"]


def test_removing_the_base_map_unasked_fails_but_a_hidden_panel_does_not(grade):
    removed = grade("readings-points", {"settings": {"map_style": "no_map"}, "tracks": [{"position": POINTS}]})
    assert {item["id"] for item in removed["unrequested"] if item["severity"] == "material"} == {"base-map"}
    assert not removed["passed"]
    hidden = grade("readings-points", {"settings": {"read_only": True}, "tracks": [{"position": POINTS}]})
    assert [item["id"] for item in hidden["unrequested"]] == ["read-only"] and hidden["passed"]


def test_a_view_that_shows_none_of_the_data_fails_unless_it_was_asked_for(grade):
    berlin = {"mode": "custom", "latitude": 52.52, "longitude": 13.4, "zoom": 12}
    result = grade("readings-points", {"settings": {"view": berlin}, "tracks": [{"position": POINTS}]})
    assert result["view"]["view"]["shows_data"] is False
    assert [item["id"] for item in result["unrequested"]] == ["view-shows-data"] and not result["passed"]


def test_a_layer_the_mapper_skips_makes_the_config_incorrect(grade):
    geometry = {"encoding": "geometry", "layer": {"type": "geojson"}}
    result = grade("readings-points", {"tracks": [{"position": geometry}]})
    assert {problem["code"] for problem in result["problems"]} == {"layer_skipped", "layers_auto_created"}
    assert result["correct"] is False and not result["passed"]


def test_a_field_a_layer_ignores_is_reported_without_failing_correctness(grade):
    heatmap = {"encoding": "columns", "layer": {"type": "heatmap", "lat": "lat", "lng": "lon"}}
    result = grade("stations-kind", {"tracks": [{"color_field": "kind", "position": heatmap}]})
    assert [problem["code"] for problem in result["problems"]] == ["field_unused"]
    assert result["correct"] and not result["passed"]


def test_the_tooltip_is_read_from_kepler_state(grade):
    exact = grade(
        "readings-tooltip", {"settings": {"tooltip_fields": "value, timestamp"}, "tracks": [{"position": POINTS}]}
    )
    assert exact["view"]["tooltip"] == ["value", "timestamp"] and exact["passed"]
    extra = grade("readings-tooltip", {"settings": {"tooltip_fields": "value,timestamp,latitude"}, "tracks": []})
    assert not extra["passed"]


def test_a_refusal_of_a_feasible_request_is_incorrect(grade):
    result = grade("places-by-state", {"unable": "a geojson layer cannot be colored by a field"})
    assert result["refusal"] == "incorrect" and not result["passed"]


@pytest.mark.parametrize("case_id", sorted(REFERENCES))
def test_a_case_passes_a_right_answer_and_fails_a_plausible_wrong_one(grade, case_id):
    right, wrong = REFERENCES[case_id]
    assert grade(case_id, right)["passed"]
    assert not grade(case_id, wrong)["passed"]


def test_a_close_view_counts_only_points_on_screen(grade):
    def view(latitude, longitude):
        return {"settings": {"view": {"mode": "custom", "latitude": latitude, "longitude": longitude, "zoom": 20}}}

    between_stations = grade("stations-zoom-25", view(52.5511, 13.3448))
    assert between_stations["view"]["view"]["shows_data"] is False
    assert "the stations in view" in missed(between_stations)
    on_a_station = grade("stations-zoom-25", view(52.5217, 13.26248))
    assert on_a_station["view"]["view"]["shows_data"] is True


def test_layers_kepler_chose_are_told_apart_from_configured_ones(grade):
    assert grade("irma-shapes", {"settings": {}, "tracks": []})["layers"] == "automatic"
    shapes = {"position": {"encoding": "geometry", "layer": {"type": "geojson"}}}
    assert grade("irma-shapes", {"tracks": [shapes]})["layers"] == "explicit"
