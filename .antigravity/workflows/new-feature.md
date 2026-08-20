# New Feature Workflow

Follow this workflow for every new feature added to the project.

1. **Build** — implement the feature following the edit-file workflow for each file.
2. **Test** — write and run tests for the new feature.
3. **Graph** — run `python tools/graphify.py --changed` to see the blast radius.
4. **Update graph** — run `python tools/graphify.py --build` to refresh `docs/graph.mmd`.
5. **Summarize** — write a summary of the feature, what changed, and what tests were
   added. Include the `--changed` output.
