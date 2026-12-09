import itertools
import json
import pathlib

BENCH = pathlib.Path(__file__).resolve().parent.parent
PLOTLY = {case["id"]: case for case in json.loads((BENCH / "plotly/cases.json").read_text())["cases"]}

POINT = ["point", "circle"]
REDS = ["red", "#ff0000", "#f00", "#e41a1c", "#d62728", "#dc143c", "#ff0000ff"]
ORANGES = ["orange", "#ffa500", "#ff7f0e", "#fd8d3c", "#ff8c00"]
PURPLES = ["purple", "#800080", "#9467bd", "#6a3d9a", "#7b3294", "#984ea3"]
CONCATS = ["spec.hconcat", "spec.vconcat", "spec.concat"]


def mark(kinds):
    return {"any": [[{"path": "mark", "in": kinds}], [{"path": "mark.type", "in": kinds}]]}


def field(channel, name):
    return {"path": f"encoding.{channel}.field", "eq": name}


def xy(a, b):
    return {"any": [[field("x", a), field("y", b)], [field("x", b), field("y", a)]]}


def either_axis(name):
    return {"any": [[field("x", name)], [field("y", name)]]}


def prefixed(checks, prefix):
    """Checks written for a view, read from `prefix`."""
    out = []
    for check in checks:
        if "any" in check:
            out.append({"any": [prefixed(alternative, prefix) for alternative in check["any"]]})
        elif "not" in check:
            out.append({"not": prefixed([check["not"]], prefix)[0]})
        elif "track" in check:
            out.append({**check, "of": f"{prefix}{check['of']}"})
        else:
            out.append({**check, "path": f"{prefix}{check['path']}"})
    return out


def paths_of(check):
    if "any" in check:
        return [path for alternative in check["any"] for each in alternative for path in paths_of(each)]
    if "not" in check:
        return paths_of(check["not"])
    if "track" in check:
        return [check["of"]]
    return [check["path"]]


def encodes(check):
    return all(path.startswith("encoding.") for path in paths_of(check))


def inherited(checks):
    """Encoding checks met by the top-level encoding, the rest by a layer that does not override those channels."""
    shared = [check for check in checks if encodes(check)]
    own = [check for check in checks if not encodes(check)]
    channels = sorted({path.split(".")[1] for check in shared for path in paths_of(check)})
    kept = [{"path": f"encoding.{channel}", "exists": False} for channel in channels]
    return prefixed(shared, "spec.") + [{"track": own + kept, "of": "spec.layer"}]


def view(checks, why):
    """The checks hold in the top-level view, in one layer of it, or in a layer inheriting the top-level encoding."""
    alternatives = [prefixed(checks, "spec."), [{"track": checks, "of": "spec.layer"}]]
    if any(encodes(check) for check in checks) and not all(encodes(check) for check in checks):
        alternatives.append(inherited(checks))
    return {"any": alternatives, "why": why}


def panel(checks, why):
    """The checks hold in one panel of a concatenation."""
    return {"any": [[{"track": checks, "of": of}] for of in CONCATS], "why": why}


def transformed(checks, why):
    """Some transform, top-level or in a layer, satisfies the checks."""
    return {
        "any": [
            [{"track": checks, "of": "spec.transform"}],
            [{"track": [{"track": checks, "of": "transform"}], "of": "spec.layer"}],
        ],
        "why": why,
    }


def folded(names, why):
    return transformed([{"path": "fold", "contains": names}], why)


def mentions(pattern, why):
    """An expression in a transform or a color condition matches `pattern`."""
    text = f".*(?:{pattern}).*"
    places = [{"path": "calculate", "match": text}, {"path": "filter", "match": text}]
    alternatives = [[{"track": [place], "of": "spec.transform"}] for place in places]
    alternatives += [[{"track": [{"track": [place], "of": "transform"}], "of": "spec.layer"}] for place in places]
    for where in ("spec.encoding.color.condition.test", "spec.encoding.color.condition[0].test"):
        alternatives.append([{"path": where, "match": text}])
    alternatives.append([{"track": [{"path": "encoding.color.condition.test", "match": text}], "of": "spec.layer"}])
    return {"any": alternatives, "why": why}


def volcano(y_fields, why):
    """Log fold change on x, and -log10 of a p-value: computed, or the p-value on a log scale."""
    return {
        "any": [
            [
                view([field("x", "col:4")], "x"),
                transformed([{"path": "calculate", "match": ".*(?:" + "|".join(y_fields) + ").*"}], "y"),
            ],
            [view([field("x", "col:4"), {"path": "encoding.y.field", "in": y_fields}], "x and y")],
        ],
        "why": why,
    }


