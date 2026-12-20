import { useState } from 'react';
import { ArrowUpRight, Boxes, ChevronRight, Copy, Plus, RefreshCw } from 'lucide-react';
import { Link } from 'react-router-dom';
import { api, date, queries, useApi } from './api';
import { ActionResult, Dialog, Feedback, Heading, Panel, StatusTag, useAction, values } from './components';
import { workspacePath, workspaceProjectPath } from './routes';
import { WorkspaceMemory } from './WorkspaceMemory';

interface WorkspaceProjectInfo {
  id: string;
  name: string;
  repository_url: string | null;
  archived_at: string | null;
  provider_status: 'pending_provisioning' | 'ready';
  memory_configured?: boolean;
  mcp_available?: boolean;
  memory_setup?: 'waiting' | 'retrying' | 'needs_attention';
}

function refreshProjects(base: string, project: WorkspaceProjectInfo) {
  const detail = `${base}/${encodeURIComponent(project.id)}`;
  queries.invalidate((path) => path === base || path === detail,
    (previous, path) => path === detail ? project : previous);
}

function MemoryStatus({ project }: { project: WorkspaceProjectInfo }) {
  return <span className={`tag ${project.archived_at ? '' : project.memory_configured ? 'mint' : 'amber'}`}>
    {project.archived_at ? 'Memory paused' : project.provider_status === 'ready' ? 'Project memory ready'
      : project.memory_configured ? 'Demo key configured' : 'Pending provisioning'}
  </span>;
}

interface McpConnection { id: string; expires_at: number; connected_at: number | null }

function ProjectMcp({ base, workspaceId, projectId }: { base: string; workspaceId: string; projectId: string }) {
  const [grant, setGrant] = useState<McpConnection & { token: string }>();
  const [removing, setRemoving] = useState<McpConnection>();
  const path = `${base}/mcp-credentials`;
  const connections = useApi<McpConnection[]>(path);
  const action = useAction();
  const denied = connections.errorStatus !== undefined && [401, 403, 404].includes(connections.errorStatus);
  const suffix = projectId.replaceAll('-', '');
  const variable = `MEMORA_MCP_${suffix.toUpperCase()}`;
  const url = `${window.location.origin}/api/mcp/${encodeURIComponent(workspaceId)}/${encodeURIComponent(projectId)}`;
  const config = `[mcp_servers.memora_${suffix}]\nurl = ${JSON.stringify(url)}\nbearer_token_env_var = "${variable}"`;
  return <Panel title="Connect Codex in VS Code" description="Give Codex access to this project’s memory across chats.">
    {denied ? <Feedback error={connections.error} /> : <>
      <div className="mcp-layout">
        <ol className="instruction-list">
          <li>Open Codex settings in VS Code and add this entry to your user <code>config.toml</code>.</li>
          <li>Create a connection token below and set it as <code>{variable}</code> in the environment that starts VS Code.</li>
          <li>Restart VS Code from that environment. Open Codex and use <code>/mcp</code> to verify the connection.</li>
        </ol>
        <div className="form mcp-config"><label>Codex configuration<textarea readOnly rows={3} value={config} /></label>
          <div className="actions"><button className="button" disabled={action.pending} onClick={() => void action.run(() => navigator.clipboard.writeText(config), 'Configuration copied.')}><Copy size={15} aria-hidden="true" /> Copy configuration</button>
          <button className="button primary" disabled={action.pending} onClick={() => void action.run(async () => {
            setGrant(await api<McpConnection & { token: string }>(`${base}/mcp-credential`, { method: 'POST' }));
            queries.invalidate((key) => key === path);
          })}>Create connection token</button></div>
          {grant && <div className="token-handoff">
            <button className="button" disabled={action.pending} onClick={() => void action.run(() => navigator.clipboard.writeText(grant.token), 'Token copied.')}><Copy size={15} aria-hidden="true" /> Copy connection token</button>
            <p className="muted">Expires by {date(new Date(grant.expires_at * 1000).toISOString())}. Keep the token out of configuration files and source control.</p>
          </div>}
          {!removing && <ActionResult {...action} />}
        </div>
      </div>
      <div className="tool-history">
        <div className="panel-head"><h3>Active connections</h3><button className="button small" disabled={connections.loading || connections.refreshing}
          onClick={() => queries.invalidate((key) => key === path)}><RefreshCw size={14} aria-hidden="true" /> Refresh connection status</button></div>
        <Feedback {...connections} empty={connections.data?.length === 0 ? 'No active connection tokens.' : undefined} />
        {!!connections.data?.length && <ul className="records" aria-label="Codex connections">
          {connections.data.map((entry) => <li className="compact-row" key={entry.id}>
            <div>{entry.connected_at ? <><StatusTag value="connected" /> <small>Last handshake {date(new Date(entry.connected_at * 1000).toISOString())}</small></> : <span className="tag amber">Waiting for Codex</span>}
              <small className="connection-expiry">Expires {date(new Date(entry.expires_at * 1000).toISOString())}</small></div>
            <button className="button small" disabled={action.pending} onClick={() => setRemoving(entry)}>Revoke token</button>
          </li>)}
        </ul>}
      </div>
      {removing && <Dialog title="Revoke Codex connection?" close={() => setRemoving(undefined)}>
        <p>Codex will need a new token to use this connection again.</p>
        <button className="button" disabled={action.pending} onClick={() => void action.run(async () => {
          await api(`${path}/${encodeURIComponent(removing.id)}`, { method: 'DELETE' });
          queries.invalidate((key) => key === path,
            (previous) => (previous as McpConnection[] | undefined)?.filter((entry) => entry.id !== removing.id));
          if (grant?.id === removing.id) setGrant(undefined);
          setRemoving(undefined);
        }, 'Connection token revoked.')}>Confirm revoke</button>
        <ActionResult error={action.error} notice="" />
      </Dialog>}
    </>}
  </Panel>;
}

