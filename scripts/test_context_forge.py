"""Run python -m unittest discover -s scripts after installing httpx and pyyaml."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import catalog_index
from sync_from_context_forge import (
    ContextForgeEntry, OUR_SOURCE, SyncReport, include_community, load_index,
    merge_into_index, preserve_addons,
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
        self.assertEqual(catalog_index.load(self.root)["items"], previous["items"])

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


def write(root, path, body):
    p = root / path
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(body))


REGISTRY = {"provenance": {"source": "mcp-registry"}}


class OverlayTests(unittest.TestCase):
    """Registry rebuilds, IBM syncs and community submissions must not undo each other."""

    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.reg = {"id": "mcp.reg", "type": "mcp_server", "status": "active",
                    "manifest_path": "servers/g/reg/manifest.json"}
        write(self.root, self.reg["manifest_path"], REGISTRY)
        self.community = {"id": "community-a", "type": "mcp_server", "name": "a",
                          "version": "1.0.0", "mcp_registration": {"server": {"transport": "STDIO"}}}
        write(self.root, "servers/community-a/manifest.json", self.community)
        self.registry_rebuild()

    def registry_rebuild(self, rows=None):
        """What `mcp-ingest harvest-registry` does: rewrite index.json from scratch."""
        rows = rows if rows is not None else [self.reg]
        idx = {"items": rows, "manifests": [r["manifest_path"] for r in rows if r["status"] == "active"],
               "counts": {}}
        (self.root / "index.json").write_text(json.dumps(idx))

    def ibm_sync(self, *names):
        entries = [ContextForgeEntry(n, f"servers/ibm-context-forge/{n}/manifest.json", n, "SSE",
                                     manifest={"id": n, "_source": OUR_SOURCE}) for n in names]
        merge_into_index(self.root, entries, prune_removed=False, report=SyncReport())
        include_community(self.root)
        return load_index(self.root)

    def paths(self):
        idx = load_index(self.root)
        return {it["manifest_path"] for it in idx["items"]}, set(idx["manifests"])

    def test_community_submission_is_indexed_once(self):
        skipped = []
        self.assertEqual(include_community(self.root, skipped), ["servers/community-a/manifest.json"])
        self.assertEqual(skipped, [])
        before = (self.root / "index.json").read_bytes()
        self.assertEqual(include_community(self.root), [])
        self.assertEqual((self.root / "index.json").read_bytes(), before)
        row = next(it for it in load_index(self.root)["items"] if it["id"] == "community-a")
        self.assertEqual((row["transport"], row["status"], row["version"]), ("STDIO", "active", "1.0.0"))
        self.assertEqual(load_index(self.root)["counts"]["sources"],
                         {OUR_SOURCE: 0, "community": 1, "registry": 1})

    def test_invalid_or_duplicate_submission_is_skipped(self):
        write(self.root, "servers/bad/manifest.json", {"id": "x", "type": "mcp_server"})
        write(self.root, "servers/dup/manifest.json", dict(self.community, name="b"))
        skipped = []
        include_community(self.root, skipped)
        self.assertEqual(sorted(skipped), ["servers/bad/manifest.json", "servers/dup/manifest.json"])

    def test_every_sync_order_keeps_all_sources(self):
        previous = self.ibm_sync("ibm-a")
        expected = {"servers/g/reg/manifest.json", "servers/community-a/manifest.json",
                    "servers/ibm-context-forge/ibm-a/manifest.json"}
        for _ in range(2):
            self.registry_rebuild()
            preserve_addons(self.root, previous)
            include_community(self.root)
            self.assertEqual(self.paths(), (expected, expected))
            after_registry = (self.root / "index.json").read_bytes()
            previous = self.ibm_sync("ibm-a")
            self.assertEqual(self.paths(), (expected, expected))
            # Neither workflow rewrites what the other produced.
            self.assertEqual((self.root / "index.json").read_bytes(), after_registry)

    def test_disabled_community_row_stays_disabled(self):
        include_community(self.root)
        idx = load_index(self.root)
        for it in idx["items"]:
            if it["id"] == "community-a":
                it["status"] = "disabled"
        idx["manifests"].remove("servers/community-a/manifest.json")
        (self.root / "index.json").write_text(json.dumps(idx))
        previous = load_index(self.root)
        self.registry_rebuild()
        preserve_addons(self.root, previous)
        include_community(self.root)
        items, active = self.paths()
        self.assertIn("servers/community-a/manifest.json", items)
        self.assertNotIn("servers/community-a/manifest.json", active)

    def test_registry_drop_is_authoritative_for_registry_rows(self):
        gone = {"id": "mcp.gone", "type": "mcp_server", "status": "active",
                "manifest_path": "servers/g/gone/manifest.json"}
        write(self.root, gone["manifest_path"], REGISTRY)
        self.registry_rebuild([self.reg, gone])
        previous = load_index(self.root)
        self.registry_rebuild([self.reg])
        preserve_addons(self.root, previous)
        self.assertNotIn(gone["manifest_path"], self.paths()[0])

    def test_rebuild_fails_if_ibm_file_was_overwritten(self):
        previous = self.ibm_sync("ibm-a")
        write(self.root, "servers/ibm-context-forge/ibm-a/manifest.json", REGISTRY)
        self.registry_rebuild()
        with self.assertRaises(ValueError):
            preserve_addons(self.root, previous)


class UpstreamChangeTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / "index.json").write_text(json.dumps({"items": [], "manifests": []}))

    def run_sync(self, manifests, prune=False):
        report = SyncReport()
        entries = [ContextForgeEntry(n, f"servers/ibm-context-forge/{n}/manifest.json", n, "SSE",
                                     manifest=dict(m, id=n, _source=OUR_SOURCE,
                                                   _source_synced_at=str(len(m))))
                   for n, m in manifests.items()]
        merge_into_index(self.root, entries, prune_removed=prune, report=report)
        return report

    def test_changed_manifest_is_reported_and_timestamp_alone_is_not(self):
        self.assertEqual(self.run_sync({"a": {"v": 1}, "b": {"v": 1}}).added, ["a", "b"])
        r = self.run_sync({"a": {"v": 2}, "b": {"v": 1}})
        self.assertEqual((r.added, r.updated), ([], ["a"]))
        r = self.run_sync({"a": {"v": 2, "x": 1}, "b": {"v": 1, "x": 1}})
        self.assertEqual(sorted(r.updated), ["a", "b"])

    def test_partial_upstream_keeps_missing_entries_unless_pruned(self):
        self.run_sync({"a": {}, "b": {}})
        self.run_sync({"a": {}})
        self.assertEqual(len(load_index(self.root)["manifests"]), 2)
        r = self.run_sync({"a": {}}, prune=True)
        self.assertEqual(r.removed, ["servers/ibm-context-forge/b/manifest.json"])
        self.assertEqual(load_index(self.root)["manifests"], ["servers/ibm-context-forge/a/manifest.json"])

    def test_empty_upstream_refuses_to_write(self):
        self.run_sync({"a": {}})
        before = (self.root / "index.json").read_bytes()
        with self.assertRaises(ValueError):
            self.run_sync({})
        self.assertEqual((self.root / "index.json").read_bytes(), before)
