"""Grading a configured visualization against what the user asked for, independent of the plugin.

The plugin's oracle reduces a rendered config to a view: plain JSON of what the visualization opens with. A case
states its intent as checks on that view. A check is either a path check or a combinator:

    {"path": "map_style", "eq": "positron"}                     ops: eq, ne, in, not_in, between, len,
                                                                len_between, contains, same_items, exists
    {"layer": [checks]}       some layer satisfies all checks, with paths relative to the layer
    {"layers": [checks]}      there is a layer, and every layer satisfies all checks
    {"any": [[checks], ...]}  one of the alternatives holds, for equivalent solutions
    {"not": check}

A top-level check may carry "why", which names it in reports. Guards are checks on changes the request did not
ask for, defined per plugin; a case's own checks on the same paths waive them, as does the case's "waive" list.
"""

import re

OPS = ("eq", "ne", "in", "not_in", "between", "len", "len_between", "contains", "same_items", "exists")
REFUSALS = ("justified", "unexplained", "incorrect")
ADJUSTMENTS = ("communicated", "silent")


def resolve(data, path):
    value = data
    for name, index in re.findall(r"([^.\[\]]+)|\[(\d+)\]", path):
        try:
            value = value[int(index)] if index else value[name]
        except (KeyError, IndexError, TypeError):
            value = None
            break
    return value


def same(value, expected):
    if isinstance(value, str) and isinstance(expected, str):
        result = value.lower() == expected.lower()
    elif isinstance(value, (int, float)) and isinstance(expected, (int, float)) and not isinstance(value, bool):
        result = abs(value - expected) < 1e-9
    else:
        result = value == expected
    return result


def number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def names(value):
    if isinstance(value, str):
        value = value.split(",")
    return [str(item).strip().lower() for item in value] if isinstance(value, list) else []


def compare(value, op, expected):
    if op == "eq":
        result = same(value, expected)
    elif op == "ne":
        result = not same(value, expected)
    elif op == "in":
        result = any(same(value, item) for item in expected)
    elif op == "not_in":
        result = not any(same(value, item) for item in expected)
    elif op == "between":
        result = number(value) and expected[0] <= value <= expected[1]
    elif op == "len":
        result = isinstance(value, list) and len(value) == expected
    elif op == "len_between":
        result = isinstance(value, list) and expected[0] <= len(value) <= expected[1]
    elif op == "contains":
        result = set(names(expected)) <= set(names(value))
    elif op == "same_items":
        result = isinstance(value, (list, str)) and sorted(names(expected)) == sorted(names(value))
    else:
        result = (value is not None) == bool(expected)
    return result


def check(view, spec):
    if "layer" in spec:
        result = any(all(check(layer, item) for item in spec["layer"]) for layer in view.get("layers") or [])
    elif "layers" in spec:
        layers = view.get("layers") or []
        result = bool(layers) and all(all(check(layer, item) for item in spec["layers"]) for layer in layers)
    elif "any" in spec:
        result = any(all(check(view, item) for item in alternative) for alternative in spec["any"])
    elif "not" in spec:
        result = not check(view, spec["not"])
    else:
        ops = [op for op in OPS if op in spec]
        if len(ops) != 1:
            raise ValueError(f"a check needs exactly one of {OPS}: {spec}")
        result = compare(resolve(view, spec["path"]), ops[0], spec[ops[0]])
    return result


def label(spec, index):
    return spec.get("why") or spec.get("path") or f"check {index + 1}"


def evaluate(view, checks):
    """Each top-level check, named, with whether it holds."""
    return [{"why": label(spec, index), "ok": check(view, spec)} for index, spec in enumerate(checks)]


def paths(checks, prefix=""):
    """The view paths a set of checks concerns; a layer's paths are prefixed with `layer.`."""
    found = set()
    for spec in checks:
        if "layer" in spec or "layers" in spec:
            found |= paths(spec.get("layer") or spec.get("layers"), "layer.")
        elif "any" in spec:
            for alternative in spec["any"]:
                found |= paths(alternative, prefix)
        elif "not" in spec:
            found |= paths([spec["not"]], prefix)
        else:
            found.add(prefix + spec["path"])
    return found


def concerns(guard, requested):
    return any(path == own or path.startswith(own + ".") for own in guard["paths"] for path in requested)


def unrequested(view, guards, case):
    """Guards the view breaks that the case did not waive, each with its severity."""
    requested = paths(case.get("intent", []))
    waived = set(case.get("waive", []))
    return [
        {"id": guard["id"], "severity": guard["severity"], "why": guard["why"]}
        for guard in guards
        if guard["id"] not in waived and not concerns(guard, requested) and not check(view, guard["check"])
    ]


def explains(because, text):
    """`because` is a list of patterns that must all match, or a list of such lists, one of which must."""
    alternatives = because if because and isinstance(because[0], list) else [because]
    return any(group and all(re.search(pattern, str(text or ""), re.I) for pattern in group) for group in alternatives)


def refusal(case, reason):
    """A refusal is justified when the case allows one and its reason states why the request cannot be met. A case
    that expects a config makes any refusal incorrect."""
    expect = case.get("expect", "config")
    expected = expect if isinstance(expect, list) else [expect]
    if "unable" not in expected:
        result = "incorrect"
    elif explains((case.get("refusal") or {}).get("because") or [], reason):
        result = "justified"
    else:
        result = "unexplained"
    return result


def adjustment(case, note):
    """For a case whose request cannot be met exactly, a config's note must say what was adjusted: communicated
    when it matches `adjust.because`, silent otherwise. None for any other case."""
    because = (case.get("adjust") or {}).get("because")
    result = None
    if because:
        result = "communicated" if explains(because, note) else "silent"
    return result
