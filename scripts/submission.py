#!/usr/bin/env python3
"""Turn a catalog submission into a reviewed-ready manifest.

One engine for every way an entry reaches the catalog:

* the GitHub issue forms (MCP server, agent, tool), including issues written
  with the older form, a pasted manifest.json, or plain "Key: value" lists;
* maintainers on the command line (``add``), without opening an issue;
* pull-request validation (``validate``) of community entries.

It writes ``<servers|agents|tools>/<slug>/manifest.json`` plus ``index.json``
(the layout ``include_community`` in sync_from_context_forge.py indexes) and
refuses entries that are malformed, unsafe or already in the catalog. Entries
that are already in the official MCP Registry are reported instead of added:
the weekly registry sync imports those, so a second copy would duplicate them.

Only the Python standard library is used. Network access is limited to an
optional, time-bounded lookup in the official registry.

Usage:
  submission.py from-issue --body-file BODY.md --issue N [--title T] [--out DIR] [--root .]
  submission.py add --type mcp_server --name "My Server" --remote-url https://… [--write]
  submission.py link --type agent --name "My Agent" --summary "…" --remote-url https://…   (pre-filled issue URL)
  submission.py validate PATH/TO/manifest.json [...]
"""
from __future__ import annotations

import argparse
import ipaddress
import json
import re
import sys
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

TYPES = {"mcp_server": "servers", "agent": "agents", "tool": "tools"}
TYPE_ALIASES = {
    "mcp server": "mcp_server", "mcp_server": "mcp_server", "server": "mcp_server", "mcp": "mcp_server",
    "agent": "agent", "ai agent": "agent", "tool": "tool",
}
TRANSPORTS = {"streamable-http", "sse", "stdio"}
PACKAGE_REGISTRIES = {"npm", "pypi", "oci", "nuget", "cargo"}
REGISTRY_API = "https://registry.modelcontextprotocol.io/v0.1/servers"
BOT_MARKER = "<!-- catalog-submission-bot -->"

SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,62}[a-z0-9]$")
VERSION_RE = re.compile(r"^v?\d+(\.\d+){0,3}([-.+][0-9A-Za-z.-]+)?$")
REGISTRY_NAME_RE = re.compile(r"^[A-Za-z0-9.-]+/[A-Za-z0-9._-]+$")

# Field name -> every label we accept for it (issue forms old and new,
# "- **Key:** value" lists and "Key: value" lines). Matched case-insensitively.
ALIASES: dict[str, tuple[str, ...]] = {
    "type": ("entry type", "type", "kind"),
    "name": ("name", "server name", "agent name", "tool name", "display name", "title"),
    "slug": ("folder slug", "slug", "folder", "short id", "id", "server id"),
    "version": ("version",),
    "summary": ("summary", "short description", "one-line summary"),
    "description": ("description", "details", "long description"),
    "transport": ("transport", "connection", "protocol"),
    "remote_url": ("remote url", "server url", "server url (sse)", "endpoint", "hosted endpoint",
                   "mcp endpoint", "url", "mcp url"),
    "repository": ("source repository", "repository", "github repository", "repo (git)", "repo",
                   "github", "repository url", "source"),
    "ref": ("ref (tag or commit sha)", "ref", "tag", "commit"),
    "homepage": ("homepage", "website", "homepage / docs", "website and documentation", "site"),
    "documentation": ("documentation", "docs", "documentation url", "setup guide", "documentation and setup", "docs and setup"),
    "package": ("package", "package name", "npm package", "pypi package", "docker image", "install command"),
    "package_registry": ("package registry", "registry type"),
    "auth": ("authentication", "auth"),
    "registry_name": ("official mcp registry", "official mcp registry name", "official registry", "registry name", "mcp registry name"),
    "tags": ("tags", "category", "categories", "keywords"),
    "license": ("license",),
}
_LABEL_TO_FIELD = {label: f for f, labels in ALIASES.items() for label in labels}


@dataclass
class Result:
    status: str = "ok"            # ok | invalid | duplicate | in_registry
    slug: str = ""
    type: str = "mcp_server"
    folder: str = ""
    manifest: dict[str, Any] = field(default_factory=dict)
    errors: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    duplicates: list[str] = field(default_factory=list)

    def files(self) -> dict[str, str]:
        if self.status != "ok":
            return {}
        return {
            f"{self.folder}/manifest.json": json.dumps(self.manifest, indent=2, ensure_ascii=False) + "\n",
            f"{self.folder}/index.json": json.dumps({"manifests": ["manifest.json"]}, indent=2) + "\n",
        }


# ----------------------------------------------------------------- parsing

