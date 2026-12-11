"""The vega bench under the native contract: a complete Vega-Lite spec loading its data from the URLs Galaxy serves,
graded by the same plotted comparison and presentation checks as vega_dataset's answers."""

import json
import os
import pathlib
import re

import pytest

from bench import generated, grading
from bench import run as bench
from bench.olit import adapter

OLIT = pathlib.Path(os.environ.get("OLIT_ROOT", "~/orbit/browser")).expanduser()

pytestmark = pytest.mark.skipif(
    not (OLIT / "dist" / "session.mjs").is_file(),
    reason="needs an Olit checkout with its session built (OLIT_ROOT, npm run build:session)",
)

HEADERS = {
    "deg": ["ENTREZID", "SYMBOL", "GENENAME", "logFC", "AveExpr", "t", "P.Value", "adj.P.Val"],
    "aminoacids": ["# Aminoacid", "Hydrophobicity", "Membrane", "Flexibility", "Volume", "Buried", "Helix", "Beta"],
}
NUMBERED = {"P.Value": "p", "adj.P.Val": "padj"}
HEADER_ROW = {"deg-volcano-top-25", "deg-volcano-labels-200", "deg-volcano-threshold-lines"}


def roles(plot):
    return {role for group in plot["groups"] for item in group["items"] for role, _ in item}


@pytest.fixture(scope="module")
def native():
    loaded = bench.Bench("vega", "native")
    yield loaded
    loaded.close()


@pytest.fixture(scope="module")
def dataset():
    loaded = bench.Bench("vega")
    yield loaded
    loaded.close()


def translated(spec, key, history, parsed=True):
    """A right vega_dataset answer as a native spec: the file's own column names, the numeric columns parsed, and the
    dotted ones, which Vega-Lite cannot parse by name, made numbers with a calculate."""
    galaxy = history[key]["galaxy"]
    header = HEADERS.get(key) or galaxy["metadata_column_names"]
    named = {f"col:{index + 1}": name for index, name in enumerate(header)}
    numbered = NUMBERED if parsed else {}

    def name(column):
        plain = named.get(column, column)
        return numbered.get(plain, plain.replace(".", "\\.") if not parsed else plain)

    def walk(node):
        if isinstance(node, dict):
            result = {key: walk(value) for key, value in node.items()}
        elif isinstance(node, list):
            result = [walk(value) for value in node]
        elif isinstance(node, str) and re.fullmatch(r"col:\d+", node):
            result = name(node)
        elif isinstance(node, str):
            result = re.sub(r"datum\['(col:\d+)'\]", lambda found: f"datum['{named[found[1]]}']", node)
            result = re.sub(r"datum\['([^']+)'\]", lambda found: f"datum['{numbered.get(found[1], found[1])}']", result)
        else:
            result = node
        return result

    numbers = [header[index] for index, kind in enumerate(galaxy["metadata_column_types"]) if kind in ("int", "float")]
    spec = walk(spec)
    calculated = [{"calculate": f"toNumber(datum['{column}'])", "as": alias} for column, alias in numbered.items()]
    if parsed and key in HEADERS and "P.Value" in header:
        spec["transform"] = calculated + spec.get("transform", [])
    kind = "csv" if galaxy["metadata_delimiter"] == "," else "tsv"
    parse = {column: "number" for column in numbers if column not in NUMBERED}
    spec["data"] = {
        "url": f"/api/datasets/@{key}/display",
        "format": {"type": kind, **({"parse": parse} if parsed else {})},
    }
    return spec


def defined():
    return {case["id"]: case for case in json.loads((bench.BENCH / "vega" / "cases.json").read_text())["cases"]}


def test_every_native_answer_passes_and_every_wrong_one_fails(native):
    own = {case_id for case_id, case in defined().items() if "native" in case or "unable" in json.dumps(case["right"])}
    failures = []
    for case in native.cases:
        if case["id"] in own:
            for kind in ("right", "wrong"):
                for answer in case.get(kind, []):
                    if kind == "right" and "spec" in answer and "references" not in case:
                        continue
                    result = native.grade(case, native.resolve(answer))
                    if result["passed_common"] != (kind == "right"):
                        failures.append((case["id"], kind, result.get("issues"), result.get("plotted")))
    assert failures == []


def test_a_native_translation_of_every_right_answer_plots_what_its_reference_plots(native):
    failures = []
    for case in native.cases:
        if not case.get("phrasing_of") and native.compares(case) and "references" not in case:
            for answer in bench.configs(case["right"]):
                spec = native.resolve(translated(answer["spec"], case["dataset"], native.history))
                result = native.grade(case, {**answer, "spec": spec})
                if not result["passed_common"]:
                    failures.append((case["id"], result.get("plotted"), [c for c in result["checks"] if not c["ok"]]))
    assert failures == []


