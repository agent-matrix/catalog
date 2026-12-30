"""The v3 pipeline on a small fixture tree. No network and no Hugging Face."""
import json
import os
import shutil
import sys
from pathlib import Path

import pyarrow.parquet as pq
import pytest
import yaml

import catalog_index
import common as c
import export
import rebuild_state
import serve
import sources
import stores
import sync_incremental as sync
import verify

N = 12
WORKFLOWS = c.SCRIPTS.parent / ".github" / "workflows"


def server(i, version="1.0.0", seen="2026-12-18T10:00:00+00:00", status="active", server_name=None, **extra):
    name = server_name or f"io.github.a/s{i}"
    return {"type": "mcp_server", "id": f"mcp.io-github-a-s{i}.stdio.{i:010x}", "name": name,
            "version": version, "description": f"Sërver {i}", "links": {"repository": f"https://x.example/{i}"},
            "provenance": {"source": "mcp-registry", "server_name": name, "updated_at": "2026-12-01T00:00:00Z"},
            "lifecycle": {"status": status}, "harvest": {"last_seen_at": seen, "seen_in_latest_run": True}, **extra}


def tool(i, seen="2026-12-18T10:00:00+00:00"):
    return {"type": "tool", "id": f"tool.s{i}.{i:010x}", "name": f"io.github.a/s{i}", "version": "1.0.0",
            "summary": f"Tool {i}", "tags": ["search"], "harvest": {"last_seen_at": seen},
            "provenance": {"source": "promotion:tool-from-mcp", "server_name": f"io.github.a/s{i}",
                           "promoted_from": f"mcp.io-github-a-s{i}.stdio.{i:010x}"}}


IBM = {"type": "mcp_server", "id": "mcp.ibm-cf.x.sse.1", "name": "X", "version": "1.0.0", "status": "active",
       "_source": "mcp-context-forge", "_source_id": "x", "_source_synced_at": "2026-05-10T00:00:00+00:00"}
MINE = {"type": "agent", "id": "my-agent", "name": "Mine", "version": "0.1.0", "summary": "Reviewed"}


def registry_files(**kw):
    files = {f"servers/io-github-a/s{i}/manifest.json": server(i, **kw) for i in range(N)}
    files |= {f"tools/io-github-a/s{i}/manifest.json": tool(i, **kw) for i in range(3)}
    return files


def write_tree(root: Path, files: dict, status: dict | None = None) -> Path:
    """A catalog tree with its index, written the way the current syncs write it."""
    if root.exists():
        shutil.rmtree(root)
    items = []
    for path, m in files.items():
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        (root / path).write_text(json.dumps(m, indent=2, sort_keys=True) + "\n")
        st = (status or {}).get(path, "active")
        items.append({"id": m["id"], "type": m["type"], "name": m["name"], "version": m["version"],
                      "status": st, "manifest_path": path})
    active = [it for it in items if it["status"] == "active"]
    by_type = {t: n for t in c.TYPES if (n := sum(it["type"] == t for it in active))}
    catalog_index.save(root, {"items": items, "manifests": [it["manifest_path"] for it in active],
                              "counts": {"total_items": len(items), "active_manifests": len(active),
                                         "by_type": by_type}})
    return root


@pytest.fixture()
def tree(tmp_path):
    return write_tree(tmp_path / "tree", {
        **registry_files(), "servers/ibm-context-forge/x/manifest.json": IBM, "agents/mine/manifest.json": MINE})


@pytest.fixture()
def base(tree, tmp_path):
    assert export.main(["--root", str(tree), "--out", str(tmp_path / "base")]) == 0
    return tmp_path / "base"


class Recorder(stores.LocalStore):
    """Publishes into the same directory it reads from, like the real store."""
    fail_commit = fail_state = False

    def __init__(self, root):
        super().__init__(root)
        self.commits = []

    def commit(self, files, message, parent):
        if self.fail_commit:
            raise ConnectionError("commit refused")
        self.commits.append((sorted(files), message))
        return super().commit(files, message, parent)

    def put_bucket(self, files):
        if self.fail_state and c.STATE_PATH in files:
            raise ConnectionError("bucket unavailable")
        super().put_bucket(files)


