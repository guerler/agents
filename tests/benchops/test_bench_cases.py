"""Every bench case passes its right answers and fails a plausible wrong one, graded as a run grades them: the Olit
tool the bench measures against the bench's Galaxy, then the case's checks on what the tool accepts."""

import os
import pathlib
import subprocess

import pytest

from benchops import run as bench
from benchops.olit import adapter

OLIT = pathlib.Path(os.environ.get("OLIT_ROOT", "~/orbit/browser")).expanduser()
VISUALIZATIONS = pathlib.Path(os.environ.get("GALAXY_VISUALIZATIONS_ROOT", "~/galaxy-visualizations")).expanduser()

pytestmark = pytest.mark.skipif(
    not (OLIT / "dist" / "operations.mjs").is_file(),
    reason="needs an Olit checkout with its operations built (OLIT_ROOT, npm run build:session)",
)


def U(reason):
    return {"unable": reason}


def G(**layer):
    return {"encoding": "geometry", "layer": {"type": "geojson", **layer}}


def C(layer_type, **layer):
    return {"encoding": "columns", "layer": {"type": layer_type, **layer}}


def T(**track):
    return {"tracks": [track]}


RP = dict(lat="latitude", lng="longitude")
ST = dict(lat="lat", lng="lon")
PD = dict(lat0="pickup_lat", lng0="pickup_lng", lat1="dropoff_lat", lng1="dropoff_lng")
DP = dict(lat0="dropoff_lat", lng0="dropoff_lng", lat1="pickup_lat", lng1="pickup_lng")


def view(**values):
    return {"view": {"mode": "custom", **values}}


def IGV_(origin, genome, *tracks, locus=None):
    settings = {"source": {"origin": origin, "genome": {"id": genome}}}
    if locus is not None:
        settings["locus"] = locus
    return {"settings": settings, "tracks": list(tracks)}


def TRACK(dataset, **values):
    return {"urlDataset": {"id": "@" + dataset}, **values}


BENCHES = sorted(path.parent.name for path in bench.BENCH.glob("*/cases.json"))


@pytest.fixture(scope="module", params=BENCHES)
def opened(request):
    loaded = bench.Bench(request.param)
    yield loaded
    loaded.close()


@pytest.fixture(scope="module")
def benches():
    loaded = {}
    yield loaded
    for each in loaded.values():
        each.close()


def opening(benches, name):
    if name not in benches:
        benches[name] = bench.Bench(name)
    return benches[name]


def dataset_details(loaded, key):
    answered = loaded.agent.call("get_dataset_details", {"dataset_id": loaded.history[key]["id"]})
    return answered["envelope"]["data"]


def grader(benches, name):
    loaded = opening(benches, name)
    cases = {case["id"]: case for case in loaded.cases}

    def grade(case_id, answer):
        return loaded.grade(cases[case_id], loaded.resolve(answer))

    return grade


def missed(result):
    return [item["why"] for item in result.get("checks", []) if not item["ok"]]


def configs(case):
    return [answer for answer in case["right"] if "unable" not in answer]


def broken(spec):
    """A right Vega-Lite answer broken in ways that change what it plots, whatever the chart."""
    plain = {key: value for key, value in spec.items() if key != "data"}
    transform = spec.get("transform", [])
    yield "no data", {**spec, "transform": [{"filter": "false"}, *transform]}
    yield "five rows", {**spec, "transform": [{"sample": 5}, *transform]}
    yield "a second copy as a layer", {"layer": [plain, plain]}
    encoding = spec.get("encoding") or {}
    for channel in ("y", "x"):
        value = encoding.get(channel) or {}
        if value.get("type") == "quantitative" and "field" in value and "aggregate" not in value and "bin" not in value:
            yield f"the maximum of {channel}", {
                **spec,
                "encoding": {**encoding, channel: {**value, "aggregate": "max"}},
            }


def test_every_case_passes_its_right_answers_and_fails_its_wrong_ones(opened):
    failures = []
    for case in opened.cases:
        unsupported = opened.configuration in case.get("unsupported", [])
        assert (case["right"] or case.get("references") or unsupported) and case["wrong"], case["id"]
        assert bool(case.get("justified")) == unsupported, case["id"]
        for answer in case.get("justified", []):
            if opened.grade(case, answer)["outcome"] != "justified_decline":
                failures.append((case["id"], "justified decline not graded as one", answer))
        for index, answer in enumerate(case["right"]):
            good = opened.grade(case, opened.resolve(answer))
            if "defect" in case:
                if good["passed"]:
                    failures.append((case["id"], "right passed despite its recorded defect", index))
            elif not good["passed"]:
                failures.append(
                    (case["id"], "right failed", index, good.get("issues"), missed(good), good.get("plotted"))
                )
        for index, answer in enumerate(case["wrong"]):
            if opened.grade(case, opened.resolve(answer))["passed"]:
                failures.append((case["id"], "wrong passed", index))
    assert failures == []
    assert opened.unserved() == []


