"""Guard the sync workflow invariants that cannot run outside GitHub Actions."""
from pathlib import Path
import unittest

import yaml

WF = Path(__file__).resolve().parents[1] / ".github" / "workflows"


def load(name):
    return yaml.safe_load((WF / name).read_text())


def steps(name):
    return {s.get("name"): s for s in load(name)["jobs"]["sync"]["steps"]}


class SyncWorkflowTests(unittest.TestCase):
    def test_sources_share_one_lock_and_one_branch_each(self):
        branches = set()
        for name in ("sync.yml", "addons.yml"):
            wf = load(name)
            self.assertEqual(wf["concurrency"]["group"], "catalog-index-write")
            self.assertFalse(wf["concurrency"]["cancel-in-progress"])
            env = wf["jobs"]["sync"]["env"]
            self.assertNotIn("${{", env["SYNC_BRANCH"])
            pr = steps(name)["Create or refresh catalog pull request"]
            self.assertEqual(pr["with"]["branch"], "${{ env.SYNC_BRANCH }}")
            self.assertEqual(pr["with"]["base"], "main")
            branches.add(env["SYNC_BRANCH"])
        self.assertEqual(branches, {"sync/registry", "sync/context-forge"})

    def test_merge_is_pinned_and_checks_freshness(self):
        for name in ("sync.yml", "addons.yml"):
            text = (WF / name).read_text()
            self.assertNotIn("--auto", text)
            s = steps(name)
            self.assertIn("BASE_SHA=$(git rev-parse HEAD)", s[next(k for k in s if k.startswith("Snapshot"))]["run"])
            merge = s["Merge the validated revision"]
            self.assertIn("sync_pr.py merge", merge["run"])
            for flag in ("--sha", "--base-sha", "--branch"):
                self.assertIn(flag, merge["run"])
            self.assertIn("github.ref == 'refs/heads/main'", merge["if"])
            self.assertIn("steps.located.outputs.sha", merge["env"]["SHA"])
            # A server error while creating the pull request must not stop the run.
            create = s["Create or refresh catalog pull request"]
            self.assertTrue(create["continue-on-error"])
            find = s["Find the pull request of this run"]
            self.assertIn("steps.catalog_pr.outcome == 'failure'", find["if"])
            self.assertIn("sync_pr.py locate", find["run"])
            self.assertEqual(find["shell"], "bash")   # pipefail for the tee
            self.assertIn("git hash-object index.json", s["Check for changes"]["run"])
            order = list(s)
            self.assertLess(order.index("Create or refresh catalog pull request"),
                            order.index("Find the pull request of this run"))
            self.assertLess(order.index("Find the pull request of this run"),
                            order.index("Merge the validated revision"))
            q = s["Quarantine an obsolete sync pull request"]
            self.assertIn("has_changes == 'false'", q["if"])
            self.assertIn("sync_pr.py quarantine", q["run"])

    def test_scheduled_registry_runs_open_prs_and_partial_harvests_never_publish(self):
        env = load("sync.yml")["jobs"]["sync"]["env"]
        self.assertTrue(env["FORCE_PR"].startswith("${{ github.event_name == 'schedule' ||"))
        self.assertIn("limit_servers", env["PUBLISH"])
        on = load("sync.yml")[True]  # PyYAML reads the `on` key as True
        self.assertTrue(on["workflow_dispatch"]["inputs"]["force_pull_request"]["default"])
        self.assertIn("PUBLISH", steps("sync.yml")["Check for changes"]["run"])

    def test_registry_rebuild_restores_ibm_and_community_rows(self):
        run = steps("sync.yml")["Retain IBM and community entries across registry rebuilds"]["run"]
        self.assertIn("preserve_addons", run)
        self.assertIn("include_community", run)

    def test_ibm_auto_merge_requires_a_clean_scheduled_run(self):
        cond = steps("addons.yml")["Merge the validated revision"]["if"]
        for part in ("schedule", "skipped_collisions == '0'", "removed == '0'"):
            self.assertIn(part, cond)

    def test_db_is_notified_after_merges(self):
        for name in ("sync.yml", "addons.yml"):
            step = steps(name)["Ask matrixhub-db to ingest the merged catalog"]
            self.assertIn("steps.merge.outputs.result == 'merged'", step["if"])
            self.assertIn("catalog-updated", step["run"])
        on = load("notify-db.yml")[True]
        self.assertEqual(on["push"]["paths"], ["index.json"])


class SubmissionWorkflowTests(unittest.TestCase):
    def test_issue_text_never_reaches_shell_or_script_source(self):
        text = (WF / "add-server-from-issue.yml").read_text()
        for expr in ("github.event.issue.body", "github.event.issue.title", "inputs.issue_number }}'"):
            self.assertNotIn("${{ " + expr, text.replace("${{ inputs.issue_number }}\n", ""))
        steps = {s["name"]: s for s in load("add-server-from-issue.yml")["jobs"]["submission"]["steps"]}
        for name, step in steps.items():
            for field in (step.get("run") or "", (step.get("with") or {}).get("script") or ""):
                self.assertNotIn("github.event.issue", field, name)

    def test_never_merges_and_validates_with_the_shared_script(self):
        text = (WF / "add-server-from-issue.yml").read_text()
        self.assertNotIn("pulls.merge", text)
        self.assertIn("scripts/submission.py from-issue", text)
        self.assertIn("scripts/submission.py validate", (WF / "validate-manifest.yml").read_text())

