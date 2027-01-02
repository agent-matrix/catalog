#!/usr/bin/env python3
"""Read the opt-in maintenance collection. Never edit, install or run catalog entries."""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

import catalog_index

KEY = ("publisher", "product_id", "version", "transport", "artifact_digest")
ENTRY = set(KEY) | {
    "manifest_path", "manifest_digest", "permission", "permission_ref", "license_review_ref",
    "support_scope", "fixture_id", "expires_at", "maintainer",
}
DIGEST = r"sha256:[0-9a-f]{64}"
SLUG = r"[A-Za-z0-9][A-Za-z0-9_.-]{0,99}"
PATH = rf"servers/{SLUG}/(?:{SLUG}/)?manifest\.json"
WATCHLIST = "curation/maintained.v1.json"


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def _unique(pairs):
    result = {}
    for key, value in pairs:
        require(key not in result, "duplicate JSON field")
        result[key] = value
    return result


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=_unique)


def instant(value):
    require(isinstance(value, str) and re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", value),
            "expected a UTC timestamp ending in Z")
    return datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)


def manifest_digest(manifest):
    """Match scripts/v3/common.stable_hash without importing its columnar storage stack."""
    data = {k: v for k, v in manifest.items() if k != "_source_synced_at"}
    if isinstance(data.get("harvest"), dict):
        data["harvest"] = {k: v for k, v in data["harvest"].items() if k != "last_seen_at"}
    text = json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
    return "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest()


def release_key(row):
    require(all(isinstance(row.get(k), str) for k in KEY), "invalid release key")
    require(re.fullmatch(r"[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+", row["publisher"])
            and re.fullmatch(SLUG, row["product_id"]), "invalid namespace or product")
    require(re.fullmatch(r"\d+(?:\.\d+)+(?:[-+][A-Za-z0-9._+-]+)?", row["version"]),
            "exact version required")
    require(row["transport"] in {"stdio", "sse", "streamable-http"}, "unsupported transport")
    require(re.fullmatch(DIGEST, row["artifact_digest"]), "invalid artifact digest")
    return tuple(row[k] for k in KEY)


def _validate(entry):
    require(isinstance(entry, dict) and set(entry) == ENTRY, "missing or unknown enrollment field")
    require(all(isinstance(v, str) for v in entry.values()), "invalid enrollment value")
    key = release_key(entry)
    require(re.fullmatch(PATH, entry["manifest_path"]) and re.fullmatch(DIGEST, entry["manifest_digest"]),
            "expected a pinned server manifest")
    require(entry["permission"] in {"granted", "paused", "withdrawn"}
            and re.fullmatch("consent:" + SLUG, entry["permission_ref"]), "permission required")
    require(re.fullmatch("approved:" + SLUG, entry["license_review_ref"]), "license review required")
    require(entry["support_scope"] == "read-only-health", "unsupported scope")
    require(re.fullmatch(SLUG + "@" + DIGEST, entry["fixture_id"]), "pin a fixture by digest")
    require(re.fullmatch(SLUG + "(?:/" + SLUG + ")?", entry["maintainer"]), "maintainer required")
    return key, instant(entry["expires_at"])


def _transport(value):
    return {"streamablehttp": "streamable-http"}.get(str(value).lower(), str(value).lower())


def _check_artifact(manifest, row, entry):
    # A stable manifest hash identifies metadata. It cannot certify package bytes.
    pins = [source["artifact_digest"] for source in (manifest, row) if "artifact_digest" in source]
    packages = manifest.get("packages", [])
    require(isinstance(packages, list), "invalid packages")
    for package in packages:
        require(isinstance(package, dict), "invalid package")
        if "fileSha256" in package:
            require(package.get("version") == entry["version"], "package version mismatch")
            pins.append("sha256:" + str(package["fileSha256"]))
    require(pins and all(pin == entry["artifact_digest"] for pin in pins),
            "missing or conflicting artifact digest")


def _resolve(root, entry, rows, active):
    path = entry["manifest_path"]
    require(path in active and len(rows[path]) == 1, "inactive, missing or ambiguous release")
    row = rows[path][0]
    require(row.get("status") == "active" and row.get("type") == "mcp_server", "inactive server")
    target = root / path
    require(not any(p.is_symlink() for p in (target, *target.parents)) and target.is_file(),
            "missing or linked manifest")
    manifest = read_json(target)
    require(isinstance(manifest, dict) and manifest_digest(manifest) == entry["manifest_digest"],
            "manifest changed")
    require(all(isinstance(row.get(k), str) and row[k].strip() and row[k] == manifest.get(k)
                for k in ("id", "type", "version", "name"))
            and row["version"] == entry["version"], "release identity mismatch")
    provenance = manifest.get("provenance", {})
    require(isinstance(provenance, dict) and (provenance.get("server_name") or manifest.get("name"))
            == entry["publisher"] + "/" + entry["product_id"], "publisher or product mismatch")
    lifecycle = manifest.get("lifecycle", {})
    require(isinstance(lifecycle, dict) and lifecycle.get("status", "active") == "active",
            "inactive manifest")
    registration = manifest.get("mcp_registration", {})
    server = registration.get("server", {}) if isinstance(registration, dict) else {}
    require(isinstance(server, dict) and _transport(row.get("transport")) == entry["transport"]
            == _transport(server.get("transport", manifest.get("transport"))), "transport mismatch")
    _check_artifact(manifest, row, entry)


