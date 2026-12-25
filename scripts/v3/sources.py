"""List the three catalog sources in full. Any failure raises: a partial list must never look complete."""
from __future__ import annotations

import json
import logging
import os
from pathlib import Path
from typing import Any, NamedTuple

import pyarrow as pa

import common as c


class Listing(NamedTuple):
    root: Path                                  # directory the manifest paths are relative to
    entries: list[tuple[str, str]]              # (manifest_path, status)
    cursor: dict[str, Any]
    skipped: frozenset[str] = frozenset()       # servers that are listed but could not be processed


class _Skipped(logging.Handler):
    """The harvester logs a server it cannot process and carries on. Without this, that server would look deleted."""

    def __init__(self) -> None:
        super().__init__(logging.ERROR)
        self.names: set[str] = set()

    def emit(self, record: logging.LogRecord) -> None:
        if str(record.msg).startswith("Failed to process server") and record.args:
            self.names.add(str(record.args[0]))


def mcp_registry(work: Path, base_url: str) -> Listing:
    """Run the same harvester as sync.yml into an empty directory, keeping the raw answers."""
    from mcp_ingest.registry import harvest
    raw = work / "raw" / f"{c.REGISTRY}.jsonl.zst"
    raw.parent.mkdir(parents=True, exist_ok=True)
    listed = c.now()
    count = 0

    class Recorder(harvest.RegistryClient):
        def iter_servers_latest(self, *args: Any, **kwargs: Any):
            nonlocal count
            with pa.output_stream(str(raw), compression="zstd") as out:
                for entry in super().iter_servers_latest(*args, **kwargs):
                    out.write((json.dumps(entry, ensure_ascii=True) + "\n").encode())
                    count += 1
                    yield entry

    skipped = _Skipped()
    harvest.log.addHandler(skipped)
    original, harvest.RegistryClient = harvest.RegistryClient, Recorder
    try:
        out = work / "harvest"
        harvest.harvest_registry(registry_base_url=base_url, out_dir=out)
    finally:
        harvest.RegistryClient = original
        harvest.log.removeHandler(skipped)
    entries, _ = c.read_tree(out)
    return Listing(out, entries, {"listed_at": listed, "registry_entries": count}, frozenset(skipped.names))


def harvested(out: Path) -> Listing:
    """A directory the harvester wrote earlier."""
    entries, _ = c.read_tree(out)
    entries = [(p, s) for p, s in entries if c.source_of({}, p) == c.REGISTRY]
    index = json.loads((out / "index.json").read_text(encoding="utf-8"))
    return Listing(out, entries, {"listed_at": index.get("generated_at")})


def context_forge(work: Path, repo: str, ref: str) -> Listing:
    """IBM's list, read with the parsers of sync_from_context_forge.py."""
    import sync_from_context_forge as ibm
    token = os.environ.get("GITHUB_TOKEN") or None
    listed = c.now()
    url = f"https://raw.githubusercontent.com/{repo}/{ref}/mcp-catalog.yml"
    remote = ibm.parse_catalog_yml(ibm._http_get_text(url), source_url=url)
    tree = ibm._http_get_json(f"https://api.github.com/repos/{repo}/git/trees/{ref}?recursive=1", token=token)
    if tree.get("truncated"):
        raise RuntimeError("Context Forge: the repository tree is truncated")
    local = ibm.parse_repo_servers(repo, ref, tree.get("tree") or [])
    if not remote or not local:
        raise RuntimeError("Context Forge: a list is empty")
    out = work / "context-forge"
    for e in remote + local:
        c.write_json(out / e.manifest_path, e.manifest)
    return Listing(out, [(e.manifest_path, "active") for e in remote + local],
                   {"listed_at": listed, "tree_sha": tree.get("sha")})


def community(root: Path) -> Listing:
    """Reviewed submissions, <dir>/<slug>/manifest.json in the Git checkout."""
    entries = []
    for d in c.DIRS:
        for p in sorted((root / d).glob("*/manifest.json")):
            status = "active"
            try:
                m = json.loads(p.read_text(encoding="utf-8"))
                status = str((m.get("lifecycle") or {}).get("status") or "active")
            except (ValueError, AttributeError, OSError):
                pass                            # quarantined with a reason when it is loaded
            entries.append((p.relative_to(root).as_posix(), status))
    return Listing(root, entries, {"listed_at": c.now()})
