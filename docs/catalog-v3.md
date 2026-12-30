# Catalog v3: Parquet on Hugging Face

The generated catalog, published as a Hugging Face dataset. The reasons are in the
[design](catalog-v3-design.md); this page says how to run the scripts and read the data.

**Status: phases 1 and 2.** v3 runs beside the current syncs. The Git tree, `index.json` and
MatrixHub's import are unchanged, and nothing reads the dataset in production yet.

| Where | What |
|---|---|
| dataset `AgentMatrix/catalog` (public) | `data/`, `index/`, `changes/`, `catalog.json`, dataset card |
| bucket `AgentMatrix/catalog-state` (private) | `state/hashes.parquet`, `raw/` (last registry answers), `quarantine/latest.json` |

Both names are set once, in `scripts/v3/common.py`.

## Setup

Python 3.11 or 3.12:

```bash
pip install -r scripts/v3/requirements.txt
pip install "mcp-ingest[harvester] @ git+https://github.com/agent-matrix/mcp_ingest"   # sync only
```

## The scripts

**Export** the current tree (needs a full checkout; about 1.5 minutes and 3 GB of memory):

```bash
python scripts/v3/export.py --root . --out ./v3-out
```

It writes a complete release to `v3-out/dataset` and the state to `v3-out/bucket`.

**Verify** a release against the tree it came from. It exits with 1 on any difference:

```bash
python scripts/v3/verify.py --dataset ./v3-out/dataset --root .
```

It compares every id, every manifest (as canonical JSON, since the files are indented), status, path and
the counts of `index.json`, and checks that each row is in the shard its id hashes to. To compare a later
sync with the Git tree, add `--ignore-run-stamp`: the two paths harvest at different times.

**Sync**, without touching anything remote:

```bash
python scripts/v3/sync_incremental.py --dry-run --base ./v3-out --out ./v3-next
```

`v3-next` is again a complete release, so it can be verified or used as the next `--base`. Without `--base`
the dry run reads the published release, and `--out` holds only the changed files. `--publish` replaces
`--dry-run` for a real run and needs `HF_TOKEN` in the environment.

**Rebuild the state** from the shards. A sync does this by itself when the state is missing or belongs to
another release:

```bash
python scripts/v3/rebuild_state.py --dataset ./v3-out/dataset --out ./hashes.parquet
```

**Tests:**

```bash
python -m pytest scripts/v3/tests
```

## First release

Everything happens in the browser. The names must be exactly these.

1. On Hugging Face, in the organization **AgentMatrix**, create an empty public dataset `catalog` and a private
   bucket `catalog-state`.
2. Create a fine-grained access token with write access to those two only.
3. In this GitHub repository, open Settings → Environments, create `huggingface`, allow only the branch `main`,
   and add the token as the secret `HF_TOKEN`.
4. Open Actions → **Sync catalog v3** → Run workflow, tick `publish` and `first_release`. The run lists every
   source and fills the dataset in one commit. It refuses a dataset that already has a release.
5. Set the repository variable `CATALOG_V3_PUBLISH` to `true` to start the weekly schedule.

A run without `publish` is a dry run and changes nothing. `export.py` makes the same release from a full Git
checkout; it is only needed to compare the two.

## How a sync decides

- Every source is listed in full: the registry through `mcp_ingest`, Context Forge through the parsers of
  `sync_from_context_forge.py`, community entries from the Git checkout. If one listing fails, the run stops.
- A registry server that is listed but can't be processed keeps what is published for it. The run reports it as
  `skipped_servers`, with a warning.
- A record changed when its manifest did, ignoring `harvest.last_seen_at` and `_source_synced_at`, which
  change on every run. An unchanged record keeps the manifest that is already published.
- A record that is no longer listed is deleted. The run aborts when a source loses more than 10% of its
  records (`--max-delete-pct`; up to 5 records are always allowed) or lists none at all.
- A manifest that cannot be used (broken JSON, no id, name or version, a duplicate id, over 1 MB) goes to
  the quarantine with a reason. If it was published before, that version stays.
- Each sync is one commit, refused if the dataset changed since the run started. The state is written after
  the commit, so a failed run is repeated by the next one.
- Without changes there is no commit.

Context Forge entries that IBM removes are deleted here, while the Git sync keeps them unless
`--prune-removed` is set. If that happens, the two sides differ by exactly those entries.

## Importing MatrixHub's database from a release

MatrixHub imports from the Git catalog today, and merging v3 does not change that. `serve.py` lets the same
import read a release: it checks the whole release, serves it on `127.0.0.1` under the paths used in Git, and
runs the unchanged import script against it.

```bash
AIVEN_URL=... python scripts/v3/serve.py -- python3 populate_aiven_from_catalog.py
```

Add `--revision` to import an earlier release, or `--dataset` for a local copy. To go back to Git, run the
import without `serve.py`; both write the same rows.

Before switching the scheduled import in matrixhub-db:

- Let three weekly syncs pass in which Git and the release hold the same entries.
- Start the import after the v3 sync (Monday 04:15 UTC), not at 03:00 UTC as today.
- Keep the generated folders in Git. The Matrix CLI and Python SDK install from their raw GitHub addresses.

## Reading the dataset

| Column | Meaning |
|---|---|
| `id`, `type`, `name`, `version` | As in the manifest |
| `status` | `active`, `deprecated` or `disabled`. Offer only `active` entries for installation |
| `is_latest` | The highest active version of its server, per type. A server with several packages can have several |
| `summary` | The manifest's `summary`, or its `description` |
| `tags` | Almost always empty for MCP servers, because their registry entries have none |
| `repo_url` | Source repository, if the entry names one |
| `source`, `source_id` | `mcp-registry`, `mcp-context-forge` or `community`, and the name used there |
| `manifest_path` | Path in the Git catalog |
| `content_hash` | SHA-256 of `manifest` |
| `updated_at` | Date from the source; tools and agents take their server's. Empty when the source has none |
| `manifest` | The full manifest as canonical JSON. Only in `data/`, not in `index/` |

**Search** the index without downloading the catalog:

```python
import duckdb

duckdb.sql("""
    SELECT id, name, version, repo_url
    FROM 'hf://datasets/AgentMatrix/catalog/index/tool.parquet'
    WHERE is_latest AND list_contains(tags, 'database')
    LIMIT 50
""").show()
```

**Load** everything of a type, pinned to a release with `revision`:

```python
from datasets import load_dataset

servers = load_dataset("AgentMatrix/catalog", "mcp_server", split="train", streaming=True)
```

**One manifest**: its shard is the first hex character of `sha256(id)`.

```python
import hashlib, json
import duckdb

def manifest(type_, id_):
    shard = hashlib.sha256(id_.encode()).hexdigest()[0]
    url = f"hf://datasets/AgentMatrix/catalog/data/{type_}/shard-{shard}.parquet"
    row = duckdb.execute(f"SELECT manifest FROM '{url}' WHERE id = ?", [id_]).fetchone()
    return json.loads(row[0]) if row else None
```

**Follow changes**: keep the last `seq` you applied, read `catalog.json`, and apply the newer files listed
under `changes`. Each row says `insert`, `update` or `delete`. An `update` can also mean that only
`status`, `is_latest`, `manifest_path` or `updated_at` changed, so reload the row, not just the manifest.

These examples need the published dataset, so they have not been run against it yet.

Manifests are third-party metadata. Never install a package or connect to an address because a manifest
names it, without reviewing it first.