def test_without_parsing_a_chart_passes_on_what_it_plots_and_parse_dependence_is_only_shown(native):
    cases = {case["id"]: case for case in native.cases}
    results = {}
    for case_id in ("penguins-scatter-bills", "deg-volcano", "penguins-mean-errorbars", "co2-seasonal-cycle"):
        case = cases[case_id]
        answer = bench.configs(case["right"])[0]
        spec = native.resolve(translated(answer["spec"], case["dataset"], native.history, parsed=False))
        results[case_id] = native.grade(case, {"spec": spec})
    for case_id in ("penguins-scatter-bills", "deg-volcano"):
        assert results[case_id]["passed_common"] and not results[case_id]["plotted"]["parse_dependent"]
    for case_id in ("penguins-mean-errorbars", "co2-seasonal-cycle"):
        assert results[case_id]["plotted"]["parse_dependent"]
        assert results[case_id]["plotted"]["reference"] is None and not results[case_id]["passed_common"]


def test_numeric_text_on_a_discrete_scale_is_text(native):
    case = next(case for case in native.cases if case["id"] == "co2-seasonal-cycle")
    answer = bench.configs(case["right"])[0]
    spec = native.resolve(translated(answer["spec"], case["dataset"], native.history, parsed=False))
    assert roles(native.evaluate(spec)) == {"y"} and roles(native.references(case)[0]) == {"x", "y"}


def test_points_on_colored_lines_plot_what_the_lines_plot(native):
    case = next(case for case in native.cases if case["id"] == "samples-reads-over-time")
    spec = translated(bench.configs(case["right"])[0]["spec"], case["dataset"], native.history)
    pointed = {**spec, "mark": {"type": "line", "point": True}}
    assert native.evaluate(native.resolve(pointed))["groups"] == native.evaluate(native.resolve(spec))["groups"]


def test_a_dotted_column_is_parsed_only_by_a_calculate(native):
    case = next(case for case in native.cases if case["id"] == "deg-qq-plot")
    spec = native.resolve(case["right"][0]["spec"])
    assert native.grade(case, {"spec": spec})["passed_common"]
    by_name = json.loads(
        json.dumps(spec).replace("datum.p", "datum['P.Value']").replace('"field": "p"', '"field": "P\\\\.Value"')
    )
    by_name["transform"] = by_name["transform"][1:]
    by_name["data"]["format"]["parse"] = {"P\\.Value": "number"}
    result = native.grade(case, {"spec": by_name})
    assert result["plotted"]["parse_dependent"] and not result["passed_common"]


def test_both_contracts_plot_the_header_cases_against_the_same_reference_without_the_header_row(native, dataset):
    for case_id in sorted(HEADER_ROW):
        mine = next(case for case in native.cases if case["id"] == case_id)
        theirs = next(case for case in dataset.cases if case["id"] == case_id)
        assert [plot["groups"] for plot in native.references(mine)] == [
            plot["groups"] for plot in dataset.references(theirs)
        ]
        for case, contract in ((mine, native), (theirs, dataset)):
            for answer in bench.configs(case["right"]):
                assert contract.grade(case, contract.resolve(answer))["passed_common"], (case_id, contract.contract)
        unfiltered = bench.configs(theirs["right"])[0]
        unfiltered = {**unfiltered, "spec": {**unfiltered["spec"], "transform": unfiltered["spec"]["transform"][1:]}}
        result = dataset.grade(theirs, dataset.resolve(unfiltered))
        assert result["valid"] and result["plotted"]["reference"] is None and not result["passed_common"]
    top = next(case for case in dataset.cases if case["id"] == "deg-volcano-top-25")
    labels = [
        label
        for group in dataset.references(top)[0]["groups"]
        for label in group["labels"]
        if label.startswith("text:")
    ]
    assert len(labels) == 25 and "text:Rin2" in labels


def test_a_spec_that_exhausts_the_grader_fails_and_a_grader_that_does_not_run_is_the_environment(native, monkeypatch):
    case = next(case for case in native.cases if case["id"] == "coverage-depth-histogram")
    answer = native.resolve(bench.configs(case["right"])[0])
    probe = {"runs": True}

    def stopped(request):
        return {"groups": [{"items": []}]} if request is adapter.PROBE and probe["runs"] else None

    monkeypatch.setattr(native.agent, "_evaluated", stopped)
    result = native.grade(case, {**answer, "spec": {**answer["spec"], "mark": "tick"}})
    assert not result["valid"] and result["issues"] == adapter.EXHAUSTED and not result["environment"]
    assert bench.outcome({"attempts": [result], "environment": result["environment"]}) == "fail"
    probe["runs"] = False
    spec = {**answer["spec"], "mark": "point"}
    result = native.grade(case, {**answer, "spec": spec})
    assert result["environment"] == ["the grader's Vega evaluation does not run"] and not result["passed_common"]
    assert bench.outcome({"attempts": [result], "environment": result["environment"]}) == "environment"
    assert json.dumps(spec, sort_keys=True) not in native.evaluated


