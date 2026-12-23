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
  `Ruslan Magana Vsevolodovna <51296249+ruslanmv@users.noreply.github.com>`
  as both author and committer. Set it before committing:
  `git config user.name "Ruslan Magana Vsevolodovna"` and
  `git config user.email "51296249+ruslanmv@users.noreply.github.com"`.
- Including Claude is **not allowed**: no `Claude` author or committer, no
  `Co-Authored-By: Claude …` or `Claude-Session:` trailers, and no
  "Generated with Claude Code" (or similar) lines in commit messages or
  pull request titles and descriptions.
