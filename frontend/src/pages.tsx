import { useState } from 'react';
import { Activity, ArrowRight, ArrowUpRight, BookOpen, Boxes, GitPullRequest, ShieldCheck, Network, Terminal, Database } from 'lucide-react';
import { Link } from 'react-router-dom';
import { date, label, refreshReviewOnReturn, send, useApi } from './api';
import type { Benchmark, NativeResult, Project, Records, Retrievals, Status } from './api';
import { ActionResult, Dialog, Feedback, Heading, NativeList, Panel, RecordList, StatusTag, useAction, values } from './components';
import { dashboardPath } from './routes';

const reviewUrl = 'https://geniffy.com/app/skills/review';

export function Overview({ project, base }: { project: Project; base: string }) {
  const records = useApi<Records>(`${base}/memories?limit=5&view=summary`);
  const facts = useApi<NativeResult>(`${base}/facts`);
  const handoffs = useApi<Records>(`${base}/handoffs`);
  const activity = useApi<NativeResult>(`${base}/activity`);
  const counts = useApi<{ categories: Record<string, number> }>(`${base}/analytics`);
  const retrieval = useApi<Retrievals>(`${base}/retrievals`);
  const trials = useApi<Benchmark[]>(`${base}/benchmarks`);
  const measurements = Array.isArray(trials.data) ? trials.data : [];
  const paired = measurements.flatMap((row) => {
    if (row.condition !== 'off' || !row.completed) return [];
    const match = measurements.find((peer) => peer.trial === row.trial && peer.condition === 'on' && peer.completed
      && peer.measurement_source === row.measurement_source);
    return match ? [{ difference: row.repeated_failures - match.repeated_failures, source: row.measurement_source }] : [];
  });
  const recentPair = paired[0];
  const completed = handoffs.data?.items.filter((row) => row.handoff?.status === 'completed').length;
  const stats = [
    ['Learned memories', facts.data?.total, BookOpen], ['Engineering records', records.data?.total, Activity],
    ['Verified fixes', counts.data?.categories?.VERIFIED_FIX, ShieldCheck], ['Completed handoffs · recent', completed, GitPullRequest],
  ] as const;
  return <>
    <div className="command-hero">
      <div className="hero-copy">
        <div className="hero-space"><Boxes size={16} aria-hidden="true" />{project.name}</div>
        <h1>Overview</h1>
        <p>Give every coding session a head start. Recall verified fixes, past decisions, and the next step in a handoff.</p>
        <Link className="button primary" to={dashboardPath('/memory?task=1')}><Terminal size={16} /> Start with project memory <ArrowRight size={15} /></Link>
      </div>
      <div className="flow" aria-label="Agent A saves to Geniffy, then Agent B retrieves">
        <div><span><Terminal size={20} /></span><strong>Agent A</strong><small>Save evidence</small></div>
        <ArrowRight size={20} /><div className="flow-center"><span><Database size={23} /></span><strong>Geniffy</strong><small>Shared memory</small></div>
        <ArrowRight size={20} /><div><span><Network size={20} /></span><strong>Agent B</strong><small>Recall and continue</small></div>
      </div>
    </div>
    <div className="ledger-stats">{stats.map(([title, count, Icon]) => <div className="stat" key={title}>
      <span><Icon size={16} />{title}</span><strong>{count ?? '—'}</strong>
    </div>)}<div className="stat"><span><ShieldCheck size={16} />Failures avoided · latest pair</span>
      <strong>{recentPair ? Math.max(0, recentPair.difference) : '—'}</strong>
      {recentPair && <small>{recentPair.source}{recentPair.difference < 0 ? ` · ${-recentPair.difference} additional failures with memory` : ''}</small>}
    </div></div>
    <div className="overview-grid">
      <div className="stack">
      <Panel title="Recent engineering records" action={<Link className="panel-link" to={dashboardPath('/memory')}>View all <ArrowUpRight size={14} aria-hidden="true" /></Link>}>
        <Feedback {...records} />{records.data && <RecordList items={records.data.items} />}
      </Panel>
      <Panel title="Recent handoffs" action={<Link className="panel-link" to={dashboardPath('/handoffs')}>Open handoffs <ArrowUpRight size={14} aria-hidden="true" /></Link>}>
        <Feedback {...handoffs} />{handoffs.data && <RecordList items={handoffs.data.items.slice(0, 4)} />}
      </Panel>
      </div>
      <div className="stack">
      <Panel title="Retrieval activity" action={<Link className="panel-link" to={dashboardPath('/analytics')}>Analytics <ArrowUpRight size={14} aria-hidden="true" /></Link>}>
        <Feedback {...retrieval} empty={retrieval.data?.items.length === 0 ? 'No dashboard retrievals recorded.' : undefined} />
        <ul className="signal-list">{retrieval.data?.items.slice(0, 6).map((item) => <li key={item.id}>
          <Activity size={15} /><div><strong>{item.mode}</strong><small>{date(item.created_at)}</small></div>
          <span className={item.succeeded ? 'muted' : 'error-text'}>{item.succeeded ? `${item.milliseconds} ms` : 'Failed'}</span>
        </li>)}</ul>
      </Panel>
      <Panel title="Agent collaboration"><Feedback {...activity} />
        {activity.data && <NativeList items={activity.data.sessions ?? []} empty="Geniffy has no coding sessions for this space yet." />}
      </Panel>
      </div>
    </div>
  </>;
}

