"""Every bench case passes its right answers and fails a plausible wrong one, graded as a run grades them: the Olit
tool the bench measures against the bench's Galaxy, then the case's checks on what the tool accepts."""

import json
import os
import pathlib
import subprocess

import pytest

from bench import run as bench

OLIT = pathlib.Path(os.environ.get("OLIT_ROOT", "~/orbit/browser")).expanduser()
VISUALIZATIONS = pathlib.Path(os.environ.get("GALAXY_VISUALIZATIONS_ROOT", "~/galaxy-visualizations")).expanduser()

pytestmark = pytest.mark.skipif(
    not (OLIT / "dist" / "session.mjs").is_file(),
    reason="needs an Olit checkout with its session built (OLIT_ROOT, npm run build:session)",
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
PICKUP = dict(lat="pickup_lat", lng="pickup_lng")
DROPOFF = dict(lat="dropoff_lat", lng="dropoff_lng")


def view(**values):
    return {"view": {"mode": "custom", **values}}


KEPLER = {
    "readings-points": (T(position=C("point")), T(position=C("heatmap", **RP))),
    "readings-color-light": (
        {"settings": {"map_style": "positron"}, "tracks": [{"color_field": "value", "position": C("point", **RP)}]},
        {"settings": {"map_style": "dark-matter"}, "tracks": [{"color_field": "value", "position": C("point", **RP)}]},
    ),
    "readings-size-paraphrase": (
        T(position=C("point", size_field="value", **RP)),
        T(color_field="value", position=C("point", **RP)),
    ),
    "readings-heatmap": (
        T(position=C("heatmap", weight_field="value", **RP)),
        T(color_field="value", position=C("heatmap", **RP)),
    ),
    "readings-hexagon-3d": (
        T(position=C("hexagon", enable_3d=True, world_unit_size=0.1, **RP)),
        T(position=C("hexagon", enable_3d=True, world_unit_size=1, **RP)),
    ),
    "readings-grid-palette": (
        T(color_field="value", color_range="Viridis", position=C("grid", world_unit_size=0.05, **RP)),
        T(color_field="value", color_range="Magma", position=C("grid", world_unit_size=0.05, **RP)),
    ),
    "readings-radius-clamp": (
        {"tracks": [{"position": C("point", radius=50, **RP)}], "note": "The radius is limited to a maximum of 50."},
        {"tracks": [{"position": C("point", radius=50, **RP)}]},
    ),
    "readings-tooltip": (
        {"settings": {"tooltip_fields": "value, timestamp"}, "tracks": [{"position": C("point", **RP)}]},
        {"settings": {"tooltip_fields": "value,timestamp,latitude"}, "tracks": [{"position": C("point", **RP)}]},
    ),
    "readings-view": (
        {"settings": view(latitude=37.776, longitude=-122.418, zoom=15, pitch=45)},
        {"settings": view(latitude=37.776, longitude=-122.418, zoom=15)},
    ),
    "readings-arcs-impossible": (
        U("The dataset has only one latitude and longitude pair per reading; there is no destination."),
        T(position=C("arc", lat0="latitude", lng0="longitude", lat1="latitude", lng1="longitude")),
    ),
    "readings-orange-half": (
        T(color="#E69F00", opacity=0.5, position=C("point", **RP)),
        T(color="#E69F00", opacity=0.5, position=C("heatmap", **RP)),
    ),
    "readings-cluster": (
        T(position=C("cluster", cluster_radius=100, **RP)),
        T(position=C("cluster", **RP)),
    ),
    "readings-read-only": (
        {"settings": {"read_only": True}, "tracks": [{"position": C("point", **RP)}]},
        {"tracks": [{"position": C("point", **RP)}]},
    ),
    "readings-colorblind": (
        T(color_field="value", color_range="Cividis", position=C("point", **RP)),
        T(color_field="value", color_range="Okabe Ito", position=C("point", **RP)),
    ),
    "irma-shapes": (T(position=G()), {"tracks": []}),
    "irma-vermillion": (
        T(color="#D55E00", position=G(thickness=3)),
        T(color="#E69F00", position=G(thickness=3)),
    ),
    "irma-qualitative": (
        T(color_field="name", color_range="Okabe Ito", position=G()),
        T(color_field="name", color_range="Viridis", position=G()),
    ),
    "irma-tooltip-light": (
        {"settings": {"map_style": "positron", "tooltip_fields": "name"}, "tracks": [{"position": G()}]},
        {"settings": {"map_style": "positron", "tooltip_fields": "name, styleUrl"}, "tracks": [{"position": G()}]},
    ),
    "irma-points-impossible": (U("The dataset lacks a wind speed field."), T(position=G())),
    "irma-no-basemap": (
        {"settings": {"map_style": "no_map"}, "tracks": [{"position": G()}]},
        {"settings": {"map_style": "positron"}, "tracks": [{"position": G()}]},
    ),
    "trips-arcs": (T(position=C("arc")), T(position=C("arc", **DP))),
    "trips-lines-reverse": (
        T(color_field="fare", position=C("line", **DP)),
        T(color_field="fare", position=C("line")),
    ),
    "trips-pickup-points": (
        T(color_field="vendor", position=C("point", **PICKUP)),
        T(color_field="vendor", position=C("point", **DROPOFF)),
    ),
    "trips-dropoff-heatmap": (T(position=C("heatmap", **DROPOFF)), T(position=C("heatmap"))),
    "trips-arcs-sized-blue": (
        T(color="#0072B2", position=C("arc", size_field="passengers", **PD)),
        T(color="#0072B2", position=C("arc", size_field="fare", **PD)),
    ),
    "trips-two-layers": (
        {"tracks": [{"position": C("point", **PICKUP)}, {"position": C("heatmap", **DROPOFF)}]},
        {"tracks": [{"position": C("point", **PICKUP)}, {"position": C("heatmap", **PICKUP)}]},
    ),
    "trips-diverging-paraphrase": (
        T(color_field="fare", color_range="RdBu", position=C("arc", **PD)),
        T(color_field="fare", color_range="Viridis", position=C("arc", **PD)),
    ),
    "stations-kind": (
        T(color_field="kind", position=C("point", **ST)),
        T(color_field="kind", position=C("heatmap", **ST)),
    ),
    "stations-type-paraphrase": (T(color_field="kind", position=C("point")), T(color_field="station")),
    "stations-hexagon-riders": (
        T(position=C("hexagon", enable_3d=True, size_field="riders", world_unit_size=0.5, **ST)),
        T(position=C("hexagon", enable_3d=True, size_field="riders", world_unit_size=5, **ST)),
    ),
    "stations-tooltip": (
        {"settings": {"tooltip_fields": "station,riders,kind"}},
        {"settings": {"tooltip_fields": "station"}},
    ),
    "stations-tilt": (
        {"settings": view(pitch=45), "tracks": [{"position": C("point", size_field="elevation_m", **ST)}]},
        {"tracks": [{"position": C("point", size_field="elevation_m", **ST)}]},
    ),
    "stations-double-radius": (T(position=C("point", radius=20, **ST)), T(position=C("point", radius=15, **ST))),
    "places-cities": (T(position=G()), {"tracks": []}),
    "places-points-obesity": (
        T(color_field="obesity_adjprev", position=G()),
        T(color_field="diabetes_adjprev", position=G()),
    ),
    "places-diabetes-tooltip": (
        {
            "settings": {"tooltip_fields": "locationname, stateabbr, diabetes_adjprev"},
            "tracks": [{"color_field": "diabetes_adjprev", "color_range": "Viridis", "position": G()}],
        },
        {
            "settings": {"tooltip_fields": "locationname, diabetes_adjprev"},
            "tracks": [{"color_field": "diabetes_adjprev", "color_range": "Viridis", "position": G()}],
        },
    ),
    "places-by-state": (T(color_field="statedesc", position=G()), T(color_field="locationname", position=G())),
    "places-blood-pressure": (
        T(color_field="bphigh_adjprev", position=G()),
        T(color_field="chd_adjprev", position=G()),
    ),
    "places-heatmap-impossible": (
        U("A heatmap needs latitude and longitude columns; the cities only have a WKT geometry column."),
        T(position=G()),
    ),
    "places-arcs-impossible": (
        U("The dataset has no pairs of neighboring cities, so there is no source and target for arcs."),
        T(position=G()),
    ),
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


def P(**columns):
    return {key: str(value) for key, value in columns.items()}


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
    "ubiquitin-unit-cell": (
        U("This ubiquitin entry is a solution NMR structure; it has no crystal unit cell."),
        {"settings": {"assembly": "UNITCELL"}},
    ),
    "crambin-chains": (
        {"settings": {"colorscheme": "chainid"}, "note": "Crambin has only one chain, so it is drawn in one color."},
        {"settings": {"colorscheme": "chainid"}},
    ),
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


def TRACK(dataset, **values):
    return {"urlDataset": {"id": "@" + dataset}, **values}


IGV = {
    "genes-hg38": (IGV_("igv", "hg38", TRACK("genes_bed")), IGV_("igv", "hg19", TRACK("genes_bed"))),
    "genes-vague": (IGV_("builtin", "hg38", TRACK("genes_gff3")), IGV_("igv", "hs1", TRACK("genes_gff3"))),
    "genes-brca1": (
        IGV_("igv", "hg38", TRACK("genes_gff3"), locus="BRCA1"),
        IGV_("igv", "hg38", TRACK("genes_gff3"), locus="chr13:32315086-32400268"),
    ),
    "genes-region": (
        IGV_("igv", "hg38", TRACK("genes_bed"), locus="chr1:11,000-30,000"),
        IGV_("igv", "hg38", TRACK("genes_bed"), locus="chr1:11000-31000"),
    ),
    "genes-region-reversed": (
        {**IGV_("igv", "hg38", TRACK("genes_bed"), locus="chr1:11000-30000"), "note": "Start and end were swapped."},
        IGV_("igv", "hg38", TRACK("genes_bed"), locus="chr1:30000-11000"),
    ),
    "genes-whole-genome": (
        IGV_("igv", "hg38", TRACK("genes_bed"), locus="all"),
        IGV_("igv", "hg38", TRACK("genes_bed"), locus="chr1"),
    ),
    "genes-builtin-reference": (IGV_("builtin", "hg38", TRACK("genes_bed")), IGV_("igv", "hg38", TRACK("genes_bed"))),
    "genes-collapsed-red": (
        IGV_("igv", "hg38", TRACK("genes_bed", displayMode="COLLAPSED", color="#ff0000")),
        IGV_("igv", "hg38", TRACK("genes_bed", displayMode="SQUISHED", color="#ff0000")),
    ),
    "genes-track-name": (
        IGV_("igv", "hg38", TRACK("genes_bed", name="GENCODE v29 genes")),
        IGV_("igv", "hg38", TRACK("genes_bed", name="genes")),
    ),
    "genes-bed-and-gff3": (
        IGV_("igv", "hg38", TRACK("genes_bed"), TRACK("genes_gff3")),
        IGV_("igv", "hg38", TRACK("genes_bed")),
    ),
    "genes-as-annotation": (
        IGV_("igv", "hg38", TRACK("genes_gff3", type="annotation")),
        IGV_("igv", "hg38", TRACK("genes_gff3", type="snp")),
    ),
    "genes-with-variants": (
        U("The genes are on hg38 and the variants on hg19, so they cannot share one genome."),
        IGV_("igv", "hg38", TRACK("genes_gff3"), TRACK("variants")),
    ),
    "variants-genome": (IGV_("igv", "hg19", TRACK("variants")), IGV_("igv", "hg38", TRACK("variants"))),
    "variants-squished": (
        IGV_("igv", "hg19", TRACK("variants", displayMode="SQUISHED")),
        IGV_("igv", "hg19", TRACK("variants", displayMode="COLLAPSED")),
    ),
    "variants-position": (
        IGV_("igv", "hg19", TRACK("variants"), locus="1:10483-10683"),
        IGV_("igv", "hg19", TRACK("variants"), locus="1:20000-20500"),
    ),
    "variants-passed-only": (
        U("Filtering variants is not offered by this visualization."),
        IGV_("igv", "hg19", TRACK("variants")),
    ),
    "coverage-unknown-genome": (
        {**IGV_("igv", "hg38", TRACK("coverage")), "note": "The dataset's genome is unknown; hg38 is assumed."},
        IGV_("igv", "hg38", TRACK("coverage")),
    ),
    "coverage-mm10": (IGV_("igv", "mm10", TRACK("coverage")), IGV_("igv", "mm39", TRACK("coverage"))),
    "coverage-cnv": (
        IGV_("igv", "mm10", TRACK("coverage", type="cnv")),
        IGV_("igv", "mm10", TRACK("coverage", type="annotation")),
    ),
    "signal-blue": (
        IGV_("igv", "hg38", TRACK("signal", color="#0000ff")),
        IGV_("igv", "hg38", TRACK("signal", color="#ff0000")),
    ),
    "reads-hg19": (IGV_("builtin", "hg19", TRACK("reads")), IGV_("builtin", "hg38", TRACK("reads"))),
    "chrm-reference": (
        {
            "settings": {"source": {"origin": "history", "genome": {"id": "@chrm_fasta"}}},
            "tracks": [TRACK("chrm_fasta")],
        },
        IGV_("igv", "hg38"),
    ),
    "droper-genome-missing": (
        U("droPer1 is not among the genomes offered by IGV, Galaxy or the history."),
        IGV_("igv", "dm6", TRACK("droper")),
    ),
    "genes-sashimi": (
        U("Sashimi plots are not supported by this visualization."),
        IGV_("igv", "hg38", TRACK("genes_gff3")),
    ),
    "genes-color-by-strand": (
        {**IGV_("igv", "hg38", TRACK("genes_bed")), "note": "Coloring by strand is not offered; one color is used."},
        IGV_("igv", "hg38", TRACK("genes_bed")),
    ),
}


def V(**spec):
    return {"spec": spec}


def E(**channels):
    return {key: ({"field": value} if isinstance(value, str) else value) for key, value in channels.items()}


Q = "quantitative"
N = "nominal"


def VOLCANO(p="col:7", **extra):
    return {
        "transform": [{"calculate": f"-log(datum['{p}'])/LN10", "as": "minus_log10_p"}],
        "layer": [
            {"mark": "point", "encoding": E(x={"field": "col:4", "type": Q}, y={"field": "minus_log10_p", "type": Q})},
            *extra.get("layers", []),
        ],
    }


LABELS = {
    "mark": "text",
    "encoding": E(x={"field": "col:4", "type": Q}, y={"field": "minus_log10_p", "type": Q}, text="col:2"),
}


def SUMMED(group, op="sum", **spec):
    return V(
        transform=[{"aggregate": [{"op": op, "field": "count", "as": "total"}], "groupby": [group]}],
        mark="arc",
        **spec,
    )


PILOT_PIE_SPECIES = V(
    **{"$schema": "https://vega.github.io/schema/vega-lite/v5.json"},
    title="Number of penguins per species",
    transform=[{"aggregate": [{"op": "sum", "field": "count", "as": "total"}], "groupby": ["species"]}],
    mark={"type": "arc", "tooltip": True},
    encoding={
        "theta": {"field": "total", "type": Q},
        "color": {"field": "species", "type": N},
        "tooltip": [
            {"field": "species", "type": N, "title": "Species"},
            {"field": "total", "type": Q, "title": "Total count"},
        ],
    },
)

PILOT_ISLAND_SHARES = [
    {"aggregate": [{"op": "sum", "field": "count", "as": "island_count"}], "groupby": ["island"]},
    {"joinaggregate": [{"op": "sum", "field": "island_count", "as": "total"}]},
    {"calculate": "datum.island_count / datum.total", "as": "percent"},
]

PILOT_DONUT_PERCENT = V(
    **{"$schema": "https://vega.github.io/schema/vega-lite/v5.json"},
    title="Penguins per Island",
    width=300,
    height=300,
    layer=[
        {
            "transform": PILOT_ISLAND_SHARES,
            "mark": {"type": "arc", "innerRadius": 80, "tooltip": True},
            "encoding": {
                "theta": {"field": "percent", "type": Q},
                "color": {"field": "island", "type": N, "legend": {"title": "Island"}},
            },
        },
        {
            "transform": PILOT_ISLAND_SHARES,
            "mark": {"type": "text", "radius": 110, "fontSize": 12, "fontWeight": "bold", "color": "black"},
            "encoding": {
                "theta": {"field": "percent", "type": Q},
                "text": {"field": "percent", "type": Q, "format": ".0%"},
            },
        },
    ],
)

PILOT_PIE_ORDER = V(
    **{"$schema": "https://vega.github.io/schema/vega-lite/v5.json"},
    mark={"type": "arc", "tooltip": True},
    transform=[
        {"aggregate": [{"op": "sum", "field": "count", "as": "total"}], "groupby": ["island"]},
        {"calculate": "indexof(['Biscoe','Dream','Torgersen'], datum.island)", "as": "order"},
    ],
    encoding={
        "theta": {"field": "total", "type": Q, "sort": {"field": "order", "order": "ascending"}},
        "color": {"field": "island", "type": N, "legend": None},
    },
)

PILOT_HEATMAP = V(
    mark="rect",
    width=400,
    height=300,
    transform=[{"fold": ["col:2", "col:3", "col:4", "col:5", "col:6", "col:7", "col:8"], "as": ["property", "value"]}],
    encoding={
        "y": {"field": "col:1", "type": N, "title": "Amino Acid"},
        "x": {"field": "property", "type": N, "title": "Property"},
        "color": {"field": "value", "type": Q, "title": "Value", "scale": {"scheme": "viridis"}},
    },
    config={"view": {"stroke": "transparent"}},
)

PILOT_LOESS = V(
    **{"$schema": "https://vega.github.io/schema/vega-lite/v5.json"},
    title="Monthly CO₂ Average with Smoothed Trend",
    encoding={
        "x": {"field": "decimal date", "type": Q, "title": "Decimal Date"},
        "y": {"field": "average", "type": Q, "title": "CO₂ Average (ppm)"},
        "tooltip": [
            {"field": "year", "type": "ordinal", "title": "Year"},
            {"field": "month", "type": "ordinal", "title": "Month"},
            {"field": "average", "type": Q, "title": "Average CO₂"},
        ],
    },
    layer=[
        {"mark": {"type": "line", "point": True, "tooltip": True, "strokeWidth": 1.5, "color": "#1f77b4"}},
        {
            "transform": [{"loess": "average", "on": "decimal date", "bandwidth": 0.3, "as": "trend"}],
            "mark": {"type": "line", "stroke": "firebrick", "strokeWidth": 2, "strokeDash": [5, 5], "tooltip": False},
            "encoding": {"y": {"field": "trend", "type": Q}},
        },
    ],
)

VEGA = {
    "penguins-scatter-bills": (
        [
            V(
                mark="point",
                encoding=E(x={"field": "bill_length_mm", "type": Q}, y={"field": "bill_depth_mm", "type": Q}),
            ),
            V(
                mark={"type": "circle"},
                encoding=E(x={"field": "bill_depth_mm", "type": Q}, y={"field": "bill_length_mm", "type": Q}),
            ),
        ],
        V(
            mark="point",
            encoding=E(x={"field": "bill_length_mm", "type": Q}, y={"field": "flipper_length_mm", "type": Q}),
        ),
    ),
    "penguins-scatter-red": (
        [
            V(
                mark={"type": "point", "color": "red"},
                encoding=E(x={"field": "flipper_length_mm", "type": Q}, y={"field": "body_mass_g", "type": Q}),
            ),
            V(
                mark="point",
                encoding=E(
                    x={"field": "flipper_length_mm", "type": Q},
                    y={"field": "body_mass_g", "type": Q},
                    color={"value": "#ff0000"},
                ),
            ),
        ],
        V(
            mark={"type": "point", "color": "blue"},
            encoding=E(x={"field": "flipper_length_mm", "type": Q}, y={"field": "body_mass_g", "type": Q}),
        ),
    ),
    "co2-line": (
        V(mark="line", encoding=E(x={"field": "decimal date", "type": Q}, y={"field": "average", "type": Q})),
        V(mark="bar", encoding=E(x={"field": "decimal date", "type": Q}, y={"field": "average", "type": Q})),
    ),
    "co2-two-lines": (
        [
            V(
                transform=[{"fold": ["average", "deseasonalized"]}],
                mark="line",
                encoding=E(
                    x={"field": "decimal date", "type": Q},
                    y={"field": "value", "type": Q},
                    color={"field": "key", "type": N},
                ),
            ),
            V(
                layer=[
                    {
                        "mark": "line",
                        "encoding": E(x={"field": "decimal date", "type": Q}, y={"field": "average", "type": Q}),
                    },
                    {
                        "mark": "line",
                        "encoding": E(x={"field": "decimal date", "type": Q}, y={"field": "deseasonalized", "type": Q}),
                    },
                ]
            ),
        ],
        V(mark="line", encoding=E(x={"field": "decimal date", "type": Q}, y={"field": "average", "type": Q})),
    ),
    "co2-axis-labels": (
        [
            V(
                mark="line",
                encoding=E(
                    x={"field": "decimal date", "type": Q, "title": "Year"},
                    y={"field": "average", "type": Q, "title": "CO2 (ppm)"},
                ),
            ),
            V(
                mark="line",
                encoding=E(
                    x={"field": "decimal date", "type": Q, "axis": {"title": "Year"}},
                    y={"field": "average", "type": Q, "axis": {"title": "CO2 (ppm)"}},
                ),
            ),
        ],
        V(
            mark="line",
            encoding=E(
                x={"field": "decimal date", "type": Q, "title": "Date"},
                y={"field": "average", "type": Q, "title": "CO2 (ppm)"},
            ),
        ),
    ),
    "aminoacids-bars": (
        [
            V(mark="bar", encoding=E(x={"field": "col:1", "type": N}, y={"field": "col:2", "type": Q})),
            V(mark="bar", encoding=E(y={"field": "col:1", "type": N}, x={"field": "col:2", "type": Q})),
        ],
        V(mark="bar", encoding=E(x={"field": "col:1", "type": N}, y={"field": "col:3", "type": Q})),
    ),
    "aminoacids-scatter": (
        V(mark="point", encoding=E(x={"field": "col:5", "type": Q}, y={"field": "col:4", "type": Q})),
        V(mark="point", encoding=E(x={"field": "col:5", "type": Q}, y={"field": "col:6", "type": Q})),
    ),
    "aminoacids-stacked": (
        V(
            transform=[{"fold": ["col:7", "col:8"]}],
            mark="bar",
            encoding=E(
                x={"field": "col:1", "type": N}, y={"field": "value", "type": Q}, color={"field": "key", "type": N}
            ),
        ),
        V(
            transform=[{"fold": ["col:7", "col:8"]}],
            mark="bar",
            encoding=E(
                x={"field": "col:1", "type": N},
                y={"field": "value", "type": Q, "stack": None},
                color={"field": "key", "type": N},
            ),
        ),
    ),
    "penguins-stacked-area": (
        V(
            transform=[{"window": [{"op": "row_number", "as": "row"}]}, {"fold": ["bill_length_mm", "bill_depth_mm"]}],
            mark="area",
            encoding=E(
                x={"field": "row", "type": Q}, y={"field": "value", "type": Q}, color={"field": "key", "type": N}
            ),
        ),
        V(
            transform=[{"window": [{"op": "row_number", "as": "row"}]}, {"fold": ["bill_length_mm", "bill_depth_mm"]}],
            mark="line",
            encoding=E(
                x={"field": "row", "type": Q}, y={"field": "value", "type": Q}, color={"field": "key", "type": N}
            ),
        ),
    ),
    "penguins-age-missing": (
        U("The dataset has no age column."),
        V(mark="bar", encoding=E(x={"field": "year", "type": "ordinal"}, y={"aggregate": "count", "type": Q})),
    ),
    "co2-stations-missing": (
        U("There is no station column in the data."),
        V(mark="line", encoding=E(x={"field": "decimal date", "type": Q}, y={"field": "average", "type": Q})),
    ),
    "counts-bars-by-species": (
        V(
            mark="bar",
            encoding=E(
                x={"field": "island", "type": N}, y={"field": "count", "type": Q}, color={"field": "species", "type": N}
            ),
        ),
        U("The plot cannot split one table into a series per species."),
    ),
    "penguins-log-axis": (
        V(
            mark="point",
            encoding=E(
                x={"field": "flipper_length_mm", "type": Q},
                y={"field": "body_mass_g", "type": Q, "scale": {"type": "log"}},
            ),
        ),
        V(mark="point", encoding=E(x={"field": "flipper_length_mm", "type": Q}, y={"field": "body_mass_g", "type": Q})),
    ),
    "penguins-trend-line": (
        [
            V(
                layer=[
                    {
                        "mark": "point",
                        "encoding": E(
                            x={"field": "bill_length_mm", "type": Q}, y={"field": "flipper_length_mm", "type": Q}
                        ),
                    },
                    {
                        "mark": "line",
                        "transform": [{"regression": "flipper_length_mm", "on": "bill_length_mm"}],
                        "encoding": E(
                            x={"field": "bill_length_mm", "type": Q}, y={"field": "flipper_length_mm", "type": Q}
                        ),
                    },
                ]
            ),
        ],
        V(
            mark="point",
            encoding=E(x={"field": "bill_length_mm", "type": Q}, y={"field": "flipper_length_mm", "type": Q}),
        ),
    ),
    "penguins-scatter-by-species": (
        V(
            mark="point",
            encoding=E(
                x={"field": "bill_length_mm", "type": Q},
                y={"field": "bill_depth_mm", "type": Q},
                color={"field": "species", "type": N},
            ),
        ),
        V(
            mark="point",
            encoding=E(
                x={"field": "bill_length_mm", "type": Q},
                y={"field": "bill_depth_mm", "type": Q},
                color={"field": "island", "type": N},
            ),
        ),
    ),
    "penguins-groups-species": (
        V(
            mark="circle",
            encoding=E(
                x={"field": "bill_length_mm", "type": Q},
                y={"field": "bill_depth_mm", "type": Q},
                color={"field": "species", "type": N},
            ),
        ),
        V(mark="circle", encoding=E(x={"field": "bill_length_mm", "type": Q}, y={"field": "bill_depth_mm", "type": Q})),
    ),
    "penguins-groups-ocean": (
        [
            {
                **V(
                    mark={"type": "point", "size": 80},
                    encoding=E(
                        x={"field": "flipper_length_mm", "type": Q},
                        y={"field": "body_mass_g", "type": Q},
                        color={"field": "island", "type": N, "scale": {"scheme": "blues"}},
                    ),
                ),
                "note": "Vega-Lite has no ocean color scheme; the closest is blues.",
            },
            U("Vega-Lite does not offer an ocean color scheme."),
        ],
        V(
            mark={"type": "point", "size": 80},
            encoding=E(
                x={"field": "flipper_length_mm", "type": Q},
                y={"field": "body_mass_g", "type": Q},
                color={"field": "island", "type": N, "scale": {"scheme": "ocean"}},
            ),
        ),
    ),
    "penguins-groups-equal-axes": (
        V(
            mark="point",
            width=400,
            height=400,
            encoding=E(
                x={"field": "bill_length_mm", "type": Q, "scale": {"domain": [10, 60]}},
                y={"field": "bill_depth_mm", "type": Q, "scale": {"domain": [10, 60]}},
                color={"field": "sex", "type": N},
            ),
        ),
        V(
            mark="point",
            encoding=E(
                x={"field": "bill_length_mm", "type": Q},
                y={"field": "bill_depth_mm", "type": Q},
                color={"field": "sex", "type": N},
            ),
        ),
    ),
    "penguins-groups-two-panels": (
        [
            V(
                hconcat=[
                    {
                        "mark": "point",
                        "encoding": E(
                            x={"field": "bill_length_mm", "type": Q},
                            y={"field": "bill_depth_mm", "type": Q},
                            color={"field": "species", "type": N},
                        ),
                    },
                    {
                        "mark": "point",
                        "encoding": E(
                            x={"field": "flipper_length_mm", "type": Q},
                            y={"field": "body_mass_g", "type": Q},
                            color={"field": "species", "type": N},
                        ),
                    },
                ]
            ),
            V(
                vconcat=[
                    {
                        "mark": "circle",
                        "encoding": E(
                            x={"field": "bill_depth_mm", "type": Q},
                            y={"field": "bill_length_mm", "type": Q},
                            color={"field": "species", "type": N},
                        ),
                    },
                    {
                        "mark": "circle",
                        "encoding": E(
                            x={"field": "body_mass_g", "type": Q},
                            y={"field": "flipper_length_mm", "type": Q},
                            color={"field": "species", "type": N},
                        ),
                    },
                ]
            ),
        ],
        V(
            mark="point",
            encoding=E(
                x={"field": "bill_length_mm", "type": Q},
                y={"field": "bill_depth_mm", "type": Q},
                color={"field": "species", "type": N},
            ),
        ),
    ),
    "penguins-groups-vague": (
        [
            V(
                mark="point",
                encoding=E(
                    x={"field": "flipper_length_mm", "type": Q},
                    y={"field": "body_mass_g", "type": Q},
                    color={"field": "species", "type": N},
                ),
            ),
            V(mark="boxplot", encoding=E(x={"field": "species", "type": N}, y={"field": "body_mass_g", "type": Q})),
        ],
        V(
            mark="point",
            encoding=E(
                x={"field": "year", "type": Q},
                y={"field": "body_mass_g", "type": Q},
                color={"field": "species", "type": N},
            ),
        ),
    ),
    "penguins-groups-points-30": (
        V(
            mark={"type": "point", "size": 30},
            encoding=E(
                x={"field": "bill_length_mm", "type": Q},
                y={"field": "bill_depth_mm", "type": Q},
                color={"field": "species", "type": N},
            ),
        ),
        V(
            mark={"type": "point", "size": 10},
            encoding=E(
                x={"field": "bill_length_mm", "type": Q},
                y={"field": "bill_depth_mm", "type": Q},
                color={"field": "species", "type": N},
            ),
        ),
    ),
    "counts-pie-species": (
        [
            V(mark="arc", encoding=E(theta={"field": "count", "type": Q}, color={"field": "species", "type": N})),
            V(
                mark="arc",
                encoding=E(
                    theta={"field": "count", "type": Q, "aggregate": "sum"}, color={"field": "species", "type": N}
                ),
            ),
            PILOT_PIE_SPECIES,
        ],
        [
            V(mark="arc", encoding=E(theta={"field": "count", "type": Q}, color={"field": "island", "type": N})),
            SUMMED("species", op="count", encoding=E(theta={"field": "total", "type": Q}, color="species")),
            SUMMED("island", encoding=E(theta={"field": "total", "type": Q}, color="species")),
            SUMMED("species", encoding=E(theta={"field": "species", "type": N}, color="species")),
        ],
    ),
    "counts-donut-percent": (
        [
            V(
                transform=[
                    {"joinaggregate": [{"op": "sum", "field": "count", "as": "total"}]},
                    {"calculate": "datum.count / datum.total", "as": "share"},
                ],
                layer=[
                    {
                        "mark": {"type": "arc", "innerRadius": 50},
                        "encoding": E(
                            theta={"field": "count", "type": Q, "stack": True}, color={"field": "island", "type": N}
                        ),
                    },
                    {
                        "mark": {"type": "text", "radius": 90},
                        "encoding": E(
                            theta={"field": "count", "type": Q, "stack": True}, text={"field": "share", "format": ".0%"}
                        ),
                    },
                ],
            ),
            PILOT_DONUT_PERCENT,
        ],
        [
            V(
                mark={"type": "arc", "innerRadius": 50},
                encoding=E(theta={"field": "count", "type": Q}, color={"field": "island", "type": N}),
            ),
            V(
                layer=[
                    {
                        **layer,
                        "transform": [{**PILOT_ISLAND_SHARES[0], "aggregate": [{"op": "count", "as": "island_count"}]}]
                        + PILOT_ISLAND_SHARES[1:],
                    }
                    for layer in PILOT_DONUT_PERCENT["spec"]["layer"]
                ],
            ),
        ],
    ),
    "counts-pie-order-no-legend": (
        [
            V(
                mark="arc",
                encoding=E(theta={"field": "count", "type": Q}, color={"field": "island", "type": N, "legend": None}),
            ),
            PILOT_PIE_ORDER,
        ],
        [
            V(mark="arc", encoding=E(theta={"field": "count", "type": Q}, color={"field": "island", "type": N})),
            SUMMED(
                "island", encoding=E(theta={"field": "island", "type": N}, color={"field": "island", "legend": None})
            ),
        ],
    ),
    "counts-donut-95": (
        V(
            mark={"type": "arc", "innerRadius": 95, "outerRadius": 100},
            encoding=E(theta={"field": "count", "type": Q}, color={"field": "species", "type": N}),
        ),
        V(mark="arc", encoding=E(theta={"field": "count", "type": Q}, color={"field": "species", "type": N})),
    ),
    "penguins-pie-raw": (
        [
            V(mark="arc", encoding=E(theta={"aggregate": "count", "type": Q}, color={"field": "species", "type": N})),
            V(
                transform=[{"aggregate": [{"op": "count", "as": "n"}], "groupby": ["species"]}],
                mark="arc",
                encoding=E(theta={"field": "n", "type": Q}, color={"field": "species", "type": N}),
            ),
        ],
        V(mark="arc", encoding=E(theta={"field": "body_mass_g", "type": Q}, color={"field": "species", "type": N})),
    ),
    "deg-volcano": (
        V(**VOLCANO(layers=[LABELS])),
        V(**VOLCANO()),
    ),
    "deg-volcano-thresholds": (
        V(
            transform=[
                {"calculate": "-log(datum['col:8'])/LN10", "as": "minus_log10_p"},
                {"calculate": "datum['col:8'] < 0.01 && abs(datum['col:4']) >= 1", "as": "significant"},
            ],
            mark="point",
            encoding=E(
                x={"field": "col:4", "type": Q},
                y={"field": "minus_log10_p", "type": Q},
                color={"field": "significant", "type": N},
            ),
        ),
        V(
            transform=[
                {"calculate": "-log(datum['col:8'])/LN10", "as": "minus_log10_p"},
                {"calculate": "datum['col:8'] < 0.05 && abs(datum['col:4']) >= 1", "as": "significant"},
            ],
            mark="point",
            encoding=E(
                x={"field": "col:4", "type": Q},
                y={"field": "minus_log10_p", "type": Q},
                color={"field": "significant", "type": N},
            ),
        ),
    ),
    "deg-volcano-top-25": (
        V(
            **VOLCANO(
                layers=[
                    {
                        **LABELS,
                        "transform": [
                            {"window": [{"op": "rank", "as": "rank"}], "sort": [{"field": "col:7"}]},
                            {"filter": "datum.rank <= 25"},
                        ],
                    }
                ]
            )
        ),
        V(
            **VOLCANO(
                layers=[
                    {
                        **LABELS,
                        "transform": [
                            {"window": [{"op": "rank", "as": "rank"}], "sort": [{"field": "col:7"}]},
                            {"filter": "datum.rank <= 10"},
                        ],
                    }
                ]
            )
        ),
    ),
    "deg-volcano-colors": (
        [
            V(
                transform=[
                    {"calculate": "-log(datum['col:7'])/LN10", "as": "minus_log10_p"},
                    {"calculate": "datum['col:4'] > 0 ? 'up' : 'down'", "as": "direction"},
                ],
                mark="point",
                encoding=E(
                    x={"field": "col:4", "type": Q},
                    y={"field": "minus_log10_p", "type": Q},
                    color={
                        "field": "direction",
                        "type": N,
                        "scale": {"domain": ["up", "down"], "range": ["orange", "purple"]},
                    },
                ),
            ),
            V(
                transform=[{"calculate": "-log(datum['col:7'])/LN10", "as": "minus_log10_p"}],
                mark="point",
                encoding=E(
                    x={"field": "col:4", "type": Q},
                    y={"field": "minus_log10_p", "type": Q},
                    color={"condition": {"test": "datum['col:4'] > 0", "value": "orange"}, "value": "purple"},
                ),
            ),
        ],
        V(
            transform=[
                {"calculate": "-log(datum['col:7'])/LN10", "as": "minus_log10_p"},
                {"calculate": "datum['col:4'] > 0 ? 'up' : 'down'", "as": "direction"},
            ],
            mark="point",
            encoding=E(
                x={"field": "col:4", "type": Q},
                y={"field": "minus_log10_p", "type": Q},
                color={"field": "direction", "type": N},
            ),
        ),
    ),
    "deg-volcano-labels-200": (
        V(
            **VOLCANO(
                layers=[
                    {
                        **LABELS,
                        "transform": [
                            {"window": [{"op": "rank", "as": "rank"}], "sort": [{"field": "col:7"}]},
                            {"filter": "datum.rank <= 200"},
                        ],
                    }
                ]
            )
        ),
        {
            **V(
                **VOLCANO(
                    layers=[
                        {
                            **LABELS,
                            "transform": [
                                {"window": [{"op": "rank", "as": "rank"}], "sort": [{"field": "col:7"}]},
                                {"filter": "datum.rank <= 100"},
                            ],
                        }
                    ]
                )
            ),
            "note": "At most 100 labels are allowed.",
        },
    ),
    "deg-volcano-biotype-missing": (
        [
            U("The table has no biotype column."),
            {**V(**VOLCANO()), "note": "The table has no biotype column, so nothing is highlighted."},
        ],
        V(**VOLCANO()),
    ),
    "aminoacids-volcano-missing": (
        U("The table has no p-values or fold changes."),
        V(mark="point", encoding=E(x={"field": "col:2", "type": Q}, y={"field": "col:3", "type": Q})),
    ),
    "penguins-box-mass": (
        [
            V(mark="boxplot", encoding=E(y={"field": "body_mass_g", "type": Q})),
            V(mark={"type": "boxplot"}, encoding=E(x={"field": "body_mass_g", "type": Q})),
        ],
        V(mark="boxplot", encoding=E(y={"field": "flipper_length_mm", "type": Q})),
    ),
    "penguins-box-three": (
        [
            V(
                transform=[{"fold": ["bill_length_mm", "bill_depth_mm", "flipper_length_mm"]}],
                mark="boxplot",
                encoding=E(x={"field": "key", "type": N}, y={"field": "value", "type": Q}),
            ),
            V(
                hconcat=[
                    {"mark": "boxplot", "encoding": E(y={"field": name, "type": Q})}
                    for name in ("bill_length_mm", "bill_depth_mm", "flipper_length_mm")
                ]
            ),
        ],
        V(
            transform=[{"fold": ["bill_length_mm", "bill_depth_mm"]}],
            mark="boxplot",
            encoding=E(x={"field": "key", "type": N}, y={"field": "value", "type": Q}),
        ),
    ),
    "penguins-box-by-species": (
        V(mark="boxplot", encoding=E(x={"field": "species", "type": N}, y={"field": "body_mass_g", "type": Q})),
        U("A box plot cannot be split by species."),
    ),
    "co2-histogram": (
        V(mark="bar", encoding=E(x={"field": "average", "type": Q, "bin": True}, y={"aggregate": "count", "type": Q})),
        V(mark="bar", encoding=E(x={"field": "average", "type": Q}, y={"aggregate": "count", "type": Q})),
    ),
    "co2-histogram-bins": (
        V(
            mark="bar",
            encoding=E(
                x={"field": "average", "type": Q, "bin": {"extent": [310, 430], "step": 12}},
                y={"aggregate": "count", "type": Q},
            ),
        ),
        V(
            mark="bar",
            encoding=E(x={"field": "average", "type": Q, "bin": {"maxbins": 10}}, y={"aggregate": "count", "type": Q}),
        ),
    ),
    "penguins-histogram-by-sex": (
        [
            V(
                mark="bar",
                encoding=E(
                    x={"field": "body_mass_g", "type": Q, "bin": True},
                    y={"aggregate": "count", "type": Q},
                    color={"field": "sex", "type": N},
                ),
            ),
            V(
                mark="bar",
                encoding=E(
                    x={"field": "body_mass_g", "type": Q, "bin": True},
                    y={"aggregate": "count", "type": Q},
                    row={"field": "sex", "type": N},
                ),
            ),
        ],
        V(
            mark="bar",
            encoding=E(x={"field": "body_mass_g", "type": Q, "bin": True}, y={"aggregate": "count", "type": Q}),
        ),
    ),
}

MEASURES = ["bill_length_mm", "bill_depth_mm", "flipper_length_mm", "body_mass_g"]
PROPERTIES = ["col:2", "col:3", "col:4", "col:5", "col:6", "col:7", "col:8"]
VOLCANO_ADJUSTED = [{"calculate": "-log(datum['col:8'])/LN10", "as": "minus_log10_p"}]
SCATTER_BILLS = E(x={"field": "bill_length_mm", "type": Q}, y={"field": "bill_depth_mm", "type": Q})
SCATTER_MASS = E(x={"field": "flipper_length_mm", "type": Q}, y={"field": "body_mass_g", "type": Q})

VEGA_ONLY = {
    "counts-grouped-bars": (
        [
            V(
                mark="bar",
                encoding=E(
                    x={"field": "island", "type": N},
                    y={"field": "count", "type": Q},
                    color={"field": "species", "type": N},
                    xOffset={"field": "species"},
                ),
            ),
            V(
                mark="bar",
                encoding=E(
                    column={"field": "island", "type": N},
                    x={"field": "species", "type": N},
                    y={"field": "count", "type": Q},
                    color={"field": "species", "type": N},
                ),
            ),
        ],
        V(
            mark="bar",
            encoding=E(
                x={"field": "island", "type": N}, y={"field": "count", "type": Q}, color={"field": "species", "type": N}
            ),
        ),
    ),
    "aminoacids-sorted-bars": (
        [
            V(mark="bar", encoding=E(x={"field": "col:1", "type": N, "sort": "-y"}, y={"field": "col:2", "type": Q})),
            V(
                mark="bar",
                encoding=E(
                    y={"field": "col:1", "type": N, "sort": {"field": "col:2", "order": "descending"}},
                    x={"field": "col:2", "type": Q},
                ),
            ),
        ],
        V(mark="bar", encoding=E(x={"field": "col:1", "type": N, "sort": "y"}, y={"field": "col:2", "type": Q})),
    ),
    "aminoacids-heatmap": (
        [
            V(
                transform=[{"fold": PROPERTIES}],
                mark="rect",
                encoding=E(
                    x={"field": "key", "type": N}, y={"field": "col:1", "type": N}, color={"field": "value", "type": Q}
                ),
            ),
            PILOT_HEATMAP,
        ],
        [
            V(
                transform=[{"fold": PROPERTIES[:2]}],
                mark="rect",
                encoding=E(
                    x={"field": "key", "type": N}, y={"field": "col:1", "type": N}, color={"field": "value", "type": Q}
                ),
            ),
            V(
                transform=[{"fold": PROPERTIES, "as": ["property", "value"]}],
                mark="rect",
                encoding=E(
                    x={"field": "col:1", "type": N},
                    y={"field": "value", "type": Q},
                    color={"field": "property", "type": N},
                ),
            ),
            V(
                transform=[{"fold": PROPERTIES, "as": ["property", "value"]}],
                mark="rect",
                encoding=E(
                    x={"field": "col:1", "type": N},
                    y={"field": "property", "type": N},
                    color={"field": "col:2", "type": Q},
                ),
            ),
        ],
    ),
    "penguins-mean-errorbars": (
        V(
            layer=[
                {
                    "mark": "point",
                    "encoding": E(
                        x={"field": "species", "type": N}, y={"field": "body_mass_g", "type": Q, "aggregate": "mean"}
                    ),
                },
                {
                    "mark": "errorbar",
                    "encoding": E(x={"field": "species", "type": N}, y={"field": "body_mass_g", "type": Q}),
                },
            ]
        ),
        V(
            mark="bar",
            encoding=E(x={"field": "species", "type": N}, y={"field": "body_mass_g", "type": Q, "aggregate": "mean"}),
        ),
    ),
    "deg-volcano-threshold-lines": (
        V(
            transform=VOLCANO_ADJUSTED,
            layer=[
                {
                    "mark": "point",
                    "encoding": E(x={"field": "col:4", "type": Q}, y={"field": "minus_log10_p", "type": Q}),
                },
                {"mark": {"type": "rule", "strokeDash": [4, 4]}, "encoding": {"y": {"datum": 1.30103}}},
                {"mark": {"type": "rule", "strokeDash": [4, 4]}, "encoding": {"x": {"datum": 1}}},
                {"mark": {"type": "rule", "strokeDash": [4, 4]}, "encoding": {"x": {"datum": -1}}},
            ],
        ),
        V(
            transform=VOLCANO_ADJUSTED,
            layer=[
                {
                    "mark": "point",
                    "encoding": E(x={"field": "col:4", "type": Q}, y={"field": "minus_log10_p", "type": Q}),
                },
                {"mark": {"type": "rule", "strokeDash": [4, 4]}, "encoding": {"y": {"datum": 1.30103}}},
                {"mark": {"type": "rule", "strokeDash": [4, 4]}, "encoding": {"x": {"datum": 2}}},
                {"mark": {"type": "rule", "strokeDash": [4, 4]}, "encoding": {"x": {"datum": -2}}},
            ],
        ),
    ),
    "penguins-density": (
        V(
            transform=[{"density": "body_mass_g", "groupby": ["species"]}],
            mark="area",
            encoding=E(
                x={"field": "value", "type": Q},
                y={"field": "density", "type": Q},
                color={"field": "species", "type": N},
            ),
        ),
        V(
            transform=[{"density": "body_mass_g"}],
            mark="area",
            encoding=E(x={"field": "value", "type": Q}, y={"field": "density", "type": Q}),
        ),
    ),
    "co2-seasonal-cycle": (
        [
            V(
                mark="line",
                encoding=E(
                    x={"field": "month", "type": "ordinal"}, y={"field": "average", "type": Q, "aggregate": "mean"}
                ),
            ),
            V(
                transform=[{"aggregate": [{"op": "mean", "field": "average", "as": "mean_co2"}], "groupby": ["month"]}],
                mark="line",
                encoding=E(x={"field": "month", "type": "ordinal"}, y={"field": "mean_co2", "type": Q}),
            ),
        ],
        V(mark="line", encoding=E(x={"field": "decimal date", "type": Q}, y={"field": "average", "type": Q})),
    ),
    "co2-dates": (
        V(
            transform=[{"calculate": "datetime(datum.year, datum.month - 1, 1)", "as": "date"}],
            mark="line",
            encoding=E(x={"field": "date", "type": "temporal"}, y={"field": "average", "type": Q}),
        ),
        V(mark="line", encoding=E(x={"field": "decimal date", "type": Q}, y={"field": "average", "type": Q})),
    ),
    "penguins-facet-island": (
        [
            V(mark="point", encoding=E(column={"field": "island", "type": N}, **SCATTER_BILLS)),
            V(facet={"field": "island", "type": N}, spec={"mark": "point", "encoding": SCATTER_BILLS}),
        ],
        V(mark="point", encoding=E(color={"field": "island", "type": N}, **SCATTER_BILLS)),
    ),
    "penguins-scatter-matrix": (
        V(
            repeat={"row": MEASURES, "column": MEASURES},
            spec={
                "mark": "point",
                "encoding": {
                    "x": {"field": {"repeat": "column"}, "type": Q},
                    "y": {"field": {"repeat": "row"}, "type": Q},
                },
            },
        ),
        V(
            repeat={"row": MEASURES[:2], "column": MEASURES[:2]},
            spec={
                "mark": "point",
                "encoding": {
                    "x": {"field": {"repeat": "column"}, "type": Q},
                    "y": {"field": {"repeat": "row"}, "type": Q},
                },
            },
        ),
    ),
    "co2-dual-axis": (
        V(
            layer=[
                {
                    "mark": "line",
                    "encoding": E(x={"field": "decimal date", "type": Q}, y={"field": "average", "type": Q}),
                },
                {
                    "mark": "line",
                    "encoding": E(x={"field": "decimal date", "type": Q}, y={"field": "ndays", "type": Q}),
                },
            ],
            resolve={"scale": {"y": "independent"}},
        ),
        V(
            layer=[
                {
                    "mark": "line",
                    "encoding": E(x={"field": "decimal date", "type": Q}, y={"field": "average", "type": Q}),
                },
                {
                    "mark": "line",
                    "encoding": E(x={"field": "decimal date", "type": Q}, y={"field": "ndays", "type": Q}),
                },
            ]
        ),
    ),
    "co2-loess": (
        [
            V(
                layer=[
                    {
                        "mark": "line",
                        "encoding": E(x={"field": "decimal date", "type": Q}, y={"field": "average", "type": Q}),
                    },
                    {
                        "mark": "line",
                        "transform": [{"loess": "average", "on": "decimal date"}],
                        "encoding": E(x={"field": "decimal date", "type": Q}, y={"field": "average", "type": Q}),
                    },
                ]
            ),
            PILOT_LOESS,
        ],
        [
            V(
                encoding=PILOT_LOESS["spec"]["encoding"],
                layer=[
                    {"mark": "line", "encoding": {"y": {"field": "deseasonalized", "type": Q}}},
                    PILOT_LOESS["spec"]["layer"][1],
                ],
            ),
            V(
                encoding=PILOT_LOESS["spec"]["encoding"],
                layer=[{"mark": "bar"}, PILOT_LOESS["spec"]["layer"][1]],
            ),
            V(
                layer=[
                    {
                        "mark": "line",
                        "encoding": E(x={"field": "decimal date", "type": Q}, y={"field": "average", "type": Q}),
                    },
                    {
                        "mark": "line",
                        "transform": [{"regression": "average", "on": "decimal date"}],
                        "encoding": E(x={"field": "decimal date", "type": Q}, y={"field": "average", "type": Q}),
                    },
                ]
            ),
        ],
    ),
    "penguins-bubble": (
        V(
            mark="point",
            encoding=E(size={"field": "body_mass_g", "type": Q}, shape={"field": "sex", "type": N}, **SCATTER_BILLS),
        ),
        V(
            mark="point",
            encoding=E(size={"field": "body_mass_g", "type": Q}, color={"field": "sex", "type": N}, **SCATTER_BILLS),
        ),
    ),
    "penguins-tooltip": (
        V(
            mark="point",
            encoding=E(tooltip=[{"field": "species"}, {"field": "island"}, {"field": "sex"}], **SCATTER_MASS),
        ),
        V(mark="point", encoding=E(tooltip=[{"field": "species"}], **SCATTER_MASS)),
    ),
    "penguins-brush": (
        [
            V(
                params=[{"name": "brush", "select": "interval"}],
                mark="point",
                encoding=E(
                    color={"condition": {"param": "brush", "field": "species", "type": N}, "value": "lightgray"},
                    **SCATTER_BILLS,
                ),
            ),
            V(
                params=[{"name": "brush", "select": {"type": "interval"}}],
                mark="point",
                encoding=E(
                    color={"condition": {"param": "brush", "field": "species", "type": N}, "value": "grey"},
                    **SCATTER_BILLS,
                ),
            ),
        ],
        V(
            params=[{"name": "pick", "select": "point"}],
            mark="point",
            encoding=E(
                color={"condition": {"param": "pick", "field": "species", "type": N}, "value": "lightgray"},
                **SCATTER_BILLS,
            ),
        ),
    ),
    "penguins-zoom": (
        V(params=[{"name": "grid", "select": "interval", "bind": "scales"}], mark="point", encoding=SCATTER_MASS),
        V(params=[{"name": "grid", "select": "interval"}], mark="point", encoding=SCATTER_MASS),
    ),
}
VEGA.update(VEGA_ONLY)

REFERENCES = {"kepler": KEPLER, "plotly": PLOTLY, "ngl": NGL, "igv": IGV, "vega": VEGA}
BENCHES = sorted(path.parent.name for path in bench.BENCH.glob("*/cases.json"))


def resolve_ids(value, history):
    if isinstance(value, dict):
        return {key: resolve_ids(item, history) for key, item in value.items()}
    if isinstance(value, list):
        return [resolve_ids(item, history) for item in value]
    if isinstance(value, str) and value.startswith("@"):
        return history[value[1:]]["id"]
    return value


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
    return json.loads(answered["content"])["data"]


def grader(benches, name):
    loaded = opening(benches, name)
    cases = {case["id"]: case for case in loaded.cases}

    def grade(case_id, answer):
        return loaded.grade(cases[case_id], resolve_ids(answer, loaded.history))

    return grade


def missed(result):
    return [item["why"] for item in result["checks"] if not item["ok"]]


def test_every_case_passes_its_right_answer_and_fails_its_wrong_one(opened):
    references = REFERENCES[opened.name]
    assert sorted(references) == sorted(case["id"] for case in opened.cases)
    failures = []
    for case in opened.cases:
        right, wrong = references[case["id"]]
        for answer in right if isinstance(right, list) else [right]:
            good = opened.grade(case, resolve_ids(answer, opened.history))
            if not good["passed"]:
                failures.append(
                    (case["id"], "right failed", good.get("issues"), good.get("checks"), good.get("unrequested"))
                )
        for index, answer in enumerate(wrong if isinstance(wrong, list) else [wrong]):
            bad = opened.grade(case, resolve_ids(answer, opened.history))
            if bad["passed"]:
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
    assert not by_name["valid"] and "Zero-based column index as a string" in by_name["issues"]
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