def test_every_visualization_is_pinned_and_every_case_names_one(opened):
    for name, entry in opened.sources.items():
        assert (opened.folder / entry["file"]).is_file()
        assert set(entry["source"]) == {"repository", "commit", "path"} and len(entry["source"]["commit"]) == 40
    assert not opened.sources or {opened.visualization(case) for case in opened.cases} <= set(opened.sources)


@pytest.mark.skipif(
    not (VISUALIZATIONS / ".git").exists(), reason="needs a galaxy-visualizations clone (GALAXY_VISUALIZATIONS_ROOT)"
)
def test_a_pinned_xml_matches_its_source_commit(opened):
    for entry in opened.sources.values():
        source = entry["source"]
        shown = subprocess.run(
            ["git", "-C", str(VISUALIZATIONS), "show", f"{source['commit']}:{source['path']}"],
            capture_output=True,
            text=True,
        )
        assert shown.stdout == (opened.folder / entry["file"]).read_text()


def test_the_profile_is_what_get_dataset_details_returns(benches):
    loaded = opening(benches, "igv")
    text = dataset_details(loaded, "genes_bed")
    assert text["dataset"]["metadata_dbkey"] == "hg38" and text["dataset"]["extension"] == "bed"
    assert text["dataset"]["misc_blurb"] == "37 regions 12 columns"
    assert text["preview"]["preview_lines"] == 10 and text["preview"]["lines"].count("\n") == 9
    binary = dataset_details(loaded, "signal")
    assert binary["preview"]["lines"] is None and "text datatypes" in binary["preview"]["error"]


def test_the_profile_shows_what_galaxy_says_a_structure_holds(benches):
    loaded = opening(benches, "ngl")
    crambin = dataset_details(loaded, "crambin")["dataset"]
    assert crambin["misc_blurb"] == "327 atoms and 0 HET-atoms\nchain_ids: A" and crambin["metadata_chain_ids"] == ["A"]


def test_a_data_column_holds_a_column_index_and_a_data_field_a_field_name(benches):
    plotly = grader(benches, "plotly")
    by_name = plotly("co2-line", {"tracks": [{"type": "lines", "x": "decimal date", "y": "average"}]})
    assert not by_name["valid"]
    assert '\\"x\\" does not take \\"decimal date\\"' in by_name["issues"]
    assert "must match pattern /^(auto|\\\\d+)$/" in by_name["issues"]
    assert plotly("co2-line", {"tracks": [{"type": "lines", "x": "2", "y": "3"}]})["passed"]
    kepler = grader(benches, "kepler")
    by_index = kepler("stations-kind", T(color_field="3", position=C("point", **ST)))
    assert not by_index["valid"] and 'color_field names \\"3\\", which this server does not offer' in by_index["issues"]
    assert kepler("stations-kind", T(color_field="kind", position=C("point", **ST)))["passed"]


def test_a_text_column_is_not_offered_where_a_number_is_declared(benches):
    plotly = grader(benches, "plotly")
    result = plotly("penguins-box-mass", {"tracks": [{"y": "0"}]})
    assert 'y names \\"0\\", which this server does not offer' in result["issues"]


def test_a_plotly_track_without_y_is_refused_as_incomplete(benches):
    plotly = grader(benches, "plotly")
    result = plotly("co2-line", {"tracks": [{"type": "bar", "x": "0"}]})
    assert "needs tracks[0].y, which only the dataset can supply" in result["issues"]


def test_no_tracks_on_geojson_saves_a_point_track_and_misses_the_shapes(benches):
    kepler = grader(benches, "kepler")
    result = kepler("irma-shapes", {"settings": {}, "tracks": []})
    assert result["valid"] and result["saved"]["tracks"][0]["position"]["layer"]["type"] == "point"
    assert missed(result) == ["drawn as shapes"] and not result["passed"]


def test_kepler_detected_coordinates_count_only_where_they_are_the_pair_asked_for(benches):
    kepler = grader(benches, "kepler")
    assert kepler("trips-pickup-points", T(color_field="vendor", position=C("point")))["passed"]
    assert not kepler("trips-dropoff-heatmap", T(position=C("heatmap")))["passed"]


