import { lazy, Suspense, useState } from 'react';
import { Navigate, Route, Routes, useLocation, useNavigate } from 'react-router-dom';
import { QueryContext } from './api';
import { AuthProvider, useAuth } from './auth';
import { AccountPage, Homepage, PublicUnavailable } from './public-pages';
import { InvitationPage } from './InvitationPage';
import { dashboardPath, workspacePath } from './routes';

const Dashboard = lazy(() => import('./App').then(({ App }) => ({ default: App })));
const Workspaces = lazy(() => import('./Workspaces').then((module) => ({ default: module.Workspaces })));

function ProtectedDashboard({ workspaces = false }: { workspaces?: boolean }) {
  const auth = useAuth();
  const location = useLocation();
  const navigate = useNavigate();
  const [signingOut, setSigningOut] = useState(false);
  const [logoutError, setLogoutError] = useState('');
  if (auth.user === undefined) return <p className="dashboard-loading" role="status">Checking your session…</p>;
  if (!auth.user) return <Navigate to="/login" replace state={{ next: location.pathname + location.search }} />;
  const logout = async () => {
    setSigningOut(true);
    setLogoutError('');
    try {
      await auth.logout();
      navigate('/login', { replace: true });
    } catch {
      setLogoutError('Could not sign out. Please try again.');
    } finally {
      setSigningOut(false);
    }
  };
  const action = <button className="button small" type="button" disabled={signingOut}
    onClick={() => void logout()}>{signingOut ? 'Signing out…' : 'Sign out'}</button>;
  const account = { email: auth.user.email, action, error: logoutError || auth.error };

  if (!workspaces && !auth.user.demo_access) return location.pathname.replace(/\/+$/, '') === dashboardPath()
    ? <Navigate to={workspacePath()} replace /> : <PublicUnavailable account={account} />;
  return <QueryContext.Provider value={{ spaces: {}, access: { userId: auth.user.id,
    authorizationVersion: workspaces ? 'workspaces' : 'demo-owner' } }}>
    <Suspense fallback={<p className="dashboard-loading" role="status">Opening dashboard…</p>}>
      {workspaces ? <Workspaces account={account} demoAccess={auth.user.demo_access} /> : <Dashboard account={account} />}
    </Suspense>
  </QueryContext.Provider>;
}

export function Site() {
  return <Routes>
    <Route element={<AuthProvider />}>
      <Route index element={<Homepage />} />
      <Route path="login" element={<AccountPage key="login" mode="login" />} />
      <Route path="signup" element={<AccountPage key="signup" mode="signup" />} />
      <Route path="invitations/accept" element={<InvitationPage mode="accept" />} />
      <Route path="invitations/decline" element={<InvitationPage mode="decline" />} />
      <Route path="app/agent-connections" element={<ProtectedDashboard workspaces />} />
      <Route path="app/workspaces/:workspaceId?" element={<ProtectedDashboard workspaces />} />
      <Route path="app/workspaces/:workspaceId/members" element={<ProtectedDashboard workspaces />} />
      <Route path="app/workspaces/:workspaceId/projects/:projectId/*" element={<ProtectedDashboard workspaces />} />
      <Route path="app/*" element={<ProtectedDashboard />} />
    </Route>
    <Route path="*" element={<PublicUnavailable />} />
  </Routes>;
}
