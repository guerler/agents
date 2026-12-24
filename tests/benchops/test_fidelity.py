"""What the bench's Galaxy serves and what the agent is asked: the XMLs as Galaxy's plugin API shows them, and the
tool calls that gather a request's context."""

import json
import os
import pathlib
import urllib.error
import urllib.request

import pytest

from benchops import run as bench

OLIT = pathlib.Path(os.environ.get("OLIT_ROOT", "~/orbit/browser")).expanduser()
BENCHES = sorted(path.parent.name for path in bench.BENCH.glob("*/cases.json"))

pytestmark = pytest.mark.skipif(
    not (OLIT / "dist" / "operations.mjs").is_file(),
    reason="needs an Olit checkout with its operations built (OLIT_ROOT, npm run build:session)",
)


@pytest.fixture(scope="module", params=BENCHES)
def opened(request):
    loaded = bench.Bench(request.param)
    yield loaded
    loaded.close()


def test_the_xmls_parse_as_galaxys_plugin_api_shows_them(opened):
    for name, entry in opened.sources.items():
        galaxy = json.loads((opened.folder / entry["file"]).with_suffix(".galaxy.json").read_text())["plugin"]
        served = opened.plugins[name]
        assert {key: served.get(key) for key in galaxy} == galaxy, name


def test_a_requests_context_is_gathered_through_the_agents_own_tools():
    loaded = bench.Bench("igv")
    try:
        case = next(case for case in loaded.cases if case["id"] == "genes-with-variants")
        calls, unserved = loaded.context(case)
        assert unserved == []
        assert [call["tool"] for call in calls[:3]] == [
            "get_visualization_details",
            "get_dataset_details",
            "get_dataset_details",
        ]
        assert calls[2]["arguments"]["dataset_id"] == loaded.history["variants"]["id"]
        options = [(call["arguments"]["parameter"], call["arguments"].get("config")) for call in calls[3:]]
        assert options == [
            ("settings.source.genome", {"settings": {"source": {"origin": "builtin"}}}),
            ("settings.source.genome", {"settings": {"source": {"origin": "igv"}}}),
            ("settings.source.genome", {"settings": {"source": {"origin": "history"}}}),
            ("tracks.urlDataset", None),
            ("tracks.indexUrlDataset", None),
        ]
        assert not any(call["is_error"] for call in calls)
        assert loaded.unserved() == []
    finally:
        loaded.close()


def test_every_property_marked_gx_source_is_listed_in_each_case_that_declares_it():
    loaded = bench.Bench("kepler")
    try:
        case = next(case for case in loaded.cases if case["dataset"] == "readings")
        calls, unserved = loaded.context(case)
        listed = [
            (call["arguments"]["parameter"], call["arguments"].get("config"))
            for call in calls
            if call["tool"] == "get_visualization_options"
        ]
        point = {"tracks": [{"position": {"encoding": "columns", "layer": {"type": "point"}}}]}
        assert ("tracks.color_field", None) in listed
        assert ("tracks.position.layer.lat", point) in listed
        assert ("tracks.position.layer.size_field", point) in listed
        lat = next(call for call in calls if call["arguments"].get("parameter") == "tracks.position.layer.lat")
        assert [option["id"] for option in json.loads(lat["content"])["data"]["options"]][:2] == [
            "latitude",
            "longitude",
        ]
        assert unserved == [] and not any(call["is_error"] for call in calls)
    finally:
        loaded.close()


def status(url):
    try:
        answered = urllib.request.urlopen(url).status
    except urllib.error.HTTPError as error:
        answered = error.code
    return answered


def test_a_request_the_galaxy_does_not_serve_is_named_by_the_action_that_made_it():
    loaded = bench.Bench("ngl")
    try:
        answered = loaded.served(lambda: status(loaded.url + "api/jobs?state=ok"))
    finally:
        loaded.close()
    assert answered == (501, ["GET /api/jobs?state=ok"])
