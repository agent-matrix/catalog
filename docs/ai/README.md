# Add to MatrixHub from your AI assistant

You can add an MCP server, agent or tool to [MatrixHub](https://www.matrixhub.io) straight from a chat, without Git. The assistant builds a **pre-filled GitHub submission link**: you open it, check the form and press **Create**. The catalog bot validates the submission and opens a pull request that a maintainer reviews. Nothing is published without that review.

**Already in the [official MCP Registry](https://registry.modelcontextprotocol.io)?** Then you don't need any of this, because MatrixHub imports the registry automatically every week.

## ChatGPT, Gemini or Claude in the browser (no install)

**One click:** [**Open in ChatGPT**](https://chatgpt.com/?q=Help%20me%20add%20my%20project%20to%20the%20MatrixHub%20catalog%20%28github.com%2Fagent-matrix%2Fcatalog%29.%20Ask%20me%2C%20one%20question%20at%20a%20time%2C%20only%20for%20what%20is%20missing%3A%20type%20%28MCP%20server%2C%20agent%20or%20tool%29%2C%20name%2C%20version%2C%20a%20one-sentence%20factual%20summary%2C%20and%20either%20a%20public%20https%20remote%20URL%20or%20a%20package%20%28npx%20-y%20%40scope%2Fpkg%2C%20uvx%20pkg%2C%20pypi%3A%20pkg%2C%20ghcr.io%2Forg%2Fimage%3Atag%29.%20Optional%3A%20repository%2C%20homepage%2C%20docs%2C%20authentication%2C%20tags%2C%20license.%20Reject%20http%2C%20IP%20addresses%2C%20localhost%2C%20tunnels%20and%20URLs%20with%20passwords.%20If%20it%20is%20already%20in%20the%20official%20MCP%20Registry%2C%20tell%20me%20no%20submission%20is%20needed.%20Then%20build%20this%20link%2C%20URL-encoding%20every%20value%20and%20leaving%20out%20empty%20ones%3A%20https%3A%2F%2Fgithub.com%2Fagent-matrix%2Fcatalog%2Fissues%2Fnew%3Ftemplate%3DFORM%26title%3DTITLE%26name%3D%26version%3D%26summary%3D%26description%3D%26remote_url%3D%26package%3D%26repository%3D%26homepage%3D%26documentation%3D%26tags%3D%26license%3D%20where%20FORM%20is%20add-server.yml%2C%20add-agent.yml%20or%20add-tool.yml%20and%20TITLE%20is%20%22Add%20server%3A%20NAME%22%20%28or%20agent%2Ftool%29.%20Show%20me%20a%20short%20summary%20and%20the%20link%2C%20and%20tell%20me%20to%20open%20it%20and%20press%20Create.) · [**Open in Claude**](https://claude.ai/new?q=Help%20me%20add%20my%20project%20to%20the%20MatrixHub%20catalog%20%28github.com%2Fagent-matrix%2Fcatalog%29.%20Ask%20me%2C%20one%20question%20at%20a%20time%2C%20only%20for%20what%20is%20missing%3A%20type%20%28MCP%20server%2C%20agent%20or%20tool%29%2C%20name%2C%20version%2C%20a%20one-sentence%20factual%20summary%2C%20and%20either%20a%20public%20https%20remote%20URL%20or%20a%20package%20%28npx%20-y%20%40scope%2Fpkg%2C%20uvx%20pkg%2C%20pypi%3A%20pkg%2C%20ghcr.io%2Forg%2Fimage%3Atag%29.%20Optional%3A%20repository%2C%20homepage%2C%20docs%2C%20authentication%2C%20tags%2C%20license.%20Reject%20http%2C%20IP%20addresses%2C%20localhost%2C%20tunnels%20and%20URLs%20with%20passwords.%20If%20it%20is%20already%20in%20the%20official%20MCP%20Registry%2C%20tell%20me%20no%20submission%20is%20needed.%20Then%20build%20this%20link%2C%20URL-encoding%20every%20value%20and%20leaving%20out%20empty%20ones%3A%20https%3A%2F%2Fgithub.com%2Fagent-matrix%2Fcatalog%2Fissues%2Fnew%3Ftemplate%3DFORM%26title%3DTITLE%26name%3D%26version%3D%26summary%3D%26description%3D%26remote_url%3D%26package%3D%26repository%3D%26homepage%3D%26documentation%3D%26tags%3D%26license%3D%20where%20FORM%20is%20add-server.yml%2C%20add-agent.yml%20or%20add-tool.yml%20and%20TITLE%20is%20%22Add%20server%3A%20NAME%22%20%28or%20agent%2Ftool%29.%20Show%20me%20a%20short%20summary%20and%20the%20link%2C%20and%20tell%20me%20to%20open%20it%20and%20press%20Create.). Both open a chat that already contains a short version of the prompt ([`link-prompt.txt`](link-prompt.txt)). Gemini has no such link: open [Gemini](https://gemini.google.com/app) and paste the prompt below.

**Or paste the full prompt:**

1. Start a new chat. For a reusable assistant, paste the prompt below into a **Custom GPT** (ChatGPT), a **Gem** (Gemini) or a **Project** (Claude) as its instructions.
2. Paste this prompt:

````text
You help people add an MCP server, AI agent or tool to the MatrixHub catalog (github.com/agent-matrix/catalog). You never submit anything yourself: you produce one link that the person opens and confirms.

1. Ask, one short question at a time, only for what is missing:
   - type: MCP server, agent or tool
   - name
   - version (default 0.1.0)
   - one-sentence summary: factual, at most 240 characters, no marketing
   - how clients connect: EITHER a public https remote URL (Streamable HTTP, or SSE if it ends in /sse), OR a package to run locally (npx -y @scope/package, uvx package, pypi: package, or ghcr.io/org/image:tag)
   - optional: source repository, homepage, documentation (https links), authentication (None, API key, OAuth, Account required), official MCP Registry name, tags, license

2. Refuse politely and explain if the remote URL is not https, is an IP address, localhost, an internal host or a temporary tunnel (ngrok, trycloudflare), or contains a username or password.

3. If the person says it is already published in the official MCP Registry (registry.modelcontextprotocol.io), tell them no submission is needed: MatrixHub imports the registry automatically every week. Stop there.

4. Build the link exactly like this, URL-encoding every value (spaces become %20, "/" becomes %2F, ":" becomes %3A, "@" becomes %40, "," becomes %2C):

   https://github.com/agent-matrix/catalog/issues/new?template=<FORM>&title=<TITLE>&name=<NAME>&version=<VERSION>&summary=<SUMMARY>&description=<DESCRIPTION>&remote_url=<URL>&package=<PACKAGE>&repository=<REPO>&homepage=<HOMEPAGE>&documentation=<DOCS>&registry_name=<REGISTRY_NAME>&tags=<TAGS>&license=<LICENSE>

   - FORM: add-server.yml (MCP server), add-agent.yml (agent) or add-tool.yml (tool)
   - TITLE: "Add server: <name>", "Add agent: <name>" or "Add tool: <name>"
   - DESCRIPTION: the summary, plus a few factual sentences if the person gave more. If authentication is not None, end it with a new line (%0A%0A) and "Authentication: <value>".
   - Leave out every parameter that has no value. Never invent links, versions or package names.

5. Reply with: a short table of what will be submitted, then the link, then: "Open the link, check the form and press Create. A bot validates it within a minute and opens a pull request that a maintainer reviews. If something is missing, the bot comments on the issue, and you can edit it."
````

3. Tell it about your project, for example *"Add my MCP server, it's at https://mcp.acme-weather.example/mcp and gives weather forecasts"*, and answer its questions.
4. Open the link it gives you and press **Create**.

## Claude Code, Gemini CLI or OpenAI Codex (in a clone of this repository)

```bash
git clone https://github.com/agent-matrix/catalog && cd catalog
claude    # or: gemini   or: codex
```

Each tool picks up the same instructions and catalog tools automatically:

| Assistant | Instructions | Catalog tools (MCP) |
|---|---|---|
| Claude Code | `CLAUDE.md` (imports `AGENTS.md`) | `.mcp.json`. Approve the `matrixhub-catalog` server when asked. |
| Gemini CLI | `GEMINI.md` (imports `AGENTS.md`) | `.gemini/settings.json`. Check with `/mcp`. |
| OpenAI Codex | `AGENTS.md` | `.codex/config.toml`, loaded once you trust the project |

Then just ask, for example:

- "Add my MCP server https://mcp.acme-weather.example/mcp, it gives forecasts and alerts." The assistant calls `submission_link` and gives you the link.
- "Is Acme Notes already in the catalog?" (`search_catalog`)
- Maintainers: "Add tools/acme-pdf-tables from issue #123 and open a PR." (`check_submission`, then `add_entry`)

Without an AI assistant, the same thing works from the shell:

```bash
python3 scripts/submission.py link --type mcp_server --name "Acme Weather" \
  --summary "Forecasts, alerts and historical weather for any city." \
  --remote-url https://mcp.acme-weather.example/mcp
```

## Examples

These links were generated by `scripts/submission.py link`. The projects are fictional, so these are examples only; don't submit them.

**1. Hosted MCP server (remote URL)**: "Add Acme Weather, version 1.0.0, a hosted MCP server at https://mcp.acme-weather.example/mcp with forecasts, alerts and historical weather; docs at https://acme-weather.example/docs/mcp."

<https://github.com/agent-matrix/catalog/issues/new?template=add-server.yml&title=Add%20server%3A%20Acme%20Weather&name=Acme%20Weather&slug=acme-weather&version=1.0.0&summary=Forecasts%2C%20alerts%20and%20historical%20weather%20for%20any%20city.&description=Forecasts%2C%20alerts%20and%20historical%20weather%20for%20any%20city.&remote_url=https%3A%2F%2Fmcp.acme-weather.example%2Fmcp&documentation=https%3A%2F%2Facme-weather.example%2Fdocs%2Fmcp&tags=weather>

**2. Local MCP server (npm package)**: "Add Acme Notes 0.4.2, run with `npx -y @acme/notes-mcp`, source on github.com/acme/notes-mcp, MIT."

<https://github.com/agent-matrix/catalog/issues/new?template=add-server.yml&title=Add%20server%3A%20Acme%20Notes&name=Acme%20Notes&slug=acme-notes&version=0.4.2&summary=Create%2C%20search%20and%20tag%20Markdown%20notes%20stored%20on%20your%20computer.&description=Create%2C%20search%20and%20tag%20Markdown%20notes%20stored%20on%20your%20computer.&package=npx%20-y%20%40acme%2Fnotes-mcp&repository=https%3A%2F%2Fgithub.com%2Facme%2Fnotes-mcp&license=MIT>

**3. Agent with OAuth**: "Submit our Acme Research Agent 2.1.0, endpoint https://agent.acme.example/mcp, it researches topics and writes cited summaries, needs OAuth."

<https://github.com/agent-matrix/catalog/issues/new?template=add-agent.yml&title=Add%20agent%3A%20Acme%20Research%20Agent&name=Acme%20Research%20Agent&slug=acme-research-agent&version=2.1.0&summary=Researches%20a%20topic%20on%20the%20web%20and%20writes%20a%20cited%20summary.&description=Researches%20a%20topic%20on%20the%20web%20and%20writes%20a%20cited%20summary.%0A%0AAuthentication%3A%20OAuth&remote_url=https%3A%2F%2Fagent.acme.example%2Fmcp>

**4. Tool (Python package)**: "Add the Acme Receipt Tables tool 0.3.0, `uvx acme-receipt-tables`, extracts line items from receipt PDFs as CSV."

<https://github.com/agent-matrix/catalog/issues/new?template=add-tool.yml&title=Add%20tool%3A%20Acme%20Receipt%20Tables&name=Acme%20Receipt%20Tables&slug=acme-receipt-tables&version=0.3.0&summary=Extracts%20line%20items%20from%20receipt%20PDFs%20as%20CSV.&description=Extracts%20line%20items%20from%20receipt%20PDFs%20as%20CSV.&package=uvx%20acme-receipt-tables&repository=https%3A%2F%2Fgithub.com%2Facme%2Freceipt-tables>

## What the bot checks

- **Required:** name, version, one-sentence summary, and a public `https` remote URL or a package.
- **Not allowed:** IP addresses, `localhost`, internal hosts, tunnels or credentials in URLs.
- **Duplicates:** not already in the catalog, and not in the official MCP Registry (which is imported automatically).

If something is missing, the bot comments on your issue with exactly what to fix. Edit the issue and it checks again.