def _clean(v: str | None) -> str:
    if v is None:
        return ""
    v = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", str(v)).strip()
    if v in {"_No response_", "None", "N/A", "n/a", "-", "No authentication"}:
        return ""
    return v


def _strip_md(v: str) -> str:
    v = v.strip().strip("`").strip()
    m = re.fullmatch(r"\[([^\]]*)\]\(([^)]+)\)", v)   # [text](url) -> url
    if m:
        return m.group(2)
    return v.strip("<>").strip()


def slugify(s: str) -> str:
    s = re.sub(r"\s*\([^)]*\)", "", s or "").lower()
    s = re.sub(r"^[a-z0-9.-]+/", "", s) if "/" in s else s     # drop registry namespace
    s = re.sub(r"[^a-z0-9]+", "-", s).strip("-")
    return re.sub(r"-{2,}", "-", s)[:64].strip("-")


def json_blocks(body: str) -> list[Any]:
    out = []
    for m in re.finditer(r"```(?:json)?\s*\n(.*?)```", body or "", re.S | re.I):
        try:
            out.append(json.loads(m.group(1)))
        except Exception:
            pass
    return out


def parse_fields(body: str) -> dict[str, str]:
    """Collect known fields from issue-form headings and key/value lines."""
    body = (body or "").replace("\r\n", "\n")
    fields: dict[str, str] = {}

    # 1) Issue forms: "### Label\n\nvalue" up to the next heading.
    for m in re.finditer(r"^#{2,4}\s+(.+?)\s*\n(.*?)(?=^#{2,4}\s|\Z)", body, re.M | re.S):
        label = m.group(1).strip().rstrip(":").lower()
        value = re.sub(r"```.*?```", "", m.group(2), flags=re.S).strip()
        f = _LABEL_TO_FIELD.get(label)
        if f and _clean(value) and f not in fields:
            fields[f] = _clean(value)

    # 2) "- **Key:** value", "**Key**: value", "Key: value" lines.
    for line in body.split("\n"):
        m = re.match(r"^\s*(?:[-*]\s*)?\**([A-Za-z][A-Za-z /()&.-]{1,40}?)\**\s*:\s*\**\s*(.+)$", line)
        if not m:
            continue
        label = m.group(1).strip().lower()
        f = _LABEL_TO_FIELD.get(label)
        if f and f not in fields and _clean(m.group(2)):
            fields[f] = _strip_md(_clean(m.group(2)))
    return {k: _strip_md(v) if k not in {"description", "summary"} else v for k, v in fields.items()}


def _first_url(text: str, host_hint: str = "") -> str:
    for u in re.findall(r"https?://[^\s)<>\]`'\"]+", text or ""):
        if not host_hint or host_hint in u:
            return u.rstrip(".,;")
    return ""


def _normalize_type(v: str, title: str = "") -> str:
    v = (v or "").strip().lower()
    if v in TYPE_ALIASES:
        return TYPE_ALIASES[v]
    t = (title or "").lower()
    if re.search(r"\badd (an? )?agent\b", t):
        return "agent"
    if re.search(r"\badd (an? )?tool\b", t):
        return "tool"
    return "mcp_server"


def _normalize_transport(v: str, remote_url: str, package: str) -> str:
    v = (v or "").lower()
    if "stream" in v or v in {"http", "https", "streamable"}:
        return "streamable-http"
    if v == "sse":
        # The old form only offered "SSE" for remote servers; most of those
        # endpoints are Streamable HTTP (…/mcp). Keep SSE only for …/sse URLs.
        return "sse" if remote_url.rstrip("/").endswith("/sse") else "streamable-http"
    if "sse" in v:                      # new form: "Remote — SSE (legacy)"
        return "sse"
    if "stdio" in v or "local" in v:
        return "stdio"
    if remote_url:
        return "sse" if remote_url.rstrip("/").endswith("/sse") else "streamable-http"
    if package:
        return "stdio"
    return ""


