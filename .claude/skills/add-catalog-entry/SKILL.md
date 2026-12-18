---
name: add-catalog-entry
description: Add an MCP server, agent or tool to the MatrixHub catalog as a community entry, from a name/URL/package the user gives or from a submission issue. Use when asked to "add", "list" or "publish" something in the catalog.
---

# Add a catalog entry

**Contributor without write access?** Don't write files: call the `submission_link` MCP tool and give the person the `submit_url` to open and press "Create". The steps below are for maintainers.

1. **Collect the facts**: type (mcp_server, agent or tool), name, version, one-sentence summary, and how clients connect, either a public `https` remote URL or a package (`npx -y …`, `uvx …`, `pypi: …`, `ghcr.io/…:tag`). Also get the repository, homepage and docs links if there are any. If the user gave an issue number, read the issue with `gh api repos/agent-matrix/catalog/issues/N --jq .body` and pass the text as `issue_body`, with `issue: N`.
2. **Dry run**: call the `check_submission` MCP tool. Act on its `status`:
   - `invalid`: tell the user exactly which fields are missing or wrong, then stop.
   - `duplicate`: show the existing entries, then stop. Only continue with `force: true` if the user confirms it really is a different project.
   - `in_registry`: explain that the weekly registry sync imports it and no entry is needed. Continue with `force: true` only if the user insists.
   - `ok`: show the manifest that would be written.
3. **Write**: after the user agrees, call `add_entry` with `write: true`.
4. **Check**: run `python3 scripts/submission.py validate <folder>/manifest.json` and `python -B -m unittest discover -s scripts`.
5. **Commit**: create a branch (`submission/<slug>`) and commit only the new folder, with the message `feat(catalog): add <folder>` (add `(#N)` when it came from an issue). Push and give the user the pull request link. Put `Closes #N` in the PR body for issue submissions. Never commit to `main`.

Don't install or run the submitted package or server. If a remote URL looks like an IP address, a tunnel (`trycloudflare.com`, `ngrok`) or a personal test host, point it out before writing.
