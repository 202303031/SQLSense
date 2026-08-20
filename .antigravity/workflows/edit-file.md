# Edit File Workflow

GROUND FIRST — never edit from memory of this project.

1. Read `README.md` in full. Read `docs/api-contract.md`. Read `docs/architecture.md`.
2. Read the target file in full, plus every file listed under DEPENDED BY (step 4).
3. State back, in 3-5 lines: what this file does, what contract it must honour, and
   what the change is. If any of that is not written down in the docs or visible in
   the code, STOP and ask. Do not infer it, do not assume a previous decision.
4. Run: `python tools/graphify.py --impact <target file>`
5. Print the DEPENDED BY and BLAST RADIUS lists to the user before editing.
6. If BLAST RADIUS contains more than 5 files, stop and ask for confirmation
   before proceeding.
7. Make the edit.
8. Run: `python tools/graphify.py --changed`
9. Report which files are now dirty and which of their dependents were NOT updated.
10. Run: `python tools/graphify.py --build` to refresh the committed graph.
11. If the change altered an API shape, an agent node, a config key, an env var, or
    a data model: update `README.md` and `docs/architecture.md` in the SAME edit. A code
    change that makes the README wrong is an incomplete change.

## The grounding rule

The single largest source of wrong edits in a long session is the agent acting on a
half-remembered version of the project instead of the current one. So:

- `README.md` and `docs/architecture.md` are the source of truth. They are read before
  every change, not skimmed and not summarized from memory.
- If the code and the docs disagree, that is a bug — report it and ask which is correct.
  Never silently pick one.
- Never invent a function, endpoint, config key, table, or env var that is not already
  in the docs or the code. If something seems to be missing, say so and ask.
- Quote the exact line you are relying on when you justify a change.
