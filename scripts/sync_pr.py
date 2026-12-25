#!/usr/bin/env python3
"""Merge or quarantine the bot pull request of a catalog sync workflow.

Each sync source owns one stable branch (sync/registry, sync/context-forge).
The workflow regenerates the catalog from the current main, lets
peter-evans/create-pull-request refresh that branch's single pull request,
and then calls this helper.

  locate      Print number=, sha= of the open pull request for the revision
              this run generated. GitHub answers a pull request with tens of
              thousands of files with a server error although it creates it,
              so the workflow asks for the facts instead of trusting that
              answer. The branch head must be based on the checked-out main
              and hold this run's index.json (its shard checksums and
              timestamp make it unique); a missing pull request is created.

  merge       Squash-merge the revision this run generated, and only that
              revision. Every condition below must hold, otherwise nothing is
              merged and the pull request stays open for the next run or a
              human:
                * the pull request is open, targets main, comes from this
                  repository's stable branch and its head is the generated SHA;
                * main has not moved since the checkout the generator read;
                * the generated commit's only parent is that checkout.
              The merge call pins the SHA as well, so GitHub refuses it if
              the branch moves in between. The repository has auto-merge
              disabled and no required checks, so the workflow merges
              directly after its own validation instead of arming auto-merge.
              A skipped merge quarantines the pull request (below).

  quarantine  Used when a run produces no change or must not merge: turn
              off any auto-merge request on the open pull request of the
              stable branch and convert it to a draft, so an obsolete
              snapshot cannot be merged by accident. Nothing is closed.

The `gh` command is used for every GitHub call so the helper runs with the
token the workflow already exports as GH_TOKEN.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from typing import Callable, List, Optional

Runner = Callable[[List[str]], subprocess.CompletedProcess]


def _run(args: List[str]) -> subprocess.CompletedProcess:
    return subprocess.run(args, capture_output=True, text=True)


def _api(run: Runner, path: str, *extra: str) -> dict:
    res = run(["gh", "api", path, *extra])
    if res.returncode != 0:
        raise RuntimeError(f"gh api {path} failed: {res.stderr.strip()[:300]}")
    return json.loads(res.stdout or "{}")


def open_pr(run: Runner, repo: str, branch: str) -> Optional[dict]:
    owner = repo.split("/")[0]
    prs = _api(run, f"repos/{repo}/pulls?state=open&head={owner}:{branch}&per_page=5")
    return prs[0] if prs else None


def locate(run: Runner, *, repo: str, branch: str, base_sha: str, index_blob: str,
           title: str, attempts: int = 6, sleep: Callable[[float], None] = time.sleep) -> dict:
    """{'number', 'sha'} of the open pull request holding this run's revision."""
    sha = _api(run, f"repos/{repo}/git/ref/heads/{branch}")["object"]["sha"]
    parents = [p["sha"] for p in _api(run, f"repos/{repo}/git/commits/{sha}").get("parents", [])]
    blob = _api(run, f"repos/{repo}/contents/index.json?ref={sha}").get("sha")
    if parents != [base_sha] or blob != index_blob:
        raise RuntimeError(f"{branch} is at {sha}, which this run did not generate")
    for attempt in range(attempts):
        pr = open_pr(run, repo, branch)
        if pr and (pr.get("head") or {}).get("sha") == sha:
            return {"number": pr["number"], "sha": sha}
        if not pr and attempt == attempts // 2:
            # The answer may be a server error again; the next lookup decides.
            run(["gh", "api", "-X", "POST", f"repos/{repo}/pulls", "-f", f"title={title}",
                 "-f", f"head={branch}", "-f", "base=main"])
        sleep(10)
    raise RuntimeError(f"no open pull request for {branch} at {sha}")


