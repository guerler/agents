"""The bench's visualization choice: which way to show a dataset, from what list_visualizations lists for it.

A case names a dataset and a request in plain words, without the visualization. The model is shown the dataset's
details, list_visualizations for it as a running Galaxy listed it (the bench's `listings`, recorded with
src/benchops/listings.py), and vega_dataset's definition, and answers with {"visualization": "<name>"}, a listed
visualization or vega_dataset, or {"unable": "<reason>"}. An answer is valid when list_visualizations listed it, or it
is vega_dataset for a dataset with columns; the case's checks grade the name.
"""

import json

TOOL = "list_visualizations"
VEGA = "vega_dataset"
MEASURE = "chosen"
SYSTEM = (
    "You choose how Galaxy shows a dataset. Below are the tool calls already made for this request, each with what "
    "it returned: the details of the dataset, the visualizations this Galaxy lists for it, and the definition of "
    "vega_dataset, which charts a dataset with columns from a Vega-Lite specification. Answer the user's request with "
    'one JSON object only: either {"visualization": "<name>"}, the name of a listed visualization or "vega_dataset", '
    'or {"unable": "<reason>"} when none of them can show what is asked with this dataset. When the choice differs '
    'from what was asked, add "note": "<what differs and why>" to it.'
)


def context(bench, case):
    """The tool calls made for a request, in call order, as the model is shown them."""
    agent = bench.agent
    dataset = bench.dataset_id(case)
    return [
        *agent.dataset_context(dataset, []),
        agent.made(TOOL, {"dataset_id": dataset}),
        {"tool": VEGA, "definition": agent.definition(VEGA)},
    ]


def listed(bench, case, olit=False):
    """The names list_visualizations lists for the case's dataset."""
    answered = bench.agent.call(TOOL, {"dataset_id": bench.dataset_id(case)}, olit)
    data = answered["envelope"].get("data") or {}
    data = json.loads(data) if isinstance(data, str) else data
    return [item["name"] for item in data.get("visualizations") or []]


def check(bench, case, config, olit=False):
    """A choice is accepted when list_visualizations lists it, or it is vega_dataset for a dataset with columns."""
    chosen = config.get("visualization")
    columns = (bench.history[case["dataset"]]["galaxy"] or {}).get("metadata_columns")
    offered = listed(bench, case, olit) + ([VEGA] if columns else [])
    accepted = isinstance(chosen, str) and chosen in offered
    refusal = None if accepted else f"{chosen!r} is not offered for this dataset; offered: {', '.join(offered)}"
    return {"saved": {"visualization": chosen} if accepted else None, "refusal": refusal}


def compare(bench, case):
    """A choice is graded by the case's checks alone."""
    return None, None