def _parse_package(text: str, registry_hint: str = "") -> dict[str, str] | None:
    """npx -y @scope/pkg@1.2 | uvx pkg | pip install pkg | PyPI: pkg (v1) | ghcr.io/x/y:tag"""
    t = (text or "").strip().strip("`")
    if not t:
        return None
    hint = registry_hint.lower()
    m = re.search(r"\bnpx\s+(?:-y\s+)?(@?[\w.-]+(?:/[\w.-]+)?)(?:@([\w.-]+))?", t)
    if m or hint == "npm" or t.lower().startswith("npm"):
        if not m:
            m = re.search(r"(@?[\w.-]+(?:/[\w.-]+)?)(?:@([\w.-]+))?\s*$", re.sub(r"(?i)^npm\s*:?\s*", "", t))
        if m:
            return {"registryType": "npm", "identifier": m.group(1), "version": m.group(2) or ""}
    m = re.search(r"(?:\buvx\s+|\bpip install\s+|(?i:pypi)\s*:?\s*)([A-Za-z0-9_.-]+)(?:==([\w.]+))?(?:\s*\(v?([\w.]+)\))?", t)
    if m or hint == "pypi":
        if m:
            return {"registryType": "pypi", "identifier": m.group(1), "version": m.group(2) or m.group(3) or ""}
    m = re.search(r"((?:ghcr\.io|docker\.io|quay\.io)/[\w./-]+)(?::([\w.-]+))?", t)
    if m or hint in {"oci", "docker"}:
        if m:
            return {"registryType": "oci", "identifier": m.group(1), "version": m.group(2) or ""}
    return None


def submission_from_issue(body: str, title: str = "") -> dict[str, Any]:
    """Normalize any supported issue body into one flat submission dict."""
    fields = parse_fields(body)
    manifest = next((b for b in json_blocks(body) if isinstance(b, dict) and ("id" in b or "name" in b)), None)
    sub: dict[str, Any] = {}
    if manifest:
        server = (manifest.get("mcp_registration") or {}).get("server") or {}
        remotes = manifest.get("remotes") or []
        sub.update(
            type=manifest.get("type") or "",
            name=manifest.get("title") or manifest.get("name") or "",
            slug=manifest.get("id") or "",
            registry_name=manifest.get("name") if REGISTRY_NAME_RE.match(str(manifest.get("name") or "")) else "",
            version=manifest.get("version") or "",
            summary=manifest.get("summary") or "",
            description=manifest.get("description") or "",
            remote_url=(remotes[0].get("url") if remotes and isinstance(remotes[0], dict) else "") or server.get("url") or "",
            transport=(remotes[0].get("type") if remotes and isinstance(remotes[0], dict) else "") or server.get("transport") or "",
            homepage=manifest.get("homepage") or "",
            repository=(manifest.get("links") or {}).get("repository") or "",
            documentation=(manifest.get("links") or {}).get("documentation") or "",
            tags=manifest.get("tags") or [],
            license=manifest.get("license") or "",
        )
    for k, v in fields.items():           # form fields fill what the JSON lacks
        if not sub.get(k):
            sub[k] = v
    # Folder slug from "**Folder**: servers/<slug>"
    m = re.search(r"\*\*Folder\*\*\s*:\s*(?:servers|agents|tools)/([\w-]+)", body or "")
    if m and not fields.get("slug"):
        sub["slug"] = m.group(1)
    if not sub.get("name"):
        m = re.match(r"\s*add\s+(?:mcp\s+)?(?:server|agent|tool|mcp)?\s*:?\s*(.+)$", title or "", re.I)
        if m:
            sub["name"] = re.sub(r"\s*\(v?[\d.]+\)\s*$", "", m.group(1)).strip()
    sub["type"] = _normalize_type(str(sub.get("type") or ""), title)
    if not sub.get("repository"):
        sub["repository"] = _first_url(body, "github.com/")
    pkg = _parse_package(str(sub.get("package") or ""), str(sub.get("package_registry") or ""))
    if not pkg:
        pkg = _parse_package(body)     # e.g. "npx -y pkg" anywhere in the text
    sub["package_obj"] = pkg
    if not sub.get("version") and pkg and pkg.get("version"):
        sub["version"] = pkg["version"]
    if not sub.get("registry_name"):
        m = re.search(r"registry[^\n]{0,60}?[`(\s]((?:io\.github|com|dev|ai|app|org|net|io|co|sh)\.[\w.-]+/[\w.-]+)", body or "", re.I)
        if m:
            sub["registry_name"] = m.group(1).rstrip(".,)`")
    if sub.get("registry_name"):
        sub["registry_name"] = str(sub["registry_name"]).split()[0].strip("`").rstrip(".,)")
    if isinstance(sub.get("tags"), str):
        sub["tags"] = [t for t in re.split(r"[,/;]|\s{2,}", sub["tags"]) if t.strip()]
    return sub


# --------------------------------------------------------------- building

def _https_public(url: str) -> str | None:
    """Return an error message if url is not a public https URL."""
    try:
        u = urllib.parse.urlparse(url)
    except Exception:
        return "is not a valid URL"
    if u.scheme != "https":
        return "must use https://"
    host = (u.hostname or "").lower()
    if not host or "." not in host or host.endswith((".local", ".internal", ".localhost")) or host == "localhost":
        return "must be a public host name"
    try:
        ipaddress.ip_address(host)
        return "must use a host name, not an IP address"
    except ValueError:
        pass
    if u.username or u.password:
        return "must not contain credentials"
    return None


