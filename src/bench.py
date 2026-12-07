#!/usr/bin/env python3
"""Offline config benchmark: can a model fill a plugin's inputs from its declaration alone?

The model sees what get_visualization_details returns and a dataset profile, and answers a request
with a config or a reason it cannot. Grading is deterministic: valid (the runtime contract), correct
(each layer opens as configured, on the plugin's mapper and kepler's state), intent (the case's
checks, no material unrequested change) and the refusal class. See evals/bench/README.md.

Usage:
    OLIT_ROOT=~/orbit/browser PLUGIN_ROOT=~/galaxy-visualizations/packages/kepler \\
        python3 src/bench.py --model js2-gpt-oss-120b --repeat 3
"""

import argparse
import concurrent.futures
import datetime
import gzip
import hashlib
import json
import os
import pathlib
import platform
import random
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.request
import xml.etree.ElementTree as ElementTree

from lib import config_grading

HERE = pathlib.Path(__file__).resolve().parent
REPO = HERE.parent
BENCH = REPO / "evals" / "bench"
MODELS = REPO / "evals" / "models.json"
RECORDS = REPO / "records" / "bench"
SNAPSHOTS = REPO / "artifacts" / "bench"
VARIANTS = ("full", "first", "none", "shuffled")
HELP_SEED = 0
CORRECTION_ROUNDS = 1

# get_visualization_details' hint, verbatim from olit/src/agent/visualizations.ts at 2c3ca311.
HINT = (
    "`parameters_schema` is the JSON Schema `settings` and `tracks` are validated against. A "
    "parameter's path is its property names joined by dots, such as `settings.source.genome` "
    "or `tracks.<name>`. "
    "For a property with `gx_source`, list its options with get_visualization_options, naming "
    'the property by its path, and pass the chosen id: as {"id": ...} where its `type` is '
    '"object", for which the server stores the whole entry, and as the id itself where its '
    '`type` is "string". '
    "A conditional's `oneOf` has one branch per case, chosen by its test parameter; leaving "
    "the test parameter out selects the case its `default` names. "
    "Pass `settings` and `tracks` to show_visualization or save_visualization; both take the "
    "same config."
)

SYSTEM = (
    "You configure Galaxy visualizations. Below is what get_visualization_details returns for the "
    "visualization, then a profile of the dataset to show. Answer the user's request with one JSON "
    'object only: either {"settings": {...}, "tracks": [...]}, the config to save, or '
    '{"unable": "<reason>"} when this visualization cannot show what is asked with this dataset. '
    "Leave out parameters that do not need to be set. When the config differs from what was asked, "
    'add "note": "<what differs and why>" to it.'
)


def parse_list(element):
    result = []
    for child in element:
        if len(child):
            result.append(parse_list(child) if child.tag == child[0].tag else parse_dict(child))
        elif child.text and child.text.strip():
            result.append(child.text.strip())
    return result


def parse_dict(element):
    result = dict(element.attrib)
    for child in element:
        if len(child):
            result[child.tag] = parse_list(child) if child.tag == child[0].tag else parse_dict(child)
        elif child.attrib:
            result[child.tag] = dict(child.attrib)
        else:
            result[child.tag] = child.text.strip() if child.text and child.text.strip() else None
    return result


def load_plugin(xml_path):
    root = ElementTree.parse(xml_path).getroot()
    plugin = {"name": xml_path.stem, "html": root.get("name"), "description": root.findtext("description")}
    for key in ("settings", "tracks"):
        node = root.find(key)
        if node is not None:
            plugin[key] = parse_list(node)
    specs = root.find("specs")
    if specs is not None:
        plugin["specs"] = parse_dict(specs)
    return plugin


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


class Oracle:
    def __init__(self, olit_root, plugin_root, plugin_name):
        self.lock = threading.Lock()
        self.process = subprocess.Popen(
            ["node", str(HERE / "lib" / "bench" / "oracle.mjs"), str(olit_root), str(plugin_root), plugin_name],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
        )

    def __call__(self, op, **payload):
        stdin, stdout = self.process.stdin, self.process.stdout
        assert stdin and stdout
        with self.lock:
            stdin.write(json.dumps({"op": op, **payload}) + "\n")
            stdin.flush()
            reply = json.loads(stdout.readline())
        if "error" in reply:
            raise RuntimeError(reply["error"])
        return reply["result"]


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


