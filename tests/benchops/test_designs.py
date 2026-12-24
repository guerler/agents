"""The Vega-Lite variants in variants/operations/vega_dataset/design.ts: each implements exactly its data loading
(unassisted, shared, assisted or controlled), specification (unvalidated or validated) and fields (unverified or
verified), and the controlled, validated and verified one answers as production's vega_dataset does."""

import json
import os
import pathlib

import pytest

from benchops import datasets
from benchops import run as bench

OLIT = pathlib.Path(os.environ.get("OLIT_ROOT", "~/orbit/browser")).expanduser()

pytestmark = pytest.mark.skipif(
    not (OLIT / "dist" / "operations.mjs").is_file(),
    reason="needs an Olit checkout with its operations built (OLIT_ROOT, npm run build:session)",
)

TABLE = json.loads((bench.OPERATIONS / "operations.json").read_text())
DESIGNS = {name: entry for name, entry in TABLE.items() if "design" in entry}
DIMENSIONS = ("loading", "specification", "fields")
COMPLETE = {
    "name": "controlled-validated-verified",
    "plugin": "vega",
    "files": ["vega_dataset/design.ts"],
    "design": {"loading": "controlled", "specification": "validated", "fields": "verified"},
}
SCATTER = {
    "mark": "point",
    "encoding": {
        "x": {"field": "bill_length_mm", "type": "quantitative"},
        "y": {"field": "body_mass_g", "type": "quantitative"},
    },
}


@pytest.fixture(scope="module")
def opened():
    benches = {}

    def get(name):
        if name not in benches:
            entry = COMPLETE if name == COMPLETE["name"] else DESIGNS.get(name)
            benches[name] = bench.Bench("vega", entry)
        return benches[name]

    yield get
    for loaded in benches.values():
        loaded.close()


def answer(loaded, key, spec):
    arguments = {"dataset_id": loaded.history[key]["id"], "spec": spec}
    return loaded.agent.check("vega_dataset", arguments, loaded.tool["accepted"])


def loading_from(loaded, key, spec, **source):
    return {**spec, "data": {"url": f"/api/datasets/{loaded.history[key]['id']}/display", **source}}


def design(name):
    return DESIGNS[name]["design"]


def controlled(name):
    return design(name)["loading"] == "controlled"


def assisted(name):
    return design(name)["loading"] in ("assisted", "controlled")


def validated(name):
    return design(name)["specification"] == "validated"


def verified(name):
    return design(name)["fields"] == "verified"


def test_each_set_is_named_by_its_data_loading_specification_and_fields():
    assert {name: "-".join(design(name)[dimension] for dimension in DIMENSIONS) for name in DESIGNS} == {
        name: name for name in DESIGNS
    }
    assert sorted(DESIGNS) == [
        "assisted-unvalidated-unverified",
        "assisted-validated-unverified",
        "assisted-validated-verified",
        "controlled-unvalidated-unverified",
        "controlled-validated-unverified",
        "shared-unvalidated-unverified",
        "unassisted-unvalidated-unverified",
    ]


@pytest.mark.parametrize("name", sorted(DESIGNS))
def test_who_writes_data(opened, name):
    loaded = opened(name)
    written = answer(loaded, "penguins", loading_from(loaded, "penguins", SCATTER))
    left_out = answer(loaded, "penguins", SCATTER)
    if controlled(name):
        assert "names its own data at data" in written["refusal"]
        assert left_out["saved"]["spec"]["data"]["url"].endswith(f"/{loaded.history['penguins']['id']}/display")
    else:
        assert written["saved"] is not None
        assert "loads no data" in left_out["refusal"]


@pytest.mark.parametrize("name", sorted(DESIGNS))
def test_assisted_and_controlled_loading_read_the_dataset_as_galaxy_does(opened, name):
    loaded = opened(name)
    spec = {
        "mark": "point",
        "encoding": {"x": {"field": "col:2", "type": "quantitative"}, "y": {"field": "col:5", "type": "quantitative"}},
    }
    reference = answer(opened("production"), "aminoacids", spec)["saved"]["spec"]
    given = spec if controlled(name) else loading_from(loaded, "aminoacids", spec)
    saved = answer(loaded, "aminoacids", given)["saved"]["spec"]
    if assisted(name):
        assert saved["data"]["format"] == reference["data"]["format"]
        assert saved["transform"] == reference["transform"]
    else:
        assert "format" not in saved["data"] and "transform" not in saved


