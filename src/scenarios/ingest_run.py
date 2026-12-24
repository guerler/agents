#!/usr/bin/env python3
"""Reduce a full eval-suite result to a durable snapshot.

    python3 src/scenarios/ingest_run.py /tmp/suite.json [/tmp/reruns.json ...] [--date YYYY-MM-DD]

The raw result carries every transcript and runs to megabytes; what is worth keeping over
time is the per-scenario verdict and the totals. Snapshots land in `artifacts/scenarios/snapshots/` as
`<started>-<model>.json`, named like bench snapshots by when the run started and the model it ran, one
per suite run and model, and are what a later run is compared against. A run of an agent from `variants/agents/`
is `<started>-<agent>-<model>.json`, with the agent's name in the snapshot as `agent`.

Several results, oldest first, such as a suite run and its reruns, merge into one snapshot. Each
result's manifest beside it gives its `sources` entry and, per run, `digests`: the digest of the
scenario's definition the run was graded by, so a reader can leave out runs of an older definition.

`details`, aligned with `runs`, keeps what a later analysis needs of each run without its transcript: the
model, the run number, the `sources` entry it came from, its state (pass, fail, timeout, error, or environment
for a quota limit or a Galaxy stall, neither a failure of the agent), the failed assertions, steps, wall seconds,
seconds spent waiting on Galaxy, token use and `refused`, the refusal a run kept getting and how many times, from
its completions file. That refusal also leads the scenario's `failures`. A value the run did not record stays null,
and a timed out run has no step count. A later result's run of a scenario replaces an earlier environment run of it.
"""

import argparse
import collections
import datetime as dt
import gzip
import json
import pathlib
import random
import re
import subprocess
import sys

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from scenarios.lib.manifest import manifest_path
from shared import subject

OUT_DIR = HERE.parents[1] / "artifacts" / "scenarios" / "snapshots"


QUOTA_STATUS = 429
BUDGET = "the agent ran past its "


def run_state(row):
    """A run's state: environment when the provider's quota, a provider server error or a Galaxy stall stopped it;
    timeout when the agent ran past its budget, which Galaxy's waiting does not count against; else error, fail or
    pass."""
    status = row.get("statusCode") or 0
    if status == QUOTA_STATUS or status >= 500 or row.get("stalled"):
        found = "environment"
    elif (row.get("error") or "").startswith(BUDGET):
        found = "timeout"
    elif row.get("error"):
        found = "error"
    elif row.get("failures"):
        found = "fail"
    else:
        found = "pass"
    return found


def run_detail(row, source):
    usage = row.get("usage") or {}
    state = run_state(row)
    return {
        "model": row.get("model"),
        "run": row.get("run"),
        "arm": row.get("arm"),
        "source": source,
        "state": state,
        "failures": [
            {"assertion": item.get("assertion"), "dimension": item.get("dimension")}
            for item in row.get("failures") or []
        ],
        "error": (row.get("error") or "")[:160] or None,
        "steps": None if state == "timeout" else row.get("steps"),
        "seconds": row.get("wallSeconds"),
        "waited": row.get("waitedSeconds"),
        "exchanges": usage.get("exchanges"),
        "prompt_tokens": usage.get("promptTokens"),
        "completion_tokens": usage.get("completionTokens"),
    }


def verdict(runs):
    if any(r in ("fail", "timeout", "error") for r in runs):
        found = "fail"
    elif "environment" in runs:
        found = "environment"
    else:
        found = "pass"
    return found


REPEATED = 3


def refused(folder, row):
    """The refusal a run that did not pass kept getting and how many times, read from the last request in its
    completions file beside the result, when one tool reply came back at least REPEATED times; else None."""
    found = None
    traffic = sorted(pathlib.Path(folder).glob(f"{row['scenario']}--{row.get('model')}*--run{row.get('run')}.jsonl.gz"))
    if run_state(row) != "pass" and len(traffic) == 1:
        last = None
        with gzip.open(traffic[0], "rt", encoding="utf-8") as lines:
            for last in lines:
                pass
        messages = ((json.loads(last).get("request") or {}).get("messages") or []) if last else []
        replies = collections.Counter(refusal(m.get("content")) for m in messages if m.get("role") == "tool")
        replies.pop(None, None)
        if replies:
            message, count = replies.most_common(1)[0]
            if count >= REPEATED:
                found = {"message": message[:160], "times": count}
    return found


