"""The bench's adapter for Olit: its headless build against the bench's Galaxy, with a scripted model making each
tool call, so what the model under test is shown, and how a config is checked, is Olit's own.

Context is what Olit's tools return. For show_visualization: get_visualization_details, get_dataset_details for the
dataset and any related datasets, and get_visualization_options for each property the schema marks with gx_source,
once per conditional case. For vega_dataset: get_dataset_details, and the tool's definition as Olit offers it to the
model. For a native Vega-Lite spec: get_dataset_details, and the URL Galaxy serves each dataset's content at. An
answer is checked by the tool it is meant for; show_visualization runs the checks save_visualization runs and saves
nothing.
"""

import asyncio
import hashlib
import json
import os
import pathlib
import select
import subprocess
import threading
import time

from shared import subject
from shared.entries import messages
from shared.scripted import scripted
from shared.session import Session

HERE = pathlib.Path(__file__).resolve().parent
PRELOAD = HERE / "fetch.mjs"
PLOTTED = HERE / "plotted.mjs"
CAPABILITIES = ["llm", "read"]
LIBRARIES = ("galaxy-charts", "galaxy-charts-xml-parser", "vega", "vega-lite")
# The scripted model answers at once; Olit paces a model's requests at this many a minute.
SCRIPTED_PER_MINUTE = 1000000
# A session's conversation grows with every call; a fresh one keeps each turn small.
CALLS_PER_SESSION = 40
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


class Olit:
    """One headless Olit session at a time, driven call by call; calls are serialized."""

    def __init__(self, galaxy_url, urls, galaxy_key="bench"):
        self.galaxy_url = galaxy_url
        self.galaxy_key = galaxy_key
        self.env = {**os.environ, "BENCH_URLS": json.dumps(urls), "NODE_OPTIONS": f"--import={PRELOAD}"}
        self.lock = threading.Lock()
        self.loop = asyncio.new_event_loop()
        threading.Thread(target=self.loop.run_forever, daemon=True).start()
        self.replies = []
        self.offered = {}
        self.model = scripted(self._reply)
        self.model_url = self.model.__enter__()
        self.session = None
        self.calls = 0
        self.timings = {"startups": [], "calls": []}
        self.plotter = None
        self.plotting = threading.Lock()

    def _reply(self, request):
        for tool in request.get("tools") or []:
            self.offered[tool["function"]["name"]] = tool["function"]
        return self.replies.pop(0) if self.replies else "done"

    def _run(self, coroutine):
        return asyncio.run_coroutine_threadsafe(coroutine, self.loop).result()

    async def _open(self):
        config = {
            "galaxy_root": self.galaxy_url,
            "galaxy_key": self.galaxy_key,
            "ai_model": "scripted",
            "ai_base_url": self.model_url,
            "ai_rate_limit": SCRIPTED_PER_MINUTE,
            "capabilities": CAPABILITIES,
        }
        started = time.monotonic()
        session = await Session(config, env=self.env).init()
        self.timings["startups"].append(time.monotonic() - started)
        return session

    def call(self, tool, args):
        """One Olit tool call and what it answered: the text the model would read, whether it failed, and the
        structured details Olit keeps beside the text."""
        with self.lock:
            if self.session is None or self.calls >= CALLS_PER_SESSION:
                if self.session is not None:
                    self._run(self.session.close())
                self.session = self._run(self._open())
                self.calls = 0
            self.replies = [[(tool, args)], "done"]
            started = time.monotonic()
            result = self._run(self.session.turn(f"call {tool}"))
            self.timings["calls"].append(time.monotonic() - started)
            self.calls += 1
            answered = [
                {
                    "content": "".join(
                        part.get("text", "") for part in message.get("content") or [] if part.get("type") == "text"
                    ),
                    "is_error": bool(message.get("isError")),
                    "details": message.get("details") or {},
                }
                for message in messages(result["entries"])
                if message.get("role") == "toolResult"
            ]
        if len(answered) != 1:
            raise RuntimeError(f"{tool} answered {len(answered)} times: {answered}")
        return answered[0]

    def made(self, tool, arguments):
        """A tool call as the model is shown it: the tool, its arguments, and Olit's answer."""
        answered = self.call(tool, arguments)
        return {"tool": tool, "arguments": arguments, "content": answered["content"], "is_error": answered["is_error"]}

    def context(self, tool, visualization, dataset_id, related=()):
        """What the model under test is shown for an answer to `tool`: each tool call made for the request, in call
        order, and for vega_dataset the tool's definition."""
        if tool == "vega_dataset":
            shown = self.dataset_context(dataset_id, related) + [{"tool": tool, "definition": self.offered[tool]}]
        elif tool == "vega_native":
            urls = [f"{dataset}: {DISPLAY.format(dataset)}" for dataset in (dataset_id, *related)]
            shown = self.dataset_context(dataset_id, related) + [{"note": URLS + "\n".join(urls)}]
        else:
            shown = self.visualization_context(visualization, dataset_id, related)
        return shown

    def dataset_context(self, dataset_id, related):
        return [self.made("get_dataset_details", {"dataset_id": dataset}) for dataset in (dataset_id, *related)]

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

    def check(self, tool, arguments, accepted):
        """The tool's verdict on an answer: the `accepted` fields of the artifact it shows, such as the settings and
        tracks save_visualization would store or the Vega-Lite spec, or Olit's refusal as the model reads it."""
        answered = self.call(tool, arguments)
        artifacts = [] if answered["is_error"] else answered["details"].get("artifacts") or []
        shown = {key: artifacts[0][key] for key in accepted if key in artifacts[0]} if artifacts else None
        return {"saved": shown, "refusal": None if shown is not None else answered["content"]}

    def plotted(self, tool, saved, files, assist=None):
        """What an accepted answer plots, as the agent's own Vega evaluates it without rendering: each data mark's
        items, grouped and with their values, read through the compiled encodings. None for a tool whose answers are
        not Vega-Lite. `files` maps each dataset id to the bench's file, served at the URLs Galaxy serves content at.
        A native spec, which parses its data itself, has numeric text read as numbers, and is evaluated a second time
        with every numeric column parsed: `parse_dependent` tells whether that draws another chart, a diagnostic only.

        `assist` applies to a native spec: `loading` fills the format and numeric parsing a source leaves out from its
        dataset's Galaxy record in `records`, and `checking` adds the spec's `checks`: errors the renderer or Galaxy
        reports, Olit's size policy, and diagnostics.

        An evaluation that exhausts the grader's heap or time is the answer's: an error marked `exhausted`, once a
        trivial spec still evaluates afterwards. When that fails too, the grader itself does not run: `infrastructure`.
        """
        result = None
        if tool in PLOTTING:
            with self.plotting:
                request = {"spec": saved["spec"], "files": files, "native": tool == "vega_native"}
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
        build = root / "dist" / "session.mjs"

        def git(*args):
            return subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True).stdout.strip()

        return {
            "agent": "olit",
            "commit": git("rev-parse", "--short", "HEAD"),
            "dirty": bool(git("status", "--porcelain", "--untracked-files=no")),
            "session_build": {"file": str(build.relative_to(root)), "modified": build.stat().st_mtime},
            "capabilities": CAPABILITIES,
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
            if self.session is not None:
                self._run(self.session.close())
                self.session = None
        self.model.__exit__(None, None, None)
        self.loop.call_soon_threadsafe(self.loop.stop)