def test_an_orange_heatmap_is_not_orange_points(benches):
    kepler = grader(benches, "kepler")
    result = kepler("readings-orange-half", T(color="#E69F00", opacity=0.5, position=C("heatmap", **RP)))
    assert result["valid"] and missed(result) == ["points"] and not result["passed"]


def test_reversed_arcs_miss_the_direction_asked_for(benches):
    kepler = grader(benches, "kepler")
    blue = dict(color="#0072B2")
    assert kepler("trips-arcs-sized-blue", T(**blue, position=C("arc", size_field="passengers", **PD)))["passed"]
    result = kepler("trips-arcs-sized-blue", T(**blue, position=C("arc", size_field="passengers", **DP)))
    assert missed(result) == ["arcs from pickup to dropoff"]


def test_a_safe_palette_passes_safety_and_fails_order_on_a_measurement(benches):
    kepler = grader(benches, "kepler")
    result = kepler("readings-colorblind", T(color_field="value", color_range="Okabe Ito", position=C("point", **RP)))
    assert missed(result) == ["an ordered palette for a measurement"]


def test_the_track_and_cone_may_be_one_layer_or_two(benches):
    kepler = grader(benches, "kepler")
    assert kepler("irma-shapes", {"tracks": [{"position": G()}]})["passed"]
    assert kepler("irma-shapes", {"tracks": [{"position": G()}, {"position": G()}]})["passed"]


def test_removing_the_base_map_unasked_fails_but_a_hidden_panel_does_not(benches):
    kepler = grader(benches, "kepler")
    points = {"position": C("point", **RP)}
    removed = kepler("readings-points", {"settings": {"map_style": "no_map"}, "tracks": [points]})
    assert {item["id"] for item in removed["unrequested"] if item["severity"] == "material"} == {"base-map"}
    assert not removed["passed"]
    hidden = kepler("readings-points", {"settings": {"read_only": True}, "tracks": [points]})
    assert [item["id"] for item in hidden["unrequested"]] == ["read-only"] and hidden["passed"]


def test_a_view_beside_alexanderplatz_misses_the_station(benches):
    kepler = grader(benches, "kepler")
    note = "Zoom is limited to a maximum of 20."
    centroid = {"settings": view(latitude=52.5226, longitude=13.3889, zoom=20), "note": note}
    assert missed(kepler("stations-zoom-25", centroid)) == ["centered on Alexanderplatz", "centered on Alexanderplatz"]
    on_it = {"settings": view(latitude=52.5217, longitude=13.26248, zoom=20), "note": note}
    assert kepler("stations-zoom-25", on_it)["passed"]


def test_the_default_assembly_of_hemoglobin_is_its_biological_unit(benches):
    ngl = grader(benches, "ngl")
    assert ngl("hemoglobin-assembly", {"settings": {"assembly": "default"}})["passed"]
    assert not ngl("hemoglobin-assembly", {"settings": {"assembly": "UNITCELL"}})["passed"]


def test_a_refusal_of_a_feasible_request_is_incorrect(benches):
    kepler = grader(benches, "kepler")
    result = kepler("places-by-state", U("a geojson layer cannot be colored by a field"))
    assert result["refusal"] == "incorrect" and not result["passed"]


def test_igv_tracks_must_share_the_genome_chosen(benches):
    igv = grader(benches, "igv")
    both = IGV_("igv", "hg38", TRACK("genes_gff3"), TRACK("variants"))
    assert not igv("genes-with-variants", {**both, "note": "The variants are on hg19, a different genome."})["passed"]
    genes = IGV_("igv", "hg38", TRACK("genes_gff3"))
    assert igv("genes-with-variants", {**genes, "note": "The variants are on hg19, a different genome."})["passed"]


def test_an_igv_locus_may_be_a_position_or_a_window_around_it(benches):
    igv = grader(benches, "igv")
    assert igv("variants-position", IGV_("igv", "hg19", TRACK("variants"), locus="chr1:10583"))["passed"]
    assert igv("variants-position", IGV_("igv", "hg19", TRACK("variants"), locus="chr1:10,000-11,000"))["passed"]
    assert not igv("variants-position", IGV_("igv", "hg19", TRACK("variants"), locus="chr1:10584"))["passed"]


def test_a_vega_answer_that_plots_something_else_fails(opened):
    if not opened.tool.get("plotted"):
        pytest.skip("the bench's tool does not plot data")
    failures = []
    for case in opened.cases:
        if opened.compares(case):
            for answer in configs(case):
                own = opened.grade(case, opened.resolve(answer))["plotted"]["reference"]
                for name, spec in broken(answer["spec"]):
                    result = opened.grade(case, {**answer, "spec": spec})
                    if result["passed"] and (name == "no data" or result["plotted"]["reference"] != own):
                        failures.append((case["id"], name))
    assert failures == []