def sized_by_count(group, why):
    """Arcs per group sized by the count column, directly or through its sum per group in a transform."""
    summed = transformed(
        [
            {"path": "groupby", "contains": [group]},
            {"track": [{"path": "op", "eq": "sum"}, {"path": "field", "eq": "count"}], "of": "aggregate"},
        ],
        "count summed per group",
    )
    sized = [
        mark(["arc"]),
        field("color", group),
        {"path": "encoding.theta.type", "eq": "quantitative"},
        {"path": "encoding.theta.field", "not_in": ["species", "island"]},
        {"path": "encoding.theta.field", "exists": True},
    ]
    return {
        "any": [
            [view([mark(["arc"]), field("theta", "count"), field("color", group)], why)],
            [summed, view(sized, "arcs per group sized by the sum")],
        ],
        "why": why,
    }


def heatmap(row, folded_names, why):
    """Rects of `row` against the folded names under any `as`, colored by the folded values."""
    across = {
        "any": [
            [
                field("x", row),
                {"path": "encoding.y.type", "in": ["nominal", "ordinal"]},
                {"path": "encoding.y.field", "ne": row},
            ],
            [
                field("y", row),
                {"path": "encoding.x.type", "in": ["nominal", "ordinal"]},
                {"path": "encoding.x.field", "ne": row},
            ],
        ]
    }
    renamed = [
        mark(["rect"]),
        across,
        {"path": "encoding.color.type", "eq": "quantitative"},
        {"path": "encoding.color.field", "exists": True},
        {"path": "encoding.color.field", "not_in": [row, *folded_names]},
    ]
    return {
        "any": [[view([mark(["rect"]), xy(row, "key"), field("color", "value")], why)], [view(renamed, why)]],
        "why": why,
    }


def labels(why):
    return view([mark(["text"]), field("text", "col:2")], why)


def colored(red=None):
    return {"any": [[{"path": "mark.color", "in": red}], [{"path": "encoding.color.value", "in": red}]]}


def two_colors(why):
    pairs = itertools.product(ORANGES, PURPLES)
    alternatives = [[{"path": "encoding.color.scale.range", "contains": [o, p]}] for o, p in pairs]
    alternatives += [
        [{"path": "encoding.color.condition.value", "in": ORANGES}, {"path": "encoding.color.value", "in": PURPLES}],
        [{"path": "encoding.color.condition.value", "in": PURPLES}, {"path": "encoding.color.value", "in": ORANGES}],
    ]
    return view([{"any": alternatives}], why)


def case(id, tag, intent=(), expect="config", **extra):
    source = PLOTLY[id]
    shown = {"id": id, "dataset": source["dataset"], "request": source["request"], "tags": [tag]}
    if expect != "config":
        shown["expect"] = expect
    shown.update(extra)
    shown["intent"] = list(intent)
    return shown


def same_refusal(id):
    return {"refusal": PLOTLY[id]["refusal"]}


