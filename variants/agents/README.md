# Agents

Agents the scenario suite runs in place of Olit's session, one folder each, named by `OLIT_EVAL_AGENT`. An
agent's `session.ts` is built against the checkout in `OLIT_ROOT`, as if it sat beside Olit's own loop in
`core/src/agent/`, and speaks the same JSON lines and `--describe` as Olit's `dist/session.mjs` (see
[the scenarios README](../../evals/scenarios/README.md#how-it-runs)).

```bash
OLIT_EVAL_AGENT=minimal python3 src/scenarios/run.py viz- --model js2-gpt-oss-120b --repeat 3
```

[BenchAge](../../evals/benchage/README.md) compares them with Olit on a named set of scenarios.

| Agent | What it is |
|---|---|
| `minimal` | pi-agent-core's loop with the Galaxy operations of Olit's checkout (galaxy-ops, core's and Olit's own), Olit's model connection and a short prompt. No record, guards, skills, `run_python`, follow-ups or restarts. |
