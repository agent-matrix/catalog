"""Tests for the sharded catalog index (scripts/catalog_index.py)."""
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import catalog_index as C  # noqa: E402
from sync_from_context_forge import include_community, preserve_addons  # noqa: E402


def row(t, name, path=None, status="active"):
    folder = {"mcp_server": "servers", "agent": "agents", "tool": "tools"}[t]
    path = path or f"{folder}/grp/{name}/manifest.json"
    return {"id": f"{t}.{name}", "manifest_path": path, "name": name, "status": status,
            "transport": "HTTP", "type": t, "version": "1.0.0"}


def v1(rows):
    active = [r["manifest_path"] for r in rows if r["status"] == "active"]
    return {"generated_at": "2026-12-18T00:00:00+00:00", "source": {"kind": "test"},
            "counts": {"active_manifests": len(active), "total_items": len(rows), "by_type": {}},
            "items": rows, "manifests": active}


class Sharding(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.rows = [row(t, f"n{i}") for t in ("mcp_server", "tool", "agent") for i in range(60)]
        self.rows.append(row("tool", "old", status="deprecated"))
        (self.root / "index.json").write_text(json.dumps(v1(self.rows), indent=2))

    def test_round_trip_is_lossless(self):
        before = C.load(self.root)
        header = C.save(self.root, before)
        self.assertEqual(header["format"], C.FORMAT)
        self.assertNotIn("items", json.loads((self.root / "index.json").read_text()))
        after = C.load(self.root)
        self.assertEqual(after["items"], sorted(before["items"], key=lambda r: (r["id"], r["manifest_path"])))
        self.assertEqual(after["manifests"], sorted(before["manifests"]))
        self.assertEqual(after["counts"], before["counts"])
        self.assertTrue(C.check(self.root)["ok"])

    def test_deterministic_and_rows_stay_in_their_shard(self):
        C.save(self.root, C.load(self.root))
        snap = {p.name: p.read_bytes() for p in (self.root / "index").glob("*.json")}
        header = (self.root / "index.json").read_bytes()
        C.save(self.root, C.load(self.root))
        self.assertEqual({p.name: p.read_bytes() for p in (self.root / "index").glob("*.json")}, snap)
        self.assertEqual((self.root / "index.json").read_bytes(), header)
        # adding one row only touches its own shard
        idx = C.load(self.root)
        new = row("mcp_server", "brand-new")
        idx["items"].append(new)
        idx["manifests"].append(new["manifest_path"])
        C.save(self.root, idx)
        changed = [n for n, b in snap.items() if (self.root / "index" / n).read_bytes() != b]
        self.assertEqual(changed, [f"mcp_server-{C.shard_key(new['manifest_path'])}.json"])

    def test_stale_shards_are_removed(self):
        C.save(self.root, C.load(self.root))
        idx = C.load(self.root)
        idx["items"] = [r for r in idx["items"] if r["type"] != "agent"]
        idx["manifests"] = [m for m in idx["manifests"] if not m.startswith("agents/")]
        C.save(self.root, idx)
        self.assertFalse(list((self.root / "index").glob("agent-*.json")))

    def test_tampered_shard_is_detected(self):
        C.save(self.root, C.load(self.root))
        shard = sorted((self.root / "index").glob("tool-*.json"))[0]
        shard.write_text(shard.read_text().replace('"version":"1.0.0"', '"version":"9.9.9"', 1))
        with self.assertRaises(ValueError):
            C.load(self.root)

    def test_check_flags_unsharded_and_bad_counts(self):
        self.assertIn("not sharded", " ".join(C.check(self.root)["problems"]))
        idx = C.load(self.root)
        idx["counts"]["active_manifests"] += 1
        C.save(self.root, idx)
        self.assertFalse(C.check(self.root)["ok"])

    def test_oversized_shard_is_refused(self):
        old = C.SHARD_MAX_BYTES
        C.SHARD_MAX_BYTES = 200
        try:
            with self.assertRaises(ValueError):
                C.save(self.root, C.load(self.root))
        finally:
            C.SHARD_MAX_BYTES = old

    def test_registry_rebuild_on_a_sharded_catalog(self):
        """What sync.yml does: harvester writes a v1 index.json over a sharded tree."""
        ibm = row("mcp_server", "ibm-x", path="servers/ibm-context-forge/ibm-x/manifest.json")
        rows = self.rows + [ibm]
        (self.root / "servers" / "ibm-context-forge" / "ibm-x").mkdir(parents=True)
        (self.root / ibm["manifest_path"]).write_text(json.dumps({"_source": "mcp-context-forge"}))
        (self.root / "index.json").write_text(json.dumps(v1(rows)))
        C.save(self.root, C.load(self.root))
        previous = C.load(self.root)
        # community entry merged since the last sync
        (self.root / "agents" / "helper").mkdir(parents=True)
        (self.root / "agents" / "helper" / "manifest.json").write_text(json.dumps(
            {"type": "agent", "id": "helper", "name": "Helper", "version": "1.0.0",
             "mcp_registration": {"server": {"transport": "STREAMABLE-HTTP"}}}))
        harvest = v1([r for r in self.rows if r["type"] != "agent"] + [row("mcp_server", "fresh")])
        (self.root / "index.json").write_text(json.dumps(harvest))       # stale shards still on disk
        preserve_addons(self.root, previous)
        include_community(self.root)
        C.save(self.root, C.load(self.root))
        final = C.load(self.root)
        paths = {r["manifest_path"] for r in final["items"]}
        self.assertIn(ibm["manifest_path"], paths)
        self.assertIn("agents/helper/manifest.json", paths)
        self.assertIn("servers/grp/fresh/manifest.json", paths)
        self.assertTrue(C.check(self.root)["ok"], C.check(self.root)["problems"])


if __name__ == "__main__":
    unittest.main()