function ProjectCard({ project, status, select, edit }: { project: Project; status?: Status; select: () => void; edit: () => void }) {
  const linked = project.space === status?.space && status.connected;
  const facts = useApi<NativeResult>(linked ? `/projects/${project.id}/facts` : null);
  const activity = useApi<NativeResult>(linked ? `/projects/${project.id}/activity` : null);
  const latest = activity.data?.sessions?.[0];
  return <li className="project-card"><div className="project-card-head"><Boxes size={18} aria-hidden="true" />
    <StatusTag value={linked ? 'connected' : project.credential_configured ? 'unavailable' : 'credential pending'} /></div>
    <h3>{project.name}</h3><small>{project.repository || 'Repository not configured'}</small>
    <dl className="kv"><dt>Geniffy space</dt><dd><code>{project.space}</code></dd>
      <dt>Learned memories</dt><dd>{facts.data?.total ?? '—'}</dd>
      <dt>Recent activity</dt><dd>{latest ? latest.title || latest.subject || latest.tool || 'Coding session recorded' : '—'}</dd></dl>
    <div className="actions"><button className="button small" onClick={select}>Select project</button>
      <button className="button small" onClick={edit}>Edit project</button></div></li>;
}

export function Projects({ projects, select, status }: { projects: Project[]; select: (id: string) => void; status?: Status }) {
  const action = useAction();
  const [editing, setEditing] = useState<Project>();
  const [open, setOpen] = useState(false);
  return <>
    <Heading title="Projects" subtitle="Repository metadata and shared memory connections."
      action={<button className="button primary" onClick={() => { setEditing(undefined); setOpen(true); }}>Register project</button>} />
      <Panel title="Project registry">
        {!projects.length && <Feedback empty="No projects are available." />}
        {projects.length > 0 && <ul className="project-cards" aria-label="Registered projects">{projects.map((project) => <ProjectCard key={project.id} project={project} status={status}
          select={() => select(project.id)} edit={() => { setEditing(project); setOpen(true); }} />)}</ul>}
        <p className="muted panel-note">Configure a Geniffy credential separately to enable memory for a registered repository.</p>
        {!open && <ActionResult error="" notice={action.notice} />}
      </Panel>
      {open && <Dialog title={editing ? `Edit ${editing.name}` : 'Register a project'} close={() => setOpen(false)}>
        <form key={editing?.id ?? 'new'} className="form" onSubmit={(event) => {
          const form = event.currentTarget; const data = values(event);
          void action.run(async () => {
            await send(editing ? `/projects/${editing.id}` : '/projects', editing ? 'PATCH' : 'POST', data);
            form.reset(); setOpen(false);
          }, editing ? 'Project metadata updated.' : 'Project registered.');
        }}>
          <label>Project name<input name="name" defaultValue={editing?.name} maxLength={200} required /></label>
          {!editing && <label>Project ID<input name="id" placeholder="example-project" pattern="[a-z0-9][a-z0-9\-]{0,47}" required /></label>}
          <label>Repository name or URL<input name="repository" defaultValue={editing?.repository} maxLength={500} /></label>
          {!editing && <label>Geniffy space<input name="space" pattern="[A-Za-z0-9][A-Za-z0-9_.\-]{0,127}" required /></label>}
          <div className="actions"><button className="button primary" disabled={action.pending}>{editing ? 'Save project' : 'Register project'}</button>
            <button className="button" type="button" onClick={() => setOpen(false)}>Cancel</button></div><ActionResult {...action} />
        </form>
      </Dialog>}
  </>;
}

