#!/usr/bin/env python3
"""Offline config benchmark: can a model fill a visualization's inputs from its declaration alone?

The agent under test, through its adapter, makes the tool calls that gather what a model needs to configure a
visualization, against the bench's Galaxy; the model sees those calls and their answers and replies with a config or a
reason it cannot. The agent checks the config as it would save it. Grading is deterministic and the same for every
visualization: valid (the agent accepts the config), intent (the case's checks on the saved config, no material
unrequested change) and the refusal class. See evals/bench/README.md.

Usage:
    OLIT_ROOT=~/orbit/browser python3 src/bench/run.py --plugin kepler --model js2-gpt-oss-120b --repeat 3
"""

import argparse
import concurrent.futures
import datetime
import gzip
import hashlib
import json
import pathlib
import platform
import random
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from bench import generated, grading
from bench.olit.adapter import DISPLAY, Olit, built

HERE = pathlib.Path(__file__).resolve().parent
REPO = HERE.parents[1]
BENCH = REPO / "evals" / "bench"
TEXT_DATATYPES = BENCH / "galaxy_text_datatypes.json"
MODELS = REPO / "models.json"
RECORDS = REPO / "records" / "bench"
SNAPSHOTS = REPO / "artifacts" / "bench"
OPERATIONS = REPO / "operations"
GALAXY_API = HERE / "galaxy_api.mjs"
VARIANTS = ("full", "first", "none", "shuffled")
MAIN_VARIANTS = ("full", "none")
BOOTSTRAP = 2000
BOOTSTRAP_SEED = 0
HELP_SEED = 0
CORRECTION_ROUNDS = 1
CONTRACTS = ("dataset", "native")
ASSISTS = ("info", "renderer", "loading", "validation")
LOADING_FACTS = (
    "Read from Galaxy's metadata, each dataset's datatype gives the format Vega-Lite reads it with, and its column "
    "types the columns that hold numbers. A data source with that format and parsing:\n"
)
RENDERER_FACTS = (
    "Galaxy renders the specification with Vega-Lite {vega-lite} on Vega {vega}. Expressions, such as a calculate or "
    "a filter, are written in Vega's expression language, not JavaScript: only its own functions and constants exist, "
    "among them abs, ceil, floor, round, sqrt, exp, log (the natural logarithm), pow, toNumber, toString, isValid, "
    "isFinite and test, and PI, E and LN10. In a field reference, a dot or a bracket in a field name reads a nested "
    "field unless a backslash escapes it; in an expression, write datum['name']. Selections are params."
)
LOADING_NOTE = (
    "Where a data source that loads a Galaxy dataset gives no format, Galaxy reads it in the format of the dataset's "
    "datatype; where it gives no parse, the columns Galaxy types as numbers are read as numbers."
)
NATIVE = {"name": "vega_native", "answer": ["spec"], "plotted": True}
CONTRACTED = ("expect", "right", "wrong", "refusal", "adjust", "intent", "plotted")
SERVED_STATES = ("ok", "error")


def contracted(case, contract):
    """A case as a contract grades it: its own fields, with those its entry for the contract states in their place.
    Every contract is graded against the same references: the case's own right answers, through Olit's tool (`built`),
    and the right answers its native entry gives, native specs plotted as written (`references`). A case whose
    `reference` is "native" leaves out the first, where what Olit draws for them is not the chart asked for."""
    own = {key: value for key, value in case.items() if key != "native"}
    native = case.get("native") or {}
    stated = {key: value for key, value in native.items() if key in CONTRACTED} if contract == "native" else {}
    written = configs(native.get("right", []))
    built = [] if case.get("reference") == "native" else configs(case.get("right", []))
    return {**own, **stated, "built": built, **({"references": written} if written else {})}


def servable(shown):
    """Whether Galaxy serves a dataset's content in the state its record shows."""
    return shown.get("state", "ok") in SERVED_STATES and not shown.get("purged")


def inline(spec):
    """Whether a Vega-Lite spec holds data of its own rather than loading it."""
    if isinstance(spec, dict):
        found = "datasets" in spec or any(
            (key == "data" and isinstance(value, dict) and "values" in value) or inline(value)
            for key, value in spec.items()
        )
    elif isinstance(spec, list):
        found = any(inline(item) for item in spec)
    else:
        found = False
    return found


SYSTEMS = {}
SYSTEMS["show_visualization"] = (
    "You configure Galaxy visualizations. Below are the tool calls already made for this request, each with "
    "what it returned: the visualization's details, the details of the dataset to show and of any other dataset "
    "the request involves, and the options of inputs whose choices Galaxy lists. Answer the user's request "
    'with one JSON object only: either {"settings": {...}, "tracks": [...]}, the config to save, or '
    '{"unable": "<reason>"} when this visualization cannot show what is asked with this dataset. '
    "Leave out parameters that do not need to be set. When the config differs from what was asked, "
    'add "note": "<what differs and why>" to it.'
)
SYSTEMS["vega_dataset"] = (
    "You chart Galaxy datasets with Vega-Lite. Below are the tool calls already made for this request, each with "
    "what it returned: the details of the dataset to chart and of any other dataset the request involves, and "
    "the definition of the tool your chart is passed to. Answer the user's request with one JSON object only: "
    'either {"spec": {...}}, the Vega-Lite specification to chart, or {"unable": "<reason>"} when this dataset '
    'cannot be charted as asked. When the chart differs from what was asked, add "note": "<what differs and why>" '
    "to it."
)
SYSTEMS["vega_native"] = (
    "You chart Galaxy datasets with Vega-Lite. Below are the tool calls already made for this request, each with "
    "what it returned: the details of the dataset to chart and of any other dataset the request involves, and the "
    "URL Galaxy serves each dataset's content at. Answer the user's request with one JSON object only: either "
    '{"spec": {...}}, a complete Vega-Lite specification that Galaxy renders as written, or {"unable": "<reason>"} '
    "when this dataset cannot be charted as asked. The specification loads its data from those URLs and parses, "
    "filters and transforms it with Vega-Lite itself; it does not hold data values of its own. When the chart "
    'differs from what was asked, add "note": "<what differs and why>" to it.'
)