def build_manifest(sub: dict[str, Any], issue: int | None = None) -> Result:
    r = Result(type=sub.get("type") or "mcp_server")
    name = _clean(str(sub.get("name") or ""))[:120]
    slug = slugify(str(sub.get("slug") or "")) or slugify(name)
    r.slug, r.folder = slug, f"{TYPES[r.type]}/{slug}"
    version = _clean(str(sub.get("version") or "")).lstrip("v") or "0.1.0"
    summary = re.sub(r"\s+", " ", _clean(str(sub.get("summary") or ""))).strip()
    description = _clean(str(sub.get("description") or ""))
    if not summary and description:
        summary = re.split(r"(?<=[.!?])\s", re.sub(r"\s+", " ", description))[0]
    remote_url = _strip_md(_clean(str(sub.get("remote_url") or "")))
    pkg = sub.get("package_obj")
    transport = _normalize_transport(str(sub.get("transport") or ""), remote_url, (pkg or {}).get("identifier", ""))
    repository = _strip_md(_clean(str(sub.get("repository") or ""))).removesuffix(".git")
    homepage = _strip_md(_clean(str(sub.get("homepage") or ""))) or repository
    documentation = _strip_md(_clean(str(sub.get("documentation") or "")))

    if not name:
        r.errors.append("**Name** is required.")
    if not SLUG_RE.match(slug or ""):
        r.errors.append(f"**Folder slug** `{slug}` must be 3–64 characters of lowercase letters, digits and hyphens.")
    if not VERSION_RE.match(version):
        r.errors.append(f"**Version** `{version}` is not a version number such as `1.2.0`.")
    if not summary:
        r.errors.append("**Summary** is required (one sentence).")
    elif len(summary) > 240:
        r.errors.append("**Summary** must be at most 240 characters.")
    if len(description) > 5000:
        r.errors.append("**Description** must be at most 5000 characters.")
    if transport in {"streamable-http", "sse"}:
        if not remote_url:
            r.errors.append("A remote server needs its **Remote URL** (for example `https://example.com/mcp`).")
        elif (err := _https_public(remote_url)):
            r.errors.append(f"**Remote URL** {err}.")
    elif transport == "stdio":
        if not pkg and not repository:
            r.errors.append("A local (stdio) server needs a **Package** (npm, PyPI or container image) or a **Source repository**.")
    else:
        r.errors.append("Say how clients connect: a **Remote URL** for a hosted server or a **Package** for a local one.")
    for label, url in (("Source repository", repository), ("Homepage", homepage), ("Documentation", documentation)):
        if url and (err := _https_public(url)):
            r.errors.append(f"**{label}** {err}.")

    tags = sorted({slugify(str(t))[:32] for t in (sub.get("tags") or []) if slugify(str(t))})[:8]
    server_name = name
    manifest: dict[str, Any] = {
        "schema_version": 1,
        "type": r.type,
        "id": slug,
        "name": sub.get("registry_name") or name,
        "title": name,
        "version": version,
        "summary": summary,
        "description": description or summary,
        "homepage": homepage or None,
        "source_url": repository or homepage or remote_url or None,
        "license": _clean(str(sub.get("license") or "")) or None,
        "lifecycle": {"status": "active"},
        "links": {k: v for k, v in (("homepage", homepage), ("documentation", documentation),
                                    ("repository", repository)) if v},
        "mcp_registration": {
            "server": {
                "name": server_name,
                "description": summary,
                "transport": transport.upper(),
                **({"url": remote_url} if remote_url and transport != "stdio" else {}),
                "associated_tools": [], "associated_resources": [], "associated_prompts": [],
            }
        },
        "tags": tags,
        "provenance": {"source": "community", **({"issue": issue} if issue else {})},
    }
    if remote_url and transport != "stdio":
        manifest["remotes"] = [{"type": transport, "url": remote_url}]
    if pkg:
        p = {k: v for k, v in pkg.items() if v}
        p["transport"] = {"type": "stdio"}
        manifest["packages"] = [p]
    if repository and transport == "stdio" and not pkg and sub.get("ref"):
        manifest["artifacts"] = [{"kind": "git", "spec": {"repo": repository + ".git", "ref": _clean(str(sub["ref"]))}}]
    if sub.get("auth"):
        manifest["authentication"] = _clean(str(sub["auth"]))[:200]
    r.manifest = {k: v for k, v in manifest.items() if v not in (None, "", [], {})}
    if r.errors:
        r.status = "invalid"
    return r


