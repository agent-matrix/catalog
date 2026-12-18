#!/usr/bin/env python3
"""Read and write the catalog index in its sharded form.

Why: the registry harvest grew the single ``index.json`` to 207 MB, above
GitHub's hard 100 MB file limit, so every weekly sync push was rejected from
September 2026 on. The rows now live in shard files and ``index.json`` keeps
only the header (counts, timestamps, source) plus the list of shards:

    index.json                     {"format": "matrixhub-catalog-index/2",
                                    "counts": {...}, "generated_at": ...,
                                    "shards": [{"path": "index/mcp_server-0.json",
                                                "type": "mcp_server", "items": N,
                                                "manifests": M, "sha256": ...}, ...]}
    index/<type>-<hex>.json        {"format": ..., "type": ..., "shard": "<hex>",
                                    "items": [...], "manifests": [...]}

A row's shard is fixed by the first hex digit of sha1(manifest_path) within
its type, so a row never moves between shards and weekly diffs stay small.
Shard files are compact JSON with one row per line: each holds roughly 1/16
of a type (about 4–5 MB at 230k MCP servers), far below the limit.

``load`` accepts both the old single-file format (version 1, which the
mcp_ingest harvester still writes locally) and the sharded format, and always
returns the full in-memory index ({"items", "manifests", "counts", ...}).
``save`` always writes the sharded format.

CLI:
  catalog_index.py shard  [--root .]      convert index.json (v1 or v2) to v2 in place
  catalog_index.py export OUT [--root .]  write the full index as one v1 JSON file (not for git)
  catalog_index.py check  [--root .]      validate shards, sizes and counts; print the counts
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path
from typing import Any

FORMAT = "matrixhub-catalog-index/2"
SHARD_DIR = "index"
SHARD_WARN_BYTES = 50 * 1024 * 1024
SHARD_MAX_BYTES = 90 * 1024 * 1024        # GitHub rejects files over 100 MB
HEADER_MAX_BYTES = 1 * 1024 * 1024
_ROW_KEYS = ("items", "manifests")


def shard_key(manifest_path: str) -> str:
    return hashlib.sha1(manifest_path.encode("utf-8")).hexdigest()[0]


def _type_of(row: dict[str, Any]) -> str:
    t = str(row.get("type") or "mcp_server")
    return t if t.replace("_", "").isalnum() else "other"


def is_sharded(header: dict[str, Any]) -> bool:
    return isinstance(header.get("shards"), list)


def load(root: Path | str = ".") -> dict[str, Any]:
    root = Path(root)
    p = root / "index.json"
    if not p.exists():
        return {"manifests": [], "items": [], "counts": {}}
    top = json.loads(p.read_text(encoding="utf-8"))
    if not is_sharded(top):
        return top
    idx = {k: v for k, v in top.items() if k not in ("shards", "format")}
    items: list[dict[str, Any]] = []
    manifests: list[str] = []
    for s in top["shards"]:
        sp = root / s["path"]
        raw = sp.read_bytes()
        if s.get("sha256") and hashlib.sha256(raw).hexdigest() != s["sha256"]:
            raise ValueError(f"{s['path']}: checksum does not match index.json")
        shard = json.loads(raw)
        items.extend(shard.get("items") or [])
        manifests.extend(shard.get("manifests") or [])
    idx["items"] = sorted(items, key=lambda it: (it.get("id") or "", it.get("manifest_path") or ""))
    idx["manifests"] = sorted(set(manifests))
    return idx


def _dump_rows(rows: list[Any]) -> str:
    if not rows:
        return "[]"
    body = ",\n".join(json.dumps(r, sort_keys=True, separators=(",", ":"), ensure_ascii=False) for r in rows)
    return "[\n" + body + "\n]"


def _shard_text(t: str, key: str, items: list, manifests: list) -> str:
    return ('{"format":%s,"type":%s,"shard":%s,\n"items":%s,\n"manifests":%s}\n' % (
        json.dumps(FORMAT), json.dumps(t), json.dumps(key), _dump_rows(items), _dump_rows(manifests)))


def save(root: Path | str, idx: dict[str, Any]) -> dict[str, Any]:
    """Write idx as index.json (header) + index/*.json (rows). Returns the header."""
    root = Path(root)
    items = sorted(idx.get("items") or [], key=lambda it: (it.get("id") or "", it.get("manifest_path") or ""))
    active = sorted(set(idx.get("manifests") or []))
    type_of_path = {it.get("manifest_path"): _type_of(it) for it in items}

    buckets: dict[tuple[str, str], dict[str, list]] = {}
    for it in items:
        path = it.get("manifest_path") or ""
        buckets.setdefault((_type_of(it), shard_key(path)), {"items": [], "manifests": []})["items"].append(it)
    for path in active:
        t = type_of_path.get(path) or "mcp_server"
        buckets.setdefault((t, shard_key(path)), {"items": [], "manifests": []})["manifests"].append(path)

    shard_dir = root / SHARD_DIR
    shard_dir.mkdir(parents=True, exist_ok=True)
    shards, written = [], set()
    for (t, key) in sorted(buckets):
        b = buckets[(t, key)]
        rel = f"{SHARD_DIR}/{t}-{key}.json"
        text = _shard_text(t, key, b["items"], b["manifests"]).encode("utf-8")
        if len(text) > SHARD_MAX_BYTES:
            raise ValueError(f"{rel} would be {len(text) / 1e6:.1f} MB; raise the shard count")
        dest = root / rel
        if not dest.exists() or dest.read_bytes() != text:
            dest.write_bytes(text)
        written.add(dest.name)
        shards.append({"path": rel, "type": t, "shard": key, "items": len(b["items"]),
                       "manifests": len(b["manifests"]), "bytes": len(text),
                       "sha256": hashlib.sha256(text).hexdigest()})
    for old in shard_dir.glob("*.json"):
        if old.name not in written:
            old.unlink()

    header = {k: v for k, v in idx.items() if k not in _ROW_KEYS and k not in ("shards", "format")}
    header["format"] = FORMAT
    header["shards"] = shards
    (root / "index.json").write_text(json.dumps(header, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return header


def check(root: Path | str = ".") -> dict[str, Any]:
    root = Path(root)
    top = json.loads((root / "index.json").read_text(encoding="utf-8"))
    problems: list[str] = []
    if not is_sharded(top):
        problems.append("index.json is not sharded (run: catalog_index.py shard)")
    if (root / "index.json").stat().st_size > HEADER_MAX_BYTES:
        problems.append("index.json header is unexpectedly large")
    warnings = []
    for s in top.get("shards") or []:
        size = (root / s["path"]).stat().st_size
        if size > SHARD_MAX_BYTES:
            problems.append(f"{s['path']} is {size / 1e6:.1f} MB (limit {SHARD_MAX_BYTES / 1e6:.0f} MB)")
        elif size > SHARD_WARN_BYTES:
            warnings.append(f"{s['path']} is {size / 1e6:.1f} MB; consider more shards")
    idx = load(root)                      # also verifies checksums
    paths = {it.get("manifest_path") for it in idx["items"]}
    stray = [m for m in idx["manifests"] if m not in paths]
    if stray:
        problems.append(f"{len(stray)} active manifests have no item row (e.g. {stray[0]})")
    counts = idx.get("counts") or {}
    if int(counts.get("active_manifests", -1)) != len(idx["manifests"]):
        problems.append(f"counts.active_manifests={counts.get('active_manifests')} but {len(idx['manifests'])} listed")
    if int(counts.get("total_items", -1)) != len(idx["items"]):
        problems.append(f"counts.total_items={counts.get('total_items')} but {len(idx['items'])} rows")
    largest = max((s.get("bytes", 0) for s in top.get("shards") or []), default=0)
    return {"ok": not problems, "problems": problems, "warnings": warnings, "counts": counts,
            "shards": len(top.get("shards") or []), "largest_shard_mb": round(largest / 1e6, 2)}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sp = ap.add_subparsers(dest="cmd", required=True)
    for name in ("shard", "check"):
        p = sp.add_parser(name)
        p.add_argument("--root", default=".")
    e = sp.add_parser("export")
    e.add_argument("out")
    e.add_argument("--root", default=".")
    a = ap.parse_args(argv)

    if a.cmd == "shard":
        header = save(a.root, load(a.root))
        print(f"index.json → {len(header['shards'])} shards; counts={json.dumps(header.get('counts'))}")
        return 0
    if a.cmd == "export":
        Path(a.out).write_text(json.dumps(load(a.root), sort_keys=True) + "\n", encoding="utf-8")
        return 0
    r = check(a.root)
    for w in r["warnings"]:
        print(f"::warning::{w}")
    for p in r["problems"]:
        print(f"::error::{p}")
    print(json.dumps({k: r[k] for k in ("ok", "shards", "largest_shard_mb", "counts")}))
    return 0 if r["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
