"""What an evaluation ran under, written beside its results so a reader can run it again."""

import functools
import hashlib
import json
import os
import platform
import subprocess
import sys
import time

# What a scenario declares for a tool evaluation, carried into the manifest for the report.
EVALUATION_KEYS = ("targets", "control", "reachableWithout")

# The environment variables that change what a session is configured with.
KNOBS = ("OLIT_EVAL_AGENT", "OLIT_EVAL_CAPABILITIES", "OLIT_EVAL_MAX_STEPS", "OLIT_EVAL_MAX_TOKENS")


# What a verdict depends on in this repository besides the scenario: runner and grading, session and build, agents and
# operations, models and fixtures.
CODE = ("src/scenarios", "src/shared", "variants/agents", "models.json", "evals/fixtures")

HARNESS = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))


def manifest_path(results_path):
    """Where the manifest of a results file goes: beside it, named after it."""
    stem = results_path[:-5] if results_path.endswith(".json") else results_path
    return f"{stem}.manifest.json"


def _git(path):
    """The commit a checkout is at, its branch, and whether it differs from that commit."""

    def ask(*args):
        out = subprocess.run(["git", "-C", str(path), *args], capture_output=True, text=True)
        return out.stdout.strip() if out.returncode == 0 else None

    return {
        "commit": ask("rev-parse", "HEAD"),
        "branch": ask("rev-parse", "--abbrev-ref", "HEAD"),
        "dirty": bool(ask("status", "--porcelain", "--untracked-files=no")),
    }


def _digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()[:16]


def manifest(argv, galaxy, models, scenarios, arms, started, finished=True):
    """The revisions, Galaxy, models, scenarios and configuration of one invocation."""
    from shared import subject

    described = subject.describe()
    try:
        version = galaxy.call("api/version")
    except Exception as exc:
        version = {"error": str(exc)}
    return {
        "started": started,
        "finished": time.strftime("%Y-%m-%dT%H:%M:%S") if finished else None,
        "command": [os.path.basename(sys.executable), *argv],
        "harness": {"repository": "agents", **_git(HARNESS)},
        "agent": {
            "name": subject.replacing() or described.get("agent"),
            **_git(subject.root()),
            "description": _digest(described),
            "tools": sorted(described.get("tools") or {}),
        },
        "upstream": _upstream(scenarios),
        "galaxy": {"url": os.environ.get("GALAXY_URL", "").strip(), "version": version},
        "models": [{k: m.get(k) for k in ("id", "provider", "model", "baseUrl")} for m in models],
        "arms": arms,
        "scenarios": {
            s["id"]: {
                "name": s.get("name"),
                "source": s.get("source", "agents"),
                "digest": _digest(_declared(s)),
                **({"fileDigest": s["origin"]["blob"]} if s.get("origin") else {}),
                **{k: s[k] for k in EVALUATION_KEYS if k in s},
            }
            for s in scenarios
        },
        "environment": {name: os.environ.get(name) for name in KNOBS},
        "platform": {"python": platform.python_version(), "system": platform.platform()},
    }


def _declared(scenario):
    """The scenario as its file declares it, without what the loader adds."""
    return {k: v for k, v in scenario.items() if k not in ("id", "origin")}


def _upstream(scenarios):
    """Where the upstream scenarios were read from: the directory, and the checkout it is in."""
    roots = sorted({os.path.dirname(os.path.dirname(s["origin"]["path"])) for s in scenarios if s.get("origin")})
    return [{"path": root, **_git(root)} for root in roots]


@functools.lru_cache(maxsize=None)
def _code(commit):
    """The objects of CODE at a commit of this repository, or None when the repository lacks the commit."""
    out = subprocess.run(
        ["git", "-C", HARNESS, "rev-parse", *(f"{commit}:{path}" for path in CODE)], capture_output=True, text=True
    )
    return dict(zip(CODE, out.stdout.split())) if out.returncode == 0 else None


def configuration(manifest, scenario, model):
    """The digest of what a run of `scenario` on `model` under `manifest` ran under: the code of this repository it
    ran, the agent's commit and description, its environment, the model, Galaxy, the arms and the scenario as
    declared. Runs with the same digest can be pooled. None when that cannot be told exactly: a checkout with changes,
    or a scenario or model the manifest does not name."""
    harness, agent = manifest.get("harness") or {}, manifest.get("agent") or {}
    declared = (manifest.get("scenarios") or {}).get(scenario)
    named = [m for m in manifest.get("models") or [] if m.get("id") == model]
    code = _code(harness["commit"]) if harness.get("commit") and not harness.get("dirty") else None
    found = None
    if code and agent.get("commit") and not agent.get("dirty") and declared and len(named) == 1:
        found = _digest(
            {
                "code": code,
                "agent": {key: agent.get(key) for key in ("name", "commit", "description")},
                "environment": manifest.get("environment"),
                "model": named[0],
                "galaxy": manifest.get("galaxy"),
                "arms": manifest.get("arms"),
                "scenario": [scenario, declared.get("digest")],
            }
        )
    return found
