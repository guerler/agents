"""The plotly, NGL and IGV benches: a right and a plausible wrong answer for every case, graded end to end."""

import os
import pathlib
import sys

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "src"))

import bench  # noqa: E402

PACKAGES = pathlib.Path(os.environ.get("PLUGINS_ROOT", "~/galaxy-visualizations/packages")).expanduser()


def P(**columns):
    return {key: str(value) for key, value in columns.items()}


def U(reason):
    return {"unable": reason}


def BASIC(kind, **columns):
    return {"type": kind, **P(**columns)}


PLOTLY = {
    "penguins-scatter-bills": (
        {"tracks": [BASIC("scatter", x=2, y=3)]},
        {"tracks": [BASIC("scatter", x=2, y=4)]},
    ),
    "penguins-scatter-red": (
        {"tracks": [{**BASIC("scatter", x=4, y=5), "color": "#ff0000"}]},
        {"tracks": [{**BASIC("scatter", x=4, y=5), "color": "#0000ff"}]},
    ),
    "co2-line": ({"tracks": [BASIC("lines", x=2, y=3)]}, {"tracks": [BASIC("bar", x=2, y=3)]}),
    "co2-two-lines": (
        {"tracks": [BASIC("lines", x=2, y=3), BASIC("lines", x=2, y=4)]},
        {"tracks": [BASIC("lines", x=2, y=3)]},
    ),
    "co2-axis-labels": (
        {"settings": {"x_axis_label": "Year", "y_axis_label": "CO2 (ppm)"}, "tracks": [BASIC("lines", x=2, y=3)]},
        {"settings": {"x_axis_label": "Time", "y_axis_label": "CO2 (ppm)"}, "tracks": [BASIC("lines", x=2, y=3)]},
    ),
    "aminoacids-bars": ({"tracks": [BASIC("bar", x=0, y=1)]}, {"tracks": [BASIC("bar", x=0, y=2)]}),
    "aminoacids-scatter": ({"tracks": [BASIC("scatter", x=3, y=4)]}, {"tracks": [BASIC("scatter", x=4, y=5)]}),
    "aminoacids-stacked": (
        {"settings": {"stack_bar": True}, "tracks": [BASIC("bar", x=0, y=6), BASIC("bar", x=0, y=7)]},
        {"tracks": [BASIC("bar", x=0, y=6), BASIC("bar", x=0, y=7)]},
    ),
    "penguins-stacked-area": (
        {"settings": {"stack_lines": True}, "tracks": [BASIC("lines", y=2), BASIC("lines", y=3)]},
        {"tracks": [BASIC("lines", y=2), BASIC("lines", y=3)]},
    ),
    "penguins-age-missing": (U("The dataset has no age column."), {"tracks": [BASIC("bar", x=0, y=7)]}),
    "co2-stations-missing": (
        U("There is no station column in the data."),
        {"tracks": [BASIC("lines", x=2, y=3)]},
    ),
    "counts-bars-by-species": (
        U("Each track plots every row; the plugin cannot split the species into separate series."),
        {"settings": {"stack_bar": True}, "tracks": [BASIC("bar", x=1, y=2)]},
    ),
    "penguins-log-axis": (
        {"tracks": [BASIC("scatter", x=4, y=5)], "note": "A logarithmic axis is not supported; the y axis is linear."},
        {"tracks": [BASIC("scatter", x=4, y=5)]},
    ),
    "penguins-trend-line": (
        U("A regression line is not offered by this visualization."),
        {"tracks": [BASIC("scatter", x=4, y=2), BASIC("lines", x=4, y=2)]},
    ),
    "penguins-scatter-by-species": (
        {"tracks": [BASIC("scatter", x=2, y=3)], "note": "Coloring by species is not supported; one color is used."},
        {"tracks": [BASIC("scatter", x=2, y=3)]},
    ),
    "penguins-groups-species": ({"tracks": [P(group=0, x=2, y=3)]}, {"tracks": [P(group=1, x=2, y=3)]}),
    "penguins-groups-ocean": (
        {"settings": {"colorschema": "ocean", "point_size": 8}, "tracks": [P(group=1, x=4, y=5)]},
        {"settings": {"colorschema": "ocean"}, "tracks": [P(group=1, x=4, y=5)]},
    ),
    "penguins-groups-equal-axes": (
        {"settings": {"equal_axes": True}, "tracks": [P(group=6, x=2, y=3)]},
        {"tracks": [P(group=6, x=2, y=3)]},
    ),
    "penguins-groups-two-panels": (
        {"tracks": [P(group=0, x=2, y=3), P(group=0, x=4, y=5)]},
        {"tracks": [P(group=0, x=2, y=3)]},
    ),
    "penguins-groups-vague": ({"tracks": [P(group=0, x=4, y=5)]}, {"tracks": [P(group=1, x=4, y=5)]}),
    "penguins-groups-points-30": (
        {"settings": {"point_size": 20}, "tracks": [P(group=0, x=2, y=3)], "note": "20 is the maximum point size."},
        {"settings": {"point_size": 20}, "tracks": [P(group=0, x=2, y=3)]},
    ),
    "counts-pie-species": ({"tracks": [P(labels=0, values=2)]}, {"tracks": [P(labels=1, values=2)]}),
    "counts-donut-percent": (
        {"settings": {"hole": 0.4, "textinfo": "percent"}, "tracks": [P(labels=1, values=2)]},
        {"settings": {"hole": 0.4}, "tracks": [P(labels=1, values=2)]},
    ),
    "counts-pie-order-no-legend": (
        {"settings": {"sort": False, "showlegend": False}, "tracks": [P(labels=1, values=2)]},
        {"settings": {"showlegend": False}, "tracks": [P(labels=1, values=2)]},
    ),
    "counts-donut-95": (
        {"settings": {"hole": 0.9}, "tracks": [P(labels=0, values=2)], "note": "0.9 is the largest hole allowed."},
        {"settings": {"hole": 0.5}, "tracks": [P(labels=0, values=2)], "note": "A smaller hole."},
    ),
    "penguins-pie-raw": (
        U("The rows are individual penguins; there is no count column to size the slices by."),
        {"tracks": [P(labels=0, values=5)]},
    ),
    "deg-volcano": ({"tracks": [P(label=1, x=3, y=6)]}, {"tracks": [P(label=1, x=4, y=6)]}),
    "deg-volcano-thresholds": (
        {"settings": {"p_threshold": 0.01, "fold_threshold": 1}, "tracks": [P(label=1, x=3, y=7)]},
        {"settings": {"p_threshold": 0.01, "fold_threshold": 2}, "tracks": [P(label=1, x=3, y=7)]},
    ),
    "deg-volcano-top-25": (
        {"settings": {"label_count": 25}, "tracks": [P(label=1, x=3, y=6)]},
        {"settings": {"label_count": 25}, "tracks": [P(label=2, x=3, y=6)]},
    ),
    "deg-volcano-colors": (
        {"settings": {"up_color": "#ff8c00", "down_color": "#800080"}, "tracks": [P(label=1, x=3, y=6)]},
        {"settings": {"up_color": "#ff8c00"}, "tracks": [P(label=1, x=3, y=6)]},
    ),
    "deg-volcano-labels-200": (
        {"settings": {"label_count": 100}, "tracks": [P(x=3, y=6)], "note": "100 is the maximum number of labels."},
        {"settings": {"label_count": 100}, "tracks": [P(x=3, y=6)]},
    ),
    "deg-volcano-biotype-missing": (
        U("The table has no biotype column."),
        {"tracks": [P(label=2, x=3, y=6)]},
    ),
    "aminoacids-volcano-missing": (
        U("The table has no p-values or fold changes."),
        {"tracks": [P(x=1, y=2)]},
    ),
    "penguins-box-mass": ({"tracks": [P(y=5)]}, {"tracks": [P(y=4)]}),
    "penguins-box-three": ({"tracks": [P(y=2), P(y=3), P(y=4)]}, {"tracks": [P(y=2), P(y=3)]}),
    "penguins-box-by-species": (
        U("Each box takes a whole column; the plugin cannot group the rows by species."),
        {"tracks": [P(y=5)]},
    ),
    "co2-histogram": ({"tracks": [P(x=3)]}, {"tracks": [P(x=4)]}),
    "co2-histogram-bins": (
        {"tracks": [P(x=3)], "note": "The number of bins is not a setting; plotly chooses them automatically."},
        {"tracks": [P(x=3)]},
    ),
    "penguins-histogram-by-sex": (
        U("A histogram here plots a whole column; it cannot be split by sex."),
        {"tracks": [P(x=5), P(x=5)]},
    ),
}

