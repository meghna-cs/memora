import { useEffect, useState } from 'react';
import { ArrowRight, Layers3, Plus } from 'lucide-react';
import { Link, NavLink, useMatch, useNavigate, useParams } from 'react-router-dom';
import { api, date, queries, useApi } from './api';
import type { DashboardAccount } from './App';
import { ActionResult, Dialog, Feedback, Heading, StatusTag, useAction, values } from './components';
import { workspaceMembersPath, workspacePath, workspaceProjectPath } from './routes';
import { WorkspaceProjects } from './WorkspaceProjects';
import type { WorkspaceProjectInfo } from './WorkspaceProjects';
import { AccountAgentConnections } from './AccountAgentConnections';
import { WorkspaceMembers } from './WorkspaceMembers';
import { WorkspaceBreadcrumbs } from './WorkspaceBreadcrumbs';
import { WorkspaceSidebar } from './WorkspaceSidebar';

interface WorkspaceInfo {
  id: string;
  name: string;
  slug: string;
  role: 'owner' | 'admin' | 'member';
  created_at: string;
  updated_at: string;
}

function WorkspaceNameDialog({ workspace, close, saved }: {
  workspace?: WorkspaceInfo;
  close: () => void;
  saved: (workspace: WorkspaceInfo) => void;
}) {
  const action = useAction();
  const title = workspace ? 'Rename workspace' : 'Create workspace';
  return <Dialog title={title} close={close}>
    <form className="form" onSubmit={(event) => {
      const { name } = values(event);
      void action.run(async () => {
        const endpoint = workspace ? `/workspaces/${encodeURIComponent(workspace.id)}` : '/workspaces';
        const result = await api<WorkspaceInfo>(endpoint, {
          method: workspace ? 'PATCH' : 'POST', body: JSON.stringify({ name }),
        });
        queries.invalidate((path) => path === '/workspaces' || path === endpoint,
          (previous, path) => path !== '/workspaces' ? result : previous);
        saved(result);
      });
    }}>
      <label>Workspace name<input name="name" required maxLength={200} defaultValue={workspace?.name} /></label>
      <button className="button primary" disabled={action.pending}>{action.pending ? 'Saving…' : title}</button>
      <ActionResult {...action} />
    </form>
  </Dialog>;
}

