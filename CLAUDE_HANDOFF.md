# Claude Code handoff — MatrixHub catalog sync and freshness

Updated 2026-12-17 · [PR #82](https://github.com/agent-matrix/catalog/pull/82) · implementation `b6d9b8c` · base `2f90b60`

Continue on `fix/catalog-sync-and-submissions` while #82 is open. The goal is to merge healthy scheduled catalog changes once, then show genuinely new entries on [the dashboard](https://www.matrixhub.io/catalog). The PR covers the catalog repository. Production ingestion and the frontend still need investigation.

**Scope agreed with the maintainer** — keep the repair in review. Leave the 29 prior bot PRs and ten submissions open. No merge, bulk cleanup, production changes or live workflow dispatch was authorized. Keep community submissions under human review even when the issue workflow creates their PRs.

## Start here

From a clean checkout of agent-matrix/catalog with GitHub CLI authenticated, inspect the current state before changing files.

```bash
gh pr view 82 --json state,headRefName,headRefOid,mergeable,statusCheckRollup
gh pr checkout 82
gh pr diff 82 --name-only
gh run list --workflow sync.yml --limit 12
gh run list --workflow addons.yml --limit 12
python3 -m venv /tmp/matrixhub-catalog-venv
source /tmp/matrixhub-catalog-venv/bin/activate
python -m pip install httpx pyyaml
python -B -m unittest discover -s scripts -v
```

If #82 has merged, start any follow-up from the latest main. Use a disposable checkout for generator tests because the generator modifies the root index and manifests. Do not execute install commands from submitted manifests.

## What was verified

- All 29 older open PRs were weekly IBM snapshots. GitHub reported them unmergeable at inspection. [#81](https://github.com/agent-matrix/catalog/pull/81) used the September registry baseline and lacked the newer `servers/mcp-server-overleaf/manifest.json` index entry. Its type counts missed 136 IBM rows. Rebuild on current main before comparing older snapshots.
- The root index on the inspected main had a September 14 generation timestamp and 174,337 active manifests. The live dashboard showed 88,847 entries. All ten recent rows showed four months, with one repeated display name. Counts can differ by entity definition, filtering or import failure. The gap alone cannot identify the cause.
- Four unit tests passed. Local checks also parsed workflow YAML and syntax-checked shell and embedded JavaScript. Replaying #81's 136 IBM index rows with synthetic manifest bodies gave 174,473 active manifests, preserved Overleaf, produced a byte-identical second run and survived a simulated registry rebuild. These are historical fixture expectations, not permanent totals. Live harvesting and GitHub merge behavior remain unverified.

## 1. Finish catalog automation first

1. Inspect the first failed or missing registry run after September 14. Use `gh run view RUN_ID --log-failed` for failures. Record the failing step and last successful commit. Check the registry fetch, disk usage, validation, push and merge separately.
2. Review `.github/workflows/sync.yml` and `addons.yml` in the workflows directory. They now share a concurrency group, use separate stable branches per source and trigger type, and request squash auto-merge pinned to the generated SHA. Verify allowed actions, squash/auto-merge settings, branch rules, required checks and token permissions. Confirm required checks actually start for bot PRs. Never bypass reviews. Manual registry runs can still push directly by default. A limited harvest is unsafe for publishing.
3. Exercise `scripts/sync_from_context_forge.py` and extend `scripts/test_context_forge.py`. Cover partial upstream responses, duplicate IDs, collisions, explicit pruning and changes to existing manifests. Verify the registry harvest preserves the actual IBM files and independently submitted entries as well as index rows. Check that the generated diff contains only expected catalog data.
4. Test repeated schedules with an open PR, a changed base, and an unchanged source. A shared lock ends when the job finishes, so an outstanding auto-merge can still conflict with the next writer. Ensure the PR is refreshed from current main, no second PR is created, and no blocked or stale revision merges. Check that a no-change run does not leave an obsolete PR eligible for merge.
5. The issue workflow now handles edited files and corrected action outputs. Local parsing produced payloads for #80, #79, #76, #67, #52, #51 and #13. Review #66, #56 and #21 manually for transport and package details. Check provenance and duplicates for all ten. A server folder alone does not ensure root index inclusion. Test that accepted submissions reach the index and survive the next harvest.

## 2. Trace one entry through MatrixHub

Use [agent-matrix/matrix-hub](https://github.com/agent-matrix/matrix-hub). Start with a newly added manifest ID and path from a merged index diff. Record the source commit, import time, database row, API result and rendered card. Find the first place the entry disappears.

- Inspect `src/config.py`, `src/app.py`, `src/workers/scheduler.py` and `src/services/ingest.py`. The built-in scheduler defaults off. Determine whether production uses an external worker before enabling another scheduler. Verify `CATALOG_REMOTES`, `INGEST_SCHED_ENABLED`, `INGEST_INTERVAL_MIN`, last successful import, fetch/validation errors and cache freshness. Keep credentials and raw environment dumps out of reports.
- Confirm the deployed frontend repository and actual dashboard request. The backend list route in `src/routes/catalog_list.py` orders by creation time. Its use by the live page is unconfirmed. Compare raw API output with the UI before changing the query.
- Define “Recently added” by first successful import of a logical entity. Preserve first-seen time across repeated imports. Track content changes separately. Verify identity across versions and transports before deduplicating, then sort newest first with a stable tie-breaker and limit to ten. Show last successful ingestion separately from browser refresh time.
- Test one new entity, a changed version, two transports, an unchanged reimport and a failed import. Only the new entity should advance the additions list. A failed import must preserve the previous success timestamp. Check the homepage separately because its featured section uses ranking.

## Completion evidence

Report the workflow run and merged SHA when available, validation results, before/after counts by type, and one ID traced through ingestion to the dashboard. List any remaining access gaps. Prepare a comparison of older PRs against the refreshed snapshot before proposing cleanup. Keep unrelated production changes separate from #82.
