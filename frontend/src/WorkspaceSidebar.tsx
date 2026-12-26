import { useEffect, useRef, useState } from 'react';
import type { DashboardAccount } from './App';
import {
  BookOpen, ChartNoAxesColumn, FileText, GitPullRequest, Layers3, LayoutDashboard, LockKeyhole, Menu,
  Network, Plug, Search, ShieldCheck, UserRound, Users, Workflow, X,
} from 'lucide-react';
import { Link, NavLink, useLocation } from 'react-router-dom';
import { dashboardPath, projectSections, workspacePath } from './routes';

const icons = {
  '': LayoutDashboard, memory: BookOpen, records: FileText, facts: Layers3, search: Search,
  review: ShieldCheck, handoffs: GitPullRequest, analytics: ChartNoAxesColumn, workflows: Workflow,
} satisfies Record<keyof typeof projectSections, typeof LayoutDashboard>;

export function WorkspaceSidebar({ projectRoot, canManage, demoAccess, account }: {
  projectRoot?: string; canManage: boolean; demoAccess: boolean; account: Pick<DashboardAccount, 'email' | 'action'>;
}) {
  const drawer = useRef<HTMLDialogElement>(null);
  const [open, setOpen] = useState(false);
  const { pathname } = useLocation();
  useEffect(() => { drawer.current?.close(); }, [pathname]);
  useEffect(() => {
    const desktop = window.matchMedia('(min-width: 641px)');
    const closeOnDesktop = () => { if (desktop.matches) drawer.current?.close(); };
    desktop.addEventListener('change', closeOnDesktop);
    return () => desktop.removeEventListener('change', closeOnDesktop);
  }, []);

  const closeDrawer = () => drawer.current?.close();
  const navigation = (mobile: boolean) => {
    const close = mobile ? closeDrawer : undefined;
    const projectLabelId = mobile ? 'drawer-project-label' : 'sidebar-project-label';
    return <>
      <div className="workspace-sidebar-brand">
        <Link className="brand" to="/" aria-label="MEMORA home" onClick={close}><span className="brand-icon"><Network size={22} /></span>
          <div>MEMORA<small>Engineering Memory</small></div>
        </Link>
        {mobile && <button className="icon-button" type="button" aria-label="Close navigation" onClick={close}><X size={19} /></button>}
      </div>
      <span className="sidebar-section-label" aria-hidden="true">General</span>
      <nav aria-label="Main navigation">
        <NavLink end to={workspacePath()} onClick={close}><Layers3 size={16} aria-hidden="true" />Workspaces</NavLink>
        <NavLink to="/app/agent-connections" onClick={close}><Plug size={16} aria-hidden="true" />{projectRoot ? "All agent connections" : "Agent Connections"}</NavLink>
        {demoAccess && <Link to={dashboardPath()} onClick={close}><LayoutDashboard size={16} aria-hidden="true" />Local demo</Link>}
      </nav>
      <div className="sidebar-project">
        <span id={projectLabelId} className={projectRoot ? 'sidebar-section-label' : 'sidebar-section-label sidebar-project-locked'}>
          {projectRoot ? 'Project' : <><LockKeyhole size={14} aria-hidden="true" /> Open a Project to Access</>}
        </span>
        <nav aria-label="Project navigation" aria-describedby={projectRoot ? undefined : projectLabelId}>
          {(Object.keys(projectSections) as (keyof typeof projectSections)[]).map((section) => {
            const Icon = icons[section];
            const content = <><Icon size={16} aria-hidden="true" />{projectSections[section]}</>;
            const className = section === 'review' ? 'project-nav-divider' : undefined;
            return projectRoot
              ? <NavLink end={!section} key={section} className={className} to={section ? `${projectRoot}/${section}` : projectRoot} onClick={close}>{content}</NavLink>
              : <span key={section} className={className} role="link" aria-disabled="true">{content}</span>;
          })}
          {!projectRoot ? <span role="link" aria-disabled="true"><Users size={16} aria-hidden="true" />Project access</span>
            : canManage && <NavLink to={`${projectRoot}/access`} onClick={close}><Users size={16} aria-hidden="true" />Project access</NavLink>}
        </nav>
      </div>
      <footer className="workspace-sidebar-account" aria-label="Account">
        <div className="workspace-identity"><UserRound size={14} aria-hidden="true" /><small title={account.email}>{account.email}</small></div>
        {account.action}
      </footer>
    </>;
  };

  return <>
    <aside className="sidebar workspace-sidebar">{navigation(false)}</aside>
    <div className="workspace-mobile-nav">
      <Link className="brand" to="/" aria-label="MEMORA home"><span className="brand-icon"><Network size={18} aria-hidden="true" /></span>MEMORA</Link>
      <button type="button" className="button small" aria-label="Open navigation"
        aria-haspopup="dialog" aria-controls="workspace-navigation-drawer" aria-expanded={open}
        onClick={() => {
          drawer.current?.showModal();
          setOpen(true);
        }}><Menu size={18} aria-hidden="true" /> Menu</button>
    </div>
    <dialog id="workspace-navigation-drawer" ref={drawer} className="sidebar workspace-drawer"
      aria-label="Workspace navigation" onClose={() => setOpen(false)}
      onClick={(event) => { if (event.target === event.currentTarget) closeDrawer(); }}>
      <div className="workspace-drawer-content">{navigation(true)}</div>
    </dialog>
  </>;
}
