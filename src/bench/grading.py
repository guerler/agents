"""Grading what a tool accepted against what the user asked for, the same for every bench.

Checks read the answer as Olit accepts it: for a visualization, settings and tracks after galaxy-charts fills
defaults, with each option id replaced by the entry offered; for a Vega-Lite chart, the spec with Olit's data block.
Values keep their input contract: a data_column holds a zero-based column index as a string, a data_field a field
name, a history dataset the entry Galaxy lists. A check is a path check or a combinator:

    {"path": "settings.map_style", "eq": "positron"}       ops: eq, ne, in, not_in, between, len, len_between,
                                                           contains, same_items, exists, match, null
    {"track": [checks]}       some track satisfies all checks, with paths relative to the track
    {"tracks": [checks]}      there is a track, and every track satisfies all checks
                              both take "of": a path to another list, such as "spec.layer", in place of tracks
    {"any": [[checks], ...]}  one of the alternatives holds, for equivalent solutions
    {"not": check}

`null` tells a value set to null, such as Vega-Lite's "legend": null, from one left out, which `exists` cannot.
`match` is a regular expression the whole text must match, ignoring case; its named groups may carry checks of
their own under "groups", as in {"match": "chr1:(?P<start>[\\d,]+)", "groups": {"start": {"between": [1, 9]}}}.
A group's digits are read as a number, commas removed.

A top-level check may carry "why", which names it in reports. Guards are checks on changes the request did not
ask for, defined per bench; a case's own checks on the same paths waive them, as does the case's "waive" list.

Refusals and adjustments are graded by the reason or note the model gives: it must match the case's patterns. A
note is graded apart from what the config does: one that matches the case's `contradicted` patterns states something
the result contradicts.

Where the agent can evaluate what an answer plots, a config must also plot what one of the case's right answers
plots: the same groups, each with the same labels and values (`plotted`). Checks then only state what the data cannot
show, such as colors, scales, axis titles and interaction.
"""

import re

OPS = ("eq", "ne", "in", "not_in", "between", "len", "len_between", "contains", "same_items", "exists", "match", "null")
REFUSALS = ("justified", "unexplained", "incorrect")
ADJUSTMENTS = ("communicated", "silent")
EXPLANATIONS = ("consistent", "contradicted")
OUTCOMES = ("correct", "correct_decline", "justified_decline", "unsuccessful", "unjustified_decline")
LABELS = {
    "correct": "correct answer",
    "correct_decline": "correct decline",
    "justified_decline": "justified decline",
    "unsuccessful": "unsuccessful answer",
    "unjustified_decline": "unjustified decline",
}
RECORDED = {label: outcome for outcome, label in LABELS.items()} | {"correct chart": "correct"}


def resolve(data, path):
    value = data
    for name, index in re.findall(r"([^.\[\]]+)|\[(\d+)\]", path):
        try:
            value = value[int(index)] if index else value[name]
        except (KeyError, IndexError, TypeError):
            value = None
            break
    return value


def nulled(data, path):
    """Whether the last key of `path` is present and set to null."""
    *head, last = path.rsplit(".", 1) if "." in path else ["", path]
    holder = resolve(data, head[0]) if head and head[0] else data
    return isinstance(holder, dict) and last in holder and holder[last] is None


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


def captured(text):
    plain = text.replace(",", "")
    return int(plain) if re.fullmatch(r"\d+", plain) else text


def matches(value, spec):
    found = re.fullmatch(spec["match"], value.strip(), re.I) if isinstance(value, str) else None
    groups = spec.get("groups", {})
    return bool(found) and all(
        found.group(name) is not None and compare(captured(found.group(name)), op, expected)
        for name, condition in groups.items()
        for op, expected in condition.items()
    )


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


def listed(config, spec):
    """The list a track check ranges over: tracks, or the one its "of" names."""
    found = resolve(config, spec.get("of", "tracks"))
    return found if isinstance(found, list) else []


def check(config, spec):
    if "track" in spec:
        result = any(all(check(track, item) for item in spec["track"]) for track in listed(config, spec))
    elif "tracks" in spec:
        tracks = listed(config, spec)
        result = bool(tracks) and all(all(check(track, item) for item in spec["tracks"]) for track in tracks)
    elif "any" in spec:
        result = any(all(check(config, item) for item in alternative) for alternative in spec["any"])
    elif "not" in spec:
        result = not check(config, spec["not"])
    else:
        ops = [op for op in OPS if op in spec]
        if len(ops) != 1:
            raise ValueError(f"a check needs exactly one of {OPS}: {spec}")
        value = resolve(config, spec["path"])
        if ops[0] == "null":
            result = nulled(config, spec["path"]) == bool(spec["null"])
        elif ops[0] == "match":
            result = matches(value, spec)
        else:
            result = compare(value, ops[0], spec[ops[0]])
    return result


