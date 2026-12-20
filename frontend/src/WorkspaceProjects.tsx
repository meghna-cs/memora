import { useState } from 'react';
import { ArrowLeft, ArrowUpRight, Plus } from 'lucide-react';
import { Link } from 'react-router-dom';
import { api, date, queries, useApi } from './api';
import { ActionResult, Dialog, Feedback, Panel, useAction, values } from './components';
import { workspacePath, workspaceProjectPath } from './routes';
import { WorkspaceMemory } from './WorkspaceMemory';

interface WorkspaceProjectInfo {
  id: string;
  name: string;
  repository_url: string | null;
  archived_at: string | null;
  provider_status: 'pending_provisioning' | 'ready';
  memory_configured?: boolean;
}

function refreshProjects(base: string, project: WorkspaceProjectInfo) {
  const detail = `${base}/${encodeURIComponent(project.id)}`;
  queries.invalidate((path) => path === base || path === detail,
    (previous, path) => path === detail ? project : previous);
}

function MemoryStatus({ project }: { project: WorkspaceProjectInfo }) {
  return <span className={`tag${project.memory_configured ? '' : ' amber'}`}>
    {project.provider_status === 'ready' ? 'Project memory ready'
      : project.memory_configured ? 'Demo key configured' : 'Pending provisioning'}
  </span>;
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

export function WorkspaceProjects({ workspaceId, projectId, canManage }: {
  workspaceId: string; projectId?: string; canManage: boolean;
}) {
  const base = `/workspaces/${encodeURIComponent(workspaceId)}/projects`;
  const endpoint = projectId ? `${base}/${encodeURIComponent(projectId)}` : null;
  const list = useApi<WorkspaceProjectInfo[]>(endpoint ? null : base);
  const detail = useApi<WorkspaceProjectInfo>(endpoint);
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
      <Link className="button small" to={workspacePath(workspaceId)}><ArrowLeft size={15} /> Back to projects</Link>
      <Panel title={project?.name ?? 'Project details'} action={project && canManage && <div className="actions">
        <button className="button" onClick={() => { setNotice(''); setEditing(true); }}>Edit project</button>
        <button className="button" disabled={action.pending} onClick={() => setArchived(!project.archived_at)}>
          {project.archived_at ? 'Restore project' : 'Archive project'}
        </button>
      </div>}>
        <Feedback {...detail} />
        <ActionResult error={action.error} notice={notice || action.notice} />
        {project && <>
          <dl className="kv">
            <dt>Status</dt><dd>{project.archived_at ? `Archived ${date(project.archived_at)}` : 'Active'}</dd>
            <dt>Repository</dt><dd>{project.repository_url
              ? <a className="project-repository" href={project.repository_url} target="_blank" rel="noreferrer">{project.repository_url}</a>
              : 'No repository linked'}</dd>
            <dt>Geniffy</dt><dd><MemoryStatus project={project} /></dd>
          </dl>
          {!project.memory_configured && <p className="muted">Project memory requires a dedicated Geniffy space and scoped credential.</p>}
        </>}
      </Panel>
      {endpoint && project?.memory_configured && !detail.error && <WorkspaceMemory key={endpoint} endpoint={endpoint} />}
    </> : <Panel title="Projects" action={canManage && <button className="button primary" onClick={() => {
      setNotice(''); setEditing(true);
    }}><Plus size={16} /> Create project</button>}>
      <ActionResult error="" notice={notice} />
      <Feedback {...list} empty={list.data?.length === 0 ? 'This workspace has no projects yet.' : undefined} />
      {!!list.data?.length && <ul className="records">{list.data.map((item) => <li key={item.id}>
        <Link to={workspaceProjectPath(workspaceId, item.id)}><strong>{item.name}</strong>
          <div className="record-meta"><span className="tag">{item.archived_at ? 'Archived' : 'Active'}</span>
            <MemoryStatus project={item} /><ArrowUpRight size={15} aria-hidden="true" /></div>
        </Link>
      </li>)}</ul>}
    </Panel>}
    {editing && (!projectId || project) && <ProjectForm base={base} project={project} close={() => setEditing(false)}
      saved={() => { setEditing(false); setNotice(project ? 'Project updated.' : 'Project created.'); }} />}
  </>;
}