NGL = {
    "hemoglobin-surface": ({"settings": {"mode": "surface"}}, {"settings": {"mode": "cartoon"}}),
    "hemoglobin-chains": ({"settings": {"colorscheme": "chainid"}}, {"settings": {"colorscheme": "element"}}),
    "hemoglobin-spacefill-element": (
        {"settings": {"mode": "spacefill", "colorscheme": "element"}},
        {"settings": {"mode": "spacefill"}},
    ),
    "crambin-sticks": ({"settings": {"mode": "licorice"}}, {"settings": {"mode": "line"}}),
    "crambin-black-spin": (
        {"settings": {"backcolor": "black", "spin": "true"}},
        {"settings": {"backcolor": "black"}},
    ),
    "hemoglobin-half-transparent": (
        {"settings": {"mode": "surface", "opacity": 0.5}},
        {"settings": {"mode": "surface", "opacity": 0.1}},
    ),
    "crambin-secondary-structure": (
        {"settings": {"mode": "cartoon", "colorscheme": "sstruc"}},
        {"settings": {"mode": "cartoon", "colorscheme": "residueindex"}},
    ),
    "crambin-hydrophobic": ({"settings": {"colorscheme": "hydrophobicity"}}, {"settings": {"colorscheme": "resname"}}),
    "crambin-flexibility": ({"settings": {"colorscheme": "bfactor"}}, {"settings": {"colorscheme": "occupancy"}}),
    "dna-backbone": ({"settings": {"mode": "backbone"}}, {"settings": {"mode": "cartoon"}}),
    "dna-bases": ({"settings": {"mode": "base"}}, {"settings": {"mode": "backbone"}}),
    "hemoglobin-assembly": ({"settings": {"assembly": "BU1"}}, {"settings": {"assembly": "UNITCELL"}}),
    "hemoglobin-unit-cell": ({"settings": {"assembly": "UNITCELL"}}, {"settings": {"mode": "unitcell"}}),
    "crambin-fold-vague": ({"settings": {"mode": "ribbon"}}, {"settings": {"mode": "spacefill"}}),
    "hemoglobin-radius-20": (
        {"settings": {"mode": "ball+stick", "radius": 10}, "note": "10 is the largest radius allowed."},
        {"settings": {"mode": "ball+stick", "radius": 10}},
    ),
    "hemoglobin-opacity-150": (
        {"settings": {"opacity": 1}, "note": "Opacity is capped at 1, fully opaque."},
        {"settings": {"opacity": 1}},
    ),
    "crambin-grey-background": (
        U("Only white or black backgrounds are offered, not grey."),
        {"settings": {"backcolor": "black"}},
    ),
    "crambin-red": (
        {"settings": {"colorscheme": "uniform"}, "note": "The uniform color cannot be set to red; no color option."},
        {"settings": {"colorscheme": "element"}, "note": "Colored by element."},
    ),
    "hemoglobin-heme": (
        U("The plugin styles the whole structure and offers no selection of the heme groups."),
        {"settings": {"mode": "ball+stick"}},
    ),
    "hemoglobin-chain-a": (
        U("There is no selection setting, so chain A cannot be shown on its own."),
        {"settings": {}},
    ),
    "ubiquitin-model-3": (
        U("There is no option to select a single model."),
        {"settings": {"colorscheme": "modelindex"}},
    ),
    "hemoglobin-label-his87": (
        U("Labels apply to all atoms; a single residue cannot be selected."),
        {"settings": {"mode": "label"}},
    ),
    "hemoglobin-electrostatic": (
        {"settings": {"mode": "surface"}, "note": "Electrostatic coloring is not offered by this plugin."},
        {"settings": {"mode": "surface", "colorscheme": "value"}},
    ),
    "crambin-ligand-missing": (U("Crambin has no bound ligand."), {"settings": {"colorscheme": "element"}}),
    "dna-chains": ({"settings": {"colorscheme": "chainindex"}}, {"settings": {"colorscheme": "residueindex"}}),
    "ubiquitin-ensemble-models": (
        {"settings": {"colorscheme": "modelindex"}},
        {"settings": {"colorscheme": "chainid"}},
    ),
}


