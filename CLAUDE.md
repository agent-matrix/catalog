# agent-matrix/catalog — notes for Claude Code

This repository is the source catalog behind [MatrixHub](https://www.matrixhub.io): MCP servers, agents and tools as `manifest.json` files plus one root `index.json` that the database import reads.

## Layout

- `servers/`, `agents/`, `tools/` hold two kinds of entries.
  - **Registry entries** are two levels deep (`servers/<group>/<variant>/manifest.json`). They are generated weekly from the official MCP Registry by `.github/workflows/sync.yml`, so never edit them by hand: the next sync overwrites them.
  - **Community entries** are one level deep (`servers|agents|tools/<slug>/manifest.json` + `index.json`). They come from issue submissions or maintainers, and `include_community` in `scripts/sync_from_context_forge.py` adds them to `index.json` on the next sync.
- `servers/ibm-context-forge/` is written only by `.github/workflows/addons.yml`.
- `index.json` is the root index the database import reads. It is a small header (counts, timestamps and a list of shards with their sha256); the rows live in `index/<type>-<hex>.json`. A row's shard is fixed by the first hex digit of sha1(manifest_path), so rows never move between shards. Read and write it only through `scripts/catalog_index.py` (`load`/`save`, or the `shard`, `check` and `export` commands), never by hand.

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

## Index format

The registry harvest produced a 207 MB `index.json`, over GitHub's 100 MB file limit, so the weekly sync failed from September 2026 until the index was sharded. The harvester (agent-matrix/mcp_ingest) still writes one big `index.json` locally; `sync.yml` runs `catalog_index.py shard` before anything is committed. Readers: `scripts/populate_aiven_from_catalog.py` and `src/services/ingest.py` in agent-matrix/matrix-hub follow the shards and verify their checksums.
