#!/usr/bin/env python3
"""MCP server (stdio) that lets Claude Code manage the MatrixHub catalog.

Registered in .mcp.json, so opening this repository in Claude Code offers
these tools automatically:

  catalog_stats       counts, index age and community entries
  search_catalog      find entries by name / id / path
  check_submission    dry-run an issue body or form fields (no files written)
  add_entry           create servers|agents|tools/<slug>/ (dry run by default)
  submission_link     pre-filled GitHub issue link, for people without write access
  validate_entries    validate community manifest files
  list_community      list one-level community entries

It wraps scripts/submission.py, so the rules are the same ones the issue bot
and the pull-request check apply. Standard library only; the only network
access is the optional official-registry lookup used for duplicate checks.
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import submission as S  # noqa: E402

PROTOCOL = "2025-03-26"
_INDEX: dict[str, Any] = {"mtime": None, "data": None}


def index() -> dict[str, Any]:
    import catalog_index
    p = ROOT / "index.json"
    mtime = p.stat().st_mtime if p.exists() else None
    if _INDEX["mtime"] != mtime:
        _INDEX["data"] = catalog_index.load(ROOT)
        _INDEX["mtime"] = mtime
    return _INDEX["data"]


def _community() -> list[dict[str, Any]]:
    out = []
    for folder, t in (("servers", "mcp_server"), ("agents", "agent"), ("tools", "tool")):
        for p in sorted((ROOT / folder).glob("*/manifest.json")):
            if p.parent.name == "ibm-context-forge":
                continue
            try:
                m = json.loads(p.read_text())
            except Exception:
                m = {}
            out.append({"path": p.parent.relative_to(ROOT).as_posix(), "type": m.get("type", t),
                        "name": m.get("title") or m.get("name"), "version": m.get("version"),
                        "issue": (m.get("provenance") or {}).get("issue")})
    return out


# ------------------------------------------------------------------ tools

def t_catalog_stats(_: dict) -> Any:
    idx = index()
    indexed = {it.get("manifest_path") for it in idx.get("items") or []}
    community = _community()
    pending = [c for c in community if f"{c['path']}/manifest.json" not in indexed]
    return {"generated_at": idx.get("generated_at"), "counts": idx.get("counts"),
            "community_entries": len(community),
            "community_not_yet_indexed": [c["path"] for c in pending],
            "note": "Community entries reach index.json on the next scheduled sync (include_community)."}


def t_search_catalog(a: dict) -> Any:
    q = str(a.get("query") or "").lower().strip()
    if not q:
        raise ValueError("query is required")
    typ, limit = a.get("type"), int(a.get("limit") or 20)
    active = set(index().get("manifests") or [])
    hits = []
    for it in index().get("items") or []:
        if typ and it.get("type") != typ:
            continue
        hay = f"{it.get('id', '')} {it.get('name', '')} {it.get('manifest_path', '')}".lower()
        if q in hay:
            hits.append({**it, "active": it.get("manifest_path") in active})
            if len(hits) >= limit:
                break
    indexed = {h.get("manifest_path") for h in hits}
    for c in _community():                    # merged but not yet in index.json
        path = f"{c['path']}/manifest.json"
        if len(hits) < limit and path not in indexed and (not typ or c["type"] == typ) \
                and q in f"{c['path']} {c['name']}".lower():
            hits.append({"id": c["path"].split("/")[-1], "name": c["name"], "type": c["type"],
                         "version": c["version"], "manifest_path": path, "active": None,
                         "note": "community entry, indexed on the next sync"})
    return {"query": q, "returned": len(hits), "items": hits}


def _evaluate(sub: dict, issue: int | None, registry: bool) -> S.Result:
    return S.evaluate(sub, ROOT, issue, check_registry=registry, index=index())


def _fields_to_sub(a: dict) -> dict:
    sub = {k: a.get(k, "") for k in ("type", "name", "slug", "version", "summary", "description",
                                     "remote_url", "transport", "repository", "homepage", "documentation",
                                     "registry_name", "license", "auth")}
    sub["type"] = S._normalize_type(str(sub.get("type") or "mcp_server"))
    sub["tags"] = a.get("tags") or []
    sub["package_obj"] = S._parse_package(str(a.get("package") or ""), str(a.get("package_registry") or ""))
    return sub


def _report(r: S.Result) -> dict:
    return {"status": r.status, "folder": r.folder, "errors": r.errors, "duplicates": r.duplicates,
            "registry_name": r.notes[0] if r.status == "in_registry" else None,
            "manifest": r.manifest, "issue_comment": S.comment_markdown(r).replace(S.BOT_MARKER + "\n", "")}


def t_check_submission(a: dict) -> Any:
    registry = a.get("check_registry", True)
    if a.get("issue_body"):
        sub = S.submission_from_issue(str(a["issue_body"]), str(a.get("title") or ""))
    else:
        sub = _fields_to_sub(a)
    return _report(_evaluate(sub, a.get("issue"), registry))


def t_add_entry(a: dict) -> Any:
    sub = (S.submission_from_issue(str(a["issue_body"]), str(a.get("title") or ""))
           if a.get("issue_body") else _fields_to_sub(a))
    r = _evaluate(sub, a.get("issue"), a.get("check_registry", True))
    if a.get("force") and r.status in {"duplicate", "in_registry"}:
        r.status = "ok"
    out = _report(r)
    if r.status == "ok" and a.get("write"):
        out["written"] = S._write(r, ROOT)
    elif r.status == "ok":
        out["note"] = "Dry run. Call again with write=true to create the files."
    return out


def t_submission_link(a: dict) -> Any:
    sub = (S.submission_from_issue(str(a["issue_body"]), str(a.get("title") or ""))
           if a.get("issue_body") else _fields_to_sub(a))
    if a.get("package") and not sub.get("package"):
        sub["package"] = a["package"]
    r = _evaluate(sub, None, a.get("check_registry", True))
    out = _report(r)
    out.pop("issue_comment", None)
    if r.status == "ok" or (a.get("force") and r.status in {"duplicate", "in_registry"}):
        out["submit_url"] = S.submission_link(r, sub)
        out["next_step"] = ("Open submit_url, check the pre-filled form and press 'Create'. "
                            "The catalog bot validates it and opens a pull request for review.")
    else:
        out["next_step"] = {"invalid": "Fix the listed fields and call submission_link again.",
                            "duplicate": "Already in the catalog; nothing to submit.",
                            "in_registry": "Already in the official MCP Registry, imported weekly; nothing to submit."
                            }[r.status]
    return out


def t_validate_entries(a: dict) -> Any:
    paths = a.get("paths") or [f"{c['path']}/manifest.json" for c in _community()]
    problems = [e for p in paths for e in S.validate_manifest_file(ROOT / p)]
    return {"validated": len(paths), "problems": problems}


def t_list_community(_: dict) -> Any:
    return {"entries": _community()}


_SUB_PROPS = {
    "type": {"type": "string", "enum": ["mcp_server", "agent", "tool"]},
    "name": {"type": "string"}, "slug": {"type": "string"}, "version": {"type": "string"},
    "summary": {"type": "string"}, "description": {"type": "string"},
    "remote_url": {"type": "string", "description": "Public https endpoint for remote servers"},
    "transport": {"type": "string", "enum": ["streamable-http", "sse", "stdio"]},
    "package": {"type": "string", "description": "e.g. 'npx -y @scope/pkg', 'uvx name', 'pypi: name', 'ghcr.io/org/img:tag'"},
    "repository": {"type": "string"}, "homepage": {"type": "string"}, "documentation": {"type": "string"},
    "registry_name": {"type": "string"}, "license": {"type": "string"}, "auth": {"type": "string"},
    "tags": {"type": "array", "items": {"type": "string"}},
    "issue_body": {"type": "string", "description": "Alternatively, the raw text of a submission issue"},
    "title": {"type": "string", "description": "Issue title (helps detect agent/tool)"},
    "issue": {"type": "integer"},
    "check_registry": {"type": "boolean", "default": True},
}

TOOLS = {
    "catalog_stats": (t_catalog_stats, "Catalog counts, index age, and community entries not yet indexed.",
                      {"type": "object", "properties": {}}),
    "search_catalog": (t_search_catalog, "Search index.json entries by name, id or path.",
                       {"type": "object", "required": ["query"], "properties": {
                           "query": {"type": "string"}, "type": {"type": "string", "enum": ["mcp_server", "agent", "tool"]},
                           "limit": {"type": "integer", "default": 20}}}),
    "check_submission": (t_check_submission,
                         "Dry-run a submission (issue body or fields): validation, duplicates, official-registry match, "
                         "the manifest that would be written and the comment the issue bot would post. Writes nothing.",
                         {"type": "object", "properties": _SUB_PROPS}),
    "add_entry": (t_add_entry, "Create servers|agents|tools/<slug>/manifest.json and index.json. Dry run unless write=true.",
                  {"type": "object", "properties": {**_SUB_PROPS, "write": {"type": "boolean", "default": False},
                                                    "force": {"type": "boolean", "default": False}}}),
    "submission_link": (t_submission_link,
                        "For contributors without write access: validate an entry and return a pre-filled GitHub "
                        "issue-form link (submit_url). The person opens it and presses 'Create'; nothing is written "
                        "locally and nothing is submitted until they do.",
                        {"type": "object", "properties": {**_SUB_PROPS, "force": {"type": "boolean", "default": False}}}),
    "validate_entries": (t_validate_entries, "Validate community manifests (all of them when paths is omitted).",
                         {"type": "object", "properties": {"paths": {"type": "array", "items": {"type": "string"}}}}),
    "list_community": (t_list_community, "List community (one-level) entries with their source issue.",
                       {"type": "object", "properties": {}}),
}


# --------------------------------------------------------------- protocol

def handle(msg: dict) -> dict | None:
    mid, method, params = msg.get("id"), msg.get("method"), msg.get("params") or {}
    if mid is None:                       # notification
        return None
    try:
        if method == "initialize":
            result = {"protocolVersion": PROTOCOL, "capabilities": {"tools": {"listChanged": False}},
                      "serverInfo": {"name": "matrixhub-catalog", "version": "1.0.0"},
                      "instructions": "Tools for the agent-matrix/catalog repository. Maintainers: check_submission, "
                                      "then add_entry (write=false first). Contributors: submission_link, then open "
                                      "the URL to submit. Follow AGENTS.md."}
        elif method == "ping":
            result = {}
        elif method == "tools/list":
            result = {"tools": [{"name": n, "description": d, "inputSchema": s} for n, (_, d, s) in TOOLS.items()]}
        elif method == "tools/call":
            name = params.get("name")
            if name not in TOOLS:
                raise KeyError(f"unknown tool {name}")
            t0 = time.time()
            try:
                data = TOOLS[name][0](params.get("arguments") or {})
                text, err = json.dumps(data, indent=2, ensure_ascii=False, default=str), False
            except Exception as e:  # tool errors are results, not protocol errors
                text, err = f"{type(e).__name__}: {e}", True
            print(f"[catalog-mcp] {name} {time.time() - t0:.2f}s", file=sys.stderr)
            result = {"content": [{"type": "text", "text": text}], "isError": err}
        else:
            return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": f"method not found: {method}"}}
        return {"jsonrpc": "2.0", "id": mid, "result": result}
    except Exception as e:
        return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32603, "message": str(e)}}


def main() -> None:
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            resp = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "parse error"}}
        else:
            resp = handle(msg)
        if resp is not None:
            sys.stdout.write(json.dumps(resp) + "\n")
            sys.stdout.flush()


if __name__ == "__main__":
    main()
