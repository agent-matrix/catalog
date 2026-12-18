# agent-matrix/catalog — Claude Code

@AGENTS.md

## Claude Code specifics

- The `matrixhub-catalog` MCP server loads from `.mcp.json` when Claude Code starts in this repository; approve it once.
- Skills in `.claude/skills/`:
  - `add-catalog-entry`: add an entry (maintainers), or build a submission link (contributors).
  - `triage-submissions`: go through open submission issues one by one.
  - `catalog-health`: check the pipeline from the GitHub syncs to the live API.
