import { createContext, useContext, useState } from 'react';

export const dashboardPath = (path = '') => `/app${path}`;

export const workspacePath = (id?: string) => dashboardPath(`/workspaces${id ? `/${encodeURIComponent(id)}` : ''}`);

export const workspaceProjectPath = (workspaceId: string, projectId: string) =>
  `${workspacePath(workspaceId)}/projects/${encodeURIComponent(projectId)}`;

export const projectSections = {
  '': 'Overview',
  memory: 'Memory Explorer',
  records: 'Engineering Records',
  facts: 'Learned Facts',
  search: 'Search & Retrieval',
  review: 'Review Queue',
  handoffs: 'Agent Handoffs',
  analytics: 'Analytics',
  workflows: 'Workflow Studio',
} as const;

export function projectSectionOnSwitch(path: string, canManage: boolean) {
  const [section, detail, extra] = path.split('/');
  if (section === 'access' && !detail && canManage) return 'access';
  if (!section || !Object.hasOwn(projectSections, section) || extra) return '';
  if (!detail || ['memory', 'facts', 'handoffs', 'workflows'].includes(section)) return section;
  return '';
}

export const workspaceMembersPath = (workspaceId: string) => `${workspacePath(workspaceId)}/members`;

export function isInvitationReturn(path: string) {
  return /^\/invitations\/(accept|decline)#token=[A-Za-z0-9_-]{43}$/.test(path);
}

export const ProjectRouteContext = createContext('');
export const ProjectViewContext = createContext<Map<string, string> | null>(null);

export function useProjectViewState<T extends string>(key: string, initial: T) {
  const view = useContext(ProjectViewContext);
  const [value, setValue] = useState<T>(() => (view?.get(key) as T | undefined) ?? initial);
  return [value, (next: T) => { view?.set(key, next); setValue(next); }] as const;
}
export function useProjectPath() {
  const root = useContext(ProjectRouteContext);
  return root ? (path = '') => root + path : dashboardPath;
}