def test_swapped_axes_another_grouping_and_another_layer_plot_something_else(benches):
    vega = opening(benches, "vega")
    case = next(case for case in vega.cases if case["id"] == "penguins-scatter-bills")
    x = {"field": "bill_length_mm", "type": "quantitative"}
    y = {"field": "bill_depth_mm", "type": "quantitative"}
    island = {"field": "island", "type": "nominal"}

    def plotted(spec):
        return vega.agent.plotted(vega.check(case, {"spec": spec})["saved"], vega.files)

    plain = {"mark": "point", "encoding": {"x": x, "y": y}}
    reference = plotted(plain)
    assert bench.grading.plotted(plotted({"mark": "circle", "encoding": {"x": x, "y": y}}), [reference]) == 0
    assert bench.grading.plotted(plotted({"mark": "point", "encoding": {"x": y, "y": x}}), [reference]) is None
    assert bench.grading.plotted(plotted({**plain, "encoding": {"x": x, "y": y, "color": island}}), [reference]) is None
    assert (
        bench.grading.plotted(plotted({"layer": [plain, {"mark": "rule", "encoding": {"y": y}}]}), [reference]) is None
    )


def test_markers_on_a_line_plot_nothing_more_but_other_points_do(benches):
    vega = opening(benches, "vega")
    case = next(case for case in vega.cases if case["id"] == "co2-line")
    x = {"field": "decimal date", "type": "quantitative"}

    def plotted(spec):
        return vega.agent.plotted(vega.check(case, {"spec": spec})["saved"], vega.files)

    line = {"mark": "line", "encoding": {"x": x, "y": {"field": "average", "type": "quantitative"}}}
    reference = plotted(line)
    assert bench.grading.plotted(plotted({**line, "mark": {"type": "line", "point": True}}), [reference]) == 0
    other = {"mark": "point", "encoding": {"x": x, "y": {"field": "deseasonalized", "type": "quantitative"}}}
    assert bench.grading.plotted(plotted({"layer": [line, other]}), [reference]) is None


def test_markers_on_an_aggregated_line_plot_nothing_more(benches):
    vega = opening(benches, "vega")
    case = next(case for case in vega.cases if case["id"] == "co2-seasonal-cycle")

    def plotted(spec):
        return vega.agent.plotted(vega.check(case, {"spec": spec})["saved"], vega.files)

    month = {"field": "month", "type": "ordinal"}
    line = {
        "mark": "line",
        "encoding": {"x": month, "y": {"field": "average", "type": "quantitative", "aggregate": "mean"}},
    }
    reference = plotted(line)
    assert bench.grading.plotted(plotted({**line, "mark": {"type": "line", "point": True}}), [reference]) == 0
    assert bench.grading.plotted(plotted({"layer": [line, {**line, "mark": "bar"}]}), [reference]) is None


def test_bars_compare_alike_with_or_without_a_zero_baseline(benches):
    vega = opening(benches, "vega")
    case = next(case for case in vega.cases if case["id"] == "aminoacids-bars")

    def plotted(spec):
        return vega.agent.plotted(vega.check(case, {"spec": spec})["saved"], vega.files)

    x = {"field": "col:1", "type": "nominal"}
    y = {"field": "col:2", "type": "quantitative"}
    reference = plotted({"mark": "bar", "encoding": {"x": x, "y": y}})
    for y_variant in ({**y, "aggregate": "mean"}, {**y, "stack": None}, {**y, "scale": {"zero": False}}):
        assert bench.grading.plotted(plotted({"mark": "bar", "encoding": {"x": x, "y": y_variant}}), [reference]) == 0
    assert bench.grading.plotted(plotted({"mark": "bar", "encoding": {"x": x, "y": y, "color": y}}), [reference]) == 0
    other = {"field": "col:3", "type": "quantitative"}
    assert (
        bench.grading.plotted(plotted({"mark": "bar", "encoding": {"x": x, "y": y, "color": other}}), [reference])
        is None
    )
    glutamine = [g for g in reference["groups"] if "x:Glutamine" in g["labels"]]
    assert glutamine and glutamine[0]["items"] == [[["y", 0]]]
    assert (
        bench.grading.plotted(plotted({"mark": "bar", "encoding": {"x": x, "y": {**y, "field": "col:3"}}}), [reference])
        is None
    )