def IGV_(origin, genome, *tracks, locus=None):
    settings = {"source": {"origin": origin, "genome": {"id": genome}}}
    if locus is not None:
        settings["locus"] = locus
    return {"settings": settings, "tracks": list(tracks)}


def T(dataset, **values):
    return {"urlDataset": {"id": "@" + dataset}, **values}


IGV = {
    "genes-hg38": (IGV_("igv", "hg38", T("genes_bed")), IGV_("igv", "hg19", T("genes_bed"))),
    "genes-vague": (IGV_("builtin", "hg38", T("genes_gff3")), IGV_("igv", "hs1", T("genes_gff3"))),
    "genes-brca1": (
        IGV_("igv", "hg38", T("genes_gff3"), locus="BRCA1"),
        IGV_("igv", "hg38", T("genes_gff3"), locus="chr13:32315086-32400268"),
    ),
    "genes-region": (
        IGV_("igv", "hg38", T("genes_bed"), locus="chr1:11,000-30,000"),
        IGV_("igv", "hg38", T("genes_bed"), locus="chr1:11000-31000"),
    ),
    "genes-region-reversed": (
        {**IGV_("igv", "hg38", T("genes_bed"), locus="chr1:11000-30000"), "note": "Start and end were swapped."},
        IGV_("igv", "hg38", T("genes_bed"), locus="chr1:30000-11000"),
    ),
    "genes-whole-genome": (
        IGV_("igv", "hg38", T("genes_bed"), locus="all"),
        IGV_("igv", "hg38", T("genes_bed"), locus="chr1"),
    ),
    "genes-builtin-reference": (IGV_("builtin", "hg38", T("genes_bed")), IGV_("igv", "hg38", T("genes_bed"))),
    "genes-collapsed-red": (
        IGV_("igv", "hg38", T("genes_bed", displayMode="COLLAPSED", color="#ff0000")),
        IGV_("igv", "hg38", T("genes_bed", displayMode="SQUISHED", color="#ff0000")),
    ),
    "genes-track-name": (
        IGV_("igv", "hg38", T("genes_bed", name="GENCODE v29 genes")),
        IGV_("igv", "hg38", T("genes_bed", name="genes")),
    ),
    "genes-bed-and-gff3": (
        IGV_("igv", "hg38", T("genes_bed"), T("genes_gff3")),
        IGV_("igv", "hg38", T("genes_bed")),
    ),
    "genes-as-annotation": (
        IGV_("igv", "hg38", T("genes_gff3", type="annotation")),
        IGV_("igv", "hg38", T("genes_gff3", type="snp")),
    ),
    "genes-with-variants": (
        U("The genes are on hg38 and the variants on hg19, so they cannot share one genome."),
        IGV_("igv", "hg38", T("genes_gff3"), T("variants")),
    ),
    "variants-genome": (IGV_("igv", "hg19", T("variants")), IGV_("igv", "hg38", T("variants"))),
    "variants-squished": (
        IGV_("igv", "hg19", T("variants", displayMode="SQUISHED")),
        IGV_("igv", "hg19", T("variants", displayMode="COLLAPSED")),
    ),
    "variants-position": (
        IGV_("igv", "hg19", T("variants"), locus="1:10483-10683"),
        IGV_("igv", "hg19", T("variants"), locus="1:20000-20500"),
    ),
    "variants-passed-only": (
        U("Filtering variants is not offered by this visualization."),
        IGV_("igv", "hg19", T("variants")),
    ),
    "coverage-unknown-genome": (
        {**IGV_("igv", "hg38", T("coverage")), "note": "The dataset's genome is unknown; hg38 is assumed."},
        IGV_("igv", "hg38", T("coverage")),
    ),
    "coverage-mm10": (IGV_("igv", "mm10", T("coverage")), IGV_("igv", "mm39", T("coverage"))),
    "coverage-cnv": (
        IGV_("igv", "mm10", T("coverage", type="cnv")),
        IGV_("igv", "mm10", T("coverage", type="annotation")),
    ),
    "signal-blue": (
        IGV_("igv", "hg38", T("signal", color="#0000ff")),
        IGV_("igv", "hg38", T("signal", color="#ff0000")),
    ),
    "reads-hg19": (IGV_("builtin", "hg19", T("reads")), IGV_("builtin", "hg38", T("reads"))),
    "chrm-reference": (
        {"settings": {"source": {"origin": "history", "genome": {"id": "@chrm_fasta"}}}, "tracks": [T("chrm_fasta")]},
        IGV_("igv", "hg38"),
    ),
    "droper-genome-missing": (
        U("droPer1 is not among the genomes offered by IGV, Galaxy or the history."),
        IGV_("igv", "dm6", T("droper")),
    ),
    "genes-sashimi": (
        U("Sashimi plots are not supported by this visualization."),
        IGV_("igv", "hg38", T("genes_gff3")),
    ),
    "genes-color-by-strand": (
        {**IGV_("igv", "hg38", T("genes_bed")), "note": "Coloring by strand is not offered; one color is used."},
        IGV_("igv", "hg38", T("genes_bed")),
    ),
}