def resolve_model(model_id, temperature):
    """A models.json entry with the endpoint and key the agent's provider registry gives it, and the
    request settings sent with every call. The key itself is returned apart, never recorded."""
    sys.path.insert(0, str(HERE))
    from lib import config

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
    request = {"response_format": {"type": "json_object"}}
    if temperature is not None:
        request["temperature"] = temperature
    settings = {
        "id": model_id,
        "provider": entry.get("provider"),
        "model": entry["model"],
        "endpoint": base.rstrip("/") + "/chat/completions",
        "key_env": provider.get("auth_env"),
        "request": request,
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
            return reply["choices"][0]["message"]["content"] or "", reply.get("usage", {}), time.monotonic() - started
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


def material(problems):
    return [problem for problem in problems if problem["severity"] == "material"]


def grade(case, answer, plugin, oracle, dataset_id, guards):
    kind = "invalid_json" if answer is None else ("unable" if "unable" in answer else "config")
    expect = case.get("expect", "config")
    expected = expect if isinstance(expect, list) else [expect]
    result: dict = {
        "answer_kind": kind,
        "valid": False,
        "correct": None,
        "intent": False,
        "refusal": None,
        "adjustment": None,
    }
    if kind == "config":
        config = {key: answer[key] for key in ("settings", "tracks") if key in answer}
        checked = oracle("validate", plugin=plugin, config=config, dataset=dataset_id)
        result["issues"] = checked["issues"]
        result["valid"] = not result["issues"]
        if result["valid"]:
            rendered = oracle("render", plugin=plugin, config=checked["config"], dataset=dataset_id)
            result["view"] = rendered["view"]
            result["layers"] = rendered["layers"]
            result["problems"] = rendered["problems"]
            result["correct"] = not material(rendered["problems"])
            result["checks"] = config_grading.evaluate(rendered["view"], case.get("intent", []))
            result["unrequested"] = config_grading.unrequested(rendered["view"], guards, case)
            result["adjustment"] = config_grading.adjustment(case, answer.get("note"))
            result["intent"] = (
                "config" in expected
                and all(item["ok"] for item in result["checks"])
                and not material(result["unrequested"])
                and result["adjustment"] != "silent"
            )
    elif kind == "unable":
        result["valid"] = True
        result["refusal"] = config_grading.refusal(case, answer.get("unable"))
        result["intent"] = result["refusal"] == "justified"
    result["passed"] = bool(result["valid"] and result["intent"] and result["correct"] is not False)
    return result


def system_message(details, profile, offered=None):
    """The system message exactly as sent: the instructions, then what the model may know about the
    visualization, the dataset, and the options get_visualization_options would list for inputs whose
    options live in the history, a tool data table or a URL."""
    shown = {"visualization": details, "dataset": profile}
    if offered:
        shown["options"] = offered
    return SYSTEM + "\n\n" + json.dumps(shown)


def reference(variant, visualization, dataset, plugin):
    """The key of a system message: the help variant and dataset, and the visualization when it is not the
    plugin's own."""
    return f"{variant}/{dataset}" if visualization == plugin else f"{variant}/{visualization}/{dataset}"


def retry_message(reason):
    return (
        "save_visualization refused this config: " + json.dumps(reason) + ". Reply with the corrected JSON object only."
    )


def run_one(job, context):
    case, variant, repeat = job
    plugins, oracle, settings, key, pacer, system_messages, history, guards, name = context
    visualization = case.get("visualization", name)
    ref = reference(variant, visualization, case["dataset"], name)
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
    }
    for attempt in range(1 + CORRECTION_ROUNDS):
        text, usage, seconds = chat(settings, key, messages, pacer)
        answer = parse_answer(text)
        graded = grade(case, answer, plugins[visualization], oracle, history[case["dataset"]]["id"], guards)
        record["attempts"].append(
            {"answer": answer, "reply": text, "usage": usage, "seconds": round(seconds, 2), **graded}
        )
        transcript.append({"role": "assistant", "content": text})
        refused = graded["answer_kind"] == "invalid_json" or (graded["answer_kind"] == "config" and not graded["valid"])
        if not refused or attempt == CORRECTION_ROUNDS:
            break
        retry = {"role": "user", "content": retry_message(graded.get("issues") or "the reply was not a JSON object")}
        messages += [{"role": "assistant", "content": text}, retry]
        transcript.append(retry)
    return record