def do_sync(store, tmp_path, files, **kw):
    """One registry sync; the other two sources are not listed and stay as published."""
    root = write_tree(tmp_path / "harvest", files, kw.pop("status", None))
    n = len(list(tmp_path.glob("work*")))
    work = tmp_path / f"work{n}"
    work.mkdir()
    return sync.run(store, store, {c.REGISTRY: sources.harvested(root)}, work, **kw)


def rows(base, type_="mcp_server"):
    return {r["id"]: r for s in c.SHARDS for r in c.read_parquet(base / "dataset" / c.shard_path(type_, s))}


def change_log(base, seq):
    return {(r["op"], r["id"]) for r in c.read_parquet(base / f"dataset/changes/{seq:06d}.parquet")}


def snapshot(base):
    return {p.relative_to(base): p.read_bytes() for p in base.rglob("*") if p.is_file()}


def problems(base):
    found, by_id, _ = verify.check_release(base / "dataset")
    state, meta = c.read_state(base / "bucket" / c.STATE_PATH)
    assert meta["release_sha256"] == c.file_sha256(base / "dataset/catalog.json")
    for i, r in by_id.items():
        assert {k: r[k] for k in state[i] if k != "shard"} == {k: v for k, v in state[i].items() if k != "shard"}
    assert set(state) == set(by_id)
    return found


# --- export ---------------------------------------------------------------

