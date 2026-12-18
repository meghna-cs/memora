import { useState } from 'react';
import { api, date, queries, useApi } from './api';
import { ActionResult, Dialog, Feedback, Panel, StatusTag, useAction, values } from './components';

type Role = 'owner' | 'admin' | 'member';
interface Member {
  user_id: string;
  email: string;
  role: Role;
}
interface Invitation {
  id: string;
  invited_email: string;
  invited_role: Exclude<Role, 'owner'>;
  expires_at: string;
  status: 'pending' | 'accepted' | 'declined' | 'revoked' | 'expired';
}
type CreatedInvitation = Invitation & { development_link?: string; delivery_status?: 'submitted' | 'unconfirmed' };
interface Confirmation {
  title: string;
  description: string;
  endpoint: string;
  method: 'POST' | 'DELETE' | 'PATCH';
  body?: object;
  transfersOwnership?: boolean;
}

function InviteDialog({ endpoint, owner, close }: { endpoint: string; owner: boolean; close: () => void }) {
  const [created, setCreated] = useState<CreatedInvitation>();
  const action = useAction();
  return <Dialog title="Invite member" close={close}>
    {created ? <div className="form">
      <p role="status">Invitation created for {created.invited_email}.</p>
      {created.development_link ? <label>Development invitation link
        <input readOnly value={created.development_link} onFocus={(event) => event.currentTarget.select()} />
      </label> : created.delivery_status === 'submitted' ? <p>Invitation email submitted.</p>
        : created.delivery_status === 'unconfirmed' ? <p role="alert">
          Email delivery could not be confirmed. A workspace owner can revoke this invitation and send a new one.
        </p> : <p>Invitation email is unavailable on this server.</p>}
      <button type="button" className="button" onClick={close}>Done</button>
    </div> : <form className="form" onSubmit={(event) => {
      const data = values(event);
      void action.run(async () => {
        const invitation = await api<CreatedInvitation>(endpoint,
          { method: 'POST', body: JSON.stringify({ email: data.email, role: data.role }) });
        queries.invalidate((path) => path === endpoint);
        setCreated(invitation);
      });
    }}>
      <label>Email<input name="email" type="email" maxLength={254} required /></label>
      <label>Role<select name="role"><option value="member">Member</option>
        {owner && <option value="admin">Admin</option>}</select></label>
      <button className="button primary" disabled={action.pending}>Create invitation</button>
      <ActionResult {...action} />
    </form>}
  </Dialog>;
}

function ConfirmDialog({ confirmation, close, saved }: {
  confirmation: Confirmation; close: () => void; saved: () => void;
}) {
  const action = useAction();
  return <Dialog title={confirmation.title} close={close}>
    <p>{confirmation.description}</p>
    <div className="actions">
      <button type="button" className="button" onClick={close}>Cancel</button>
      <button type="button" className="button primary" disabled={action.pending} onClick={() => {
        void action.run(async () => {
          await api<void>(confirmation.endpoint, { method: confirmation.method,
            body: confirmation.body ? JSON.stringify(confirmation.body) : undefined });
          saved();
        });
      }}>Confirm {confirmation.title.toLowerCase()}</button>
    </div>
    <ActionResult {...action} />
  </Dialog>;
}

export function WorkspaceMembers({ workspaceId, role }: { workspaceId: string; role: Role }) {
  const base = `/workspaces/${encodeURIComponent(workspaceId)}`;
  const memberPath = `${base}/members`;
  const invitationPath = `${base}/invitations`;
  const owner = role === 'owner';
  const manager = owner || role === 'admin';
  const members = useApi<Member[]>(memberPath);
  const invitations = useApi<Invitation[]>(manager ? invitationPath : null);
  const [inviting, setInviting] = useState(false);
  const [confirmation, setConfirmation] = useState<Confirmation>();
  const pending = invitations.data?.filter((invitation) => invitation.status === 'pending');
  const inviteHistory = invitations.data?.filter((invitation) => invitation.status !== 'pending');

  return <>
    <Panel title="Active members" action={manager && <button className="button primary" onClick={() => setInviting(true)}>
      Invite member
    </button>}>
      <Feedback {...members} />
      {!!members.data?.length && <ul className="records">{members.data.map((member) => {
        const endpoint = `${memberPath}/${encodeURIComponent(member.user_id)}`;
        const nextRole = member.role === 'member' ? 'admin' : 'member';
        const canRemove = member.role !== 'owner' && (owner || (role === 'admin' && member.role === 'member'));
        return <li key={member.user_id} className="native-row member-row">
          <div><strong>{member.email}</strong><StatusTag value={member.role} /></div>
          {canRemove && <div className="actions">
            {owner && <><button className="button small" onClick={() => setConfirmation({
              title: 'Change role', description: `Change ${member.email} to ${nextRole}?`,
              endpoint, method: 'PATCH', body: { role: nextRole },
            })}>{nextRole === 'admin' ? 'Make admin' : 'Make member'}</button>
              <button className="button small" onClick={() => setConfirmation({
                title: 'Transfer ownership', description: `Make ${member.email} the owner? Your new role will be admin.`,
                endpoint: `${base}/transfer-ownership`, method: 'POST', body: { user_id: member.user_id },
                transfersOwnership: true,
              })}>Transfer ownership</button></>}
            <button className="button small" onClick={() => setConfirmation({
              title: 'Remove member', description: `Remove ${member.email}'s access to this workspace and its projects?`,
              endpoint, method: 'DELETE',
            })}>Remove member</button>
          </div>}
        </li>;
      })}</ul>}
    </Panel>
    {manager && <Panel title="Pending invitations">
      <Feedback {...invitations} empty={pending?.length === 0 ? 'There are no pending invitations.' : undefined} />
      {!!pending?.length && <ul className="records">{pending.map((invitation) =>
        <li key={invitation.id} className="native-row member-row">
          <div><strong>{invitation.invited_email}</strong><small>Invited as {invitation.invited_role} · Expires {date(invitation.expires_at)}</small></div>
          {owner && <button className="button small" onClick={() => setConfirmation({
            title: 'Revoke invitation', description: `Revoke the invitation for ${invitation.invited_email}?`,
            endpoint: `${invitationPath}/${invitation.id}/revoke`, method: 'POST',
          })}>Revoke invitation</button>}
        </li>)}</ul>}
      {!!inviteHistory?.length && <details>
        <summary>Invitation history</summary>
        <ul className="records">{inviteHistory.map((invitation) =>
          <li key={invitation.id} className="native-row member-row">
            <strong>{invitation.invited_email}</strong><StatusTag value={invitation.status} />
          </li>)}</ul>
      </details>}
    </Panel>}
    {manager && inviting && <InviteDialog endpoint={invitationPath} owner={owner} close={() => setInviting(false)} />}
    {confirmation && <ConfirmDialog confirmation={confirmation} close={() => setConfirmation(undefined)} saved={() => {
      setConfirmation(undefined);
      if (confirmation.transfersOwnership) {
        queries.invalidate((path) => path === '/workspaces' || path === base || path === invitationPath, () => undefined);
      }
      queries.invalidate((path) => confirmation.endpoint.startsWith(`${invitationPath}/`)
        ? path === invitationPath : path === memberPath);
    }} />}
  </>;
}
