"""The bench's adapter for Olit: Olit's galaxy-ops operations, from its operations build, run directly against the
bench's Galaxy, so what the model under test is shown, and how a config is checked, is Olit's own.

Context is what Olit's tools return; get_dataset_details is asked for the record only, without the content preview,
whose first lines the record's peek already holds. For show_visualization: get_visualization_details,
get_dataset_details for the dataset and any related datasets, and get_visualization_options for each property the
schema marks with gx_source, once per conditional case. For vega_dataset: get_dataset_details, and the tool's
definition as Olit offers it to the model. For a native Vega-Lite spec: get_dataset_details, and the URL Galaxy
serves each dataset's content at. An answer is checked by the tool it is meant for; show_visualization runs the checks
save_visualization runs and saves nothing.
"""

import hashlib
import json
import os
import pathlib
import select
import subprocess
import threading

from shared import subject

HERE = pathlib.Path(__file__).resolve().parent
PRELOAD = HERE / "fetch.mjs"
PLOTTED = HERE / "plotted.mjs"
OPERATIONS = HERE / "operations.mjs"
CANDIDATE = HERE / "candidate.mjs"
BUILT = HERE.parents[2] / "build" / "candidates"
REGISTRY = "dist/operations.mjs"
LIBRARIES = ("galaxy-charts", "galaxy-charts-xml-parser", "vega", "vega-lite")
DISPLAY = "/api/datasets/{}/display"
URLS = "Galaxy serves each dataset's content, as uploaded, at this URL on the Galaxy server:\n"
PLOTTING = ("vega_dataset", "vega_native")
PLOT_SECONDS = 120
PLOT_HEAP_MB = 4096
EXHAUSTED = f"the spec exhausts the grader's {PLOT_HEAP_MB} MB heap or {PLOT_SECONDS} s"
PROBE = {
    "spec": {
        "data": {"values": [{"a": 1}]},
        "mark": "point",
        "encoding": {"x": {"field": "a", "type": "quantitative"}},
    },
    "files": {},
}


def option_calls(schema, here="", case=None, held=""):
    """Each property marked gx_source, as get_visualization_options names it, with the config that selects its
    conditional case. `held` is the path in that config, where `[]` marks a list such as tracks."""
    found = []
    for name, node in (schema.get("properties") or {}).items():
        at = f"{here}.{name}" if here else name
        inside = f"{held}.{name}" if held else name
        if node.get("gx_source"):
            found.append({"parameter": at, **({"case": case} if case else {})})
        if node.get("type") == "array" and isinstance(node.get("items"), dict):
            found += option_calls(node["items"], at, case, f"{inside}[]")
        for branch in node.get("oneOf") or []:
            test = {key: value["const"] for key, value in (branch.get("properties") or {}).items() if "const" in value}
            selected = {f"{inside}.{key}": value for key, value in test.items()}
            found += option_calls(branch, at, {**(case or {}), **selected}, inside)
        if node.get("type") == "object" and node.get("properties"):
            found += option_calls(node, at, case, inside)
    return found


def nested(case):
    """A conditional case, {"tracks[].layer.type": "point"}, as the config that selects it."""
    config = {}
    for dotted, value in (case or {}).items():
        steps = dotted.split(".")
        holder = config
        for step in steps[:-1]:
            if step.endswith("[]"):
                holder = holder.setdefault(step[:-2], [{}])[0]
            else:
                holder = holder.setdefault(step, {})
        holder[steps[-1]] = value
    return config


def built(source):
    """A candidate operation file bundled as if it sat among Olit's operations, with Olit's helpers and galaxy-ops."""
    source = pathlib.Path(source).resolve()
    out = BUILT / f"{source.parent.name}-{source.stem}.mjs"
    subprocess.run(["node", str(CANDIDATE), str(subject.root()), str(source), str(out)], check=True)
    return out


