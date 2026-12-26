#!/usr/bin/env python3
"""Bring the published catalog up to date with its sources, in one commit.

    # everything local, nothing remote is written
    python scripts/v3/sync_incremental.py --dry-run --base ./v3-out --out ./v3-next
    # the real thing (HF_TOKEN in the environment)
    python scripts/v3/sync_incremental.py --publish

Steps: load state, list the sources, validate and hash, diff against the
state, rewrite the affected shards, verify, publish. The state is written
only after the commit succeeded, so a failed run changes nothing and the next
one repeats the work.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import tempfile
import time
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

import common as c
import export
import sources
from rebuild_state import rows_from_release
from stores import HfStore, LocalStore
from verify import check_file

SOURCES = (c.REGISTRY, c.CONTEXT_FORGE, c.COMMUNITY)
STATE_KEYS = [f.name for f in c.STATE_SCHEMA]
# What can change on a record while its manifest stays the same.
META_KEYS = ("is_latest", "status", "manifest_path", "updated_at")


class Abort(RuntimeError):
    """The run must not publish."""


def load_state(store) -> tuple[dict[str, dict[str, Any]], dict[str, Any], dict[str, Any]]:
    """State rows, their metadata and catalog.json, rebuilding state that does not belong to this release."""
    catalog_file = store.fetch("catalog.json")
    catalog = json.loads(catalog_file.read_text(encoding="utf-8"))
    if catalog.get("format") != c.FORMAT:
        raise Abort(f"unknown catalog format {catalog.get('format')!r}")
    path = store.fetch_state()
    state, meta = c.read_state(path) if path else ({}, {})
    if meta.get("release_sha256") != c.file_sha256(catalog_file):
        # Missing, or a commit went through and the state write after it did not.
        print("::warning::the state does not belong to the published release; rebuilding it from the shards")
        state = {r["id"]: r for r in rows_from_release(store.fetch, catalog)}
        meta = {"cursors": meta.get("cursors") or {}}
    if len(state) != catalog["counts"]["total_items"]:
        raise Abort("the state and catalog.json disagree on the number of records")
    return state, meta, catalog


def plan(state: dict[str, dict[str, Any]], listings: dict[str, sources.Listing], *,
         max_delete_pct: float, min_deletes: int) -> dict[str, Any]:
    """Steps 3 and 4: the target catalog and how it differs from the state."""
    quarantine: list[dict[str, Any]] = []
    seen: set[str] = set()
    fresh: list[dict[str, Any]] = []
    for name in SOURCES:
        if name in listings:
            got = c.load_rows(listings[name].root, listings[name].entries, quarantine, seen)
            wrong = [r["id"] for r in got if r["source"] != name]
            if wrong:
                raise Abort(f"{name}: {len(wrong)} records belong to another source, e.g. {wrong[0]}")
            fresh += got
    c.finish(fresh, {i: s["updated_at"] for i, s in state.items()})

    target = {r["id"]: r for r in fresh}
    # Skipped records and servers stay as they are published; so does a source that was not listed.
    held = {q["id"] for q in quarantine} | {q["manifest_path"] for q in quarantine}
    for i, s in state.items():
        if i not in target and (s["source"] not in listings or i in held or s["manifest_path"] in held
                                or s["source_id"] in listings[s["source"]].skipped):
            target[i] = dict(s)
    c.mark_latest(target.values())

    deleted = sorted(i for i in state if i not in target)
    had, gone = Counter(s["source"] for s in state.values()), Counter(state[i]["source"] for i in deleted)
    for name in listings:
        if had[name] and not any(r["source"] == name for r in fresh):
            raise Abort(f"{name}: the listing is empty but {had[name]} records are published")
        if gone[name] > max(min_deletes, had[name] * max_delete_pct / 100):
            raise Abort(f"{name}: {gone[name]} of {had[name]} records would be deleted "
                        f"(limit {max_delete_pct:g}%); nothing was published")

    inserts, updates, touched = [], [], []
    for i, r in target.items():
        old = state.get(i)
        if old is None:
            inserts.append(i)
        elif r["stable_hash"] != old["stable_hash"] or r["type"] != old["type"]:
            updates.append(i)
        else:
            r["content_hash"] = old["content_hash"]     # keep the manifest that is already published
            if any(r[k] != old[k] for k in META_KEYS):
                touched.append(i)
    return {"target": target, "inserts": inserts, "updates": updates, "touched": touched,
            "deletes": deleted, "quarantine": quarantine}


def rewrite(store, state, p: dict[str, Any], old: dict[str, Any], out: Path) -> dict[str, Any]:
    """Step 5: new files for the affected shards, their index, the change log and catalog.json."""
    target, seq = p["target"], old["seq"] + 1
    whole, touched = set(p["inserts"]) | set(p["updates"]), set(p["touched"])
    shards: dict[tuple[str, str], set[str]] = defaultdict(set)
    for i in whole | touched:
        shards[target[i]["type"], target[i]["shard"]].add(i)
    for i in p["deletes"] + p["updates"]:       # an update can move a record to another type
        shards[state[i]["type"], state[i]["shard"]].add(i)

    def patch(rel: str, ids: set[str], type_: str, schema) -> None:
        rows = {r["id"]: r for r in c.read_parquet(store.fetch(rel))}
        for i in ids:
            new = target.get(i)
            if new is None or new["type"] != type_:
                rows.pop(i, None)
            elif i in whole:
                rows[i] = new
            else:
                rows[i] = {**rows[i], **{k: new[k] for k in META_KEYS}}
        c.write_parquet(c.by_id(rows.values()), schema, out / rel)

    entries = {e["path"]: e for e in old["shards"] + old["index"]}
    changed: list[str] = []
    for (t, s), ids in sorted(shards.items()):
        rel = c.shard_path(t, s)
        patch(rel, ids, t, c.DATA_SCHEMA)
        entries[rel] = c.file_entry(out, rel, type=t, shard=s)
        changed.append(rel)
    for t in sorted({t for t, _ in shards}):
        rel = c.index_path(t)
        patch(rel, set().union(*(ids for (tt, _), ids in shards.items() if tt == t)), t, c.INDEX_SCHEMA)
        entries[rel] = c.file_entry(out, rel, type=t)
        changed.append(rel)

    log = f"changes/{seq:06d}.parquet"
    ops = ([("insert", i, target[i]) for i in p["inserts"]]
           + [("update", i, target[i]) for i in p["updates"] + p["touched"]]
           + [("delete", i, state[i]) for i in p["deletes"]])
    c.write_parquet([{"seq": seq, "op": op, "id": i, "type": r["type"],
                      "content_hash": None if op == "delete" else r["content_hash"]}
                     for op, i, r in sorted(ops, key=lambda x: x[1])], c.CHANGE_SCHEMA, out / log)
    catalog = {**old, "seq": seq, "generated_at": c.now(), "counts": c.counts_of(target.values()),
               "shards": [entries[e["path"]] for e in old["shards"]],
               "index": [entries[e["path"]] for e in old["index"]],
               "changes": old["changes"] + [c.file_entry(out, log, seq=seq)]}
    c.write_json(out / "catalog.json", catalog)
    changed += [log, "catalog.json"]
    c.write_card(out / "README.md", seq)
    if (out / "README.md").read_bytes() != store.fetch("README.md").read_bytes():
        changed.append("README.md")
    return {"catalog": catalog, "files": changed}


def verify_changed(out: Path, new: dict[str, Any], target: dict[str, dict[str, Any]]) -> None:
    """Step 6: every rewritten file, and the row count of every shard, against the target state."""
    problems: list[str] = []
    want = Counter((r["type"], r["shard"]) for r in target.values())
    per_type = Counter(r["type"] for r in target.values())
    files = set(new["files"])
    for e in new["catalog"]["shards"] + new["catalog"]["index"]:
        expected = want[e["type"], e["shard"]] if "shard" in e else per_type[e["type"]]
        if e["rows"] != expected:
            problems.append(f"{e['path']}: {e['rows']} rows, the state has {expected}")
        if e["path"] in files:
            for r in check_file(out, e, problems):
                t = target.get(r["id"])
                if t is None or any(r[k] != t[k] for k in ("content_hash", *META_KEYS)):
                    problems.append(f"{e['path']}: {r['id']} differs from the state")
                    break
    if problems:
        raise Abort("verification failed: " + "; ".join(problems[:10]))


def run(reader, writer, listings: dict[str, sources.Listing], work: Path, *,
        max_delete_pct: float = 10, min_deletes: int = 5) -> dict[str, Any]:
    """Steps 1 and 3 to 7 for sources that are already listed."""
    started = time.time()
    parent = reader.head()
    state, meta, old = load_state(reader)
    p = plan(state, listings, max_delete_pct=max_delete_pct, min_deletes=min_deletes)
    report = {"seq": old["seq"], "committed": False,
              **{k: len(p[k]) for k in ("inserts", "updates", "touched", "deletes")},
              "quarantined": len(p["quarantine"]), "skipped_servers": sum(len(x.skipped) for x in listings.values()),
              "records": len(p["target"]),
              "by_source": dict(sorted(Counter(r["source"] for r in p["target"].values()).items()))}
    # Overwritten on every run: what was skipped and what the registry answered.
    c.write_json(work / "quarantine.json", p["quarantine"])
    extra = {"quarantine/latest.json": work / "quarantine.json",
             **{f"raw/{raw.name}": raw for raw in (work / "raw").glob("*")}}
    for name in sorted(set().union(*(x.skipped for x in listings.values())))[:20]:
        print(f"::warning::could not process {name}; what is published for it stays")
    for x in p["quarantine"][:20]:
        print(f"::warning::quarantined {x['manifest_path']}: {x['reason']}")

    if not (p["inserts"] or p["updates"] or p["touched"] or p["deletes"]):
        writer.put_bucket(extra)
        return {**report, "seconds": round(time.time() - started, 1)}

    out = work / "release"
    new = rewrite(reader, state, p, old, out)
    verify_changed(out, new, p["target"])
    seq = new["catalog"]["seq"]
    state_file = work / "hashes.parquet"
    cursors = {**(meta.get("cursors") or {}), **{n: x.cursor for n, x in listings.items()}}
    c.write_state([{k: r[k] for k in STATE_KEYS} for r in p["target"].values()], state_file, seq=seq,
                  release_sha256=c.file_sha256(out / "catalog.json"), cursors=cursors)

    message = f"sync {seq}: +{report['inserts']} ~{report['updates'] + report['touched']} -{report['deletes']}"
    commit = writer.commit({rel: out / rel for rel in new["files"]}, message, parent)
    # Only now, and the state last: bucket writes are not transactional.
    writer.put_bucket(extra)
    writer.put_bucket({c.STATE_PATH: state_file})
    return {**report, "seq": seq, "committed": True, "commit": commit, "message": message,
            "files": len(new["files"]), "bytes": sum((out / f).stat().st_size for f in new["files"]),
            "seconds": round(time.time() - started, 1)}


def first_release(store, writer, listings: dict[str, sources.Listing], work: Path) -> dict[str, Any]:
    """Fill an empty dataset with everything the sources list, in one commit."""
    started = time.time()
    parent = store.head()
    quarantine: list[dict[str, Any]] = []
    rows: list[dict[str, Any]] = []
    seen: set[str] = set()
    for name in SOURCES:
        got = c.load_rows(listings[name].root, listings[name].entries, quarantine, seen)
        if not got or any(r["source"] != name for r in got):
            raise Abort(f"{name}: the listing is empty or holds records of another source; nothing was published")
        if listings[name].skipped:              # nothing published yet that could be kept for them
            print(f"::warning::{name}: {len(listings[name].skipped)} servers could not be processed and are missing")
        rows += got
    c.finish(rows)
    c.mark_latest(rows)
    release = work / "first"
    catalog = export.write_release(rows, release, {n: x.cursor for n, x in listings.items()})
    problems: list[str] = []
    for e in catalog["shards"] + catalog["index"]:
        check_file(release / "dataset", e, problems)
    if problems:
        raise Abort("verification failed: " + "; ".join(problems[:10]))
    files = {p.relative_to(release / "dataset").as_posix(): p for p in (release / "dataset").rglob("*") if p.is_file()}
    commit = writer.commit(files, "sync 0: first release", parent)
    c.write_json(work / "quarantine.json", quarantine)
    writer.put_bucket({"quarantine/latest.json": work / "quarantine.json",
                       **{f"raw/{raw.name}": raw for raw in (work / "raw").glob("*")}})
    writer.put_bucket({c.STATE_PATH: release / "bucket" / c.STATE_PATH})
    return {"seq": 0, "committed": True, "commit": commit, "records": len(rows), "quarantined": len(quarantine),
            "skipped_servers": sum(len(x.skipped) for x in listings.values()),
            "by_source": catalog["counts"]["by_source"], "files": len(files), "seconds": round(time.time() - started, 1)}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument("--dry-run", action="store_true", help="write the result to --out only")
    mode.add_argument("--publish", action="store_true", help="commit to the dataset and update the bucket")
    ap.add_argument("--first-release", action="store_true", help="fill an empty dataset; refused if it has a release")
    ap.add_argument("--root", type=Path, default=c.SCRIPTS.parent, help="Git checkout with the community entries")
    ap.add_argument("--base", type=Path, help="dry run from this local release instead of Hugging Face")
    ap.add_argument("--out", type=Path, help="new or empty directory for a dry run")
    ap.add_argument("--sources", default=",".join(SOURCES), help="comma list; the others stay as published")
    ap.add_argument("--harvest-dir", type=Path, help="reuse a finished registry harvest")
    ap.add_argument("--registry-base", default="https://registry.modelcontextprotocol.io")
    ap.add_argument("--context-forge", default="IBM/mcp-context-forge@main")
    ap.add_argument("--max-delete-pct", type=float, default=10, help="abort above this share of a source")
    ap.add_argument("--dataset", default=c.DATASET_ID)
    ap.add_argument("--bucket", default=c.BUCKET_ID)
    a = ap.parse_args(argv)
    names = [s for s in a.sources.split(",") if s]
    if not names or set(names) - set(SOURCES):
        ap.error(f"--sources must be some of {', '.join(SOURCES)}")
    if a.first_release and (a.base or set(names) != set(SOURCES)):
        ap.error("--first-release needs all sources and an empty dataset, not --base")
    if a.publish and (a.base or a.out):
        ap.error("--base and --out belong to --dry-run")
    if a.publish and a.harvest_dir:
        ap.error("--harvest-dir belongs to --dry-run: a finished harvest does not say which servers it skipped")
    if a.publish and not os.environ.get("HF_TOKEN"):
        ap.error("HF_TOKEN is not set")
    if a.dry_run and (not a.out or (a.out.exists() and any(a.out.iterdir()))):
        ap.error("--dry-run needs --out, a new or empty directory")

    with tempfile.TemporaryDirectory(prefix="catalog-v3-") as tmp:
        work = Path(tmp)
        remote = HfStore(a.dataset, a.bucket, work / "remote") if a.publish or not a.base else None
        reader = LocalStore(a.base) if a.base else remote
        writer = LocalStore(a.out) if a.dry_run else remote
        try:
            reader.head()                       # fail before a long harvest, not after it
            if reader.released() == a.first_release:
                raise Abort("the dataset already has a release; run without --first-release" if a.first_release
                            else "the dataset is empty; publish the first release with --first-release")
            listings = {}
            if c.REGISTRY in names:
                listings[c.REGISTRY] = (sources.harvested(a.harvest_dir) if a.harvest_dir
                                        else sources.mcp_registry(work, a.registry_base))
            if c.CONTEXT_FORGE in names:
                listings[c.CONTEXT_FORGE] = sources.context_forge(work, *a.context_forge.split("@", 1))
            if c.COMMUNITY in names:
                listings[c.COMMUNITY] = sources.community(a.root)
            if a.dry_run and a.base:            # the output is then a complete release
                shutil.copytree(a.base, a.out, dirs_exist_ok=True)
            report = (first_release(reader, writer, listings, work) if a.first_release
                      else run(reader, writer, listings, work, max_delete_pct=a.max_delete_pct))
        except Abort as e:
            print(f"::error::{e}")
            return 1
    if a.dry_run:                               # nothing was published, whatever it would have been
        report["would_commit"] = report.pop("committed")
        report.pop("commit", None)
    report["dry_run"] = a.dry_run
    print(json.dumps(report, indent=2))
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as f:
            f.write("### Catalog v3 sync\n\n```json\n" + json.dumps(report, indent=2) + "\n```\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
