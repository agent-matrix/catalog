<p align="center">
  <img src="https://raw.githubusercontent.com/agent-matrix/.github/main/profile/logo.png" alt="Agent-Matrix Logo" width="200">
</p>

<h1 align="center">
  Agent-Matrix Catalog
</h1>

<p align="center">
  <a href="https://www.matrixhub.io"><img src="https://img.shields.io/badge/Browse-matrixhub.io-00e887" alt="Browse on matrixhub.io"></a>
  <a href="https://github.com/agent-matrix/catalog/issues/new/choose"><img src="https://img.shields.io/badge/Submit-server%20%7C%20agent%20%7C%20tool-blue" alt="Submit an entry"></a>
  <a href="https://github.com/ruslanmv/agent-generator"><img src="https://img.shields.io/badge/Powered%20by-agent--generator-brightgreen" alt="Powered by agent-generator"></a>
  <a href="https://www.apache.org/licenses/LICENSE-2.0"><img src="https://img.shields.io/badge/License-Apache%202.0-blue" alt="License: Apache 2.0"></a>
</p>

## Overview

The **Agent-Matrix Catalog** is the public, versioned catalog behind [MatrixHub](https://www.matrixhub.io): MCP servers, AI agents and tools, each described by a `manifest.json`.

- 🔗 **Catalog index (main branch):** [`index.json`](https://raw.githubusercontent.com/agent-matrix/catalog/main/index.json)
- 🌐 **Browse the catalog:** [www.matrixhub.io](https://www.matrixhub.io)
- ➕ **Add an entry:** [open a submission form](https://github.com/agent-matrix/catalog/issues/new/choose). No fork or Git needed.

Entries come from three sources:

1. **The [official MCP Registry](https://registry.modelcontextprotocol.io)**, imported every week. If your server is published there, it reaches MatrixHub automatically, including new versions.
2. **[IBM mcp-context-forge](https://github.com/IBM/mcp-context-forge)**, imported every week.
3. **Community submissions** through the forms below, reviewed by a maintainer.

## Repository layout

```
.
├─ index.json                  # Index header: counts, timestamps and the list of shards
├─ index/
│  └─ <type>-<0-f>.json        # Index rows (sharded to stay under GitHub's 100 MB file limit)
├─ servers/  agents/  tools/
│  ├─ <slug>/                  # Community entries (one level deep)
│  │  ├─ manifest.json
│  │  └─ index.json            # {"manifests": ["manifest.json"]}
│  └─ <group>/<variant>/       # Registry entries (generated, never edited by hand)
│     └─ manifest.json
└─ scripts/                    # Sync, submission and index tooling
```

## How the index works

`index.json` is a small header. The rows (one per manifest, with its `manifest_path` relative to the repository root) live in the shard files it lists, each with a sha256 checksum:

```bash
curl -s https://raw.githubusercontent.com/agent-matrix/catalog/main/index.json | jq '.counts, .shards[0]'
```

```json
{
  "format": "matrixhub-catalog-index/2",
  "counts": { "active_manifests": 174337, "by_type": { "agent": 2073, "mcp_server": 86733, "tool": 85531 } },
  "shards": [
    { "path": "index/agent-0.json", "type": "agent", "items": 122, "manifests": 122, "sha256": "75057e3cdaf8…" }
  ]
}
```

Each shard holds `items` (id, name, type, version, status and `manifest_path`) and `manifests` (the active paths). A manifest's URL is `https://raw.githubusercontent.com/agent-matrix/catalog/main/<manifest_path>`. In Python, `scripts/catalog_index.py` loads the whole index in either format:

```python
import catalog_index                      # from scripts/
idx = catalog_index.load(".")             # {"items": [...], "manifests": [...], "counts": {...}}
```

The numbers above are from the catalog as of December 2026; the live `index.json` always has the current ones.

## How to create a new server

Start from our ready-to-use template: [agent-matrix/mcp-template](https://github.com/agent-matrix/mcp-template).

## How to add your server, agent or tool (the easy way) ✨

Fill out a form and a bot does the rest:

| What are you adding? | Form |
|---|---|
| An MCP server | [**Add an MCP server**](https://github.com/agent-matrix/catalog/issues/new?template=add-server.yml) |
| An AI agent | [**Add an agent**](https://github.com/agent-matrix/catalog/issues/new?template=add-agent.yml) |
| A tool | [**Add a tool**](https://github.com/agent-matrix/catalog/issues/new?template=add-tool.yml) |

Have these ready:

- a **name**, a **version** and a one-sentence **summary**;
- **how clients connect**, either a public `https` **remote URL** (Streamable HTTP or SSE) or a **package** to run locally (`npx -y @scope/package`, `uvx package`, `pypi: package` or `ghcr.io/org/image:tag`);
- optionally your **source repository**, **homepage**, **documentation**, **authentication** (none, API key, OAuth) and **tags**.

**Already in the official MCP Registry?** Then you don't need the form, because the weekly import picks it up.

### Or ask your AI assistant 🤖

Click one button. The assistant asks you a few questions and gives you a ready-filled submission link.

[**Open in ChatGPT**](https://chatgpt.com/?q=Help%20me%20add%20my%20project%20to%20the%20MatrixHub%20catalog%20%28github.com%2Fagent-matrix%2Fcatalog%29.%20Ask%20me%2C%20one%20question%20at%20a%20time%2C%20only%20for%20what%20is%20missing%3A%20type%20%28MCP%20server%2C%20agent%20or%20tool%29%2C%20name%2C%20version%2C%20a%20one-sentence%20factual%20summary%2C%20and%20either%20a%20public%20https%20remote%20URL%20or%20a%20package%20%28npx%20-y%20%40scope%2Fpkg%2C%20uvx%20pkg%2C%20pypi%3A%20pkg%2C%20ghcr.io%2Forg%2Fimage%3Atag%29.%20Optional%3A%20repository%2C%20homepage%2C%20docs%2C%20authentication%2C%20tags%2C%20license.%20Reject%20http%2C%20IP%20addresses%2C%20localhost%2C%20tunnels%20and%20URLs%20with%20passwords.%20If%20it%20is%20already%20in%20the%20official%20MCP%20Registry%2C%20tell%20me%20no%20submission%20is%20needed.%20Then%20build%20this%20link%2C%20URL-encoding%20every%20value%20and%20leaving%20out%20empty%20ones%3A%20https%3A%2F%2Fgithub.com%2Fagent-matrix%2Fcatalog%2Fissues%2Fnew%3Ftemplate%3DFORM%26title%3DTITLE%26name%3D%26version%3D%26summary%3D%26description%3D%26remote_url%3D%26package%3D%26repository%3D%26homepage%3D%26documentation%3D%26tags%3D%26license%3D%20where%20FORM%20is%20add-server.yml%2C%20add-agent.yml%20or%20add-tool.yml%20and%20TITLE%20is%20%22Add%20server%3A%20NAME%22%20%28or%20agent%2Ftool%29.%20Show%20me%20a%20short%20summary%20and%20the%20link%2C%20and%20tell%20me%20to%20open%20it%20and%20press%20Create.) · [**Open in Claude**](https://claude.ai/new?q=Help%20me%20add%20my%20project%20to%20the%20MatrixHub%20catalog%20%28github.com%2Fagent-matrix%2Fcatalog%29.%20Ask%20me%2C%20one%20question%20at%20a%20time%2C%20only%20for%20what%20is%20missing%3A%20type%20%28MCP%20server%2C%20agent%20or%20tool%29%2C%20name%2C%20version%2C%20a%20one-sentence%20factual%20summary%2C%20and%20either%20a%20public%20https%20remote%20URL%20or%20a%20package%20%28npx%20-y%20%40scope%2Fpkg%2C%20uvx%20pkg%2C%20pypi%3A%20pkg%2C%20ghcr.io%2Forg%2Fimage%3Atag%29.%20Optional%3A%20repository%2C%20homepage%2C%20docs%2C%20authentication%2C%20tags%2C%20license.%20Reject%20http%2C%20IP%20addresses%2C%20localhost%2C%20tunnels%20and%20URLs%20with%20passwords.%20If%20it%20is%20already%20in%20the%20official%20MCP%20Registry%2C%20tell%20me%20no%20submission%20is%20needed.%20Then%20build%20this%20link%2C%20URL-encoding%20every%20value%20and%20leaving%20out%20empty%20ones%3A%20https%3A%2F%2Fgithub.com%2Fagent-matrix%2Fcatalog%2Fissues%2Fnew%3Ftemplate%3DFORM%26title%3DTITLE%26name%3D%26version%3D%26summary%3D%26description%3D%26remote_url%3D%26package%3D%26repository%3D%26homepage%3D%26documentation%3D%26tags%3D%26license%3D%20where%20FORM%20is%20add-server.yml%2C%20add-agent.yml%20or%20add-tool.yml%20and%20TITLE%20is%20%22Add%20server%3A%20NAME%22%20%28or%20agent%2Ftool%29.%20Show%20me%20a%20short%20summary%20and%20the%20link%2C%20and%20tell%20me%20to%20open%20it%20and%20press%20Create.) · [**Open Gemini**](https://gemini.google.com/app) and paste [this prompt](docs/ai/chat-prompt.txt)

These buttons rely on links the assistants don't officially document, so if one stops working, copy [the prompt](docs/ai/chat-prompt.txt) into any assistant. More options are in the [AI assistant guide](docs/ai/README.md).

## Advanced: submit a pull request yourself

1. Fork and clone this repository, then create a branch: `git checkout -b submission/<your-slug>`.
2. Generate and validate the entry with the same tool the bot uses:

   ```bash
   # dry run first, then add --write
   python3 scripts/submission.py add --type mcp_server --name "My Server" \
     --summary "One sentence about what it does." \
     --remote-url https://example.com/mcp --repository https://github.com/you/my-server
   python3 scripts/submission.py validate servers/my-server/manifest.json
   ```

   Use `--type agent` or `--type tool` to write to `agents/` or `tools/`, and `--package "npx -y @scope/package"` for a local server.
3. Commit only your new folder, push, and open a pull request.

Working with an AI coding assistant? [`AGENTS.md`](AGENTS.md) holds the instructions every assistant follows, and the `matrixhub-catalog` MCP server is preconfigured for Claude Code (`.mcp.json`), Gemini CLI (`.gemini/settings.json`) and OpenAI Codex (`.codex/config.toml`).

## Generate manifests with `mcp-ingest`

The [mcp-ingest](https://github.com/agent-matrix/mcp_ingest) SDK and CLI ([PyPI](https://pypi.org/project/mcp-ingest/)) produce consistent manifests from a server's source:

```bash
pip install mcp-ingest
mcp-ingest pack ./path/to/server --out ./dist   # writes manifest.json + index.json
```

## Credits

* **Lead developer:** *Ruslan Magana Vsevolodovna* — [ruslanmv.com](https://ruslanmv.com)
* The **[Model Context Protocol](https://modelcontextprotocol.io)** community, for the protocol and reference servers.
* Maintainers and contributors across the [Agent-Matrix](https://github.com/agent-matrix) ecosystem.

Powered by [`agent-generator`](https://github.com/ruslanmv/agent-generator) and [`mcp-ingest`](https://github.com/agent-matrix/mcp_ingest).

---

## License

This catalog is released under the [Apache License 2.0](https://www.apache.org/licenses/LICENSE-2.0).
