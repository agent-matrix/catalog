#!/usr/bin/env python3
"""Run a program that reads the Git catalog against a v3 release instead.

    # MatrixHub's import, unchanged, from the published dataset
    python scripts/v3/serve.py -- python3 populate_aiven_from_catalog.py
    # the same from a local copy of a release
    python scripts/v3/serve.py --dataset ./v3-out/dataset -- python3 populate_aiven_from_catalog.py

It serves index.json and every manifest under the paths they have in Git, on
127.0.0.1 only, and starts the command with CATALOG_INDEX_URL and
CATALOG_RAW_BASE pointing there. The whole release is checked against
catalog.json first; a damaged or incomplete one starts nothing. The exit code
is the command's. It needs no token and writes nothing.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
import threading
import zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable
from urllib.parse import unquote, urlsplit

import pyarrow.parquet as pq

import common as c

# Keeps the import's record in catalog_sync_state under the name it has today.
SOURCE = "https://raw.githubusercontent.com/agent-matrix/catalog/main/index.json"
ITEM_KEYS = ("id", "type", "name", "version", "status", "manifest_path")


def load(fetch: Callable[[str], Path]) -> dict[str, bytes]:
    """{path: compressed body} of the catalog as it looks in Git. Raises ValueError if anything is off."""
    catalog = json.loads(fetch("catalog.json").read_text(encoding="utf-8"))
    if catalog.get("format") != c.FORMAT:
        raise ValueError(f"unknown catalog format {catalog.get('format')!r}")
    files: dict[str, bytes] = {}
    items: list[dict[str, Any]] = []
    for e in catalog["shards"]:
        path = fetch(e["path"])
        if c.file_sha256(path) != e["sha256"]:
            raise ValueError(f"{e['path']}: checksum mismatch")
        table = pq.ParquetFile(path)
        for batch in table.iter_batches(4096, columns=[*ITEM_KEYS, "content_hash", "manifest"]):
            for r in batch.to_pylist():
                text = r.pop("manifest")
                if c.sha256(text) != r.pop("content_hash"):
                    raise ValueError(f"{r['id']}: the manifest does not match its hash")
                if r["manifest_path"] in files:
                    raise ValueError(f"{r['manifest_path']}: used by two records")
                files[r["manifest_path"]] = zlib.compress(text.encode("utf-8"), 1)
                items.append(r)
    counts = catalog["counts"]
    if len(items) != counts["total_items"]:
        raise ValueError(f"{len(items)} records, catalog.json says {counts['total_items']}")
    index = {"generated_at": catalog["generated_at"], "counts": counts,
             "items": sorted(items, key=lambda r: (r["type"], r["id"])),
             "manifests": sorted(r["manifest_path"] for r in items if r["status"] == "active")}
    files["index.json"] = zlib.compress(json.dumps(index).encode("utf-8"), 1)
    return files


def start(files: dict[str, bytes]) -> ThreadingHTTPServer:
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            body = files.get(unquote(urlsplit(self.path).path).lstrip("/"))
            data = zlib.decompress(body) if body is not None else b"not in this release\n"
            self.send_response(404 if body is None else 200)
            self.send_header("Content-Type", "application/json" if body is not None else "text/plain")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *args: Any) -> None:
            pass

    class Server(ThreadingHTTPServer):
        daemon_threads = True
        request_queue_size = 256                # the import opens a connection per manifest

    server = Server(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dataset", type=Path, help="local copy of a release (default: download the published one)")
    ap.add_argument("--dataset-id", default=c.DATASET_ID)
    ap.add_argument("--revision", help="commit or tag of the dataset (default: the current one)")
    ap.add_argument("command", nargs=argparse.REMAINDER, metavar="-- command")
    a = ap.parse_args(argv)
    command = a.command[1:] if a.command[:1] == ["--"] else a.command
    if not command:
        ap.error("no command given")

    with tempfile.TemporaryDirectory(prefix="catalog-v3-") as tmp:
        root = a.dataset
        if root is None:
            from huggingface_hub import snapshot_download
            root = Path(snapshot_download(a.dataset_id, repo_type="dataset", revision=a.revision, token=False,
                                          local_dir=tmp, allow_patterns=["catalog.json", "data/**"]))
        try:
            files = load(lambda rel: root / rel)
        except (ValueError, KeyError, OSError) as e:
            print(f"::error::the release cannot be used: {e}")
            return 1
    server = start(files)
    base = f"http://127.0.0.1:{server.server_port}/"
    print(f"serving {len(files) - 1} manifests on {base}", file=sys.stderr, flush=True)
    env = {"CATALOG_SOURCE": SOURCE, **os.environ, "CATALOG_INDEX_URL": base + "index.json", "CATALOG_RAW_BASE": base}
    try:
        return subprocess.run(command, env=env).returncode
    finally:
        server.shutdown()


if __name__ == "__main__":
    sys.exit(main())