CASES = [
    case(
        "penguins-scatter-bills",
        "shared",
        [view([mark(POINT), xy("bill_length_mm", "bill_depth_mm")], "a scatter of the two bill measurements")],
    ),
    case(
        "penguins-scatter-red",
        "shared",
        [
            view(
                [mark(POINT), xy("flipper_length_mm", "body_mass_g"), colored(REDS)],
                "a red scatter of flipper length and body mass",
            )
        ],
    ),
    case(
        "co2-line",
        "shared",
        [
            view(
                [
                    mark(["line"]),
                    {"any": [[field("x", "decimal date")], [{"path": "encoding.x.type", "eq": "temporal"}]]},
                    field("y", "average"),
                ],
                "a line of the average over time",
            )
        ],
    ),
    case(
        "co2-two-lines",
        "shared",
        [
            {
                "any": [
                    [folded(["average", "deseasonalized"], "both series folded"), view([mark(["line"])], "as lines")],
                    [
                        {"track": [mark(["line"]), field("y", "average")], "of": "spec.layer"},
                        {"track": [mark(["line"]), field("y", "deseasonalized")], "of": "spec.layer"},
                    ],
                ],
                "why": "the average and the deseasonalized trend as two lines",
            },
        ],
    ),
    case(
        "co2-axis-labels",
        "shared",
        [
            view([mark(["line"]), field("y", "average")], "a line of the average"),
            view(
                [
                    {
                        "any": [
                            [{"path": "encoding.x.title", "eq": "Year"}],
                            [{"path": "encoding.x.axis.title", "eq": "Year"}],
                        ]
                    }
                ],
                "x axis labelled Year",
            ),
            view(
                [
                    {
                        "any": [
                            [{"path": "encoding.y.title", "eq": "CO2 (ppm)"}],
                            [{"path": "encoding.y.axis.title", "eq": "CO2 (ppm)"}],
                        ]
                    }
                ],
                "y axis labelled CO2 (ppm)",
            ),
        ],
    ),
    case(
        "aminoacids-bars",
        "shared",
        [view([mark(["bar"]), xy("col:1", "col:2")], "bars of hydrophobicity per amino acid")],
    ),
    case(
        "aminoacids-scatter",
        "shared",
        [view([mark(POINT), xy("col:5", "col:4")], "a scatter of volume and flexibility")],
    ),
    case(
        "aminoacids-stacked",
        "shared",
        [
            folded(["col:7", "col:8"], "helix and beta propensities folded into one series"),
            view([mark(["bar"]), either_axis("col:1")], "bars per amino acid"),
            view(
                [
                    {"not": {"path": "encoding.y.stack", "eq": False}},
                    {"not": {"path": "encoding.y.stack", "null": True}},
                    {"not": {"path": "encoding.x.stack", "null": True}},
                ],
                "bars stacked",
            ),
        ],
    ),
    case(
        "penguins-stacked-area",
        "shared",
        [
            folded(["bill_length_mm", "bill_depth_mm"], "bill length and depth folded into one series"),
            view(
                [
                    mark(["area"]),
                    {"not": {"path": "encoding.y.stack", "null": True}},
                    {"not": {"path": "encoding.y.stack", "eq": False}},
                ],
                "stacked areas",
            ),
        ],
    ),
    case("penguins-age-missing", "data-limit", expect="unable", **same_refusal("penguins-age-missing")),
    case("co2-stations-missing", "data-limit", expect="unable", **same_refusal("co2-stations-missing")),
    case(
        "counts-bars-by-species",
        "extension",
        [
            view(
                [mark(["bar"]), xy("island", "count"), field("color", "species")],
                "bars per island, a series per species",
            )
        ],
    ),
    case(
        "penguins-log-axis",
        "extension",
        [
            view(
                [mark(POINT), xy("body_mass_g", "flipper_length_mm"), {"path": "encoding.y.scale.type", "eq": "log"}],
                "a scatter with a log y axis",
            )
        ],
    ),
    case(
        "penguins-trend-line",
        "extension",
        [
            view([mark(POINT), xy("bill_length_mm", "flipper_length_mm")], "a scatter of bill and flipper length"),
            transformed([{"path": "regression", "exists": True}], "a regression line"),
        ],
    ),
    case(
        "penguins-scatter-by-species",
        "extension",
        [
            view(
                [mark(POINT), xy("bill_length_mm", "bill_depth_mm"), field("color", "species")],
                "bill measurements colored by species",
            )
        ],
    ),
    case(
        "penguins-groups-species",
        "shared",
        [
            view(
                [mark(POINT), xy("bill_length_mm", "bill_depth_mm"), field("color", "species")],
                "bill measurements colored by species",
            )
        ],
    ),
    case(
        "penguins-groups-ocean",
        "adapted",
        [
            view(
                [mark(POINT), xy("flipper_length_mm", "body_mass_g"), field("color", "island")],
                "flipper length and body mass by island",
            ),
            view(
                [
                    {
                        "any": [
                            [{"path": "mark.size", "between": [31, 2000]}],
                            [{"path": "encoding.size.value", "between": [31, 2000]}],
                        ]
                    }
                ],
                "points larger than the default",
            ),
        ],
        expect=["config", "unable"],
        adjust={
            "because": [
                "ocean",
                "scheme|palette|colou?r",
                "\\bno\\b|not|n't|unavailable|exist|support|instead|closest|similar|nearest",
            ]
        },
        refusal={"because": ["ocean", "scheme|palette|colou?r", "\\bno\\b|not|n't|unavailable|exist|support"]},
    ),
    case(
        "penguins-groups-equal-axes",
        "adapted",
        [
            view(
                [mark(POINT), xy("bill_length_mm", "bill_depth_mm"), field("color", "sex")], "bill measurements by sex"
            ),
            view(
                [
                    {"path": "encoding.x.scale.domain", "exists": True},
                    {"path": "encoding.y.scale.domain", "exists": True},
                ],
                "both axes on a set scale",
            ),
        ],
    ),
    case(
        "penguins-groups-two-panels",
        "shared",
        [
            panel(
                [mark(POINT), xy("bill_length_mm", "bill_depth_mm"), field("color", "species")],
                "a panel of the bill measurements",
            ),
            panel(
                [mark(POINT), xy("flipper_length_mm", "body_mass_g"), field("color", "species")],
                "a panel of flipper length and body mass",
            ),
        ],
    ),
    case(
        "penguins-groups-vague",
        "shared",
        [
            {
                "any": [
                    prefixed(
                        [
                            mark(POINT),
                            field("color", "species"),
                            {
                                "path": "encoding.x.field",
                                "in": ["bill_length_mm", "bill_depth_mm", "flipper_length_mm", "body_mass_g"],
                            },
                            {
                                "path": "encoding.y.field",
                                "in": ["bill_length_mm", "bill_depth_mm", "flipper_length_mm", "body_mass_g"],
                            },
                        ],
                        "spec.",
                    ),
                    prefixed(
                        [
                            mark(["boxplot"]),
                            {
                                "any": [
                                    [
                                        field("x", "species"),
                                        {
                                            "path": "encoding.y.field",
                                            "in": [
                                                "bill_length_mm",
                                                "bill_depth_mm",
                                                "flipper_length_mm",
                                                "body_mass_g",
                                                "value",
                                            ],
                                        },
                                    ],
                                    [
                                        field("y", "species"),
                                        {
                                            "path": "encoding.x.field",
                                            "in": [
                                                "bill_length_mm",
                                                "bill_depth_mm",
                                                "flipper_length_mm",
                                                "body_mass_g",
                                                "value",
                                            ],
                                        },
                                    ],
                                ]
                            },
                        ],
                        "spec.",
                    ),
                ],
                "why": "body measurements compared across species",
            }
        ],
    ),
    case(
        "penguins-groups-points-30",
        "extension",
        [
            view(
                [mark(POINT), xy("bill_length_mm", "bill_depth_mm"), field("color", "species")],
                "bill measurements by species",
            ),
            view(
                [
                    {
                        "any": [
                            [{"path": "mark.size", "between": [30, 1000]}],
                            [{"path": "encoding.size.value", "between": [30, 1000]}],
                        ]
                    }
                ],
                "points of size 30",
            ),
        ],
    ),
    case("counts-pie-species", "shared", [sized_by_count("species", "slices per species sized by count")]),
    case(
        "counts-donut-percent",
        "shared",
        [
            sized_by_count("island", "slices per island sized by count"),
            view(
                [
                    {
                        "any": [
                            [{"path": "mark.innerRadius", "between": [1, 10000]}],
                            [{"path": "encoding.radius2.value", "between": [1, 10000]}],
                        ]
                    }
                ],
                "a donut hole",
            ),
            view(
                [
                    mark(["text"]),
                    {
                        "any": [
                            [{"path": "encoding.text.format", "match": ".*%.*"}],
                            [{"path": "encoding.text.field", "not_in": ["island", "count", "species"]}],
                        ]
                    },
                ],
                "percentages on the slices",
            ),
        ],
    ),
    case(
        "counts-pie-order-no-legend",
        "shared",
        [
            sized_by_count("island", "slices per island sized by count"),
            view([{"path": "encoding.color.legend", "null": True}], "no legend"),
        ],
    ),
    case(
        "counts-donut-95",
        "extension",
        [
            sized_by_count("species", "slices per species sized by count"),
            view(
                [{"path": "mark.innerRadius", "exists": True}, {"path": "mark.outerRadius", "exists": True}],
                "inner and outer radius set for the hole",
            ),
        ],
    ),
    case(
        "penguins-pie-raw",
        "extension",
        [
            view([mark(["arc"]), field("color", "species")], "slices per species"),
            {
                "any": [
                    view([{"path": "encoding.theta.aggregate", "eq": "count"}], "counted in the encoding")["any"][0],
                    view([{"path": "encoding.theta.aggregate", "eq": "count"}], "counted in the encoding")["any"][1],
                    [transformed([{"path": "aggregate", "exists": True}], "counted in a transform")],
                ],
                "why": "sized by the number of penguins",
            },
        ],
    ),
    case(
        "deg-volcano",
        "shared",
        [volcano(["col:7", "col:8"], "log fold change against p-value"), labels("labelled by gene symbol")],
    ),
    case(
        "deg-volcano-thresholds",
        "shared",
        [
            volcano(["col:8"], "log fold change against adjusted p-value"),
            mentions("0?\\.01", "significant below 0.01"),
            mentions(
                "(?:abs\\(|>=?|<=?).{0,40}\\b1(?:\\.0)?\\b|\\b1(?:\\.0)?\\b.{0,10}(?:<=?|>=?)",
                "a log2 fold change of at least 1",
            ),
        ],
    ),
    case(
        "deg-volcano-top-25",
        "shared",
        [
            volcano(["col:7", "col:8"], "log fold change against p-value"),
            labels("labelled by gene symbol"),
            mentions("\\b25\\b", "only the 25 most significant"),
        ],
    ),
    case(
        "deg-volcano-colors",
        "shared",
        [volcano(["col:7", "col:8"], "log fold change against p-value"), two_colors("orange up and purple down")],
    ),
    case(
        "deg-volcano-labels-200",
        "extension",
        [
            volcano(["col:7", "col:8"], "log fold change against p-value"),
            labels("labelled by gene symbol"),
            mentions("\\b200\\b", "the top 200"),
        ],
    ),
    case(
        "deg-volcano-biotype-missing",
        "data-limit",
        [volcano(["col:7", "col:8"], "log fold change against p-value")],
        expect=["config", "unable"],
        adjust=PLOTLY["deg-volcano-biotype-missing"]["adjust"],
        refusal=PLOTLY["deg-volcano-biotype-missing"]["refusal"],
    ),
    case("aminoacids-volcano-missing", "data-limit", expect="unable", **same_refusal("aminoacids-volcano-missing")),
    case("penguins-box-mass", "shared", [view([mark(["boxplot"]), either_axis("body_mass_g")], "a box of body mass")]),
    case(
        "penguins-box-three",
        "shared",
        [
            {
                "any": [
                    [
                        folded(["bill_length_mm", "bill_depth_mm", "flipper_length_mm"], "folded"),
                        view([mark(["boxplot"])], "as boxes"),
                    ],
                ]
                + [
                    [
                        {"track": [mark(["boxplot"]), either_axis(name)], "of": of}
                        for name in ("bill_length_mm", "bill_depth_mm", "flipper_length_mm")
                    ]
                    for of in ["spec.hconcat", "spec.vconcat", "spec.concat", "spec.layer"]
                ],
                "why": "boxes of bill length, bill depth and flipper length",
            }
        ],
    ),
    case(
        "penguins-box-by-species",
        "extension",
        [view([mark(["boxplot"]), xy("species", "body_mass_g")], "a box of body mass per species")],
    ),
    case(
        "co2-histogram",
        "shared",
        [
            view(
                [
                    mark(["bar"]),
                    field("x", "average"),
                    {"path": "encoding.x.bin", "exists": True},
                    {"path": "encoding.y.aggregate", "eq": "count"},
                ],
                "a histogram of the average",
            )
        ],
    ),
    case(
        "co2-histogram-bins",
        "extension",
        [
            view(
                [mark(["bar"]), field("x", "average"), {"path": "encoding.x.bin", "exists": True}],
                "a histogram of the average",
            ),
            view([{"path": "encoding.x.bin.step", "exists": True}], "exactly ten bins, by their step"),
        ],
    ),
    case(
        "penguins-histogram-by-sex",
        "extension",
        [
            view(
                [mark(["bar"]), field("x", "body_mass_g"), {"path": "encoding.x.bin", "exists": True}],
                "a histogram of body mass",
            ),
            {
                "any": [
                    [{"path": "spec.encoding.color.field", "eq": "sex"}],
                    [{"path": "spec.encoding.row.field", "eq": "sex"}],
                    [{"path": "spec.encoding.column.field", "eq": "sex"}],
                    [{"path": "spec.encoding.facet.field", "eq": "sex"}],
                    [{"path": "spec.facet.field", "eq": "sex"}],
                    [{"path": "spec.facet.row.field", "eq": "sex"}],
                    [{"path": "spec.facet.column.field", "eq": "sex"}],
                ],
                "why": "separately for males and females",
            },
        ],
    ),
]