def inputs_of(inputs):
    for item in inputs or []:
        yield item
        if item.get("test_param"):
            yield item["test_param"]
        for case in item.get("cases") or []:
            yield from inputs_of(case.get("inputs"))


def help_variant(plugin, variant, seed=HELP_SEED):
    result = json.loads(json.dumps(plugin))
    items = [item for key in ("settings", "tracks") for item in inputs_of(result.get(key))]
    helps = [item.get("help") for item in items]
    if variant == "first":
        for item in items:
            if item.get("help"):
                item["help"] = re.split(r"(?<=\.)\s", item["help"], maxsplit=1)[0]
    elif variant == "none":
        for item in items:
            item.pop("help", None)
    elif variant == "shuffled":
        present = [text for text in helps if text]
        random.Random(seed).shuffle(present)
        for item in items:
            if item.get("help"):
                item["help"] = present.pop()
    return result


def galaxy_fixture(file):
    """What src/bench/galaxy.py took from Galaxy for a dataset file: `dataset`, the metadata, misc_blurb and peek
    Galaxy's code computes for it, and `record`, the whole record a running Galaxy showed for it."""
    return json.loads(pathlib.Path(f"{file}.galaxy.json").read_text())


def operation_entry(name):
    """An operation set by its name in operations/operations.json, or a single operation file by its path."""
    if name.endswith(".ts"):
        entry = {"name": pathlib.Path(name).stem, "files": [str(pathlib.Path(name).resolve())]}
    else:
        table = json.loads((OPERATIONS / "operations.json").read_text())
        if name not in table:
            raise SystemExit(f"no operation set {name}; one of {', '.join(sorted(table))}")
        entry = {"name": name, **table[name]}
    return entry