class Olit:
    """Olit's operations, run directly with galaxy-ops against the bench's Galaxy; calls are serialized. A candidate's
    operations take the place of Olit's operations of the same name."""

    def __init__(self, galaxy_url, urls, galaxy_key="bench", candidates=()):
        self.galaxy_url = galaxy_url
        self.galaxy_key = galaxy_key
        env = {**os.environ, "BENCH_URLS": json.dumps(urls), "NODE_OPTIONS": f"--import={PRELOAD}"}
        self.lock = threading.Lock()
        self.runner = subprocess.Popen(
            ["node", str(OPERATIONS), str(subject.root() / REGISTRY), *map(str, candidates)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
            env=env,
        )
        self.plotter = None
        self.plotting = threading.Lock()

    def _ask(self, request):
        with self.lock:
            self.runner.stdin.write(json.dumps(request) + "\n")
            self.runner.stdin.flush()
            reply = json.loads(self.runner.stdout.readline())
        if "error" in reply:
            raise RuntimeError(f"{request['operation']} failed: {reply['error']}")
        return reply

    def call(self, tool, args, olit=False):
        """One operation call and what it answered: galaxy-ops' envelope, and its text as the model reads it. With
        `olit`, Olit's own operation answers even where a candidate takes its place."""
        request = {"operation": tool, "arguments": args, "galaxy": self.galaxy_url, "key": self.galaxy_key}
        return self._ask({**request, "olit": olit})

    def definition(self, tool):
        """An operation as the model is offered it: its name, description and parameters."""
        return self._ask({"operation": tool})["definition"]

    def made(self, tool, arguments):
        """A tool call as the model is shown it: the tool, its arguments, and Olit's answer."""
        answered = self.call(tool, arguments)
        failed = answered["envelope"].get("success") is False
        return {"tool": tool, "arguments": arguments, "content": answered["text"], "is_error": failed}

    def context(self, tool, visualization, dataset_id, related=(), supplied=()):
        """What the model under test is shown for an answer to `tool`: each tool call made for the request, in call
        order, and for vega_dataset the tool's definition. `supplied` names operations the bench calls for each
        dataset on the model's behalf, marked as supplied: the model sees their answers but never calls them."""
        if tool == "vega_dataset":
            given = [
                {**self.made(operation, {"dataset_id": dataset}), "supplied": True}
                for operation in supplied
                for dataset in (dataset_id, *related)
            ]
            shown = (
                self.dataset_context(dataset_id, related)
                + given
                + [{"tool": tool, "definition": self.definition(tool)}]
            )
        elif tool == "vega_native":
            urls = [f"{dataset}: {DISPLAY.format(dataset)}" for dataset in (dataset_id, *related)]
            shown = self.dataset_context(dataset_id, related) + [{"note": URLS + "\n".join(urls)}]
        else:
            shown = self.visualization_context(visualization, dataset_id, related)
        return shown

    def dataset_context(self, dataset_id, related):
        return [
            self.made("get_dataset_details", {"dataset_id": dataset, "include_preview": False})
            for dataset in (dataset_id, *related)
        ]

    def visualization_context(self, visualization, dataset_id, related):
        calls = [self.made("get_visualization_details", {"visualization": visualization})]
        calls += self.dataset_context(dataset_id, related)
        schema = (json.loads(calls[0]["content"]).get("data") or {}).get("parameters_schema") or {}
        for wanted in option_calls(schema):
            arguments = {"visualization": visualization, "parameter": wanted["parameter"], "dataset_id": dataset_id}
            if wanted.get("case"):
                arguments["config"] = nested(wanted["case"])
            calls.append(self.made("get_visualization_options", arguments))
        return calls

    def check(self, tool, arguments, accepted, olit=False):
        """The tool's verdict on an answer: the `accepted` fields of the artifact it shows, such as the settings and
        tracks save_visualization would store or the Vega-Lite spec, or Olit's refusal as the model reads it."""
        answered = self.call(tool, arguments, olit)
        envelope = answered["envelope"]
        artifact = (envelope.get("data") or {}).get("artifact") if envelope.get("success") is not False else None
        shown = {key: artifact[key] for key in accepted if key in artifact} if artifact else None
        return {"saved": shown, "refusal": None if shown is not None else answered["text"]}

    def plotted(self, tool, saved, files, assist=None):
        """What an accepted answer plots, as the agent's own Vega evaluates it without rendering: each data mark's
        items, grouped and with their values, read through the compiled encodings. None for a tool whose answers are
        not Vega-Lite. `files` maps each dataset id to the bench's file, served at the URLs Galaxy serves content at.
        Every spec has numeric text read as numbers, whichever tool wrote it, so that every tool is graded alike, and
        is evaluated a second time with every numeric column parsed: `parse_dependent` tells whether that draws another
        chart, a diagnostic only.

        `assist` applies to a native spec: `loading` fills the format and numeric parsing a source leaves out from its
        dataset's Galaxy record in `records`, and `checking` adds the spec's `checks`: errors the renderer or Galaxy
        reports, Olit's size policy, and diagnostics.

        An evaluation that exhausts the grader's heap or time is the answer's: an error marked `exhausted`, once a
        trivial spec still evaluates afterwards. When that fails too, the grader itself does not run: `infrastructure`.
        """
        result = None
        if tool in PLOTTING:
            with self.plotting:
                request = {"spec": saved["spec"], "files": files, "native": True}
                result = self._evaluated({**request, "assist": assist} if assist else request)
                if result is None:
                    probe = self._evaluated(PROBE)
                    result = (
                        {"error": EXHAUSTED, "exhausted": True}
                        if probe and probe.get("groups")
                        else {"infrastructure": "the grader's Vega evaluation does not run"}
                    )
        return result

    def _evaluated(self, request):
        """The plotter's answer to one request, or None when it stopped or took over PLOT_SECONDS, which ends it."""
        if self.plotter is None:
            self.plotter = subprocess.Popen(
                ["node", f"--max-old-space-size={PLOT_HEAP_MB}", str(PLOTTED), str(subject.root())],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
            )
        line = ""
        try:
            self.plotter.stdin.write(json.dumps(request) + "\n")
            self.plotter.stdin.flush()
            if select.select([self.plotter.stdout], [], [], PLOT_SECONDS)[0]:
                line = self.plotter.stdout.readline()
        except BrokenPipeError:
            line = ""
        if not line:
            self.plotter.kill()
            self.plotter.wait()
            self.plotter = None
        return json.loads(line) if line else None

    def versions(self):
        root = subject.root()
        build = root / REGISTRY

        def git(*args):
            return subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True).stdout.strip()

        return {
            "agent": "olit",
            "commit": git("rev-parse", "--short", "HEAD"),
            "dirty": bool(git("status", "--porcelain", "--untracked-files=no")),
            "operations_build": {"file": str(build.relative_to(root)), "modified": build.stat().st_mtime},
            "plotted": hashlib.sha256(PLOTTED.read_bytes()).hexdigest(),
            "libraries": {
                name: json.loads((root / "node_modules" / name / "package.json").read_text())["version"]
                for name in LIBRARIES
            },
        }

    def close(self):
        with self.plotting:
            if self.plotter is not None:
                self.plotter.stdin.close()
                self.plotter.wait(timeout=10)
                self.plotter = None
        with self.lock:
            self.runner.stdin.close()
            self.runner.wait(timeout=10)
