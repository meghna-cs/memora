import { useEffect, useLayoutEffect, useRef, useState, type ReactNode } from 'react';
import { Terminal as TerminalIcon, Cable, Check, Copy, KeyRound, Layers3, Plug, ShieldCheck } from 'lucide-react';
import { accountClients as clients, type ClientId } from './account-clients';
import { setup, state, when, type Connection } from './AgentConnections';
import { api, queries, useApi } from './api';
import { ActionResult, Dialog, Feedback, Panel, useAction } from './components';
import type { WorkspaceProjectInfo } from './WorkspaceProjects';

export const accountPath = '/account-agent-connections';
type Workspace = { id: string; name: string };
type Grant = Workspace & { workspace_id: string; workspace_name: string };
type Account = Omit<Connection, 'agent'> & { agent: ClientId; projects: Grant[] };


function hex(bytes: Uint8Array) {
  return Array.from(bytes, (byte) => byte.toString(16).padStart(2, '0')).join('');
}

function Access({ row, workspaces }: { row: Account; workspaces: Workspace[] }) {
  const [workspaceId, select] = useState('');
  const workspace = workspaces.find((item) => item.id === workspaceId);
  const projects = useApi<WorkspaceProjectInfo[]>(workspace ? '/workspaces/' + workspace.id + '/projects' : null);
  const action = useAction();
  function change(scope: string, project: string, grant: boolean) {
    void action.run(async () => {
      await api(accountPath + '/' + row.id + '/projects/' + scope + '/' + project, { method: grant ? 'PUT' : 'DELETE' });
      queries.invalidate((path) => path === accountPath);
    }, grant ? 'Project granted.' : 'Access removed.');
  }
  return <>

    {!row.projects.length && <p>No project access yet. Choose a workspace and grant individual projects.</p>}
    <ul className="records">{row.projects.map((project) => <li key={project.id} className="compact-row">
      <span>{project.workspace_name} / {project.name}</span>
      <button className="button small" disabled={action.pending}
        onClick={() => change(project.workspace_id, project.id, false)}>Remove access</button>
    </li>)}</ul>
    <label>Grant access in<select value={workspace?.id ?? ''} onChange={(event) => select(event.target.value)}>
      <option value="">Select a workspace</option>
      {workspaces.map((item) => <option value={item.id} key={item.id}>{item.name}</option>)}
    </select></label>
    <Feedback {...projects} />
    {workspace && !projects.error && <ul className="records">{projects.data?.filter((item) =>
      !item.archived_at && !row.projects.some((grant) => grant.id === item.id)).map((project) =>
      <li className="compact-row" key={project.id}><span>{project.name}{!project.mcp_available && ' · Memory pending'}</span>
        <button className="button small" disabled={action.pending}
          onClick={() => change(workspace.id, project.id, true)}>Grant access</button></li>)}</ul>}
    <ActionResult {...action} />
  </>;
}

function Snippet({ label, value }: { label: string; value: string }) {
  const action = useAction();
  return <div className="setup-snippet">
    <div><strong>{label}</strong><button className="button small" type="button" aria-label={'Copy ' + label}
      onClick={() => void action.run(() => navigator.clipboard.writeText(value), 'Copied.')}>
      {action.notice ? <Check size={14} /> : <Copy size={14} />} {action.notice || 'Copy'}</button></div>
    <pre tabIndex={0}><code>{value}</code></pre>
    {action.error && <Feedback error={action.error} />}
  </div>;
}

function ConnectionList({ children }: { children: ReactNode }) {
  const ref = useRef<HTMLDivElement>(null);

  useLayoutEffect(() => {
    const list = ref.current;
    if (!list || list.children.length <= 4) {
      list?.style.removeProperty('max-height');
      return;
    }
    const preview = Array.from(list.children).slice(0, 4);
    const resize = () => {
      const last = preview[preview.length - 1];
      const height = last.getBoundingClientRect().bottom - list.getBoundingClientRect().top + list.scrollTop;
      list.style.maxHeight = `${Math.ceil(height) + 2}px`;
    };
    const observer = new ResizeObserver(resize);
    preview.forEach((card) => observer.observe(card));
    resize();
    return () => observer.disconnect();
  }, [children]);

  return <div ref={ref} className="account-connection-list" role="region"
    aria-label="Account connection cards" tabIndex={0}>{children}</div>;
}

