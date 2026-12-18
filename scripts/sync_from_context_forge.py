#!/usr/bin/env python3
"""
Ingest MCP servers published by IBM in the open-source mcp-context-forge
project into the agent-matrix catalog.

Two upstream artefacts are read:

  * mcp-catalog.yml             — IBM's curated list of remote MCP endpoints
  * mcp-servers/{python,go,rust}/<name>/
                                — IBM-authored reference servers

For every upstream entry we generate a per-server manifest at
`servers/ibm-context-forge/<synthesised-id>/manifest.json` and merge it into
the top-level `index.json`.

Production-safety invariants enforced here:

  1. We only ever write under `servers/ibm-context-forge/` — never under any
     other provider directory. Existing registry-sourced manifests are
     untouched.
  2. When updating an existing manifest, we refuse to overwrite a file whose
     `_source` is anything other than "mcp-context-forge".
  3. Pruning of disappeared upstream entries is OPT-IN via --prune-removed.
  4. A shrink-guard in the calling workflow validates the post-merge
     active-manifest count before any commit is made.
  5. Community submissions (servers/<slug>/manifest.json) are indexed by
     both sync workflows, and a registry rebuild restores every row it did
     not produce itself (see preserve_addons and include_community).

The script is idempotent: re-running on an unchanged upstream produces zero
file diffs and an empty `summary` action list.

Usage:
    python scripts/sync_from_context_forge.py \
        --repo IBM/mcp-context-forge \
        --ref  main \
        [--prune-removed] \
        [--report /tmp/sync_report.json]
"""

from __future__ import annotations

from collections import Counter
import argparse
import datetime
import hashlib
import json
import os
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

import httpx
import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))
import catalog_index  # noqa: E402

OUR_SOURCE = "mcp-context-forge"
PROVIDER_DIR = "ibm-context-forge"   # all manifests written by us live here
DEFAULT_TIMEOUT = 30.0


# --------------------------- helpers ---------------------------

def _slug(s: str) -> str:
    """Lowercase + ASCII-safe + hyphenated; strip leading/trailing dashes."""
    s = (s or "").lower()
    s = re.sub(r"[^a-z0-9]+", "-", s)
    return s.strip("-") or "x"


def _hash10(s: str) -> str:
    return hashlib.sha256(s.encode("utf-8")).hexdigest()[:10]


