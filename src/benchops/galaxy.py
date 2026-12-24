"""What BenchOps takes from Galaxy, regenerated with Galaxy's own code.

Run with a Galaxy checkout's Python from its root; outputs record the Galaxy commit that last changed the code used.
It runs with PYTHONHASHSEED=0, since some metadata (PDB chain ids) is built from sets.

    cd ~/galaxy && .venv/bin/python ~/agents/src/benchops/galaxy.py metadata kepler
    cd ~/galaxy && .venv/bin/python ~/agents/src/benchops/galaxy.py metadata kepler --ref e96d49e8416 \
        --extension geojson
    cd ~/galaxy && .venv/bin/python ~/agents/src/benchops/galaxy.py datatypes
    cd ~/galaxy && .venv/bin/python ~/agents/src/benchops/galaxy.py plugins igv
    cd ~/galaxy && BENCH_GALAXY_KEY=... .venv/bin/python ~/agents/src/benchops/galaxy.py record igv --url http://localhost:8080/
    cd ~/galaxy && BENCH_GALAXY_KEY=... .venv/bin/python ~/agents/src/benchops/galaxy.py record vega --extension json

--ref takes Galaxy's datatypes package and datatypes config from that commit's git objects, without checking it out.

metadata:  each dataset's `<file>.galaxy.json`: what set_meta and set_peek store for the datatype of its extension,
           as /api/datasets/<id> shows the metadata, misc_blurb and peek
datatypes: galaxy_text_datatypes.json, the extensions Galaxy previews as text
plugins:   each pinned XML's `<name>.galaxy.json`, the fields of /api/plugins/<name> Olit reads
record:    each dataset's whole /api/datasets/<id> record from a running Galaxy of this checkout, after uploading it
           to a new history and once Galaxy has hashed it, with what belongs to that instance (ids, job, role, uuid,
           paths, times) as placeholders
"""

import importlib.abc
import importlib.util
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import time
import types
import urllib.request

sys.path[:] = ["lib", "test/unit/data/datatypes"] + [
    entry for entry in sys.path if pathlib.Path(entry or ".").resolve() != pathlib.Path(__file__).resolve().parent
]

BENCH = pathlib.Path(__file__).resolve().parents[2] / "evals" / "benchops"
GENERATED = importlib.util.spec_from_file_location(
    "generated", pathlib.Path(__file__).resolve().parent / "generated.py"
)
generated = importlib.util.module_from_spec(GENERATED)
GENERATED.loader.exec_module(generated)
DATATYPES_CODE = ["lib/galaxy/datatypes", "lib/galaxy/config/sample/datatypes_conf.xml.sample"]
PLUGINS_CODE = ["lib/galaxy/visualization/plugins"]
HASH_WAIT = 60


def source(paths):
    """The commit that last changed `paths`, refusing local changes to them."""
    changed = subprocess.run(["git", "status", "--porcelain", "--", *paths], capture_output=True, text=True).stdout
    if changed:
        raise SystemExit(f"uncommitted changes in {paths}:\n{changed}")
    commit = subprocess.run(["git", "log", "-1", "--format=%H", "--", *paths], capture_output=True, text=True)
    return f"galaxyproject/galaxy@{commit.stdout.strip()}"


DATATYPES_CONFIG = "lib/galaxy/config/sample/datatypes_conf.xml.sample"


class Blobs(importlib.abc.MetaPathFinder, importlib.abc.Loader):
    """Galaxy's datatypes package as a commit holds it, read from git objects."""

    def __init__(self, ref):
        self.ref = ref
        self.sources = {}

    def blob(self, path):
        shown = subprocess.run(["git", "show", f"{self.ref}:{path}"], capture_output=True, text=True)
        return shown.stdout if shown.returncode == 0 else None

    def find_spec(self, name, path=None, target=None):
        spec = None
        if name == "galaxy.datatypes" or name.startswith("galaxy.datatypes."):
            stem = "lib/" + name.replace(".", "/")
            for file, package in ((f"{stem}/__init__.py", True), (f"{stem}.py", False)):
                source = self.blob(file)
                if spec is None and source is not None:
                    self.sources[name] = (file, source)
                    spec = importlib.util.spec_from_loader(name, self, origin=file, is_package=package)
        return spec

    def create_module(self, spec):
        return None

    def exec_module(self, module):
        file, source = self.sources[module.__name__]
        module.__file__ = str(pathlib.Path(file).resolve())
        exec(compile(source, file, "exec"), module.__dict__)