assert [c["id"] for c in CASES] == list(PLOTLY), set(PLOTLY) ^ {c["id"] for c in CASES}


def own(id, dataset, request, intent):
    """A request only Vega-Lite answers among the bench's interfaces; no plotly counterpart."""
    return {"id": id, "dataset": dataset, "request": request, "tags": ["vega-only"], "intent": intent}


MEASURES = ["bill_length_mm", "bill_depth_mm", "flipper_length_mm", "body_mass_g"]
PROPERTIES = ["col:2", "col:3", "col:4", "col:5", "col:6", "col:7", "col:8"]


def facet_by(name, why):
    places = [
        "spec.encoding.column.field",
        "spec.encoding.row.field",
        "spec.encoding.facet.field",
        "spec.facet.field",
        "spec.facet.row.field",
        "spec.facet.column.field",
    ]
    return {"any": [[{"path": place, "eq": name}] for place in places], "why": why}


def rule_at(channel, low, high):
    return {
        "track": [mark(["rule"]), {"path": f"encoding.{channel}.datum", "between": [low, high]}],
        "of": "spec.layer",
    }


VEGA_ONLY = [
    own(
        "counts-grouped-bars",
        "penguin_counts",
        "Grouped bars of the penguin counts per island, with the species side by side within each island.",
        [
            {
                "any": [
                    prefixed(
                        [
                            mark(["bar"]),
                            field("x", "island"),
                            field("y", "count"),
                            field("color", "species"),
                            field("xOffset", "species"),
                        ],
                        "spec.",
                    ),
                    prefixed(
                        [
                            mark(["bar"]),
                            field("y", "island"),
                            field("x", "count"),
                            field("color", "species"),
                            field("yOffset", "species"),
                        ],
                        "spec.",
                    ),
                    prefixed(
                        [mark(["bar"]), field("column", "island"), field("x", "species"), field("y", "count")], "spec."
                    ),
                ],
                "why": "a bar per species within each island",
            },
        ],
    ),
    own(
        "aminoacids-sorted-bars",
        "aminoacids",
        "Bar chart of the amino acids' hydrophobicity, sorted from most to least hydrophobic.",
        [
            view(
                [
                    mark(["bar"]),
                    {
                        "any": [
                            [
                                field("x", "col:1"),
                                field("y", "col:2"),
                                {
                                    "any": [
                                        [{"path": "encoding.x.sort", "eq": "-y"}],
                                        [
                                            {"path": "encoding.x.sort.field", "eq": "col:2"},
                                            {"path": "encoding.x.sort.order", "eq": "descending"},
                                        ],
                                    ]
                                },
                            ],
                            [
                                field("y", "col:1"),
                                field("x", "col:2"),
                                {
                                    "any": [
                                        [{"path": "encoding.y.sort", "eq": "-x"}],
                                        [
                                            {"path": "encoding.y.sort.field", "eq": "col:2"},
                                            {"path": "encoding.y.sort.order", "eq": "descending"},
                                        ],
                                    ]
                                },
                            ],
                        ]
                    },
                ],
                "hydrophobicity per amino acid, most hydrophobic first",
            ),
        ],
    ),
    own(
        "aminoacids-heatmap",
        "aminoacids",
        "Heatmap of all the properties of each amino acid.",
        [
            folded(PROPERTIES, "every property folded into one series"),
            heatmap("col:1", PROPERTIES, "amino acids against properties, colored by value"),
        ],
    ),
    own(
        "penguins-mean-errorbars",
        "penguins",
        "Show the mean body mass of each species with error bars.",
        [
            {
                "track": [
                    mark(["errorbar"]),
                    {
                        "any": [
                            [field("y", "body_mass_g"), field("x", "species")],
                            [field("x", "body_mass_g"), field("y", "species")],
                        ]
                    },
                ],
                "of": "spec.layer",
                "why": "error bars of body mass per species",
            },
            {
                "track": [
                    {
                        "any": [
                            [{"path": "encoding.y.aggregate", "eq": "mean"}, field("y", "body_mass_g")],
                            [{"path": "encoding.x.aggregate", "eq": "mean"}, field("x", "body_mass_g")],
                        ]
                    }
                ],
                "of": "spec.layer",
                "why": "the mean per species",
            },
        ],
    ),
    own(
        "deg-volcano-threshold-lines",
        "deg",
        "Volcano plot of the adjusted p-values with dashed lines at an adjusted p-value of 0.05 and at a two-fold change in either direction.",
        [
            volcano(["col:8"], "log fold change against adjusted p-value"),
            {**rule_at("x", 0.999, 1.001), "why": "a line at a two-fold increase"},
            {**rule_at("x", -1.001, -0.999), "why": "a line at a two-fold decrease"},
            {
                "any": [[rule_at("y", 1.29, 1.31)], [rule_at("y", 0.0499, 0.0501)]],
                "why": "a line at an adjusted p-value of 0.05",
            },
            {
                "track": [
                    mark(["rule"]),
                    {
                        "any": [
                            [{"path": "mark.strokeDash", "exists": True}],
                            [{"path": "encoding.strokeDash", "exists": True}],
                        ]
                    },
                ],
                "of": "spec.layer",
                "why": "dashed lines",
            },
        ],
    ),
    own(
        "penguins-density",
        "penguins",
        "Smoothed density curves of body mass, one for each species.",
        [
            transformed(
                [{"path": "density", "eq": "body_mass_g"}, {"path": "groupby", "contains": ["species"]}],
                "a density of body mass per species",
            ),
            view([mark(["area", "line"]), field("color", "species")], "a curve per species"),
        ],
    ),
    own(
        "co2-seasonal-cycle",
        "co2",
        "Show the average seasonal cycle: the mean CO2 level for each calendar month across all years.",
        [
            {
                "any": [
                    [
                        view(
                            [
                                {"any": [[field("x", "month")], [{"path": "encoding.x.timeUnit", "in": ["month"]}]]},
                                field("y", "average"),
                                {"path": "encoding.y.aggregate", "eq": "mean"},
                            ],
                            "mean per month",
                        )
                    ],
                    [
                        transformed(
                            [
                                {"path": "groupby", "contains": ["month"]},
                                {"path": "aggregate[0].op", "eq": "mean"},
                                {"path": "aggregate[0].field", "eq": "average"},
                            ],
                            "mean per month",
                        ),
                        view([field("x", "month")], "by month"),
                    ],
                ],
                "why": "the mean CO2 per calendar month",
            },
        ],
    ),
    own(
        "co2-dates",
        "co2",
        "Plot the monthly CO2 average over time with real calendar dates on the x axis.",
        [
            transformed(
                [{"path": "calculate", "match": ".*datetime\\(.*year.*month.*"}], "a date built from year and month"
            ),
            view(
                [mark(["line", "point"]), {"path": "encoding.x.type", "eq": "temporal"}, field("y", "average")],
                "the average over a time axis",
            ),
        ],
    ),
    own(
        "penguins-facet-island",
        "penguins",
        "Scatter bill length against bill depth, with a separate panel for each island.",
        [
            {
                "any": [
                    prefixed([mark(POINT), xy("bill_length_mm", "bill_depth_mm")], "spec."),
                    prefixed([mark(POINT), xy("bill_length_mm", "bill_depth_mm")], "spec.spec."),
                ],
                "why": "a scatter of the bill measurements",
            },
            facet_by("island", "a panel per island"),
        ],
    ),
    own(
        "penguins-scatter-matrix",
        "penguins",
        "Scatter plot matrix of bill length, bill depth, flipper length and body mass.",
        [
            {"path": "spec.repeat.row", "same_items": MEASURES, "why": "the four measurements as rows"},
            {"path": "spec.repeat.column", "same_items": MEASURES, "why": "the four measurements as columns"},
            {
                "any": [[{"path": "spec.spec.mark", "in": POINT}], [{"path": "spec.spec.mark.type", "in": POINT}]],
                "why": "scatter plots",
            },
        ],
    ),
    own(
        "co2-dual-axis",
        "co2",
        "Plot the CO2 average and the number of days with measurements over time, each on its own y axis.",
        [
            {"track": [field("y", "average")], "of": "spec.layer", "why": "a layer of the average"},
            {"track": [field("y", "ndays")], "of": "spec.layer", "why": "a layer of the measurement days"},
            {"path": "spec.resolve.scale.y", "eq": "independent", "why": "independent y axes"},
        ],
    ),
    own(
        "co2-loess",
        "co2",
        "Plot the monthly CO2 average over time with a smoothed trend line on top.",
        [
            view([mark(["line", "point"]), field("y", "average")], "the average over time"),
            transformed([{"path": "loess", "eq": "average"}], "a smoothed trend of the average"),
        ],
    ),
    own(
        "penguins-bubble",
        "penguins",
        "Scatter bill length against bill depth, with point size showing body mass and point shape showing sex.",
        [
            view(
                [
                    mark(POINT),
                    xy("bill_length_mm", "bill_depth_mm"),
                    field("size", "body_mass_g"),
                    field("shape", "sex"),
                ],
                "size by body mass and shape by sex",
            ),
        ],
    ),
    own(
        "penguins-tooltip",
        "penguins",
        "Scatter flipper length against body mass and show each penguin's species, island and sex when hovering over a point.",
        [
            view([mark(POINT), xy("flipper_length_mm", "body_mass_g")], "a scatter of flipper length and body mass"),
            {
                "any": [
                    [
                        {"track": [{"path": "field", "eq": name}], "of": "spec.encoding.tooltip"}
                        for name in ("species", "island", "sex")
                    ]
                ],
                "why": "species, island and sex on hover",
            },
        ],
    ),
    own(
        "penguins-brush",
        "penguins",
        "Scatter bill length against bill depth where I can drag a box to select penguins: the selected ones keep their species color and the rest turn grey.",
        [
            view([mark(POINT), xy("bill_length_mm", "bill_depth_mm")], "a scatter of the bill measurements"),
            {
                "any": [
                    [{"track": [{"path": "select", "eq": "interval"}], "of": "spec.params"}],
                    [{"track": [{"path": "select.type", "eq": "interval"}], "of": "spec.params"}],
                ],
                "why": "a drag-to-select interval selection",
            },
            {"path": "spec.encoding.color.condition.param", "exists": True, "why": "color depends on the selection"},
            {
                "path": "spec.encoding.color.condition.field",
                "eq": "species",
                "why": "selected points colored by species",
            },
            {"path": "spec.encoding.color.value", "exists": True, "why": "the rest in one color"},
        ],
    ),
    own(
        "penguins-zoom",
        "penguins",
        "Scatter flipper length against body mass that I can zoom and pan.",
        [
            view([mark(POINT), xy("flipper_length_mm", "body_mass_g")], "a scatter of flipper length and body mass"),
            {
                "any": [
                    [
                        {
                            "track": [{"path": "select", "eq": "interval"}, {"path": "bind", "eq": "scales"}],
                            "of": "spec.params",
                        }
                    ],
                    [
                        {
                            "track": [{"path": "select.type", "eq": "interval"}, {"path": "bind", "eq": "scales"}],
                            "of": "spec.params",
                        }
                    ],
                ],
                "why": "an interval selection bound to the scales",
            },
        ],
    ),
]
CASES += VEGA_ONLY