def _http_get_text(url: str, *, token: Optional[str] = None) -> str:
    headers = {"User-Agent": "agent-matrix-catalog/sync-context-forge"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    with httpx.Client(timeout=DEFAULT_TIMEOUT, follow_redirects=True) as c:
        r = c.get(url, headers=headers)
        r.raise_for_status()
        return r.text


def _http_get_json(url: str, *, token: Optional[str] = None) -> Any:
    headers = {
        "User-Agent": "agent-matrix-catalog/sync-context-forge",
        "Accept": "application/vnd.github+json",
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"
    with httpx.Client(timeout=DEFAULT_TIMEOUT, follow_redirects=True) as c:
        r = c.get(url, headers=headers)
        r.raise_for_status()
        return r.json()


# --------------------------- data shapes ---------------------------

@dataclass
class ContextForgeEntry:
    """One entry destined for the agent-matrix catalog."""
    cat_id: str                      # synthesised catalog ID
    manifest_path: str               # relative to repo root
    name: str
    transport: str                   # SSE | STREAMABLEHTTP | STDIO
    version: str = "1.0.0"
    manifest: Dict[str, Any] = field(default_factory=dict)  # written to disk


@dataclass
class SyncReport:
    added: List[str] = field(default_factory=list)
    updated: List[str] = field(default_factory=list)
    removed: List[str] = field(default_factory=list)
    skipped_collisions: List[str] = field(default_factory=list)
    fetched_catalog: int = 0
    fetched_repo_servers: int = 0

    def summary(self) -> Dict[str, int]:
        return {
            "fetched_catalog_entries": self.fetched_catalog,
            "fetched_repo_servers":    self.fetched_repo_servers,
            "added":                   len(self.added),
            "updated":                 len(self.updated),
            "removed":                 len(self.removed),
            "skipped_collisions":      len(self.skipped_collisions),
        }


# --------------------------- parser A: mcp-catalog.yml ---------------------------

def parse_catalog_yml(text: str, *, source_url: str) -> List[ContextForgeEntry]:
    """Parse IBM's mcp-catalog.yml top-level list of remote MCP endpoints."""
    data = yaml.safe_load(text)
    if isinstance(data, dict):
        # IBM's mcp-catalog.yml uses `catalog_servers`. Older / forked
        # variants may use one of the alternative keys below.
        for key in ("catalog_servers", "servers", "catalog", "entries", "items"):
            if isinstance(data.get(key), list):
                data = data[key]
                break
    if not isinstance(data, list):
        raise ValueError("mcp-catalog.yml: expected a top-level list of entries")

    out: List[ContextForgeEntry] = []
    now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()
    for raw in data:
        if not isinstance(raw, dict):
            continue
        ibm_id    = str(raw.get("id") or raw.get("name") or "").strip()
        name      = str(raw.get("name") or ibm_id).strip()
        url       = str(raw.get("url") or "").strip()
        if not ibm_id or not name or not url:
            continue
        transport = (raw.get("transport") or "SSE").upper()
        if transport not in {"SSE", "STREAMABLEHTTP", "STDIO", "WEBSOCKET", "HTTP"}:
            transport = "SSE"
        cat_id = f"mcp.ibm-cf.{_slug(ibm_id)}.{transport.lower()}.{_hash10(url)}"
        manifest_path = f"servers/{PROVIDER_DIR}/{cat_id}/manifest.json"

        manifest = {
            "id":          cat_id,
            "type":        "mcp_server",
            "name":        name,
            "version":     "1.0.0",
            "status":      "active",
            "transport":   transport,
            "summary":     str(raw.get("description") or name),
            "description": str(raw.get("description") or name),
            "homepage":    raw.get("repo") or None,
            "source_url":  url,
            "providers":   [str(raw.get("provider") or "")] if raw.get("provider") else [],
            "categories":  [str(raw.get("category") or "")] if raw.get("category") else [],
            "auth": {
                "type":             raw.get("auth_type"),
                "requires_api_key": bool(raw.get("requires_api_key", False)),
                "secure":           bool(raw.get("secure", False)),
            },
            "install":     raw.get("install") or None,

            # Provenance
            "_source":            OUR_SOURCE,
            "_source_kind":       "catalog",
            "_source_id":         ibm_id,
            "_source_url":        source_url,
            "_source_synced_at":  now_iso,
        }
        out.append(ContextForgeEntry(
            cat_id=cat_id, manifest_path=manifest_path,
            name=name, transport=transport, manifest=manifest,
        ))
    return out


# --------------------------- parser B: mcp-servers/<lang>/<name>/ ---------------------------

LANG_INSTALL_HINTS = {
    "python": "pip install <package>",
    "go":     "go install github.com/{repo}/mcp-servers/go/{name}@{ref}",
    "rust":   "cargo install --git https://github.com/{repo} --branch {ref} {name}",
}


def parse_repo_servers(
    repo: str, ref: str, tree_entries: Iterable[Dict[str, Any]],
) -> List[ContextForgeEntry]:
    """
    From a flat list of repo paths (from the GitHub Trees API), identify
    self-contained MCP servers under mcp-servers/{python,go,rust}/<name>/
    and emit one catalog entry per server.
    """
    # Bucket: (lang, name) -> True if we've seen any file under that prefix
    seen: Dict[Tuple[str, str], bool] = {}
    for ent in tree_entries:
        path = ent.get("path") or ""
        if not path.startswith("mcp-servers/"):
            continue
        parts = path.split("/")
        if len(parts) < 3:
            continue
        _, lang, name = parts[0], parts[1], parts[2]
        if lang not in {"python", "go", "rust"}:
            continue
        if name in {"templates"}:
            continue
        seen[(lang, name)] = True

    out: List[ContextForgeEntry] = []
    now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()
    for (lang, name) in sorted(seen):
        homepage = f"https://github.com/{repo}/tree/{ref}/mcp-servers/{lang}/{name}"
        ident_url = f"github.com/{repo}#mcp-servers/{lang}/{name}"
        cat_id = f"mcp.ibm-cf.{lang}-{_slug(name)}.stdio.{_hash10(ident_url)}"
        manifest_path = f"servers/{PROVIDER_DIR}/{cat_id}/manifest.json"

        install_hint = LANG_INSTALL_HINTS.get(lang, "").format(
            repo=repo, ref=ref, name=name,
        )
        description = (
            f"IBM mcp-context-forge {lang} reference server: {name}. "
            f"See {homepage} for usage."
        )
        manifest = {
            "id":          cat_id,
            "type":        "mcp_server",
            "name":        f"ibm-context-forge/{lang}/{name}",
            "version":     "1.0.0",
            "status":      "active",
            "transport":   "STDIO",
            "summary":     f"IBM mcp-context-forge reference server ({lang}): {name}",
            "description": description,
            "homepage":    homepage,
            "source_url":  homepage,
            "providers":   ["IBM"],
            "categories":  ["Reference"],
            "auth":        {"type": "Open", "requires_api_key": False, "secure": False},
            "install":     install_hint or None,
            "language":    lang,

            # Provenance
            "_source":            OUR_SOURCE,
            "_source_kind":       "server-repo",
            "_source_id":         f"{lang}/{name}",
            "_source_path":       f"mcp-servers/{lang}/{name}",
            "_source_url":        homepage,
            "_source_synced_at":  now_iso,
        }
        out.append(ContextForgeEntry(
            cat_id=cat_id, manifest_path=manifest_path,
            name=manifest["name"], transport="STDIO", manifest=manifest,
        ))
    return out


# --------------------------- index merge ---------------------------

def load_index(repo_root: Path) -> Dict[str, Any]:
    """Full index (rows included), from the sharded or the old single-file form."""
    return catalog_index.load(repo_root)


def save_index(repo_root: Path, idx: Dict[str, Any]) -> None:
    """Always written sharded: index.json header + index/<type>-<hex>.json."""
    catalog_index.save(repo_root, idx)


def existing_source(repo_root: Path, manifest_path: str) -> Optional[str]:
    """Return the `_source` field of an existing manifest, or None if absent."""
    p = repo_root / manifest_path
    if not p.exists():
        return None
    try:
        m = json.loads(p.read_text())
        return m.get("_source")
    except Exception:
        return None


_VOLATILE_FIELDS = {"_source_synced_at"}


def _stable_view(m: Dict[str, Any]) -> Dict[str, Any]:
    return {k: v for k, v in m.items() if k not in _VOLATILE_FIELDS}


def write_manifest(repo_root: Path, entry: ContextForgeEntry) -> bool:
    """Write the manifest if its meaningful content changed. Return True iff
    a non-volatile field changed (i.e. not just `_source_synced_at`)."""
    p = repo_root / entry.manifest_path
    p.parent.mkdir(parents=True, exist_ok=True)
    new_text = json.dumps(entry.manifest, indent=2, sort_keys=True) + "\n"
    if p.exists():
        try:
            old = json.loads(p.read_text())
        except Exception:
            old = None
        if isinstance(old, dict) and _stable_view(old) == _stable_view(entry.manifest):
            # Content unchanged; don't churn the file or report it as updated.
            return False
    p.write_text(new_text)
    return True


def merge_into_index(
    repo_root: Path, entries: List[ContextForgeEntry],
    *, prune_removed: bool, report: SyncReport,
) -> Dict[str, Any]:
    idx = load_index(repo_root)

    # Existing manifest_path → item lookup, by source.
    existing_items: Dict[str, Dict[str, Any]] = {
        it.get("manifest_path"): it for it in (idx.get("items") or []) if isinstance(it, dict)
    }
    # The flat `manifests` list is the source of truth for "active". Anything
    # not in this list is "inactive" / disabled and won't be touched.
    existing_manifests: List[str] = list(idx.get("manifests") or [])

    our_existing_paths = {
        path for path, it in existing_items.items()
        if path and path.startswith(f"servers/{PROVIDER_DIR}/")
        and existing_source(repo_root, path) == OUR_SOURCE
    }

    new_paths: List[str] = []
    new_items: List[Dict[str, Any]] = []

    seen = set()
    for e in entries:
        if e.manifest_path in seen:
            raise ValueError(f"duplicate upstream path: {e.manifest_path}")
        seen.add(e.manifest_path)
        # Collision check: never overwrite a path owned by a different source.
        owner = existing_source(repo_root, e.manifest_path)
        if (repo_root / e.manifest_path).exists() and owner != OUR_SOURCE:
            report.skipped_collisions.append(e.manifest_path)
            continue

        was_new = e.manifest_path not in our_existing_paths
        wrote = write_manifest(repo_root, e)
        if was_new:
            report.added.append(e.cat_id)
        elif wrote:
            report.updated.append(e.cat_id)

        new_paths.append(e.manifest_path)
        new_items.append({
            "id":            e.cat_id,
            "manifest_path": e.manifest_path,
            "name":          e.name,
            "status":        "active",
            "transport":     e.transport,
            "type":          "mcp_server",
            "version":       e.version,
        })

    # Pruning: remove our entries that disappeared upstream.
    upstream_paths = {e.manifest_path for e in entries}
    if prune_removed:
        stale = our_existing_paths - upstream_paths
        for p in sorted(stale):
            disk_path = repo_root / p
            if disk_path.exists():
                try:
                    disk_path.unlink()
                except OSError:
                    pass
            # Also remove the manifest dir if empty.
            try:
                disk_path.parent.rmdir()
            except OSError:
                pass
            report.removed.append(p)

    # Preserve missing upstream entries unless explicitly pruned.
    replaced = set(new_paths) | (our_existing_paths if prune_removed else set())
    # Rebuild manifests + items: registry-sourced + (kept) IBM-sourced.
    foreign_items = [
        it for it in (idx.get("items") or [])
        if isinstance(it, dict)
        and it.get("manifest_path") not in replaced
    ]
    foreign_manifests = [
        m for m in existing_manifests
        if m not in replaced
    ]

    merged_manifests = sorted(set(foreign_manifests) | set(new_paths))
    merged_items = foreign_items + new_items
    # Keep items sorted by id for deterministic diffs.
    merged_items.sort(key=lambda it: (it.get("id") or ""))

    if not new_paths:
        raise ValueError("no usable Context Forge entries")
    if (merged_items == idx.get("items") and merged_manifests == existing_manifests
            and not report.updated and not report.added):
        return idx
    idx["manifests"] = merged_manifests
    idx["items"] = merged_items
    recount(idx)
    idx["generated_at"] = datetime.datetime.now(datetime.timezone.utc).isoformat()
    save_index(repo_root, idx)
    return idx


COMMUNITY_SOURCE = "community"
_TYPES = {"mcp_server", "tool", "agent"}


_COMMUNITY_DIRS = {"servers": "mcp_server", "agents": "agent", "tools": "tool"}


def _is_community_path(path: str) -> bool:
    """Submissions live one level deep: servers|agents|tools/<slug>/manifest.json.

    Registry and IBM entries are always two levels deep (<group>/<variant>/),
    so the depth alone tells them apart.
    """
    parts = (path or "").split("/")
    return (len(parts) == 3 and parts[0] in _COMMUNITY_DIRS and parts[2] == "manifest.json"
            and parts[1] != PROVIDER_DIR)


def _row_source(path: str) -> str:
    if path.startswith(f"servers/{PROVIDER_DIR}/"):
        return OUR_SOURCE
    if _is_community_path(path):
        return COMMUNITY_SOURCE
    return "registry"


def _registry_owned(root: Path, path: str) -> bool:
    """True when the file on disk was written by the registry harvester."""
    try:
        m = json.loads((root / path).read_text())
    except Exception:
        return False
    src = str((m.get("provenance") or {}).get("source") or "")
    return src == "mcp-registry" or src.startswith("promotion:")


def recount(idx):
    active = set(idx["manifests"])
    rows = idx["items"]
    by_type = Counter(it["type"] for it in rows if it.get("manifest_path") in active
                      and it.get("status", "active") == "active")
    if sum(by_type.values()) != len(active) or len(active) != len(idx["manifests"]):
        raise ValueError("active item and manifest counts disagree")
    sources = Counter(_row_source(it.get("manifest_path") or "") for it in rows)
    idx.setdefault("counts", {}).update(
        active_manifests=len(active), total_items=len(rows), by_type=dict(by_type),
        sources={OUR_SOURCE: sources[OUR_SOURCE], COMMUNITY_SOURCE: sources[COMMUNITY_SOURCE],
                 "registry": sources["registry"]},
    )


def _store(root, idx, items, manifests):
    items = sorted(items, key=lambda it: (it.get("id") or "", it.get("manifest_path") or ""))
    manifests = sorted(set(manifests))
    if items == idx.get("items") and manifests == idx.get("manifests"):
        return idx
    idx["items"], idx["manifests"] = items, manifests
    recount(idx)
    save_index(root, idx)
    return idx


def preserve_addons(root, previous):
    """Carry non-registry rows forward when the registry rebuilds index.json.

    The registry harvester writes index.json from scratch, so it drops every
    row it did not produce itself: IBM context-forge entries and community
    submissions. Rows whose manifest still exists and was not written by the
    harvester are restored from the previous index with their status.
    Registry-owned rows that the registry no longer lists stay dropped.
    """
    root = Path(root)
    prefix = f"servers/{PROVIDER_DIR}/"
    idx = load_index(root)
    present = {it.get("manifest_path") for it in idx["items"]}
    was_active = set(previous.get("manifests") or [])
    carried = []
    for it in previous.get("items") or []:
        path = it.get("manifest_path") or ""
        if not path or path in present:
            continue
        if path.startswith(prefix):
            if existing_source(root, path) != OUR_SOURCE:
                raise ValueError(f"missing or overwritten IBM manifest: {path}")
        elif not (root / path).exists() or _registry_owned(root, path):
            continue
        carried.append(it)
        present.add(path)
    return _store(root, idx, idx["items"] + carried,
                  idx["manifests"] + [it["manifest_path"] for it in carried
                                      if it["manifest_path"] in was_active])


def include_community(root, skipped=None):
    """Index merged submissions (servers|agents|tools/<slug>/manifest.json).

    A submission PR only adds the folder, so before this step an accepted
    entry never reached the root index that MatrixHub ingests. Rows that
    already exist keep their status, so a maintainer can still disable one.
    A manifest whose id is already indexed under another path is skipped.
    """
    root = Path(root)
    idx = load_index(root)
    present = {it.get("manifest_path") for it in idx["items"]}
    ids = {it.get("id") for it in idx["items"]}
    added, items = [], list(idx["items"])
    candidates = sorted(p for d in _COMMUNITY_DIRS for p in (root / d).glob("*/manifest.json"))
    for p in candidates:
        path = p.relative_to(root).as_posix()
        if not _is_community_path(path) or path in present:
            continue
        try:
            m = json.loads(p.read_text())
        except Exception:
            m = None
        ok = (isinstance(m, dict) and m.get("type") == _COMMUNITY_DIRS[path.split("/")[0]]
              and all(isinstance(m.get(k), str) and m[k].strip() for k in ("id", "name", "version")))
        if not ok or m["id"] in ids:
            if skipped is not None:
                skipped.append(path)
            continue
        server = (m.get("mcp_registration") or {}).get("server") or {}
        items.append({
            "id": m["id"], "manifest_path": path, "name": m["name"], "status": "active",
            "transport": server.get("transport") or m.get("transport"),
            "type": m["type"], "version": m["version"],
        })
        ids.add(m["id"])
        added.append(path)
    _store(root, idx, items, idx["manifests"] + added)
    return added


# --------------------------- main ---------------------------

def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", default="IBM/mcp-context-forge",
                    help="Upstream owner/name (default: IBM/mcp-context-forge)")
    ap.add_argument("--ref", default="main",
                    help="Git ref of the upstream repo (default: main)")
    ap.add_argument("--prune-removed", action="store_true",
                    help="Delete IBM-sourced entries no longer present upstream")
    ap.add_argument("--report", default=None,
                    help="Write a JSON report of actions taken to this path")
    args = ap.parse_args()

    token = os.environ.get("GITHUB_TOKEN") or None
    repo_root = Path.cwd()
    report = SyncReport()
    entries: List[ContextForgeEntry] = []

    # 1) Parse mcp-catalog.yml
    cat_url = f"https://raw.githubusercontent.com/{args.repo}/{args.ref}/mcp-catalog.yml"
    try:
        cat_text = _http_get_text(cat_url, token=token)
        cat_entries = parse_catalog_yml(cat_text, source_url=cat_url)
        entries.extend(cat_entries)
        report.fetched_catalog = len(cat_entries)
        print(f"parsed {len(cat_entries)} entries from {cat_url}")
    except Exception as exc:
        print(f"::error::could not fetch/parse mcp-catalog.yml: {exc}")
        return 1

    # 2) Walk mcp-servers/{python,go,rust} via the Trees API.
    try:
        tree = _http_get_json(
            f"https://api.github.com/repos/{args.repo}/git/trees/{args.ref}?recursive=1",
            token=token,
        )
        if tree.get("truncated"):
            raise ValueError("truncated upstream tree")
        repo_entries = parse_repo_servers(args.repo, args.ref, tree.get("tree") or [])
        entries.extend(repo_entries)
        report.fetched_repo_servers = len(repo_entries)
        print(f"parsed {len(repo_entries)} entries from mcp-servers/")
    except Exception as exc:
        print(f"::error::could not walk mcp-servers/ tree: {exc}")
        return 1

    if not cat_entries or not repo_entries:
        print("::error::no entries parsed from upstream — refusing to mutate index")
        return 1

    # 3) Merge.
    merge_into_index(repo_root, entries, prune_removed=args.prune_removed, report=report)
    # Both sync workflows apply the same overlay so they never undo each other.
    # A bad submission is reported but does not block IBM updates.
    community_skipped: List[str] = []
    for path in include_community(repo_root, community_skipped):
        print(f"indexed community submission {path}")
    for path in community_skipped:
        print(f"::warning::community manifest not indexed (invalid or duplicate id): {path}")

    summary = report.summary()
    print("summary:", json.dumps(summary, indent=2))

    if args.report:
        Path(args.report).write_text(json.dumps({
            "summary": summary,
            "added":   report.added,
            "updated": report.updated,
            "removed": report.removed,
            "skipped_collisions": report.skipped_collisions,
        }, indent=2))

    return 0


if __name__ == "__main__":
    sys.exit(main())
