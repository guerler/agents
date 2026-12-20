"""Where a Vega-Lite artifact places its marks, laid out by Olit's own Vega on the datasets it reads from Galaxy."""

import json
import pathlib
import re
import subprocess
import tempfile

from shared import subject

DRAWN = pathlib.Path(__file__).resolve().with_name("drawn.mjs")
DISPLAYED = re.compile(r"/api/datasets/([^/?]+)/display")
POSITIONS = ("x", "y")
SECONDS = 120


def _encoded_positions(node, found=None):
    """The position channels any view of the spec encodes with a field."""
    found = set() if found is None else found
    if isinstance(node, dict):
        encoding = node.get("encoding")
        if isinstance(encoding, dict):
            found.update(c for c in POSITIONS if isinstance(encoding.get(c), dict) and encoding[c].get("field"))
        for value in node.values():
            _encoded_positions(value, found)
    elif isinstance(node, list):
        for value in node:
            _encoded_positions(value, found)
    return found


def _placed(spec, files):
    """How many drawn data items have an x and a y position, as Olit's own Vega lays the spec out."""
    done = subprocess.run(
        ["node", str(DRAWN), str(subject.root())],
        input=json.dumps({"spec": spec, "files": files}),
        capture_output=True,
        text=True,
        timeout=SECONDS,
    )
    lines = done.stdout.strip().splitlines()
    return json.loads(lines[-1]) if lines else {"error": done.stderr.strip() or "the layout gave no answer"}


def unplotted(spec, galaxy):
    """Why the spec draws nothing where it encodes a position, or nothing when it draws every one it encodes."""
    encoded = _encoded_positions(spec)
    problems = []
    if encoded:
        with tempfile.TemporaryDirectory() as folder:
            files = {}
            for dataset_id in set(DISPLAYED.findall(json.dumps(spec))):
                path = pathlib.Path(folder) / dataset_id
                path.write_bytes(galaxy.call(f"api/datasets/{dataset_id}/display", raw=True))
                files[dataset_id] = str(path)
            answer = _placed(spec, files)
        if answer.get("error"):
            problems.append(f"does not draw: {answer['error']}")
        else:
            placed = answer.get("placed") or {}
            problems.extend(f"encodes {c} but places no mark on {c}" for c in sorted(encoded) if not placed.get(c))
    return problems
