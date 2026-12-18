import { Link, useLocation, useNavigate } from 'react-router-dom';
import { api, queries } from './api';
import { useAuth } from './auth';
import { ActionResult, useAction } from './components';
import { isInvitationReturn, workspacePath } from './routes';

interface InvitationResult {
  workspace_id: string;
  status: 'accepted' | 'declined';
}

export function InvitationPage({ mode }: { mode: 'accept' | 'decline' }) {
  const auth = useAuth();
  const location = useLocation();
  const navigate = useNavigate();
  const action = useAction();
  const inviteRoute = `${location.pathname}${location.hash}`;
  const valid = isInvitationReturn(inviteRoute);
  const token = valid ? location.hash.slice('#token='.length) : '';
  const declined = location.state?.declined === true && !location.hash;
  const heading = declined ? 'Invitation declined' : 'Workspace invitation';

  function respond() {
    void action.run(async () => {
      const result = await api<InvitationResult>(`/invitations/${mode}`,
        { method: 'POST', body: JSON.stringify({ token }) });
      const base = `/workspaces/${encodeURIComponent(result.workspace_id)}`;
      if (result.status === 'accepted') {
        queries.invalidate((path) => path === '/workspaces' || path === base || path.startsWith(`${base}/`));
        navigate(workspacePath(result.workspace_id), { replace: true });
      } else {
        navigate('/invitations/decline', { replace: true, state: { declined: true } });
      }
    });
  }

  return <div className="public-site public-account-page">
    <main className="public-main account-main">
      <section className="account-card" aria-labelledby="invitation-heading">
        <Link className="public-text-link" to="/">MEMORA</Link>
        <h1 id="invitation-heading">{heading}</h1>
        {declined ? <Link className="public-button public-secondary" to={workspacePath()}>Go to workspaces</Link>
          : !valid ? <p role="alert">This invitation link is missing or invalid.</p>
          : auth.user === undefined ? <p role="status">Checking your session…</p>
          : !auth.user ? <>
            <p>Sign in with the email address the invitation was sent to.</p>
            <ActionResult error={auth.error} notice="" />
            <div className="actions">
              <Link className="public-button public-primary" to="/login" state={{ next: inviteRoute }}>Log in</Link>
              <Link className="public-button public-secondary" to="/signup" state={{ next: inviteRoute }}>Create an account</Link>
            </div>
          </> : <>
            <p>Signed in as <strong>{auth.user.email}</strong>. The invitation can only be used by the invited account.</p>
            <p>{mode === 'accept' ? 'Accept to join the workspace and view its projects.'
              : 'Declining closes this invitation. You would need a new invitation to join.'}</p>
            <div className="actions">
              <button className="public-button public-primary" type="button" disabled={action.pending}
                onClick={respond}>{mode === 'accept' ? 'Accept invitation' : 'Decline invitation'}</button>
              {mode === 'accept' && !action.pending && <Link className="public-button public-secondary"
                to={{ pathname: '/invitations/decline', hash: location.hash }} replace>Decline instead</Link>}
            </div>
            <ActionResult {...action} />
            <button type="button" className="public-button public-secondary" disabled={action.pending} onClick={() => {
              void action.run(async () => {
                await auth.logout();
                navigate('/login', { replace: true, state: { next: inviteRoute } });
              });
            }}>Switch account</button>
          </>}
      </section>
    </main>
  </div>;
}