def package_version(root, name):
    manifest = pathlib.Path(root) / "node_modules" / name / "package.json"
    return json.loads(manifest.read_text()).get("version") if manifest.exists() else None


def charts_version(olit_root):
    root = os.environ.get("GALAXY_CHARTS_ROOT")
    if root:
        commit = subprocess.run(["git", "-C", root, "rev-parse", "--short", "HEAD"], capture_output=True, text=True)
        version = json.loads((pathlib.Path(root) / "package.json").read_text()).get("version")
        return f"{version}+{commit.stdout.strip()}"
    return package_version(olit_root, "galaxy-charts")


def git_state(root):
    """A checkout's commit, and whether it differed from that commit when the run started."""

    def git(*args):
        return subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True).stdout.strip()

    return {
        "commit": git("rev-parse", "--short", "HEAD"),
        "dirty": bool(git("status", "--porcelain", "--untracked-files=no")),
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


def dataset_metadata(file):
    """The Galaxy metadata a dataset carries, which the grader's options are drawn from."""
    path = pathlib.Path(f"{file}.metadata.json")
    return json.loads(path.read_text()) if path.exists() else None


def wilson(passed, total, z=1.96):
    if not total:
        return (0.0, 0.0)
    p = passed / total
    centre = (p + z * z / (2 * total)) / (1 + z * z / total)
    spread = z * ((p * (1 - p) / total + z * z / (4 * total * total)) ** 0.5) / (1 + z * z / total)
    return (max(0.0, centre - spread), min(1.0, centre + spread))


def rate(values):
    values = list(values)
    return sum(values) / len(values) if values else 0.0


def summarize(records, repeat):
    """Scores per help variant."""
    rows = []
    for variant in VARIANTS:
        subset = [record for record in records if record["variant"] == variant]
        if not subset:
            continue
        first = [record["attempts"][0] for record in subset]
        last = [record["attempts"][-1] for record in subset]
        configs = [attempt for attempt in last if attempt["answer_kind"] == "config" and attempt["valid"]]
        refusals = [attempt.get("refusal") for attempt in last if attempt["answer_kind"] == "unable"]
        adjustments = [attempt.get("adjustment") for attempt in configs if attempt.get("adjustment")]
        cases = {}
        for record in subset:
            cases.setdefault(record["case"], []).append(record["attempts"][-1]["passed"])
        passed = sum(attempt["passed"] for attempt in last)
        low, high = wilson(passed, len(last))
        rows.append(
            {
                "variant": variant,
                "runs": len(subset),
                "valid@1": sum(attempt["valid"] for attempt in first) / len(first),
                "valid@2": sum(attempt["valid"] for attempt in last) / len(last),
                "intent": rate(attempt["intent"] for attempt in last),
                "correct": rate(attempt["correct"] for attempt in configs),
                "pass": passed / len(last),
                "pass_95ci": [round(low, 3), round(high, 3)],
                "pass^k": sum(all(values) for values in cases.values()) / len(cases),
                "unrequested": rate(bool(material(attempt["unrequested"])) for attempt in configs),
                "automatic": rate(attempt.get("layers") == "automatic" for attempt in configs),
                "refusals": {kind: refusals.count(kind) for kind in config_grading.REFUSALS},
                "adjustments": {kind: adjustments.count(kind) for kind in config_grading.ADJUSTMENTS},
                "corrections": sum(len(record["attempts"]) - 1 for record in subset) / len(subset),
                "seconds": sum(attempt["seconds"] for record in subset for attempt in record["attempts"]) / len(subset),
                "tokens": sum(
                    attempt["usage"].get("total_tokens", 0) for record in subset for attempt in record["attempts"]
                )
                / len(subset),
            }
        )
    return rows


def roots(plugin):
    olit_root = pathlib.Path(os.environ.get("OLIT_ROOT", "~/orbit/browser")).expanduser()
    plugin_root = pathlib.Path(os.environ.get("PLUGIN_ROOT", f"~/galaxy-visualizations/packages/{plugin}")).expanduser()
    return olit_root, plugin_root


LIBRARIES = {"kepler": "@kepler.gl/components", "plotly": "plotly.js-dist", "ngl": "ngl", "igv": "igv"}


def versions(olit_root, plugin_root, plugin):
    node = subprocess.run(["node", "--version"], capture_output=True, text=True).stdout.strip()
    return {
        "bench": git_state(REPO),
        "plugin": git_state(plugin_root),
        "olit": git_state(olit_root),
        "galaxy_charts": charts_version(olit_root),
        "galaxy_charts_source": "GALAXY_CHARTS_ROOT" if os.environ.get("GALAXY_CHARTS_ROOT") else "OLIT_ROOT",
        "library": {"name": LIBRARIES.get(plugin), "version": package_version(plugin_root, LIBRARIES.get(plugin, ""))},
        "plugin_galaxy_charts": package_version(plugin_root, "galaxy-charts"),
        "node": node,
        "python": platform.python_version(),
    }


def grading_inputs(plugins, used, oracle, history, guards, name):
    """What only the grader reads: the Galaxy metadata, the options it resolves for each option-bearing input, the
    guards, and the levels the render reaches."""
    options = {}
    for visualization, dataset in used:
        options[reference("", visualization, dataset, name).lstrip("/")] = oracle(
            "options", plugin=plugins[visualization], dataset=history[dataset]["id"]
        )
    return {
        "levels": ["contract", *oracle("levels")],
        "not_verified": ["browser drawing"],
        "guards": guards,
        "metadata": {key: dataset_metadata(entry["path"]) for key, entry in history.items()},
        "options": options,
    }


def load_bench(plugin_name):
    """The cases, guards and datasets. The datasets form the one history Galaxy is served with; a dataset is a file
    name, or {file, dbkey}."""
    folder = BENCH / plugin_name
    bench = json.loads((folder / "cases.json").read_text())
    guards = json.loads((folder / "guards.json").read_text())["guards"]
    history = {}
    for hid, (key, value) in enumerate(bench["datasets"].items(), 1):
        entry = value if isinstance(value, dict) else {"file": value}
        history[key] = {
            "id": hashlib.sha256(f"{plugin_name}/{key}".encode()).hexdigest()[:16],
            "hid": hid,
            "name": entry["file"],
            "extension": pathlib.Path(entry["file"]).suffix.lstrip("."),
            "dbkey": entry.get("dbkey", "?"),
            "path": folder / "datasets" / entry["file"],
        }
    sources = bench.get("sources", {})
    galaxy = {
        "history": [{**entry, "file": str(entry["path"])} for entry in history.values()],
        "tables": {table: str(folder / file) for table, file in sources.get("tool_data", {}).items()},
        "urls": {url: str(folder / file) for url, file in sources.get("urls", {}).items()},
    }
    for entry in galaxy["history"]:
        del entry["path"]
    return bench, guards, history, galaxy


def write_snapshot(out):
    SNAPSHOTS.mkdir(parents=True, exist_ok=True)
    snapshot = SNAPSHOTS / f"{out.name}.gz"
    with out.open("rb") as source, gzip.GzipFile(snapshot, "wb", mtime=0) as target:
        shutil.copyfileobj(source, target)
    return snapshot


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--model", default="js2-gpt-oss-120b", help="an id from evals/models.json")
    parser.add_argument("--temperature", type=float, help="sent with every request; left out, the provider decides")
    parser.add_argument("--plugin", default="kepler")
    parser.add_argument("--variants", default=",".join(VARIANTS))
    parser.add_argument("--repeat", type=int, default=3)
    parser.add_argument("--only", default="", help="run cases whose id contains this text")
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--per-minute", type=int, default=30)
    args = parser.parse_args()

    settings, key = resolve_model(args.model, args.temperature)
    olit_root, plugin_root = roots(args.plugin)
    bench, guards, history, galaxy = load_bench(args.plugin)
    cases = [case for case in bench["cases"] if args.only in case["id"]]
    variants = [variant for variant in args.variants.split(",") if variant]
    unknown = [variant for variant in variants if variant not in VARIANTS]
    if unknown:
        raise SystemExit(f"unknown help variants {unknown}; one of {list(VARIANTS)}")

    oracle = Oracle(olit_root, plugin_root, args.plugin)
    oracle("init", **galaxy)
    visualizations = sorted({case.get("visualization", args.plugin) for case in cases} | {args.plugin})
    plugins = {name: load_plugin(plugin_root / "public" / f"{name}.xml") for name in visualizations}
    details = {}
    for variant in variants:
        for name in visualizations:
            plugin = help_variant(plugins[name], variant)
            details[reference(variant, name, "", args.plugin).rstrip("/")] = {
                "name": plugin["name"],
                "description": plugin["description"],
                "parameters_schema": oracle("schema", plugin=plugin),
                "hint": HINT,
            }
    used = sorted({(case.get("visualization", args.plugin), case["dataset"]) for case in cases})
    profiles = {
        name: {"name": entry["name"], **oracle("profile", dataset=entry["id"])} for name, entry in history.items()
    }
    offered = {pair: oracle("offered", plugin=plugins[pair[0]], dataset=history[pair[1]]["id"]) for pair in used}
    system_messages = {
        reference(variant, name, dataset, args.plugin): system_message(
            details[reference(variant, name, "", args.plugin).rstrip("/")], profiles[dataset], offered[(name, dataset)]
        )
        for variant in variants
        for name, dataset in used
    }

    started = datetime.datetime.now()
    stamp = started.strftime("%Y-%m-%dT%H%M%S%f")[:-3]
    RECORDS.mkdir(parents=True, exist_ok=True)
    out = RECORDS / f"{stamp}-{args.plugin}-{args.model}.jsonl"
    meta = {
        "started": started.isoformat(timespec="seconds"),
        "command": [pathlib.Path(sys.argv[0]).name, *sys.argv[1:]],
        "run": {
            "plugin": args.plugin,
            "variants": variants,
            "repeat": args.repeat,
            "only": args.only,
            "help_seed": HELP_SEED,
            "correction_rounds": CORRECTION_ROUNDS,
            "workers": args.workers,
            "per_minute": args.per_minute,
        },
        "model": settings,
        "versions": versions(olit_root, plugin_root, args.plugin),
        "plugin": {
            "file": f"public/{args.plugin}.xml",
            "xml": (plugin_root / "public" / f"{args.plugin}.xml").read_text(),
        },
        "visualizations": {
            name: {"file": f"public/{name}.xml", "xml": (plugin_root / "public" / f"{name}.xml").read_text()}
            for name in visualizations
            if name != args.plugin
        },
        "datasets": dataset_files(history),
        "sources": {
            "tool_data": {table: str(pathlib.Path(file).relative_to(REPO)) for table, file in galaxy["tables"].items()},
            "urls": {url: str(pathlib.Path(file).relative_to(REPO)) for url, file in galaxy["urls"].items()},
        },
        "cases": cases,
        # What the model was shown: the parts, and each system message exactly as sent.
        "prompt": {
            "system": SYSTEM,
            "visualization": details,
            "profiles": profiles,
            "options": {
                reference("", name, dataset, args.plugin).lstrip("/"): value
                for (name, dataset), value in offered.items()
                if value
            },
            "system_messages": system_messages,
        },
        "grading": grading_inputs(plugins, used, oracle, history, guards, args.plugin),
    }
    jobs = [(case, variant, repeat) for repeat in range(args.repeat) for variant in variants for case in cases]
    context = (plugins, oracle, settings, key, Pacer(args.per_minute), system_messages, history, guards, args.plugin)
    records = []
    with out.open("w") as sink, concurrent.futures.ThreadPoolExecutor(args.workers) as pool:
        sink.write(json.dumps({"meta": meta}) + "\n")
        futures = [pool.submit(run_one, job, context) for job in jobs]
        for done, future in enumerate(concurrent.futures.as_completed(futures), 1):
            record = future.result()
            records.append(record)
            sink.write(json.dumps(record) + "\n")
            sink.flush()
            mark = "pass" if record["attempts"][-1]["passed"] else "FAIL"
            print(f"[{done}/{len(jobs)}] {mark} {record['variant']:9} {record['case']}", file=sys.stderr)

        rows = summarize(records, args.repeat)
        finished = datetime.datetime.now().isoformat(timespec="seconds")
        sink.write(json.dumps({"summary": rows, "finished": finished}) + "\n")

    snapshot = write_snapshot(out)
    print(json.dumps({"model": settings["id"], "summary": rows}, indent=2))
    print(f"records: {out}\nsnapshot: {snapshot.relative_to(REPO)}", file=sys.stderr)


if __name__ == "__main__":
    main()
