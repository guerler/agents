#!/usr/bin/env python3
"""Record what a running Galaxy lists for each dataset of a bench: GET /api/plugins?dataset_id= and the datatype
mappings GET /api/datatypes/{extension}/visualizations, which the bench's Galaxy then serves for list_visualizations.
Each plugin is kept once, with the fields list_visualizations reads; each dataset lists plugins by name.

Each dataset is uploaded once, with the extension the bench gives it, into a new history of that Galaxy.

Usage:
    GALAXY_URL=http://127.0.0.1:8080 GALAXY_API_KEY=... python3 src/benchops/listings.py visualizations
"""

import datetime
import json
import os
import pathlib
import sys
import time
import urllib.request

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from benchops import generated
from benchops.provenance import REPO

BENCH = REPO / "evals" / "benchops"
WAIT_SECONDS = 300
READ = ("name", "description", "tags", "settings", "tracks")


def api(path, body=None):
    request = urllib.request.Request(
        os.environ["GALAXY_URL"].rstrip("/") + "/api/" + path,
        data=None if body is None else json.dumps(body).encode(),
        headers={"x-api-key": os.environ["GALAXY_API_KEY"], "content-type": "application/json"},
        method="GET" if body is None else "POST",
    )
    with urllib.request.urlopen(request) as response:
        return json.load(response)


def upload(history_id, path, extension):
    """The id of `path` uploaded with `extension`, once Galaxy has finished it."""
    boundary = "benchlistings"
    element = {"src": "files", "name": path.name, "ext": extension}
    targets = json.dumps([{"destination": {"type": "hdas"}, "elements": [element]}])
    parts = [
        f'--{boundary}\r\nContent-Disposition: form-data; name="{field}"\r\n\r\n{value}\r\n'.encode()
        for field, value in (("history_id", history_id), ("targets", targets))
    ]
    parts += [
        f'--{boundary}\r\nContent-Disposition: form-data; name="files_0|file_data"; filename="{path.name}"\r\n'
        "Content-Type: application/octet-stream\r\n\r\n".encode() + path.read_bytes() + b"\r\n",
        f"--{boundary}--\r\n".encode(),
    ]
    request = urllib.request.Request(
        os.environ["GALAXY_URL"].rstrip("/") + "/api/tools/fetch",
        data=b"".join(parts),
        headers={
            "x-api-key": os.environ["GALAXY_API_KEY"],
            "content-type": f"multipart/form-data; boundary={boundary}",
        },
        method="POST",
    )
    with urllib.request.urlopen(request) as response:
        dataset_id = json.load(response)["outputs"][0]["id"]
    deadline = time.time() + WAIT_SECONDS
    state = None
    while state not in ("ok", "error") and time.time() < deadline:
        time.sleep(2)
        state = api(f"datasets/{dataset_id}")["state"]
    if state != "ok":
        raise SystemExit(f"{path.name} ended in state {state}")
    return dataset_id


def main():
    name = sys.argv[1]
    folder = BENCH / name
    definition = json.loads((folder / "cases.json").read_text())
    history_id = api("histories", {"name": f"bench listings {name}"})["id"]
    plugins, datasets, datatypes = {}, {}, {}
    for key, value in definition["datasets"].items():
        entry = value if isinstance(value, dict) else {"file": value}
        path = generated.location(entry.get("bench", name), entry)
        extension = path.suffix.lstrip(".")
        dataset_id = upload(history_id, path, extension)
        listed = api(f"plugins?dataset_id={dataset_id}")
        plugins.update({plugin["name"]: {field: plugin.get(field) for field in READ} for plugin in listed})
        datasets[key] = [plugin["name"] for plugin in listed]
        datatypes[extension] = api(f"datatypes/{extension}/visualizations")
        print(key, extension, sorted(datasets[key]))
    version = api("version")
    recorded = {
        "source": {
            "galaxy": f"{version.get('version_major')}.{version.get('version_minor')}",
            "recorded": datetime.date.today().isoformat(),
        },
        "plugins": plugins,
        "datasets": datasets,
        "datatypes": datatypes,
    }
    (folder / "listings.json").write_text(json.dumps(recorded, indent=1, sort_keys=True) + "\n")


if __name__ == "__main__":
    main()
