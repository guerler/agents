#!/usr/bin/env python3
"""Scenario-driven evals against a real model and a real Galaxy."""

import argparse
import copy
import functools
import json
import logging
import os
import pathlib
import sys
import time
import uuid

logging.basicConfig(level=logging.ERROR)

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from scenarios.lib import loom_scenarios, watch
from scenarios.lib.grading import DIMENSIONS, evaluate, validate_scenarios
from scenarios.lib.harness import load_scenarios, missing_tools, opted_out, run_scenario
from scenarios.lib.manifest import manifest, manifest_path
from scenarios.lib.publish import label_record_page, save_session
from scenarios.lib.record import usage
from scenarios.lib.staging import remove_imported_workflows
from scenarios.lib.tooltests import Galaxy
from shared import subject
from shared.config import required_env

# HTTP 429 means out of budget, not a behavioural failure; graded separately.
QUOTA_STATUS = 429


def is_quota(row):
    """True when a result was rate-limited. `row` is a result dict or a RunResult."""
    status = row.get("statusCode") if isinstance(row, dict) else getattr(row, "status_code", None)
    return status == QUOTA_STATUS


def available_models(matrix, only, every=False):
    usable, skipped = [], []
    default = matrix.get("default") or []
    for model in matrix["models"]:
        if only and only not in model["id"]:
            continue
        if not only and not every and default and model["id"] not in default:
            continue
        missing = [v for v in required_env(model) if not os.environ.get(v)]
        (skipped if missing else usable).append((model, missing))
    return [m for m, _ in usable], skipped


def _resolve_run_tokens(scenario):
    """Replace `$run` with a token unique to this run."""
    token = uuid.uuid4().hex[:10]

    def sub(value):
        if isinstance(value, str):
            return value.replace("$run", token)
        if isinstance(value, list):
            return [sub(v) for v in value]
        if isinstance(value, dict):
            return {k: sub(v) for k, v in value.items()}
        return value

    return sub(copy.deepcopy(scenario))


def parse_args():
    ap = argparse.ArgumentParser()
    ap.add_argument("scenario", nargs="*", help="substring filters on scenario directory; a scenario matching any runs")
    ap.add_argument("--model", help="substring filter on model id; without it, the matrix's default models")
    ap.add_argument("--all-models", action="store_true", help="every available model, not only the defaults")
    ap.add_argument(
        "--json", dest="json_out", help="write raw results here; by default results.json in the run's records folder"
    )
    ap.add_argument(
        "--delay",
        type=float,
        default=0.0,
        help="extra seconds between runs; the provider's own rate limit already applies",
    )
    ap.add_argument(
        "--repeat",
        type=int,
        default=0,
        metavar="N",
        help="override the run count; loom's scenarios carry their own",
    )
    ap.add_argument(
        "--loom",
        default=str(subject.orbit_scenarios()),
        help="loom's scenario directory, read as loom writes it",
    )
    ap.add_argument(
        "--without",
        action="append",
        default=[],
        metavar="TOOL",
        help="also run every trial with this tool withheld, interleaved with the run that has it; repeatable, "
        "and every named tool is withheld together. Each result names its arm",
    )
    ap.add_argument(
        "--for",
        dest="for_tool",
        metavar="TOOL",
        help="only the scenarios that declare TOOL among their targets or controls",
    )
    ap.add_argument("--only-local", action="store_true", help="skip loom's scenarios")
    ap.add_argument(
        "--records",
        default=os.path.join(REPO, "records", "scenarios", "content"),
        help="where each run's completions are recorded; local disk only, never committed",
    )
    ap.add_argument("--no-records", action="store_true", help="run without recording completions")
    ap.add_argument(
        "--configuration", action="store_true", help="print the manifest this invocation would run under, run nothing"
    )
    ap.add_argument(
        "--no-pages",
        action="store_true",
        help="skip titling each run's record page after its scenario and printing where to read it",
    )
    ap.add_argument(
        "--no-sessions",
        action="store_true",
        help="skip saving each run as an Olit visualization, which is how a run reopens in the UI",
    )
    ap.add_argument(
        "--exclude",
        action="append",
        default=[],
        metavar="SUBSTRING",
        help="drop scenarios whose id contains this; repeatable. Excluded ids are named in the header",
    )
    ap.add_argument(
        "--include",
        action="append",
        default=[],
        metavar="LABEL",
        help="run the scenarios whose optIn is this label; repeatable. Naming a scenario also opts it in",
    )
    ap.add_argument(
        "--watch",
        nargs="?",
        const="dev",
        choices=["dev", "galaxy"],
        help="type each scenario into Olit's real page in a visible browser, graded off the conversation it saves: "
        "Olit's dev server (dev, the default), or Olit as GALAXY_URL serves it, signed in as GALAXY_USER (galaxy)",
    )
    ap.add_argument(
        "--video",
        nargs="?",
        const="",
        metavar="DIR",
        help="with --watch, record each run's browser as a video, in DIR or in records/scenarios/videos",
    )
    ap.add_argument("--slow-mo", type=int, default=0, metavar="MS", help="with --watch, slow each browser action")
    ap.add_argument(
        "--hold", type=int, default=0, metavar="SECONDS", help="with --watch, keep the browser open after a run"
    )
    return ap.parse_args()


