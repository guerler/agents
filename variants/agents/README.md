# Agents

Agents the scenario suite runs in place of Olit's session, named in `agents.json` and selected by `OLIT_EVAL_AGENT`.
An entry names its `session` file and, optionally, a `design`, which the build gives the file as the constant
`__DESIGN__` together with the agent's name. The session is built against the checkout in `OLIT_ROOT`, as if it sat
beside Olit's own loop in `core/src/agent/`, or beside Olit's flavor in `olit/src/agent/` when the entry says
`"beside": "olit/src/agent"`. An entry's `overlay` folder is laid over that folder: its files take the place of the
checkout's files of the same name. Every agent speaks the same JSON lines and `--describe` as Olit's
`dist/session.mjs` (see [the scenarios README](../../evals/scenarios/README.md#how-it-runs)).

```bash
OLIT_EVAL_AGENT=minimal python3 src/scenarios/run.py viz- --model js2-gpt-oss-120b --repeat 3
```

[BenchAge](../../evals/benchage/README.md) compares them with Olit on a named set of scenarios.

| Agent | What it is |
|---|---|
| `minimal` | pi-agent-core's loop with the Galaxy operations of Olit's checkout (galaxy-ops, core's and Olit's own), Olit's model connection and a short prompt. No record, guards, skills, `run_python`, follow-ups or restarts. |
| `minimal+data` | `minimal+composition` with core's `download_dataset`. |
| `minimal+visualizations` | `minimal` with Olit's paragraph on visualizations in its prompt (`VISUALIZATION_TERM` in `olit/src/agent/prompt.ts`): they are not tools, and `list_visualizations` opens them. |
| `minimal+composition` | `minimal` with core's `run_python` and `upload_file`. |
| `olit-without-terms` | Olit with the terms section left out of its prompt, which holds the paragraph on visualizations. |
| `olit-without-catalog-hint` | Olit without the hint it adds to a tool search that names a visualization. |
| `olit-without-routing` | Olit without both. |
| `olit-subset` | Olit with the tools its `withhold` design names withheld. |
| `olit-0.0.20` | Olit 0.0.20's agent on the current checkout and flavor (see [its README](olit-0.0.20/README.md)). |
| `smolagents` | smolagents' `ToolCallingAgent` in Pyodide, with the operations, model connection and short prompt `minimal` has. Its Python packages are pinned in `packages.json` and kept in `build/wheels/`. |
| `smolagents+data` | `smolagents` with the tools `minimal+data` adds. |

`minimal/session.ts` takes `prompt`, a list of sections from Olit's prompt added after its own: `visualizations`,
and `tools`, core tools added to its operations: `run_python`, `download_dataset`, `upload_file`,
`recommend_biocontainer`. `smolagents/session.ts` takes the same `tools`.
`olit/session.ts` runs Olit's own flavor and takes `without`, the layers it leaves out: `terms`, `catalog-hint` and
`placed-hint`.