def at(ref):
    """Serve the datatypes package from `ref`, and say where the code came from."""
    commit = subprocess.run(["git", "rev-parse", ref], capture_output=True, text=True, check=True).stdout.strip()
    sys.meta_path.insert(0, Blobs(commit))
    config = pathlib.Path(tempfile.mkdtemp()) / "datatypes_conf.xml"
    config.write_text(Blobs(commit).blob(DATATYPES_CONFIG))
    return config, f"galaxy@{commit} for lib/galaxy/datatypes and {DATATYPES_CONFIG}; the rest {source(['lib'])}"


def registry(config=DATATYPES_CONFIG):
    from galaxy.datatypes.registry import Registry

    loaded = Registry()
    loaded.load_datatypes(root_dir=".", config=str(config))
    return loaded


def write(path, value):
    path.write_text(json.dumps(value, indent=4, default=str) + "\n")
    print(path)


def merged(path, **parts):
    """A dataset's fixture with these parts replaced and the others kept."""
    kept = json.loads(path.read_text()) if path.exists() else {}
    return {**kept, **parts}


def dataset_files(name):
    definition = json.loads((BENCH / name / "cases.json").read_text())
    entries = [value if isinstance(value, dict) else {"file": value} for value in definition["datasets"].values()]
    return [
        entry | {"path": generated.location(name, entry), "fixture": generated.fixture(name, entry)}
        for entry in entries
    ]


def metadata(name, *options):
    settings = dict(zip(options[::2], options[1::2]))
    config, origin = at(settings["--ref"]) if "--ref" in settings else (DATATYPES_CONFIG, source(DATATYPES_CODE))
    from galaxy.model.metadata import FileParameter
    from util import MockDataset

    datatypes = registry(config)
    files = [(entry["path"], entry["fixture"]) for entry in dataset_files(name) if "bench" not in entry]
    wanted = [
        (file, fixture)
        for file, fixture in files
        if settings.get("--extension", file.suffix.lstrip(".")) == file.suffix.lstrip(".")
    ]
    for file, fixture in wanted:
        datatype = datatypes.get_datatype_by_extension(file.suffix.lstrip("."))
        dataset = MockDataset(1)
        dataset.set_file_name(str(file))
        dataset.dataset = types.SimpleNamespace(purged=False, get_file_name=lambda path=str(file): path)
        for key, spec in datatype.metadata_spec.items():
            setattr(dataset.metadata, key, spec.get("default"))
        dataset.metadata.spec = datatype.metadata_spec
        datatype.set_meta(dataset)
        datatype.set_peek(dataset)
        shown = [
            key
            for key, spec in datatype.metadata_spec.items()
            if key != "dbkey" and not isinstance(spec.param, FileParameter)
        ]
        fields = {f"metadata_{key}": getattr(dataset.metadata, key) for key in shown}
        fields["misc_blurb"] = dataset.blurb
        fields["peek"] = datatype.display_peek(dataset) if dataset.peek and dataset.peek != "no peek" else None
        write(fixture, merged(fixture, source=origin, dataset=fields))


class Galaxy:
    """A running Galaxy's API, as the user whose key BENCH_GALAXY_KEY holds."""

    def __init__(self, url):
        self.url = url.rstrip("/") + "/api/"
        self.key = os.environ["BENCH_GALAXY_KEY"]

    def call(self, method, route, body=None, files=None):
        data, headers = None, {"x-api-key": self.key}
        if files is not None:
            boundary = "benchrecordboundary"
            parts = [
                f'--{boundary}\r\nContent-Disposition: form-data; name="{key}"\r\n\r\n{value}\r\n'.encode()
                for key, value in body.items()
            ]
            for key, (filename, content) in files.items():
                head = f'--{boundary}\r\nContent-Disposition: form-data; name="{key}"; filename="{filename}"\r\n\r\n'
                parts.append(head.encode() + content + b"\r\n")
            data = b"".join(parts) + f"--{boundary}--\r\n".encode()
            headers["content-type"] = f"multipart/form-data; boundary={boundary}"
        elif body is not None:
            data = json.dumps(body).encode()
            headers["content-type"] = "application/json"
        request = urllib.request.Request(self.url + route, data=data, method=method, headers=headers)
        with urllib.request.urlopen(request) as response:
            return json.load(response)


