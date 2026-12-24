"""What a run records about where it came from: the repository's commit and its uncommitted bench files, the versions
it ran with, the files it read by hash, and its gzipped snapshot."""

import gzip
import pathlib
import platform
import shutil
import subprocess

from benchops.generated import sha256

REPO = pathlib.Path(__file__).resolve().parents[2]
SNAPSHOTS = REPO / "artifacts" / "benchops" / "snapshots"


def uncommitted():
    """The bench's own files that differ from its commit, untracked ones included."""
    listed = subprocess.run(
        [
            "git",
            "-C",
            str(REPO),
            "status",
            "--porcelain",
            "--",
            "evals/benchops",
            "src/benchops",
            "variants/operations",
            "models.json",
        ],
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


def versions(agent, galaxy_api):
    node = subprocess.run(["node", "--version"], capture_output=True, text=True).stdout.strip()
    return {
        "bench": git_state(REPO),
        "agent": agent.versions(),
        "galaxy_api": sha256(galaxy_api),
        "node": node,
        "python": platform.python_version(),
    }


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
    return {"file": str(pathlib.Path(file).relative_to(REPO)), "sha256": sha256(pathlib.Path(file))}


def write_snapshot(out):
    SNAPSHOTS.mkdir(parents=True, exist_ok=True)
    snapshot = SNAPSHOTS / f"{out.name}.gz"
    with out.open("rb") as source, gzip.GzipFile(snapshot, "wb", mtime=0) as target:
        shutil.copyfileobj(source, target)
    return snapshot