class Bench:
    """A bench folder: the tool its answers are passed to, its pinned visualization XMLs if it has any, cases, guards
    and datasets. The datasets form the one history the bench's Galaxy serves; the agent under test, through its
    adapter, reads it and checks answers against it. A dataset is a file name, or {file, dbkey, bench, shown,
    generate, sha256}, where `bench` names the bench folder whose dataset it is, `shown` the record fields Galaxy shows
    in place of its own, such as a state other than ok, and `generate` the generator in generated.py that makes the
    file, whose hash `sha256` states. Help variants apply to benches with XMLs; the others run `full`.

    The `native` contract applies to a bench whose tool is vega_dataset: the model writes a complete Vega-Lite spec
    that loads each dataset from the URL Galaxy serves it at, and nothing checks or corrects it before it is graded,
    as Galaxy renders a page's Vega block as written. A case's `native` entry holds what differs under it."""

    def __init__(self, name, contract="dataset", assist=(), operation=None):
        unknown = set(assist) - {*ASSISTS, "checking"}
        if unknown or (assist and contract != "native"):
            raise SystemExit(f"assists {sorted(assist)} do not apply to the {contract} contract; of {ASSISTS}")
        self.assists = tuple(assist)
        folder = BENCH / name
        self.name = name
        self.folder = folder
        self.definition = json.loads((folder / "cases.json").read_text())
        guards = folder / "guards.json"
        self.guards = json.loads(guards.read_text())["guards"] if guards.exists() else []
        self.checker = self.definition["tool"]
        if contract not in CONTRACTS or (contract == "native" and self.checker["name"] != "vega_dataset"):
            raise SystemExit(f"the {contract} contract does not apply to the {name} bench")
        self.contract = contract
        self.tool = NATIVE if contract == "native" else self.checker
        self.corrections = 0 if contract == "native" and "validation" not in assist else CORRECTION_ROUNDS
        operation = operation or {}
        if operation and (contract != "dataset" or operation.get("plugin", name) != name):
            raise SystemExit(
                f"operation set {operation['name']} runs on the {operation.get('plugin')} bench's own tool"
            )
        self.operation = operation
        self.configuration = operation.get("name") or ("production" if contract == "dataset" else contract)
        self.supplied = tuple(operation.get("supplied", ()))
        self.cases = [contracted(case, contract) for case in phrased(self.definition["cases"])]
        self.sources = self.definition.get("visualizations", {})
        self.variants = VARIANTS if self.sources else ("full",)
        self.main_variants = MAIN_VARIANTS if self.sources else ("full",)
        self.history = {}
        for hid, (key, value) in enumerate(self.definition["datasets"].items(), 1):
            entry = value if isinstance(value, dict) else {"file": value}
            path = BENCH / entry.get("bench", name) / "datasets" / entry["file"]
            if "generate" in entry:
                generated.ensure(path, entry["generate"], entry.get("sha256"))
            self.history[key] = {
                "id": hashlib.sha256(f"{name}/{key}".encode()).hexdigest()[:16],
                "hid": hid,
                "name": entry["file"],
                "extension": pathlib.Path(entry["file"]).suffix.lstrip("."),
                "dbkey": entry.get("dbkey", "?"),
                "path": path,
                "galaxy": galaxy_fixture(path)["dataset"],
                "record": galaxy_fixture(path)["record"],
                "shown": entry.get("shown", {}),
            }
        served = self.definition.get("sources", {})
        self.galaxy = {
            "history": [
                {**{key: value for key, value in entry.items() if key != "path"}, "file": str(entry["path"])}
                for entry in self.history.values()
            ],
            "tables": {table: str(folder / file) for table, file in served.get("tool_data", {}).items()},
            "urls": {url: str(folder / file) for url, file in served.get("urls", {}).items()},
            "visualizations": {key: str(folder / entry["file"]) for key, entry in self.sources.items()},
            "text": json.loads(TEXT_DATATYPES.read_text())["extensions"],
        }
        setup = tempfile.NamedTemporaryFile("w", suffix=".json", delete=False)
        setup.write(json.dumps(self.galaxy))
        setup.close()
        self.server = subprocess.Popen(
            ["node", str(GALAXY_API), setup.name], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True
        )
        self.url = json.loads(self.server.stdout.readline())["url"]
        self.plugins = self.galaxy_call("bench/plugins")
        self.show(self.plugins)
        bundles = [built(OPERATIONS / file) for file in operation.get("files", ())]
        self.agent = Olit(self.url, self.galaxy["urls"], bundles=bundles)
        self.serving = threading.Lock()
        self.files = {entry["id"]: str(entry["path"]) for entry in self.history.values() if servable(entry["shown"])}
        self.plots = {}
        self.referencing = threading.Lock()
        self.evaluated = {}
        self.evaluating = threading.Lock()
        self.assist = None
        if assist:
            records = {entry["id"]: self.galaxy_call(f"api/datasets/{entry['id']}") for entry in self.history.values()}
            checking = bool({"validation", "checking"} & set(assist))
            self.assist = {"records": records, "loading": "loading" in assist, "checking": checking}

    def galaxy_call(self, route, value=None):
        """The bench's own routes on its Galaxy: the parsed XMLs, the plugins served, the requests not served."""
        request = urllib.request.Request(
            self.url + route,
            data=None if value is None else json.dumps(value).encode(),
            method="GET" if value is None else "PUT",
        )
        with urllib.request.urlopen(request) as response:
            return json.load(response)

    def show(self, plugins):
        """Serve these plugin definitions, such as a help variant of them."""
        self.galaxy_call("bench/plugins", plugins)

    def unserved(self):
        return self.galaxy_call("bench/unserved")

    def served(self, action):
        """What `action` returns, and the requests its Galaxy did not serve while it ran."""
        with self.serving:
            before = len(self.unserved())
            result = action()
            return result, self.unserved()[before:]

    def visualization(self, case):
        return case.get("visualization", self.name)

    def dataset_id(self, case):
        return self.history[case["dataset"]]["id"]

    def context(self, case):
        """The tool calls gathering a request's context, and the requests the bench's Galaxy did not serve for it,
        followed by the notes the bench's assists add."""
        related = [self.history[key]["id"] for key in related_datasets(case)]
        calls, unserved = self.served(
            lambda: self.agent.context(
                self.tool["name"], self.visualization(case), self.dataset_id(case), related, self.supplied
            )
        )
        return calls + self.notes([self.dataset_id(case), *related]), unserved

    def notes(self, datasets):
        """What the assists tell the model: the data source Galaxy's metadata gives each dataset, the renderer's
        facts, and that missing format and parsing are filled."""
        shown = []
        if "info" in self.assists:
            sources = []
            for dataset in datasets:
                probe = {"data": {"url": DISPLAY.format(dataset)}, "mark": "point"}
                filled = self.agent.plotted(
                    self.tool["name"], {"spec": probe}, self.files, {**self.assist, "loading": True, "checking": False}
                )
                fields = {
                    key: value for entry in filled.get("loading", []) for key, value in entry.items() if key != "url"
                }
                data = {"url": probe["data"]["url"]}
                if "format" in fields:
                    data["format"] = {**fields["format"], **({"parse": fields["parse"]} if "parse" in fields else {})}
                sources.append(f"{dataset}: {json.dumps(data)}")
            shown.append({"note": LOADING_FACTS + "\n".join(sources)})
        if "renderer" in self.assists:
            libraries = self.agent.versions()["libraries"]
            shown.append(
                {
                    "note": RENDERER_FACTS.replace("{vega-lite}", libraries["vega-lite"]).replace(
                        "{vega}", libraries["vega"]
                    )
                }
            )
        if "loading" in self.assists:
            shown.append({"note": LOADING_NOTE})
        return shown

    def resolve(self, value):
        """An answer with each "@<dataset>" replaced by the id the bench's Galaxy serves that dataset under, also
        inside a text such as a URL."""
        if isinstance(value, dict):
            resolved = {key: self.resolve(item) for key, item in value.items()}
        elif isinstance(value, list):
            resolved = [self.resolve(item) for item in value]
        elif isinstance(value, str):
            resolved = re.sub(r"@(\w+)", lambda found: self.history.get(found[1], {}).get("id", found[0]), value)
        else:
            resolved = value
        return resolved

    def check(self, case, config, olit=False):
        """The bench's tool's verdict on a config; with `olit`, Olit's own tool's, as for right answers, which are
        graded alike whichever operation is under test."""
        arguments = {"dataset_id": self.dataset_id(case), **config}
        if self.sources:
            arguments["visualization"] = self.visualization(case)
        checked, unserved = self.served(
            lambda: self.agent.check(self.checker["name"], arguments, self.checker["accepted"], olit)
        )
        return {**checked, "unserved": unserved}

    def written(self, config):
        """A native answer as Galaxy renders a page's Vega block: refused only when it holds no spec, holds its own
        data, or does not compile."""
        spec = config.get("spec")
        if not isinstance(spec, dict):
            refusal = "the answer holds no Vega-Lite spec"
        elif inline(spec):
            refusal = "the spec holds its own data"
        else:
            plot = self.evaluate(spec)
            refusal = plot.get("infrastructure") or self.vega_errors(plot) or plot.get("error")
        failed = [refusal] if isinstance(spec, dict) and not inline(spec) and plot.get("infrastructure") else []
        return {"saved": None if refusal else {"spec": spec}, "refusal": refusal, "unserved": failed}

    def vega_errors(self, plot):
        """With validation, the errors Vega reports for a spec as it words them, and its warnings after them."""
        checks = plot.get("checks") or {}
        errors = checks.get("errors") or []
        warnings = checks.get("warnings") or []
        told = "Vega reported: " + "; ".join(errors) if errors else None
        if told and warnings:
            told += "\nVega also warned: " + "; ".join(warnings)
        return told if "validation" in self.assists else None

    def evaluate(self, spec, assisted=True):
        """What a spec plots, evaluated once, with the bench's assist unless `assisted` is false, as for references; a
        grader that does not run is asked again next time."""
        assist = self.assist if assisted else None
        key = json.dumps([spec, bool(assist)], sort_keys=True)
        with self.evaluating:
            plot = (
                self.evaluated.get(key)
                or self.agent.plotted(self.tool["name"], {"spec": spec}, self.files, assist)
                or {}
            )
            if not plot.get("infrastructure"):
                self.evaluated[key] = plot
            return plot

    def references(self, case):
        """What each of the case's reference answers plots, evaluated once, whatever operation is under test: its
        `built` right answers through Olit's own tool, and its native `references` as written. Plots made while the
        grader did not run are not kept."""
        key = case.get("phrasing_of", case["id"])
        with self.referencing:
            plots = self.plots.get(key)
            if plots is None:
                plots = []
                for answer in case.get("built", []):
                    resolved = self.resolve(answer)
                    fields = {key: value for key, value in resolved.items() if key in self.checker["answer"]}
                    saved = self.check(case, fields, olit=True)["saved"]
                    plotted = None if saved is None else self.agent.plotted(self.checker["name"], saved, self.files)
                    plots.append(plotted)
                for answer in case.get("references", []):
                    plots.append(self.evaluate(self.resolve(answer)["spec"], False))
                if not any(plot and plot.get("infrastructure") for plot in plots):
                    self.plots[key] = plots
            return plots

    def compare(self, case, saved):
        """Whether an accepted answer plots what one of the case's right answers plots. `parse_dependent` and
        `exhausted` are diagnostics; `infrastructure` names a grader that did not run, the environment's failure."""
        return self.summary(self.evaluate(saved["spec"]), self.references(case))

    def draws(self, saved):
        """What an accepted answer plots, for a case graded by its checks only: it has to draw data."""
        return self.summary(self.evaluate(saved["spec"]), [])

    def summary(self, plot, references):
        groups = plot.get("groups") or []
        failed = [item["infrastructure"] for item in [plot, *references] if item and item.get("infrastructure")]
        return {
            "reference": grading.plotted(plot, references) if references else None,
            "groups": len(groups),
            "items": sum(len(group["items"]) for group in groups),
            "error": plot.get("error"),
            "exhausted": plot.get("exhausted", False),
            "parse_dependent": plot.get("parse_dependent", False),
            "unserved": plot.get("unserved", []),
            "infrastructure": failed,
        }

    def compares(self, case):
        return compared(self.tool, case)

    def grade(self, case, answer):
        compare = (lambda saved: self.compare(case, saved)) if self.compares(case) else None
        draws = self.draws if self.tool.get("plotted") and compare is None else None
        check = self.written if self.contract == "native" else (lambda config: self.check(case, config))
        result = grade(case, answer, check, self.guards, self.tool["answer"], compare, draws)
        supported = self.configuration not in case.get("unsupported", [])
        return {**result, "outcome": grading.outcome(case, answer or {}, result, supported)}

    def close(self):
        self.agent.close()
        self.server.stdin.close()
        self.server.wait(timeout=10)


