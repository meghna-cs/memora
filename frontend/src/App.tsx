import { useEffect, useState } from 'react';
import { Activity, BookOpen, Boxes, GitPullRequest, LayoutDashboard, Network, Settings2, ShieldCheck, Layers3, ChevronRight } from 'lucide-react';
import { Link, NavLink, Route, Routes, useLocation } from 'react-router-dom';
import { ProjectSpaces, queries, useApi } from './api';
import type { Project, Status } from './api';
import { Feedback } from './components';
import { Analytics, Overview, Projects, Review, Settings } from './pages';
import { Explorer, FactDetail, Handoffs, MemoryDetail } from './workflows';
import { WorkflowStudio } from './studio';

const nav = [
  ['/', 'Overview', LayoutDashboard], ['/projects', 'Projects', Boxes], ['/memory', 'Memory Explorer', BookOpen],
  ['/review', 'Review Queue', ShieldCheck], ['/handoffs', 'Agent Handoffs', GitPullRequest],
  ['/workflows', 'Workflow Studio', Layers3], ['/analytics', 'Analytics', Activity], ['/settings', 'Settings', Settings2],
] as const;

export function App() {
  const location = useLocation();
  useEffect(() => { queries.refreshStale(); }, [location.pathname]);
  const [projectId, selectProject] = useState('memora');
  const [revision, setRevision] = useState(0);
  const projects = useApi<Project[]>('/projects');
  const connection = useApi<Status>('/geniffy/status', revision);
  const project = projects.data?.find((item) => item.id === projectId) ?? projects.data?.[0];
  const refresh = () => setRevision((value) => value + 1);
  const base = project ? `/projects/${project.id}` : '';
  const connected = connection.data?.connected && project?.space === connection.data.space;
  const active = nav.find(([path]) => path === '/' ? location.pathname === '/' : location.pathname.startsWith(path))?.[1] ?? 'Engineering memory';
  const spaces = Object.fromEntries(projects.data?.map((item) => [item.id, item.space]) ?? []);
  return <ProjectSpaces.Provider value={spaces}><div className="shell">
    <a className="skip-link" href="#workspace-content">Skip to content</a>
    <aside className="sidebar">
      <Link className="brand" to="/"><span className="brand-icon"><Network size={22} /></span><div>MEMORA<small>Engineering Memory</small></div></Link>
      <nav aria-label="Main navigation">{nav.map(([path, name, Icon]) => <NavLink end={path === '/'} key={path} to={path}><Icon size={17} />{name}</NavLink>)}</nav>
      <footer><div><span className={`dot ${connected ? 'online' : ''}`} />{connection.loading ? 'Checking Geniffy' : connected ? 'Geniffy connected' : 'Geniffy unavailable'}</div><small>{project?.space ?? 'Shared project space'}</small></footer>
    </aside>
    <div className="workspace">
      <div className="topbar"><span><Network size={15} /> Workspace <ChevronRight size={13} /> <strong>{active}</strong></span>
        <label>Project <select aria-label="Active project" value={project?.id ?? ''} onChange={(event) => selectProject(event.target.value)}>
          {!project && <option value="">Choose a project</option>}
          {projects.data?.map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}
        </select></label>
      </div>
      <main id="workspace-content" key={project?.id ?? 'loading'}>
        <Feedback {...projects} />
        <Routes>
          <Route path="/projects" element={projects.data && <Projects projects={projects.data} select={selectProject} status={connection.data} />} />
          <Route path="/settings" element={<Settings project={project} status={connection} refresh={refresh} />} />
          {project && <>
            <Route index element={<Overview project={project} base={base} />} />
            <Route path="/memory" element={<Explorer base={base} />} />
            <Route path="/memory/:id" element={<MemoryDetail base={base} />} />
            <Route path="/facts/:id" element={<FactDetail base={base} />} />
            <Route path="/review" element={<Review base={base} />} />
            <Route path="/handoffs" element={<Handoffs base={base} />} />
            <Route path="/handoffs/:id" element={<MemoryDetail base={base} />} />
            <Route path="/workflows" element={<WorkflowStudio base={base} />} />
            <Route path="/workflows/:kind" element={<WorkflowStudio base={base} />} />
            <Route path="/analytics" element={<Analytics base={base} />} />
          </>}
          <Route path="*" element={!projects.loading && <Feedback empty="Choose a project or a page from the navigation." />} />
        </Routes>
      </main>
    </div>
  </div></ProjectSpaces.Provider>;
}
