import pathlib

import pytest

from benchops import build_collection
from benchops import run as bench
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


def test_an_ordered_collection_needs_its_elements_in_order():
    elements = [{"names": ["S2"], "dataset": "2"}, {"names": ["S10"], "dataset": "10"}]
    natural = [{"name": "S2", "dataset": "2"}, {"name": "S10", "dataset": "10"}]
    expected = {"type": "list", "elements": elements, "ordered": True}
    assert build_collection.matched({"type": "list", "elements": natural}, expected)["reference"] == 0
    sorted_by_code = build_collection.matched({"type": "list", "elements": natural[::-1]}, expected)
    assert sorted_by_code["differences"] == ["elements out of order"]
    unordered = {"type": "list", "elements": elements}
    assert build_collection.matched({"type": "list", "elements": natural[::-1]}, unordered)["reference"] == 0


def test_element_tags_and_columns_count_where_the_expected_element_lists_them():
    expected = {
        "type": "list",
        "elements": [{"names": ["a"], "dataset": "1", "tags": ["group:ctrl"], "columns": {"condition": "control"}}],
    }
    described = {"name": "a", "dataset": "1", "tags": ["group:ctrl"], "columns": {"condition": "control"}}
    assert build_collection.matched({"type": "list", "elements": [described]}, expected)["reference"] == 0
    bare = build_collection.matched({"type": "list", "elements": [{"name": "a", "dataset": "1"}]}, expected)
    assert bare["reference"] is None
    plain = {"type": "list", "elements": [{"names": ["a"], "dataset": "1"}]}
    assert build_collection.matched({"type": "list", "elements": [described]}, plain)["reference"] == 0


def test_a_sample_sheet_grouping_gives_each_element_its_named_column_values():
    grouping = {
        "structure": "sample_sheet",
        "elements": [{"name": "a", "id": "1"}, {"name": "b", "id": "2"}],
        "column_definitions": [{"name": "condition"}, {"name": "control"}],
        "sheet": {"a": ["control", None], "b": ["treated", "a"]},
    }
    assert build_collection.built(grouping)["elements"] == [
        {"name": "a", "dataset": "1", "columns": {"condition": "control"}},
        {"name": "b", "dataset": "2", "columns": {"condition": "treated", "control": "a"}},
    ]


def test_a_nested_grouping_is_built_and_matched_at_every_depth():
    grouping = {
        "structure": "list:list:paired",
        "elements": [
            {
                "name": "liver",
                "element_identifiers": [
                    {
                        "name": "L001",
                        "element_identifiers": [{"name": "forward", "id": "1"}, {"name": "reverse", "id": "2"}],
                    }
                ],
            }
        ],
    }
    collection = build_collection.built(grouping)
    assert collection["elements"] == [{"name": "liver", "L001": {"forward": "1", "reverse": "2"}}]
    expected = {
        "type": "list:list:paired",
        "elements": [{"names": ["liver"], "L001": {"forward": "1", "reverse": "2"}}],
    }
    assert build_collection.matched(collection, expected)["reference"] == 0


def test_source_visibility_counts_where_the_expected_collection_states_it():
    elements = [{"name": "a", "dataset": "1"}]
    expected = {"type": "list", "elements": [{"names": ["a"], "dataset": "1"}], "hide_sources": False}
    kept = build_collection.matched({"type": "list", "elements": elements, "hide_sources": False}, expected)
    unreported = build_collection.matched({"type": "list", "elements": elements, "hide_sources": None}, expected)
    assert kept["reference"] == 0
    assert unreported["differences"] == ["sources hidden: None, not False"]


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
