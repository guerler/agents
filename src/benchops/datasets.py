"""The bench's dataset tools, show_visualization and vega_dataset: a case's request is about one of the bench's
datasets, `dataset`, and any `related_datasets`.

What differs between them is declared, not inferred from the tool's name. A bench with `visualizations` shows the
model get_visualization_details, the datasets' details and the options of inputs whose choices Galaxy lists, and
passes each answer to its tool with the visualization; one without shows the datasets' details, the answers of any
`supplied` operations and the tool's definition. A tool that sets `plotted` has its accepted answers compared by what
they plot with what the case's right answers plot, or for a case graded by its checks alone required to plot data.
"""

import json

from benchops import grading

MEASURE = "plotted"


def context(bench, case):
    """The tool calls made for a request, in call order, as the model is shown them."""
    agent = bench.agent
    dataset = bench.dataset_id(case)
    related = [bench.history[key]["id"] for key in case.get("related_datasets", [])]
    if bench.sources:
        shown = agent.visualization_context(bench.visualization(case), dataset, related)
    else:
        given = [
            {**agent.made(operation, {"dataset_id": each}), "supplied": True}
            for operation in bench.supplied
            for each in (dataset, *related)
        ]
        tool = bench.tool["name"]
        shown = agent.dataset_context(dataset, related) + given + [{"tool": tool, "definition": agent.definition(tool)}]
    return shown


def check(bench, case, config, olit=False):
    """The tool's verdict on an answer for the case's dataset, and its visualization where the bench has them."""
    arguments = {"dataset_id": bench.dataset_id(case), **config}
    if bench.sources:
        arguments["visualization"] = bench.visualization(case)
    return bench.agent.check(bench.tool["name"], arguments, bench.tool["accepted"], olit)


def compared(tool, case):
    """A case is graded by what it plots where the bench's tool plots data, the case has a right config and does not
    opt out."""
    right = [answer for answer in case.get("right", []) if "unable" not in answer] or case.get("references")
    return bool(tool.get("plotted")) and case.get("plotted", True) and bool(right)


def compare(bench, case):
    """How an accepted answer is measured: against what the case's right answers plot, or, for a case of a plotting
    tool graded by its checks alone, by whether it plots data. Neither for a tool that plots nothing."""

    def against(saved):
        return summary(evaluate(bench, saved["spec"]), references(bench, case))

    def draws(saved):
        return summary(evaluate(bench, saved["spec"]), [])

    plotting = bool(bench.tool.get("plotted"))
    return (against, None) if compared(bench.tool, case) else (None, draws if plotting else None)


def evaluate(bench, spec):
    """What a spec plots, evaluated once; a grader that does not run is asked again next time."""
    key = json.dumps(spec, sort_keys=True)
    with bench.evaluating:
        plot = bench.evaluated.get(key) or bench.agent.plotted({"spec": spec}, bench.files) or {}
        if not plot.get("infrastructure"):
            bench.evaluated[key] = plot
        return plot


def references(bench, case):
    """What each of the case's reference answers plots, evaluated once, whatever operation is under test: its
    `built` right answers through Olit's own tool, and its native `references` as written. Plots made while the
    grader did not run are not kept."""
    key = case.get("phrasing_of", case["id"])
    with bench.referencing:
        plots = bench.plots.get(key)
        if plots is None:
            plots = []
            for answer in case.get("built", []):
                resolved = bench.resolve(answer)
                fields = {key: value for key, value in resolved.items() if key in bench.tool["answer"]}
                saved = bench.check(case, fields, olit=True)["saved"]
                plots.append(None if saved is None else bench.agent.plotted(saved, bench.files))
            for answer in case.get("references", []):
                plots.append(evaluate(bench, bench.resolve(answer)["spec"]))
            if not any(plot and plot.get("infrastructure") for plot in plots):
                bench.plots[key] = plots
        return plots


def summary(plot, references):
    """Whether a plot is one of the references', and what it drew. `parse_dependent` and `exhausted` are diagnostics;
    `infrastructure` names a grader that did not run, the environment's failure."""
    groups = plot.get("groups") or []
    failed = [item["infrastructure"] for item in [plot, *references] if item and item.get("infrastructure")]
    return {
        "reference": grading.plotted(plot, references) if references else None,
        "groups": len(groups),
        "items": sum(len(group["items"]) for group in groups),
        "error": plot.get("error"),
        "exhausted": plot.get("exhausted", False),
        "parse_dependent": plot.get("parse_dependent", False),
        "unserved": plot.get("unserved", []),
        "infrastructure": failed,
    }
