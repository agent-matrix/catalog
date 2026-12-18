---
name: catalog-health
description: Check whether the MatrixHub catalog pipeline is healthy, from GitHub syncs to the database import to the live API. Use when asked if the catalog is up to date, why entries are missing, or how the syncs are doing.
---

# Catalog health check

Read-only. Report findings and change nothing unless asked.

1. **Catalog**: call the `catalog_stats` MCP tool. Report `generated_at` (an index older than about 8 days means syncs are failing), counts by type, and community entries not yet indexed.
2. **Sync workflows** in agent-matrix/catalog (`sync.yml` for the registry, Mondays; `addons.yml` for IBM, Tuesdays; `add-server-from-issue.yml` for submissions):
   `gh api "repos/agent-matrix/catalog/actions/workflows/<file>/runs?per_page=5" --jq '.workflow_runs[] | "\(.created_at[0:10]) \(.event) \(.conclusion)"'`
   For a failure, read the failing step from `.../actions/runs/<id>/jobs` and the job log (`.../actions/jobs/<job>/logs`), and quote the error line.
3. **Database import** (agent-matrix/matrixhub-db, `sync-db-from-catalog.yml`): look at the last run's conclusion and the populator's `inserts / updates / skipped / errors` line.
4. **Live API**, with a few requests only:
   - `curl -s https://api.matrixhub.io/health?check_db=true`
   - `curl -s "https://api.matrixhub.io/catalog?type=<t>&limit=1"` → `.total` for mcp_server, agent and tool.
   Compare the totals with the index counts. Remember that the index counts every version, while the API shows what has been imported.
5. **Summary**: say whether each stage works, the first broken stage, and the evidence for it. Never trigger syncs, deploys or imports without the user's go-ahead. A full Hub re-sync (`POST /remotes/sync`) overloaded the production API on 2026-12-18, so never call it.
