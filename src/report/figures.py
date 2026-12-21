#!/usr/bin/env python3
"""One SVG per chart of a built report page: legend and chart only, without title and description, on a transparent
background.

    python3 src/report/figures.py evals/reports/<name>.json

Reads artifacts/reports/<name>.html, as src/report/build.py writes it, and writes artifacts/reports/<name>/<chart>.svg,
its colours and fonts written onto the elements so it stands alone. Renders with the Playwright of the Olit checkout in
OLIT_ROOT.
"""

import argparse
import json
import os
import pathlib
import subprocess
import sys

HERE = pathlib.Path(__file__).resolve().parent
OUT = HERE.parent.parent / "artifacts" / "reports"


def figures(definition_path, out=OUT):
    """The SVG paths written for a report's charts."""
    name = pathlib.Path(definition_path).stem
    page = pathlib.Path(out) / f"{name}.html"
    problem = None
    if not page.exists():
        problem = f"{page} does not exist; build it with src/report/build.py first"
    elif not os.environ.get("OLIT_ROOT"):
        problem = "OLIT_ROOT is not set; it names the Olit checkout whose Playwright renders the page"
    else:
        done = subprocess.run(
            ["node", str(HERE / "figures.mjs"), str(page), str(pathlib.Path(out) / name)],
            capture_output=True,
            text=True,
        )
        problem = (done.stderr.strip() or done.stdout.strip()) if done.returncode else None
    if problem:
        sys.exit(problem)
    return json.loads(done.stdout)["written"]


def main():
    parser = argparse.ArgumentParser(description="One SVG per chart of a built report page.")
    parser.add_argument("definition", help="the report definition, evals/reports/<name>.json")
    args = parser.parse_args()
    for path in figures(args.definition):
        print(f"wrote {path}")


if __name__ == "__main__":
    main()
