import os
import pathlib

import pytest

from scenarios.lib.grading import plotting

OLIT = pathlib.Path(os.environ.get("OLIT_ROOT", "~/orbit/browser")).expanduser()
HEALTH = pathlib.Path(__file__).resolve().parents[2] / "evals" / "fixtures" / "health.csv"

pytestmark = pytest.mark.skipif(
    not (OLIT / "node_modules" / "vega").is_dir(), reason="needs an Olit checkout with its dependencies (OLIT_ROOT)"
)


class Galaxy:
    def call(self, path, raw=False):
        assert path == "api/datasets/d1/display" and raw
        return HEALTH.read_bytes()


def density(x):
    return {
        "data": {"url": "/api/datasets/d1/display", "format": {"type": "csv"}},
        "transform": [{"density": "Glucose", "bandwidth": 5}],
        "mark": "area",
        "encoding": {"x": {"field": x, "type": "quantitative"}, "y": {"field": "density", "type": "quantitative"}},
    }


def test_names_a_position_the_chart_encodes_but_draws_nothing_for(monkeypatch):
    monkeypatch.setenv("OLIT_ROOT", str(OLIT))
    assert plotting.unplotted(density("Glucose"), Galaxy()) == ["encodes x but places no mark on x"]


def test_passes_a_chart_that_draws_every_position_it_encodes(monkeypatch):
    monkeypatch.setenv("OLIT_ROOT", str(OLIT))
    assert plotting.unplotted(density("value"), Galaxy()) == []


def test_counts_a_nominal_position(monkeypatch):
    monkeypatch.setenv("OLIT_ROOT", str(OLIT))
    spec = {
        "data": {"url": "/api/datasets/d1/display", "format": {"type": "csv"}},
        "mark": "boxplot",
        "encoding": {
            "x": {"field": "Label", "type": "nominal"},
            "y": {"field": "Glucose", "type": "quantitative"},
        },
    }
    assert plotting.unplotted(spec, Galaxy()) == []


def test_counts_a_position_a_calculate_derives(monkeypatch):
    monkeypatch.setenv("OLIT_ROOT", str(OLIT))
    spec = {
        "data": {"url": "/api/datasets/d1/display", "format": {"type": "csv"}},
        "transform": [{"calculate": "datum.Outcome == 1 ? 'Diabetic' : 'Non-diabetic'", "as": "Group"}],
        "mark": "bar",
        "encoding": {
            "x": {"field": "Group", "type": "nominal"},
            "y": {"aggregate": "mean", "field": "Glucose", "type": "quantitative"},
        },
    }
    assert plotting.unplotted(spec, Galaxy()) == []


def test_leaves_a_spec_encoding_no_position_alone():
    assert plotting.unplotted({"mark": "arc", "encoding": {"theta": {"field": "n"}}}, None) == []
