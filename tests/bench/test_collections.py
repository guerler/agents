import pathlib

import pytest

from bench import build_collection
from bench import run as bench
from shared import subject

OPERATION = "core/src/agent/operations/build-collection.ts"


def test_an_element_matches_under_any_name_it_may_take_with_the_same_datasets():
    expected = {"type": "list", "elements": [{"names": ["a", "a.fa"], "dataset": "1"}]}
    named = build_collection.matched({"type": "list", "elements": [{"name": "a.fa", "dataset": "1"}]}, expected)
    other = build_collection.matched({"type": "list", "elements": [{"name": "a.fa", "dataset": "2"}]}, expected)
    paired = build_collection.matched({"type": "list:paired", "elements": []}, expected)
    assert named["reference"] == 0
    assert other["differences"] == [
        "unexpected element {'name': 'a.fa', 'dataset': '2'}",
        "missing element {'names': ['a', 'a.fa'], 'dataset': '1'}",
    ]
    assert paired["reference"] is None


@pytest.fixture(scope="module")
def variant(tmp_path_factory):
    source = (subject.root() / OPERATION).read_text().replace('default("Collection")', 'default("Variant")')
    assert 'default("Variant")' in source
    file = tmp_path_factory.mktemp("variant") / "build-collection.ts"
    file.write_text(source)
    operation = {
        "name": "variant",
        "plugin": "collections",
        "files": [str(file)],
        "beside": str(pathlib.Path(OPERATION).parent),
    }
    loaded = bench.Bench("collections", operation)
    yield loaded
    loaded.close()


def test_a_variant_bundled_beside_the_operation_takes_its_place_and_olit_keeps_its_own(variant):
    case = next(case for case in variant.cases if case["history"] == "contigs")
    config = variant.resolve({"arguments": {"history_id": "@contigs"}})
    assert variant.check(case, config)["saved"]["collection"]["type"] == "list"
    assert variant.agent.definition("build_collection")["parameters"]["properties"]["name"]["default"] == "Variant"
    olit = variant.agent.call("build_collection", {**config["arguments"], "preview": True}, olit=True, unprojected=True)
    assert olit["state"]["grouping"]["structure"] == "list"
    assert variant.unserved() == []
