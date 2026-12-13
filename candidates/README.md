# Candidate operations

Each `.ts` file here is a galaxy-ops Operation written as if it sat in Olit's `olit/src/agent/operations/`: it
imports `./common`, `./vega`, `@galaxyproject/galaxy-ops/browser`, `@galaxyproject/orbit-browser/agent` and `zod`
exactly as Olit's own operations do. Adopting one in Olit is copying the file there and registering its operation in
`OLIT_OPERATIONS`.

A candidate takes the place of Olit's operation of the same name in the bench; everything else, and the grading, stays
as it is. `candidates.json` names each candidate:

- `files`: the operation files, relative to this folder.
- `plugin`: the bench it runs on.
- `cases`: `native` grades with the cases' `native` entries, which state what a native spec can and cannot do.
- `supplied`: operations the bench calls for each dataset and shows the model as calls already made; the model never
  calls them itself.

Run a candidate, or replay recorded answers through it without a model:

```bash
export OLIT_ROOT=~/orbit/browser
python3 src/bench/run.py --plugin vega --candidate native-plain --model or-gpt-oss-120b --repeat 3
python3 src/bench/replay.py artifacts/bench/<snapshot>.jsonl.gz --candidate native-plain
```

`--candidate` also takes a path to a single `.ts` file. Snapshots of candidate runs are named `<plugin>@<candidate>`.
