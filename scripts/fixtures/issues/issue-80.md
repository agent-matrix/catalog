### Folder slug

clawguard

### Server ID

clawguard

### Server Name

ClawGuard

### Version

0.6.0

### Transport

STDIO

### Repo (git)

https://github.com/ApatheticMioz/clawguard.git

### Ref (tag or commit SHA)

v0.6.0

### Summary

Zero-dependency MCP server that audits AI agent infrastructure on disk: harness configs, MCP server definitions, and SKILL.md skills against 24 rules mapped to 2026 incidents.

### Description

ClawGuard ships as a stdio MCP server (bin/clawguard-mcp.js, hand-rolled JSON-RPC, no SDK) exposing one tool: scan {path?}. It reads the configuration files agent harnesses already keep - Claude Code, Codex, Cursor, OpenCode, Cline, Gemini, Copilot, Aider, OpenClaw - plus MCP server definitions and SKILL.md skill files, and flags plaintext credentials, unpinned packages, curl-pipe-bash skills, hidden comment payloads, instruction overrides, wildcard permissions, auto-approved MCP servers, self-modifying skills, typosquatted skill names, and hidden instructions in agent-facing docs. It also audits git history and hashes MCP tool definitions to catch silent redefinition. Same code runs as a CLI, GitHub Action, and Docker image; no network calls, no telemetry. Listed on the official MCP registry (io.github.ApatheticMioz/clawguard) and on Glama with a quality score.
