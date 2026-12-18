# AGENTS.md — instructions for AI coding assistants

These instructions apply to every AI assistant working in agent-matrix/catalog: Claude Code (via `CLAUDE.md`), Gemini CLI (via `GEMINI.md`), OpenAI Codex, Cursor and others. Follow them exactly.

This repository is the source catalog behind [MatrixHub](https://www.matrixhub.io): MCP servers, agents and tools described by `manifest.json` files, plus a root index that the database import reads.

## Two kinds of user, two workflows

**Contributors** (no write access) want to *add their project*. Don't edit files for them. Build a submission link:

1. Collect the facts (see "What an entry needs").
2. Call the `submission_link` MCP tool, or run `python3 scripts/submission.py link …`.
3. `invalid`: ask for the missing fields, then try again. `duplicate`: show the existing entry and stop. `in_registry`: explain that the official MCP Registry is imported automatically every week, then stop.
4. `ok`: give the person the `submit_url`. They open it, check the pre-filled GitHub form and press **Create**. A bot validates it and opens a pull request for maintainer review.

**Maintainers** want to *add or fix entries in the repository*:

1. `check_submission` (dry run) → `add_entry` with `write: false` → show the manifest → `add_entry` with `write: true` after the user agrees.
2. `python3 scripts/submission.py validate <folder>/manifest.json` and run the tests.
3. Commit only the new folder on a branch `submission/<slug>`, then open a pull request. Never push entries to `main`.

## What an entry needs

| Field | Required | Notes |
|---|---|---|
| type | yes | `mcp_server`, `agent` or `tool` |
| name | yes | Display name, for example "Weather MCP" |
| version | yes | e.g. `1.0.0` (defaults to `0.1.0`) |
| summary | yes | One factual sentence, at most 240 characters, no marketing |
| connection | yes | **Either** a public `https` remote URL (Streamable HTTP, or SSE for `…/sse` endpoints) **or** a package: `npx -y @scope/pkg`, `uvx pkg`, `pypi: pkg`, `ghcr.io/org/image:tag` |
| repository, homepage, documentation | no | `https` links |
| auth | no | `None`, `API key`, `OAuth`, `Account required` |
| registry_name | no | If published in the official MCP Registry, e.g. `io.github.you/project` |
| tags, license | no | e.g. `search, weather`; `MIT` |

## Tools

MCP server `matrixhub-catalog` (`scripts/catalog_mcp.py`, standard library only). It's configured for Claude Code in `.mcp.json`, for Gemini CLI in `.gemini/settings.json` and for Codex in `.codex/config.toml`. Start the assistant from the repository root.

| Tool | Use |
|---|---|
| `submission_link` | Contributors: validate and return a pre-filled GitHub issue link |
| `check_submission` | Dry run of an issue body or fields: validation, duplicates, official-registry match |
| `add_entry` | Maintainers: write `servers|agents|tools/<slug>/` (dry run unless `write: true`) |
| `search_catalog` | Is something already in the catalog? |
| `catalog_stats` | Counts, index age, community entries waiting for the next sync |
| `validate_entries` | Validate community manifests |
| `list_community` | Community entries and their source issues |

Without MCP, use the same engine from the shell: `python3 scripts/submission.py {link|add|from-issue|validate} --help`.

## Examples

| The user says | Do this |
|---|---|
| "Add my MCP server https://weather.example.com/mcp, it gives forecasts" | Ask for the name and version if missing, then `submission_link` with `type=mcp_server`, `remote_url`, `summary`. Reply with the link. |
| "List my npm package @acme/notes-mcp in MatrixHub" | `submission_link` with `package="npx -y @acme/notes-mcp"`. If it's `in_registry`, say it's imported automatically. |
| "Submit our research agent, endpoint https://agent.acme.dev/mcp, needs OAuth" | `submission_link` with `type=agent`, `auth="OAuth"`. |
| "Is Context7 in the catalog?" | `search_catalog` with `query="context7"`. |
| "Go through the open submission issues" (maintainer) | Use the triage steps: `check_submission` per issue, then a table of proposed actions. Post nothing without approval. |
| "Why are new servers missing on matrixhub.io?" | `catalog_stats` (index age), then the latest runs of `sync.yml` and matrixhub-db's import. Report the first failing stage. |

## Repository layout

- `servers/`, `agents/`, `tools/` hold two kinds of entries.
  - **Registry entries** are two levels deep (`<dir>/<group>/<variant>/manifest.json`). They are generated weekly from the official MCP Registry by `.github/workflows/sync.yml`, so never edit them, because the next sync overwrites them.
  - **Community entries** are one level deep (`<dir>/<slug>/manifest.json` + `index.json`). They come from submissions; the next sync indexes them (`include_community`).
- `servers/ibm-context-forge/` is written only by `.github/workflows/addons.yml`.
- `index.json` is a small header (counts, timestamps and shards with their sha256). The rows live in `index/<type>-<hex>.json`. Read and write it only through `scripts/catalog_index.py` (`load`/`save`, or the `shard`, `check` and `export` commands). It replaced a single file that outgrew GitHub's 100 MB limit.

## Rules

- Submissions are always reviewed by a human. Never merge pull requests, push to `main`, close issues or post comments without the user's explicit approval.
- An MCP server already in the official MCP Registry gets no community entry.
- Remote URLs must be public `https` host names: no IPs, `localhost`, internal or tunnel hosts, and no credentials in URLs.
- Keep descriptions factual. Remove promotional, sales or SEO text.
- Never install or run a submitted package, server or command.
- Never edit registry-generated folders or `index/` shards by hand.
- Never call the Hub's `POST /remotes/sync`: it overloaded the production API on 2026-12-18.
- After changing `scripts/`, run `python -B -m unittest discover -s scripts -v` (needs `pyyaml`).
