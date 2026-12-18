import { useState } from 'react';
import { ArrowLeft, ArrowUpRight, Layers3, Network, Plus } from 'lucide-react';
import { Link, NavLink, useMatch, useNavigate, useParams } from 'react-router-dom';
import { api, date, queries, useApi } from './api';
import type { DashboardAccount } from './App';
import { ActionResult, Dialog, Feedback, Heading, Panel, StatusTag, useAction, values } from './components';
import { dashboardPath, workspaceMembersPath, workspacePath } from './routes';
import { WorkspaceProjects } from './WorkspaceProjects';
import { WorkspaceMembers } from './WorkspaceMembers';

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
  const membersPage = useMatch('/app/workspaces/:workspaceId/members');
  const navigate = useNavigate();
  const list = useApi<WorkspaceInfo[]>('/workspaces');
  const detail = useApi<WorkspaceInfo>(workspaceId ? `/workspaces/${encodeURIComponent(workspaceId)}` : null);
  const [dialog, setDialog] = useState<'create' | 'rename'>();
  const selected = detail.data;
  const canRename = selected?.role === 'owner' || selected?.role === 'admin';
  const openWorkspace = (workspace: WorkspaceInfo) => {
    setDialog(undefined);
    navigate(workspacePath(workspace.id));
  };

  return <div className="shell workspace-area">
    <a className="skip-link" href="#workspace-content">Skip to content</a>
    <aside className="sidebar">
      <Link className="brand" to={workspacePath()}><span className="brand-icon"><Network size={22} /></span>
        <div>MEMORA<small>Engineering Memory</small></div></Link>
      <nav aria-label="Main navigation">
        <NavLink to={workspacePath()}><Layers3 size={17} />Workspaces</NavLink>
        {demoAccess && <Link to={dashboardPath()}>Local demo</Link>}
      </nav>
    </aside>
    <div className="workspace">
      <div className="topbar workspace-controls">
        <label>Current workspace <select value={list.data?.some((workspace) => workspace.id === workspaceId) ? workspaceId : ''}
          disabled={!list.data?.length} onChange={(event) => navigate(workspacePath(event.target.value || undefined))}>
          <option value="">All workspaces</option>
          {list.data?.map((workspace) => <option key={workspace.id} value={workspace.id}>{workspace.name}</option>)}
        </select></label>
        <div className="workspace-account"><small>{account.email}</small>{account.action}</div>
      </div>
      <main id="workspace-content">
        {account.error && <Feedback error={account.error} />}
        {workspaceId ? <>
          <Link className="button small" to={workspacePath()}><ArrowLeft size={15} /> All workspaces</Link>
          <Heading title={selected?.name ?? 'Workspace details'} subtitle="Workspace membership and settings."
            action={canRename && <button className="button" onClick={() => setDialog('rename')}>Rename workspace</button>} />
          <Feedback {...detail} />
          {selected && <nav aria-label="Workspace navigation" className="actions">
            <NavLink className="button small" end to={workspacePath(selected.id)}>Workspace projects</NavLink>
            <NavLink className="button small" to={workspaceMembersPath(selected.id)}>Members and invitations</NavLink>
          </nav>}
          {selected && !projectId && !membersPage && <Panel title="Workspace information">
            <dl className="kv"><dt>Your role</dt><dd><StatusTag value={selected.role} /></dd>
              <dt>Created</dt><dd>{date(selected.created_at)}</dd><dt>Last updated</dt><dd>{date(selected.updated_at)}</dd></dl>
          </Panel>}
          {selected && (membersPage ? <WorkspaceMembers key={selected.id} workspaceId={selected.id} role={selected.role} />
            : <WorkspaceProjects key={`${selected.id}/${projectId ?? ''}`} workspaceId={selected.id}
              projectId={projectId} canManage={canRename} />)}
        </> : <>
          <Heading title="Workspaces" subtitle="Create a workspace or choose one you belong to."
            action={<button className="button primary" onClick={() => setDialog('create')}><Plus size={16} /> Create workspace</button>} />
          <Panel title="Your workspaces">
            <Feedback {...list} empty={list.data?.length === 0 ? 'You do not belong to any workspaces yet.' : undefined} />
            {!!list.data?.length && <ul className="records">{list.data.map((workspace) => <li key={workspace.id}>
              <Link to={workspacePath(workspace.id)}><strong>{workspace.name}</strong>
                <div className="record-meta"><StatusTag value={workspace.role} /><ArrowUpRight size={15} aria-hidden="true" /></div>
              </Link>
            </li>)}</ul>}
          </Panel>
        </>}
        <p className="muted">Existing demo projects remain in the local demo.</p>
      </main>
    </div>
    {(dialog === 'create' || (dialog === 'rename' && selected)) && <WorkspaceNameDialog
      workspace={dialog === 'rename' ? selected : undefined} close={() => setDialog(undefined)} saved={openWorkspace} />}
  </div>;
}
