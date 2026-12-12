"""Deterministic loading, which fills the format and numeric parsing a native spec leaves out from its dataset's Galaxy
record, and validation, which reports Vega's own errors and warnings for a native spec."""

import json
import os
import pathlib

import pytest

from bench import run as bench

OLIT = pathlib.Path(os.environ.get("OLIT_ROOT", "~/orbit/browser")).expanduser()

pytestmark = pytest.mark.skipif(
    not (OLIT / "dist" / "operations.mjs").is_file(),
    reason="needs an Olit checkout with its operations built (OLIT_ROOT, npm run build:session)",
)

RECOVERABLE = {"penguins", "penguin_counts", "co2", "aminoacids", "expression", "samples", "stations", "runs"}


@pytest.fixture(scope="module")
def plain():
    loaded = bench.Bench("vega", "native", assist=("checking",))
    yield loaded
    loaded.close()


@pytest.fixture(scope="module")
def assisted():
    loaded = bench.Bench("vega", "native", assist=("loading", "checking"))
    yield loaded
    loaded.close()


def source(key, **format):
    data = {"url": f"/api/datasets/@{key}/display"}
    return {**data, "format": format} if format else data


def chart(key, x, **format):
    return {"data": source(key, **format), "mark": "point", "encoding": {"x": {"field": x, "type": "quantitative"}}}


def filled(bench_, spec):
    return bench_.evaluate(bench_.resolve(spec))["loading"]


def references(bench_):
    for case in bench_.cases:
        if not case.get("phrasing_of") and "size-boundary" not in case.get("tags", []):
            for answer in bench.configs(case.get("references", case.get("right", []))):
                if isinstance(answer.get("spec"), dict) and "data" in answer["spec"]:
                    yield case, bench_.resolve(answer["spec"])


def without_format(node):
    if isinstance(node, dict):
        return {
            key: without_format(value)
            for key, value in node.items()
            if not (key == "format" and isinstance(node.get("url"), str))
        }
    if isinstance(node, list):
        return [without_format(value) for value in node]
    return node


def formats(entries):
    return [entry["format"] for entry in entries if "format" in entry]


def parses(entries):
    return {name: kind for entry in entries for name, kind in entry.get("parse", {}).items()}


def test_a_missing_format_is_filled_from_the_datatype_and_a_given_one_is_kept(assisted):
    assert formats(filled(assisted, chart("penguins", "bill_length_mm"))) == [{"type": "csv"}]
    assert formats(filled(assisted, chart("samples", "reads"))) == [{"type": "tsv"}]
    assert formats(filled(assisted, chart("signal", "col:2"))) == [{"type": "tsv"}]
    assert formats(filled(assisted, chart("stations", "riders"))) == [{"type": "csv"}]
    assert formats(filled(assisted, chart("countries", "x"))) == [{"type": "json"}]
    assert formats(filled(assisted, chart("penguins", "bill_length_mm", type="tsv"))) == []
    assert formats(filled(assisted, chart("penguins", "bill_length_mm", delimiter="\t"))) == [{"type": "csv"}]


def test_numeric_parsing_is_filled_only_where_the_spec_gives_none(assisted):
    assert parses(filled(assisted, chart("penguins", "bill_length_mm")))["body_mass_g"] == "number"
    assert parses(filled(assisted, chart("penguins", "bill_length_mm", type="csv")))["year"] == "number"
    assert parses(filled(assisted, chart("penguins", "x", type="csv", parse={"year": "string"}))) == {}
    assert parses(filled(assisted, chart("penguins", "x", type="csv", parse=None))) == {}
    assert parses(filled(assisted, chart("penguins", "x", type="tsv"))) == {}


def test_parsing_follows_galaxy_column_names_and_types_and_skips_tables_galaxy_reads_without_a_header(assisted):
    assert set(parses(filled(assisted, chart("expression", "x")))) == {"base.mean", "log2.fold.change", "p.value"}
    assert set(parses(filled(assisted, chart("samples", "x")))) == {"reads", "gc_content"}
    assert "Hydrophobicity" in parses(filled(assisted, chart("aminoacids", "x")))
    assert "# Aminoacid" not in parses(filled(assisted, chart("aminoacids", "x")))
    for key in ("deg", "signal", "genes_bed", "variants"):
        assert parses(filled(assisted, chart(key, "x"))) == {}, key