def test_shared_loading_shows_the_model_the_data_source_controlled_loading_attaches(opened):
    loaded = opened("shared-unvalidated-unverified")
    spec = {
        "mark": "point",
        "encoding": {"x": {"field": "col:2", "type": "quantitative"}, "y": {"field": "col:5", "type": "quantitative"}},
    }
    attached = answer(opened("production"), "aminoacids", spec)["saved"]["spec"]
    for key in ("aminoacids", "deg", "penguins"):
        context = datasets.context(loaded, next(case for case in loaded.cases if case["dataset"] == key))
        supplied = [call for call in context if call.get("supplied")]
        assert [call["tool"] for call in supplied] == ["vega_data_source"]
        given = json.loads(supplied[0]["content"])["data"]
        reference = answer(opened("production"), key, {**spec, "encoding": {}})["saved"]["spec"]
        assert given["data"] == reference["data"] and given.get("transform") == reference.get("transform"), key
    assert attached["transform"]


@pytest.mark.parametrize("name", sorted(DESIGNS))
def test_a_validated_specification_refuses_what_vega_lite_rejects(opened, name):
    loaded = opened(name)
    broken = {**SCATTER, "mark": "nonsense"}
    outdated = {**SCATTER, "selection": {"brush": {"type": "interval"}}}
    for spec in (broken, outdated):
        given = spec if controlled(name) else loading_from(loaded, "penguins", spec)
        refused = answer(loaded, "penguins", given)["refusal"]
        assert (refused is not None) == validated(name), spec


@pytest.mark.parametrize("name", sorted(DESIGNS))
def test_verified_fields_refuse_columns_the_dataset_does_not_hold(opened, name):
    loaded = opened(name)
    misnamed = {**SCATTER, "encoding": {**SCATTER["encoding"], "y": {"field": "mass", "type": "quantitative"}}}
    given = misnamed if controlled(name) else loading_from(loaded, "penguins", misnamed)
    refused = answer(loaded, "penguins", given)["refusal"]
    assert (refused is not None) == verified(name)
    if verified(name):
        assert "mass" in refused and "which this dataset does not hold" in refused


def test_assisted_loading_verifies_only_sources_read_by_galaxys_column_names(opened):
    loaded = opened("assisted-validated-verified")
    misnamed = {**SCATTER, "encoding": {**SCATTER["encoding"], "y": {"field": "mass", "type": "quantitative"}}}
    by_header = loading_from(loaded, "penguins", misnamed, format={"type": "csv"})
    by_own_names = loading_from(loaded, "penguins", misnamed, format={"type": "dsv", "delimiter": ",", "header": []})
    assert "does not hold" in answer(loaded, "penguins", by_header)["refusal"]
    assert answer(loaded, "penguins", by_own_names)["saved"] is not None


@pytest.mark.parametrize("name", sorted(DESIGNS))
def test_every_design_charts_one_readable_dataset_from_galaxy(opened, name):
    loaded = opened(name)
    other = loading_from(loaded, "penguin_counts", SCATTER)
    inline = {**SCATTER, "data": {"values": [{"bill_length_mm": 1, "body_mass_g": 2}]}}
    failed = SCATTER if controlled(name) else loading_from(loaded, "penguins_failed", SCATTER)
    assert answer(loaded, "penguins", other)["refusal"] is not None
    assert answer(loaded, "penguins", inline)["refusal"] is not None
    assert "state 'error'" in answer(loaded, "penguins_failed", failed)["refusal"]


@pytest.mark.parametrize("name", sorted(DESIGNS))
def test_the_designs_share_production_description_but_for_who_writes_data(opened, name):
    reference = opened("production").agent.definition("vega_dataset")
    shown = opened(name).agent.definition("vega_dataset")
    assert shown["parameters"] == reference["parameters"]
    leave = "Leave `data` out of the spec"
    if controlled(name):
        assert shown["description"] == reference["description"]
    else:
        head, tail = reference["description"].split(leave)
        assert shown["description"].startswith(head) and leave not in shown["description"]
        assert shown["description"].endswith(tail.split("even where its first line looks like a header. ")[1])
        assert ("Where a `data` gives no `format`" in shown["description"]) == assisted(name)
        assert ("vega_data_source has given" in shown["description"]) == (design(name)["loading"] == "shared")


def test_controlled_validated_verified_answers_as_production(opened):
    complete = opened(COMPLETE["name"])
    production = opened("production")
    differing = []
    for case in production.cases:
        if not case.get("phrasing_of") and "production" not in case.get("unsupported", []):
            specs = [production.resolve(config)["spec"] for config in bench.configs(case.get("right", []))]
            specs += [{**spec, "mark": "nonsense"} for spec in specs[:1]]
            specs += [{**spec, "encoding": {"x": {"field": "missing", "type": "nominal"}}} for spec in specs[:1]]
            for spec in specs:
                if answer(complete, case["dataset"], spec) != answer(production, case["dataset"], spec):
                    differing.append(case["id"])
    assert differing == []