export function Review({ base }: { base: string }) {
  const queue = useApi<NativeResult>(`${base}/review`);
  const [tab, setTab] = useState<'queue' | 'decided'>('queue');
  const decided = useApi<NativeResult>(tab === 'decided' ? `${base}/review/decided` : null);
  const [item, setItem] = useState<NonNullable<NativeResult['items']>[number]>();
  const results = tab === 'queue' ? queue : decided;
  const entries = tab === 'queue' ? queue.data?.items : decided.data?.findings;
  const evidenceTitle = item?.title || item?.statement || item?.text || item?.proposal || 'Review item';
  const evidenceText = [item?.summary, item?.statement, item?.text, item?.proposal].find((value) => value && value !== evidenceTitle);
  return <>
    <Heading title="Review Queue" subtitle="Inspect draft lessons and past decisions before agents reuse them."
      action={<a className="button primary" href={reviewUrl} target="_blank" rel="noreferrer" onClick={() => refreshReviewOnReturn(base)}>Open Geniffy Review <ArrowRight size={15} /></a>} />
    <div className="review-banner"><ShieldCheck size={20} /><div><strong>Review-first</strong><p>Authorized owners approve or reject draft lessons in Geniffy.</p></div>
      <StatusTag value={queue.data?.review_first === true ? 'enabled' : queue.data?.review_first === false ? 'off' : queue.loading ? 'checking' : 'unavailable'} />
    </div>
    <Panel title={tab === 'queue' ? 'Geniffy queue' : 'Decided Geniffy findings'}>
      <div className="actions tabs"><button className="button" aria-pressed={tab === 'queue'} onClick={() => setTab('queue')}>Queue and drafts</button>
        <button className="button" aria-pressed={tab === 'decided'} onClick={() => setTab('decided')}>Approved and rejected findings</button></div>
      {tab === 'queue' && queue.data && <p className="muted">Waiting: {queue.data.waiting ?? '—'} · Drafts: {queue.data.drafts ?? '—'}</p>}
      <Feedback {...results} empty={entries?.length === 0 ? tab === 'queue' ? 'No items are waiting for review.' : 'There are no review decisions yet.' : undefined} />
      <ul className="records">{entries?.map((entry, index) => <li className="native-row" key={entry.id ?? index}>
        <strong>{entry.title || entry.statement || entry.text || entry.proposal || `Review item ${entry.id ?? index + 1}`}</strong>
        <StatusTag value={entry.decision || entry.status || (tab === 'queue' ? 'queued' : 'decided')} />
        <button className="button small" onClick={() => setItem(entry)}>Inspect</button>
      </li>)}</ul>
    </Panel>
    {item && <Dialog title="Geniffy evidence" close={() => setItem(undefined)}>
      <div className="review-evidence">
        <h3>{evidenceTitle}</h3>
        <StatusTag value={item.decision || item.status || 'unknown'} />
        {evidenceText && <p>{evidenceText}</p>}
        <details className="disclosure"><summary>View Geniffy response</summary><pre className="output">{JSON.stringify(item, null, 2)}</pre></details>
      </div>
    </Dialog>}
  </>;
}

