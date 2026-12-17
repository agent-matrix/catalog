"""Run python -m unittest discover -s scripts after installing httpx and pyyaml."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from sync_from_context_forge import (
    ContextForgeEntry, OUR_SOURCE, SyncReport, merge_into_index, preserve_addons,
)


class CatalogTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.index = self.root / "index.json"
        self.original = {
            "items": [{"id": "tool", "type": "tool", "manifest_path": "tools/a/manifest.json"}],
            "manifests": ["tools/a/manifest.json"],
        }
        self.index.write_text(json.dumps(self.original))

    def sync(self, *names, prune=False):
        entries = [
            ContextForgeEntry(name, f"servers/ibm-context-forge/{name}/manifest.json",
                              name, "SSE", manifest={"id": name, "_source": OUR_SOURCE})
            for name in names
        ]
        return merge_into_index(self.root, entries, prune_removed=prune, report=SyncReport())

    def test_repeat_and_prune(self):
        idx = self.sync("a", "b")
        self.assertEqual(idx["counts"]["by_type"], {"tool": 1, "mcp_server": 2})
        before = self.index.read_bytes()
        self.sync("a", "b")
        self.sync("a")
        self.assertEqual(self.index.read_bytes(), before)
        self.assertEqual(self.sync("a", prune=True)["counts"]["active_manifests"], 2)

    def test_registry_rebuild(self):
        previous = self.sync("a")
        self.index.write_text(json.dumps(self.original))
        preserve_addons(self.root, previous)
        self.assertEqual(json.loads(self.index.read_text())["items"], previous["items"])

    def test_duplicate_input(self):
        with self.assertRaises(ValueError):
            self.sync("a", "a")

    def test_foreign_file(self):
        path = self.root / "servers/ibm-context-forge/a/manifest.json"
        path.parent.mkdir(parents=True)
        path.write_text("{}")
        with self.assertRaises(ValueError):
            self.sync("a")
        self.assertEqual(path.read_text(), "{}")
