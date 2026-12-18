# Claude Code handoff — MatrixHub catalog sync and freshness

Updated 2026-12-18 · [PR #82](https://github.com/agent-matrix/catalog/pull/82) (`b6d9b8c`) with a stacked follow-up on branch `claude/dreamy-fermat-idu50s` · backend follow-up on agent-matrix/matrix-hub branch `claude/dreamy-fermat-idu50s`

The goal is to merge healthy scheduled catalog changes once, ingest them into the production database, and show genuinely new entries on [the dashboard](https://www.matrixhub.io/catalog).

**Scope agreed with the maintainer** — keep the repair in review. Leave the 29 prior bot PRs and the open submissions untouched. No merge, bulk cleanup, production change or live workflow dispatch was authorized. Community submissions stay under human review even when the issue workflow creates their PRs.

## Start here

```bash
git fetch origin claude/dreamy-fermat-idu50s && git checkout claude/dreamy-fermat-idu50s
python3 -m venv /tmp/catalog-venv && /tmp/catalog-venv/bin/pip install httpx pyyaml
/tmp/catalog-venv/bin/python -B -m unittest discover -s scripts -v
```

Use a disposable copy of `index.json` and the folders you need for generator experiments, because the scripts rewrite the root index. Do not execute install commands from submitted manifests.

## Repository settings (read via REST on 2026-12-18)

`allow_auto_merge` is false, squash, merge and rebase merges are allowed, `delete_branch_on_merge` is false and `allow_update_branch` is false. `main` is not protected (`protected: false`, no required status checks) and the repository has no rulesets. The Actions permissions endpoints were not readable from the session. Because auto-merge is disabled, the `gh pr merge --auto` step in #82 would have failed on every run. Because there are no required checks, and checks never start for pull requests pushed with `GITHUB_TOKEN`, the in-job validation is the only gate before a merge.

## What the follow-up changes

Each source now owns exactly one branch, `sync/registry` and `sync/context-forge`, for scheduled and manual runs alike, so a new run refreshes the open pull request from the current main instead of opening another one. Both workflows still share the `catalog-index-write` concurrency group. Instead of arming auto-merge, the job records the main commit it checked out and `scripts/sync_pr.py merge` squash-merges the generated SHA only if the pull request is open on the stable branch, its head is that SHA, main has not moved and the generated commit's only parent is the checked-out main; the merge call pins the SHA as well. A skipped merge, and any run that produces no change, calls `sync_pr.py quarantine`, which turns off auto-merge and converts the open sync pull request to a draft without closing it, so an obsolete snapshot cannot be merged by accident. A later run with a validated revision marks it ready again before merging.

Manual registry runs now open a pull request by default; direct pushes need `force_pull_request` unticked. A harvest with `limit_servers` other than 0 is validated but never published.

`preserve_addons` now restores every row of the previous index that the registry harvester did not write (judged by the manifest's `provenance.source`), not only IBM rows, and `include_community` indexes merged issue submissions at `servers/<slug>/manifest.json`. Both workflows apply the same overlay, so neither undoes the other. Invalid or duplicate submissions are logged as warnings and do not block IBM merges.

After a merge both workflows send `repository_dispatch` `catalog-updated` to agent-matrix/matrixhub-db, and the new `notify-db.yml` does the same for human merges that change `index.json`. This needs a `MATRIXHUB_DB_DISPATCH_TOKEN` secret with permission to dispatch on matrixhub-db; without it the steps only log a notice.

## Verified locally

All 28 tests in `scripts/` pass. They cover repeated runs, pruning, partial upstream responses, duplicate IDs, changed manifests, foreign files, every order of registry rebuild and IBM sync, disabled community rows, the merge guards against a moved head, moved main, wrong parent, wrong branch or fork, and the workflow invariants above. A replay on a copy of the real index with the live upstream catalog file and the real upstream tree (the Trees API was blocked in the session, so the tree came from a shallow clone) added 136 IBM rows and indexed three merged submissions that were missing from the index (`crawlconsole`, `revenue-scout`, `signaliz-mcp`), taking active manifests from 174,337 to 174,476. A simulated registry rebuild followed by the overlay reproduced that index exactly, and a second IBM run left it byte-identical. A 30-server registry harvest with the current mcp_ingest succeeded. Live GitHub merge behaviour remains unverified.

## Findings that still need a maintainer

Scheduled registry runs have failed every Monday since 2026-09-21 (check suites on the September 14 sync commit show a failed `sync` job each Monday and a successful IBM job each Tuesday). The failures carry no `::error::` annotation and pushed no branch, which points at the install or harvest step, but the logs were not readable from the session. Upstream, IBM's `mcp-servers/` tree now holds a single server, so the IBM sync keeps the older reference servers only because pruning is opt-in. The Wellness Project fix in `a51c861` edited a registry-generated manifest, which the next registry harvest will overwrite.

Production totals on 2026-12-18 were 54,104 MCP servers, 33,274 tools and 1,469 agents (88,847), against 86,733, 85,531 and 2,073 active manifests in the index. The index counts every version separately and holds about 60,600 distinct logical entities. Every MCP server and agent row in production was created on or before 2026-07-27 06:39, minutes after the July 27 catalog sync, whose index listed 52,740 servers, 52,195 tools and 1,411 agents. The populator processes index items in ID order (agents, then servers, then tools), so a run that stopped part-way through the tools matches the low tool count. Nothing newer was inserted, so the DB workflow has not completed an insert since then. The catalog never sent the `catalog-updated` dispatch that workflow listens for. Its schedule may also have been disabled for inactivity (its last commit was 2026-05-26), but that is unverified. The newest rows overall are test tools such as `tool:tool.probe` created on 2026-12-02 through the Hub's own write path.

The matrix-hub follow-up tracks first-seen time per logical entity, records the last successful import, adds `/catalog/recent` and `/catalog/sync-status`, makes the populator fetch new entries first, and fixes the in-process scheduler. Next steps are to read a failed Monday run log, check whether the matrixhub-db schedule is enabled and add the dispatch secret, deploy the Hub migration, run the DB sync once, and switch the dashboard to `/catalog/recent`. Compare the older bot pull requests against a refreshed snapshot before proposing any cleanup.
