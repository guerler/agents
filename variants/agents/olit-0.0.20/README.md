# olit-0.0.20

Olit's own agent as it was in 0.0.20 (orbit `df2e59f0`), before Olit ran Orbit's brain: its loop on pi-durable
(`runtime.ts`, `extension.ts`), prompt, guards, hints, notebook record, job watching and follow-ups, its Galaxy
tools and its ENA, GTN and skills tools. Carried over to run on the current checkout as an agent beside Olit:

- `core/` holds the modules of 0.0.20's `core/src/agent` the current checkout no longer has or has changed. They are
  laid over `core/src/agent` when the agent is built; everything else, such as the model connection, providers,
  Python, storage and the Galaxy client, is the current checkout's.
- Olit's flavor is the current one: its visualization operations, hints and prompt sections. `tools.ts` offers the
  flavor's `operations` with Galaxy's, which 0.0.20's flavor did not have.
- `describe.ts` reports in the current schema, its prompt blocks from the agent's own prompt module and its skills
  from the current corpus.
- `session.ts` speaks the current session protocol. A `turn`'s `confirm` is accepted and unused: this agent asks for
  no confirmations.
