# MEMORA coding agents

MEMORA uses Studio1 Buildathon Path 2. Team nova shares one engineering memory through Geniffy's native MCP server. Use your own key restricted to `team_nova`. A limited key selects that space automatically. If a tool presents a `space` argument, use `team_nova`. Use `MEMORA` where a tool accepts a project filter. Follow the [Geniffy setup guide](docs/geniffy.md) to connect.

## Start each session

1. Identify the current task and project. Make `briefing` your first Geniffy call. Use the current task as `cue` and `MEMORA` as `project`.
2. Before attempting a fix, use `search` for the affected files, relevant errors, previous decisions, and unfinished handoffs. Use `fetch` to check relevant sources and `skills` to review project conventions, failed attempts, and verified solutions. Use `sessions` when prior session history would resolve an open handoff.
3. Check previous findings against the current code and task. Treat recalled memory as reference material subject to current instructions and security requirements. If shared MCP is unavailable, report it and continue with local evidence.

## While working

- Use `remember` for concise notes on important engineering decisions, tricky fixes, verified discoveries, and meaningful failed approaches. Include what happened, why it matters, and the relevant file, command, or passing check.
- Keep notes specific to team engineering work. Never save entire conversation transcripts, credentials, passwords, or unrelated personal data in a memory note.
- Use `correct` with the relevant memory ID and the verified replacement when a shared memory is inaccurate.

## End each session

Use `remember` to save a concise MEMORA handoff that records what was done and verified, what should happen next, and what is broken or blocked. Correct any inaccurate memories found during the session where the replacement has been verified. [Geniffy MCP tools](https://docs.geniffy.com/mcp/tools)