def select(args):
    """The scenarios and models this invocation runs, or the exit code when there are none."""
    with open(os.path.join(REPO, "models.json")) as f:
        matrix = json.load(f)
    scenarios = load_scenarios(os.path.join(REPO, "evals", "scenarios"), args.scenario)
    if not args.only_local:
        if not os.path.isdir(args.loom):
            print(f"  note: loom not found at {args.loom}; running the local set only")
            loom = []
        else:
            loom, skipped = loom_scenarios.load(args.loom, args.scenario)
            for name, why in sorted(skipped.items()):
                print(f"  skip {name}: {why}")
        scenarios = loom + scenarios

    if args.for_tool:
        scenarios = [s for s in scenarios if args.for_tool in (s.get("targets") or []) + (s.get("control") or [])]

    if args.exclude:
        kept = [s for s in scenarios if not any(term in s["id"] for term in args.exclude)]
        for dropped in sorted({s["id"] for s in scenarios} - {s["id"] for s in kept}):
            print(f"  exclude {dropped}: named on the command line")
        scenarios = kept

    if not os.environ.get("GALAXY_URL", "").strip() or not os.environ.get("GALAXY_API_KEY", "").strip():
        print("  evals need GALAXY_URL and GALAXY_API_KEY: they run against a real Galaxy.")
        return 2
    print(f"  galaxy: {os.environ['GALAXY_URL'].strip()}")

    galaxy = Galaxy(os.environ["GALAXY_URL"].strip(), os.environ["GALAXY_API_KEY"].strip())
    installed = functools.cache(galaxy.has_tool)
    runnable = []
    for scenario in scenarios:
        why = opted_out(scenario, args.include, bool(args.scenario)) or missing_tools(scenario, installed)
        if why:
            print(f"  skip {scenario['id']}: {why}")
        else:
            runnable.append(scenario)
    scenarios = runnable

    models, skipped = available_models(matrix, args.model, args.all_models)
    for model, missing in skipped:
        print(f"  skip {model['id']}: needs {', '.join(missing)}")
    if not models:
        print("\nNo runnable models. Set the env vars above, or see evals/scenarios/README.md.")
        return 1
    if not scenarios:
        print("\nNo scenarios matched.")
        return 1

    if args.without:
        described = subject.describe()
        if "withhold_tools" not in (described.get("session_config") or {}):
            print("\nThis agent cannot withhold tools: its description publishes no withhold_tools.")
            return 2
        unknown = [t for t in args.without if t not in (described.get("tools") or {})]
        if unknown:
            print(f"\nThe agent has no tool named {', '.join(unknown)}.")
            return 2
        if args.watch:
            print("\n--without drives the headless session; it cannot be combined with --watch.")
            return 2

    if args.watch and subject.replacing():
        print(f"\n{subject.AGENT_ENV} names an agent without a page; it cannot be combined with --watch.")
        return 2

    problems = validate_scenarios(scenarios)
    if problems:
        print("\nScenarios this grader cannot read:")
        for problem in problems:
            print(f"  {problem}")
        return 1
    return scenarios, models, galaxy


def grade(scenario, run):
    """The run's failures and the dimensions it exercised; a run that errored is not graded."""
    if run.error:
        return [], set()
    try:
        return evaluate(scenario, run)
    except Exception as exc:
        run.error = f"could not grade: {type(exc).__name__}: {exc}"
        return [], set()