# ------------------------------------------------------------- duplicates

def _load_index(root: Path) -> dict[str, Any]:
    sys.path.insert(0, str(Path(__file__).resolve().parent))   # also under python -I
    import catalog_index
    try:
        return catalog_index.load(root)
    except Exception:
        return {"items": []}


GENERIC_KEYS = {"", "mcp", "server", "mcpserver", "agent", "tool", "tools", "api", "app", "client", "core"}


def _norm(s: str) -> str:
    s = re.sub(r"[^a-z0-9]", "", re.sub(r"\s*\([^)]*\)", "", s or "").lower())
    for suffix in ("mcpserver", "server", "mcp"):
        if s.endswith(suffix) and len(s) > len(suffix) + 2:
            s = s[: -len(suffix)]
    return s


def _identity_keys(m: dict[str, Any], slug: str) -> set[str]:
    reg_name = str(m.get("name") or "")
    repo = str((m.get("links") or {}).get("repository") or "")
    keys = {_norm(m.get("title", "")), _norm(slug), _norm(reg_name.split("/")[-1]) if "/" in reg_name else ""}
    if repo:
        keys.add(_norm(repo.rstrip("/").split("/")[-1]))
    pkg = ((m.get("packages") or [{}])[0]).get("identifier") or ""
    if pkg:
        tail = _norm(pkg.split("/")[-1])
        keys.add(tail if tail not in GENERIC_KEYS else _norm(pkg))
    return {k for k in keys if len(k) >= 4 and k not in GENERIC_KEYS}


def find_duplicates(r: Result, root: Path, index: dict[str, Any] | None = None) -> list[str]:
    root = Path(root)
    dups: list[str] = []
    for folder in TYPES.values():
        if (root / folder / r.slug / "manifest.json").exists():
            dups.append(f"`{folder}/{r.slug}/` already exists")
    index = index if index is not None else _load_index(root)
    reg_name = str(r.manifest.get("name") or "")
    keys = _identity_keys(r.manifest, r.slug)
    strong, by_name = [], {}
    for it in index.get("items") or []:
        if it.get("type") != r.type or it.get("status", "active") != "active":
            continue
        nm = str(it.get("name") or "")
        if reg_name and nm == reg_name:
            strong.append(it)
        elif keys & ({_norm(nm.split("/")[-1])} - GENERIC_KEYS):
            by_name.setdefault(nm, it)
    # A name shared by several publishers ("weather") is a common word, not
    # proof of a duplicate; one publisher with the same name almost always is.
    namespaces = {nm.split("/")[0] for nm in by_name if "/" in nm} | {nm for nm in by_name if "/" not in nm}
    matches = strong[:1] or (list(by_name.values())[:1] if len(namespaces) == 1 else [])
    for it in matches:
        dups.append(f"`{it.get('name')}` is already indexed ({it.get('manifest_path')})")
    if not matches and by_name:
        r.notes.append("similar names: " + ", ".join(sorted(by_name)[:5]))
    url = (r.manifest.get("remotes") or [{}])[0].get("url")
    if url:
        for p in sorted(root.glob("*/*/manifest.json")):          # community entries only
            try:
                m = json.loads(p.read_text())
            except Exception:
                continue
            if any(x.get("url") == url for x in (m.get("remotes") or []) if isinstance(x, dict)):
                dups.append(f"`{p.parent.relative_to(root).as_posix()}/` already uses {url}")
    return dups


def registry_lookup(r: Result, timeout: float = 8.0) -> str:
    """Return the official-registry name that matches this entry, or ''."""
    reg_name = str(r.manifest.get("name") or "")
    url = (r.manifest.get("remotes") or [{}])[0].get("url")
    pkg = ((r.manifest.get("packages") or [{}])[0]).get("identifier")
    repo = str((r.manifest.get("links") or {}).get("repository") or "").rstrip("/").lower()
    terms: list[str] = []
    for t in (reg_name.split("/")[-1] if "/" in reg_name else "", r.slug,
              re.sub(r"-?mcp(-server)?$", "", r.slug), (pkg or "").split("/")[-1],
              repo.split("/")[-1] if repo else ""):
        if t and len(t) >= 3 and t not in terms:
            terms.append(t)
    for term in terms[:4]:
        try:
            q = urllib.parse.urlencode({"search": term, "limit": 50, "version": "latest"})
            with urllib.request.urlopen(f"{REGISTRY_API}?{q}", timeout=timeout) as resp:
                data = json.load(resp)
        except Exception:
            return ""
        for s in data.get("servers") or []:
            sv = s.get("server") or s
            if reg_name and sv.get("name") == reg_name:
                return sv["name"]
            if url and any(x.get("url") == url for x in sv.get("remotes") or []):
                return sv["name"]
            if pkg and any(x.get("identifier") == pkg for x in sv.get("packages") or []):
                return sv["name"]
            sv_repo = str((sv.get("repository") or {}).get("url") or "").rstrip("/").removesuffix(".git").lower()
            if repo and sv_repo and sv_repo == repo.removesuffix(".git"):
                return sv["name"]
    return ""