def test_galaxy_serves_whole_content_at_its_display_and_download_routes_only(native):
    penguins = native.history["penguins"]["id"]
    served = [
        f"/api/datasets/{penguins}/display",
        f"/api/datasets/{penguins}/display?preview=false",
        f"/api/datasets/{penguins}/display?to_ext=csv",
        f"/api/datasets/{penguins}/download",
        f"/api/histories/history/contents/{penguins}/display",
        f"/api/histories/history/contents/{penguins}/download",
        f"/datasets/{penguins}/display?preview=False",
    ]
    unserved = [
        f"/api/datasets/{penguins}/display?preview=true",
        f"/api/datasets/{penguins}/display?offset=0",
        f"https://elsewhere.example/api/datasets/{penguins}/display",
        f"/api/datasets/{native.history['penguins_queued']['id']}/display",
        f"/api/datasets/{native.history['penguins_purged']['id']}/display",
    ]

    def plotted(url):
        spec = {
            "data": {"url": url, "format": {"type": "csv"}},
            "mark": "point",
            "encoding": {"x": {"field": "year", "type": "quantitative"}},
        }
        return native.evaluate(spec)

    assert all(plotted(url)["groups"] and not plotted(url).get("unserved") for url in served)
    assert all(not plotted(url)["groups"] and plotted(url)["unserved"] == [url] for url in unserved)


def test_a_spec_with_data_of_its_own_is_not_valid(native):
    case = next(case for case in native.cases if case["id"] == "penguins-scatter-bills")
    inline = {
        "data": {"values": [{"a": 1}]},
        "mark": "point",
        "encoding": {"x": {"field": "a", "type": "quantitative"}},
    }
    looked_up = {
        "data": {"url": f"/api/datasets/{native.history['penguins']['id']}/display", "format": {"type": "csv"}},
        "transform": [{"lookup": "species", "from": {"data": {"values": [{"species": "Adelie"}]}, "key": "species"}}],
        "mark": "point",
    }
    for spec in (inline, looked_up, {**inline, "data": {"name": "own"}, "datasets": {"own": [{"a": 1}]}}):
        result = native.grade(case, {"spec": spec})
        assert not result["valid"] and result["issues"] == "the spec holds its own data"
    assert not native.grade(case, {"spec": {"mark": "nothing"}})["valid"]


def test_the_native_context_names_each_datasets_url_and_no_tool(native):
    case = next(case for case in native.cases if case["id"] == "two-datasets-side-by-side")
    calls, unserved = native.context(case)
    message = bench.system_message(calls, "vega_native")
    for key in ("penguins", "penguin_counts"):
        assert f"/api/datasets/{native.history[key]['id']}/display" in message
    assert "is defined as" not in message and unserved == []
    assert [call["tool"] for call in calls if "tool" in call] == ["get_dataset_details", "get_dataset_details"]


def test_a_dataset_shows_the_state_its_entry_gives_it(native):
    def shown(key):
        answered = native.agent.call("get_dataset_details", {"dataset_id": native.history[key]["id"]})
        return json.JSONDecoder().raw_decode(answered["content"])[0]["data"]["dataset"]

    assert shown("penguins")["state"] == "ok"
    assert shown("penguins_failed")["state"] == "error"
    assert shown("penguins_queued")["state"] == "queued" and shown("penguins_queued")["file_size"] == 0
    assert shown("penguins_purged")["purged"] is True


def test_the_generated_dataset_has_the_hash_its_entry_states(native):
    entry = json.loads((bench.BENCH / "vega" / "cases.json").read_text())["datasets"]["coverage"]
    path = native.history["coverage"]["path"]
    assert generated.sha256(path) == entry["sha256"] and path.stat().st_size > 25_000_000


def test_the_common_grade_leaves_data_binding_to_the_plotted_comparison():
    case = {"intent": [{"path": "spec.encoding.x.field", "eq": "col:4"}, {"path": "spec.mark", "eq": "point"}]}
    answer = {"spec": {"mark": "point", "encoding": {"x": {"field": "logFC"}}}}

    def check(config):
        return {"saved": config, "refusal": None}

    plotted = bench.grade(case, answer, check, [], ["spec"], lambda saved: {"reference": 0})
    unplotted = bench.grade(case, answer, check, [], ["spec"])
    assert plotted["passed_common"] and not plotted["passed"]
    assert not unplotted["passed_common"]
    assert [grading.binds(spec) for spec in case["intent"]] == [True, False]
