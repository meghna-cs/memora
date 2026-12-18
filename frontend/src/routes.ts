export const dashboardPath = (path = '') => `/app${path}`;

export const workspacePath = (id?: string) => dashboardPath(`/workspaces${id ? `/${encodeURIComponent(id)}` : ''}`);

export const workspaceProjectPath = (workspaceId: string, projectId: string) =>
  `${workspacePath(workspaceId)}/projects/${encodeURIComponent(projectId)}`;

export const workspaceMembersPath = (workspaceId: string) => `${workspacePath(workspaceId)}/members`;

export function isInvitationReturn(path: string) {
  return /^\/invitations\/(accept|decline)#token=[A-Za-z0-9_-]{43}$/.test(path);
}