function ProjectForm({ base, project, close, saved }: {
  base: string; project?: WorkspaceProjectInfo; close: () => void; saved: () => void;
}) {
  const action = useAction();
  const title = project ? 'Edit project' : 'Create project';
  return <Dialog title={title} close={close}>
    <form className="form" onSubmit={(event) => {
      const { name, repository_url } = values(event);
      void action.run(async () => {
        const result = await api<WorkspaceProjectInfo>(project ? `${base}/${encodeURIComponent(project.id)}` : base, {
          method: project ? 'PATCH' : 'POST',
          body: JSON.stringify({ name, repository_url: repository_url.trim() || null }),
        });
        refreshProjects(base, result);
        saved();
      });
    }}>
      <label>Project name<input name="name" required maxLength={200} defaultValue={project?.name} /></label>
      <label>Repository URL (optional)<input type="url" name="repository_url" maxLength={2083}
        defaultValue={project?.repository_url ?? ''} placeholder="https://github.com/your-team/project" /></label>
      <button className="button primary" disabled={action.pending}>{action.pending ? 'Saving…' : title}</button>
      <ActionResult {...action} />
    </form>
  </Dialog>;
}

export function WorkspaceProjects({ workspaceId, workspaceName, projectId, canManage }: {
  workspaceId: string; workspaceName: string; projectId?: string; canManage: boolean;
}) {
  const base = `/workspaces/${encodeURIComponent(workspaceId)}/projects`;
  const endpoint = projectId ? `${base}/${encodeURIComponent(projectId)}` : null;
  const list = useApi<WorkspaceProjectInfo[]>(endpoint ? null : base);
  const [memoryRevision, setMemoryRevision] = useState(0);
  const detail = useApi<WorkspaceProjectInfo>(endpoint, memoryRevision);
  const [editing, setEditing] = useState(false);
  const [notice, setNotice] = useState('');
  const action = useAction();
  const project = detail.data;

  function setArchived(archive: boolean) {
    if (!endpoint) return;
    setNotice('');
    void action.run(async () => {
      const result = await api<WorkspaceProjectInfo>(`${endpoint}/${archive ? 'archive' : 'restore'}`, { method: 'POST' });
      refreshProjects(base, result);
    }, archive ? 'Project archived.' : 'Project restored.');
  }

  return <>
    {projectId ? <>
      <nav className="project-breadcrumbs" aria-label="Project breadcrumbs">
        <Link className="breadcrumb-link" to={workspacePath()}>All workspaces</Link>
        <ChevronRight size={14} aria-hidden="true" />
        <Link className="breadcrumb-link" to={workspacePath(workspaceId)} aria-label={`${workspaceName} · Back to projects`}>{workspaceName}</Link>
      </nav>
      <Heading title={project?.name ?? 'Project details'} subtitle="Project settings, engineering memory, and agent connections." action={project && canManage && <div className="actions">
        <button className="button" onClick={() => { setNotice(''); setEditing(true); }}>Edit project</button>
        <button className="button" disabled={action.pending} onClick={() => setArchived(!project.archived_at)}>
          {project.archived_at ? 'Restore project' : 'Archive project'}
        </button>
      </div>} />
      <Panel title="Project details">
        <Feedback {...detail} />
        <ActionResult error={action.error} notice={notice || action.notice} />
        {project && <>
          <dl className="kv project-metadata">
            <dt>Status</dt><dd><StatusTag value={project.archived_at ? 'archived' : 'active'} />{project.archived_at && <small> {date(project.archived_at)}</small>}</dd>
            <dt>Repository</dt><dd>{project.repository_url
              ? <a className="project-repository" href={project.repository_url} target="_blank" rel="noreferrer">{project.repository_url}</a>
              : 'No repository linked'}</dd>
            <dt>Geniffy</dt><dd><MemoryStatus project={project} /></dd>
          </dl>
          {!project.memory_configured && !project.archived_at && <div className="tool-history">
            {project.memory_setup === 'retrying' && <p className="muted">Memory setup will retry automatically.</p>}
            {project.memory_setup === 'needs_attention' && <p className="muted">Memory setup needs operator attention.</p>}
            <button className="button small" onClick={() => setMemoryRevision((value) => value + 1)}>Check memory status</button>
          </div>}
        </>}
      </Panel>
      {endpoint && project?.memory_configured && !project.archived_at && <WorkspaceMemory key={endpoint} endpoint={endpoint} />}
      {endpoint && project?.mcp_available && !project.archived_at && <ProjectMcp base={endpoint} workspaceId={workspaceId} projectId={projectId} />}
    </> : <Panel title="Projects" action={canManage && <button className="button primary" onClick={() => {
      setNotice(''); setEditing(true);
    }}><Plus size={16} /> Create project</button>}>
      <ActionResult error="" notice={notice} />
      <Feedback {...list} empty={list.data?.length === 0 ? 'This workspace has no projects yet.' : undefined} />
      {!!list.data?.length && <ul className="project-cards">{list.data.map((item) => <li key={item.id}>
        <Link to={workspaceProjectPath(workspaceId, item.id)}><div className="project-card-head"><Boxes size={18} aria-hidden="true" /><ArrowUpRight size={15} aria-hidden="true" /></div>
          <strong>{item.name}</strong><small>{item.repository_url ? item.repository_url.replace(/^https?:\/\//, '') : 'No repository linked'}</small>
          <div className="project-card-status"><StatusTag value={item.archived_at ? 'archived' : 'active'} /><MemoryStatus project={item} /></div>
        </Link>
      </li>)}</ul>}
    </Panel>}
    {editing && (!projectId || project) && <ProjectForm base={base} project={project} close={() => setEditing(false)}
      saved={() => { setEditing(false); setNotice(project ? 'Project updated.' : 'Project created.'); }} />}
  </>;
}