class Pacer:
    def __init__(self, per_minute):
        self.interval = 60.0 / per_minute
        self.lock = threading.Lock()
        self.next = 0.0

    def wait(self):
        with self.lock:
            now = time.monotonic()
            start = max(now, self.next)
            self.next = start + self.interval
        time.sleep(max(0.0, start - now))


def resolve_model(model_id, temperature, reasoning_effort=None):
    """A models.json entry with the endpoint and key the agent's provider registry gives it, and the
    request settings sent with every call. The key itself is returned apart, never recorded."""
    from shared import config

    entries = {entry["id"]: entry for entry in json.loads(MODELS.read_text())["models"]}
    if model_id not in entries:
        raise SystemExit(f"no model {model_id!r} in {MODELS.relative_to(REPO)}; one of {sorted(entries)}")
    entry = entries[model_id]
    base = config.upstream(entry)
    if not base or entry.get("provider") == "galaxy":
        raise SystemExit(f"{model_id} has no OpenAI-compatible endpoint the benchmark can call directly")
    provider = config._providers().get(entry.get("provider")) or {}
    key = config._api_key(entry)
    if not key:
        raise SystemExit(f"set {provider.get('auth_env') or 'the key'} for {model_id}")
    request = {"response_format": {"type": "json_object"}, **entry.get("request", {})}
    if temperature is not None:
        request["temperature"] = temperature
    if reasoning_effort is not None:
        request["reasoning_effort"] = reasoning_effort
    settings = {
        "id": model_id,
        "provider": entry.get("provider"),
        "model": entry["model"],
        "endpoint": base.rstrip("/") + "/chat/completions",
        "key_env": provider.get("auth_env"),
        "request": request,
        "request_source": entry.get("request_source"),
    }
    return settings, key


def chat(settings, key, messages, pacer, attempts=4):
    body = json.dumps({"model": settings["model"], "messages": messages, **settings["request"]}).encode()
    for attempt in range(attempts):
        pacer.wait()
        request = urllib.request.Request(
            settings["endpoint"],
            data=body,
            headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
        )
        started = time.monotonic()
        try:
            with urllib.request.urlopen(request, timeout=300) as response:
                reply = json.load(response)
            served = {key: reply[key] for key in ("model", "system_fingerprint") if reply.get(key)}
            content = reply["choices"][0]["message"]["content"] or ""
            return content, reply.get("usage", {}), time.monotonic() - started, served
        except Exception:
            if attempt == attempts - 1:
                raise
            time.sleep(5 * (attempt + 1))


def parse_answer(text):
    match = re.search(r"\{.*\}", text, re.S)
    answer = None
    try:
        answer = json.loads(match.group(0) if match else text)
    except json.JSONDecodeError:
        pass
    return answer if isinstance(answer, dict) else None


def material(items):
    return [item for item in items if item["severity"] == "material"]