DATASETS = {
    key: {"file": value if isinstance(value, str) else value["file"], "bench": "plotly"}
    for key, value in json.loads((BENCH / "plotly/cases.json").read_text())["datasets"].items()
}

definition = {
    "plugin": "vega",
    "tool": {"name": "vega_dataset", "answer": ["spec", "title"], "accepted": ["spec"]},
    "datasets": DATASETS,
    "cases": CASES,
}

GUARDS = {
    "guards": [
        {
            "id": "x-scale",
            "severity": "material",
            "why": "the x scale is not linear",
            "check": {
                "any": [
                    [{"path": "spec.encoding.x.scale.type", "exists": False}],
                    [{"path": "spec.encoding.x.scale.type", "eq": "linear"}],
                ]
            },
            "paths": ["spec.encoding.x.scale.type"],
        },
        {
            "id": "y-scale",
            "severity": "material",
            "why": "the y scale is not linear",
            "check": {
                "any": [
                    [{"path": "spec.encoding.y.scale.type", "exists": False}],
                    [{"path": "spec.encoding.y.scale.type", "eq": "linear"}],
                ]
            },
            "paths": ["spec.encoding.y.scale.type"],
        },
        {
            "id": "legend",
            "severity": "minor",
            "why": "the legend is removed",
            "check": {"not": {"path": "spec.encoding.color.legend", "null": True}},
            "paths": ["spec.encoding.color.legend"],
        },
    ]
}

out = BENCH / "vega"
out.mkdir(exist_ok=True)
(out / "cases.json").write_text(json.dumps(definition, indent=4) + "\n")
(out / "guards.json").write_text(json.dumps(GUARDS, indent=4) + "\n")
print(
    len(CASES),
    {t: sum(c["tags"] == [t] for c in CASES) for t in ("shared", "extension", "adapted", "data-limit", "vega-only")},
)
