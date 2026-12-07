"""The harness. Its modules import `settings`, `subject` and `description` as top-level modules from this folder,
put on the path here."""

import pathlib
import sys

HERE = str(pathlib.Path(__file__).resolve().parent)
if HERE not in sys.path:
    sys.path.insert(0, HERE)