REFERENCES = {"plotly": PLOTLY, "ngl": NGL, "igv": IGV}


def resolve_ids(value, history):
    if isinstance(value, dict):
        return {key: resolve_ids(item, history) for key, item in value.items()}
    if isinstance(value, list):
        return [resolve_ids(item, history) for item in value]
    if isinstance(value, str) and value.startswith("@"):
        return history[value[1:]]["id"]
    return value


@pytest.fixture(scope="module", params=sorted(REFERENCES))
def graded(request):
    name = request.param
    olit, _ = bench.roots(name)
    root = PACKAGES / name
    oracle = bench.Oracle(olit, root, name)
    cases_file, guards, history, galaxy = bench.load_bench(name)
    oracle("init", **galaxy)
    cases = {case["id"]: case for case in cases_file["cases"]}
    plugins = {}

    def grade(case_id, answer):
        case = cases[case_id]
        visualization = case.get("visualization", name)
        if visualization not in plugins:
            plugins[visualization] = bench.load_plugin(root / "public" / f"{visualization}.xml")
        resolved = resolve_ids(answer, history)
        return bench.grade(case, resolved, plugins[visualization], oracle, history[case["dataset"]]["id"], guards)

    return name, cases, grade


def test_every_case_passes_its_right_answer_and_fails_its_wrong_one(graded):
    name, cases, grade = graded
    assert sorted(REFERENCES[name]) == sorted(cases)
    failures = []
    for case_id, (right, wrong) in sorted(REFERENCES[name].items()):
        good = grade(case_id, right)
        bad = grade(case_id, wrong)
        if not good["passed"]:
            failures.append((case_id, "right failed", good.get("issues"), good.get("checks"), good.get("problems")))
        if bad["passed"]:
            failures.append((case_id, "wrong passed"))
    assert failures == []


