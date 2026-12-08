"""What the config benchmark takes from Galaxy, regenerated with Galaxy's own code.

Run with a Galaxy checkout's Python from its root; outputs record the Galaxy commit that last changed the code used.
It runs with PYTHONHASHSEED=0, since some metadata (PDB chain ids) is built from sets.

    cd ~/galaxy && .venv/bin/python ~/agents/src/bench/galaxy.py metadata kepler
    cd ~/galaxy && .venv/bin/python ~/agents/src/bench/galaxy.py metadata kepler --ref e96d49e8416 --extension geojson
    cd ~/galaxy && .venv/bin/python ~/agents/src/bench/galaxy.py datatypes
    cd ~/galaxy && .venv/bin/python ~/agents/src/bench/galaxy.py plugins igv

--ref takes Galaxy's datatypes package and datatypes config from that commit's git objects, without checking it out.

metadata:  each dataset's `<file>.galaxy.json`: what set_meta and set_peek store for the datatype of its extension,
           as /api/datasets/<id> shows the metadata, misc_blurb and peek
datatypes: galaxy_text_datatypes.json, the extensions Galaxy previews as text
plugins:   each pinned XML's `<name>.galaxy.json`, the fields of /api/plugins/<name> Olit reads
"""

import importlib.abc
import importlib.util
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import types

sys.path[:] = ["lib", "test/unit/data/datatypes"] + [
    entry for entry in sys.path if pathlib.Path(entry or ".").resolve() != pathlib.Path(__file__).resolve().parent
]

BENCH = pathlib.Path(__file__).resolve().parents[2] / "evals" / "bench"
DATATYPES_CODE = ["lib/galaxy/datatypes", "lib/galaxy/config/sample/datatypes_conf.xml.sample"]
PLUGINS_CODE = ["lib/galaxy/visualization/plugins"]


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


def metadata(name, *options):
    settings = dict(zip(options[::2], options[1::2]))
    config, origin = at(settings["--ref"]) if "--ref" in settings else (DATATYPES_CONFIG, source(DATATYPES_CODE))
    from galaxy.model.metadata import FileParameter
    from util import MockDataset

    datatypes = registry(config)
    definition = json.loads((BENCH / name / "cases.json").read_text())
    files = [
        BENCH / name / "datasets" / (value if isinstance(value, str) else value["file"])
        for value in definition["datasets"].values()
    ]
    wanted = [file for file in files if settings.get("--extension", file.suffix.lstrip(".")) == file.suffix.lstrip(".")]
    for file in wanted:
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
        write(pathlib.Path(f"{file}.galaxy.json"), {"source": origin, "dataset": fields})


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
    {"metadata": metadata, "datatypes": datatypes, "plugins": plugins}[command](*rest)