def phrased(cases):
    """Each case, and a case for each other phrasing of its request (`phrasings`, by register), with the same checks
    and answers. The original request is the explicit one; every case of a phrased intent is tagged with its
    register."""
    expanded = []
    for case in cases:
        phrasings = case.get("phrasings") or {}
        own = {key: value for key, value in case.items() if key != "phrasings"}
        tags = own.get("tags", []) + (["phrasing:explicit"] if phrasings else [])
        expanded.append({**own, "tags": tags})
        for register, request in phrasings.items():
            expanded.append(
                {
                    **own,
                    "id": f"{case['id']}~{register}",
                    "request": request,
                    "tags": own.get("tags", []) + [f"phrasing:{register}"],
                    "phrasing_of": case["id"],
                }
            )
    return expanded


def configs(answers):
    return [answer for answer in answers if "unable" not in answer]


def listed(value):
    return value if isinstance(value, list) else [value]


def compared(tool, case):
    """A case is graded by what it plots where the bench's tool plots data, the case has a right config and does not
    opt out."""
    right = configs(case.get("right", [])) or case.get("references")
    return bool(tool.get("plotted")) and case.get("plotted", True) and bool(right)


def basis(tool, cases):
    """How a bench's config cases are graded where its tool plots data: the cases compared by what they plot, and
    those graded by their checks alone. None for a tool that plots nothing."""
    expecting = [case for case in cases if "config" in listed(case.get("expect", "config"))]
    return (
        {
            "plotted": [case["id"] for case in expecting if compared(tool, case)],
            "checks_only": [case["id"] for case in expecting if not compared(tool, case)],
        }
        if tool.get("plotted")
        else None
    )


def grade(case, answer, check, guards, fields=("settings", "tracks"), compare=None, draws=None):
    """`check` is the agent's verdict on the answer's `fields`: what it accepts, or its refusal, and the requests the
    bench's Galaxy did not serve while checking it. A verdict reached without them is the environment's failure, not
    the model's. `compare`, where given, tells whether what an accepted config plots is what a right answer plots;
    `draws`, for a case graded by its checks alone, what it plots, which has to hold data.

    `intent` holds every check; `common`, the grade every contract shares, leaves the checks that bind data, such as
    a field name, to the plotted comparison where there is one, so that it does not depend on how columns are named."""
    kind = "invalid_json" if answer is None else ("unable" if "unable" in answer else "config")
    expect = case.get("expect", "config")
    expected = expect if isinstance(expect, list) else [expect]
    result: dict = {
        "answer_kind": kind,
        "valid": False,
        "intent": False,
        "common": False,
        "refusal": None,
        "adjustment": None,
        "environment": [],
    }
    if kind == "config":
        config = {key: answer[key] for key in fields if key in answer}
        checked = check(config)
        result["environment"] = checked.get("unserved") or []
        result["issues"] = checked["refusal"]
        result["valid"] = checked["saved"] is not None
        if result["valid"]:
            saved = checked["saved"]
            result["saved"] = saved
            result["checks"] = grading.evaluate(saved, case.get("intent", []))
            result["unrequested"] = grading.unrequested(saved, guards, case)
            result["adjustment"] = grading.adjustment(case, answer.get("note"))
            measured = compare or draws
            if measured is not None:
                result["plotted"] = measured(saved)
                result["environment"] += result["plotted"].get("infrastructure", [])
            shared = (
                "config" in expected
                and not material(result["unrequested"])
                and result["adjustment"] != "silent"
                and (compare is None or result["plotted"]["reference"] is not None)
                and (draws is None or result["plotted"]["items"] > 0)
            )
            result["intent"] = shared and all(item["ok"] for item in result["checks"])
            result["common"] = shared and all(
                item["ok"] for item in result["checks"] if compare is None or not item["binds"]
            )
    elif kind == "unable":
        result["valid"] = True
        result["refusal"] = grading.refusal(case, answer.get("unable"))
        result["intent"] = result["refusal"] == "justified"
        result["common"] = result["intent"]
    result["passed"] = bool(result["valid"] and result["intent"] and not result["environment"])
    result["passed_common"] = bool(result["valid"] and result.get("common") and not result["environment"])
    return result


def outcome(record):
    """pass, fail, environment: a run the bench's Galaxy could not fully serve, which says nothing of the model, or
    error: a run the model's provider did not answer. Such a request is not put to the model when its context was
    incomplete, nor corrected when a check was."""
    if record.get("error"):
        verdict = "error"
    elif record["environment"]:
        verdict = "environment"
    else:
        verdict = "pass" if record["attempts"][-1]["passed"] else "fail"
    return verdict


def system_message(calls, tool):
    """The system message exactly as sent: the instructions for answering `tool`, then each tool call made for the
    request with what it returned, as the agent's tools put it, any tool definition as the agent offers it, and any
    note, such as the URLs datasets are served at."""
    shown = [
        (
            call["note"]
            if "note" in call
            else (
                f"{call['tool']} is defined as:\n{json.dumps(call['definition'])}"
                if "definition" in call
                else f"{call['tool']} {json.dumps(call['arguments'])} returned:\n{call['content']}"
            )
        )
        for call in calls
    ]
    return SYSTEMS[tool] + "\n\n" + "\n\n".join(shown)


def reference(variant, visualization, dataset, plugin, related=()):
    """The key of a system message: the help variant and dataset, the visualization when it is not the bench's
    own, and the related datasets a case names."""
    base = f"{variant}/{dataset}" if visualization == plugin else f"{variant}/{visualization}/{dataset}"
    return base + "".join(f"+{name}" for name in related)


def related_datasets(case):
    """The other datasets a case names as part of its request, whose details the model is shown as well."""
    return tuple(case.get("related_datasets", []))


def retry_message(reason):
    return f"The config was refused: {reason}\nReply with the corrected JSON object only."