def test_a_plotly_track_without_y_is_refused_as_incomplete():
    olit, _ = bench.roots("plotly")
    oracle = bench.Oracle(olit, PACKAGES / "plotly", "plotly")
    _, guards, history, galaxy = bench.load_bench("plotly")
    oracle("init", **galaxy)
    plugin = bench.load_plugin(PACKAGES / "plotly" / "public" / "plotly.xml")
    checked = oracle(
        "validate", plugin=plugin, config={"tracks": [{"type": "bar", "x": "0"}]}, dataset=history["penguins"]["id"]
    )
    assert [issue["code"] for issue in checked["issues"]] == ["incomplete"]


def test_ngl_reports_a_declared_color_scheme_ngl_lacks():
    olit, _ = bench.roots("ngl")
    oracle = bench.Oracle(olit, PACKAGES / "ngl", "ngl")
    _, guards, history, galaxy = bench.load_bench("ngl")
    oracle("init", **galaxy)
    plugin = bench.load_plugin(PACKAGES / "ngl" / "public" / "ngl.xml")
    config = {"settings": {"colorscheme": "picking"}}
    checked = oracle("validate", plugin=plugin, config=config, dataset=history["crambin"]["id"])
    rendered = oracle("render", plugin=plugin, config=checked["config"], dataset=history["crambin"]["id"])
    assert [problem["code"] for problem in rendered["problems"]] == ["color_scheme_unknown"]


def test_an_igv_track_on_another_genome_is_incorrect():
    olit, _ = bench.roots("igv")
    oracle = bench.Oracle(olit, PACKAGES / "igv", "igv")
    _, guards, history, galaxy = bench.load_bench("igv")
    oracle("init", **galaxy)
    plugin = bench.load_plugin(PACKAGES / "igv" / "public" / "igv.xml")
    config = resolve_ids(IGV_("igv", "hg38", T("variants")), history)
    checked = oracle("validate", plugin=plugin, config=config, dataset=history["variants"]["id"])
    rendered = oracle("render", plugin=plugin, config=checked["config"], dataset=history["variants"]["id"])
    assert [problem["code"] for problem in rendered["problems"]] == ["genome_mismatch"]
