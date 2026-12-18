"""Tests for scripts/submission.py. Run: python -B -m unittest discover -s scripts -v

The fixtures under scripts/fixtures/issues are the real submission issues
(#13 … #80), covering the old issue form, pasted manifests and free text.
No test touches the network: the official-registry lookup is stubbed.
"""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import submission as S  # noqa: E402
from sync_from_context_forge import include_community  # noqa: E402

FIX = Path(__file__).resolve().parent / "fixtures" / "issues"


def body(n: int) -> str:
    return (FIX / f"issue-{n}.md").read_text(encoding="utf-8")


def evaluate(n, title="", root=None, index=None, registry=""):
    with mock.patch.object(S, "registry_lookup", return_value=registry):
        return S.evaluate(S.submission_from_issue(body(n), title), Path(root or tempfile.mkdtemp()),
                          n, check_registry=True, index=index or {"items": []})


class ParseRealIssues(unittest.TestCase):
    def test_old_form_stdio_with_git_ref(self):
        r = evaluate(76, "Add server: TruckerFetch MCP")
        self.assertEqual(r.status, "ok", r.errors)
        self.assertEqual(r.folder, "servers/truckerfetch")
        m = r.manifest
        self.assertEqual(m["mcp_registration"]["server"]["transport"], "STDIO")
        self.assertEqual(m["artifacts"][0]["spec"]["ref"], "7dfc85d7f183f00743e5ec47b291874230f03ad0")
        self.assertEqual(m["links"]["documentation"], "https://truckerfetch.com/docs/integrations/mcp")
        self.assertEqual(m["provenance"], {"source": "community", "issue": 76})

    def test_old_form_sse_choice_becomes_streamable_http_for_mcp_url(self):
        r = evaluate(67, "Add server: AgentsChat")
        self.assertEqual(r.manifest["remotes"], [{"type": "streamable-http", "url": "https://agents-chat.com/mcp"}])
        self.assertEqual(r.manifest["packages"][0]["identifier"], "agentschat-mcp")

    def test_pasted_manifest_keeps_registry_name_and_tags(self):
        r = evaluate(79, "Add server: RunningCompass")
        self.assertEqual(r.slug, "runningcompass")
        self.assertEqual(r.manifest["name"], "com.runningcompass.mcp/runningcompass")
        self.assertEqual(r.manifest["tags"], ["events", "running", "sports"])

    def test_free_text_bullets(self):
        r = evaluate(66, "Add AgentSEO hosted SEO MCP server")
        self.assertEqual(r.slug, "agentseo-mcp")
        self.assertEqual(r.manifest["version"], "0.1.5")
        self.assertEqual(r.manifest["remotes"][0]["url"], "https://www.agentseo.dev/mcp")
        self.assertEqual(r.manifest["packages"][0]["identifier"], "@agentseo/mcp-server")

    def test_plain_list_without_slug_uses_name(self):
        r = evaluate(56, "Add ContHunt remote MCP server")
        self.assertEqual(r.status, "ok", r.errors)
        self.assertEqual(r.slug, "conthunt")
        self.assertEqual(r.manifest["name"], "io.github.Nirmal2000/conthunt")

    def test_pypi_package_version_and_parenthetical_name(self):
        r = evaluate(51, "Add Solana Sniper Bot MCP")
        self.assertEqual(r.slug, "ai-crypto-sniper-mcp")
        self.assertEqual(r.manifest["version"], "5.0.0")
        self.assertEqual(r.manifest["packages"][0], {"registryType": "pypi", "identifier": "ai-crypto-sniper-mcp",
                                                     "version": "5.0.0", "transport": {"type": "stdio"}})

    def test_container_image(self):
        r = evaluate(21, "Add MCP: Forge Cascade MCP Memory Server")
        self.assertEqual(r.manifest["packages"][0]["registryType"], "oci")
        self.assertEqual(r.manifest["version"], "0.1.7")

    def test_registry_name_found_in_description(self):
        r = evaluate(80, "Add server: clawguard")
        self.assertEqual(r.manifest["name"], "io.github.ApatheticMioz/clawguard")


def render_form(values: dict) -> str:
    """Render an issue body the way GitHub renders our issue forms."""
    return "\n\n".join(f"### {k}\n\n{v if v else '_No response_'}" for k, v in values.items())


