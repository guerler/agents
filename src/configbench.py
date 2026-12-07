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
        python3 src/configbench.py --model gpt-oss-120b --repeat 3

GALAXY_CHARTS_ROOT points the contract at a galaxy-charts checkout instead of Olit's installed one.
"""

import argparse
import concurrent.futures
import datetime
import json
import os
import pathlib
import random
import re
import subprocess
import sys
import threading
import time
import urllib.request
import xml.etree.ElementTree as ElementTree

HERE = pathlib.Path(__file__).resolve().parent
BENCH = HERE.parent / "evals" / "configbench"
RECORDS = HERE.parent / "artifacts" / "records" / "configbench"
ENDPOINT = "https://llm.jetstream-cloud.org/api/chat/completions"
KEY_ENV = "JETSTREAM2_KEY"
VARIANTS = ("full", "first", "none", "shuffled")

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


def help_variant(plugin, variant, seed=0):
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


def chat(model, messages, pacer, attempts=4):
    body = json.dumps({"model": model, "messages": messages, "response_format": {"type": "json_object"}}).encode()
    for attempt in range(attempts):
        pacer.wait()
        request = urllib.request.Request(
            ENDPOINT,
            data=body,
            headers={"Authorization": f"Bearer {os.environ[KEY_ENV]}", "Content-Type": "application/json"},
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


def run_one(job, context):
    case, variant, repeat = job
    plugin_full, oracle, model, pacer, details, profiles, files = context
    messages = [
        {
            "role": "system",
            "content": SYSTEM
            + "\n\n"
            + json.dumps({"visualization": details[variant], "dataset": profiles[case["dataset"]]}),
        },
        {"role": "user", "content": case["request"]},
    ]
    record = {
        "case": case["id"],
        "tags": case.get("tags", []),
        "variant": variant,
        "repeat": repeat,
        "model": model,
        "attempts": [],
    }
    for attempt in range(2):
        text, usage, seconds = chat(model, messages, pacer)
        answer = parse_answer(text)
        graded = grade(case, answer, plugin_full, oracle, files[case["dataset"]])
        record["attempts"].append(
            {"answer": answer, "raw": None if answer else text, "usage": usage, "seconds": round(seconds, 2), **graded}
        )
        refused = graded["answer_kind"] == "invalid_json" or (graded["answer_kind"] == "config" and not graded["valid"])
        if not refused:
            break
        reason = graded.get("issues") or "the reply was not a JSON object"
        messages += [
            {"role": "assistant", "content": text},
            {
                "role": "user",
                "content": "save_visualization refused this config: "
                + json.dumps(reason)
                + ". Reply with the corrected JSON object only.",
            },
        ]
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
    parser.add_argument("--model", default="gpt-oss-120b")
    parser.add_argument("--plugin", default="kepler")
    parser.add_argument("--variants", default=",".join(VARIANTS))
    parser.add_argument("--repeat", type=int, default=3)
    parser.add_argument("--only", default="", help="run cases whose id contains this text")
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--per-minute", type=int, default=30)
    args = parser.parse_args()

    if not os.environ.get(KEY_ENV):
        raise SystemExit(f"set {KEY_ENV}")
    olit_root = pathlib.Path(os.environ.get("OLIT_ROOT", "~/orbit/browser")).expanduser()
    plugin_root = pathlib.Path(
        os.environ.get("PLUGIN_ROOT", f"~/galaxy-visualizations/packages/{args.plugin}")
    ).expanduser()
    bench = json.loads((BENCH / args.plugin / "cases.json").read_text())
    files = {name: BENCH / args.plugin / "datasets" / file for name, file in bench["datasets"].items()}
    cases = [case for case in bench["cases"] if args.only in case["id"]]
    variants = [variant for variant in args.variants.split(",") if variant]

    oracle = Oracle(olit_root, plugin_root)
    plugin_full = load_plugin(plugin_root / "public" / f"{args.plugin}.xml")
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

    stamp = datetime.datetime.now().strftime("%Y-%m-%dT%H%M%S%f")[:-3]
    RECORDS.mkdir(parents=True, exist_ok=True)
    out = RECORDS / f"{stamp}-{args.plugin}-{args.model}.jsonl"
    meta = {
        "plugin_commit": subprocess.run(
            ["git", "-C", str(plugin_root), "rev-parse", "--short", "HEAD"], capture_output=True, text=True
        ).stdout.strip(),
        "olit_commit": subprocess.run(
            ["git", "-C", str(olit_root), "rev-parse", "--short", "HEAD"], capture_output=True, text=True
        ).stdout.strip(),
        "galaxy_charts": charts_version(olit_root),
        "kepler_gl": package_version(plugin_root, "@kepler.gl/components"),
        "model": args.model,
        "repeat": args.repeat,
        "variants": variants,
        "cases": len(cases),
    }
    jobs = [(case, variant, repeat) for repeat in range(args.repeat) for variant in variants for case in cases]
    context = (plugin_full, oracle, args.model, Pacer(args.per_minute), details, profiles, files)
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
    (out.with_suffix(".summary.json")).write_text(json.dumps({"meta": meta, "summary": rows}, indent=2))
    print(json.dumps({"meta": meta, "summary": rows}, indent=2))
    print(f"records: {out}", file=sys.stderr)


if __name__ == "__main__":
    main()
