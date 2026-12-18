**Folder**: servers/runningcompass

RunningCompass is a first-party hosted MCP server for finding public running events and retrieving race details. The public repository contains client configurations and setup instructions. The hosted server implementation is not published as open source.

Homepage: https://www.runningcompass.com/

### manifest.json

```json
{
  "schema_version": 1,
  "type": "mcp_server",
  "id": "runningcompass",
  "name": "com.runningcompass.mcp/runningcompass",
  "title": "RunningCompass",
  "version": "1.0.0",
  "summary": "Find running events and retrieve public race details.",
  "description": "Search public running events with search_events and retrieve race details with get_event. No account or API key is required. The hosted server implementation is not published as open source.",
  "homepage": "https://www.runningcompass.com/",
  "source_url": "https://mcp.runningcompass.com/",
  "lifecycle": {
    "status": "active"
  },
  "links": {
    "homepage": "https://www.runningcompass.com/",
    "documentation": "https://mcp.runningcompass.com/",
    "repository": "https://github.com/blogmojo/runningcompass-connectors"
  },
  "mcp_registration": {
    "server": {
      "name": "RunningCompass",
      "description": "Find running events and retrieve public race details.",
      "transport": "STREAMABLE-HTTP",
      "url": "https://mcp.runningcompass.com/mcp",
      "associated_tools": [],
      "associated_resources": [],
      "associated_prompts": []
    }
  },
  "remotes": [
    {
      "type": "streamable-http",
      "url": "https://mcp.runningcompass.com/mcp"
    }
  ],
  "tags": [
    "running",
    "sports",
    "events"
  ]
}
```

### index.json

```json
{
  "manifests": [
    "manifest.json"
  ]
}
```