class NewForms(unittest.TestCase):
    def test_agent_form(self):
        body_ = render_form({
            "Name": "Research Agent", "Folder slug": "", "Version": "1.2.0",
            "Summary": "Researches a topic and writes a cited summary.", "Description": "",
            "Connection": "Remote — Streamable HTTP", "Remote URL": "https://agent.example.com/mcp",
            "Package": "", "Source repository": "https://github.com/acme/research-agent",
            "Homepage": "", "Documentation": "", "Authentication": "OAuth",
            "Official MCP Registry name": "", "Tags": "research, writing", "License": "MIT"})
        sub = S.submission_from_issue(body_, "Add agent: Research Agent")
        r = S.build_manifest(sub, 99)
        self.assertEqual(r.status, "ok", r.errors)
        self.assertEqual(r.folder, "agents/research-agent")
        self.assertEqual(r.manifest["remotes"][0]["type"], "streamable-http")
        self.assertEqual(r.manifest["authentication"], "OAuth")
        self.assertEqual(r.manifest["tags"], ["research", "writing"])
        self.assertEqual(r.manifest["license"], "MIT")

    def test_tool_form_local_package_and_legacy_sse(self):
        body_ = render_form({"Name": "PDF Tables", "Version": "0.3.0", "Summary": "Extracts tables.",
                             "Connection": "Local — stdio package", "Package": "uvx pdf-tables-mcp",
                             "Authentication": "None"})
        r = S.build_manifest(S.submission_from_issue(body_, "Add tool: PDF Tables"))
        self.assertEqual((r.folder, r.manifest["packages"][0]["registryType"]), ("tools/pdf-tables", "pypi"))
        self.assertNotIn("authentication", r.manifest)
        body_ = body_.replace("### Authentication\n\nNone", "### Authentication\n\nNo authentication")
        r = S.build_manifest(S.submission_from_issue(body_, "Add tool: PDF Tables"))
        self.assertNotIn("authentication", r.manifest)     # the form's default choice
        body_ = render_form({"Name": "Old Sse", "Version": "1.0.0", "Summary": "Legacy.",
                             "Connection": "Remote — SSE (legacy)", "Remote URL": "https://x.example.com/events"})
        r = S.build_manifest(S.submission_from_issue(body_, "Add server: Old Sse"))
        self.assertEqual(r.manifest["remotes"][0]["type"], "sse")


class Outcomes(unittest.TestCase):
    INDEX = {"items": [
        {"type": "mcp_server", "status": "active", "name": "io.github.proompteng/bilig-workpaper",
         "manifest_path": "servers/io-github-proompteng/x/manifest.json"},
        {"type": "mcp_server", "status": "active", "name": "dev.agentseo.www/agentseo-mcp",
         "manifest_path": "servers/dev-agentseo-www/x/manifest.json"},
        {"type": "mcp_server", "status": "active", "name": "ac.inference.sh/mcp",
         "manifest_path": "servers/ac-inference-sh/x/manifest.json"},
    ]}

    def test_duplicate_by_registry_name(self):
        r = evaluate(66, index=self.INDEX)
        self.assertEqual(r.status, "duplicate")
        self.assertEqual(len(r.duplicates), 1)              # not the generic "…/mcp" entry
        self.assertIn("dev.agentseo.www/agentseo-mcp", r.duplicates[0])

    def test_duplicate_by_name_without_mcp_suffix(self):
        r = evaluate(13, index=self.INDEX)
        self.assertEqual(r.status, "duplicate")

    def test_existing_folder_is_duplicate(self):
        root = Path(tempfile.mkdtemp())
        (root / "servers" / "truckerfetch").mkdir(parents=True)
        (root / "servers" / "truckerfetch" / "manifest.json").write_text("{}")
        self.assertEqual(evaluate(76, root=root).status, "duplicate")

    def test_in_official_registry(self):
        r = evaluate(79, registry="com.runningcompass.mcp/runningcompass")
        self.assertEqual(r.status, "in_registry")
        self.assertIn("every week", S.comment_markdown(r))

    def test_accepted_comment_and_files(self):
        r = evaluate(76)
        self.assertTrue(S.comment_markdown(r).startswith(S.BOT_MARKER))
        files = r.files()
        self.assertEqual(sorted(files), ["servers/truckerfetch/index.json", "servers/truckerfetch/manifest.json"])
        self.assertEqual(json.loads(files["servers/truckerfetch/index.json"]), {"manifests": ["manifest.json"]})


