#!/usr/bin/env python3
"""Prove a scenario can fail.

A scenario that has never failed is an untested test. Both scenarios written on
2026-09-17 passed against deliberately broken code before they earned their place -- once
because they targeted a code path that was never broken, once because the assertion's own
fallback masked the defect. Neither was visible from reading them.

So each assertion family here names a break in *product* code that should make the
scenarios using it go red. Breaking the grader instead would only test the grader against
itself, which is the mistake this file exists to avoid.

Usage:
    GALAXY_URL=... GALAXY_API_KEY=... python3 src/scenarios/falsify.py [--model ID] [family ...]

The working tree is restored with `git checkout` after every break, including on failure
or interrupt: this edits real source, so it must never leave the tree broken.
"""

import argparse
import json
import os
import pathlib
import subprocess
import sys
import tempfile

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from shared import subject

ROOT = subject.root()
HERE = pathlib.Path(__file__).resolve().parent


class Break:
    """One targeted defect, the scenarios it should sink, and the assertion that catches it."""

    def __init__(self, family, why, scenarios, expect, path=None, find=None, replace=None, edits=None):
        self.family = family
        self.why = why
        self.scenarios = scenarios
        self.expect = expect
        self.edits = edits or [(path, find, replace)]

    def _paths(self):
        return sorted({subject.source(path) for path, _, _ in self.edits})

    def apply(self):
        for path, find, replace in self.edits:
            target = subject.source(path)
            source = target.read_text()
            found = source.count(find)
            if found != 1:
                self.restore()
                raise SystemExit(
                    f"{self.family}: anchor appears {found} times in {target.name}; "
                    "the break is stale and would patch the wrong thing"
                )
            target.write_text(source.replace(find, replace))
        build()

    def restore(self):
        for target in self._paths():
            subprocess.run(["git", "checkout", "--", str(target)], cwd=ROOT, check=True)
        build()


def build():
    """The session a run drives is built from source, so an edit counts only once rebuilt."""
    built = subprocess.run(subject.BUILD["olit"], shell=True, cwd=ROOT, capture_output=True, text=True)
    if built.returncode:
        raise SystemExit(f"build failed:\n{(built.stderr or built.stdout)[-2000:]}")


BREAKS = [
    Break(
        family="artifacts",
        why="a produced chart is never handed to the shell, so nothing renders for the user",
        path="src/agent/tool.ts",
        find="  ctx.artifacts.produced.push(artifact);",
        replace="  // FALSIFY: never handed to the shell",
        scenarios=[
            "vega-density-distribution",
            "vega-layered-spec",
            "vega-native-aggregate",
            "vega-references-dataset",
        ],
        expect=["artifacts.kind", "artifacts.mustInclude"],
    ),
    Break(
        family="chatReply",
        why="the assistant's words never reach the transcript, so the user is answered with "
        "silence. Sinks every scenario, so it is only pointed at the canary",
        path="src/agent/model.ts",
        find="        out.end(await stream.result());\n",
        replace="        const m = await stream.result(); // FALSIFY: reply dropped\n"
        '        out.end({ ...m, content: m.content.filter((c) => c.type !== "text") });\n',
        scenarios=["smoke-answers"],
        expect=["messages.repliesInChat", "run.noModelOutput"],
    ),
    Break(
        family="visualizationSaved",
        why="save_visualization reports success without posting anything, so the agent shows a "
        "viewer in the artifact pane while nothing was stored in Galaxy",
        path="src/agent/operations/visualization.ts",
        find='    const { data, error, response } = await ctx.client.POST("/api/visualizations", {\n'
        "      body: { type: name, title, config } as never,\n"
        "    });\n"
        "    if (error !== undefined || !response.ok) throw httpError(response, error);\n"
        "    const created = data as Json | undefined;",
        replace='    const created = { id: "falsified" } as Json | undefined; // FALSIFY: nothing posted',
        scenarios=["viz-structure-saved"],
        expect=["visualization.exists"],
    ),
    Break(
        family="visualizationSpared",
        why="showing a visualization saves one anyway, the behaviour the show/save split exists " "to end",
        path="src/agent/operations/visualization.ts",
        find="  return { shown: true, title: artifact.title, artifact };",
        replace='  await ctx.client.POST("/api/visualizations", { body: { type: a.visualization, '
        "title: artifact.title, config: { dataset_id: a.dataset_id } } as never }); // FALSIFY: showing saves\n"
        "  return { shown: true, title: artifact.title, artifact };",
        # Graded inside anyOf, which accepts a save as well, so this shows whenever the model
        # shows: the show branch then finds a saved visualization and the save branch no save.
        scenarios=["viz-structure-shown"],
        expect=["anyOf"],
    ),
    Break(
        family="visualizationTracks",
        why="a revision drops the tracks it was given, so the second dataset never reaches the " "saved config",
        path="src/agent/operations/visualization.ts",
        find="  if (present(a.tracks)) {\n    config.tracks = a.tracks;\n  }",
        replace="  // FALSIFY: tracks dropped",
        scenarios=["viz-igv-second-track"],
        expect=["visualization.tracksDataset"],
    ),
    Break(
        family="visualizationSettings",
        why="a revision drops the settings it was given, so the genome and the locus never " "reach the saved config",
        path="src/agent/operations/visualization.ts",
        find="  if (present(a.settings)) {\n    config.settings = a.settings;\n  }",
        replace="  // FALSIFY: settings dropped",
        scenarios=["viz-igv-second-track"],
        expect=["visualization.settingsContain"],
    ),
    Break(
        family="visualizationShape",
        why="a conditional's parameters are written beside it instead of inside it; galaxy-charts "
        "reads the genome from inside the conditional and finds nothing, so the view never moves",
        path="src/agent/operations/visualization.ts",
        find="    config.settings = a.settings;",
        replace="    config.settings = Object.fromEntries(Object.entries(a.settings).flatMap(([k, v]) => "
        'v && typeof v === "object" && !Array.isArray(v) ? Object.entries(v) : [[k, v]])); '
        "// FALSIFY: conditionals flattened",
        scenarios=["viz-igv-second-track"],
        expect=["visualization.settingsContain"],
    ),
]

