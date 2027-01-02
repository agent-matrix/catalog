"""Offline catalog refresh, opt-in and downstream projection tests."""
import hashlib
import json
import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import catalog_index
import catalog_mcp
import maintained_overlay as overlay

NOW = datetime(2030, 1, 1, tzinfo=timezone.utc)
PAST = "2029-12-31T23:59:59Z"
FUTURE = "2030-01-02T00:00:00Z"


def sha(data):
    return "sha256:" + hashlib.sha256(data).hexdigest()


def snapshot(root):
    paths = [root / "index.json", *root.glob("index/*.json"), *root.glob("servers/**/manifest.json")]
    return {str(p.relative_to(root)): sha(p.read_bytes()) for p in paths}


class Overlay(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.rows = []
        self.watch = self.root / "curation" / "maintained.v1.json"
        self.watch.parent.mkdir()
        self.old = self.add_release("weather", "1.0.0")
        self.new = self.add_release("weather", "2.0.0")
        self.enroll(self.old)
        self.refresh()

    def add_release(self, name, version, publisher="io.github.example"):
        path = f"servers/{publisher}/{name}-{version}/manifest.json"
        target = self.root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        row = {"id": f"{publisher}.{name}-{version}", "name": f"{publisher}/{name}",
               "type": "mcp_server", "manifest_path": path, "version": version,
               "status": "active", "transport": "STDIO"}
        self.rows.append(row)
        artifact = sha(row["id"].encode())
        manifest = {k: row[k] for k in ("id", "name", "version", "type")}
        manifest.update({
            "lifecycle": {"status": "active"}, "license": "MIT",
            "mcp_registration": {"server": {"transport": "STDIO"}},
            "packages": [{"identifier": name, "version": version, "fileSha256": artifact[7:]}],
            "harvest": {"last_seen_at": PAST},
        })
        target.write_text(json.dumps(manifest))
        return {
            "publisher": publisher, "product_id": name, "version": version, "transport": "stdio",
            "artifact_digest": artifact, "manifest_path": path,
            "manifest_digest": overlay.manifest_digest(manifest),
            "permission": "granted", "permission_ref": "consent:example-1",
            "license_review_ref": "approved:example-2", "support_scope": "read-only-health",
            "fixture_id": "weather@" + sha(b"offline-fixture"), "expires_at": FUTURE,
            "maintainer": "example/maintainers",
        }

    def enroll(self, *entries):
        self.watch.write_text(json.dumps({"schema_version": 1, "entries": list(entries)}))

    def refresh(self):
        catalog_index.save(self.root, {"items": self.rows, "manifests": [
            r["manifest_path"] for r in self.rows if r["status"] == "active"]})

    def search(self):
        with patch.object(catalog_mcp, "ROOT", self.root), patch.object(catalog_mcp, "_INDEX", {"mtime": None}):
            return catalog_mcp.t_search_catalog({"query": "weather"})

    def read(self, **kwargs):
        before = snapshot(self.root)
        try:
            with patch("subprocess.Popen", side_effect=AssertionError), \
                    patch("socket.socket.connect", side_effect=AssertionError):
                return overlay.export(self.root, now=NOW, **kwargs)
        finally:
            self.assertEqual(snapshot(self.root), before)

    def test_version_binding_survives_refresh_and_withdrawal_preserves_search(self):
        initial = self.search()
        self.assertEqual(initial["returned"], 2)
        result = self.read()
        self.assertEqual([r["version"] for r in result["eligible"]], ["1.0.0"])
        self.assertEqual(result["eligible"][0]["artifact_digest"], self.old["artifact_digest"])
        self.assertEqual(result["selected"], [])
        self.assertNotIn("consent:", json.dumps(result))
        self.rows.reverse()
        self.refresh()
        self.assertEqual(self.read(), result)
        self.enroll(dict(self.old, permission="withdrawn"))
        self.assertEqual(self.read()["eligible"], [])
        self.assertEqual(self.search(), initial)

    def cli(self, command, *args):
        out, err = StringIO(), StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = overlay.main([command, "--root", str(self.root), *args])
        return code, out.getvalue(), err.getvalue()

    def test_export_check_and_unreadable_inputs(self):
        demand_path = self.root / "aggregates.json"
        demand_path.write_text(json.dumps(observed(measure(self.old, 4))))
        with patch("maintained_overlay.datetime", wraps=datetime) as clock:
            clock.now.return_value = NOW
            code, out, err = self.cli("export", "--demand", str(demand_path))
            self.assertEqual((code, err), (0, ""))
            result = json.loads(out)
            self.assertEqual(result["selected"], [key(self.old)])
            self.assertEqual(result["demand_expires_at"], FUTURE)
            self.assertEqual(overlay.instant(result["observed_at"]), NOW)
            self.assertEqual(self.cli("check")[0], 0)
            self.enroll(dict(self.old, artifact_digest=sha(b"unknown")))
            self.assertEqual(self.cli("check")[0], 1)
            code, out, err = self.cli("export")
            self.assertEqual((code, json.loads(out)["eligible"]), (0, []))
            self.enroll()
            self.assertEqual(self.cli("check")[0], 0)
            self.watch.write_text("invalid json")
            self.assertEqual(self.cli("export")[:2], (2, ""))

    def test_missing_index_cannot_masquerade_as_empty_collection(self):
        self.enroll()
        sparse = self.root / "sparse"
        (sparse / "curation").mkdir(parents=True)
        (sparse / overlay.WATCHLIST).write_bytes(self.watch.read_bytes())
        with self.assertRaisesRegex(ValueError, "index is missing"):
            overlay.export(sparse, now=NOW)

    def test_expiry_pause_and_withdrawal_suppress_queued_work(self):
        demand = observed(measure(self.old, 25))
        self.assertEqual(len(self.read(demand=demand)["selected"]), 1)
        for change in ({"expires_at": "2030-01-01T00:00:00Z"}, {"permission": "paused"},
                       {"permission": "withdrawn"}):
            with self.subTest(change=change):
                self.enroll(dict(self.old, **change))
                result = self.read(demand=demand)
                self.assertEqual(result["eligible"], [])
                self.assertEqual(result["selected"], [])
                self.assertEqual(result["rejected"], [])

    def test_changed_bytes_and_replacement_do_not_inherit_permission(self):
        p = self.root / self.old["manifest_path"]
        data = json.loads(p.read_text())
        data["harvest"]["last_seen_at"] = FUTURE
        data["_source_synced_at"] = FUTURE
        p.write_text(json.dumps(data))
        self.assertEqual(len(self.read()["eligible"]), 1)
        data["packages"][0]["fileSha256"] = "1" * 64
        p.write_text(json.dumps(data))
        self.assertEqual(self.read()["eligible"], [])
        self.enroll(dict(self.old, manifest_digest=overlay.manifest_digest(data)))
        self.assertEqual(self.read()["eligible"], [])
        self.assertEqual(self.search()["returned"], 2)

    def test_requires_an_independent_artifact_pin(self):
        p = self.root / self.old["manifest_path"]
        data = json.loads(p.read_text())
        data.pop("packages")
        p.write_text(json.dumps(data))
        self.enroll(dict(self.old, manifest_digest=overlay.manifest_digest(data)))
        self.assertEqual(self.read()["eligible"], [])
        self.rows[0]["artifact_digest"] = self.old["artifact_digest"]
        self.refresh()
        self.assertEqual(len(self.read()["eligible"]), 1)

    def test_duplicate_release_or_manifest_is_rejected(self):
        for duplicate in (self.old, dict(self.old, artifact_digest=sha(b"replacement"),
                                        manifest_path=self.new["manifest_path"]),
                          dict(self.new, manifest_path=self.old["manifest_path"])):
            self.enroll(self.old, duplicate)
            with self.assertRaisesRegex(ValueError, "duplicate enrollment"):
                self.read()

    def test_strict_public_fields_consent_and_fixture(self):
        for change in ({"permission": "unknown"}, {"permission_ref": "person@example.org"},
                       {"license_review_ref": "pending"}, {"fixture_id": "floating"},
                       {"maintainer": ""}, {"support_scope": "run-anything"},
                       {"expires_at": "2030-01-02"}, {"private_note": "do not publish"},
                       {"artifact_digest": "sha256:abc"}, {"version": "latest"},
                       {"transport": "shell"}, {"manifest_path": "servers/../manifest.json"}):
            with self.subTest(change=change):
                self.enroll(dict(self.old, **change))
                with self.assertRaises(ValueError):
                    self.read()
        for field in self.old:
            entry = dict(self.old)
            del entry[field]
            self.enroll(entry)
            with self.assertRaises(ValueError):
                self.read()

    def test_reject_duplicate_json_members_and_schema_drift(self):
        for text in ('{"schema_version":1,"entries":[],"entries":[]}',
                     '{"schema_version":true,"entries":[]}', '{"schema_version":2,"entries":[]}'):
            self.watch.write_text(text)
            with self.assertRaises(ValueError):
                self.read()

    def test_unresolved_or_deprecated_does_not_hide_other_release(self):
        self.enroll(self.old, self.new)
        self.rows[0]["status"] = "deprecated"
        self.refresh()
        result = self.read()
        self.assertEqual([e["version"] for e in result["eligible"]], ["2.0.0"])
        self.assertEqual([e["entry"] for e in result["rejected"]], [0])
        self.assertEqual(self.search()["returned"], 2)
        del self.rows[0]
        self.refresh()
        self.assertEqual(self.read(), result)

    def test_wrong_namespace_transport_or_ambiguous_path(self):
        for change in ({"publisher": "io.github.unrelated"}, {"transport": "sse"},
                       {"product_id": "same-display-name"}, {"version": "3.0.0"}):
            self.enroll(dict(self.old, **change))
            self.assertEqual(self.read()["eligible"], [])
        self.enroll(self.old)
        self.rows.append(dict(self.rows[0], id="conflict"))
        self.refresh()
        self.assertEqual(self.read()["eligible"], [])

    def test_linked_manifest_cannot_redirect_resolution(self):
        target = self.root / self.old["manifest_path"]
        other = self.root / "other.json"
        target.rename(other)
        target.symlink_to(other)
        self.assertEqual(self.read()["eligible"], [])

    def test_fail_closed_on_damaged_shard(self):
        # Alter the reader's view only. Even in the test the shard writer is catalog_index.save.
        original = Path.read_bytes

        def damaged(path):
            return b"{}" if path.parent.name == "index" else original(path)

        with patch.object(Path, "read_bytes", damaged), self.assertRaisesRegex(ValueError, "checksum"):
            overlay.export(self.root, now=NOW)

    def test_rank_only_current_observed_demand_after_eligibility(self):
        others = [self.add_release(f"tool{i}", "1.0.0") for i in range(7)]
        self.refresh()
        self.enroll(self.old, self.new, *others[:-1], dict(others[-1], permission="withdrawn"))
        rows = [measure(self.old, 20), measure(self.new, 21),
                *(measure(item, n) for item, n in zip(others, (5, 6, 8, 8, 8, 0, 1000)))]
        rows[4]["cost_mxu"] = 2
        rows[6]["coverage_gap"] = True
        result = self.read(demand=observed(*rows))
        self.assertEqual(len(result["eligible"]), 8)
        self.assertEqual([e["product_id"] for e in result["selected"]],
                         ["weather", "tool4", "tool3", "tool2", "tool1"])
        self.assertEqual(result["selected"][0]["version"], "2.0.0")
        self.assertEqual(self.read(demand=observed(*reversed(rows))), result)
        self.assertEqual(self.read(demand=observed(measure(self.old, 0)))["selected"], [])

    def test_no_private_or_invalid_demand(self):
        row = measure(self.old, 1)
        for data in (observed(row, row), observed(dict(row, query="raw chat")),
                     observed(dict(row, requests=True)), observed(dict(row, cost_mxu=-1)),
                     dict(observed(row), expires_at=PAST)):
            with self.assertRaises(ValueError):
                self.read(demand=data)

    def test_reference_consumer_joins_exact_published_proof_only(self):
        demand = observed(measure(self.old, 12))
        snapshot = self.read(demand=demand)
        proof = {**key(self.old), "fixture_id": self.old["fixture_id"], "checked_at": PAST,
                 "expires_at": FUTURE, "status": "passed", "verdict": "pass",
                 "independently_accepted": True, "publication_eligible": True}
        self.assertTrue(maintained(snapshot, proof))
        self.assertFalse(maintained(dict(snapshot, demand_expires_at=PAST), proof))
        for change in ({"expires_at": PAST}, {"version": "2.0.0"}, {"transport": "sse"},
                       {"artifact_digest": sha(b"changed")}, {"status": "failed"},
                       {"independently_accepted": False}, {"publication_eligible": False}):
            self.assertFalse(maintained(snapshot, dict(proof, **change)))
        # LM-001's calibration projection cannot be substituted for an accepted release verdict.
        calibration = {"revision": "c80b16a581ae8f4114bbc55850c64e7faef2600f",
                       "transport": "stdio", "calibration": "pass", "publication_eligible": False}
        self.assertFalse(maintained(snapshot, calibration))
        self.enroll(dict(self.old, permission="withdrawn"))
        self.assertFalse(maintained(self.read(demand=demand), proof))
        self.assertEqual(self.search()["returned"], 2)


def key(entry):
    return {k: entry[k] for k in overlay.KEY}


def measure(entry, requests):
    return dict(key(entry), requests=requests, coverage_gap=False, cost_mxu=1)


def observed(*rows):
    return {"observed_at": PAST, "expires_at": FUTURE, "rows": list(rows)}


def maintained(snapshot, proof):
    """LM-014 consumer double for a publication-approved LM-010 verdict, never a live badge."""
    if proof.get("publication_eligible") is not True:
        return False
    return (proof["independently_accepted"] is True and proof["status"] == "passed"
            and proof["verdict"] == "pass" and key(proof) in snapshot["selected"]
            and NOW < overlay.instant(snapshot["demand_expires_at"])
            and overlay.instant(proof["checked_at"]) <= NOW < overlay.instant(proof["expires_at"])
            and any(key(item) == key(proof) and item["fixture_id"] == proof["fixture_id"]
                    and NOW < overlay.instant(item["expires_at"]) for item in snapshot["eligible"]))
