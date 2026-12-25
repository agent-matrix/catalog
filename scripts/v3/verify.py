#!/usr/bin/env python3
"""Check a v3 release, alone or against the catalog tree it came from.

    python scripts/v3/verify.py --dataset ./v3-out/dataset --root .

With --root: the same ids on both sides, every manifest equal to its source
file (both as canonical JSON), and counts equal to index.json. The two paths
run at different times, so a comparison of a later sync with the Git tree
needs --ignore-run-stamp, which leaves out the time a record was last seen.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

import pyarrow.parquet as pq

import common as c


def check_file(root: Path, entry: dict[str, Any], problems: list[str]) -> list[dict[str, Any]]:
    """One shard or index file against its catalog.json entry; returns its rows."""
    rel, path = entry["path"], root / entry["path"]
    if not path.is_file():
        problems.append(f"{rel}: missing")
        return []
    if c.file_sha256(path) != entry["sha256"] or path.stat().st_size != entry["bytes"]:
        problems.append(f"{rel}: size or checksum differs from catalog.json")
    want = c.DATA_SCHEMA if rel.startswith("data/") else c.INDEX_SCHEMA
    if not pq.read_schema(path).remove_metadata().equals(want):
        problems.append(f"{rel}: wrong schema")
        return []
    rows = c.read_parquet(path)
    if len(rows) != entry["rows"]:
        problems.append(f"{rel}: {len(rows)} rows, catalog.json says {entry['rows']}")
    ids = [r["id"] for r in rows]
    if ids != sorted(set(ids)):
        problems.append(f"{rel}: ids are not sorted and unique")
    if any(r["type"] != entry["type"] for r in rows):
        problems.append(f"{rel}: holds another type")
    if rel.startswith("data/"):
        if any(c.shard_of(i) != entry["shard"] for i in ids):
            problems.append(f"{rel}: holds ids of another shard")
        bad = sum(c.sha256(r["manifest"]) != r["content_hash"] or json.loads(r["manifest"]).get("id") != r["id"]
                  for r in rows)
        if bad:
            problems.append(f"{rel}: {bad} manifests do not match content_hash or id")
    return rows


def check_release(root: Path) -> tuple[list[str], dict[str, dict[str, Any]], dict[str, Any]]:
    problems: list[str] = []
    catalog = json.loads((root / "catalog.json").read_text(encoding="utf-8"))
    if catalog.get("format") != c.FORMAT:
        problems.append(f"catalog.json: unknown format {catalog.get('format')!r}")
    if {s["path"] for s in catalog["shards"]} != {c.shard_path(t, s) for t in c.TYPES for s in c.SHARDS}:
        problems.append("catalog.json: the shard list is not complete")
    rows: dict[str, dict[str, Any]] = {}
    total = 0
    for e in catalog["shards"]:
        for r in check_file(root, e, problems):
            r["stable_hash"] = c.stable_hash(json.loads(r.pop("manifest")))
            rows[r["id"]] = r
            total += 1
    if total != len(rows):
        problems.append(f"{total - len(rows)} ids appear in more than one shard")
    if catalog["counts"] != c.counts_of(rows.values()):
        problems.append("catalog.json: counts do not match the rows")
    indexed = 0
    for e in catalog["index"]:
        for r in check_file(root, e, problems):
            indexed += 1
            full = rows.get(r["id"])
            if full is None or any(full[k] != r[k] for k in c.INDEX_SCHEMA.names):
                problems.append(f"{e['path']}: {r['id']} differs from its shard")
                break
    if indexed != len(rows):
        problems.append(f"index files hold {indexed} rows, shards {len(rows)}")
    for e in catalog["changes"]:
        p = root / e["path"]
        if p.is_file() and c.file_sha256(p) != e["sha256"]:
            problems.append(f"{e['path']}: checksum differs from catalog.json")
    return problems, rows, catalog


def check_source(rows: dict[str, dict[str, Any]], tree: Path, ignore_run_stamp: bool) -> tuple[list[str], dict]:
    problems: list[str] = []
    entries, counts = c.read_tree(tree)
    key = "stable_hash" if ignore_run_stamp else "content_hash"
    seen, differ, meta, bad = set(), [], [], []
    for path, status in entries:
        try:
            m = c.parse_manifest((tree / path).read_bytes())
        except (c.Invalid, OSError) as e:
            bad.append(f"{path}: {e}")
            continue
        seen.add(m.get("id"))
        row = rows.get(m.get("id"))
        if row is None:
            continue
        if row[key] != (c.stable_hash(m) if ignore_run_stamp else c.sha256(c.canonical(m))):
            differ.append(m["id"])
        if (row["status"], row["manifest_path"]) != (status, path):
            meta.append(m["id"])
    missing, extra = sorted(map(str, seen - set(rows))), sorted(set(rows) - seen)
    for label, items in (("ids missing from the dataset", missing), ("ids not in the source", extra),
                         ("manifests differ from the source", differ), ("rows differ in status or path", meta),
                         ("source manifests unreadable", bad)):
        if items:
            problems.append(f"{len(items)} {label}, e.g. {items[0]}")
    got = c.counts_of(rows.values())
    if (got["total_items"], got["active_manifests"]) != (counts.get("total_items"), counts.get("active_manifests")) \
            or {k: v for k, v in got["by_type"].items() if v} != counts.get("by_type"):
        problems.append(f"counts differ from index.json: {got['by_type']} against {counts.get('by_type')}")
    listed = {p for p, _ in entries}
    on_disk = {p.relative_to(tree).as_posix() for d in c.DIRS for p in (tree / d).rglob("manifest.json")}
    return problems, {"source_rows": len(entries), "hash_compared": key, "ids_equal": not (missing or extra),
                      "manifests_differing": len(differ), "index_json_by_type": counts.get("by_type"),
                      "files_not_in_index_json": len(on_disk - listed)}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dataset", type=Path, required=True, help="local copy of a release")
    ap.add_argument("--root", type=Path, help="catalog tree to compare with")
    ap.add_argument("--ignore-run-stamp", action="store_true")
    ap.add_argument("--orphans", type=Path, help="write the manifests that index.json does not list to this file")
    a = ap.parse_args(argv)
    problems, rows, catalog = check_release(a.dataset)
    report: dict[str, Any] = {"seq": catalog["seq"], "counts": catalog["counts"], "shards": len(catalog["shards"])}
    if a.root:
        more, report["source"] = check_source(rows, a.root, a.ignore_run_stamp)
        problems += more
        if a.orphans:
            listed = {p for p, _ in c.read_tree(a.root)[0]}
            a.orphans.write_text("".join(sorted(
                f"{p}\n" for d in c.DIRS for f in (a.root / d).rglob("manifest.json")
                if (p := f.relative_to(a.root).as_posix()) not in listed)))
    report.update(ok=not problems, problems=problems[:50])
    print(json.dumps(report, indent=2, ensure_ascii=False))
    return 0 if not problems else 1


if __name__ == "__main__":
    sys.exit(main())