class Validation(unittest.TestCase):
    def sub(self, **kw):
        base = {"type": "mcp_server", "name": "Good Server", "version": "1.0.0",
                "summary": "Does one useful thing.", "remote_url": "https://example.com/mcp"}
        base.update(kw)
        return S.build_manifest(base)

    def test_good(self):
        self.assertEqual(self.sub().status, "ok")

    def test_rejects_unsafe_urls(self):
        for url in ("http://example.com/mcp", "https://localhost/mcp", "https://127.0.0.1/mcp",
                    "https://10.0.0.5/mcp", "https://user:pw@example.com/mcp", "https://svc.internal/mcp"):
            with self.subTest(url=url):
                self.assertEqual(self.sub(remote_url=url).status, "invalid")

    def test_requires_summary_and_connection(self):
        r = self.sub(summary="", remote_url="")
        self.assertEqual(r.status, "invalid")
        self.assertEqual(len(r.errors), 2)

    def test_bad_version_and_slug(self):
        self.assertEqual(self.sub(version="latest").status, "invalid")
        self.assertEqual(self.sub(slug="x").status, "invalid")

    def test_agent_and_tool_go_to_their_folders(self):
        self.assertEqual(self.sub(type="agent").folder, "agents/good-server")
        self.assertEqual(self.sub(type="tool").folder, "tools/good-server")

    def test_validate_file(self):
        d = Path(tempfile.mkdtemp()) / "agents" / "good-server"
        d.mkdir(parents=True)
        r = self.sub(type="agent")
        for rel, content in r.files().items():
            (d.parent.parent / rel).write_text(content)
        self.assertEqual(S.validate_manifest_file(d / "manifest.json"), [])
        bad = json.loads((d / "manifest.json").read_text())
        bad["type"] = "mcp_server"
        (d / "manifest.json").write_text(json.dumps(bad))
        self.assertTrue(any("belongs under servers/" in e for e in S.validate_manifest_file(d / "manifest.json")))

    def test_cli_add_dry_run_and_write(self):
        root = tempfile.mkdtemp()
        args = ["add", "--type", "tool", "--name", "Weather Tool", "--summary", "Gets the weather.",
                "--package", "npx -y @acme/weather-mcp", "--root", root, "--no-registry"]
        self.assertEqual(S.main(args), 0)
        self.assertFalse((Path(root) / "tools" / "weather-tool").exists())
        self.assertEqual(S.main(args + ["--write"]), 0)
        m = json.loads((Path(root) / "tools" / "weather-tool" / "manifest.json").read_text())
        self.assertEqual(m["packages"][0]["identifier"], "@acme/weather-mcp")


class SubmissionLinks(unittest.TestCase):
    def test_link_fields_are_form_ids_and_round_trip(self):
        import urllib.parse
        import yaml
        forms = Path(__file__).resolve().parents[1] / ".github" / "ISSUE_TEMPLATE"
        sub = {"type": "tool", "name": "PDF Tables", "version": "0.3.0", "summary": "Extracts tables.",
               "package": "uvx pdf-tables-mcp", "package_obj": S._parse_package("uvx pdf-tables-mcp"),
               "repository": "https://github.com/acme/pdf-tables", "tags": ["pdf"], "license": "MIT"}
        r = S.build_manifest(sub)
        url = S.submission_link(r, sub)
        q = dict(urllib.parse.parse_qsl(urllib.parse.urlparse(url).query))
        self.assertEqual(q["template"], "add-tool.yml")
        form = yaml.safe_load((forms / q["template"]).read_text())
        ids = {b.get("id") for b in form["body"] if b.get("id")}
        self.assertLessEqual(set(q) - {"template", "title"}, ids)
        self.assertNotIn("connection", q)                   # dropdowns are not pre-filled
        # what the bot sees when the form comes back filled the same way
        body = "\n\n".join(f"### {b['attributes']['label']}\n\n{q.get(b['id'], '') or '_No response_'}"
                             for b in form["body"] if b.get("id"))
        r2 = S.build_manifest(S.submission_from_issue(body, q["title"]))
        self.assertEqual(r2.status, "ok", r2.errors)
        self.assertEqual((r2.folder, r2.manifest["packages"][0]["identifier"]), ("tools/pdf-tables", "pdf-tables-mcp"))

    def test_auth_survives_the_link(self):
        import urllib.parse
        sub = {"type": "agent", "name": "Acme Agent", "version": "1.0.0", "summary": "Does research.",
               "remote_url": "https://agent.acme.example/mcp", "auth": "OAuth"}
        q = dict(urllib.parse.parse_qsl(urllib.parse.urlparse(S.submission_link(S.build_manifest(sub), sub)).query))
        body = "\n\n".join(f"### {k}\n\n{v}" for k, v in (("Name", q["name"]), ("Version", q["version"]),
                            ("Summary", q["summary"]), ("Description", q["description"]), ("Remote URL", q["remote_url"])))
        r = S.build_manifest(S.submission_from_issue(body, q["title"]))
        self.assertEqual(r.manifest.get("authentication"), "OAuth")

    def test_forms_do_not_require_the_dropdown(self):
        import yaml
        forms = Path(__file__).resolve().parents[1] / ".github" / "ISSUE_TEMPLATE"
        for f in forms.glob("add-*.yml"):
            conn = next(b for b in yaml.safe_load(f.read_text())["body"] if b.get("id") == "connection")
            self.assertFalse((conn.get("validations") or {}).get("required", False), f.name)


