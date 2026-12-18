# Geniffy integration

MEMORA uses the official REST interface from Python, and teammates use the official native MCP server. The Python SDK was absent in the development environment. Its published version was 0.8.0 during implementation. REST keeps the adapter aligned with the documented endpoints for structured sources, recall, correction, and review. [Python SDK](https://pypi.org/project/geniffy/) · [REST API](https://docs.geniffy.com/api)

| Workflow | Geniffy operation |
| --- | --- |
| Check the restricted key | GET /v1/me and a read bound to the configured space |
| Save engineering records | POST /v1/memories with labels and an external ID |
| Read engineering sources | GET /v1/sources and GET /v1/sources/{id}/text |
| Check learning | GET /v1/sources/{id}?wait=45 |
| Briefing, search, context | POST /v1/briefing, /v1/search, /v1/context |
| Check failed attempts and verified skills | POST /v1/skills/match and labelled search |
| Correct or forget a learned fact | PATCH or DELETE /v1/memories/{id} |
| Delete a structured source | DELETE /v1/sources/{id} |
| Read Review and activity | GET /v1/review and GET /v1/sessions |

## Native MCP clients

Each teammate sets their own restricted GENIFFY_API_KEY. Follow [the existing Codex setup](geniffy.md#connect-codex-to-native-mcp). For Claude Code, configure the native HTTP server with the bearer header using the official [Claude Code setup](https://docs.geniffy.com/mcp/claude-code). For OpenCode, configure the remote server at https://api.geniffy.com/mcp with OAuth disabled and `Authorization = Bearer {env:GENIFFY_API_KEY}` in its headers as shown in the [Buildathon guide](https://www.buildathon.studio1hq.com/rulebook#path-2). Load a scoped key before launching the agent.

Use an operator-owned credential through Geniffy's web UI for Review decisions. Open [Geniffy Review](https://geniffy.com/app/skills/review), select team_nova, and turn on **Approve before agents use them** if it is off. An empty queue is a valid response. The backend never substitutes a local approval status for Geniffy decisions. [Geniffy Review](https://docs.geniffy.com/recall/review)