def test_a_dotted_column_is_parsed_without_rewriting_a_field_reference(plain, assisted):
    case = next(case for case in assisted.cases if case["id"] == "expression-top-genes")
    spec = {
        "data": source("expression"),
        "transform": [
            {"window": [{"op": "rank", "as": "rank"}], "sort": [{"field": "base\\.mean", "order": "descending"}]},
            {"filter": "datum.rank <= 10"},
        ],
        "mark": "bar",
        "encoding": {"x": {"field": "gene", "type": "nominal"}, "y": {"field": "base\\.mean", "type": "quantitative"}},
    }
    answer = {"spec": assisted.resolve(spec)}
    assert assisted.grade(case, answer)["passed_common"]
    assert not plain.grade(case, answer)["passed_common"]


def test_loading_never_changes_what_a_reference_plots_and_no_reference_raises_an_error(plain, assisted):
    changed, flagged, unmatched = [], [], []
    for case, spec in references(assisted):
        before = plain.evaluate(spec)
        after = assisted.evaluate(spec)
        if before.get("groups") != after.get("groups") or formats(after["loading"]):
            changed.append(case["id"])
        if after["checks"]["errors"]:
            flagged.append((case["id"], after["checks"]["errors"]))
        if after["unmatched"]:
            unmatched.append((case["id"], after["unmatched"]))
    assert (changed, flagged, unmatched) == ([], [], [])


def test_loading_recovers_a_reference_without_format_unless_it_needs_what_metadata_does_not_decide(plain, assisted):
    missed = []
    for case, spec in references(assisted):
        bare = without_format(spec)
        given = [item["format"] for item in bench_sources(spec) if "format" in item]
        if bare != spec and plain.grade(case, {"spec": spec})["passed_common"]:
            again = assisted.grade(case, {"spec": bare})["passed_common"]
            keys = {key for key in assisted.history if f"/{assisted.history[key]['id']}/" in json.dumps(spec)}
            beyond = any(set(item) - {"type", "delimiter", "parse"} for item in given)
            if beyond and again or not beyond and keys <= RECOVERABLE and not again:
                missed.append((case["id"], sorted(keys), again))
    assert missed == []


def bench_sources(node):
    if isinstance(node, dict):
        if isinstance(node.get("url"), str):
            yield node
        for value in node.values():
            yield from bench_sources(value)
    elif isinstance(node, list):
        for value in node:
            yield from bench_sources(value)


def test_validation_reports_vega_errors_as_vega_words_them(plain):
    def checks(spec):
        return plain.evaluate(plain.resolve(spec))["checks"]

    logged = checks(
        {
            "data": source("penguins", type="csv"),
            "transform": [{"calculate": "log10(datum.body_mass_g)", "as": "mass"}],
            "mark": "point",
            "encoding": {"x": {"field": "mass", "type": "quantitative"}},
        }
    )
    assert any("Unrecognized function: log10" in message for message in logged["errors"])
    assert any(message.startswith("Data ingestion failed") for message in checks(chart("penguins", "x"))["errors"])
    unserved = checks(chart("penguins_queued", "x", type="csv"))["errors"]
    assert any(message.startswith("Loading failed") for message in unserved)


def test_an_empty_or_unusual_chart_is_not_an_error(plain):
    empty = {**chart("penguins", "bill_length_mm", type="csv"), "transform": [{"filter": "false"}]}
    assert plain.evaluate(plain.resolve(empty))["checks"]["errors"] == []
    text = chart("penguins", "species", type="csv")
    assert plain.evaluate(plain.resolve(text))["checks"]["errors"] == []


def test_the_dataset_size_is_not_validated(plain):
    case = next(case for case in plain.cases if case["id"] == "coverage-depth-histogram")
    spec = plain.resolve(bench.configs(case["right"])[0]["spec"])
    assert plain.evaluate(spec)["checks"]["errors"] == []


def test_both_contracts_plot_the_same_held_out_reference():
    native = bench.Bench("vega", "native")
    dataset = bench.Bench("vega")
    try:
        differ = []
        for case in native.cases:
            other = next(item for item in dataset.cases if item["id"] == case["id"])
            shared = "held-out" in case["tags"] and "reference" not in case and "defect" not in case
            if shared and case.get("expect", "config") == "config" and other.get("expect", "config") == "config":
                mine = native.references(case)
                theirs = dataset.references(other)
                if not all(bench.grading.plotted(plot, theirs) is not None for plot in mine):
                    differ.append(case["id"])
        assert differ == []
    finally:
        native.close()
        dataset.close()
