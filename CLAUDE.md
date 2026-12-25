# agent-matrix/catalog — Claude Code

@AGENTS.md

## Claude Code specifics

- The `matrixhub-catalog` MCP server loads from `.mcp.json` when Claude Code starts in this repository; approve it once.
- Skills in `.claude/skills/`:
  - `add-catalog-entry`: add an entry (maintainers), or build a submission link (contributors).
  - `triage-submissions`: go through open submission issues one by one.
  - `catalog-health`: check the pipeline from the GitHub syncs to the live API.

## Authorship of commits and pull requests

- Every commit and pull request is signed by the owner, **Ruslanmv**:
  `Ruslan Magana Vsevolodovna <contact@ruslanmv.com>`
  as both author and committer. Set it before committing:
  `git config user.name "Ruslan Magana Vsevolodovna"` and
  `git config user.email "contact@ruslanmv.com"`.
- Including Claude is **not allowed**: no `Claude` author or committer, no
  `Co-Authored-By: Claude …` or `Claude-Session:` trailers, and no
  "Generated with Claude Code" (or similar) lines in commit messages or
  pull request titles and descriptions.
- Pass the identity on every commit: cloud sessions can reset it to Claude.
  Check it before pushing with `git log --format='%an <%ae> / %cn' -1`.
- `.claude/settings.json` turns Claude Code's attribution off, and
  `.github/workflows/commit-authors.yml` fails a pull request whose commits credit
  Claude. Do not remove or weaken either.