def evaluate(sub: dict[str, Any], root: Path, issue: int | None = None,
             check_registry: bool = True, index: dict[str, Any] | None = None) -> Result:
    r = build_manifest(sub, issue)
    if r.status != "ok":
        return r
    r.duplicates = find_duplicates(r, root, index)
    if r.duplicates:
        r.status = "duplicate"
        return r
    if check_registry and r.type == "mcp_server":
        name = registry_lookup(r)
        if name:
            r.status = "in_registry"
            r.notes.append(name)
    return r


# ---------------------------------------------------------------- reports

def comment_markdown(r: Result, issue: int | None = None) -> str:
    head = f"{BOT_MARKER}\n"
    if r.status == "invalid":
        items = "\n".join(f"- {e}" for e in r.errors)
        return (head + "Thanks for the submission. A few details are needed before it can be added:\n\n"
                f"{items}\n\nEdit the issue with the fixes and this check runs again automatically.")
    if r.status == "duplicate":
        items = "\n".join(f"- {d}" for d in r.duplicates)
        return (head + "Thanks for the submission. This entry already appears to be in the catalog:\n\n"
                f"{items}\n\nIf this is a different project, edit the issue with a different **Folder slug** "
                "and a description of how it differs. A maintainer can also add the `force-add` label.")
    if r.status == "in_registry":
        return (head + f"Thanks for the submission. This server is published in the official MCP Registry "
                f"as `{r.notes[0]}`. MatrixHub imports the registry automatically every week, so it does not "
                "need a separate catalog entry; updates published to the registry are picked up the same way.\n\n"
                "If it should still be added here, a maintainer can apply the `force-add` label.")
    rows = [("Type", r.type.replace("_", " ")), ("Folder", f"`{r.folder}/`"), ("Name", r.manifest.get("title", "")),
            ("Version", r.manifest.get("version", "")),
            ("Connection", r.manifest["mcp_registration"]["server"]["transport"].lower())]
    url = (r.manifest.get("remotes") or [{}])[0].get("url")
    if url:
        rows.append(("Remote URL", url))
    pkg = (r.manifest.get("packages") or [{}])[0]
    if pkg.get("identifier"):
        rows.append(("Package", f"{pkg['registryType']}: `{pkg['identifier']}`"))
    table = "\n".join(f"| {k} | {v} |" for k, v in rows)
    return (head + "Thanks! The submission passed the automatic checks and a pull request with the entry is "
            "linked below for maintainer review.\n\n| Field | Value |\n|---|---|\n" + table)


# ------------------------------------------------------------ submit link

REPO_URL = "https://github.com/agent-matrix/catalog"
FORM_FOR_TYPE = {"mcp_server": "add-server.yml", "agent": "add-agent.yml", "tool": "add-tool.yml"}
TITLE_FOR_TYPE = {"mcp_server": "Add server", "agent": "Add agent", "tool": "Add tool"}
LINK_MAX_CHARS = 7000          # GitHub answers 414 above its URL limit; stay well below


