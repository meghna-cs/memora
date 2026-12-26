import { Bot, Code2, MousePointer2, Sparkles, Terminal } from 'lucide-react';

export const accountClients = [
  { id: 'codex', name: 'OpenAI Codex', icon: Terminal, group: 'Coding agents', surfaces: 'CLI · IDE · same-host Codex desktop',
    location: '~/.codex/config.toml', verify: 'Run /mcp in Codex, or open the Codex extension’s MCP settings.',
    docs: 'https://developers.openai.com/codex/mcp' },
  { id: 'claude', name: 'Claude Code', icon: Code2, group: 'Coding agents', surfaces: 'CLI · local IDE sessions',
    location: '~/.claude.json (user scope)', verify: 'Run /mcp in Claude Code and inspect the server connection.',
    docs: 'https://code.claude.com/docs/en/mcp' },
  { id: 'gemini', name: 'Gemini CLI', icon: Sparkles, group: 'Coding agents', surfaces: 'CLI · Code Assist in VS Code',
    location: '~/.gemini/settings.json', verify: 'Run /mcp in the CLI or inspect the tools in Code Assist agent mode.',
    docs: 'https://geminicli.com/docs/tools/mcp-server/' },
  { id: 'cursor', name: 'Cursor', icon: MousePointer2, group: 'Editor integrations', surfaces: 'Local editor · MCP tools',
    location: '~/.cursor/mcp.json', verify: 'Open Cursor Settings → Tools & MCP and enable the MEMORA server.',
    docs: 'https://cursor.com/docs/context/mcp' },
  { id: 'windsurf', name: 'Windsurf Cascade', icon: Code2, group: 'Editor integrations', surfaces: 'Cascade · local editor',
    location: 'Cascade → MCP → Open MCP config file (mcp_config.json)', verify: 'Refresh the MCP server list in Cascade and inspect the enabled tools.',
    docs: 'https://docs.devin.ai/windsurf/plugins/cascade/mcp' },
  { id: 'copilot', name: 'VS Code Copilot', icon: Bot, group: 'Editor integrations', surfaces: 'VS Code · MCP-enabled agent mode',
    location: 'MCP: Open User Configuration (mcp.json)', verify: 'Run MCP: List Servers, start MEMORA, then check the agent tool picker.',
    docs: 'https://code.visualstudio.com/docs/copilot/customization/mcp-servers' },
] as const;

export type ClientId = typeof accountClients[number]['id'];
