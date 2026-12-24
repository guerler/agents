"""The agent under test: where its checkout is, and how its code is reached.

An evaluation runs against a specific commit of an agent. The checkout is named once, here,
so nothing else in this repo has to know where it lives or how it is built. An agent from
`variants/agents/`, named by `OLIT_EVAL_AGENT`, runs in place of the checkout's own session, built
against the same checkout.
"""

import functools
import json
import os
import pathlib
import subprocess

from . import description

ENV = "OLIT_ROOT"
AGENT_ENV = "OLIT_EVAL_AGENT"
AGENTS = pathlib.Path(__file__).resolve().parents[2] / "variants" / "agents"
BUILT = AGENTS.parents[1] / "build" / "agents"
BUNDLER = pathlib.Path(__file__).resolve().parent / "bundle.mjs"
# Where Orbit keeps the scenarios this repo also runs.
ORBIT_SCENARIOS = "~/orbit/evals/scenarios"

# What marks a checkout of the agent: the directories its loop lives in.
SOURCE = {"olit": ("core/src/agent", "olit/src/agent")}

# The agent as one Node module, speaking JSON lines; built from the checkout, never vendored.
SESSION = {"olit": "dist/session.mjs"}
BUILD = {"olit": "npm run build:session"}


def root(agent="olit"):
    """The checkout under test."""
    value = os.environ.get(ENV)
    if not value:
        raise SystemExit(f"set {ENV} to a checkout of the agent under test")
    path = pathlib.Path(value).expanduser().resolve()
    if not all((path / source).is_dir() for source in SOURCE[agent]):
        raise SystemExit(f"{path} does not look like an {agent} checkout")
    return path


def orbit_scenarios():
    """Orbit's scenario directory, which `ORBIT_SCENARIOS` overrides, or `LOOM_SCENARIOS`, its earlier name."""
    value = os.environ.get("ORBIT_SCENARIOS") or os.environ.get("LOOM_SCENARIOS") or ORBIT_SCENARIOS
    return pathlib.Path(value).expanduser()


def source(module, agent="olit"):
    """A module's file, by the `src/agent/...` path the agent's description names it with."""
    for directory in SOURCE[agent]:
        path = root(agent) / directory / pathlib.Path(module).relative_to("src/agent")
        if path.is_file():
            return path
    raise SystemExit(f"{module} is not in {root(agent)}")


def replacing():
    """The agent from `variants/agents/` that runs in place of the checkout's own session, or None."""
    return os.environ.get(AGENT_ENV) or None


def agents():
    """The agents in `variants/agents/agents.json`: each its session file and, optionally, its design."""
    return json.loads((AGENTS / "agents.json").read_text())


@functools.lru_cache(maxsize=None)
def built(name, agent="olit"):
    """An agent from `variants/agents/agents.json`, bundled against the checkout as if it sat beside the checkout's own
    loop, and given its name and design as the constant `__DESIGN__`. An entry's `overlay` folder is laid over the
    folder it sits beside: its files take the place of the checkout's files of the same name."""
    table = agents()
    if name not in table:
        raise SystemExit(f"{name} is not an agent in {AGENTS / 'agents.json'}; one of {', '.join(sorted(table))}")
    source = AGENTS / table[name]["session"]
    out = BUILT / f"{name}.mjs"
    beside = table[name].get("beside", SOURCE[agent][0])
    if beside not in SOURCE[agent]:
        raise SystemExit(f"{name} sits beside {beside}; one of {', '.join(SOURCE[agent])}")
    design = json.dumps({"name": name, **(table[name].get("design") or {})}, sort_keys=True)
    overlay = [str(AGENTS / table[name]["overlay"])] if "overlay" in table[name] else []
    subprocess.run(
        ["node", str(BUNDLER), str(root(agent)), str(source), str(out), str(root(agent) / beside), *overlay],
        check=True,
        env={**os.environ, "BUNDLE_DESIGN": design},
    )
    return out


def session(agent="olit"):
    """The command that runs one session of the agent, for a harness that drives it."""
    name = replacing()
    if name:
        path = built(name, agent)
    else:
        path = root(agent) / SESSION[agent]
        if not path.is_file():
            raise SystemExit(f"{path} is not built; run `{BUILD[agent]}` in {root(agent)}")
    return ["node", str(path)]


def session_env(agent="olit"):
    """What a built agent's process needs beyond the caller's environment: the checkout's packages, which code that
    resolves them from its own file, like Pyodide's, finds only from inside the checkout."""
    return {"NODE_PATH": str(root(agent) / "node_modules")} if replacing() else {}


@functools.lru_cache(maxsize=None)
def describe(agent="olit"):
    """What the agent publishes about itself."""
    name = replacing()
    command = ["node", str(built(name, agent)), "--describe"] if name else None
    return description.load(str(root(agent)), agent=agent, command=command)
