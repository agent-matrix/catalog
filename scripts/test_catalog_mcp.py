"""Protocol-level tests for scripts/catalog_mcp.py (no network)."""
import json
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import catalog_mcp as M  # noqa: E402


def call(method, params=None, mid=1):
    return M.handle({"jsonrpc": "2.0", "id": mid, "method": method, "params": params or {}})


def tool(tool_name, **args):
    res = call("tools/call", {"name": tool_name, "arguments": args})["result"]
    return res["isError"], res["content"][0]["text"]


class McpProtocol(unittest.TestCase):
    def setUp(self):
        p = mock.patch.object(M, "index", return_value={"items": [
            {"id": "x", "type": "mcp_server", "name": "io.github.acme/weather", "status": "active",
             "manifest_path": "servers/io-github-acme/x/manifest.json"}],
            "manifests": ["servers/io-github-acme/x/manifest.json"], "counts": {}})
        p.start()
        self.addCleanup(p.stop)

    def test_initialize_and_list(self):
        r = call("initialize")["result"]
        self.assertEqual(r["serverInfo"]["name"], "matrixhub-catalog")
        names = [t["name"] for t in call("tools/list")["result"]["tools"]]
        self.assertEqual(names, ["catalog_stats", "search_catalog", "check_submission", "add_entry",
                                 "submission_link", "validate_entries", "list_community"])

    def test_notification_gets_no_reply(self):
        self.assertIsNone(M.handle({"jsonrpc": "2.0", "method": "notifications/initialized"}))

    def test_search(self):
        err, text = tool("search_catalog", query="weather")
        self.assertFalse(err)
        self.assertEqual(json.loads(text)["items"][0]["name"], "io.github.acme/weather")

    def test_check_submission_detects_duplicate_and_writes_nothing(self):
        err, text = tool("check_submission", name="Weather", summary="Forecasts.",
                         remote_url="https://weather.example.com/mcp", check_registry=False)
        out = json.loads(text)
        self.assertEqual(out["status"], "duplicate")
        self.assertFalse((M.ROOT / "servers" / "weather").exists())

    def test_add_entry_is_dry_run_by_default(self):
        err, text = tool("add_entry", type="tool", name="Dry Run Tool", summary="Nothing.",
                         package="npx -y dry-run-tool", check_registry=False)
        out = json.loads(text)
        self.assertEqual(out["status"], "ok")
        self.assertIn("Dry run", out["note"])
        self.assertFalse((M.ROOT / "tools" / "dry-run-tool").exists())

    def test_submission_link(self):
        err, text = tool("submission_link", type="agent", name="Research Agent", summary="Writes cited summaries.",
                         remote_url="https://agent.example.com/mcp", check_registry=False)
        out = json.loads(text)
        self.assertEqual(out["status"], "ok")
        self.assertTrue(out["submit_url"].startswith(
            "https://github.com/agent-matrix/catalog/issues/new?template=add-agent.yml&"))
        err, text = tool("submission_link", name="Weather", summary="Forecasts.",
                         remote_url="https://weather.example.com/mcp", check_registry=False)
        self.assertNotIn("submit_url", json.loads(text))          # duplicate of the indexed entry

    def test_tool_error_is_a_result(self):
        err, text = tool("search_catalog")
        self.assertTrue(err)
        self.assertIn("query is required", text)

    def test_unknown_method(self):
        self.assertEqual(call("bogus")["error"]["code"], -32601)


if __name__ == "__main__":
    unittest.main()
