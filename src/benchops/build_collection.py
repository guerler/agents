"""The bench's build_collection tool: a case's history as Galaxy lists it, the model's arguments run in preview, and
the collection preview would build compared with the one the case expects.

A case names one of the bench's `histories`, each a set of datasets and collections by key, served as its own history
by the bench's Galaxy. The model is shown get_history_contents for that history and the tool's definition, and answers
with {"arguments": {...}}. The bench runs the arguments with preview set, which builds nothing, and keeps apart what
preview verifies: `collection`, the grouping the tool would build from them, the type and each element's name and
datasets, and `relabels`, how many of those datasets the datatype would change; and `arguments`, as the model gave
them, whose name, tags and preview the tool does not act on in preview, graded by the case's checks and the bench's
guards.
"""

import hashlib

TOOL = "build_collection"
MEASURE = "built"
SYSTEM = (
    "You organize datasets in Galaxy histories. Below are the tool calls already made for this request, each with "
    "what it returned: the contents of the user's current history, and the definition of the tool your answer is "
    'passed to. Answer the user\'s request with one JSON object only: either {"arguments": {...}}, the arguments for '
    'build_collection, or {"unable": "<reason>"} when build_collection cannot do what is asked with this history. '
    'When the result differs from what was asked, add "note": "<what differs and why>" to it.'
)
ROW = {"state": "ok", "deleted": False, "purged": False, "visible": True, "tags": []}


def stable(*parts):
    return hashlib.sha256("/".join(parts).encode()).hexdigest()[:16]


def histories(bench, definition):
    """Each history by key: its id, and its items as Galaxy lists them, in order, with ids by item key."""
    found = {}
    for key, items in definition.items():
        history_id = stable(bench, "history", key)
        rows = []
        ids = {}
        for hid, (item, entry) in enumerate(items.items(), 1):
            ids[item] = stable(bench, key, item)
            kind = entry.get("history_content_type", "dataset")
            extra = {"populated_state": "ok"} if kind == "dataset_collection" else {}
            rows.append(
                {"id": ids[item], "hid": hid, "history_id": history_id, "history_content_type": kind, **ROW, **extra}
                | entry
            )
        found[key] = {"id": history_id, "rows": rows, "ids": ids}
    return found


def context(bench, case):
    """The tool calls made for a request, as the model is shown them: the case's history and the tool's definition."""
    history_id = bench.histories[case["history"]]["id"]
    return [
        bench.agent.made("get_history_contents", {"history_id": history_id}),
        {"tool": TOOL, "definition": bench.agent.definition(TOOL)},
    ]


DESCRIBED = ("tags", "columns")


def contents(entry):
    inner = entry.get("element_identifiers")
    return {item["name"]: contents(item) for item in inner} if inner else entry["id"]


def built(grouping, hidden=None):
    """The collection a grouping would build: its type, each element in order with its name, datasets, nested at
    any depth, and the tags and sample sheet columns preview reports for it, and whether the sources are hidden,
    where preview reports it."""
    elements = []
    names = [column["name"] for column in grouping.get("column_definitions") or []]
    sheet = grouping.get("sheet") or {}
    for element in grouping["elements"]:
        held = contents(element)
        described = {field: element[field] for field in DESCRIBED if element.get(field) is not None}
        if element["name"] in sheet:
            values = zip(names, sheet[element["name"]])
            described["columns"] = {name: value for name, value in values if value is not None}
        elements.append(
            {"name": element["name"], **(held if isinstance(held, dict) else {"dataset": held}), **described}
        )
    return {"type": grouping["structure"], "elements": elements, "hide_sources": hidden}


def check(bench, case, config, olit=False):
    """The tool's verdict on an answer's arguments, run with preview: what it would build and the arguments as given,
    or its refusal as the model reads it."""
    given = config.get("arguments")
    given = given if isinstance(given, dict) else {}
    answered = bench.agent.call(TOOL, {**given, "preview": True}, olit, unprojected=True)
    accepted = answered["envelope"].get("success") is not False and answered.get("state")
    state = answered.get("state") or {}
    relabels = state.get("datatype_pending", 0)
    collection = built(state["grouping"], state.get("hide_source_items")) if accepted else None
    saved = {"collection": collection, "relabels": relabels, "arguments": given} if accepted else None
    return {"saved": saved, "refusal": None if accepted else answered["text"]}


def matches(element, expected):
    datasets = {key: value for key, value in expected.items() if key not in ("names", *DESCRIBED)}
    held = {key: value for key, value in element.items() if key not in ("name", *DESCRIBED)}
    return (
        element["name"] in expected["names"]
        and held == datasets
        and ("tags" not in expected or sorted(element.get("tags") or []) == sorted(expected["tags"]))
        and ("columns" not in expected or element.get("columns") == expected["columns"])
    )


def compare(bench, case):
    """How an accepted answer is measured: against the case's `collection`, where it has one."""
    expected = bench.resolve(case.get("collection"))
    return ((lambda saved: matched(saved["collection"], expected)) if expected else None), None


def matched(collection, expected):
    """Whether the collection is the one expected: the same type, and each element one of the expected ones, holding
    the same datasets under one of the names it may take, with the tags and columns it lists. Where the expected
    collection is `ordered`, its elements come in its order; where it states `hide_sources`, the sources are hidden
    or kept visible as it says. `differences` says what differs."""
    remaining = list(enumerate(expected["elements"]))
    unexpected = []
    placed = []
    for element in collection["elements"]:
        found = [index for index, (_, candidate) in enumerate(remaining) if matches(element, candidate)]
        if found:
            placed.append(remaining.pop(found[0])[0])
        else:
            unexpected.append(element)
    hidden = collection.get("hide_sources")
    differences = (
        ([f"type {collection['type']}, not {expected['type']}"] if collection["type"] != expected["type"] else [])
        + [f"unexpected element {element}" for element in unexpected]
        + [f"missing element {element}" for _, element in remaining]
        + (["elements out of order"] if expected.get("ordered") and placed != sorted(placed) else [])
        + (
            [f"sources hidden: {hidden}, not {expected['hide_sources']}"]
            if "hide_sources" in expected and hidden != expected["hide_sources"]
            else []
        )
    )
    return {"reference": None if differences else 0, "differences": differences, "infrastructure": []}