def submission_link(r: Result, sub: dict[str, Any]) -> str:
    """A pre-filled GitHub issue-form URL for this entry.

    Lets anyone submit from a chat assistant (ChatGPT, Gemini, Claude) with
    one click and no Git: the assistant builds the link, the person opens it,
    checks the form and presses "Create". The bot then runs the same checks
    as for a hand-filled form. Parameters are the form field ids (text
    fields only: GitHub does not document pre-filling dropdowns, and the bot
    infers the connection type from the URL or package anyway).
    """
    m = r.manifest
    pkg = (sub.get("package_obj") or {})
    package = str(sub.get("package") or "")
    if not package and pkg.get("identifier"):
        package = {"npm": "npx -y {i}", "pypi": "uvx {i}", "oci": "{i}"}.get(
            pkg.get("registryType", ""), "{i}").format(i=pkg["identifier"])
        if pkg.get("registryType") == "oci" and pkg.get("version"):
            package += f":{pkg['version']}"
    fields = {
        "title": f"{TITLE_FOR_TYPE[r.type]}: {m.get('title', '')}",
        "name": m.get("title", ""), "slug": r.slug, "version": m.get("version", ""),
        "summary": m.get("summary", ""), "description": m.get("description", ""),
        "remote_url": ((m.get("remotes") or [{}])[0]).get("url", ""), "package": package,
        "repository": (m.get("links") or {}).get("repository", ""),
        "homepage": (m.get("links") or {}).get("homepage", "") if m.get("homepage") != (m.get("links") or {}).get("repository") else "",
        "documentation": (m.get("links") or {}).get("documentation", ""),
        "registry_name": m.get("name", "") if "/" in str(m.get("name", "")) else "",
        "tags": ", ".join(m.get("tags") or []), "license": m.get("license", ""),
    }
    if m.get("authentication"):       # dropdown in the form; the bot reads this line instead
        fields["description"] = f"{fields['description']}\n\nAuthentication: {m['authentication']}"
    params = {"template": FORM_FOR_TYPE[r.type], **{k: v for k, v in fields.items() if v}}
    url = f"{REPO_URL}/issues/new?" + urllib.parse.urlencode(params, quote_via=urllib.parse.quote)
    if len(url) > LINK_MAX_CHARS:          # long descriptions: shorten, the form can be edited
        params["description"] = str(params.get("description", ""))[:800] + " …"
        url = f"{REPO_URL}/issues/new?" + urllib.parse.urlencode(params, quote_via=urllib.parse.quote)
    return url


# --------------------------------------------------------------------- cli

def _write(r: Result, out_root: Path) -> list[str]:
    written = []
    for rel, content in r.files().items():
        p = Path(out_root) / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
        written.append(rel)
    return written


def cmd_from_issue(a: argparse.Namespace) -> int:
    body = Path(a.body_file).read_text(encoding="utf-8")
    sub = submission_from_issue(body, a.title or "")
    r = evaluate(sub, Path(a.root), a.issue, check_registry=not a.no_registry)
    if a.force and r.status in {"duplicate", "in_registry"} and not r.errors:
        r.notes.append("force-add")
        r.status = "ok"
    result = {"status": r.status, "type": r.type, "slug": r.slug, "folder": r.folder,
              "errors": r.errors, "duplicates": r.duplicates, "notes": r.notes,
              "comment": comment_markdown(r, a.issue), "manifest": r.manifest}
    if a.out and r.status == "ok":
        result["written"] = _write(r, Path(a.out))
    if a.result:
        Path(a.result).write_text(json.dumps(result, indent=2, ensure_ascii=False))
    print(json.dumps({k: result[k] for k in ("status", "type", "folder", "errors", "duplicates", "notes")}, indent=2))
    return 0


def cmd_add(a: argparse.Namespace) -> int:
    sub = {"type": a.type, "name": a.name, "slug": a.slug or "", "version": a.version, "summary": a.summary,
           "description": a.description or "", "remote_url": a.remote_url or "", "transport": a.transport or "",
           "repository": a.repository or "", "homepage": a.homepage or "", "documentation": a.documentation or "",
           "registry_name": a.registry_name or "", "tags": a.tag or [], "license": a.license or "",
           "auth": a.auth or "", "package_obj": _parse_package(a.package or "", a.package_registry or "")}
    r = evaluate(sub, Path(a.root), None, check_registry=not a.no_registry)
    if a.force and r.status in {"duplicate", "in_registry"}:
        r.status = "ok"
    print(comment_markdown(r).replace(BOT_MARKER + "\n", ""))
    if r.status != "ok":
        return 1
    if a.write:
        for rel in _write(r, Path(a.root)):
            print(f"wrote {rel}")
    else:
        print("\n(dry run — add --write to create the files)\n")
        print(json.dumps(r.manifest, indent=2, ensure_ascii=False))
    return 0


def cmd_link(a: argparse.Namespace) -> int:
    sub = {"type": a.type, "name": a.name, "slug": a.slug or "", "version": a.version, "summary": a.summary,
           "description": a.description or "", "remote_url": a.remote_url or "", "transport": a.transport or "",
           "repository": a.repository or "", "homepage": a.homepage or "", "documentation": a.documentation or "",
           "registry_name": a.registry_name or "", "tags": a.tag or [], "license": a.license or "",
           "auth": a.auth or "", "package": a.package or "",
           "package_obj": _parse_package(a.package or "", a.package_registry or "")}
    r = evaluate(sub, Path(a.root), None, check_registry=not a.no_registry)
    if r.status != "ok" and not (a.force and r.status in {"duplicate", "in_registry"}):
        print(comment_markdown(r).replace(BOT_MARKER + "\n", ""))
        return 1
    print(submission_link(r, sub))
    return 0