export function AccountAgents({ workspaces, now }: { workspaces: Workspace[]; now: number }) {
  const list = useApi<Account[]>(accountPath);
  const action = useAction();
  const [selected, select] = useState<Account>();
  const [guideId, changeGuide] = useState<ClientId>('codex');
  const [removing, remove] = useState<Account>();
  const credential = useRef('');
  const draft = useRef<{ id: ClientId; secret: string } | null>(null);
  const creating = useRef(false);
  const [copied, setCopied] = useState(false);
  const [confirmClose, setConfirmClose] = useState(false);
  const rows = list.data ?? [];
  const awaitingHandshake = !list.error &&
    rows.some((row) => !row.revoked_at && row.connected_at == null && row.expires_at > now);
  useEffect(() => {
    if (!awaitingHandshake) return;
    const timer = window.setInterval(() => {
      if (!document.hidden) queries.refreshActive((path) => path === accountPath);
    }, 15000);
    return () => window.clearInterval(timer);
  }, [awaitingHandshake]);
  const visibleRows = [
    ...rows.filter((row) => row.revoked_at == null),
    ...rows.filter((row) => row.revoked_at != null)
      .sort((a, b) => (b.revoked_at ?? 0) - (a.revoked_at ?? 0)).slice(0, 2),
  ];
  const current = rows.find((row) => row.id === selected?.id) ?? selected;
  const active = !!current && !current.revoked_at && current.expires_at > now;
  const client = clients.find((item) => item.id === guideId)!;
  const denied = list.errorStatus === 401 || list.errorStatus === 403;
  const endpoint = window.location.origin + '/api/mcp/account';
  const guide = current && setup(client, endpoint, current.id.replaceAll('-', ''));
  const refresh = () => queries.refreshActive((path) => path === accountPath);
  const [localStatus, setLocalStatus] = useState<Record<string, { message: string; reported: number }>>({});
  function report(row: Account, message: string) {
    setLocalStatus((previous) => ({ ...previous, [row.id]: { message, reported: Date.now() / 1000 } }));
  }
  function status(row: Account) {
    const observed = state(row, now);
    const latest = localStatus[row.id];
    if (latest && !row.revoked_at && row.expires_at > now && latest.reported > (row.connected_at ?? 0)) return latest.message;
    return observed;
  }
  function open(row: Account) {
    changeGuide(row.agent);
    select(row);
  }
  function close() {
    setConfirmClose(false);
    credential.current = '';
    setCopied(false);
    select(undefined);
  }
  function requestClose() {
    if (credential.current) setConfirmClose(true);
    else close();
  }
  async function create(id: ClientId) {
    if (creating.current) return;
    creating.current = true;
    try {
      if (draft.current?.id !== id) draft.current = { id, secret: hex(crypto.getRandomValues(new Uint8Array(32))) };
      const { secret } = draft.current;
      const digest = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(secret));
      const row = await api<Account>(accountPath, { method: 'POST',
        body: JSON.stringify({ agent: id, token_digest: hex(new Uint8Array(digest)) }) });
      credential.current = 'memora_account_' + row.id + '.' + secret;
      draft.current = null;
      open(row);
      queries.invalidate((path) => path === accountPath);
    } finally { creating.current = false; }
  }

  return <div className="account-hub">
    <header className="connection-hero"><div className="connection-symbol"><Cable size={34} /></div>
      <div><h1>Agent Connections</h1><p>Connect your coding agent once. Choose the projects it can access, then save and recall engineering decisions as you work.</p></div>
    </header>
    <section aria-labelledby="available-agents"><h2 id="available-agents">Connect an agent</h2>
      {['Coding agents', 'Editor integrations'].map((group) => <div key={group} className="client-group">
        <h3>{group}</h3><div className="client-grid">{clients.filter((item) => item.group === group).map((item) =>
          <article key={item.id} className={'client-card client-' + item.id}>
            <span className="client-icon"><item.icon size={21} /></span>
            <h4>{item.name}</h4><p>{item.surfaces}</p>
            <a href={item.docs} target="_blank" rel="noreferrer">{item.id === 'codex' ? 'Codex guide' : 'Documented setup'}</a>
            <button type="button" className="button small" aria-label={'Connect ' + item.name}
              disabled={action.pending || !list.data || !!list.error} onClick={() => void action.run(() => create(item.id))}>
              <Plug size={14} /> Connect</button>
          </article>)}</div></div>)}
    </section>
    <details className="client-compat"><summary>Other clients and shared configuration</summary>
      <p>Codex interfaces share settings on the same host. Claude Code and Claude Chat have separate setup. Gemini Code Assist in JetBrains uses its own MCP file.</p>
      <p>Cline, Continue, Zed and local Amp document remote HTTP transports. Their configuration stores are independent. OpenHands needs a network route from its runtime. Roo Code has been discontinued.</p>
      <p>Hosted ChatGPT and Claude connectors require a reachable server. For local clients, use Manage access to reopen setup and reuse your saved credential with the same project grants.</p>
    </details>
    <Panel title="Your account connections" description="A successful handshake confirms the client authenticated. Agents may disconnect between requests."
      action={<button className="button small" disabled={list.refreshing} onClick={refresh}>Refresh account connections</button>}>
      <Feedback {...list} />
      {list.data && <p className="connection-total"><span className="status-dot" />{rows.filter((r) => status(r) === 'Connected').length} authenticated</p>}
      {list.data && !rows.length && <p className="hub-empty">Choose a client above to create your first connection.</p>}
      {visibleRows.length > 0 && <ConnectionList>
        {visibleRows.map((row) => <article key={row.id} className="managed-agent">
          <header><div><h3>{clients.find((item) => item.id === row.agent)?.name ?? 'Agent'} <small>{row.id.slice(0, 8)}</small></h3></div>
            <span className={'tag ' + (status(row) === 'Connected' ? 'mint' : '')}>{status(row)}</span></header>
          <dl>{[['Last handshake', row.connected_at ? when(row.connected_at) : 'Pending'], ['Gateway tools', row.tool_count ?? 'Pending'],
            ['Last tool activity', row.last_operation_at ? when(row.last_operation_at) : 'None yet'], ['Expires', when(row.expires_at)]].map(([k,v]) =>
            <div key={k}><dt>{k}</dt><dd>{v}</dd></div>)}</dl>
          <p className="grant-summary"><ShieldCheck size={16} />{row.projects.map((p) => p.workspace_name + ' / ' + p.name).join(' · ') || 'No projects granted'}</p>
          {!row.revoked_at && row.expires_at > now && <footer><button className="button" onClick={() => open(row)}>Manage access</button>
            <button className="button small" onClick={() => remove(row)}>Revoke agent</button></footer>}
        </article>)}
      </ConnectionList>}
    </Panel>
    {current && guide && !denied && <Dialog wide backdrop title={confirmClose ? 'Close before copying?' : 'Set up ' + (clients.find((c) => c.id === current.agent)?.name ?? 'agent')}
      close={confirmClose ? () => setConfirmClose(false) : requestClose}>
      {confirmClose ? <div className="discard-confirm"><KeyRound /><p>Your connection and project grants are saved. Closing now discards the only copy of this credential.</p>
        <div className="actions"><button autoFocus className="button primary" onClick={() => setConfirmClose(false)}>Keep setting up</button>
          <button className="button" onClick={close}>Close without copying</button></div></div> : <>
        <div className="setup-section"><h3><KeyRound />Connection credential</h3>
          {credential.current || copied ? <><p>Connection created. Copy the credential once and store it in your password manager.</p>
          <button className="button primary" disabled={copied || action.pending || !active} onClick={() => void action.run(async () => {
            await navigator.clipboard.writeText(credential.current);
            credential.current = ''; setCopied(true);
          })}>{copied ? 'Credential copied' : 'Copy account credential'}</button></> :
          <p>Use the credential saved when you created this connection. You can reuse it in another compatible client with the same grants.</p>}
          <ActionResult {...action} />
        </div>
        <section className="setup-section"><h3><ShieldCheck />Authorized projects</h3>
          {list.error ? <Feedback error={list.error} /> : active ? <Access key={current.id} row={current} workspaces={workspaces} /> : <p>{state(current, now)}</p>}
        </section>
        <section className="setup-section"><h3><TerminalIcon />Configure your client</h3>
          <label>Setup guide<select value={guideId} onChange={(e) => changeGuide(e.target.value as ClientId)}>
            {clients.map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}</select></label>
          <Snippet label="Account MCP endpoint" value={endpoint} />
          <p>{guide.command ? 'Run this registration command once.' : 'Merge this configuration into your client settings.'} <code>{client.location}</code></p>
          <Snippet label={guide.command ? 'Registration command' : 'Client configuration'} value={guide.command ?? guide.config} />
          <p>Close the client, then launch it from the terminal that holds <code>{guide.variable}</code>. Paste the saved credential at the masked prompt.</p>
          {([['Windows PowerShell', guide.session], ['Bash', guide.shell]] as const).map(([label, script]) =>
            <details key={label}><summary>{label}</summary><Snippet label={label + ' launch script'} value={script} /></details>)}
          {client.id === 'codex' && <p>The launcher opens VS Code. For Codex CLI, replace <code>code .</code> with <code>codex</code> in the same script.</p>}
          <a href={client.docs} target="_blank" rel="noreferrer">Official client guide</a>
        </section>
        <section className="setup-section"><h3><Layers3 />Verify tools and access</h3>
          <p>{client.verify} Ask “Which MEMORA projects can you access?”</p>
          <p role="status"><strong>{status(current)}</strong> · {current.tool_count == null ? 'Waiting for tool discovery' : current.tool_count + ' gateway tools discovered'}</p>
          {list.error && <Feedback error={list.error} />}
          <div className="actions"><button className="button primary" disabled={list.refreshing} onClick={refresh}>Check connection</button>
          {active && !current.connected_at && <button className="button" onClick={() => report(current, 'Configured · awaiting handshake')}>I configured the client</button>}</div>
          <details><summary>Troubleshoot connection</summary><p>For a certificate error, trust the launcher CA in your client. Codex supports CODEX_CA_CERTIFICATE. For Node clients use NODE_EXTRA_CA_CERTS where supported.</p>
            <p>HTTP 401 means authentication failed. Check the saved credential, expiry and the environment of the running client. HTTP 403 means the project requires a current grant and membership.</p>
            {active && <button className="button small" onClick={() => report(current, 'Authentication failed · client reported')}>My client reports HTTP 401</button>}</details>
        </section>
      </>}
    </Dialog>}
    {removing && <Dialog title="Revoke agent?" close={() => remove(undefined)}>
      <p>Revoke access to all projects for connection {removing.id.slice(0,8)}?</p>
      <button className="button danger" disabled={action.pending} onClick={() => void action.run(async () => {
        await api(accountPath + '/' + removing.id, { method: 'DELETE' });
        remove(undefined);
        queries.invalidate((path) => path === accountPath);
      })}>Revoke all access</button><ActionResult {...action} />
    </Dialog>}
    {!selected && !removing && <ActionResult {...action} />}
  </div>;
}