def test_export_round_trip(tree, base):
    assert verify.main(["--dataset", str(base / "dataset"), "--root", str(tree)]) == 0
    got = rows(base)
    source = json.loads((tree / "servers/io-github-a/s1/manifest.json").read_text())
    r = got[source["id"]]
    assert json.loads(r["manifest"]) == source
    assert r["manifest"] == json.dumps(source, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    assert r["content_hash"] == c.sha256(r["manifest"])
    assert (r["summary"], r["repo_url"], r["source"]) == ("Sërver 1", "https://x.example/1", "mcp-registry")
    assert got[IBM["id"]]["source"] == "mcp-context-forge"
    assert rows(base, "agent")["my-agent"]["source"] == "community"
    # a generated tool takes the date of the server it came from
    assert rows(base, "tool")[tool(1)["id"]]["updated_at"] == r["updated_at"] is not None
    assert problems(base) == []


def test_layout_is_sorted_compressed_and_complete(base):
    data = base / "dataset"
    assert len(list(data.glob("data/*/shard-?.parquet"))) == 48
    for p in data.glob("data/*/*.parquet"):
        meta = pq.read_metadata(p)
        if meta.num_rows:
            assert meta.row_group(0).column(0).compression == "ZSTD"
    assert "manifest" not in pq.read_schema(data / "index/tool.parquet").names


def test_verify_finds_damage_and_differences(tree, base):
    p = tree / "servers/io-github-a/s1/manifest.json"
    p.write_text(p.read_text().replace("1.0.0", "1.0.1"))
    assert verify.main(["--dataset", str(base / "dataset"), "--root", str(tree)]) == 1
    f = next(x for x in (base / "dataset/data/mcp_server").iterdir() if pq.read_metadata(x).num_rows)
    data = c.read_parquet(f)
    data[0]["manifest"] = data[0]["manifest"].replace("a", "b", 1)
    c.write_parquet(data, c.DATA_SCHEMA, f)
    found, _, _ = verify.check_release(base / "dataset")
    assert any("content_hash" in x for x in found) and any("checksum" in x for x in found)


def test_is_latest_is_the_highest_active_version(tmp_path):
    same = {"server_name": "io.github.a/one"}
    tree = write_tree(tmp_path / "t", {
        "servers/a/1/manifest.json": server(1, "1.9.0", **same), "servers/a/2/manifest.json": server(2, "1.10.0", **same),
        "servers/a/3/manifest.json": server(3, "1.10", **same), "servers/a/4/manifest.json": server(4, "2.0.0", **same),
        "servers/a/5/manifest.json": server(5, "1.10.0-rc.1", **same)},
        status={"servers/a/4/manifest.json": "disabled"})
    export.main(["--root", str(tree), "--out", str(tmp_path / "o")])
    latest = {r["version"] for r in rows(tmp_path / "o").values() if r["is_latest"]}
    assert latest == {"1.10.0", "1.10"}


# --- sync -----------------------------------------------------------------

def test_insert_update_and_delete(base, tmp_path):
    store = Recorder(base)
    files = registry_files(seen="2026-12-25T10:00:00+00:00")     # every run stamps every manifest
    files["servers/io-github-a/new/manifest.json"] = server(99)
    files["servers/io-github-a/s1/manifest.json"] = server(1, "2.0.0")
    del files["servers/io-github-a/s2/manifest.json"]
    before = rows(base)
    r = do_sync(store, tmp_path, files)
    assert (r["inserts"], r["updates"], r["touched"], r["deletes"], r["seq"]) == (1, 1, 0, 1, 1)
    assert change_log(base, 1) == {("insert", server(99)["id"]), ("update", server(1)["id"]), ("delete", server(2)["id"])}
    after = rows(base)
    assert json.loads(after[server(1)["id"]]["manifest"])["version"] == "2.0.0"
    assert server(2)["id"] not in after and server(99)["id"] in after
    assert after[server(3)["id"]] == before[server(3)["id"]]      # untouched, earlier stamp included
    assert len(store.commits) == 1 and store.commits[0][1] == "sync 1: +1 ~1 -1"
    assert problems(base) == []


def test_status_change_updates_the_row_but_keeps_the_manifest(base, tmp_path):
    path = "servers/io-github-a/s1/manifest.json"
    old = rows(base)[server(1)["id"]]
    r = do_sync(Recorder(base), tmp_path, registry_files(), status={path: "deprecated"})
    new = rows(base)[server(1)["id"]]
    assert (r["updates"], r["touched"]) == (0, 1)
    assert (new["status"], new["is_latest"], new["manifest"]) == ("deprecated", False, old["manifest"])
    assert problems(base) == []


def test_a_new_version_takes_is_latest_from_the_old_one(base, tmp_path):
    files = registry_files()
    files["servers/io-github-a/s1b/manifest.json"] = server(50, "1.1.0", server_name="io.github.a/s1")
    r = do_sync(Recorder(base), tmp_path, files)
    got = rows(base)
    assert (r["inserts"], r["touched"]) == (1, 1)
    assert not got[server(1)["id"]]["is_latest"] and got[server(50)["id"]]["is_latest"]
    assert problems(base) == []


def test_no_op_sync_makes_no_commit(base, tmp_path):
    store, before = Recorder(base), snapshot(base)
    r = do_sync(store, tmp_path, registry_files(seen="2026-12-25T10:00:00+00:00"))
    assert not r["committed"] and store.commits == []
    after = snapshot(base)
    assert {k: after[k] for k in before} == before
    assert not list(base.glob("dataset/changes/*"))


def test_deletion_threshold_aborts(base, tmp_path):
    store, before = Recorder(base), snapshot(base)
    few = dict(list(registry_files().items())[:N - 7])
    with pytest.raises(sync.Abort, match="would be deleted"):
        do_sync(store, tmp_path, few)
    assert store.commits == [] and snapshot(base) == before
    with pytest.raises(sync.Abort, match="empty"):
        do_sync(store, tmp_path, {}, max_delete_pct=100, min_deletes=1000)


def test_failed_publish_leaves_everything_untouched_and_can_be_repeated(base, tmp_path):
    store, before = Recorder(base), snapshot(base)
    store.fail_commit = True
    files = registry_files() | {"servers/io-github-a/new/manifest.json": server(99)}
    with pytest.raises(ConnectionError):
        do_sync(store, tmp_path, files)
    assert snapshot(base) == before
    store.fail_commit = False
    assert do_sync(store, tmp_path, files)["inserts"] == 1
    assert problems(base) == []


def test_lost_state_write_is_repaired_without_a_second_commit(base, tmp_path):
    store = Recorder(base)
    store.fail_state = True
    files = registry_files() | {"servers/io-github-a/new/manifest.json": server(99)}
    with pytest.raises(ConnectionError):
        do_sync(store, tmp_path, files)
    assert len(store.commits) == 1                                # published, but the state is stale
    store.fail_state = False
    assert not do_sync(store, tmp_path, files)["committed"] and len(store.commits) == 1
    (base / "bucket" / c.STATE_PATH).unlink()                     # lost altogether
    files["servers/io-github-a/new2/manifest.json"] = server(98)
    assert do_sync(store, tmp_path, files)["inserts"] == 1
    assert problems(base) == []


def test_unusable_manifests_are_quarantined_and_published_ones_kept(base, tmp_path):
    twin = {**server(4), "description": "the same id again"}
    root = write_tree(tmp_path / "harvest", registry_files() | {"servers/z/twin/manifest.json": twin})
    (root / "servers/io-github-a/s1/manifest.json").write_text("{broken")
    (root / "servers/io-github-a/s2/manifest.json").write_text('{"id": NaN}')
    (tmp_path / "w").mkdir()
    r = sync.run(Recorder(base), Recorder(base), {c.REGISTRY: sources.harvested(root)}, tmp_path / "w")
    assert (r["quarantined"], r["deletes"]) == (3, 0)
    assert {server(1)["id"], server(2)["id"], server(4)["id"]} <= set(rows(base))
    assert len(json.loads((base / "bucket/quarantine/latest.json").read_text())) == 3


def test_rebuilt_state_equals_the_written_one(base, tmp_path):
    do_sync(Recorder(base), tmp_path, registry_files() | {"servers/io-github-a/new/manifest.json": server(99)})
    assert rebuild_state.main(["--dataset", str(base / "dataset"), "--out", str(tmp_path / "s.parquet")]) == 0
    a, ma = c.read_state(tmp_path / "s.parquet")
    b, mb = c.read_state(base / "bucket" / c.STATE_PATH)
    assert a == b and (ma["seq"], ma["release_sha256"]) == (mb["seq"], mb["release_sha256"])


def test_dry_run_command_writes_only_to_out(base, tree, tmp_path, monkeypatch):
    def no_remote(*a, **k):
        raise AssertionError("a dry run with --base must not open Hugging Face")

    monkeypatch.setattr(sync, "HfStore", no_remote)
    before = snapshot(base)
    write_tree(tmp_path / "harvest", registry_files() | {"servers/io-github-a/new/manifest.json": server(99)})
    m = tree / "tools/fresh/manifest.json"
    m.parent.mkdir()
    m.write_text(json.dumps({**MINE, "type": "tool", "id": "fresh"}))
    assert sync.main(["--dry-run", "--base", str(base), "--out", str(tmp_path / "out"), "--root", str(tree),
                      "--harvest-dir", str(tmp_path / "harvest"), "--sources", "mcp-registry,community"]) == 0
    assert snapshot(base) == before
    assert {i for _, i in change_log(tmp_path / "out", 1)} == {server(99)["id"], "fresh"}
    assert problems(tmp_path / "out") == []
    assert IBM["id"] in rows(tmp_path / "out")


def test_the_mode_is_explicit_and_publishing_needs_the_token(monkeypatch, capsys):
    monkeypatch.delenv("HF_TOKEN", raising=False)
    for args in ([], ["--publish"], ["--dry-run"], ["--publish", "--dry-run"]):
        with pytest.raises(SystemExit):
            sync.main(args)
    monkeypatch.setenv("HF_TOKEN", "hf_secret_value")
    with pytest.raises(SystemExit):
        sync.main(["--publish", "--base", "x"])
    assert "hf_secret_value" not in "".join(capsys.readouterr())


def test_first_release_fills_an_empty_dataset_once(tree, base, tmp_path, monkeypatch, capsys):
    hub = Recorder(tmp_path / "hub")
    (tmp_path / "hub").mkdir()
    monkeypatch.setattr(sync, "HfStore", lambda *a: hub)
    monkeypatch.setenv("HF_TOKEN", "x")
    entries, _ = c.read_tree(tree)
    by = {n: [(p, s) for p, s in entries
              if c.source_of(json.loads((tree / p).read_text()), p) == n] for n in sync.SOURCES}
    listing = lambda n: sources.Listing(tree, by[n], {"listed_at": "now"})
    monkeypatch.setattr(sources, "mcp_registry", lambda *a: listing(c.REGISTRY))
    monkeypatch.setattr(sources, "context_forge", lambda *a: listing(c.CONTEXT_FORGE))
    monkeypatch.setattr(sources, "community", lambda *a: listing(c.COMMUNITY))

    assert sync.main(["--publish"]) == 1 and not hub.commits          # an ordinary sync has nothing to update
    assert "--first-release" in capsys.readouterr().out
    assert sync.main(["--publish", "--first-release"]) == 0
    assert [m for _, m in hub.commits] == ["sync 0: first release"]
    assert problems(hub.root) == []
    assert rows(hub.root) == rows(base)                               # the same as an export of the Git tree
    assert sync.main(["--publish", "--first-release"]) == 1 and len(hub.commits) == 1
    assert sync.main(["--publish"]) == 0 and len(hub.commits) == 1    # the next sync continues from it


def test_hugging_face_commit_is_single_and_pinned(tmp_path, monkeypatch):
    """The calls match the installed huggingface_hub, checked against its real signatures."""
    import inspect
    from huggingface_hub import HfApi
    calls = []
    for name in ("create_commit", "batch_bucket_files"):
        sig = inspect.signature(getattr(HfApi, name))

        def fake(self, *a, _n=name, _s=sig, **k):
            calls.append((_n, _s.bind(self, *a, **k).arguments))
            return type("Info", (), {"oid": "new"})()

        monkeypatch.setattr(HfApi, name, fake)
    f = tmp_path / "f"
    f.write_text("x")
    store = stores.HfStore("o/d", "o/b", tmp_path)
    assert store.commit({"a": f, "b": f}, "sync 1", "parent-sha") == "new"
    store.put_bucket({c.STATE_PATH: f})
    (n1, commit), (n2, bucket) = calls
    assert (n1, commit["parent_commit"], commit["repo_type"], len(commit["operations"])) == (
        "create_commit", "parent-sha", "dataset", 2)
    assert (n2, bucket["bucket_id"], bucket["add"]) == ("batch_bucket_files", "o/b", [(str(f), c.STATE_PATH)])


def test_harvester_output_is_read_with_raw_answers(tmp_path, monkeypatch):
    harvest = pytest.importorskip("mcp_ingest.registry.harvest")
    entry = {"server": {"name": "io.github.a/s", "version": "1.0.0", "description": "A long enough description here",
                        "remotes": [{"type": "sse", "url": "https://x.example/sse"}]},
             "_meta": {"io.modelcontextprotocol.registry/official": {"status": "active"}}}
    monkeypatch.setattr(harvest.RegistryClient, "iter_servers_latest", lambda self, **k: iter([entry]))
    got = sources.mcp_registry(tmp_path, "https://registry.example")
    assert got.cursor["registry_entries"] == 1 and got.entries
    assert (tmp_path / "raw/mcp-registry.jsonl.zst").stat().st_size
    assert harvest.RegistryClient.__name__ == "RegistryClient"


def test_a_server_the_harvester_cannot_process_is_kept_and_reported(base, tmp_path, monkeypatch, capsys):
    """The real harvester skips it and carries on. In the workflow this also guards the message it logs."""
    harvest = pytest.importorskip("mcp_ingest.registry.harvest")
    store, real = stores.LocalStore(base), harvest.normalize_registry_server
    broken = {f"io.github.b/s{i}" for i in range(2)}
    monkeypatch.setattr(harvest.RegistryClient, "iter_servers_latest", lambda self, **k: iter([
        {"server": {"name": f"io.github.b/s{i}", "version": "1.0.0", "description": "A long enough description here",
                    "remotes": [{"type": "sse", "url": f"https://x{i}.example/sse"}]},
         "_meta": {"io.modelcontextprotocol.registry/official": {"status": "active"}}} for i in range(count)]))

    def go(n):
        work = tmp_path / f"real{n}"
        work.mkdir()
        return sync.run(store, store, {c.REGISTRY: sources.mcp_registry(work, "https://registry.example")}, work,
                        max_delete_pct=100, min_deletes=100)

    count = 12
    first = go(1)
    assert first["skipped_servers"] == 0 and first["inserts"] >= 12

    def normalize(srv, url):
        if srv["server"]["name"] in broken:
            raise ValueError("cannot process")
        return real(srv, url)

    monkeypatch.setattr(harvest, "normalize_registry_server", normalize)
    count = 11                                  # s0 and s1 fail, s11 is really gone
    second = go(2)
    left = {r["source_id"] for r in rows(base).values()}
    assert second["skipped_servers"] == 2 and broken <= left and "io.github.b/s11" not in left
    assert "could not process io.github.b/s0" in capsys.readouterr().out
    assert problems(base) == []


# --- the bridge to programs that read the Git layout ----------------------

def test_a_program_reading_the_git_catalog_gets_the_same_from_a_release(tree, base, tmp_path, monkeypatch):
    reader = tmp_path / "reader.py"
    reader.write_text("""
import json, os, sys, urllib.error, urllib.request
get = lambda u: urllib.request.urlopen(u).read()
base = os.environ["CATALOG_RAW_BASE"]
idx = json.loads(get(os.environ["CATALOG_INDEX_URL"]))
out = {"items": idx["items"], "active": idx["manifests"], "source": os.environ["CATALOG_SOURCE"],
       "manifests": {it["manifest_path"]: json.loads(get(base + it["manifest_path"])) for it in idx["items"]}}
try:
    get(base + "servers/../../etc/passwd")
except urllib.error.HTTPError as e:
    out["other"] = e.code
json.dump(out, open(sys.argv[1], "w"))
sys.exit(7)
""")
    result = tmp_path / "seen.json"
    for name in ("CATALOG_SOURCE", "CATALOG_INDEX_URL", "CATALOG_RAW_BASE"):
        monkeypatch.delenv(name, raising=False)
    assert serve.main(["--dataset", str(base / "dataset"), "--", sys.executable, str(reader), str(result)]) == 7
    got = json.loads(result.read_text())
    entries, _ = c.read_tree(tree)
    assert {(i["manifest_path"], i["status"]) for i in got["items"]} == set(entries)
    assert got["active"] == sorted(p for p, s in entries if s == "active")
    assert got["manifests"] == {p: json.loads((tree / p).read_text()) for p, _ in entries}
    assert got["other"] == 404 and got["source"].endswith("/agent-matrix/catalog/main/index.json")


def test_a_damaged_release_starts_nothing(base, tmp_path, capsys):
    shard = next((base / "dataset/data/mcp_server").glob("*.parquet"))
    shard.write_bytes(shard.read_bytes()[:-1] + b"x")
    ran = tmp_path / "ran"
    assert serve.main(["--dataset", str(base / "dataset"), "--", "touch", str(ran)]) == 1
    assert not ran.exists() and "checksum mismatch" in capsys.readouterr().out


# --- workflow -------------------------------------------------------------

def test_workflow_is_safe():
    text = (WORKFLOWS / "catalog-v3-sync.yml").read_text()
    wf = yaml.safe_load(text)
    assert set(wf[True]) == {"schedule", "workflow_dispatch"}
    assert wf["concurrency"]["cancel-in-progress"] is False and wf["concurrency"]["group"]
    assert wf["permissions"] == {"contents": "read"}
    assert "pull_request_target" not in text
    job = wf["jobs"]["sync"]
    assert "refs/heads/main" in job["if"]
    uses = [s for s in job["steps"] if "HF_TOKEN" in json.dumps(s)]
    assert len(uses) == 1 and uses[0]["env"]["HF_TOKEN"] == "${{ secrets.HF_TOKEN }}"
    assert "${{" not in uses[0]["run"]


if __name__ == "__main__":
    raise SystemExit(pytest.main([os.path.dirname(__file__)]))
