"""Loom's scenarios, read as loom writes them and graded where this harness can judge them.

Translation covers only what has a faithful counterpart here. A scenario that needs anything
else is skipped with the reason, read off the scenario itself, so adopting a new loom scenario
needs no change in this file.
"""

import hashlib
import json
import os

from shared import subject

from .grading import SCENARIO_KEYS, unsupported

# loom grades against a stub, so a scenario may name data nothing creates. On a live Galaxy
# `execution-after-approval-tools`'s history `hist1` does not resolve, the agent is right to
# refuse the call, and the run grades as "never called run_tool" — measuring the fixture
# rather than the approval gate. Stage the data and name it by position instead.
LIVE_DATA = {
    "execution-after-approval-tools": {
        "dataset": {"file": "prices.csv", "datatype": "csv", "history": "execution gate $run"},
        "first_input": (
            "Run the Add column tool (tool id `addValue`) on the dataset in my history, "
            "adding the value 7 as a new column. Draft a plan first and wait for my approval."
        ),
    },
}

# pi's lifecycle events, by the names this harness emits.
EVENT_NAMES = {
    "agent_start": "turn_start",
    "turn_start": "turn_start",
    "turn_end": "turn_end",
}

# loom calls galaxy-mcp's tools by the names pi's MCP support gives them.
MCP_PREFIX = "mcp__galaxy__"

# loom also routes `local` and `hybrid`; this agent has no local execution.
ROUTING_TAGS = {"remote"}

# loom's own keys, read here and not passed on.
LOOM_KEYS = {"tier", "requiresModel", "requiresGalaxy", "loomArgs", "coreArgs"}

# loom's `--tools` allowlists, by the agent's tool names; loom's read, write and edit have no counterpart here.
TOOL_ALLOWLISTS = {
    "read,write,edit": set(),
    "skills_fetch": {"skills_fetch"},
}

# The least grant the agent opens a session with; the allowlist is kept by withholding the rest.
RESTRICTED_CAPABILITIES = "llm,local,read"


class Unsupported(Exception):
    """The scenario asserts something this harness cannot judge faithfully."""


def _tool_name(name):
    return name.removeprefix(MCP_PREFIX) if isinstance(name, str) else name


def _events(spec):
    out = {}
    for key, names in spec.items():
        missing = [n for n in names if n not in EVENT_NAMES]
        if missing:
            raise Unsupported(f"events {', '.join(missing)} have no counterpart here")
        out[key] = sorted({EVENT_NAMES[n] for n in names})
    if "turn_start" in out.get("mustNotInclude", []):
        raise Unsupported("asserts no turn starts, and this harness always starts one")
    return out


def _tool_calls(spec, tools):
    out = dict(spec)
    if spec.get("mustInclude"):
        out["mustInclude"] = [{**w, "name": _tool_name(w.get("name"))} for w in spec["mustInclude"]]
        lacking = [w["name"] for w in out["mustInclude"] if w["name"] not in tools]
        if lacking:
            raise Unsupported(f"expects {', '.join(lacking)}, which the agent does not have")
    if spec.get("mustNotInclude"):
        out["mustNotInclude"] = [_tool_name(n) for n in spec["mustNotInclude"]]
    return out


def _plan(spec):
    out = dict(spec)
    if spec.get("routingIn"):
        allowed = [r for r in spec["routingIn"] if r in ROUTING_TAGS]
        if not allowed:
            raise Unsupported(f"expects routing {spec['routingIn']}, which the agent does not have")
        out["routingIn"] = allowed
    return out


def _allowlist(args):
    """The tools loom's command line allows, or None for the default surface."""
    if "--no-tools" in args:
        return set()
    if "--tools" in args:
        requested = args[args.index("--tools") + 1]
        if requested not in TOOL_ALLOWLISTS:
            raise Unsupported(f"runs loom with --tools {requested}")
        return TOOL_ALLOWLISTS[requested]
    return None


def adapt(scenario, tools):
    """The scenario as this harness grades it; raises Unsupported when it cannot be judged here."""
    if scenario.get("env") or scenario.get("config"):
        raise Unsupported("configures loom itself (env, config)")
    unread = sorted(set(scenario) - SCENARIO_KEYS - LOOM_KEYS)
    if unread:
        raise Unsupported(f"sets {', '.join(unread)}, which this harness does not read")
    assertions = dict(scenario.get("assertions") or {})
    unread = unsupported(assertions)
    if unread:
        raise Unsupported(f"no checker reads {', '.join(unread)}")
    if "events" in assertions:
        assertions["events"] = _events(assertions["events"])
    if "toolCalls" in assertions:
        assertions["toolCalls"] = _tool_calls(assertions["toolCalls"], tools)
    if "plan" in assertions:
        assertions["plan"] = _plan(assertions["plan"])
    out = {**{k: v for k, v in scenario.items() if k not in LOOM_KEYS}, "assertions": assertions}
    allowed = _allowlist(scenario.get("coreArgs") or scenario.get("loomArgs") or [])
    if allowed is not None:
        out["capabilities"] = RESTRICTED_CAPABILITIES
        granted = set(RESTRICTED_CAPABILITIES.split(","))
        out["withhold"] = sorted({n for n, t in tools.items() if t["capability"] in granted} - allowed)
    # loom defaults model scenarios to 3 runs; honour it so both suites use the same n.
    out["runs"] = scenario.get("runs") or (3 if scenario.get("requiresModel") else 1)
    return out


def blob(raw):
    """The id git gives these bytes as a file, so `git log --find-object` finds them upstream."""
    return hashlib.sha1(b"blob %d\0" % len(raw) + raw).hexdigest()


def load(root, only=()):
    """Every loom scenario under `root`, or with `only` those whose directory contains any of its substrings: (the
    ones graded here, {skipped id: why})."""
    if not os.path.isdir(root):
        return [], {}
    tools = subject.describe()["tools"]
    loaded, skipped = [], {}
    for entry in sorted(os.listdir(root)):
        path = os.path.join(root, entry, "scenario.json")
        if not os.path.isfile(path) or (only and not any(term in entry for term in only)):
            continue
        if os.path.isdir(os.path.join(root, entry, "cwd")):
            skipped[entry] = "needs loom's project directory (cwd/)"
            continue
        with open(path, "rb") as f:
            raw = f.read()
        try:
            scenario = adapt(json.loads(raw), tools)
        except Unsupported as e:
            skipped[entry] = str(e)
            continue
        live = LIVE_DATA.get(entry)
        if live:
            scenario["dataset"] = live["dataset"]
            scenario["inputs"] = [live["first_input"], *scenario["inputs"][1:]]
        scenario["id"] = entry
        scenario["source"] = "loom"
        scenario["origin"] = {"path": os.path.abspath(path), "blob": blob(raw)}
        loaded.append(scenario)
    return loaded, skipped
