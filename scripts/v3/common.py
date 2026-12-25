"""Shared pieces of the catalog v3 pipeline: schema, sharding, rows, release files.

A release is a directory with the layout of the Hugging Face dataset:

    README.md, catalog.json
    data/<type>/shard-<0-f>.parquet   one row per record, manifest included
    index/<type>.parquet              the same rows without the manifest
    changes/<seq>.parquet             what each sync inserted, updated or deleted

The pipeline state (one row per record, no manifests) lives beside it in the
private bucket as state/hashes.parquet.
"""
from __future__ import annotations

import hashlib
import json
import re
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

import pyarrow as pa
import pyarrow.parquet as pq

SCRIPTS = Path(__file__).resolve().parents[1]
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))            # catalog_index, sync_from_context_forge

DATASET_ID = "AgentMatrix/catalog"              # Hugging Face has no "agent-matrix" organization
BUCKET_ID = "AgentMatrix/catalog-state"
FORMAT = "matrixhub-catalog/3"
TYPES = ("mcp_server", "tool", "agent")
DIRS = {"servers": "mcp_server", "tools": "tool", "agents": "agent"}
SHARDS = "0123456789abcdef"
STATE_PATH = "state/hashes.parquet"
REGISTRY, CONTEXT_FORGE, COMMUNITY = "mcp-registry", "mcp-context-forge", "community"
MAX_MANIFEST_BYTES = 1024 * 1024

_TS = pa.timestamp("us", tz="UTC")
INDEX_SCHEMA = pa.schema([
    ("id", pa.string()), ("type", pa.string()), ("name", pa.string()), ("version", pa.string()),
    ("is_latest", pa.bool_()), ("status", pa.string()), ("summary", pa.string()),
    ("tags", pa.list_(pa.string())), ("source", pa.string()), ("source_id", pa.string()),
    ("repo_url", pa.string()), ("manifest_path", pa.string()),
    ("content_hash", pa.string()), ("updated_at", _TS),
])
DATA_SCHEMA = INDEX_SCHEMA.append(pa.field("manifest", pa.string()))
CHANGE_SCHEMA = pa.schema([
    ("seq", pa.int64()), ("op", pa.string()), ("id", pa.string()), ("type", pa.string()),
    ("content_hash", pa.string()),
])
# stable_hash ignores the time of the run (see stable_hash()). The other
# columns let a sync decide what changed without opening a single shard.
STATE_SCHEMA = pa.schema([
    ("id", pa.string()), ("type", pa.string()), ("shard", pa.string()),
    ("content_hash", pa.string()), ("stable_hash", pa.string()),
    ("source", pa.string()), ("source_id", pa.string()), ("version", pa.string()),
    ("status", pa.string()), ("manifest_path", pa.string()), ("updated_at", _TS),
    ("is_latest", pa.bool_()),
])


class Invalid(ValueError):
    """A manifest that must not be published."""


# --- hashing and sharding ------------------------------------------------