def placeholders(shown):
    """A record with the values only its instance has replaced by the names the bench's Galaxy fills in."""
    number = pathlib.Path(shown["file_name"]).stem.removeprefix("dataset_")
    files = str(pathlib.Path(shown["file_name"]).parent.parent)
    named = {
        "id": "{id}",
        "dataset_id": "{dataset_id}",
        "history_id": "{history_id}",
        "creating_job": "{job}",
        "uuid": "{uuid}",
        "drs_id": "{drs_id}",
        "create_time": "{create_time}",
        "update_time": "{update_time}",
        "permissions": {key: ["{role}"] for key in shown["permissions"]},
        "hashes": [{**entry, "id": "{number}"} for entry in shown["hashes"]],
    }
    text = json.dumps({key: named.get(key, value) for key, value in shown.items()})
    for value, name in (
        (files, "{files}"),
        (shown["history_id"], "{history_id}"),
        (shown["id"], "{id}"),
        (f"/datasets/{number}/", "/datasets/{number}/"),
        (f"dataset_{number}.dat", "dataset_{number}.dat"),
    ):
        text = text.replace(value, name)
    return json.loads(text)


def record(name, *options):
    settings = dict(zip(options[::2], options[1::2]))
    galaxy = Galaxy(settings.get("--url", "http://localhost:8080/"))
    head = subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True, check=True).stdout.strip()
    version = galaxy.call("GET", "version")
    origin = f"galaxy@{head}, Galaxy {version['version_major']}, /api/datasets/<id> after an upload through tools/fetch"
    history = galaxy.call("POST", "histories", {"name": f"bench {name}"})["id"]
    uploaded = []
    entries = [
        entry
        for entry in dataset_files(name)
        if settings.get("--extension", entry["path"].suffix.lstrip(".")) == entry["path"].suffix.lstrip(".")
    ]
    for entry in entries:
        path = entry["path"]
        target = {
            "destination": {"type": "hdas"},
            "elements": [
                {"src": "files", "ext": path.suffix.lstrip("."), "dbkey": entry.get("dbkey", "?"), "name": path.name}
            ],
        }
        body = {"history_id": history, "targets": json.dumps([target]), "auto_decompress": "false"}
        made = galaxy.call("POST", "tools/fetch", body, {"files_0|file_data": (path.name, path.read_bytes())})
        uploaded.append((path, entry["fixture"], made["outputs"][0]["id"]))
    for path, fixture, dataset in uploaded:
        shown = galaxy.call("GET", f"datasets/{dataset}")
        while shown["state"] not in ("ok", "error", "failed_metadata"):
            time.sleep(1)
            shown = galaxy.call("GET", f"datasets/{dataset}")
        if shown["state"] != "ok":
            raise SystemExit(f"{path.name} is {shown['state']} in Galaxy")
        waited = 0
        while not shown["hashes"] and waited < HASH_WAIT:
            time.sleep(1)
            waited += 1
            shown = galaxy.call("GET", f"datasets/{dataset}")
        write(fixture, merged(fixture, record_source=origin, record=placeholders(shown)))


def datatypes():
    from galaxy.datatypes.data import Text

    text = sorted(
        extension for extension, datatype in registry().datatypes_by_extension.items() if isinstance(datatype, Text)
    )
    write(
        BENCH / "galaxy_text_datatypes.json",
        {
            "source": source(DATATYPES_CODE),
            "selection": "extensions whose datatype is galaxy.datatypes.data.Text in datatypes_conf.xml.sample",
            "extensions": text,
        },
    )


def plugins(name):
    from galaxy.visualization.plugins.config_parser import PluginConfigParser

    definition = json.loads((BENCH / name / "cases.json").read_text())
    origin = source(PLUGINS_CODE)
    for key, entry in definition["visualizations"].items():
        xml = BENCH / name / entry["file"]
        config = PluginConfigParser().parse_file(str(xml))
        shown = {"name": key, "description": config.get("description"), "html": config.get("name")}
        shown.update({field: config.get(field) for field in ("settings", "tracks", "specs")})
        write(xml.with_suffix(".galaxy.json"), {"source": origin, "plugin": shown})


if __name__ == "__main__":
    if os.environ.get("PYTHONHASHSEED") != "0":
        os.execve(sys.executable, [sys.executable, *sys.argv], {**os.environ, "PYTHONHASHSEED": "0"})
    command, *rest = sys.argv[1:]
    {"metadata": metadata, "datatypes": datatypes, "plugins": plugins, "record": record}[command](*rest)