def merge(run: Runner, *, repo: str, pr: int, sha: str, base_sha: str, branch: str,
          title: str, sleep: Callable[[float], None] = time.sleep) -> str:
    """Return 'merged' or 'skipped: <reason>'. Raise on unexpected API errors."""
    info = _api(run, f"repos/{repo}/pulls/{pr}")
    head = info.get("head") or {}
    checks = [
        (info.get("state") == "open", "pull request is not open"),
        ((info.get("base") or {}).get("ref") == "main", "base is not main"),
        (head.get("ref") == branch, f"head branch is not {branch}"),
        (((head.get("repo") or {}).get("full_name") or "").lower() == repo.lower(),
         "head is not in this repository"),
        (head.get("sha") == sha, "head moved after this run pushed it"),
    ]
    for ok, reason in checks:
        if not ok:
            return f"skipped: {reason}"
    main_sha = _api(run, f"repos/{repo}/git/ref/heads/main")["object"]["sha"]
    if main_sha != base_sha:
        return "skipped: main moved since the generator read it; the next run refreshes the PR"
    parents = [p["sha"] for p in _api(run, f"repos/{repo}/git/commits/{sha}").get("parents", [])]
    if parents != [base_sha]:
        return "skipped: generated commit is not based on the checked-out main"
    if info.get("draft"):
        res = run(["gh", "pr", "ready", str(pr), "--repo", repo])
        if res.returncode != 0:
            raise RuntimeError(f"could not mark #{pr} ready: {res.stderr.strip()[:300]}")
    res = run(["gh", "api", "-X", "PUT", f"repos/{repo}/pulls/{pr}/merge",
               "-f", "merge_method=squash", "-f", f"sha={sha}",
               "-f", f"commit_title={title} (#{pr})"])
    if res.returncode == 0:
        return "merged"
    # A large merge can time out on GitHub's side and still complete.
    for _ in range(9):
        now = _api(run, f"repos/{repo}/pulls/{pr}")
        if now.get("merged"):
            return "merged"
        sleep(10)
    raise RuntimeError(f"merge of #{pr} at {sha} refused: {res.stderr.strip()[:300]}")


def quarantine(run: Runner, *, repo: str, branch: str) -> str:
    pr = open_pr(run, repo, branch)
    if not pr:
        return "no open pull request"
    num = str(pr["number"])
    # Both calls are best effort: auto-merge is usually not armed, and a PR
    # that is already a draft cannot be converted again.
    run(["gh", "pr", "merge", num, "--repo", repo, "--disable-auto"])
    if not pr.get("draft"):
        res = run(["gh", "pr", "ready", num, "--repo", repo, "--undo"])
        if res.returncode != 0:
            return f"#{num}: auto-merge off; draft conversion failed: {res.stderr.strip()[:200]}"
    return f"#{num}: auto-merge off, draft"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    m = sub.add_parser("merge")
    m.add_argument("--repo", required=True)
    m.add_argument("--pr", type=int, required=True)
    m.add_argument("--sha", required=True)
    m.add_argument("--base-sha", required=True)
    m.add_argument("--branch", required=True)
    m.add_argument("--title", required=True)
    loc = sub.add_parser("locate")
    loc.add_argument("--repo", required=True)
    loc.add_argument("--branch", required=True)
    loc.add_argument("--base-sha", required=True)
    loc.add_argument("--index-blob", required=True)
    loc.add_argument("--title", required=True)
    q = sub.add_parser("quarantine")
    q.add_argument("--repo", required=True)
    q.add_argument("--branch", required=True)
    args = ap.parse_args(argv)
    if args.cmd == "locate":
        found = locate(_run, repo=args.repo, branch=args.branch, base_sha=args.base_sha,
                       index_blob=args.index_blob, title=args.title)
        print(f"number={found['number']}\nsha={found['sha']}")
        return 0
    if args.cmd == "merge":
        out = merge(_run, repo=args.repo, pr=args.pr, sha=args.sha, base_sha=args.base_sha,
                    branch=args.branch, title=args.title)
        if out.startswith("skipped"):
            # A stale revision must not stay mergeable until the next run.
            out += f"; {quarantine(_run, repo=args.repo, branch=args.branch)}"
    else:
        out = quarantine(_run, repo=args.repo, branch=args.branch)
    print(out)
    if out.startswith("skipped"):
        print(f"::warning::{out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