export function Analytics({ base }: { base: string }) {
  const stats = useApi<{ categories: { [key: string]: number | null } }>(`${base}/analytics`);
  const benchmark = useApi<Benchmark[]>(`${base}/benchmarks`);
  const action = useAction();
  const [manual, setManual] = useState(false);
  const telemetry = useApi<Retrievals>(`${base}/retrievals`);
  const handoffs = useApi<Records>(`${base}/handoffs`);
  const [measurement, setMeasurement] = useState<'all' | Benchmark['measurement_source']>('all');
  const completed = handoffs.data?.items.filter((item) => item.handoff?.status === 'completed').length;
  const display = (benchmark.data ?? []).filter((item) => measurement === 'all' || measurement === item.measurement_source);
  const pair = display.flatMap((off) => {
    if (off.condition !== 'off') return [];
    const on = display.find((item) => item.trial === off.trial && item.condition === 'on' && item.measurement_source === off.measurement_source);
    return on ? [{ off, on }] : [];
  })[0];
  const counts = Object.entries(stats.data?.categories ?? {});
  const scale = Math.max(1, ...counts.map(([, count]) => count ?? 0));
  return <>
    <Heading title="Analytics" subtitle="Compare recorded outcomes and the latency of real Geniffy retrievals."
      action={<button className="button" onClick={() => setManual(true)}>Add manual trial</button>} />
    <div className="ledger-stats compact">
      <div className="stat"><span>Average successful retrieval</span><strong>{telemetry.data?.average_ms == null ? '—' : `${telemetry.data.average_ms} ms`}</strong><small>{telemetry.data?.sample_size ?? '—'} successful calls in recent sample</small></div>
      <div className="stat"><span>Completed handoffs · recent</span><strong>{completed ?? '—'} / {handoffs.data?.items.length ?? '—'}</strong><small>From the latest Geniffy handoff records</small></div>
    </div>
    <div className="grid-two">
      <Panel title="Engineering records by category"><Feedback {...stats} />
        <div className="bars">{counts.map(([key, count]) => <div key={key}>
          <span>{label(key)}</span><div className="bar-track"><div style={{ width: `${(count ?? 0) * 100 / scale}%` }} /></div><strong>{count ?? '—'}</strong>
        </div>)}</div>
      </Panel>
      <Panel title="Recent live retrievals"><Feedback {...telemetry} empty={telemetry.data?.items.length === 0 ? 'No live retrievals recorded.' : undefined} />
        <ul className="signal-list">{telemetry.data?.items.slice(0, 8).map((entry) => <li key={entry.id}><Activity size={15} />
          <div><strong>{entry.mode}</strong><small>{date(entry.created_at)}</small></div>
          <span>{entry.succeeded ? `${entry.milliseconds} ms` : 'Failed'}</span></li>)}</ul>
      </Panel>
    </div>
    {manual && <Dialog title="Record a manual measurement" close={() => setManual(false)}><form className="form" onSubmit={(event) => {
        const form = event.currentTarget; const d = values(event);
        const payload = { ...d, seconds: Number(d.seconds), repeated_failures: Number(d.repeated_failures),
          attempts: Number(d.attempts), tool_calls: d.tool_calls ? Number(d.tool_calls) : null, completed: d.completed === 'yes' };
        void action.run(async () => { await send(`${base}/benchmarks`, 'POST', payload); form.reset(); setManual(false); }, 'Measurement recorded.');
      }}>
        <label>Trial identifier<input name="trial" required maxLength={200} /></label>
        <label>Task<input name="task" required maxLength={200} /></label>
        <label>Memory condition<select name="condition"><option value="off">Off</option><option value="on">On</option></select></label>
        <div className="form-row">
          <label>Seconds<input name="seconds" type="number" min=".000001" step="any" required /></label>
          <label>Attempts<input name="attempts" type="number" min="0" required /></label>
        </div>
        <div className="form-row">
          <label>Repeated failures<input name="repeated_failures" type="number" min="0" required /></label>
          <label>Tool calls (optional)<input name="tool_calls" type="number" min="0" /></label>
        </div>
        <label>Completed<select name="completed"><option value="yes">Yes</option><option value="no">No</option></select></label>
        <label>Notes<input name="notes" maxLength={1200} /></label>
        <button className="button primary" disabled={action.pending}>Record measurement</button><ActionResult {...action} />
      </form></Dialog>}
    <Panel title="Benchmark comparisons" description="Compare deterministic fixture trials and manually recorded agent runs."><Feedback {...benchmark} />
      {!manual && <ActionResult error="" notice={action.notice} />}
      <div className="actions tabs">{(['all', 'automated fixture', 'manual'] as const).map((option) =>
        <button className="button small" key={option} aria-pressed={measurement === option} onClick={() => setMeasurement(option)}>{option}</button>)}</div>
      {pair && <div className="paired-chart">
        <p className="muted">{pair.off.task} · {pair.off.measurement_source}</p>
        {(['attempts', 'repeated_failures', 'seconds'] as const).map((metric) => {
          const max = Math.max(pair.off[metric], pair.on[metric], 0.000001);
          return <div key={metric}><strong>{label(metric)}</strong>{([pair.off, pair.on]).map((item) =>
            <div className="dual-bar" key={item.condition}><span>Memory {item.condition}</span>
              <div className={`bar-track ${item.condition}`}><div style={{ width: `${item[metric] * 100 / max}%` }} /></div><span>{item[metric]}</span></div>)}</div>;
        })}
      </div>}
      {display.length ? <div className="table-scroll"><table><thead><tr>
        {['Trial', 'Task', 'Memory', 'Time', 'Attempts', 'Repeated failures', 'Tool calls', 'Completed', 'Source'].map((name) => <th key={name}>{name}</th>)}
      </tr></thead><tbody>{display.sort((left, right) => left.trial.localeCompare(right.trial) || left.condition.localeCompare(right.condition)).map((row) =>
        <tr key={row.id}><td>{row.trial}</td><td>{row.task}</td><td>{row.condition}</td><td>{row.seconds}s</td><td>{row.attempts}</td>
          <td>{row.repeated_failures}</td><td>{row.tool_calls ?? '—'}</td><td>{row.completed ? 'Yes' : 'No'}</td><td>{row.measurement_source}</td></tr>,
      )}</tbody></table></div> : benchmark.data && <Feedback empty="No measured trials have been entered." />}
    </Panel>
  </>;
}