def canonical(manifest: Any) -> str:
    return json.dumps(manifest, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def stable_hash(manifest: dict[str, Any]) -> str:
    """Hash without the two fields that only say when a sync last ran.

    harvest.last_seen_at and _source_synced_at change on every run, so a plain
    hash would call the whole catalog changed every week. A record whose
    stable hash is unchanged keeps the manifest that is already published.
    """
    m = {k: v for k, v in manifest.items() if k != "_source_synced_at"}
    if isinstance(m.get("harvest"), dict):
        m["harvest"] = {k: v for k, v in m["harvest"].items() if k != "last_seen_at"}
    return sha256(canonical(m))


def shard_of(record_id: str) -> str:
    return sha256(record_id)[0]


def shard_path(type_: str, shard: str) -> str:
    return f"data/{type_}/shard-{shard}.parquet"


def index_path(type_: str) -> str:
    return f"index/{type_}.parquet"


def file_sha256(path: Path) -> str:
    with open(path, "rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


# --- records -------------------------------------------------------------

def parse_manifest(raw: bytes) -> dict[str, Any]:
    """Untrusted bytes to a manifest that is safe to store. Nothing in it is ever run or fetched."""
    if len(raw) > MAX_MANIFEST_BYTES:
        raise Invalid(f"larger than {MAX_MANIFEST_BYTES} bytes")
    try:
        m = json.loads(raw)
        canonical(m).encode("utf-8")            # rejects NaN and broken Unicode
    except (ValueError, RecursionError) as e:
        raise Invalid(f"not valid JSON: {type(e).__name__}") from None
    if not isinstance(m, dict):
        raise Invalid("not a JSON object")
    return m


def validate(m: dict[str, Any], path: str) -> None:
    if m.get("type") not in TYPES:
        raise Invalid(f"unknown type {m.get('type')!r}")
    if DIRS.get(path.split("/", 1)[0]) != m["type"]:
        raise Invalid(f"type {m['type']} does not belong in {path.split('/', 1)[0]}/")
    for key in ("id", "name", "version"):
        if not isinstance(m.get(key), str) or not m[key].strip():
            raise Invalid(f"missing or non-text {key}")
    if len(m["id"]) > 512 or any(ord(c) < 32 for c in m["id"]):
        raise Invalid("unusable id")


def source_of(m: dict[str, Any], path: str) -> str:
    if len(path.split("/")) == 3:               # <dir>/<slug>/manifest.json
        return COMMUNITY
    return CONTEXT_FORGE if m.get("_source") == CONTEXT_FORGE else REGISTRY


def _text(v: Any) -> str | None:
    return v if isinstance(v, str) and v else None


def _time(v: Any) -> datetime | None:
    try:
        t = datetime.fromisoformat(v)
    except (TypeError, ValueError):
        return None
    return t if t.tzinfo else t.replace(tzinfo=timezone.utc)


def updated_at_of(m: dict[str, Any]) -> datetime | None:
    p = m.get("provenance") if isinstance(m.get("provenance"), dict) else {}
    return _time(p.get("updated_at")) or _time(p.get("published_at")) or _time(m.get("_source_synced_at"))


def parent_of(m: dict[str, Any]) -> str | None:
    """Tools and agents are generated from a server and carry no date of their own."""
    p = m.get("provenance")
    return _text(p.get("promoted_from")) if isinstance(p, dict) else None


def make_row(m: dict[str, Any], path: str, status: str) -> dict[str, Any]:
    """One table row. is_latest and a promoted entry's updated_at need other rows; see finish()."""
    text = canonical(m)
    prov = m.get("provenance") if isinstance(m.get("provenance"), dict) else {}
    links = m.get("links") if isinstance(m.get("links"), dict) else {}
    source = source_of(m, path)
    source_id = {REGISTRY: prov.get("server_name"), CONTEXT_FORGE: m.get("_source_id")}.get(source)
    repo = links.get("repository") or (m.get("homepage") if source == CONTEXT_FORGE else None)
    tags = m.get("tags") if isinstance(m.get("tags"), list) else []
    return {
        "id": m["id"], "type": m["type"], "name": m["name"], "version": m["version"],
        "is_latest": False, "status": status,
        "summary": _text(m.get("summary")) or _text(m.get("description")),
        "tags": [t for t in tags if isinstance(t, str)],
        "source": source, "source_id": _text(source_id) or m["id"],
        "repo_url": _text(repo), "manifest_path": path,
        "content_hash": sha256(text), "updated_at": updated_at_of(m), "manifest": text,
        "stable_hash": stable_hash(m), "shard": shard_of(m["id"]), "_parent": parent_of(m),
    }


def version_key(version: str) -> tuple:
    """Numeric where possible: 1.10 > 1.9, 2.0.0 > 2.0.0-beta."""
    core, _, pre = version.strip().lstrip("vV").split("+", 1)[0].partition("-")

    def parts(s: str) -> tuple:
        return tuple((1, int(p), "") if p.isascii() and p.isdigit() else (0, 0, p) for p in re.split(r"[.\-_]", s) if p)

    nums = list(parts(core))
    while nums and nums[-1] == (1, 0, ""):
        nums.pop()                              # 1.0 equals 1.0.0
    return (tuple(nums), not pre, parts(pre))


def mark_latest(rows: Iterable[dict[str, Any]]) -> None:
    """is_latest: the highest active version of each server, per type.

    A server published as a package and as a remote has two records with the
    same version; both are the latest.
    """
    rows, best = list(rows), {}
    for r in rows:
        if r["status"] == "active":
            key, v = (r["type"], r["source"], r["source_id"]), version_key(r["version"])
            if key not in best or v > best[key]:
                best[key] = v
    for r in rows:
        r["is_latest"] = (r["status"] == "active"
                          and version_key(r["version"]) == best[r["type"], r["source"], r["source_id"]])


def finish(rows: list[dict[str, Any]], known_dates: dict[str, Any] | None = None) -> None:
    dates = {**(known_dates or {}), **{r["id"]: r["updated_at"] for r in rows}}
    for r in rows:
        parent = r.pop("_parent", None)
        if r["updated_at"] is None and parent:
            r["updated_at"] = dates.get(parent)


def read_tree(root: Path) -> tuple[list[tuple[str, str]], dict[str, Any]]:
    """(manifest_path, status) of every indexed record of a catalog tree, and its index counts."""
    import catalog_index
    idx = catalog_index.load(root)
    return ([(it["manifest_path"], it.get("status") or "active") for it in idx.get("items") or []],
            idx.get("counts") or {})


def load_rows(root: Path, entries: Iterable[tuple[str, str]], quarantine: list[dict[str, Any]],
              seen: set[str]) -> list[dict[str, Any]]:
    """Validated rows; a manifest that cannot be used goes to `quarantine` with the reason."""
    rows = []
    for path, status in entries:
        raw = b""
        m: Any = None
        try:
            f = root / path
            if f.is_symlink() or not f.resolve().is_relative_to(root.resolve()):
                raise Invalid("path leaves the catalog")
            raw = f.read_bytes()
            m = parse_manifest(raw)
            validate(m, path)
            if m["id"] in seen:
                raise Invalid("duplicate id")
            row = make_row(m, path, status)
        except (Invalid, OSError) as e:
            reason = str(e) if isinstance(e, Invalid) else f"unreadable: {type(e).__name__}"
            rid = m.get("id") if isinstance(m, dict) and isinstance(m.get("id"), str) else None
            quarantine.append({"manifest_path": path, "id": rid, "reason": reason,
                               "raw": raw[:65536].decode("utf-8", "replace")})
            continue
        seen.add(m["id"])
        rows.append(row)
    return rows


# --- files ---------------------------------------------------------------

def write_parquet(rows: Iterable[dict[str, Any]], schema: pa.Schema, dest: Path,
                  metadata: dict[str, Any] | None = None) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    if metadata is not None:
        schema = schema.with_metadata({"catalog_state": json.dumps(metadata, sort_keys=True)})
    names = schema.names
    table = pa.Table.from_pylist([{n: r[n] for n in names} for r in rows], schema=schema)
    # Small row groups: a filtered read of one id fetches part of a shard.
    pq.write_table(table, dest, compression="zstd", row_group_size=4096, use_content_defined_chunking=True)


def read_parquet(path: Path) -> list[dict[str, Any]]:
    return pq.read_table(path, partitioning=None).to_pylist()


def by_id(rows: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    return sorted(rows, key=lambda r: r["id"])


def counts_of(rows: Iterable[dict[str, Any]]) -> dict[str, Any]:
    rows = list(rows)
    active = Counter(r["type"] for r in rows if r["status"] == "active")
    return {
        "total_items": len(rows), "active_manifests": sum(active.values()),
        "by_type": {t: active[t] for t in TYPES},
        "total_by_type": {t: n for t, n in ((t, sum(r["type"] == t for r in rows)) for t in TYPES)},
        "by_status": dict(sorted(Counter(r["status"] for r in rows).items())),
        "by_source": dict(sorted(Counter(r["source"] for r in rows).items())),
    }


def file_entry(root: Path, rel: str, **extra: Any) -> dict[str, Any]:
    p = root / rel
    return {"path": rel, **extra, "rows": pq.read_metadata(p).num_rows,
            "bytes": p.stat().st_size, "sha256": file_sha256(p)}


def now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def write_json(path: Path, obj: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, indent=2, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8")


def write_state(rows: Iterable[dict[str, Any]], dest: Path, *, seq: int, release_sha256: str,
                cursors: dict[str, Any]) -> None:
    """release_sha256 ties the state to one catalog.json, so stale state is noticed."""
    write_parquet(by_id(rows), STATE_SCHEMA, dest,
                  {"seq": seq, "release_sha256": release_sha256, "cursors": cursors})


def read_state(path: Path) -> tuple[dict[str, dict[str, Any]], dict[str, Any]]:
    table = pq.read_table(path, partitioning=None)
    meta = json.loads((table.schema.metadata or {}).get(b"catalog_state") or b"{}")
    return {r["id"]: r for r in table.to_pylist()}, meta


def write_card(dest: Path, seq: int) -> None:
    """The dataset card. It holds no counts, so it changes only when the layout does."""
    configs = [(t, f"data/{t}/*.parquet") for t in TYPES] + [(f"index_{t}", index_path(t)) for t in TYPES]
    if seq:                                     # the viewer rejects a config without files
        configs.append(("changes", "changes/*.parquet"))
    yaml = "\n".join(f"- config_name: {n}\n  data_files:\n  - split: train\n    path: {p}"
                     + ("\n  default: true" if n == "mcp_server" else "") for n, p in configs)
    dest.write_text(f"""---
license: apache-2.0
pretty_name: Agent-Matrix Catalog
tags:
- mcp
- agents
configs:
{yaml}
---

# Agent-Matrix Catalog

MCP servers, tools and AI agents behind [MatrixHub](https://www.matrixhub.io), generated from the
official MCP Registry, IBM mcp-context-forge and reviewed community submissions in
[agent-matrix/catalog](https://github.com/agent-matrix/catalog).

- `data/<type>/shard-<0-f>.parquet`: every record with its full `manifest` as canonical JSON.
  A record's shard is the first hex character of `sha256(id)`; rows are sorted by `id`.
- `index/<type>.parquet`: the same rows without `manifest`.
- `changes/<seq>.parquet`: one row per insert, update or delete of a sync.
- `catalog.json`: current `seq`, counts, and the size and checksum of every file.

Only rows with `status = 'active'` are offered for installation. `is_latest` marks the highest
active version of each server. `content_hash` is the SHA-256 of `manifest`.

Manifests are third-party metadata. Review a server before you install or connect to it.
""", encoding="utf-8")
