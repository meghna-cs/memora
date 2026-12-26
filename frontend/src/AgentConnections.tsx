import { useEffect, useRef, useState } from 'react';
import { Link, useMatch } from 'react-router-dom';
import { Bot, Code2, Copy, Sparkles, Terminal } from 'lucide-react';
import { api, date, queries, useApi } from './api';
import { ActionResult, Dialog, Feedback, Panel, useAction } from './components';

export const agents = [
  { id: 'codex', name: 'OpenAI Codex', icon: Terminal, method: 'Codex CLI or VS Code', support: 'Verified', docs: 'https://learn.chatgpt.com/docs/extend/mcp' },
  { id: 'claude', name: 'Claude Code', icon: Code2, method: 'Claude Code CLI', support: 'Documented · untested', docs: 'https://code.claude.com/docs/en/mcp' },
  { id: 'gemini', name: 'Gemini CLI', icon: Sparkles, method: 'Gemini settings JSON', support: 'Documented · untested', docs: 'https://geminicli.com/docs/tools/mcp-server/' },
  { id: 'chatgpt', name: 'ChatGPT', icon: Bot, method: 'Private MCP connector with OAuth', support: 'Requires additional configuration', docs: 'https://developers.openai.com/plugins/build/auth' },
] as const;

type Agent = typeof agents[number];
export type Connection = {
  id: string; agent?: Agent['id'] | null; expires_at: number; connected_at: number | null;
  tool_count?: number | null; last_operation_at?: number | null; revoked_at?: number | null;
};
type NewConnection = Connection & { token: string };

const prompts = [
  ['Engineering decisions', 'Use MEMORA project memory to find earlier engineering decisions about <component>. Cite the relevant sources.'],
  ['Solved bugs', 'Search MEMORA for prior fixes for <error>. Fetch the most relevant source and summarize how it was verified.'],
  ['Save a decision', 'Save this engineering decision in MEMORA with its rationale, alternatives, and verification: <decision>.'],
  ['Failed approaches', 'Check MEMORA for previous failed approaches to <task>. Record this new failed approach and evidence: <attempt>.'],
  ['Learned facts', 'Find learned facts about <component> in MEMORA and fetch the supporting source.'],
  ['Agent handoff', 'Save a MEMORA handoff with completed work, evidence, blockers and the next action: <handoff>.'],
  ['Project briefing', 'Give me a MEMORA project briefing for <task>, including decisions and open issues.'],
  ['Before coding', 'Before editing code, check MEMORA project context for <task> and flag relevant constraints or failed approaches.'],
];

export function state(entry: Pick<Connection, 'revoked_at' | 'expires_at' | 'connected_at'>, now: number) {
  if (entry.revoked_at) return 'Revoked';
  if (entry.expires_at <= now) return 'Expired';
  return entry.connected_at ? 'Connected' : 'Awaiting setup';
}

export function when(value: number) {
  return date(new Date(value * 1000).toISOString());
}

export function setup(agent: { id: Agent['id'] | 'cursor' | 'copilot' | 'windsurf' }, url: string, suffix: string) {
  const name = 'memora-' + suffix;
  const variable = 'MEMORA_MCP_' + suffix.toUpperCase() + (agent.id === 'codex' ? '' : '_' + agent.id.toUpperCase());
  const headers = { Authorization: 'Bearer ${' + variable + '}' };
  const claude = { type: 'http', url, headers };
  const editorHeaders = { Authorization: 'Bearer ${env:' + variable + '}' };
  const editor = { type: 'http', url, headers: editorHeaders };
  const config = agent.id === 'windsurf' ? JSON.stringify({ mcpServers: { [name]: { serverUrl: url, headers: editorHeaders } } }, null, 2)
    : agent.id === 'cursor' ? JSON.stringify({ mcpServers: { [name]: editor } }, null, 2)
    : agent.id === 'copilot' ? JSON.stringify({ servers: { [name]: editor } }, null, 2)
    : agent.id === 'codex'
    ? '[mcp_servers.' + name + ']\nurl = ' + JSON.stringify(url) + '\nbearer_token_env_var = "' + variable + '"'
    : JSON.stringify({ mcpServers: { [name]: agent.id === 'claude' ? claude : { httpUrl: url, headers } } }, null, 2);
  const command = agent.id === 'codex' ? 'codex mcp add ' + name + ' --url ' + url + ' --bearer-token-env-var ' + variable
    : agent.id === 'claude' ? "claude mcp add-json --scope user " + name + " '" + JSON.stringify(claude) + "'" : null;
  const launch = { codex: 'code .', claude: 'claude', gemini: 'gemini', chatgpt: '', windsurf: 'windsurf .', cursor: 'cursor .', copilot: 'code .' }[agent.id];
  const session = [
    "$token = Read-Host 'Paste the MEMORA connection token' -AsSecureString",
    'try {',
    "    [Environment]::SetEnvironmentVariable('" + variable + "', [pscredential]::new('memora', $token).GetNetworkCredential().Password, 'Process')",
    '    ' + launch,
    '} finally {',
    "    [Environment]::SetEnvironmentVariable('" + variable + "', $null, 'Process')",
    '    $token.Dispose()',
    '}',
  ].join('\n');
  const shell = [
    '(',
    "    printf 'Paste the MEMORA connection token: '",
    '    read -r -s ' + variable,
    "    printf '\\n'",
    '    export ' + variable,
    '    ' + launch,
    ')',
  ].join('\n');
  return { name, variable, config, command, session, shell };
}

