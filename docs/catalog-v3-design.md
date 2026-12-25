# Agent-Matrix catalog on Hugging Face: architecture design

Dec 25, 2026 · @Ruslan Magana Vsevolodovna

## Recommendation

Move the generated registry data out of Git into one public Hugging Face dataset of Parquet shards. Keep GitHub for community entries, schemas and the sync code. Use a private Storage Bucket only for pipeline state.

The dataset repo is the canonical published catalog, because it gives versioned commits, rollback, the dataset viewer and remote queries. The bucket is mutable working space with no history, so it holds what the pipeline needs between runs and nothing a consumer depends on.

At 174,337 manifests the catalog is small data, likely tens to low hundreds of megabytes as Parquet (an estimate until measured). Publishing it needs no database, API service or queue. The bottleneck is file count and Git history, and both go away once a sync rewrites a few shard files in one commit instead of thousands of JSON files.

## Why the GitHub catalog stops scaling

The [agent-matrix/catalog](https://github.com/agent-matrix/catalog) README reports 174,337 active manifests as of December 2026: 86,733 MCP servers, 85,531 tools and 2,073 agents. Each is its own `manifest.json` in a directory tree, indexed by `index/<type>-<0-f>.json` shards that exist to stay under GitHub’s 100 MB file limit.

Git pays for every one of those files on every operation. A clone or fetch walks the full tree and its history, a weekly registry import commits thousands of small file changes, and history keeps every past version of every generated manifest. Sharding the index fixed the file size limit but not the file count.

Consumers pay too. MatrixHub reads `index.json` from `raw.githubusercontent.com`, then the shards, then one HTTP request per manifest. That is 174,337 requests for a full ingest, against an endpoint that is not built for bulk reads.

The repository’s actual size on disk and its clone time were not measured for this design. Measuring both is the first task of the migration, since they set the baseline the new design is judged against.

## Target architecture

*Diagram: Git keeps the inputs, Hugging Face serves the catalog (target architecture · 3 sources, 1 pipeline, 2 stores, 3 consumers)*

+ MCP Registry · official, weekly import
+ MCP Context Forge · IBM, weekly import
+ GitHub catalog repo · community entries, schemas, CI
+ Incremental sync on GitHub Actions · Normalize, hash, diff against stored hashes, rewrite only the shards that changed
+ HF Storage Bucket, private · Content hashes, source cursors, raw registry pulls, quarantined records · Mutable, no history, never read by clients
+ HF Dataset: agent-matrix/catalog (highlighted) · Parquet shards per type, slim search index, change log, catalog.json release pointer · Versioned: every sync is a commit you can pin
+ MatrixHub · slim index, then change log
+ DuckDB, datasets, SDKs · query or stream, no clone
+ Legacy clients · GitHub index.json points to HF
+ MCP Registry → Incremental sync on GitHub Actions
+ MCP Context Forge → Incremental sync on GitHub Actions
+ GitHub catalog repo → Incremental sync on GitHub Actions
+ Incremental sync on GitHub Actions ↔ HF Storage Bucket, private: read and write state
+ Incremental sync on GitHub Actions → HF Dataset: agent-matrix/catalog: one commit per sync
+ HF Dataset: agent-matrix/catalog → MatrixHub; DuckDB, datasets, SDKs; Legacy clients

Everything a consumer reads comes from the dataset repo. The bucket sits beside the pipeline, not in the read path.

| Layer | Holds | Why it lives there |
| --- | --- | --- |
| GitHub repo | Community manifests, schemas, sync scripts, workflows, a small `index.json` pointer | Review by pull request and issue forms. A few thousand hand-edited files is what Git is good at. |
| HF Storage Bucket (private) | Content-hash table, per-source cursors, raw registry pulls, quarantined records | Rewritten on every run. Buckets overwrite in place and keep no history, which suits state and is wrong for published data. |
| HF Dataset repo (public) | Parquet shards, slim index, change log, `catalog.json` | Each sync is one commit, so any release can be pinned or rolled back. The viewer, `datasets` and DuckDB read it without a clone. |

Hugging Face’s own guidance matches this split: [Storage Buckets](https://huggingface.co/docs/hub/storage-buckets) are described as non-versioned working storage, with final output promoted to a versioned dataset repo.

## Data model and sharding

The dataset repo `agent-matrix/catalog` holds four things, each declared as a config in the dataset card so the viewer and `load_dataset` find them by name.

```text
catalog/                      (HF dataset repo)
├── README.md                 dataset card, configs per type
├── catalog.json              release pointer: seq, counts, shard list, checksums
├── data/
│   ├── mcp_server/shard-0.parquet … shard-f.parquet
│   ├── tool/shard-0.parquet … shard-f.parquet
│   └── agent/shard-0.parquet
├── index/
│   └── mcp_server.parquet, tool.parquet, agent.parquet
└── changes/
    └── 000001.parquet, 000002.parquet, …
```

A record’s shard is the first hex character of `sha256(id)`, which continues the `<type>-<0-f>` convention the index already uses. The mapping is deterministic, so a changed record touches exactly one file and a client can find any record’s shard without a lookup. Sixteen shards per large type hold about 5,400 rows each today. The shard count is written in `catalog.json`, so moving to 256 shards later is a republish and not a protocol change.

Rows are sorted by `id` inside each shard and compressed with zstd. Stable ordering keeps unchanged byte ranges identical between syncs, which is what lets Hugging Face’s chunk-level deduplication upload only the changed parts of a rewritten shard.

| Column | Type | Purpose |
| --- | --- | --- |
| `id` | string | Stable catalog identifier, unchanged from today |
| `type` | string | `mcp_server`, `tool` or `agent` |
| `name`, `version` | string | Display and version selection |
| `is_latest` | bool | Marks the newest version of each entry |
| `summary` | string | Short description for search results |
| `tags` | list of string | Filtering |
| `source`, `source_id` | string | Registry of origin and its own identifier |
| `repo_url` | string | Upstream repository |
| `manifest` | string | The full manifest as canonical JSON, byte-identical to what clients receive now |
| `content_hash` | string | SHA-256 of the canonical manifest |
| `updated_at` | timestamp | Last change seen by the catalog |

The `index/` files carry every column except `manifest`. They are the only thing a search UI needs to load, and should be a few megabytes per type. The `changes/` files carry one row per insert, update or delete in a sync: `seq`, `op`, `id`, `type`, `content_hash`. A client that remembers the last `seq` it applied reads only the newer change files.

## Incremental sync pipeline

A sync compares hashes, not files. The pipeline never checks out or walks 174,337 manifests; it loads one hash table from the bucket and works only on what differs.

1. **Load state.** Download `state/hashes.parquet` (one row per record: `id`, `content_hash`, `shard`) and the per-source cursors from the bucket.
2. **Pull sources.** Ask each registry for entries changed since its cursor where the API supports that, and do a full listing where it does not. Community entries come from the Git checkout, which is shallow and contains only those entries.
3. **Normalize and hash.** Validate against the schema, serialize each manifest as canonical JSON (sorted keys, fixed separators) and take its SHA-256. Records that fail validation go to `quarantine/` in the bucket and are skipped.
4. **Diff.** Compare with the hash table to get inserts, updates and unchanged records. Deletions are inferred only after a complete listing of a source, and the run aborts if deletions exceed a set share of that source, so an upstream outage cannot empty the catalog.
5. **Rewrite affected shards.** Group changes by shard, download only those shards from the dataset repo, apply the changes, and write new files. Rebuild the slim index for any type that changed and write one `changes/<seq>.parquet`.
6. **Verify.** Check row counts against the hash table, the schema of every file, and that each shard contains only ids that hash to it.
7. **Publish.** Push changed shards, index files, the change file and the new `catalog.json` in a single commit to the dataset repo. Only after that commit succeeds, write the new hash table and cursors to the bucket.

The order in step 7 makes a failed run harmless. If the commit fails, state is untouched and the next run repeats the same work. If the state write fails after the commit, the next run recomputes the same hashes and finds nothing to change.

```python
from huggingface_hub import HfApi, CommitOperationAdd

api = HfApi()
ops = [
    CommitOperationAdd(path_in_repo=repo_path, path_or_fileobj=local_path)
    for repo_path, local_path in changed_files
]
api.create_commit(
    repo_id="agent-matrix/catalog",
    repo_type="dataset",
    operations=ops,
    commit_message=f"sync {seq}: +{n_new} ~{n_updated} -{n_deleted}",
)
```

Bucket state moves with `hf buckets sync ./state hf://buckets/agent-matrix/catalog-state/state`, which transfers only changed files. The resource names here are proposals; neither exists yet.

A run with no changes makes no commit. Hash sharding spreads changes evenly, so a sync with more than a few dozen changes will touch most of the 33 shard files. At this size that is fine: the whole catalog rewrites in seconds, and deduplicated upload sends only the changed chunks. Shard selectivity starts to matter in the millions of records, which is when the shard count goes to 256.

## Publishing cadence and versioning

One sync is one commit, and the commit count is the budget to watch. Hugging Face’s [storage limits](https://huggingface.co/docs/hub/storage-limits) page says a repo’s experience degrades after a few thousand commits and that a Git repo is not meant to work as a database with many writes. The same page recommends under 100,000 files per repo and under 10,000 per folder, which rules out uploading the manifests as individual JSON files.

| Freshness needed | Dataset commits per year | Design |
| --- | --- | --- |
| Weekly, as the registries are imported today | About 50, plus community merges | Dataset repo only for published data. This is the recommended starting point. |
| Daily | About 365 | Same design. Squash history once a year after tagging releases. |
| Hourly or faster | 8,760 or more | Make the bucket public as a live tier holding the current shards, and commit a daily snapshot to the dataset. |

The live tier is the case where a bucket belongs in the read path. It trades away versioning for write frequency: bucket files are overwritten in place and deletions are permanent, so clients of the live tier read whatever is current and fall back to the dataset for a pinned release. Do not build it until a consumer asks for sub-daily freshness.

Releases are Git tags on the dataset repo, for example `2026.12.4`. A consumer pins a tag or commit with the `revision` argument and gets a reproducible catalog. `catalog.json` at the head always describes the latest sync. If history grows past a few thousand commits, `super_squash_history` collapses it; tagged revisions should be exported to the backup first, since squashing is irreversible.

## How consumers read the catalog

No consumer clones anything. There are three read paths, all against the same public dataset.

**MatrixHub** does a first load of the three `index/` files, then on each refresh reads `catalog.json`, compares `seq` with its own, and fetches only the newer `changes/` files. It pulls a full manifest when it needs one, by shard. A full re-ingest is 33 file downloads in place of 174,337 HTTP requests.

**Ad hoc queries** go through DuckDB, which reads Parquet over HTTP with range requests and fetches only the columns and row groups a query needs:

```python
import duckdb

duckdb.sql("""
    SELECT id, name, version, repo_url
    FROM 'hf://datasets/agent-matrix/catalog/index/mcp_server.parquet'
    WHERE is_latest AND list_contains(tags, 'database')
    LIMIT 50
""").show()
```

**Bulk and streaming use** goes through the `datasets` library, pinned to a release when reproducibility matters:

```python
from datasets import load_dataset

servers = load_dataset(
    "agent-matrix/catalog", "mcp_server",
    split="train", streaming=True, revision="2026.12.4",
)
```

A single manifest by id is one filtered read of one shard, since the shard is computable from the id. That costs a few range requests and is adequate for tools and agents. It is not a substitute for a database behind a busy website; if MatrixHub serves interactive search, it should keep loading the catalog into its own store as it does now, fed by the change log.

**Existing clients** keep working during the transition. The current `index.json`, index shards and manifest paths stay in place and are frozen at a tag at cutover. After cutover, the root `index.json` gains a `format` of `matrixhub-catalog-index/3` and a `huggingface` block naming the dataset and `catalog.json`. `scripts/catalog_index.py` learns the third format, so `catalog_index.load()` callers upgrade by updating the package.

## What stays in the GitHub repository

GitHub keeps everything people edit and loses everything machines generate. Community entries stay exactly where they are, as `<slug>/manifest.json` one level deep under `servers/`, `agents/` and `tools/`, submitted through the existing issue forms and reviewed by a maintainer. Schemas, `scripts/`, `docs/` and the workflows stay too.

The registry-generated entries under `<group>/<variant>/manifest.json` and the `index/` shards leave the working tree. They are the bulk of the 174,337 files and nobody edits them by hand.

Deleting those files does not shrink the repository, because Git history still holds every version. There are two ways to deal with that, and the choice is a judgment call. Rewriting history gives a small repo under the same name but breaks every existing fork and clone. Archiving the current repo as `catalog-legacy` and starting `catalog` fresh is cleaner for contributors and keeps old raw URLs alive under the legacy name, at the cost of losing stars and issue history on the new repo unless it is the legacy copy that gets renamed. In the meantime the sync workflow avoids the cost with a shallow, sparse checkout of only the community directories and scripts.

## Reliability, rollback and security

Publication is atomic because a sync is one commit, and rollback is a revert of that commit. The remaining risks are the ones below.

| Risk | Control |
| --- | --- |
| Upstream registry returns a partial or empty listing | Deletion threshold per source; the run aborts and alerts instead of publishing |
| Two syncs run at once | Workflow `concurrency` group with `cancel-in-progress: false`; one publisher only |
| Bucket state is lost or corrupt | State is derived data. Rebuild the hash table from the dataset shards with one script |
| Hugging Face is unavailable or the repo is lost | Weekly copy of tagged releases to S3-compatible storage (Cloudflare R2 has no egress fees) |
| Bad data reaches consumers | Verification step before commit; consumers can pin the previous tag |
| Write token leaks | Fine-grained token scoped to the one dataset and one bucket, stored as an environment secret on a protected branch |
| Untrusted pull request runs the publisher | Sync triggers only on `main`, `schedule` and `workflow_dispatch`; never on `pull_request_target` with secrets |
| Malicious manifest content | Manifests are treated as inert metadata. Ingestion never installs a package or connects to a listed endpoint |

Four numbers are worth recording on every run and alerting on: sync duration, records changed, hours since the last successful publish, and total row count against the hash table.

## Migration plan

The migration runs old and new side by side until the new path has matched the old one on real syncs. Each phase has a gate, and nothing is deleted from GitHub before phase 4.

1. **Measure and export.** Record repo size, clone time and sync duration today. Write the exporter that turns the current tree into Parquet shards, index files and `catalog.json`. *Gate:* row counts per type equal the README’s counts, and every `manifest` column value hashes the same as its source file.
2. **Publish in parallel.** Create the dataset and bucket, publish the first release, and add the incremental sync as a second workflow next to the existing one. *Gate:* three consecutive registry imports where the dataset and the Git tree contain the same set of ids and hashes.
3. **Move consumers.** Ship the v3 loader in `scripts/catalog_index.py` and switch MatrixHub’s ingest to the index and change log. *Gate:* MatrixHub serves from the dataset for two weeks with no fallback to raw GitHub URLs.
4. **Cut over.** Tag the last full Git tree, stop the old sync, remove generated entries from the working tree, and switch the root `index.json` to the pointer format. *Gate:* a fresh shallow clone and a full sync both finish in minutes.
5. **Clean up history.** Rewrite history or archive to `catalog-legacy`, once the pointer format has been live long enough for external clients to update.

Phases 1 and 2 are a few days of work for someone who knows the existing sync scripts. The calendar time is set by the gates, mainly the three weekly imports in phase 2.

## Differences from the attached “MatrixHub Catalog V3” proposal

The attached proposal gets the main idea right: Parquet on Hugging Face, GitHub as the contribution layer, content hashes for change detection. Its repo counts match the README, and the bucket API it cites (`batch_bucket_files`) is real. This design departs from it in five places.

| Topic | Attached proposal | This design | Reason |
| --- | --- | --- | --- |
| Canonical store | Bucket is canonical, dataset is a snapshot | Dataset is canonical, bucket is pipeline state | Buckets have no versioning and deletes are permanent, so rollback and reproducibility would have to be rebuilt by hand |
| Sync schedule | Cron every 30 minutes | Follow the source cadence, weekly today | Up to 17,520 runs a year against registries imported weekly; if each committed, the dataset would pass the few-thousand-commit guidance within months |
| Serving stack | PostgreSQL, FastAPI, optional Redis | None added | 174,337 rows fit in a few Parquet files that clients query directly. MatrixHub’s existing store covers interactive search |
| Incremental claim | 500 changes rewrite only the affected shards | True only with many shards | Hash sharding spreads 500 changes over every shard at 16 per type. The saving at this size comes from deduplicated upload, not shard selection |
| Community entries | Staging files archived after publish | Stay in Git as the source of truth | They are hand-edited, few, and the review history is worth keeping |

The proposal’s storage figures (8 KB per manifest, 4:1 compression, 1.33 GiB raw) are its own assumptions, as it says. They should be replaced by the phase 1 measurements before anyone quotes them.

## Open questions

Five answers would change parts of this design.

1. **How fresh must the catalog be?** Weekly keeps the simple design. A real need for hourly updates adds the public live bucket tier.
2. **Does MatrixHub keep its own database?** If it ingests into one, the change log is all it needs. If it reads manifests from raw GitHub at request time, it needs either a store of its own or a small lookup service, and that is new scope.
3. **Who else reads the raw GitHub URLs?** Unknown external clients decide how long the legacy tree must stay frozen and reachable, and whether history can be rewritten at all.
4. **How many entries are community-submitted, and how large is the repo on disk?** Both come out of phase 1. If community entries are in the tens of thousands, they need their own sharded layout in Git or should move too.
5. **Do the source registries support a changed-since query?** If so, step 2 of the pipeline is cheap. If not, each sync lists the full registry and the saving is only on the write side.

## Sources

[agent-matrix/catalog README](https://github.com/agent-matrix/catalog), read 25 December 2026. Hugging Face [Storage Buckets](https://huggingface.co/docs/hub/storage-buckets) and [storage limits](https://huggingface.co/docs/hub/storage-limits) documentation, stored copies from 30 November and 22 December 2026. DuckDB and `datasets` snippets are written from general knowledge and have not been run against these resources, which do not exist yet.
