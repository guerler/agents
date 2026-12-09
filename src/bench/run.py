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

from bench import grading
from bench.olit.adapter import Olit

HERE = pathlib.Path(__file__).resolve().parent
REPO = HERE.parents[1]
BENCH = REPO / "evals" / "bench"
TEXT_DATATYPES = BENCH / "galaxy_text_datatypes.json"
MODELS = REPO / "models.json"
RECORDS = REPO / "records" / "bench"
SNAPSHOTS = REPO / "artifacts" / "bench"
GALAXY_API = HERE / "galaxy_api.mjs"
VARIANTS = ("full", "first", "none", "shuffled")
MAIN_VARIANTS = ("full", "none")
BOOTSTRAP = 2000
BOOTSTRAP_SEED = 0
HELP_SEED = 0
CORRECTION_ROUNDS = 1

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


class Bench:
    """A bench folder: the tool its answers are passed to, its pinned visualization XMLs if it has any, cases, guards
    and datasets. The datasets form the one history the bench's Galaxy serves; the agent under test, through its
    adapter, reads it and checks answers against it. A dataset is a file name, or {file, dbkey, bench}, where `bench`
    names the bench folder whose dataset it is. Help variants apply to benches with XMLs; the others run `full`."""

    def __init__(self, name):
        folder = BENCH / name
        self.name = name
        self.folder = folder
        self.definition = json.loads((folder / "cases.json").read_text())
        guards = folder / "guards.json"
        self.guards = json.loads(guards.read_text())["guards"] if guards.exists() else []
        self.cases = phrased(self.definition["cases"])
        self.tool = self.definition["tool"]
        self.sources = self.definition.get("visualizations", {})
        self.variants = VARIANTS if self.sources else ("full",)
        self.main_variants = MAIN_VARIANTS if self.sources else ("full",)
        self.history = {}
        for hid, (key, value) in enumerate(self.definition["datasets"].items(), 1):
            entry = value if isinstance(value, dict) else {"file": value}
            path = BENCH / entry.get("bench", name) / "datasets" / entry["file"]
            self.history[key] = {
                "id": hashlib.sha256(f"{name}/{key}".encode()).hexdigest()[:16],
                "hid": hid,
                "name": entry["file"],
                "extension": pathlib.Path(entry["file"]).suffix.lstrip("."),
                "dbkey": entry.get("dbkey", "?"),
                "path": path,
                "galaxy": galaxy_fixture(path)["dataset"],
                "record": galaxy_fixture(path)["record"],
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
        self.agent = Olit(self.url, self.galaxy["urls"])
        self.serving = threading.Lock()
        self.files = {f"/api/datasets/{entry['id']}/display": str(entry["path"]) for entry in self.history.values()}
        self.plots = {}
        self.referencing = threading.Lock()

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
        """The tool calls gathering a request's context, and the requests the bench's Galaxy did not serve for it."""
        related = [self.history[key]["id"] for key in related_datasets(case)]
        return self.served(
            lambda: self.agent.context(self.tool["name"], self.visualization(case), self.dataset_id(case), related)
        )

    def resolve(self, value):
        """An answer with each "@<dataset>" replaced by the id the bench's Galaxy serves that dataset under."""
        if isinstance(value, dict):
            resolved = {key: self.resolve(item) for key, item in value.items()}
        elif isinstance(value, list):
            resolved = [self.resolve(item) for item in value]
        elif isinstance(value, str) and value.startswith("@"):
            resolved = self.history[value[1:]]["id"]
        else:
            resolved = value
        return resolved

    def check(self, case, config):
        arguments = {"dataset_id": self.dataset_id(case), **config}
        if self.sources:
            arguments["visualization"] = self.visualization(case)
        checked, unserved = self.served(lambda: self.agent.check(self.tool["name"], arguments, self.tool["accepted"]))
        return {**checked, "unserved": unserved}

    def references(self, case):
        """What each of the case's right answers plots, evaluated once."""
        key = case.get("phrasing_of", case["id"])
        with self.referencing:
            if key not in self.plots:
                plots = []
                for answer in configs(case.get("right", [])):
                    fields = {key: value for key, value in self.resolve(answer).items() if key in self.tool["answer"]}
                    saved = self.check(case, fields)["saved"]
                    plots.append(None if saved is None else self.agent.plotted(self.tool["name"], saved, self.files))
                self.plots[key] = plots
            return self.plots[key]

    def compare(self, case, saved):
        """Whether an accepted answer plots what one of the case's right answers plots."""
        plot = self.agent.plotted(self.tool["name"], saved, self.files) or {}
        groups = plot.get("groups") or []
        return {
            "reference": grading.plotted(plot, self.references(case)),
            "groups": len(groups),
            "items": sum(len(group["items"]) for group in groups),
            "error": plot.get("error"),
        }

    def compares(self, case):
        return compared(self.tool, case)

    def grade(self, case, answer):
        compare = (lambda saved: self.compare(case, saved)) if self.compares(case) else None
        return grade(case, answer, lambda config: self.check(case, config), self.guards, self.tool["answer"], compare)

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
    return bool(tool.get("plotted")) and case.get("plotted", True) and bool(configs(case.get("right", [])))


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


def grade(case, answer, check, guards, fields=("settings", "tracks"), compare=None):
    """`check` is the agent's verdict on the answer's `fields`: what it accepts, or its refusal, and the requests the
    bench's Galaxy did not serve while checking it. A verdict reached without them is the environment's failure, not
    the model's. `compare`, where given, tells whether what an accepted config plots is what a right answer plots."""
    kind = "invalid_json" if answer is None else ("unable" if "unable" in answer else "config")
    expect = case.get("expect", "config")
    expected = expect if isinstance(expect, list) else [expect]
    result: dict = {
        "answer_kind": kind,
        "valid": False,
        "intent": False,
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
            if compare is not None:
                result["plotted"] = compare(saved)
            result["intent"] = (
                "config" in expected
                and all(item["ok"] for item in result["checks"])
                and not material(result["unrequested"])
                and result["adjustment"] != "silent"
                and (compare is None or result["plotted"]["reference"] is not None)
            )
    elif kind == "unable":
        result["valid"] = True
        result["refusal"] = grading.refusal(case, answer.get("unable"))
        result["intent"] = result["refusal"] == "justified"
    result["passed"] = bool(result["valid"] and result["intent"] and not result["environment"])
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
    request with what it returned, as the agent's tools put it, and any tool definition as the agent offers it."""
    shown = [
        (
            f"{call['tool']} is defined as:\n{json.dumps(call['definition'])}"
            if "definition" in call
            else f"{call['tool']} {json.dumps(call['arguments'])} returned:\n{call['content']}"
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
    rounds = 0 if record["environment"] else 1 + CORRECTION_ROUNDS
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
        if not refused or attempt == CORRECTION_ROUNDS or record["environment"]:
            break
        retry = {"role": "user", "content": retry_message(graded.get("issues") or "the reply was not a JSON object")}
        messages += [{"role": "assistant", "content": text}, retry]
        transcript.append(retry)
    return record


def uncommitted():
    """The bench's own files that differ from its commit, untracked ones included."""
    listed = subprocess.run(
        ["git", "-C", str(REPO), "status", "--porcelain", "--", "evals/bench", "src/bench", "models.json"],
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


def cluster_interval(cases):
    """The pass rate's interval with a case's repeats as one unit: each case contributes its share of passed runs."""
    return bootstrap([sum(results) / len(results) for results in cases])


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


def summarize(records, repeat):
    """Scores per help variant, over the runs the bench's Galaxy fully served and the provider answered; the others are
    counted apart. pass@1 is the first answer's verdict, pass the verdict after Olit's correction round. The interval
    resamples cases, not runs, since a case's repeats are not independent."""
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
            low, high = cluster_interval(list(cases.values()))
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
                    "pass_95ci": [round(low, 3), round(high, 3)],
                    "pass^k": sum(all(values) for values in cases.values()) / len(cases),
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
        "--variants",
        help=f"help variants, of {','.join(VARIANTS)}; {','.join(MAIN_VARIANTS)} by default where the bench has help",
    )
    parser.add_argument("--repeat", type=int, default=3)
    parser.add_argument("--only", default="", help="run cases whose id contains this text")
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--per-minute", type=int, default=30)
    args = parser.parse_args()

    settings, key = resolve_model(args.model, args.temperature, args.reasoning_effort)
    changed = uncommitted()
    if changed and not args.allow_dirty:
        raise SystemExit(f"the bench differs from its commit: {changed}; commit it, or pass --allow-dirty")
    bench = Bench(args.plugin)
    if bench.agent.versions()["dirty"] and not args.allow_dirty:
        bench.close()
        raise SystemExit("the agent's checkout differs from its commit; commit it, or pass --allow-dirty")
    variants = [variant for variant in (args.variants or ",".join(bench.main_variants)).split(",") if variant]
    unknown = [variant for variant in variants if variant not in bench.variants]
    if unknown:
        bench.close()
        raise SystemExit(f"help variants {unknown} do not apply to {bench.name}; one of {list(bench.variants)}")
    cases = [case for case in bench.cases if args.only in case["id"]]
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
    out = RECORDS / f"{stamp}-{bench.name}-{args.model}.jsonl"
    meta = {
        "started": started.isoformat(timespec="seconds"),
        "command": [pathlib.Path(sys.argv[0]).name, *sys.argv[1:]],
        "run": {
            "plugin": bench.name,
            "tool": bench.tool,
            "variants": variants,
            "repeat": args.repeat,
            "only": args.only,
            "help_seed": HELP_SEED,
            "correction_rounds": CORRECTION_ROUNDS,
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

        rows = summarize(records, args.repeat)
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
