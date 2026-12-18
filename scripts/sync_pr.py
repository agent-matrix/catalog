#!/usr/bin/env python3
"""Merge or quarantine the bot pull request of a catalog sync workflow.

Each sync source owns one stable branch (sync/registry, sync/context-forge).
The workflow regenerates the catalog from the current main, lets
peter-evans/create-pull-request refresh that branch's single pull request,
and then calls this helper.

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


def merge(run: Runner, *, repo: str, pr: int, sha: str, base_sha: str, branch: str,
          title: str) -> str:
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
    parents = [p["sha"] for p in _api(run, f"repos/{repo}/commits/{sha}").get("parents", [])]
    if parents != [base_sha]:
        return "skipped: generated commit is not based on the checked-out main"
    if info.get("draft"):
        res = run(["gh", "pr", "ready", str(pr), "--repo", repo])
        if res.returncode != 0:
            raise RuntimeError(f"could not mark #{pr} ready: {res.stderr.strip()[:300]}")
    res = run(["gh", "api", "-X", "PUT", f"repos/{repo}/pulls/{pr}/merge",
               "-f", "merge_method=squash", "-f", f"sha={sha}",
               "-f", f"commit_title={title} (#{pr})"])
    if res.returncode != 0:
        raise RuntimeError(f"merge of #{pr} at {sha} refused: {res.stderr.strip()[:300]}")
    return "merged"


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
    q = sub.add_parser("quarantine")
    q.add_argument("--repo", required=True)
    q.add_argument("--branch", required=True)
    args = ap.parse_args(argv)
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