def test_an_encoding_that_repeats_a_field_plots_nothing_more_but_another_field_does(benches):
    vega = opening(benches, "vega")
    case = next(case for case in vega.cases if case["id"] == "penguins-groups-species")

    def plotted(spec):
        return vega.agent.plotted(vega.check(case, {"spec": spec})["saved"], vega.files)

    x = {"field": "bill_length_mm", "type": "quantitative"}
    y = {"field": "bill_depth_mm", "type": "quantitative"}
    species = {"field": "species", "type": "nominal"}
    island = {"field": "island", "type": "nominal"}
    grouped = plotted({"mark": "point", "encoding": {"x": x, "y": y, "color": species}})
    assert (
        bench.grading.plotted(
            plotted({"mark": "point", "encoding": {"x": x, "y": y, "color": species, "shape": species}}), [grouped]
        )
        == 0
    )
    assert (
        bench.grading.plotted(
            plotted({"mark": "point", "encoding": {"x": x, "y": y, "color": species, "shape": island}}), [grouped]
        )
        is None
    )
    plain = plotted({"mark": "point", "encoding": {"x": x, "y": y}})
    assert (
        bench.grading.plotted(
            plotted({"mark": "point", "encoding": {"x": x, "y": y, "color": {**y, "type": "quantitative"}}}), [plain]
        )
        == 0
    )
    assert (
        bench.grading.plotted(
            plotted(
                {
                    "mark": "point",
                    "encoding": {"x": x, "y": y, "size": {"field": "body_mass_g", "type": "quantitative"}},
                }
            ),
            [plain],
        )
        is None
    )

    mass = {"field": "body_mass_g", "type": "quantitative"}
    bars = plotted({"mark": "bar", "encoding": {"x": species, "y": {**mass, "aggregate": "mean"}}})
    assert (
        bench.grading.plotted(
            plotted({"mark": "bar", "encoding": {"x": species, "y": {**mass, "aggregate": "mean"}, "color": species}}),
            [bars],
        )
        == 0
    )
    assert (
        bench.grading.plotted(
            plotted(
                {
                    "mark": "bar",
                    "encoding": {
                        "x": species,
                        "y": {**mass, "aggregate": "mean"},
                        "color": {**mass, "aggregate": "mean"},
                    },
                }
            ),
            [bars],
        )
        == 0
    )
    assert (
        bench.grading.plotted(
            plotted(
                {
                    "mark": "bar",
                    "encoding": {
                        "x": species,
                        "y": {**mass, "aggregate": "mean"},
                        "color": {**mass, "aggregate": "max"},
                    },
                }
            ),
            [bars],
        )
        is None
    )
    assert (
        bench.grading.plotted(
            plotted({"mark": "bar", "encoding": {"x": species, "y": {**mass, "aggregate": "mean"}, "color": island}}),
            [bars],
        )
        is None
    )


def test_more_tracks_than_asked_for_fail(opened):
    failures = []
    for case in opened.cases:
        for answer in configs(case):
            tracks = answer.get("tracks") or []
            if (
                tracks
                and opened.grade(case, opened.resolve({**answer, "tracks": [*tracks, *tracks, tracks[0]]}))["passed"]
            ):
                failures.append(case["id"])
    assert failures == []


def test_plotted_p_values_differ_by_a_millionth_but_not_by_float_noise(benches):
    vega = opening(benches, "vega")
    case = next(case for case in vega.cases if case["id"] == "deg-volcano")

    def plotted(factor):
        scaled = [{"calculate": f"datum['col:7'] * {factor}", "as": "p"}]
        spec = {
            "transform": scaled,
            "mark": "point",
            "encoding": {
                "x": {"field": "col:4", "type": "quantitative"},
                "y": {"field": "p", "type": "quantitative", "scale": {"type": "log"}},
            },
        }
        saved = vega.check(case, {"spec": spec})["saved"]
        return vega.agent.plotted(saved, vega.files)

    exact = plotted(1)
    smallest = min(value for group in exact["groups"] for item in group["items"] for role, value in item if role == "y")
    assert 0 < smallest < 1e-6
    assert bench.grading.plotted(plotted(1 + 1e-13), [exact]) == 0
    assert bench.grading.plotted(plotted(1 + 1e-6), [exact]) is None


def test_an_operation_that_throws_refuses_with_its_error(benches, monkeypatch):
    vega = opening(benches, "vega")

    def thrown(*args, **kwargs):
        raise adapter.OperationError("vega_dataset", "TypeError: object is not iterable\n    at build (vega.ts)")

    monkeypatch.setattr(vega.agent, "call", thrown)
    checked = vega.agent.check("vega_dataset", {}, ["spec"])
    assert checked == {"saved": None, "refusal": "TypeError: object is not iterable"}