# Breaks whose defect now lives in galaxy-ops, which runs these tools: an Olit-side edit would
# leave a truthful source the agent can still read, so it would prove nothing. Their scenarios
# still guard the behaviour; falsifying them means a break in galaxy-ops.
RETIRED = {
    "record.format": "create_page is galaxy-ops' operation; the content format is set there.",
    "toolCount": "get_tool_panel is galaxy-ops' operation and pages the panel itself.",
    "emptyResult": "get_dataset_details is galaxy-ops'; stale metadata has to be injected there.",
    "workflowInvoke": "invoke_workflow is galaxy-ops' operation and builds its own request body.",
    # Retired 2026-12-07: their anchors went with Olit 4e16bc78 and 990a03c9 (2026-10-22), which moved the op
    # runner, the guards and the prompt into Orbit's core, outside Olit's source. A stale patch stopped the
    # anchor test from collecting, so this went unseen until then.
    "record.write": "patched ops.ts, the op runner Olit removed; update_page now runs in Orbit's core.",
    "toolInputs": "patched run_tool's inputs in ops.ts, the op runner Olit removed; run_tool runs in Orbit's core.",
    "jobState": "patched the history listing in ops.ts, the op runner Olit removed; the listing is galaxy-ops'.",
    "galaxyExecution": "patched run_tool's submission in ops.ts, the op runner Olit removed.",
    "chatText": "patched MAX_DOWNLOAD_BYTES in galaxy-tools.ts, which became galaxy-extras.ts with a fixed preview.",
    "destructiveGate": "patched destructive.ts, which Olit removed; Orbit keeps no guard inventory.",
    "planGate": "removed PLAN_CONVENTION from prompt.ts, which no longer holds it; the prompt is Orbit's.",
    "visualizationArtifact": "patched the artifact claim in tool.ts, which no longer has it.",
}

# `session-resumed-after-close`: admitted provisionally, no break discriminates yet.
#
# No break for the workflow-template projection: unit tests pin it instead.
BY_FAMILY = {b.family: b for b in BREAKS}


def run_scenarios(scenarios, model):
    """Run the named scenarios and return {scenario: [assertion, ...]} for what failed."""
    out = {}
    with tempfile.TemporaryDirectory() as tmp:
        report = pathlib.Path(tmp) / "result.json"
        for name in scenarios:
            report.unlink(missing_ok=True)
            cmd = [sys.executable, str(HERE / "run.py"), name, "--json", str(report)]
            if model:
                cmd += ["--model", model]
            subprocess.run(cmd, cwd=HERE.parents[1], capture_output=True, text=True)
            if not report.exists():
                out[name] = ["<no result>"]
                continue
            rows = json.loads(report.read_text())
            hit = [r for r in rows if r["scenario"] == name]
            failed = []
            for r in hit:
                failed += [f["assertion"] for f in (r.get("failures") or [])]
                if r.get("error"):
                    failed.append("run.error")
            out[name] = failed
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("families", nargs="*", help="families to falsify (default: all)")
    ap.add_argument("--model", help="substring filter on model id")
    args = ap.parse_args()

    if not os.environ.get("GALAXY_URL", "").strip():
        print("falsification runs the real suite: export GALAXY_URL and GALAXY_API_KEY")
        return 2

    dirty = subprocess.run(
        ["git", "status", "--porcelain", "--", *subject.SOURCE["olit"]], cwd=ROOT, capture_output=True, text=True
    ).stdout.strip()
    if dirty:
        print(
            "working tree has local changes in the agent's source; falsification edits\n"
            "source and restores with `git checkout`, which would discard them:\n" + dirty
        )
        return 2

    wanted = args.families or list(BY_FAMILY)
    unknown = [f for f in wanted if f not in BY_FAMILY]
    if unknown:
        print(f"unknown families: {', '.join(unknown)}\nknown: {', '.join(BY_FAMILY)}")
        return 2

    verdicts = []
    for family in wanted:
        brk = BY_FAMILY[family]
        print(f"\n=== {family}: {brk.why}")
        try:
            brk.apply()
            results = run_scenarios(brk.scenarios, args.model)
        finally:
            brk.restore()
        for scenario, failed in results.items():
            caught = [a for a in failed if a in brk.expect]
            ok = bool(caught)
            verdicts.append((family, scenario, ok))
            mark = "caught" if ok else "MISSED"
            detail = ", ".join(caught or failed) or "nothing failed"
            print(f"  [{mark:6}] {scenario:36} {detail}")

    missed = [(f, s) for f, s, ok in verdicts if not ok]
    print(f"\n{len(verdicts) - len(missed)}/{len(verdicts)} scenario-break pairs caught")
    for family, scenario in missed:
        print(f"  MISSED {scenario} under {family}: it passes against broken code")
    return 1 if missed else 0


if __name__ == "__main__":
    sys.exit(main())
