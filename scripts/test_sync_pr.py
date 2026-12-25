"""Merge and quarantine decisions of sync_pr.py against a fake `gh`."""
import json
import subprocess
import unittest
from unittest import mock

import sync_pr

REPO = "agent-matrix/catalog"
BRANCH = "sync/registry"
BASE, SHA, BLOB = "b" * 40, "c" * 40, "a" * 40


class FakeGh:
    def __init__(self, *, pr=None, main=BASE, parents=(BASE,), open_prs=None, fail=(),
                 blob=BLOB, merged_after=None, created=None):
        self.pr = {"number": 7, "state": "open", "draft": False, "base": {"ref": "main"},
                   "head": {"ref": BRANCH, "sha": SHA, "repo": {"full_name": REPO}}}
        self.pr.update(pr or {})
        self.main, self.parents = main, list(parents)
        self.open_prs = [self.pr] if open_prs is None else open_prs
        self.fail, self.calls = set(fail), []
        self.blob, self.merged_after, self.created = blob, merged_after, created

    def __call__(self, args):
        self.calls.append(args)
        key = " ".join(args)
        out, code = "{}", 0
        if "POST" in args and self.created:
            self.open_prs = [self.created]      # created, whatever the answer says
        if any(f in key for f in self.fail):
            code = 1
        elif args[:2] == ["gh", "api"] and "-X" not in args:
            path = args[2]
            if path.startswith(f"repos/{REPO}/pulls?"):
                out = json.dumps(self.open_prs)
            elif path == f"repos/{REPO}/git/ref/heads/{BRANCH}":
                out = json.dumps({"object": {"sha": SHA}})
            elif path == f"repos/{REPO}/contents/index.json?ref={SHA}":
                out = json.dumps({"sha": self.blob})
            elif path == f"repos/{REPO}/pulls/7":
                if self.merged_after is not None and any("PUT" in c for c in self.calls):
                    self.merged_after -= 1
                    self.pr["merged"] = self.merged_after < 0
                out = json.dumps(self.pr)
            elif path == f"repos/{REPO}/git/ref/heads/main":
                out = json.dumps({"object": {"sha": self.main}})
            elif path == f"repos/{REPO}/git/commits/{SHA}":
                out = json.dumps({"parents": [{"sha": p} for p in self.parents]})
        return subprocess.CompletedProcess(args, code, out, "refused" if code else "")

    def merged(self):
        return any("-X" in c and c[-1].startswith("commit_title") for c in self.calls)

    def ran(self, *words):
        return any(all(w in c for w in words) for c in self.calls)


def merge(gh):
    return sync_pr.merge(gh, repo=REPO, pr=7, sha=SHA, base_sha=BASE, branch=BRANCH, title="t",
                         sleep=lambda s: None)


def locate(gh):
    return sync_pr.locate(gh, repo=REPO, branch=BRANCH, base_sha=BASE, index_blob=BLOB, title="t",
                          sleep=lambda s: None)


class LocateTests(unittest.TestCase):
    """What the workflow does after GitHub answered the creation with a server error."""

    def test_finds_the_pull_request_that_was_created_anyway(self):
        gh = FakeGh()
        self.assertEqual(locate(gh), {"number": 7, "sha": SHA})
        self.assertFalse(gh.ran("POST"))

    def test_creates_a_missing_pull_request_even_if_that_also_errors(self):
        pr = FakeGh().pr
        gh = FakeGh(open_prs=[], created=pr, fail={"-X POST"})
        self.assertEqual(locate(gh)["number"], 7)

    def test_gives_up_when_there_is_no_pull_request(self):
        with self.assertRaisesRegex(RuntimeError, "no open pull request"):
            locate(FakeGh(open_prs=[]))

    def test_never_accepts_a_revision_of_an_earlier_run(self):
        for gh in (FakeGh(blob="d" * 40), FakeGh(parents=("f" * 40,))):
            with self.assertRaisesRegex(RuntimeError, "did not generate"):
                locate(gh)


class MergeTests(unittest.TestCase):
    def test_merges_only_the_pinned_sha(self):
        gh = FakeGh()
        self.assertEqual(merge(gh), "merged")
        put = next(c for c in gh.calls if "-X" in c)
        self.assertIn(f"sha={SHA}", put)
        self.assertIn("merge_method=squash", put)

    def test_stale_or_foreign_revisions_are_not_merged(self):
        cases = {
            "head moved": FakeGh(pr={"head": {"ref": BRANCH, "sha": "d" * 40, "repo": {"full_name": REPO}}}),
            "main moved": FakeGh(main="e" * 40),
            "not based on": FakeGh(parents=("f" * 40,)),
            "head branch": FakeGh(pr={"head": {"ref": "add-server/x", "sha": SHA, "repo": {"full_name": REPO}}}),
            "this repository": FakeGh(pr={"head": {"ref": BRANCH, "sha": SHA, "repo": {"full_name": "fork/catalog"}}}),
            "not open": FakeGh(pr={"state": "closed"}),
            "base is not main": FakeGh(pr={"base": {"ref": "dev"}}),
        }
        for reason, gh in cases.items():
            with self.subTest(reason):
                self.assertIn(reason, merge(gh))
                self.assertFalse(gh.merged())

    def test_draft_from_an_earlier_quarantine_is_readied_then_merged(self):
        gh = FakeGh(pr={"draft": True})
        self.assertEqual(merge(gh), "merged")
        self.assertTrue(gh.ran("ready", "7"))

    def test_merge_that_timed_out_but_completed_counts(self):
        self.assertEqual(merge(FakeGh(fail={"-X PUT"}, merged_after=3)), "merged")

    def test_refused_merge_fails_the_job(self):
        with self.assertRaises(RuntimeError):
            merge(FakeGh(fail={"-X PUT"}))

    def test_skipped_merge_quarantines(self):
        gh = FakeGh(main="e" * 40)
        with mock.patch.object(sync_pr, "_run", gh):
            sync_pr.main(["merge", "--repo", REPO, "--pr", "7", "--sha", SHA, "--base-sha", BASE,
                          "--branch", BRANCH, "--title", "t"])
        self.assertFalse(gh.merged())
        self.assertTrue(gh.ran("--disable-auto"))
        self.assertTrue(gh.ran("ready", "--undo"))


class QuarantineTests(unittest.TestCase):
    def test_obsolete_pr_is_disarmed_and_drafted_not_closed(self):
        gh = FakeGh()
        self.assertEqual(sync_pr.quarantine(gh, repo=REPO, branch=BRANCH), "#7: auto-merge off, draft")
        self.assertTrue(gh.ran("--disable-auto"))
        self.assertFalse(any("close" in c or "-X" in c for c in gh.calls))

    def test_disable_auto_error_is_tolerated(self):
        gh = FakeGh(fail={"--disable-auto"})
        self.assertIn("draft", sync_pr.quarantine(gh, repo=REPO, branch=BRANCH))

    def test_no_open_pr(self):
        self.assertEqual(sync_pr.quarantine(FakeGh(open_prs=[]), repo=REPO, branch=BRANCH),
                         "no open pull request")

    def test_existing_draft_is_left_as_draft(self):
        gh = FakeGh(pr={"draft": True})
        sync_pr.quarantine(gh, repo=REPO, branch=BRANCH)
        self.assertFalse(gh.ran("--undo"))
