---
name: triage-submissions
description: Review open catalog submission issues in agent-matrix/catalog one by one: classify each as ready, needs info, duplicate or already in the official MCP Registry, and propose the reply and next action. Use when asked to go through, triage or clean up catalog issues.
---

# Triage submission issues

1. **List open issues** (not pull requests):
   `gh api "repos/agent-matrix/catalog/issues?state=open&per_page=100" --jq '.[] | select(.pull_request|not) | "#\(.number) \(.title)"'`
2. **Check each issue**: fetch its body and title, then call the `check_submission` MCP tool with `issue_body`, `title` and `issue`. Also read the issue comments (`.../issues/N/comments`), since submitters often add corrections there.
3. **Report**: give the user one table with columns Issue | Status | Folder | Reason | Proposed action:
   - `ok`: open a PR (use the add-catalog-entry skill), or re-run the bot from the Actions tab: "Issue → PR (catalog submission)" → Run workflow with the issue number.
   - `invalid`: the reply lists the missing fields; the issue stays open.
   - `duplicate`: reply with the existing entry and propose closing.
   - `in_registry`: reply that the weekly registry sync imports it and propose closing.
   - Flag anything that needs human judgement: financial or trading automation, buyer or sales funnels presented as tools, no public source and no registry entry, or unreachable endpoints.
4. **Act only with approval**: post comments or close issues only after the user approves each one or the whole list. Use the `issue_comment` text from `check_submission` as the starting point, and end every comment with the Claude Code footer your instructions require.