def to_row(model, scenario, run_index, run, failures, exercised, arm, wall, spent):
    return {
        "model": model["id"],
        "scenario": scenario["id"],
        "source": scenario.get("source", "agents"),
        "run": run_index + 1,
        # Which side of a with-and-without comparison this run was on, and what it withheld.
        "arm": arm["name"],
        "withheld": arm["withhold"],
        # The whole run from staging to its last turn; staging is the same on both arms.
        "wallSeconds": round(wall, 1),
        # Tokens and cost as the provider stated them in the recorded exchanges.
        "usage": spent,
        # What changed in the staged history, reported apart from whether it was asked for.
        "sideEffects": run.side_effects,
        "error": run.error,
        # Galaxy never finished the work; nothing about the agent was measured.
        "stalled": run.stalled,
        # Wall clock spent waiting on Galaxy. Information, not a verdict.
        "waitedSeconds": round(run.waited, 1),
        "statusCode": run.status_code,
        "dimensions": sorted(exercised),
        "failures": [{"assertion": f.assertion, "detail": f.detail, "dimension": f.dimension} for f in failures],
        "steps": run.steps,
        "maxSteps": run.max_steps,
        "toolsCalled": run.tools_called,
        "events": run.events,
        "artifacts": run.artifacts,
        # A pass is the artifact worth keeping, not just the verdict.
        "chatText": run.chat_text if run.messages else "",
        "messages": run.messages or [],
        "logs": run.logs or [],
    }


def report(args, model, scenario, run, row, failures, tag):
    """One line per run, then where to read it. Flushed: a full matrix runs for many minutes."""
    note = (run.error or "").replace("\n", " ") or (failures[0].detail if failures else "")
    budget = f" {run.steps}/{run.max_steps} steps" if run.max_steps else ""
    if run.waited >= 1:
        budget += f" waited {run.waited:.0f}s"
    print(f"  [{outcome(row):5s}] {model['id']:24s} {scenario['id']:34s}{tag}{budget} {note[:52]}", flush=True)
    for f in failures[1:]:
        print(f"          {f}")
    if not args.no_pages and run.config:
        page = label_record_page(run, scenario["id"], model["id"])
        if page:
            print(f"          notebook: {page}", flush=True)
    if args.watch:
        session = watch.retitle(run, scenario["id"], model["id"]) if run.config else None
    elif not args.no_sessions and run.config and run.messages:
        session = save_session(run.config, scenario["id"], model["id"], run)
    else:
        session = None
    if session:
        print(f"          session:  {session}", flush=True)


def main():
    args = parse_args()
    selected = select(args)
    if isinstance(selected, int):
        return selected
    scenarios, models, galaxy = selected

    now = time.time()
    started = time.strftime("%Y-%m-%dT%H%M%S", time.localtime(now)) + f"{int(now * 1000) % 1000:03d}"
    arms = (
        [{"name": "with", "withhold": []}, {"name": "without", "withhold": sorted(args.without)}]
        if args.without
        else [{"name": "all", "withhold": []}]
    )
    if args.configuration:
        print(json.dumps(manifest(sys.argv, galaxy, models, scenarios, arms, started, finished=False)))
        return 0
    # A watched run's completions go through the browser, past the recorder.
    records = None if args.no_records or args.watch else os.path.join(args.records, started)
    if args.video == "":
        args.video = os.path.join(REPO, "records", "scenarios", "videos")
    if records:
        os.makedirs(records, exist_ok=True)
        print(f"  records: {records}")
        args.json_out = args.json_out or os.path.join(records, "results.json")

    def capture(scenario, model, run_index, arm):
        if not records:
            return None
        side = f"--{arm['name']}" if args.without else ""
        return os.path.join(records, f"{scenario['id']}--{model['id']}{side}--run{run_index + 1}.jsonl.gz")

    repeat = max(1, args.repeat) if args.repeat else 0
    times = f" x {repeat} run(s)" if repeat > 1 else " x per-scenario runs"
    print(f"\n{len(scenarios)} scenario(s) x {len(models)} model(s){times}\n")
    # Written first as well, so a run that is stopped still says what it ran under.
    if args.json_out:
        write_manifest(args, galaxy, models, scenarios, arms, started, finished=False)
    results = []
    for model in models:
        for template in scenarios:
            runs = repeat or max(1, int(template.get("runs") or 1))
            # Both arms of a trial run back to back, so provider drift falls on both alike.
            for run_index in range(runs):
                for arm in arms:
                    if args.delay and results:
                        time.sleep(args.delay)
                    scenario = _resolve_run_tokens(template)
                    path = capture(scenario, model, run_index, arm)
                    began = time.monotonic()
                    if args.watch:
                        run = watch.run_watched(scenario, model, args.video, args.slow_mo, args.hold, args.watch)
                    else:
                        run = run_scenario(scenario, model, capture=path, withhold=arm["withhold"])
                    wall = time.monotonic() - began
                    failures, exercised = grade(scenario, run)
                    # After grading, which reads what the run staged.
                    remove_imported_workflows(getattr(run, "staged", None))
                    row = to_row(model, scenario, run_index, run, failures, exercised, arm, wall, usage(path))
                    tag = (f" #{run_index + 1}" if runs > 1 else "") + (f" {arm['name']}" if args.without else "")
                    report(args, model, scenario, run, row, failures, tag)
                    results.append(row)
                    # A killed suite otherwise loses every result; the file is rewritten each time.
                    if args.json_out:
                        with open(args.json_out, "w") as f:
                            json.dump(results, f, indent=2)

    print_leaderboard(results, models)
    print_instability(results)
    if args.json_out:
        print(f"\nraw results -> {args.json_out}")
        print(f"manifest    -> {write_manifest(args, galaxy, models, scenarios, arms, started, finished=True)}")
    # Neither a quota limit nor a Galaxy stall is a failure of the agent, so neither fails the suite.
    graded = [r for r in results if not is_quota(r) and not r.get("stalled")]
    return 0 if all(not r["failures"] and not r["error"] for r in graded) else 1