def _select(eligible, demand, now):
    """Use only supplied, current aggregate observations. At most one release per product."""
    if demand is None:
        return []
    require(isinstance(demand, dict) and set(demand) == {"observed_at", "expires_at", "rows"}
            and isinstance(demand["rows"], list), "invalid demand snapshot")
    require(instant(demand["observed_at"]) <= now < instant(demand["expires_at"]),
            "demand snapshot outside its validity window")
    ranked = {}
    for row in demand["rows"]:
        require(isinstance(row, dict) and set(row) == set(KEY) | {"requests", "coverage_gap", "cost_mxu"},
                "expected aggregate demand only")
        key = release_key(row)
        require(key not in ranked, "duplicate demand")
        require(type(row["requests"]) is int and row["requests"] >= 0
                and type(row["coverage_gap"]) is bool
                and type(row["cost_mxu"]) is int and row["cost_mxu"] >= 0, "invalid demand measures")
        ranked[key] = (-row["requests"], not row["coverage_gap"], row["cost_mxu"], key)
    chosen = {}
    for key in sorted(eligible.keys() & ranked.keys(), key=ranked.get):
        if ranked[key][0] < 0:
            chosen.setdefault(key[:2], dict(zip(KEY, key)))
        if len(chosen) == 5:
            break
    return list(chosen.values())


def export(root, *, now=None, demand=None):
    """Return one complete snapshot. Consumers replace the previous eligible set."""
    root = Path(root).resolve()
    now = now or datetime.now(timezone.utc)
    require(now.utcoffset() is not None, "timezone required")
    doc = read_json(root / WATCHLIST)
    require(isinstance(doc, dict) and set(doc) == {"schema_version", "entries"}
            and type(doc["schema_version"]) is int and doc["schema_version"] == 1
            and isinstance(doc["entries"], list), "invalid collection")
    seen, entries, paths = set(), [], set()
    for i, entry in enumerate(doc["entries"]):
        key, expires = _validate(entry)
        require(key[:-1] not in seen and entry["manifest_path"] not in paths, "duplicate enrollment")
        seen.add(key[:-1])
        paths.add(entry["manifest_path"])
        if entry["permission"] == "granted" and now < expires:
            entries.append((i, key, entry))

    # Only resolve enrolled paths. Catalog index loading also checks shard checksums.
    rows = {path: [] for path in paths}
    require((root / "index.json").is_file(), "catalog index is missing")
    index = catalog_index.load(root)
    require(isinstance(index, dict) and isinstance(index.get("items"), list)
            and isinstance(index.get("manifests"), list)
            and all(isinstance(p, str) for p in index["manifests"]), "invalid catalog index")
    active = set(index["manifests"])
    for row in index["items"]:
        require(isinstance(row, dict) and isinstance(row.get("manifest_path"), str), "invalid index row")
        if row["manifest_path"] in rows:
            rows[row["manifest_path"]].append(row)

    eligible, rejected = {}, []
    public_fields = (*KEY, "fixture_id", "manifest_path", "manifest_digest", "support_scope", "expires_at")
    for i, key, entry in entries:
        try:
            _resolve(root, entry, rows, active)
        except (ValueError, OSError):
            # Never forward a manifest, raw exception or path to public consumers.
            rejected.append({"entry": i, "reason": "unresolved release"})
            continue
        eligible[key] = {k: entry[k] for k in public_fields}
    selected = _select(eligible, demand, now)
    return {
        "schema_version": 1,
        "observed_at": now.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "eligible": [eligible[k] for k in sorted(eligible)],
        "selected": selected,
        "demand_expires_at": demand["expires_at"] if demand else None,
        "rejected": rejected,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["check", "export"])
    parser.add_argument("--root", type=Path, default=Path("."))
    parser.add_argument("--demand", type=Path, help="trusted, aggregate-only JSON snapshot")
    args = parser.parse_args(argv)
    try:
        result = export(args.root, demand=read_json(args.demand) if args.demand else None)
    except (ValueError, OSError) as exc:
        print(f"Cannot load maintenance collection. {exc}", file=sys.stderr)
        return 2
    if args.command == "check":
        print(f"{len(result['eligible'])} eligible, {len(result['rejected'])} unresolved")
        return int(bool(result["rejected"]))
    print(json.dumps(result, sort_keys=True, allow_nan=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