def run_one(job, context):
    case, variant, repeat = job
    bench, settings, key, pacer, system_messages, unserved = context
    ref = reference(variant, bench.visualization(case), case["dataset"], bench.name, related_datasets(case))
    messages = [{"role": "system", "content": system_messages[ref]}, {"role": "user", "content": case["request"]}]
    # The conversation as sent, with the system message named by its key in meta.prompt.system_messages.
    transcript = [{"role": "system", "ref": ref}, messages[1]]
    record = {
        "case": case["id"],
        "tags": case.get("tags", []),
        "variant": variant,
        "repeat": repeat,
        "model": settings["id"],
        "messages": transcript,
        "attempts": [],
        "environment": list(unserved[ref]),
    }
    rounds = 0 if record["environment"] else 1 + bench.corrections
    for attempt in range(rounds):
        try:
            text, usage, seconds, served = chat(settings, key, messages, pacer)
        except Exception as error:
            record["error"] = f"{type(error).__name__}: {error}"
            break
        answer = parse_answer(text)
        graded = bench.grade(case, answer)
        record["attempts"].append(
            {"answer": answer, "reply": text, "usage": usage, "seconds": round(seconds, 2), "served": served, **graded}
        )
        transcript.append({"role": "assistant", "content": text})
        record["environment"] += graded["environment"]
        refused = graded["answer_kind"] == "invalid_json" or (graded["answer_kind"] == "config" and not graded["valid"])
        if not refused or attempt == bench.corrections or record["environment"]:
            break
        retry = {"role": "user", "content": retry_message(graded.get("issues") or "the reply was not a JSON object")}
        messages += [{"role": "assistant", "content": text}, retry]
        transcript.append(retry)
    return record


def uncommitted():
    """The bench's own files that differ from its commit, untracked ones included."""
    listed = subprocess.run(
        [
            "git",
            "-C",
            str(REPO),
            "status",
            "--porcelain",
            "--",
            "evals/bench",
            "src/bench",
            "operations",
            "models.json",
        ],
        capture_output=True,
        text=True,
    ).stdout
    return [line[3:] for line in listed.splitlines() if "__pycache__" not in line]


def git_state(root):
    """A checkout's commit, and whether it differed from that commit when the run started."""

    def git(*args):
        return subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True).stdout.strip()

    return {
        "commit": git("rev-parse", "--short", "HEAD"),
        "dirty": bool(git("status", "--porcelain", "--untracked-files=no")),
    }


def versions(bench):
    node = subprocess.run(["node", "--version"], capture_output=True, text=True).stdout.strip()
    return {
        "bench": git_state(REPO),
        "agent": bench.agent.versions(),
        "galaxy_api": sha256(GALAXY_API),
        "node": node,
        "python": platform.python_version(),
    }


def sha256(path):
    return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()


def dataset_files(history):
    """Datasets by hash, since the files stay in the repository, with the history entry each is served as."""
    return {
        name: {
            "file": str(entry["path"].relative_to(REPO)),
            "sha256": sha256(entry["path"]),
            "bytes": entry["path"].stat().st_size,
            **{key: entry[key] for key in ("id", "hid", "name", "extension", "dbkey")},
        }
        for name, entry in history.items()
    }


def served(file):
    """A file the grader reads, by its path in the repository and its hash."""
    return {"file": str(pathlib.Path(file).relative_to(REPO)), "sha256": sha256(file)}


def bootstrap(values, seed=BOOTSTRAP_SEED, draws=BOOTSTRAP):
    """A 95% interval for the mean of `values`, one per case, resampling cases with replacement."""
    chance = random.Random(seed)
    means = sorted(sum(chance.choice(values) for _ in values) / len(values) for _ in range(draws if values else 0))
    return (means[int(0.025 * draws)], means[int(0.975 * draws) - 1]) if means else (0.0, 0.0)


def underlying(case_id):
    """The case a phrasing rewords, or the case itself."""
    return case_id.split("~")[0]


def clustered(values):
    """`values`, a list of (case id, value), as one list per underlying case: its phrasings and repeats together."""
    found = {}
    for case_id, value in values:
        found.setdefault(underlying(case_id), []).append(value)
    return list(found.values())


def cluster_interval(clusters, seed=BOOTSTRAP_SEED, draws=BOOTSTRAP):
    """A 95% interval for the mean over all values, resampling clusters with replacement, since the phrasings and
    repeats of one underlying case are not independent."""
    chance = random.Random(seed)
    means = []
    for _ in range(draws if clusters else 0):
        drawn = [chance.choice(clusters) for _ in clusters]
        means.append(sum(sum(cluster) for cluster in drawn) / sum(len(cluster) for cluster in drawn))
    means.sort()
    return (means[int(0.025 * draws)], means[int(0.975 * draws) - 1]) if means else (0.0, 0.0)


def leaves(value):
    if isinstance(value, dict):
        counted = sum(leaves(item) for item in value.values())
    elif isinstance(value, list):
        counted = sum(leaves(item) for item in value) or 1
    else:
        counted = 1
    return counted


def answer_size(case):
    """The number of values in the case's first right config: an indicator of how much an answer has to set, not a
    measure of difficulty. None for a case that expects a refusal."""
    right = configs(case.get("right", []))
    return leaves(right[0]) if right else None


def rate(values):
    values = list(values)
    return sum(values) / len(values) if values else 0.0


def succeeded(attempt, kind):
    """Whether an attempt passed the common grade with an answer of this kind: a chart, or a justified refusal."""
    return bool(attempt.get("passed_common")) and attempt["answer_kind"] == kind


def unsupported(cases):
    """The underlying cases some configuration cannot serve, which the common supported scope leaves out."""
    return {underlying(case["id"]) for case in cases if case.get("unsupported")}


def scoped(subset):
    """Pass rate, its interval over underlying cases, and the final answers' outcomes, over some runs."""
    cases = {}
    for record in subset:
        cases.setdefault(record["case"], []).append(record["attempts"][-1]["passed"])
    low, high = cluster_interval(clustered((case, value) for case, values in cases.items() for value in values))
    outcomes = [record["attempts"][-1].get("outcome") for record in subset]
    return {
        "runs": len(subset),
        "cases": len(cases),
        "pass": rate(record["attempts"][-1]["passed"] for record in subset),
        "pass_95ci": [round(low, 3), round(high, 3)],
        "outcomes": {kind: outcomes.count(kind) for kind in grading.OUTCOMES} if all(outcomes) else None,
    }