def refusal(content):
    """A tool reply's refusal message, or None when the reply is no refusal."""
    text = content if isinstance(content, str) else json.dumps(content)
    first = text.split("\n", 1)[0]
    try:
        stated = json.loads(first)
    except ValueError:
        stated = None
    if isinstance(stated, dict):
        message = stated.get("message") if stated.get("success") is False else None
    else:
        message = first if first.startswith("Refused: ") else None
    return re.sub(r"^Refused: ", "", message) if message else None


def replaced(raw, origins):
    """The environment runs a later result reran: each later run of a scenario replaces one earlier environment run
    of it."""
    pending = collections.defaultdict(list)
    found = set()
    for index, (row, origin) in enumerate(zip(raw, origins)):
        earlier = [i for i in pending[row["scenario"]] if origins[i] < origin]
        if earlier:
            found.add(earlier[0])
            pending[row["scenario"]].remove(earlier[0])
        if run_state(row) == "environment":
            pending[row["scenario"]].append(index)
    return found


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("result", nargs="+", help="the suite's --json outputs, oldest first")
    ap.add_argument("--date", help="override the run date (default: the file's mtime)")
    ap.add_argument("--commit", help="override the olit commit this ran against")
    ap.add_argument("--build", help="the olit branch this ran against, e.g. olit.022")
    ap.add_argument("--note", default="", help="one line on what was being tested")
    ap.add_argument("--started", help="name the snapshot by this start, not by its first result's")
    ap.add_argument("--out", default=None, help=f"where the snapshot lands (default: {OUT_DIR})")
    args = ap.parse_args()

    raw, digests, sources, origins, folders = [], [], [], [], []
    for result in args.result:
        loaded = json.loads(pathlib.Path(result).read_text())
        if isinstance(loaded, dict):
            loaded = loaded.get("results") or []
        described = pathlib.Path(manifest_path(result))
        manifest = json.loads(described.read_text()) if described.exists() else {}
        declared = manifest.get("scenarios") or {}
        raw += loaded
        origins += [len(sources)] * len(loaded)
        folders += [pathlib.Path(result).parent] * len(loaded)
        digests += [(declared.get(r["scenario"]) or {}).get("digest") for r in loaded]
        sources.append(
            {
                "result": pathlib.Path(result).name,
                "started": manifest.get("started"),
                "harness": (manifest.get("harness") or {}).get("commit"),
                "agent": (manifest.get("agent") or {}).get("commit"),
                "name": (manifest.get("agent") or {}).get("name"),
                "runs": len(loaded),
            }
        )
    models = sorted({r.get("model") for r in raw})
    agents = sorted({str(s["name"]) for s in sources if s["name"]})
    if not raw:
        sys.exit("no results in those files")
    elif len(models) > 1:
        sys.exit(f"one snapshot holds one model's runs; these results have {', '.join(map(str, models))}")
    elif len(agents) > 1:
        sys.exit(f"one snapshot holds one agent's runs; these results have {', '.join(agents)}")
    agent = next((name for name in agents if name != "olit"), None)

    date = args.date or dt.date.fromtimestamp(pathlib.Path(args.result[-1]).stat().st_mtime).isoformat()

    dropped = replaced(raw, origins)
    kept = [index for index in range(len(raw)) if index not in dropped]
    raw, digests, origins = [raw[i] for i in kept], [digests[i] for i in kept], [origins[i] for i in kept]
    folders = [folders[i] for i in kept]

    by_scenario = collections.OrderedDict()
    for r, digest, origin, folder in zip(raw, digests, origins, folders):
        name = r["scenario"]
        state = run_state(r)
        entry = by_scenario.setdefault(
            name,
            {
                "scenario": name,
                "source": r.get("source", "agents"),
                "runs": [],
                "digests": [],
                "steps": [],
                "tools": [],
                "failures": [],
                "details": [],
            },
        )
        entry["runs"].append(state)
        entry["digests"].append(digest)
        detail = run_detail(r, origin)
        detail["refused"] = refused(folder, r)
        entry["details"].append(detail)
        kept = f"kept resending a refused call: {detail['refused']['message']}" if detail["refused"] else None
        if kept and kept not in entry["failures"]:
            entry["failures"].insert(sum(f.startswith("kept resending") for f in entry["failures"]), kept)
        # What the agent actually called: the route it took is what a later run is compared on.
        entry["tools"].append(r.get("toolsCalled") or [])
        if r.get("steps") and state != "timeout":
            entry["steps"].append(r["steps"])
        for f in r.get("failures") or []:
            failed = f"{f.get('assertion')}: {f.get('detail')}"
            if failed not in entry["failures"]:
                entry["failures"].append(failed)
        stated = f"error: {r['error'][:160]}" if r.get("error") else None
        if stated and stated not in entry["failures"]:
            entry["failures"].append(stated)

    scenarios = []
    for entry in by_scenario.values():
        entry["verdict"] = verdict(entry["runs"])
        entry["max_steps"] = max(entry["steps"]) if entry["steps"] else None
        del entry["steps"]
        scenarios.append(entry)

    totals = {
        "scenarios": len(scenarios),
        "clean": sum(1 for s in scenarios if s["verdict"] == "pass"),
        "failing": sum(1 for s in scenarios if s["verdict"] == "fail"),
        "environment": sum(1 for s in scenarios if s["verdict"] == "environment"),
    }

    snapshot = {
        "date": date,
        "model": raw[0].get("model"),
        **({"agent": agent} if agent else {}),
        "commit": args.commit or (sources[0]["agent"] or "")[:8] or git_commit(),
        **({"build": args.build} if args.build else {}),
        "note": args.note,
        "runs": len(raw),
        "replaced": len(dropped),
        "sources": sources,
        "totals": totals,
        "scenarios": sorted(scenarios, key=lambda s: s["scenario"]),
    }

    out_dir = pathlib.Path(args.out).expanduser() if args.out else OUT_DIR
    out_dir.mkdir(parents=True, exist_ok=True)
    named = f"{agent}-{snapshot['model']}" if agent else snapshot["model"]
    out = out_dir / f"{stamp(args.started or sources[0]['started'], date)}-{named}.json"
    if out.exists():
        sys.exit(f"{out} exists")
    out.write_text(json.dumps(snapshot, indent=1) + "\n")
    print(out, f"({out.stat().st_size // 1024 or 1} KB)")
    print(
        f"  {totals['clean']}/{totals['scenarios']} clean, "
        f"{totals['failing']} failing, {totals['environment']} environment"
    )


def stamp(started, date):
    """The snapshot's name: when its first run started, to the millisecond, as the bench names its snapshots. A start
    recorded to the second gets a random millisecond, and a run without one midnight of its date."""
    found = re.fullmatch(r"(\d{4}-\d{2}-\d{2})T(\d{2})-?(\d{2})-?(\d{2})(\d{3})?", started or "")
    if found:
        day, hours, minutes, seconds, millis = found.groups()
    else:
        day, hours, minutes, seconds, millis = date, "00", "00", "00", None
    return f"{day}T{hours}{minutes}{seconds}{millis or f'{random.randrange(1000):03d}'}"


def git_commit():
    try:
        return subprocess.run(
            ["git", "-C", str(subject.root()), "rev-parse", "--short", "HEAD"],
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()
    except (subprocess.CalledProcessError, SystemExit):
        return None


if __name__ == "__main__":
    main()
