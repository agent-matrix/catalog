#!/usr/bin/env python3
"""Turn the current catalog tree into a complete v3 release (seq 0) and its state.

    python scripts/v3/export.py --root . --out ./v3-out

Writes <out>/dataset (the dataset layout) and <out>/bucket (the pipeline
state). It is local only: it never contacts Hugging Face.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

import common as c


def write_release(rows: list[dict[str, Any]], out: Path, cursors: dict[str, Any] | None = None) -> dict[str, Any]:
    data, bucket = out / "dataset", out / "bucket"
    groups: dict[tuple[str, str], list] = {(t, s): [] for t in c.TYPES for s in c.SHARDS}
    for r in c.by_id(rows):
        groups[r["type"], r["shard"]].append(r)
    shards = []
    for (t, s), part in groups.items():
        rel = c.shard_path(t, s)
        c.write_parquet(part, c.DATA_SCHEMA, data / rel)
        shards.append(c.file_entry(data, rel, type=t, shard=s))
    index = []
    for t in c.TYPES:
        c.write_parquet(c.by_id(r for r in rows if r["type"] == t), c.INDEX_SCHEMA, data / c.index_path(t))
        index.append(c.file_entry(data, c.index_path(t), type=t))
    catalog = {"format": c.FORMAT, "seq": 0, "generated_at": c.now(), "shard_count": len(c.SHARDS),
               "counts": c.counts_of(rows), "shards": shards, "index": index, "changes": []}
    c.write_json(data / "catalog.json", catalog)
    c.write_card(data / "README.md", 0)
    c.write_state(rows, bucket / c.STATE_PATH, seq=0,
                  release_sha256=c.file_sha256(data / "catalog.json"), cursors=cursors or {})
    return catalog


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--root", type=Path, default=Path("."), help="catalog checkout")
    ap.add_argument("--out", type=Path, required=True, help="new or empty output directory")
    a = ap.parse_args(argv)
    if a.out.exists() and any(a.out.iterdir()):
        ap.error(f"{a.out} is not empty")

    entries, _ = c.read_tree(a.root)
    quarantine: list[dict[str, Any]] = []
    rows = c.load_rows(a.root, entries, quarantine, set())
    c.finish(rows)
    c.mark_latest(rows)
    catalog = write_release(rows, a.out)
    if quarantine:
        c.write_json(a.out / "bucket" / "quarantine" / "000000.json", quarantine)
    size = sum(f["bytes"] for f in catalog["shards"] + catalog["index"])
    print(json.dumps({"counts": catalog["counts"], "files": len(catalog["shards"]) + len(catalog["index"]),
                      "bytes": size, "quarantined": len(quarantine)}, indent=2))
    for q in quarantine[:20]:
        print(f"::warning::quarantined {q['manifest_path']}: {q['reason']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