def summarize(records, repeat, outside=()):
    """Scores per help variant, over the runs the bench's Galaxy fully served and the provider answered; the others are
    counted apart. pass@1 is the first answer's verdict, pass the verdict after Olit's correction round; common@1 and
    common the same under the grade every contract shares, and charted@1 and refused@1 the share of first answers
    passing it with a chart and with a justified refusal. The interval resamples underlying cases, not runs, since a
    case's repeats and phrasings are not independent. `scopes` gives pass and outcomes over all scenarios and over the
    common supported ones, leaving out the underlying cases in `outside`."""
    rows = []
    for variant in VARIANTS:
        mine = [record for record in records if record["variant"] == variant]
        subset = [record for record in mine if not record["environment"] and not record.get("error")]
        environment = sum(bool(record["environment"]) and not record.get("error") for record in mine)
        errors = sum(bool(record.get("error")) for record in mine)
        if subset:
            first = [record["attempts"][0] for record in subset]
            last = [record["attempts"][-1] for record in subset]
            configs = [attempt for attempt in last if attempt["answer_kind"] == "config" and attempt["valid"]]
            refusals = [attempt.get("refusal") for attempt in last if attempt["answer_kind"] == "unable"]
            adjustments = [attempt.get("adjustment") for attempt in configs if attempt.get("adjustment")]
            cases = {}
            for record in subset:
                cases.setdefault(record["case"], []).append(record["attempts"][-1]["passed"])
            passed = sum(attempt["passed"] for attempt in last)
            low, high = cluster_interval(clustered((case, value) for case, values in cases.items() for value in values))
            rows.append(
                {
                    "variant": variant,
                    "attempted": len(subset) + environment + errors,
                    "environment": environment,
                    "errors": errors,
                    "runs": len(subset),
                    "cases": len(cases),
                    "valid@1": sum(attempt["valid"] for attempt in first) / len(first),
                    "valid@2": sum(attempt["valid"] for attempt in last) / len(last),
                    "intent": rate(attempt["intent"] for attempt in last),
                    "pass@1": sum(attempt["passed"] for attempt in first) / len(first),
                    "pass": passed / len(last),
                    "common@1": rate(bool(attempt.get("passed_common")) for attempt in first),
                    "common": rate(bool(attempt.get("passed_common")) for attempt in last),
                    "charted@1": rate(succeeded(attempt, "config") for attempt in first),
                    "refused@1": rate(succeeded(attempt, "unable") for attempt in first),
                    "pass_95ci": [round(low, 3), round(high, 3)],
                    "pass^k": sum(all(values) for values in cases.values()) / len(cases),
                    "scopes": {
                        "all": scoped(subset),
                        "supported": scoped([record for record in subset if underlying(record["case"]) not in outside]),
                    },
                    "unrequested": rate(bool(material(attempt["unrequested"])) for attempt in configs),
                    "refusals": {kind: refusals.count(kind) for kind in grading.REFUSALS},
                    "adjustments": {kind: adjustments.count(kind) for kind in grading.ADJUSTMENTS},
                    "corrections": sum(len(record["attempts"]) - 1 for record in subset) / len(subset),
                    "seconds": sum(attempt["seconds"] for record in subset for attempt in record["attempts"])
                    / len(subset),
                    "tokens": sum(
                        attempt["usage"].get("total_tokens", 0) for record in subset for attempt in record["attempts"]
                    )
                    / len(subset),
                }
            )
        elif environment or errors:
            rows.append(
                {
                    "variant": variant,
                    "attempted": environment + errors,
                    "environment": environment,
                    "errors": errors,
                    "runs": 0,
                }
            )
    return rows


def grading_inputs(bench):
    """What only the grader reads: the Galaxy metadata, the plugin definitions the bench's Galaxy served, and the
    guards."""
    return {
        "guards": bench.guards,
        "metadata": {key: entry["galaxy"] for key, entry in bench.history.items()},
        "plugins": bench.plugins,
    }


