#!/usr/bin/env python3
"""Offline config benchmark: can a model fill a plugin's inputs from its declaration alone?

The model sees what get_visualization_details returns for the plugin and a profile of the
dataset, and answers a request with a config or with a reason it cannot. Each answer is graded
in three deterministic stages: contract (the runtime's validateValues), intent (assertions on
the parsed config) and render (the plugin's own mapper). The contract also refuses a dataset
field the dataset's Galaxy metadata does not offer, read from <dataset>.metadata.json, as Olit's
save does. A refused config gets one correction round with the issues, as a refused save does.

Help variants ablate the inputs' help texts: full, first sentence, none, and shuffled between
inputs.

Usage:
    OLIT_ROOT=~/orbit/browser PLUGIN_ROOT=~/galaxy-visualizations/packages/kepler \\
        python3 src/configbench.py --model js2-gpt-oss-120b --repeat 3

--model names an entry of evals/models.json, resolved through the agent's provider registry as the
scenario suite does. GALAXY_CHARTS_ROOT points the contract at a galaxy-charts checkout instead of
Olit's installed one.

Each run writes its record to artifacts/records/configbench/ and a gzipped copy to
artifacts/configbench/, the committed snapshot. Its first line holds every input the run used: the
plugin XML, the prompt per help variant, the cases with their assertions, the datasets' hashes,
Galaxy metadata and profiles, the model settings as sent, and the versions involved. Its last line
holds the summary.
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

HERE = pathlib.Path(__file__).resolve().parent
REPO = HERE.parent
BENCH = REPO / "evals" / "configbench"
MODELS = REPO / "evals" / "models.json"
RECORDS = REPO / "artifacts" / "records" / "configbench"
SNAPSHOTS = REPO / "artifacts" / "configbench"
VARIANTS = ("full", "first", "none", "shuffled")
HELP_SEED = 0
CORRECTION_ROUNDS = 1
# Version 1 is the records before 2026-12-07T16, whose first line named versions but not inputs.
FORMAT = 2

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
    "Leave out parameters that do not need to be set."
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
    def __init__(self, olit_root, plugin_root):
        self.lock = threading.Lock()
        self.process = subprocess.Popen(
            ["node", str(HERE / "lib" / "configbench" / "oracle.mjs"), str(olit_root), str(plugin_root)],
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


def resolve(data, path):
    value = data
    for name, index in re.findall(r"([^.\[\]]+)|\[(\d+)\]", path):
        try:
            value = value[int(index)] if index else value[name]
        except (KeyError, IndexError, TypeError):
            value = None
            break
    return value


def check(data, assertion):
    value = resolve(data, assertion["path"])
    if "eq" in assertion:
        expected = assertion["eq"]
        return value == expected or (
            isinstance(value, str) and isinstance(expected, str) and value.lower() == expected.lower()
        )
    if "in" in assertion:
        return value in assertion["in"]
    if "between" in assertion:
        low, high = assertion["between"]
        return isinstance(value, (int, float)) and not isinstance(value, bool) and low <= value <= high
    if "len" in assertion:
        return isinstance(value, list) and len(value) == assertion["len"]
    if "contains" in assertion:
        names = [name.strip().lower() for name in (value or "").split(",")] if isinstance(value, str) else []
        return all(name.lower() in names for name in assertion["contains"])
    raise ValueError(f"unknown assertion {assertion}")


def grade(case, answer, plugin, oracle, dataset_file):
    result: dict = {"answer_kind": "invalid_json" if answer is None else ("unable" if "unable" in answer else "config")}
    expect = case.get("expect", "config")
    expected = expect if isinstance(expect, list) else [expect]
    if result["answer_kind"] == "config":
        config = {key: answer[key] for key in ("settings", "tracks") if key in answer}
        result["issues"] = oracle("validate", plugin=plugin, config=config, file=str(dataset_file))
        result["valid"] = not result["issues"]
        if result["valid"]:
            rendered = oracle("render", plugin=plugin, config=config, file=str(dataset_file))
            result["warnings"] = rendered["warnings"]
            result["render_clean"] = not rendered["warnings"]
            checks = [check(rendered, assertion) for assertion in case.get("assert", [])]
            result["assertions"] = checks
            result["intent"] = "config" in expected and all(checks)
        else:
            result["intent"] = False
    else:
        result["valid"] = result["answer_kind"] == "unable"
        result["intent"] = result["answer_kind"] in expected
    result["passed"] = bool(result["intent"])
    return result


def system_message(details, profile):
    """The system message exactly as sent: the instructions, then what the model may know about the
    visualization and the dataset."""
    return SYSTEM + "\n\n" + json.dumps({"visualization": details, "dataset": profile})


def retry_message(reason):
    return (
        "save_visualization refused this config: " + json.dumps(reason) + ". Reply with the corrected JSON object only."
    )


def run_one(job, context):
    case, variant, repeat = job
    plugin_full, oracle, settings, key, pacer, system_messages, files = context
    reference = f"{variant}/{case['dataset']}"
    messages = [{"role": "system", "content": system_messages[reference]}, {"role": "user", "content": case["request"]}]
    # The conversation as sent, with the system message named by its key in meta.prompt.system_messages.
    transcript = [{"role": "system", "ref": reference}, messages[1]]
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
        graded = grade(case, answer, plugin_full, oracle, files[case["dataset"]])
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


def dataset_files(files):
    """Datasets by hash, since the files stay in the repository."""
    return {
        name: {"file": str(file.relative_to(REPO)), "sha256": sha256(file), "bytes": file.stat().st_size}
        for name, file in files.items()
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


def summarize(records, repeat):
    rows = []
    for variant in VARIANTS:
        subset = [record for record in records if record["variant"] == variant]
        if not subset:
            continue
        first = [record["attempts"][0] for record in subset]
        last = [record["attempts"][-1] for record in subset]
        configs = [attempt for attempt in last if attempt["answer_kind"] == "config" and attempt["valid"]]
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
                "intent": passed / len(last),
                "intent_95ci": [round(low, 3), round(high, 3)],
                "pass^k": sum(all(values) for values in cases.values()) / len(cases),
                "render_clean": (
                    sum(attempt.get("render_clean", False) for attempt in configs) / len(configs) if configs else 0.0
                ),
                "corrections": sum(len(record["attempts"]) - 1 for record in subset) / len(subset),
                "seconds": sum(attempt["seconds"] for record in subset for attempt in record["attempts"]) / len(subset),
                "tokens": sum(
                    attempt["usage"].get("total_tokens", 0) for record in subset for attempt in record["attempts"]
                )
                / len(subset),
            }
        )
    return rows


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
    olit_root = pathlib.Path(os.environ.get("OLIT_ROOT", "~/orbit/browser")).expanduser()
    plugin_root = pathlib.Path(
        os.environ.get("PLUGIN_ROOT", f"~/galaxy-visualizations/packages/{args.plugin}")
    ).expanduser()
    bench = json.loads((BENCH / args.plugin / "cases.json").read_text())
    files = {name: BENCH / args.plugin / "datasets" / file for name, file in bench["datasets"].items()}
    cases = [case for case in bench["cases"] if args.only in case["id"]]
    variants = [variant for variant in args.variants.split(",") if variant]
    unknown = [variant for variant in variants if variant not in VARIANTS]
    if unknown:
        raise SystemExit(f"unknown help variants {unknown}; one of {list(VARIANTS)}")

    oracle = Oracle(olit_root, plugin_root)
    xml_path = plugin_root / "public" / f"{args.plugin}.xml"
    plugin_full = load_plugin(xml_path)
    details = {}
    for variant in variants:
        plugin = help_variant(plugin_full, variant)
        details[variant] = {
            "name": plugin["name"],
            "description": plugin["description"],
            "parameters_schema": oracle("schema", plugin=plugin),
            "hint": HINT,
        }
    profiles = {name: {"name": file.name, **oracle("profile", file=str(file))} for name, file in files.items()}
    used = sorted({case["dataset"] for case in cases})
    system_messages = {
        f"{variant}/{name}": system_message(details[variant], profiles[name]) for variant in variants for name in used
    }

    started = datetime.datetime.now()
    stamp = started.strftime("%Y-%m-%dT%H%M%S%f")[:-3]
    RECORDS.mkdir(parents=True, exist_ok=True)
    out = RECORDS / f"{stamp}-{args.plugin}-{args.model}.jsonl"
    node = subprocess.run(["node", "--version"], capture_output=True, text=True).stdout.strip()
    meta = {
        "format": FORMAT,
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
        "versions": {
            "configbench": git_state(REPO),
            "plugin": git_state(plugin_root),
            "olit": git_state(olit_root),
            "galaxy_charts": charts_version(olit_root),
            "galaxy_charts_source": "GALAXY_CHARTS_ROOT" if os.environ.get("GALAXY_CHARTS_ROOT") else "OLIT_ROOT",
            "kepler_gl": package_version(plugin_root, "@kepler.gl/components"),
            "node": node,
            "python": platform.python_version(),
        },
        "plugin": {"file": f"public/{args.plugin}.xml", "xml": xml_path.read_text()},
        "datasets": dataset_files(files),
        "cases": cases,
        # What the model was shown: the parts, and each system message exactly as sent.
        "prompt": {
            "system": SYSTEM,
            "visualization": details,
            "profiles": profiles,
            "system_messages": system_messages,
        },
        # What only the grader reads: the Galaxy metadata, and the options it resolves for each field input.
        "grading": {
            "metadata": {name: dataset_metadata(file) for name, file in files.items()},
            "options": {name: oracle("options", plugin=plugin_full, file=str(file)) for name, file in files.items()},
        },
    }
    jobs = [(case, variant, repeat) for repeat in range(args.repeat) for variant in variants for case in cases]
    context = (plugin_full, oracle, settings, key, Pacer(args.per_minute), system_messages, files)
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

    SNAPSHOTS.mkdir(parents=True, exist_ok=True)
    snapshot = SNAPSHOTS / f"{out.name}.gz"
    with out.open("rb") as source, gzip.GzipFile(snapshot, "wb", mtime=0) as target:
        shutil.copyfileobj(source, target)
    print(json.dumps({"model": settings["id"], "summary": rows}, indent=2))
    print(f"records: {out}\nsnapshot: {snapshot.relative_to(REPO)}", file=sys.stderr)


if __name__ == "__main__":
    main()
