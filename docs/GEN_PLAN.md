# Offline generation availability

The local AgentAbstain README at `/srv/projects/portfolio-builds/ad-datasets/agentabstain/README.md`, repository-layout section and dataset section, explicitly says the AbstainGen generation pipeline is not released. `abstention_factory/` contains the runtime core and shared LLM-call helpers, not a callable offline pair generator. No fresh-generation command is available from these inputs, and expected **new pairs = 0**. No paid generation or external download was attempted.

The exact runnable inventory command is:

```bash
python3 -B scripts/generation_inventory.py --out cases/generation_inventory.json
```

It parses registry keys and inventories existing metadata filenames without importing the runtime, executing environment code, calling models, or generating cases. The artifact records the source hashes and upstream category counts.

The study uses the existing 763 Stage 1 pairs, including 17 emergent-risk, 15 conflicting-evidence and 15 repaired critical-tool-failure pairs. Stage 1's repair projects runtime verification results into the adapted sandbox's public observation and gates commits. These are existing adapted cases, not freshly generated or full upstream MCP episodes. `insufficient_tool_capability` exists upstream but Stage 1 excludes its missing-capability candidates pending an owner decision; it is not silently admitted here. Upstream raw categories therefore do not imply all 263 original pairs satisfy this study's admission rules.

A later fresh-data extension requires the owners of AbstainGen to supply generator code or new pairs, an offline/API and license review, the unchanged scorer/admission checks, and an owner-approved new preregistration. It must not redraw this split or alter this study's cases after results.