export function AgentConnections({ base, workspaceId, projectId, available, readiness }: {
  base: string; workspaceId: string; projectId: string; available: boolean; readiness?: string;
}) {
  const accountPage = useMatch('/app/agent-connections');
  const [selected, setSelected] = useState<Agent>();
  const [grant, setGrant] = useState<Connection>();
  const copyToken = useRef<string | undefined>(undefined);
  const [setupId, setSetupId] = useState<string>();
  const [removing, setRemoving] = useState<Connection>();
  const [now, setNow] = useState(() => Date.now() / 1000);
  const [checking, setChecking] = useState(false);
  const connectionsPath = base + '/mcp-credentials';
  const connections = useApi<Connection[]>(available ? connectionsPath : null);
  const action = useAction();
  const denied = connections.errorStatus !== undefined && [401, 403, 404].includes(connections.errorStatus);
  const rows = available && !denied ? connections.data ?? [] : [];
  const active = rows.filter((row) => !row.revoked_at && row.expires_at > now);
  const connected = active.filter((row) => row.connected_at);
  const setupConfirmed = connected.some((row) => setupId ? row.id === setupId : row.agent === selected?.id);
  const pending = active.some((row) => !row.connected_at);
  const url = window.location.origin + '/api/mcp/' + encodeURIComponent(workspaceId) + '/' + encodeURIComponent(projectId);
  const local = ['localhost', '127.0.0.1', '[::1]'].includes(window.location.hostname);
  const guide = selected && setup(selected, url, projectId.replaceAll('-', ''));
  const canUseToken = available && !denied;
  useEffect(() => {
    if (!available) return;
    const timer = window.setInterval(() => {
      setNow(Date.now() / 1000);
      if (pending && !document.hidden) queries.invalidate((key) => key === connectionsPath || key === '/agent-connections');
    }, 7000);
    return () => window.clearInterval(timer);
  }, [available, connectionsPath, pending]);
  useEffect(() => {
    if (!canUseToken || (grant && grant.expires_at <= now)) { copyToken.current = undefined; setGrant(undefined); }
  }, [canUseToken, grant, now]);

  function close() { copyToken.current = undefined; setGrant(undefined); setSetupId(undefined); setChecking(false); setSelected(undefined); }
  function copy(value: string, label: string) {
    void action.run(() => navigator.clipboard.writeText(value), label + ' copied.');
  }
  function refresh() {
    setNow(Date.now() / 1000);
    setChecking(true);
    queries.invalidate((key) => key === connectionsPath || key === '/agent-connections');
  }

  return <div className="agent-centre">
    <Panel title="Agent Connection Centre" description="Connect each client once to discover every tool offered by this project’s Geniffy MCP server.">
      {!accountPage && <Link className="button" to="/app/agent-connections">Manage multi-project agents</Link>}
      <dl className="agent-overview">
        <div><dt>Project memory</dt><dd>{readiness ?? (available ? 'Ready' : 'Unavailable')}</dd></div>
        <div><dt>Authenticated connections</dt><dd>{connections.data && available && !connections.error ? connected.length : 'Unknown'}</dd></div>
        <div><dt>Active tokens</dt><dd>{active.length}</dd></div>
        <div><dt>Access</dt><dd>Restricted to this project</dd></div>
      </dl>
      <div className="agent-grid" aria-label="Agent clients">
        {agents.map((agent) => {
          const Icon = agent.icon;
          const current = rows.filter((row) => row.agent === agent.id);
          const best = current.find((row) => state(row, now) === 'Connected') ?? current.find((row) => state(row, now) === 'Awaiting setup') ?? current[0];
          return <section className="agent-card" key={agent.id}>
            <div className="agent-title"><Icon size={19} aria-hidden="true" /><h3>{agent.name}</h3></div>
            <p>{agent.method}</p><small className="muted">{agent.support}</small>
            <span className={'tag ' + (best && state(best, now) === 'Connected' ? 'mint' : '')}>{best ? state(best, now) : 'No labeled connection'}</span>
            {best?.connected_at && <small>Last handshake {when(best.connected_at)}</small>}
            {best?.tool_count != null && <small>{best.tool_count} tools discovered</small>}
            {best?.last_operation_at && <small>Last successful tool call {when(best.last_operation_at)}</small>}
            <div className="actions">
              <button className="button small" onClick={() => { close(); setSelected(agent); }}>
                {agent.id === 'chatgpt' ? 'View requirements' : 'Connect ' + agent.name}
              </button>
              {best && active.some((row) => row.id === best.id) && <button className="button small" onClick={() => setRemoving(best)}>Revoke {agent.name}</button>}
            </div>
          </section>;
        })}
      </div>
    </Panel>
    <Panel title="Project connections" description="A connection becomes Connected after an authenticated MCP handshake. This records the last handshake, since the client can close between requests.">
      {!canUseToken ? <Feedback error={denied ? connections.error : undefined} empty={denied ? undefined : 'Connections are available when project memory and the MCP relay are ready.'} /> : <>

        <button className="button small" disabled={connections.loading || connections.refreshing} onClick={refresh}>
          {connections.refreshing ? 'Checking…' : 'Refresh connection status'}
        </button>
        <Feedback {...connections} empty={connections.data?.length === 0 ? 'No connection tokens yet.' : undefined} />
        {checking && !connections.refreshing && !connections.error && <p role="status" className="muted">{connected.length} authenticated {connected.length === 1 ? 'connection' : 'connections'} verified.</p>}
        {rows.length > 0 && <ul className="records" aria-label="Project connection tokens">{rows.map((row) => <li key={row.id} className="compact-row">
          <div><strong>{agents.find(({ id }) => id === row.agent)?.name ?? 'Existing connection'}</strong> <span className="tag">{state(row, now)}</span>
          <small className="connection-expiry">Expires {when(row.expires_at)}{row.connected_at ? ' · Last handshake ' + when(row.connected_at) : ''}</small></div>
          {active.some((entry) => entry.id === row.id) && <button className="button small" onClick={() => setRemoving(row)}>Revoke token</button>}
        </li>)}</ul>}
      </>}
    </Panel>
    <Panel title="Use project memory" description="Try these prompts in the connected client. Tool availability comes from MCP discovery. Dashboard workflows may expose additional controls.">
      <div className="agent-prompts">{prompts.map(([label, prompt]) => <details key={label}>
        <summary>{label}</summary><p>{prompt}</p><button className="button small" onClick={() => copy(prompt, 'Prompt')}>Copy prompt</button>
      </details>)}</div>
      {!selected && !removing && <ActionResult {...action} />}
    </Panel>
    <Panel title="Troubleshoot a connection">
      <div className="agent-prompts">
        <details><summary>Server missing or no tools listed</summary><p>Check the config in the client’s active profile. Use the plain project URL and Streamable HTTP. Relaunch the client from the terminal that set the token. Run /mcp and check the client’s logs if initialization or tool discovery still fails.</p></details>
        <details><summary>Authentication failed or HTTP 401</summary><p>Use a fresh token from this project if the old one expired, was revoked, or its originating MEMORA session ended. Run setup again from the same terminal and keep the token out of config files.</p></details>
        <details><summary>Certificate error or connection refused</summary><p>{local ? 'Start the local MEMORA app and confirm this exact HTTPS origin is reachable. Use the CA from the current local launcher. Codex uses CODEX_CA_CERTIFICATE. Node-based CLI clients can use NODE_EXTRA_CA_CERTS where supported.' : 'Check that your client can reach the project URL and trusts the HTTPS certificate chain for this hostname.'}</p></details>
        <details><summary>Project memory pending or disconnected</summary><p>Check provisioning on the project overview. Agent setup starts after project memory and the MCP relay are ready.</p></details>
      </div>
    </Panel>
    {selected && guide && !removing && <Dialog title={'Connect ' + selected.name} close={() => { if (!action.pending) close(); }}>
      <p>{selected.support} · {selected.method}</p>
      {selected.id === 'chatgpt' ? <p>The ChatGPT custom connector uses OAuth for private tools. This MEMORA endpoint uses project bearer tokens. A secure OAuth integration and an endpoint reachable from ChatGPT are required.</p> : <>
        <ol className="instruction-list">
          <li>Register this project in the client. If you already registered it, skip to the token step.
            {guide.command ? <><pre className="output agent-code">{guide.command}</pre><button className="button small" onClick={() => copy(guide.command!, 'Install command')}>Copy install command</button></>
              : <p>Merge the configuration below into the mcpServers object in your user ~/.gemini/settings.json.</p>}
          </li>
          <li>Create a token and copy it once. Run the setup for your terminal below and paste the token into its masked prompt.
            <div className="actions">
              <button className="button primary" disabled={!canUseToken || action.pending || Boolean(grant)} onClick={() => void action.run(async () => {
                const { token, ...metadata } = await api<NewConnection>(base + '/mcp-credential', { method: 'POST', body: JSON.stringify({ agent: selected.id }) });
                copyToken.current = token;
                setGrant(metadata);
                setSetupId(metadata.id);
                setNow(Date.now() / 1000);
                queries.invalidate((key) => key === connectionsPath || key === '/agent-connections');
              })}>Create connection token</button>
              {canUseToken && grant && <button className="button" disabled={action.pending} onClick={() => void action.run(async () => {
                if (!copyToken.current) return;
                await navigator.clipboard.writeText(copyToken.current);
                copyToken.current = undefined;
                setGrant(undefined);
              }, 'Token copied. Paste it into the masked prompt.')}>Copy connection token</button>}
            </div>
            {grant && <small>Expires {when(grant.expires_at)}</small>}
            {!canUseToken && <p className="muted">Wait for project memory and MCP to become available.</p>}
          </li>
          {local && <li>For local HTTPS, copy the PEM CA path printed by the local MEMORA launcher. In the same PowerShell terminal, run:
            <pre className="output agent-code">{'$env:' + (selected.id === 'codex' ? 'CODEX_CA_CERTIFICATE' : 'NODE_EXTRA_CA_CERTS') +
              " = (Resolve-Path -LiteralPath '<local MEMORA CA path>').Path"}</pre>
            Close the client completely before launching it from that terminal. When using an existing custom CA bundle, include both sets of trusted certificates in the PEM.
          </li>}
          <li>Run <code>/mcp</code> in the client. Check that <code>{guide.name}</code> and its tools appear. Ask the client to search for a known decision.
            <div className="actions"><button className="button small" disabled={!canUseToken || connections.refreshing}
              onClick={refresh}>{connections.refreshing ? 'Checking…' : 'Verify connection'}</button></div>
            {checking && !connections.refreshing && <p role="status">{connections.error ||
              (setupConfirmed ? 'Authenticated handshake confirmed.' : 'Waiting for an authenticated handshake from this client.')}</p>}
          </li>
        </ol>
        <details open={!guide.command}><summary>Configuration and PowerShell setup</summary>
          <label>Project MCP URL<input readOnly value={url} /></label>
          <label>Token environment variable<input readOnly value={guide.variable} /></label>
          <label>{selected.name} configuration<textarea readOnly value={guide.config} rows={selected.id === 'codex' ? 3 : 8} /></label>
          <div className="actions"><button className="button small" onClick={() => copy(guide.config, 'Configuration')}><Copy size={14} /> Copy configuration</button>
            <button className="button small" onClick={() => copy(guide.session, 'PowerShell setup')}>Copy PowerShell setup</button></div>
          <pre className="output agent-code">{guide.session}</pre>
          <details><summary>Bash or Zsh setup</summary>
            <button className="button small" onClick={() => copy(guide.shell, 'Shell setup')}>Copy Bash or Zsh setup</button>
            <pre className="output agent-code">{guide.shell}</pre>
          </details>
        </details>
        <ActionResult {...action} />
      </>}
      <a href={selected.docs} target="_blank" rel="noreferrer">Official client instructions</a>
    </Dialog>}
    {removing && <Dialog title="Revoke connection?" close={() => setRemoving(undefined)}>
      <p>The client will need a fresh project token to connect again.</p>
      <button className="button danger" disabled={action.pending} onClick={() => void action.run(async () => {
        await api(connectionsPath + '/' + encodeURIComponent(removing.id), { method: 'DELETE' });
        if (grant?.id === removing.id) { copyToken.current = undefined; setGrant(undefined); }
        queries.invalidate((key) => key === '/agent-connections');
        queries.invalidate((key) => key === connectionsPath,
          (previous) => (previous as Connection[] | undefined)?.map((row) => row.id === removing.id
            ? { ...row, revoked_at: Math.floor(Date.now() / 1000) } : row));
        setRemoving(undefined);
      }, 'Connection token revoked.')}>Confirm revoke</button>
      <ActionResult error={action.error} notice="" />
    </Dialog>}
  </div>;
}
