import { Boxes, ChevronDown, ChevronRight, Layers3 } from 'lucide-react';
import { Link, useNavigate, useParams } from 'react-router-dom';
import { projectSectionOnSwitch, workspacePath, workspaceProjectPath } from './routes';

interface Choice {
  id: string;
  name: string;
  annotation?: string;
}

function BreadcrumbSelect({ label, current, choices, select, parent }: {
  label: string;
  current: Choice;
  choices: Choice[];
  select: (id: string) => void;
  parent?: () => void;
}) {
  return <div className="context-picker">
    <span aria-hidden="true">{parent ? <Boxes size={14} /> : <Layers3 size={14} />}<strong>{current.name}</strong><ChevronDown size={15} /></span>
    <select aria-label={label} title={current.name} value={current.id} onChange={(event) => {
      const id = event.target.value;
      if (id === '') parent?.();
      else select(id);
    }}>
      {parent && <option value="">Open workspace projects</option>}
      {!choices.some((choice) => choice.id === current.id) && <option value={current.id} disabled>{current.name}</option>}
      {choices.map(({ id, name, annotation }) =>
        <option key={id} value={id}>{annotation ? `${name} · ${annotation}` : name}</option>)}
    </select>
  </div>;
}

export function WorkspaceBreadcrumbs({ workspace, project, workspaces, projects, nested, canManage }: {
  workspace?: Choice;
  project?: Choice;
  workspaces: Choice[];
  projects: Choice[];
  nested: boolean;
  canManage: boolean;
}) {
  const navigate = useNavigate();
  const { '*': path = '' } = useParams();
  const section = projectSectionOnSwitch(path, canManage);
  return <nav className="context-breadcrumbs" aria-label="Breadcrumb">
    <ol>
      <li>{nested ? <Link to={workspacePath()}>All workspaces</Link> : <strong aria-current="page">All workspaces</strong>}</li>
      {workspace && <li>
        <ChevronRight size={14} aria-hidden="true" />
        <BreadcrumbSelect label="Switch workspace" current={workspace} choices={workspaces}
          select={(id) => navigate(workspacePath(id))}
          parent={project ? () => navigate(workspacePath(workspace.id)) : undefined} />
      </li>}
      {workspace && project && <li>
        <ChevronRight size={14} aria-hidden="true" />
        <BreadcrumbSelect label="Switch project" current={project} choices={projects}
          select={(id) => navigate(workspaceProjectPath(workspace.id, id) + (section ? `/${section}` : ''))} />
      </li>}
    </ol>
  </nav>;
}
