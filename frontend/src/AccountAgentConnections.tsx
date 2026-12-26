import { AccountAgents } from './AccountAgents';
import { useEffect, useState } from 'react';
import { AgentConnections, type Connection } from './AgentConnections';
import { api, date, queries, useApi } from './api';
import { ActionResult, Dialog, Feedback, Panel, useAction } from './components';
import type { WorkspaceProjectInfo } from './WorkspaceProjects';

interface DirectoryEntry extends Connection {
  project_id: string; project_name: string; workspace_id: string; workspace_name: string;
}

const clientNames = { codex: 'OpenAI Codex', claude: 'Claude Code', gemini: 'Gemini CLI', chatgpt: 'ChatGPT' };

export function AccountAgentConnections({ workspaces }: { workspaces: { id: string; name: string }[] }) {
  const directory = useApi<DirectoryEntry[]>('/agent-connections');
  const [revokingId, setRevokingId] = useState<string>();
  const action = useAction();
  const [workspaceId, setWorkspaceId] = useState('');
  const [projectId, setProjectId] = useState('');
  const [legacySetup, showLegacySetup] = useState(false);
  const [now, setNow] = useState(() => Date.now() / 1000);
  const awaitingHandshake = !directory.error &&
    directory.data?.some((row) => row.connected_at == null && row.expires_at > now);
  useEffect(() => {
    const timer = window.setInterval(() => {
      setNow(Date.now() / 1000);
      if (awaitingHandshake && !document.hidden) {
        queries.refreshActive((path) => path === '/agent-connections');
      }
    }, 15000);
    return () => window.clearInterval(timer);
  }, [awaitingHandshake]);
  const workspace = workspaces.find((entry) => entry.id === workspaceId);
  const base = workspace ? '/workspaces/' + encodeURIComponent(workspace.id) + '/projects' : null;
  const projects = useApi<WorkspaceProjectInfo[]>(base);
  const visibleProjects = projects.error ? [] : projects.data?.filter((project) => !project.archived_at) ?? [];
  const project = visibleProjects.find((entry) => entry.id === projectId);
  const rows = directory.data?.filter((row) => row.expires_at > now) ?? [];
  const authenticated = rows.filter((row) => row.connected_at != null).length;
  const revoking = rows.find((row) => row.id === revokingId);
  return <>

    <AccountAgents workspaces={workspaces} now={now} />
    <Panel title="Legacy project connections" action={<button className="button small" disabled={directory.refreshing}
      onClick={() => queries.refreshActive((path) => path === '/agent-connections')}>Refresh legacy connections</button>}>
      <Feedback {...directory} empty={directory.data && !rows.length ? 'No active connections.' : undefined} />
      {directory.data && <p>{authenticated} authenticated {authenticated === 1 ? 'connection' : 'connections'}</p>}
      {rows.length > 0 && <ul className="records">{rows.map((row) => <li className="compact-row" key={row.id}>
        <div><strong>{row.agent ? clientNames[row.agent] : 'Unspecified client'}</strong> · {row.connected_at ? 'Connected' : 'Awaiting setup'}
          <p>{row.workspace_name} / {row.project_name}</p>
          <small>{row.connected_at ? 'Last handshake ' + date(new Date(row.connected_at * 1000).toISOString()) : 'No handshake yet'}
            {' · '}{row.tool_count == null ? 'Tool count unknown' : row.tool_count + ' tools discovered'}</small>
        </div>
        <button className="button small" onClick={() => {
          showLegacySetup(true);
          setWorkspaceId(row.workspace_id);
          setProjectId(row.project_id);
        }}>Manage project connections</button>
        <button className="button small" onClick={() => setRevokingId(row.id)}>Revoke connection</button>
      </li>)}</ul>}
    </Panel>
    {revoking && <Dialog title="Revoke connection?" close={() => setRevokingId(undefined)}>
      <p>Revoke this connection to {revoking.workspace_name} / {revoking.project_name}?</p>
      <button className="button danger" disabled={action.pending} onClick={() => void action.run(async () => {
        const path = '/workspaces/' + encodeURIComponent(revoking.workspace_id) + '/projects/' +
          encodeURIComponent(revoking.project_id) + '/mcp-credentials';
        await api(path + '/' + encodeURIComponent(revoking.id), { method: 'DELETE' });
        queries.invalidate((key) => key === path || key === '/agent-connections');
        setRevokingId(undefined);
      })}>Confirm revoke</button>
      <ActionResult {...action} />
    </Dialog>}
    <details className="legacy-setup" open={legacySetup} onToggle={(e) => showLegacySetup(e.currentTarget.open)}>
      <summary>Set up a legacy single-project client</summary>
    <Panel title="Single-project setup">
      <label>Workspace<select value={workspace?.id ?? ''} onChange={(event) => {
        setWorkspaceId(event.target.value);
        setProjectId('');
      }}><option value="">Select a workspace</option>{workspaces.map((entry) =>
        <option key={entry.id} value={entry.id}>{entry.name}</option>)}</select></label>
      {workspace && <><Feedback {...projects} /><label>Project<select value={project?.id ?? ''} onChange={(event) => setProjectId(event.target.value)}>
        <option value="">Select a project</option>{visibleProjects.map((entry) =>
          <option key={entry.id} value={entry.id}>{entry.name}</option>)}</select></label></>}
    </Panel>
    {workspace && base && project && <AgentConnections key={project.id} base={base + '/' + encodeURIComponent(project.id)}
      workspaceId={workspace.id} projectId={project.id} available={Boolean(project.mcp_available)} />}
    </details>
  </>;
}
