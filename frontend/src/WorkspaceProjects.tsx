import { useState } from 'react';
import { ArrowUpRight, Boxes, Plus } from 'lucide-react';
import { Link, Navigate, Route, Routes, useLocation } from 'react-router-dom';
import { api, date, ProjectMemoryAvailability, queries, useApi } from './api';
import type { QueryState } from './query-cache';
import { ActionResult, Dialog, Feedback, Heading, Panel, StatusTag, useAction, values } from './components';
import { ProjectRouteContext, ProjectViewContext, workspaceProjectPath } from './routes';
import { WorkspaceMemory } from './WorkspaceMemory';
import { Analytics, Overview, Review } from './pages';
import { Explorer, FactDetail, Handoffs, MemoryDetail, Recall } from './workflows';
import { WorkflowStudio } from './studio';

export interface WorkspaceProjectInfo {
  id: string;
  name: string;
  repository_url: string | null;
  archived_at: string | null;
  provider_status: 'pending_provisioning' | 'ready';
  memory_configured?: boolean;
  mcp_available?: boolean;
  memory_setup?: 'queued' | 'provisioning' | 'retrying' | 'needs_attention';
  memory_blocker?: keyof typeof memoryBlockers;
}

const memoryBlockers = {
  credential_missing: 'No active Geniffy credential is registered for this project.',
  space_mismatch: 'The credential does not match this project’s reserved space.',
  expiry_missing: 'The credential is missing its expiry or operator cutoff.',
  credential_expired: 'The credential has expired or reached its operator cutoff.',
  secret_missing: 'The registered credential secret is unavailable.',
  secret_unreadable: 'The stored credential could not be verified or decrypted.',
};

function ProjectAccess({ endpoint, workspaceId }: { endpoint: string; workspaceId: string }) {
  const path = `${endpoint}/access`;
  const grants = useApi<string[]>(path);
  const members = useApi<{ user_id: string; email: string; role: string }[]>(`/workspaces/${encodeURIComponent(workspaceId)}/members`);
  const action = useAction();
  const collaborators = members.data?.filter((member) => member.role === 'member');
  return <Panel title="Project access" description="Workspace owners and admins already have access. Grant other members access to this project individually.">
    <Feedback {...members} />
    <Feedback {...grants} empty={collaborators?.length === 0 ? 'There are no workspace members to grant access to.' : undefined} />
    {grants.data && <ul className="records">{collaborators?.map((member) => {
      const granted = grants.data?.includes(member.user_id);
      return <li key={member.user_id} className="compact-row"><span>{member.email}</span>
        <button className="button small" disabled={action.pending} onClick={() => void action.run(async () => {
          await api(`${path}/${encodeURIComponent(member.user_id)}`, { method: granted ? 'DELETE' : 'PUT' });
          queries.invalidate((key) => key === path);
        }, granted ? 'Project access removed.' : 'Project access granted.')}>
          {granted ? 'Remove access' : 'Grant access'}
        </button>
      </li>;
    })}</ul>}
    <ActionResult {...action} />
  </Panel>;
}

function refreshProjects(base: string, project: WorkspaceProjectInfo) {
  const detail = `${base}/${encodeURIComponent(project.id)}`;
  queries.invalidate((path) => path === base || path === detail,
    (previous, path) => path === detail ? project : previous);
}

function MemoryStatus({ project }: { project: WorkspaceProjectInfo }) {
  const setup = {
    queued: 'Queued',
    provisioning: 'Provisioning',
    retrying: 'Retrying',
    needs_attention: 'Needs attention',
  };
  return <span className={`tag ${project.archived_at ? '' : project.memory_configured ? 'mint' : 'amber'}`}>
    {project.archived_at ? 'Memory paused' : project.provider_status === 'ready' ? 'Project memory ready'
      : project.memory_configured ? 'Demo key configured'
        : project.memory_setup ? setup[project.memory_setup] : 'Pending provisioning'}
  </span>;
}

function ProjectForm({ base, project, close, saved }: {
  base: string; project?: WorkspaceProjectInfo; close: () => void; saved: () => void;
}) {
  const action = useAction();
  const title = project ? 'Edit project' : 'Create project';
  const submitLabel = project ? 'Save' : 'Create project';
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
      <button className="button primary" disabled={action.pending}>{action.pending ? 'Saving…' : submitLabel}</button>
      <ActionResult {...action} />
    </form>
  </Dialog>;
}