export function Settings({ project, status, refresh }: { project?: Project; status: ReturnType<typeof useApi<Status>>; refresh: () => void }) {
  const current = Boolean(project && status.data?.space === project.space);
  const review = useApi<NativeResult>(current && status.data?.connected ? `/projects/${project?.id}/review` : null);
  return <>
    <Heading title="Settings" subtitle="Check the local demo’s provider connection and native agent setup." action={<button className="button" disabled={status.loading || status.refreshing} onClick={refresh}>Check connection</button>} />
    <div className="grid-two">
      <Panel title="Geniffy connection"><Feedback {...status} />
        <dl className="kv"><dt>Project</dt><dd>{project?.name ?? 'Unavailable'}</dd>
          <dt>Project space</dt><dd>{project?.space ?? 'Unavailable'}</dd>
          <dt>Credential</dt><dd>{project?.credential_configured ? 'Configured' : 'Not configured'}</dd>
          <dt>Connection</dt><dd><StatusTag value={status.data?.connected && current ? 'connected' : status.loading ? 'checking' : 'unavailable'} /></dd>
          <dt>Key expiry</dt><dd>{current && status.data?.expires_at ? `${status.data.expires_at} (${status.data.expiry_source})` : 'Unavailable'}</dd>
          <dt>Review-first</dt><dd>{review.data?.review_first === true ? 'On' : review.data?.review_first === false ? 'Off' : 'Unavailable'}</dd></dl>
        {status.data?.message && <Feedback error={status.data.message} />}
      </Panel>
      <Panel title="Native MCP connection"><p>Set <code>GENIFFY_API_KEY</code> in the coding agent’s environment using that teammate’s restricted key.</p>
        <pre className="output">https://api.geniffy.com/mcp</pre>
        <ol className="instruction-list"><li>Codex · Set the server URL and <code>bearer_token_env_var</code> in your local Codex config, then restart.</li>
          <li>Claude Code and OpenCode · Configure the remote HTTP MCP endpoint with the bearer token from your environment.</li>
          <li>Each session · Call <code>briefing</code> with the current task, search dead ends, and save a handoff before leaving.</li></ol>
        <div className="actions"><a href="https://docs.geniffy.com/mcp/codex" target="_blank" rel="noreferrer">Codex setup</a>
          <a href="https://docs.geniffy.com/mcp/claude-code" target="_blank" rel="noreferrer">Claude Code <ArrowUpRight size={12} /></a>
          <a href="https://docs.geniffy.com/mcp" target="_blank" rel="noreferrer">Other clients</a>
          <a href={reviewUrl} target="_blank" rel="noreferrer">Geniffy Review</a></div>
      </Panel>
    </div>
  </>;
}