export function Workspaces({ account, demoAccess }: { account: DashboardAccount; demoAccess: boolean }) {
  const { workspaceId, projectId } = useParams();
  const agentPage = useMatch('/app/agent-connections');
  const membersPage = useMatch('/app/workspaces/:workspaceId/members');
  const navigate = useNavigate();
  const list = useApi<WorkspaceInfo[]>('/workspaces');
  const detail = useApi<WorkspaceInfo>(workspaceId ? `/workspaces/${encodeURIComponent(workspaceId)}` : null);
  const selected = detail.data;
  const workspaceDenied = detail.errorStatus !== undefined && [401, 403, 404].includes(detail.errorStatus);
  // Each endpoint authorizes independently. Render project content only after
  // the workspace request confirms access.
  const projectBase = workspaceId && !membersPage && !workspaceDenied
    ? `/workspaces/${encodeURIComponent(workspaceId)}/projects` : null;
  const [memoryRevision, setMemoryRevision] = useState(0);
  const [projectListRevision, setProjectListRevision] = useState(0);
  const projects = useApi<WorkspaceProjectInfo[]>(projectBase, projectListRevision);
  const project = useApi<WorkspaceProjectInfo>(projectBase && projectId ? `${projectBase}/${encodeURIComponent(projectId)}` : null, memoryRevision);
  const setup = project.error ? undefined : project.data?.memory_setup;
  const listPending = !projectId && !projects.error && Boolean(projects.data?.some(({ memory_setup }) =>
    memory_setup === 'queued' || memory_setup === 'provisioning' || memory_setup === 'retrying'));
  useEffect(() => {
    if (setup !== 'queued' && setup !== 'provisioning' && setup !== 'retrying') return;
    const timer = window.setInterval(() => {
      if (document.visibilityState === 'visible') setMemoryRevision((revision) => revision + 1);
    }, 10000);
    return () => window.clearInterval(timer);
  }, [projectId, setup]);
  useEffect(() => {
    if (!listPending) return;
    const timer = window.setInterval(() => {
      if (document.visibilityState === 'visible') setProjectListRevision((revision) => revision + 1);
    }, 10000);
    return () => window.clearInterval(timer);
  }, [projectBase, listPending]);
  const [dialog, setDialog] = useState<'create' | 'rename'>();
  const canRename = selected?.role === 'owner' || selected?.role === 'admin';
  const openWorkspace = (workspace: WorkspaceInfo) => {
    setDialog(undefined);
    navigate(workspacePath(workspace.id));
  };
  const projectDenied = project.errorStatus !== undefined && [401, 403, 404].includes(project.errorStatus);
  const createWorkspace = () => setDialog('create');

  return <div className="shell workspace-area">
    <a className="skip-link" href="#workspace-content">Skip to content</a>
    <WorkspaceSidebar projectRoot={selected && project.data ? workspaceProjectPath(selected.id, project.data.id) : undefined}
      canManage={canRename} demoAccess={demoAccess} account={account} />
    <div className="workspace">
      <div className="topbar workspace-topbar">
        {agentPage ? <Link to={workspacePath()}>All workspaces</Link> : <WorkspaceBreadcrumbs nested={Boolean(workspaceId)} workspace={selected} canManage={canRename}
          project={projectId ? project.data ?? { id: projectId, name: projectDenied ? 'Project unavailable' : 'Project details' } : undefined}
          workspaces={(list.data ?? []).map((workspace) => ({ ...workspace, annotation: workspace.role }))}
          projects={(projects.data ?? []).filter((item) => !projectDenied || item.id !== projectId)
            .map((item) => ({ ...item, annotation: item.archived_at ? 'archived' : undefined }))} />}
      </div>
      <main id="workspace-content" tabIndex={-1}>
        {account.error && <Feedback error={account.error} />}
        {agentPage ? <><Feedback {...list} /><AccountAgentConnections workspaces={list.error ? [] : list.data ?? []} /></> : workspaceId ? <>
          {!projectId && <>
            <Heading context key={workspaceId} title={selected?.name ?? 'Workspace details'} subtitle={membersPage ? 'Manage the people who can access this workspace.' : 'Projects in this workspace share access with its members.'}
              action={canRename && <button className="button" onClick={() => setDialog('rename')}>Rename workspace</button>} />
          </>}
          <Feedback {...detail} />
          {selected && !projectId && <nav aria-label="Workspace navigation" className="actions section-nav">
            <NavLink className="button small" end to={workspacePath(selected.id)}>Workspace projects</NavLink>
            <NavLink className="button small" to={workspaceMembersPath(selected.id)}>Members and invitations</NavLink>
            <StatusTag value={selected.role} />
          </nav>}
          {selected && (membersPage ? <WorkspaceMembers key={selected.id} workspaceId={selected.id} role={selected.role} />
            : <WorkspaceProjects key={`${selected.id}/${projectId ?? ''}`} workspaceId={selected.id}
              projectId={projectId} canManage={canRename} list={projects} detail={project}
              refreshMemory={() => setMemoryRevision((value) => value + 1)} />)}
          {selected && !projectId && !membersPage && <details className="disclosure workspace-metadata">
            <summary>Workspace information</summary>
            <dl className="kv"><dt>Created</dt><dd>{date(selected.created_at)}</dd><dt>Last updated</dt><dd>{date(selected.updated_at)}</dd></dl>
          </details>}
        </> : <section className="workspace-landing" aria-labelledby="workspace-landing-title">
          <div className="heading context-heading workspace-landing-heading">
            <div><h1 id="workspace-landing-title">Workspaces</h1><p>Open a workspace to manage its engineering projects and shared memory.</p></div>
            {list.data?.length !== 0 && <button className="button primary" onClick={createWorkspace}><Plus size={16} /> Create workspace</button>}
          </div>
          <Feedback {...list} />
          {list.data?.length === 0 && <div className="workspace-empty">
            <div className="workspace-tile-icon"><Layers3 size={22} aria-hidden="true" /></div>
            <div><h2>Create your first workspace</h2><p>You do not belong to any workspaces yet. Create one to organize projects and invite teammates.</p></div>
            <button className="button primary" onClick={createWorkspace}><Plus size={16} /> Create workspace</button>
          </div>}
          {!!list.data?.length && <ul className="workspace-grid" aria-label="Your workspaces">
            {list.data.map((workspace) => <li key={workspace.id}>
              <Link className="workspace-tile" to={workspacePath(workspace.id)}>
                <div className="workspace-tile-top"><div className="workspace-tile-icon"><Layers3 size={20} aria-hidden="true" /></div>
                  <StatusTag value={workspace.role} /></div>
                <h2>{workspace.name}</h2>
                <span className="workspace-tile-action">Open workspace <ArrowRight size={16} aria-hidden="true" /></span>
              </Link>
            </li>)}
          </ul>}
        </section>}
      </main>
    </div>
    {(dialog === 'create' || (dialog === 'rename' && selected)) && <WorkspaceNameDialog
      workspace={dialog === 'rename' ? selected : undefined} close={() => setDialog(undefined)} saved={openWorkspace} />}
  </div>;
}