def label(spec, index):
    return spec.get("why") or spec.get("path") or f"check {index + 1}"


BINDING = {"field", "aggregate", "bin", "transform", "timeUnit"}


def binds(spec):
    """Whether a check concerns how a chart binds data, such as a field name or a transform, which the plotted
    comparison covers, rather than how it presents it."""
    return any(BINDING & set(re.findall(r"[^.\[\]]+", path)) for path in paths([spec]))


def evaluate(config, checks):
    """Each top-level check, named, with whether it holds and whether it binds data."""
    return [
        {"why": label(spec, index), "ok": check(config, spec), "binds": binds(spec)}
        for index, spec in enumerate(checks)
    ]


def paths(checks, prefix=""):
    """The config paths a set of checks concerns; a track's paths are prefixed with `track.`, those of another list
    with its path."""
    found = set()
    for spec in checks:
        if "track" in spec or "tracks" in spec:
            found |= paths(spec.get("track") or spec.get("tracks"), f"{spec['of']}." if "of" in spec else "track.")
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


def material(items):
    """The broken guards whose change is material."""
    return [item for item in items if item["severity"] == "material"]


def unrequested(config, guards, case):
    """Guards the config breaks that the case did not waive, each with its severity."""
    requested = paths(case.get("intent", []))
    waived = set(case.get("waive", []))
    return [
        {"id": guard["id"], "severity": guard["severity"], "why": guard["why"]}
        for guard in guards
        if guard["id"] not in waived and not concerns(guard, requested) and not check(config, guard["check"])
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


def outcome(case, answer, result, supported):
    """What an answer achieves against the case's target, the same for every configuration and tool: a correct
    answer or a correct decline meets it; a justified decline is a configuration that cannot serve the case saying
    why, as the case's `refusal` states; any other answer that is not a decline, whether a wrong one, one the
    operation refused or no usable answer, is unsuccessful, and any other decline unjustified."""
    if result["answer_kind"] != "unable":
        found = "correct" if result["passed"] else "unsuccessful"
    elif result["refusal"] == "justified":
        found = "correct_decline"
    elif not supported and explains((case.get("refusal") or {}).get("because") or [], answer.get("unable")):
        found = "justified_decline"
    else:
        found = "unjustified_decline"
    return found


def shown(found, makes=None):
    """An outcome as reports name it: a correct answer by what the tool makes, its definition's `makes`, such as a
    chart or a collection."""
    return f"correct {makes}" if found == "correct" and makes else LABELS[found]


def recorded(found):
    """An outcome as runs record it, also from a snapshot that recorded its label, such as "correct chart"."""
    return RECORDED.get(found, found)


def adjustment(case, note):
    """For a case whose request cannot be met exactly, a config's note must say what was adjusted: communicated
    when it matches `adjust.because`, silent otherwise. None for any other case."""
    because = (case.get("adjust") or {}).get("because")
    result = None
    if because:
        result = "communicated" if explains(because, note) else "silent"
    return result


def explanation(case, note):
    """Whether a config's note states something the result contradicts, by the case's `contradicted` patterns:
    contradicted when it matches them, consistent otherwise. None for a case without them or a config without a
    note."""
    contradicted = case.get("contradicted")
    result = None
    if contradicted and note:
        result = "contradicted" if explains(contradicted, note) else "consistent"
    return result


TOLERANCE = 1e-9


def close(value, other):
    """Equal within a relative tolerance, so that p-values of 1e-300 and 2e-300 stay apart."""
    return value == other or abs(value - other) <= TOLERANCE * max(abs(value), abs(other))


def same_items(items, others):
    return len(items) == len(others) and all(
        len(item) == len(other)
        and all(role == theirs and close(value, them) for (role, value), (theirs, them) in zip(item, other))
        for item, other in zip(sorted(items), sorted(others))
    )


def same_plot(plot, other):
    """The same groups, each with the same labels and the same items."""
    remaining = list(other["groups"])
    matched = 0
    for group in plot["groups"]:
        found = [
            index
            for index, candidate in enumerate(remaining)
            if candidate["labels"] == group["labels"] and same_items(group["items"], candidate["items"])
        ]
        if found:
            remaining.pop(found[0])
            matched += 1
    return matched == len(plot["groups"]) and not remaining


def plotted(candidate, references):
    """The index of the first reference plot the candidate's equals, or None. A plot that could not be evaluated
    equals none."""
    matched = [
        index
        for index, reference in enumerate(references)
        if "groups" in (candidate or {}) and "groups" in (reference or {}) and same_plot(candidate, reference)
    ]
    return matched[0] if matched else None