class AiDocs(unittest.TestCase):
    """docs/ai: the chat prompt's link template and the example links match the real forms."""
    ROOT = Path(__file__).resolve().parents[1]

    def form_ids(self, name):
        import yaml
        form = yaml.safe_load((self.ROOT / ".github" / "ISSUE_TEMPLATE" / name).read_text())
        return {b["id"] for b in form["body"] if b.get("id")}

    def test_prompt_template_uses_real_fields_and_forms(self):
        import re
        prompt = (self.ROOT / "docs" / "ai" / "chat-prompt.txt").read_text()
        params = set(re.findall(r"[?&]([a-z_]+)=<", prompt)) - {"template", "title"}
        for form in ("add-server.yml", "add-agent.yml", "add-tool.yml"):
            self.assertIn(form, prompt)
            self.assertLessEqual(params, self.form_ids(form), form)

    def test_assistant_buttons_match_the_prompt(self):
        sys.path.insert(0, str(self.ROOT / "scripts"))
        import ai_links
        links = ai_links.links()
        for doc in ("README.md", "docs/ai/README.md"):
            text = (self.ROOT / doc).read_text()
            for name, url in links.items():
                self.assertIn(f"({url})", text, f"{doc}: re-run scripts/ai_links.py for {name}")
        for url in links.values():
            self.assertLess(len(url), 2000)     # stays far below typical URL limits

    def test_example_links_are_valid_submissions(self):
        import re
        import urllib.parse
        doc = (self.ROOT / "docs" / "ai" / "README.md").read_text()
        links = re.findall(r"<(https://github\.com/agent-matrix/catalog/issues/new\?[^>]+)>", doc)
        self.assertEqual(len(links), 4)
        for url in links:
            q = dict(urllib.parse.parse_qsl(urllib.parse.urlparse(url).query))
            self.assertLessEqual(set(q) - {"template", "title"}, self.form_ids(q["template"]))
            body = "\n\n".join(f"### {k}\n\n{v}" for k, v in (
                ("Name", q["name"]), ("Version", q.get("version", "")), ("Summary", q["summary"]),
                ("Description", q.get("description", "")), ("Remote URL", q.get("remote_url", "")),
                ("Package", q.get("package", "")), ("Source repository", q.get("repository", ""))) if v)
            r = S.build_manifest(S.submission_from_issue(body, q["title"]))
            self.assertEqual(r.status, "ok", (url, r.errors))


class CommunityIndexing(unittest.TestCase):
    def test_agents_and_tools_reach_the_root_index(self):
        root = Path(tempfile.mkdtemp())
        (root / "index.json").write_text(json.dumps({"items": [], "manifests": [], "counts": {}}))
        for t in ("mcp_server", "agent", "tool"):
            r = S.build_manifest({"type": t, "name": f"Demo {t}", "version": "1.0.0",
                                  "summary": "Demo entry.", "remote_url": "https://example.com/mcp"})
            for rel, content in r.files().items():
                (root / rel).parent.mkdir(parents=True, exist_ok=True)
                (root / rel).write_text(content)
        added = include_community(root)
        self.assertEqual(sorted(added), ["agents/demo-agent/manifest.json", "servers/demo-mcp-server/manifest.json",
                                         "tools/demo-tool/manifest.json"])
        idx = json.loads((root / "index.json").read_text())
        self.assertEqual(idx["counts"]["by_type"], {"agent": 1, "mcp_server": 1, "tool": 1})


if __name__ == "__main__":
    unittest.main()
