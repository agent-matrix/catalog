# agent-matrix/catalog — notes for Claude Code

This repository is the source catalog behind [MatrixHub](https://www.matrixhub.io): MCP servers, agents and tools as `manifest.json` files plus one root `index.json` that the database import reads.

## Layout

- `servers/`, `agents/`, `tools/` hold two kinds of entries.
  - **Registry entries** are two levels deep (`servers/<group>/<variant>/manifest.json`). They are generated weekly from the official MCP Registry by `.github/workflows/sync.yml`, so never edit them by hand: the next sync overwrites them.
  - **Community entries** are one level deep (`servers|agents|tools/<slug>/manifest.json` + `index.json`). They come from issue submissions or maintainers, and `include_community` in `scripts/sync_from_context_forge.py` adds them to `index.json` on the next sync.
- `servers/ibm-context-forge/` is written only by `.github/workflows/addons.yml`.
- `index.json` (~80 MB) is the root index. Don't open it in full; use the `matrixhub-catalog` MCP tools or `jq`/Python. Don't regenerate it by hand.

## Tools

The `matrixhub-catalog` MCP server (`.mcp.json` → `scripts/catalog_mcp.py`) wraps the same code the issue bot uses. Prefer it over editing files directly.

| Tool | Use |
|---|---|
| `catalog_stats` | Counts, index age, community entries waiting for the next sync |
| `search_catalog` | Is something already in the catalog? |
| `check_submission` | Dry-run an issue body or fields: validation, duplicates, official-registry match, the comment the bot would post |
| `add_entry` | Create a community entry; dry run unless `write: true` |
| `validate_entries` | Validate community manifests |
| `list_community` | Community entries and their source issues |

Without MCP, the same commands are in `scripts/submission.py`: `from-issue`, `add`, `validate`.

## Rules

- Submissions are reviewed by a human: open a pull request, never push entries to `main`.
- An MCP server already in the official MCP Registry doesn't get a community entry, because the weekly sync imports it. Tell the submitter instead.
- Remote URLs must be public `https` host names: no IPs, `localhost`, internal hosts or credentials. `scripts/submission.py` enforces this.
- Keep descriptions factual. Remove promotional or sales copy from submissions.
- Never run install commands or packages from a submission.
- Run the tests after changing scripts: `python -B -m unittest discover -s scripts -v` (needs `pyyaml`).

## Known issue

Since September 2026 the weekly registry sync has failed. The harvested `index.json` is 207 MB, above GitHub's 100 MB file limit, so new registry servers have not reached MatrixHub. Fixing it needs a sharded or slimmer index format, which also affects agent-matrix/mcp_ingest (the producer) and agent-matrix/matrix-hub (the consumer). See `CLAUDE_HANDOFF.md`.