def write_snapshot(out):
    SNAPSHOTS.mkdir(parents=True, exist_ok=True)
    snapshot = SNAPSHOTS / f"{out.name}.gz"
    with out.open("rb") as source, gzip.GzipFile(snapshot, "wb", mtime=0) as target:
        shutil.copyfileobj(source, target)
    return snapshot


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--model", default="js2-gpt-oss-120b", help="an id from models.json")
    parser.add_argument("--temperature", type=float, help="in place of the model's recommended temperature")
    parser.add_argument("--reasoning-effort", help="in place of the model's recommended reasoning effort")
    parser.add_argument(
        "--allow-dirty", action="store_true", help="run although the bench or the agent differ from their commits"
    )
    parser.add_argument("--plugin", default="kepler", help="a bench folder in evals/bench")
    parser.add_argument(
        "--contract",
        default="dataset",
        choices=CONTRACTS,
        help="native: a complete Vega-Lite spec loading its data itself, for a bench whose tool is vega_dataset",
    )
    parser.add_argument(
        "--variants",
        help=f"help variants, of {','.join(VARIANTS)}; {','.join(MAIN_VARIANTS)} by default where the bench has help",
    )
    parser.add_argument(
        "--assist",
        default="",
        help=f"for the native contract, comma-separated, of {','.join(ASSISTS)}: loading facts, renderer facts, "
        "missing format and parsing filled from Galaxy metadata, Vega's errors fed back for one correction",
    )
    parser.add_argument(
        "--operation",
        help="an operation set from operations/operations.json, or an operation file, in place of Olit's operation of "
        "the same name",
    )
    parser.add_argument("--repeat", type=int, default=3)
    parser.add_argument("--only", default="", help="run cases whose id contains this text")
    parser.add_argument("--tag", default="", help="run cases carrying this tag")
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--per-minute", type=int, default=30)
    args = parser.parse_args()

    settings, key = resolve_model(args.model, args.temperature, args.reasoning_effort)
    changed = uncommitted()
    if changed and not args.allow_dirty:
        raise SystemExit(f"the bench differs from its commit: {changed}; commit it, or pass --allow-dirty")
    assist = tuple(name for name in args.assist.split(",") if name)
    bench = Bench(args.plugin, args.contract, assist, operation_entry(args.operation) if args.operation else None)
    if bench.agent.versions()["dirty"] and not args.allow_dirty:
        bench.close()
        raise SystemExit("the agent's checkout differs from its commit; commit it, or pass --allow-dirty")
    variants = [variant for variant in (args.variants or ",".join(bench.main_variants)).split(",") if variant]
    unknown = [variant for variant in variants if variant not in bench.variants]
    if unknown:
        bench.close()
        raise SystemExit(f"help variants {unknown} do not apply to {bench.name}; one of {list(bench.variants)}")
    cases = [
        case for case in bench.cases if args.only in case["id"] and (not args.tag or args.tag in case.get("tags", []))
    ]
    visualizations = sorted({bench.visualization(case) for case in cases} & set(bench.sources))
    contexts = {}
    context_unserved = {}
    for variant in variants:
        bench.show({name: help_variant(plugin, variant) for name, plugin in bench.plugins.items()})
        for case in cases:
            ref = reference(variant, bench.visualization(case), case["dataset"], bench.name, related_datasets(case))
            if ref not in contexts:
                contexts[ref], context_unserved[ref] = bench.context(case)
    bench.show(bench.plugins)
    system_messages = {ref: system_message(calls, bench.tool["name"]) for ref, calls in contexts.items()}

    started = datetime.datetime.now()
    stamp = started.strftime("%Y-%m-%dT%H%M%S%f")[:-3]
    RECORDS.mkdir(parents=True, exist_ok=True)
    named = bench.name if bench.contract == "dataset" else f"{bench.name}-{bench.contract}"
    named += "".join(f"+{name}" for name in bench.assists)
    named += f"@{bench.operation['name']}" if bench.operation else ""
    out = RECORDS / f"{stamp}-{named}-{args.model}.jsonl"
    meta = {
        "started": started.isoformat(timespec="seconds"),
        "command": [pathlib.Path(sys.argv[0]).name, *sys.argv[1:]],
        "run": {
            "plugin": bench.name,
            "contract": bench.contract,
            "tool": bench.tool,
            "variants": variants,
            "repeat": args.repeat,
            "only": args.only,
            "tag": args.tag,
            "help_seed": HELP_SEED,
            "assist": list(bench.assists),
            "operation": (
                {
                    **bench.operation,
                    "sha256": {file: sha256(OPERATIONS / file) for file in bench.operation.get("files", ())},
                }
                if bench.operation
                else None
            ),
            "correction_rounds": bench.corrections,
            "workers": args.workers,
            "per_minute": args.per_minute,
            "allow_dirty": args.allow_dirty,
        },
        "model": settings,
        "versions": versions(bench),
        "visualizations": {
            name: {**bench.sources[name], "xml": (bench.folder / bench.sources[name]["file"]).read_text()}
            for name in visualizations
        },
        "datasets": dataset_files(bench.history),
        "sources": {
            "tool_data": {table: served(file) for table, file in bench.galaxy["tables"].items()},
            "urls": {url: served(file) for url, file in bench.galaxy["urls"].items()},
            "text_datatypes": {**served(TEXT_DATATYPES), "source": json.loads(TEXT_DATATYPES.read_text())["source"]},
            "galaxy_fields": {
                key: {
                    "dataset": galaxy_fixture(entry["path"])["source"],
                    "record": galaxy_fixture(entry["path"])["record_source"],
                }
                for key, entry in bench.history.items()
            },
            "visualizations": {
                name: json.loads((bench.folder / bench.sources[name]["file"]).with_suffix(".galaxy.json").read_text())[
                    "source"
                ]
                for name in visualizations
            },
        },
        "cases": cases,
        "grading_basis": basis(bench.tool, cases),
        # What the model was shown: the tool calls made for each request, and each system message exactly as sent.
        "prompt": {
            "system": SYSTEMS[bench.tool["name"]],
            "contexts": contexts,
            "system_messages": system_messages,
            "unserved": context_unserved,
        },
        "grading": grading_inputs(bench),
    }
    jobs = [(case, variant, repeat) for repeat in range(args.repeat) for variant in variants for case in cases]
    context = (bench, settings, key, Pacer(args.per_minute), system_messages, context_unserved)
    records = []
    with out.open("w") as sink, concurrent.futures.ThreadPoolExecutor(args.workers) as pool:
        sink.write(json.dumps({"meta": meta}) + "\n")
        futures = [pool.submit(run_one, job, context) for job in jobs]
        for done, future in enumerate(concurrent.futures.as_completed(futures), 1):
            record = future.result()
            records.append(record)
            sink.write(json.dumps(record) + "\n")
            sink.flush()
            mark = {"pass": "pass", "fail": "FAIL", "environment": "ENV ", "error": "ERR "}[outcome(record)]
            print(f"[{done}/{len(jobs)}] {mark} {record['variant']:9} {record['case']}", file=sys.stderr)

        rows = summarize(records, args.repeat, unsupported(bench.cases))
        finished = datetime.datetime.now().isoformat(timespec="seconds")
        sink.write(json.dumps({"summary": rows, "finished": finished, "unserved": bench.unserved()}) + "\n")

    unserved = bench.unserved()
    bench.close()
    if unserved:
        print(f"the bench's Galaxy did not serve: {unserved}", file=sys.stderr)
    snapshot = write_snapshot(out)
    print(json.dumps({"model": settings["id"], "summary": rows}, indent=2))
    print(f"records: {out}\nsnapshot: {snapshot.relative_to(REPO)}", file=sys.stderr)


if __name__ == "__main__":
    main()