export function WorkspaceProjects({ workspaceId, projectId, canManage, list, detail, refreshMemory }: {
  workspaceId: string; projectId?: string; canManage: boolean;
  list: QueryState<WorkspaceProjectInfo[]>; detail: QueryState<WorkspaceProjectInfo>; refreshMemory: () => void;
}) {
  const workspace = `/workspaces/${encodeURIComponent(workspaceId)}`;
  const base = `${workspace}/projects`;
  const endpoint = projectId ? `${base}/${encodeURIComponent(projectId)}` : null;
  const { pathname } = useLocation();
  const [viewState] = useState(() => new Map<string, string>());
  const [editing, setEditing] = useState(false);
  const [notice, setNotice] = useState('');
  const action = useAction();
  const project = detail.data;
  const root = projectId ? workspaceProjectPath(workspaceId, projectId) : '';
  const overview = pathname.replace(/\/$/, '') === root;
  const memoryAvailable = Boolean(project?.memory_configured && !project.archived_at);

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
      <Heading context title={project?.name ?? 'Project details'} subtitle="Project settings and engineering memory." action={project && endpoint && <div className="actions">
        <button className="button" onClick={() => queries.refreshActive((path) =>
          path === workspace || path === base ||
          path === endpoint || path.startsWith(`${endpoint}/`))}>Refresh project data</button>
        {canManage && <>
          <button className="button" onClick={() => { setNotice(''); setEditing(true); }}>Edit project</button>
          <button className="button" disabled={action.pending} onClick={() => setArchived(!project.archived_at)}>
            {project.archived_at ? 'Restore project' : 'Archive project'}
          </button>
        </>}
      </div>} />
      {!project ? <Panel title="Project details"><Feedback {...detail} /></Panel> : <>
        <Feedback {...detail} />
        <ActionResult error={action.error} notice={notice || action.notice} />
        {overview && <dl className="project-summary" aria-label="Project details">
          <div><dt>Status</dt><dd><StatusTag value={project.archived_at ? 'archived' : 'active'} />{project.archived_at && <small> {date(project.archived_at)}</small>}</dd></div>
          <div><dt>Geniffy</dt><dd><MemoryStatus project={project} /></dd></div>
          <div><dt>Repository</dt><dd>{project.repository_url
            ? <a className="project-repository" href={project.repository_url} target="_blank" rel="noreferrer">{project.repository_url}</a>
            : 'No repository linked'}</dd></div>
        </dl>}
      </>}
      {project && !memoryAvailable && <div className="actions tool-history" role="status">
        <p className="muted">{project.archived_at ? 'Memory is paused while this project is archived.' :
          project.memory_setup === 'queued' ? 'Project memory setup is queued.' :
          project.memory_setup === 'provisioning' ? 'MEMORA is setting up this project’s memory.' :
          project.memory_blocker ? memoryBlockers[project.memory_blocker] : 'Geniffy memory is disconnected for this project.'}</p>
        {project.memory_setup === 'retrying' && <p className="muted">Memory setup is waiting to retry.</p>}
        {project.memory_setup === 'needs_attention' && <p className="muted">Memory setup needs operator attention.</p>}
        {!project.archived_at && <button className="button small" disabled={detail.refreshing}
          onClick={refreshMemory}>Check memory status</button>}
      </div>}
      {endpoint && project && <ProjectRouteContext.Provider value={root}>
        <ProjectViewContext.Provider value={viewState}>
        <ProjectMemoryAvailability.Provider value={memoryAvailable}>
        <Routes>
          {canManage && <Route path="access" element={<ProjectAccess endpoint={endpoint} workspaceId={workspaceId} />} />}
            <Route index element={<Overview project={project} base={endpoint}
              memoryTools={<WorkspaceMemory key={endpoint} endpoint={endpoint} />} />} />
            <Route path="memory" element={<Explorer key="explorer" base={endpoint} />} />
            <Route path="records" element={<Explorer key="records" base={endpoint} section="records" />} />
            <Route path="memory/:id" element={<MemoryDetail base={endpoint} />} />
            <Route path="facts" element={<Explorer key="facts" base={endpoint} section="learned" />} />
            <Route path="facts/:id" element={<FactDetail base={endpoint} />} />
            <Route path="search" element={<Recall base={endpoint} />} />
            <Route path="review" element={<Review base={endpoint} canDecide={canManage} />} />
            <Route path="handoffs" element={<Handoffs base={endpoint} />} />
            <Route path="handoffs/:id" element={<MemoryDetail base={endpoint} />} />
            <Route path="analytics" element={<Analytics base={endpoint} />} />
            <Route path="workflows" element={<WorkflowStudio base={endpoint} />} />
            <Route path="workflows/:kind" element={<WorkflowStudio base={endpoint} />} />
            <Route path="connections" element={<Navigate to="/app/agent-connections" replace />} />
            <Route path="*" element={<Feedback empty="This project page could not be found." />} />
        </Routes>
        </ProjectMemoryAvailability.Provider>
        </ProjectViewContext.Provider>
      </ProjectRouteContext.Provider>}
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
