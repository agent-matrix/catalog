### Server Name
Wellness Project

### GitHub Repository
https://github.com/turnnoblindeye/wellness-project-mcp

### Website
https://wellnessproject.ai

### Description
Hosted MCP server connecting health, fitness, nutrition, sleep, recovery, body metrics, goals, labs, and wearable data to AI assistants.

### Transport
Streamable HTTP

### Endpoint
https://wellnessproject.ai/api/mcp

### Authentication
OAuth 2.1 with Dynamic Client Registration

### Official MCP Registry
`ai.wellnessproject/wellness-project` v1.2.1

### Category
Health / Fitness / Wellness

### Logo
https://wellnessproject.ai/images/brand/mcp-icon-512.png

The public repository is intentionally a docs/catalog repository for the hosted service and contains the generated public tool catalog, schemas, connection instructions, and canonical server metadata.

**Folder**: servers/wellness-project

manifest.json

```json
{
  "schema_version": 1,
  "type": "mcp_server",
  "id": "wellness-project",
  "name": "Wellness Project",
  "version": "1.2.1",
  "summary": "Hosted MCP server connecting health, fitness, nutrition, sleep, recovery, body metrics, goals, labs, and wearable data to AI assistants.",
  "description": "Wellness Project is a hosted Streamable HTTP MCP server at https://wellnessproject.ai/api/mcp, authenticated with OAuth 2.1 and Dynamic Client Registration. It is published in the Official MCP Registry as ai.wellnessproject/wellness-project. The public repository is the documentation and catalog for the hosted service, not a self-hosted backend.",
  "homepage": "https://wellnessproject.ai",
  "license": "MIT",
  "mcp_registration": {
    "prompts": [],
    "resources": [],
    "server": {
      "name": "wellness-project",
      "description": "Hosted health and fitness MCP server.",
      "transport": "SSE",
      "url": "https://wellnessproject.ai/api/mcp",
      "associated_tools": [],
      "associated_resources": [],
      "associated_prompts": []
    },
    "tool": {
      "id": "wellness-project-tool",
      "name": "Wellness Project",
      "description": "Hosted health and fitness MCP server.",
      "integration_type": "MCP",
      "url": "https://wellnessproject.ai/api/mcp",
      "input_schema": {
        "type": "object",
        "properties": {}
      }
    }
  }
}
```