def write_manifest(args, galaxy, models, scenarios, arms, started, finished):
    written = manifest_path(args.json_out)
    with open(written, "w") as f:
        json.dump(manifest(sys.argv, galaxy, models, scenarios, arms, started, finished), f, indent=2)
    return written


def outcome(row):
    """One word per run, so repeated runs can be compared."""
    if row["error"]:
        if is_quota(row):
            return "quota"
        return "STALL" if row.get("stalled") else "ERROR"
    return "pass" if not row["failures"] else "FAIL"


def print_instability(results):
    """Name the tuples whose runs disagreed. A flaky cell is a finding, not noise."""
    grouped = {}
    for row in results:
        grouped.setdefault((row["model"], row["scenario"] + _arm_label(row)), []).append(outcome(row))
    unstable = {k: v for k, v in grouped.items() if len(v) > 1 and len(set(v)) > 1}
    if not unstable:
        return
    print("\nUnstable — the same scenario went both ways on repeated runs:")
    for (model, scenario), outcomes in sorted(unstable.items()):
        tally = ", ".join(f"{o}x{outcomes.count(o)}" for o in dict.fromkeys(outcomes))
        print(f"  {model:24s} {scenario:34s} {tally}")
    print("A cell that is not unanimous cannot be reported as a single verdict.")


def _arm_label(row):
    return f" ({row['arm']})" if row.get("arm") not in (None, "all") else ""


def print_leaderboard(results, models):
    """Per-model score on each dimension: exercised runs that produced no failure."""
    seen = {d for r in results for d in r["dimensions"]} | {f["dimension"] for r in results for f in r["failures"]}
    dimensions = [*DIMENSIONS, *sorted(seen - set(DIMENSIONS))]
    width = max(len(d) for d in dimensions) + 1
    print(f"\n{'model':24s} " + " ".join(f"{d:>{width}s}" for d in dimensions) + f" {'errors':>7s} {'quota':>6s}")
    print("-" * (24 + (width + 1) * len(dimensions) + 15))
    lanes = [(m["id"], arm) for m in models for arm in dict.fromkeys(r.get("arm") for r in results)]
    for lane, arm in lanes:
        rows = [r for r in results if r["model"] == lane and r.get("arm") == arm]
        if not rows:
            continue
        label = lane + (f" ({arm})" if arm not in (None, "all") else "")
        cells = []
        for dim in dimensions:
            exercised = [r for r in rows if dim in r["dimensions"] or any(f["dimension"] == dim for f in r["failures"])]
            if not exercised:
                cells.append(f"{'-':>{width}s}")
                continue
            clean = [r for r in exercised if not any(f["dimension"] == dim for f in r["failures"])]
            cells.append(f"{f'{len(clean)}/{len(exercised)}':>{width}s}")
        errors = sum(1 for r in rows if r["error"] and not is_quota(r))
        quota = sum(1 for r in rows if is_quota(r))
        print(f"{label:24s} " + " ".join(cells) + f" {errors:>7d} {quota:>6d}")
    print("\nA dash means no scenario exercised that dimension for this model.")
    if any(is_quota(r) for r in results):
        print("Quota-limited runs were not graded. A daily quota needs a paid key, not a longer delay.")


if __name__ == "__main__":
    sys.exit(main())
