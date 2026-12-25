#!/usr/bin/env python3
"""Rebuild state/hashes.parquet from the shards of a release.

    python scripts/v3/rebuild_state.py --dataset ./v3-out/dataset --out ./hashes.parquet

The state is derived data. sync_incremental.py does the same by itself when
the bucket holds no state or state of another release; the source cursors
start again empty.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Callable, Iterator

import common as c


def rows_from_release(fetch: Callable[[str], Path], catalog: dict[str, Any]) -> Iterator[dict[str, Any]]:
    for e in catalog["shards"]:
        path = fetch(e["path"])
        if c.file_sha256(path) != e["sha256"]:
            raise ValueError(f"{e['path']}: checksum does not match catalog.json")
        for r in c.read_parquet(path):
            m = json.loads(r["manifest"])
            if c.sha256(r["manifest"]) != r["content_hash"] or c.shard_of(r["id"]) != e["shard"]:
                raise ValueError(f"{e['path']}: {r['id']} is damaged or in the wrong shard")
            r.update(stable_hash=c.stable_hash(m), shard=e["shard"])
            yield {f.name: r[f.name] for f in c.STATE_SCHEMA}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dataset", type=Path, required=True, help="local copy of the release")
    ap.add_argument("--out", type=Path, required=True)
    a = ap.parse_args(argv)
    catalog_file = a.dataset / "catalog.json"
    catalog = json.loads(catalog_file.read_text(encoding="utf-8"))
    rows = list(rows_from_release(lambda rel: a.dataset / rel, catalog))
    c.write_state(rows, a.out, seq=catalog["seq"], release_sha256=c.file_sha256(catalog_file), cursors={})
    print(f"{len(rows)} records, seq {catalog['seq']} -> {a.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