def validate_manifest_file(path: Path) -> list[str]:
    """Checks for a community entry in a pull request."""
    errs = []
    try:
        m = json.loads(path.read_text(encoding="utf-8"))
    except Exception as e:
        return [f"{path}: not valid JSON ({e})"]
    parts = path.as_posix().split("/")
    if m.get("type") not in TYPES:
        errs.append(f"{path}: type must be one of {sorted(TYPES)}")
    elif len(parts) >= 3 and parts[-3] != TYPES[m["type"]]:
        errs.append(f"{path}: a {m['type']} belongs under {TYPES[m['type']]}/")
    for k in ("id", "name", "version"):
        if not isinstance(m.get(k), str) or not m[k].strip():
            errs.append(f"{path}: `{k}` is required")
    server = (m.get("mcp_registration") or {}).get("server") or {}
    t = str(server.get("transport") or "").lower()
    if t not in TRANSPORTS:
        errs.append(f"{path}: mcp_registration.server.transport must be STREAMABLE-HTTP, SSE or STDIO")
    for x in m.get("remotes") or []:
        if isinstance(x, dict) and (err := _https_public(str(x.get("url") or ""))):
            errs.append(f"{path}: remote URL {err}")
    if t in {"streamable-http", "sse"} and not (m.get("remotes") or server.get("url")):
        errs.append(f"{path}: a remote server needs remotes[].url")
    if t == "stdio" and not (m.get("packages") or m.get("artifacts") or (m.get("links") or {}).get("repository")):
        errs.append(f"{path}: a stdio server needs packages[] or a repository")
    idx = path.parent / "index.json"
    if idx.exists():
        try:
            if json.loads(idx.read_text()).get("manifests") != ["manifest.json"]:
                errs.append(f"{idx}: must be {{\"manifests\": [\"manifest.json\"]}}")
        except Exception:
            errs.append(f"{idx}: not valid JSON")
    return errs


def cmd_validate(a: argparse.Namespace) -> int:
    errs = [e for p in a.paths for e in validate_manifest_file(Path(p))]
    for e in errs:
        print(f"::error::{e}")
    print(f"validated {len(a.paths)} manifest(s), {len(errs)} problem(s)")
    return 1 if errs else 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sp = ap.add_subparsers(dest="cmd", required=True)

    f = sp.add_parser("from-issue", help="parse an issue body and (optionally) write the entry")
    f.add_argument("--body-file", required=True)
    f.add_argument("--title", default="")
    f.add_argument("--issue", type=int)
    f.add_argument("--root", default=".")
    f.add_argument("--out", help="write files under this directory when the entry is accepted")
    f.add_argument("--result", help="write the full JSON result here")
    f.add_argument("--force", action="store_true", help="accept duplicates / registry entries (force-add label)")
    f.add_argument("--no-registry", action="store_true")
    f.set_defaults(func=cmd_from_issue)

    d = sp.add_parser("add", help="create an entry from the command line")
    d.add_argument("--type", default="mcp_server", choices=sorted(TYPES))
    d.add_argument("--name", required=True)
    d.add_argument("--slug")
    d.add_argument("--version", default="0.1.0")
    d.add_argument("--summary", required=True)
    d.add_argument("--description")
    d.add_argument("--remote-url")
    d.add_argument("--transport", choices=sorted(TRANSPORTS))
    d.add_argument("--package", help="e.g. 'npx -y @scope/pkg', 'pypi: name', 'ghcr.io/org/image:tag'")
    d.add_argument("--package-registry", choices=sorted(PACKAGE_REGISTRIES))
    d.add_argument("--repository")
    d.add_argument("--homepage")
    d.add_argument("--documentation")
    d.add_argument("--registry-name")
    d.add_argument("--license")
    d.add_argument("--auth")
    d.add_argument("--tag", action="append")
    d.add_argument("--root", default=".")
    d.add_argument("--write", action="store_true")
    d.add_argument("--force", action="store_true")
    d.add_argument("--no-registry", action="store_true")
    d.set_defaults(func=cmd_add)

    k = sp.add_parser("link", parents=[], help="print a pre-filled GitHub submission link (no files written)")
    for action in d._actions:
        if action.dest in ("help", "write"):
            continue
        k._add_action(action)
    k.set_defaults(func=cmd_link)

    v = sp.add_parser("validate", help="validate community manifest files")
    v.add_argument("paths", nargs="+")
    v.set_defaults(func=cmd_validate)

    a = ap.parse_args(argv)
    return a.func(a)


if __name__ == "__main__":
    sys.exit(main())
