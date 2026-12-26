import { useContext, useState } from 'react';
import { Link, useNavigate, useParams, useSearchParams } from 'react-router-dom';
import { Plus, Search, ArrowRight, GitPullRequest } from 'lucide-react';
import { categories, date, label, recallItems, send, useMemoryApi, ProjectMemoryAvailability } from './api';
import type { Handoff, NativeResult, RecordItem, Records } from './api';
import { ActionResult, Dialog, Feedback, Heading, NativeList, Panel, RecordList, StatusTag, lines, useAction, values } from './components';
import { useProjectPath, useProjectViewState } from './routes';

export function Explorer({ base, section }: { base: string; section?: 'records' | 'learned' }) {
  const projectPath = useProjectPath();
  const available = useContext(ProjectMemoryAvailability);
  const [route] = useSearchParams();
  const view = section ?? 'explorer';
  const [category, setCategory] = useProjectViewState<string>(view + '-category', '');
  const [query, setQuery] = useState('');
  const [agent, setAgent] = useState('');
  const [since, setSince] = useProjectViewState<string>(view + '-since', '');
  const [confidence, setConfidence] = useProjectViewState<string>(view + '-confidence', '');
  const [learning, setLearning] = useProjectViewState<string>(view + '-learning', '');
  const [factStatus, setFactStatus] = useProjectViewState<string>(view + '-factStatus', '');
  const [mode, setMode] = useProjectViewState<'records' | 'learned'>(view + '-mode', section ?? 'records');
  const [cursor, setCursor] = useState(0);
  const [showForm, setShowForm] = useState(false);
  const [agentFilter, setAgentFilter] = useState('');
  const params = new URLSearchParams({ cursor: String(cursor), view: 'full' });
  if (category) params.set('category', category);
  if (agentFilter) params.set('agent', agentFilter);
  const records = useMemoryApi<Records>(mode === 'records' ? `${base}/memories?${params}` : null);
  const facts = useMemoryApi<NativeResult>(mode === 'learned' ? `${base}/facts?cursor=${cursor}` : null);
  const next = mode === 'learned' ? facts.data?.next : records.data?.next;
  const textFilter = query.trim().toLowerCase();
  const filtered = records.data?.items.filter((item) =>
    (!textFilter || [item.title, item.summary, item.source_agent, item.details, item.evidence].some((field) => field?.toLowerCase().includes(textFilter)))
    && (!since || (item.created_at ?? '').slice(0, 10) >= since)
    && (!learning || item.learning_status === learning)
    && (!confidence || (item.confidence != null && item.confidence >= Number(confidence))),
  );
  return <>
    <Heading title={section === "records" ? "Engineering Records" : section === "learned" ? "Learned Facts" : "Memory Explorer"} subtitle="Browse engineering records and the facts Geniffy learned from this project."
      action={section !== "learned" && <button className="button primary" disabled={!available} onClick={() => setShowForm(!showForm)}><Plus size={17} />{showForm ? 'Close form' : 'Add record'}</button>} />
    {available && showForm && <RecordForm base={base} />}
    {!section && <Recall base={base} startTask={route.get('task') === '1'} />}
    <Panel title="Project memory">
      {!section && <div className="actions tabs view-switcher" role="group" aria-label="Memory views">
        <button className="button" aria-pressed={mode === 'records'} onClick={() => { setMode('records'); setCursor(0); }}>Structured records</button>
        <button className="button" aria-pressed={mode === 'learned'} onClick={() => { setMode('learned'); setCursor(0); }}>Learned facts</button>
        <Link className="panel-link" to={projectPath('/review')}>Review Queue <ArrowRight size={14} aria-hidden="true" /></Link>
      </div>}
      {mode === 'records' ? <>
        <div className="filters record-filters">
          <label>Type<select value={category} onChange={(event) => { setCategory(event.target.value); setCursor(0); }}>
            <option value="">All categories</option>{categories.map((item) => <option key={item} value={item}>{label(item)}</option>)}
          </select></label>
          <label className="grow">Search this page<input type="search" value={query} onChange={(event) => setQuery(event.target.value)} placeholder="Title or evidence" /></label>
        </div>
        <details className="disclosure">
          <summary>More filters{(agentFilter || since || confidence || learning) ? ' · active' : ''}</summary>
          <div className="filters">
          <form className="action-form" onSubmit={(event) => { event.preventDefault(); setAgentFilter(agent.trim()); setCursor(0); }}>
            <label>Exact source agent<input value={agent} onChange={(event) => setAgent(event.target.value)} maxLength={200} /></label>
            <button className="button small">Filter agent</button>
          </form>
          <label>From date<input type="date" value={since} onChange={(event) => setSince(event.target.value)} /></label>
          <label>Min. confidence<input type="number" min="0" max="1" step=".1" value={confidence} onChange={(event) => setConfidence(event.target.value)} /></label>
          <label>Learning status<select value={learning} onChange={(event) => setLearning(event.target.value)}>
            <option value="">Any status</option><option>learned</option><option>reading</option><option>failed</option>
          </select></label>
          </div>
        </details>
        <Feedback {...records} />{filtered && <RecordList items={filtered} />}
      </> : <>
        <div className="filters"><label>Geniffy fact status<select value={factStatus} onChange={(event) => setFactStatus(event.target.value)}>
          <option value="">Any status</option>{[...new Set(facts.data?.memories?.flatMap((item) => item.status ? [item.status] : []))].map((status) =>
            <option key={status} value={status}>{label(status)}</option>)}</select></label></div>
        <Feedback {...facts} />{facts.data && <NativeList items={(facts.data.memories ?? []).filter((item) => !factStatus || item.status === factStatus)}
          empty="No learned facts match this view." factLinks />}
      </>}
      <div className="actions">{cursor > 0 && <button className="button small" onClick={() => setCursor(0)}>First page</button>}
        {next != null && <button className="button small" onClick={() => setCursor(next)}>Next page</button>}</div>
    </Panel>
  </>;
}

export function Recall({ base, startTask = false }: { base: string; startTask?: boolean }) {
  const available = useContext(ProjectMemoryAvailability);
  const [mode, setMode] = useProjectViewState<string>(startTask ? 'briefing-mode' : 'recall-mode', startTask ? 'briefing' : 'search');
  const action = useAction();
  const [result, setResult] = useState<NativeResult>();
  return <Panel title={startTask ? 'Start a task with a briefing' : 'Search shared knowledge'}>
    <form className="action-form recall-form" onSubmit={(event) => {
      const d = values(event);
      if (!available) return;
      setResult(undefined);
      void action.run(async () => setResult(await send<NativeResult>(`${base}/${d.mode}`, 'POST', { cue: d.cue })));
    }}>
      <label className="grow">Task or error<input name="cue" autoFocus={startTask} required maxLength={2000} placeholder="What already failed while fixing asset resolution?" /></label>
      <label>Recall mode<select name="mode" value={mode} onChange={(event) => setMode(event.target.value)}><option value="search">Search</option><option value="dead-ends">Dead-End Firewall</option>
        <option value="briefing">Briefing</option><option value="context">RepoMentor context</option></select></label>
      <button className="button primary" disabled={!available || action.pending}><Search size={15} />{action.pending ? 'Searching' : 'Retrieve'}</button>
    </form><ActionResult {...action} />
    {available && result && (result.context || result.briefing ? <pre className="output recall-briefing">{result.context || result.briefing}</pre>
      : result.skills ? <>
        {Boolean(result.attempts?.length || recallItems(result).length) && <p className="feedback error" role="status">Geniffy found previous failures. Check their evidence before repeating an approach.</p>}
        <NativeList items={[...recallItems(result), ...(result.attempts ?? []), ...result.skills]} empty="Geniffy found no matching failures or verified skills." />
      </> : <NativeList items={recallItems(result)} empty="No matching facts or saved notes returned." factLinks />)}
  </Panel>;
}

function RecordForm({ base, record, finished }: { base: string; record?: RecordItem; finished?: (saved: RecordItem) => void }) {
  const action = useAction();
  const [kind, setKind] = useState<string>(record?.type ?? 'PROJECT_CONTEXT');
  const prompt = kind === 'ARCHITECTURE' || kind === 'DECISION' ? 'Context, decision, alternatives, trade-offs, consequences'
    : kind === 'INCIDENT' ? 'Symptom, component, investigation, root cause, resolution, prevention'
      : kind === 'FAILED_APPROACH' ? 'Related issue, attempted approach, why it failed, verified alternative' : 'Engineering context and reasoning';
  return <Panel title={record ? 'Edit engineering record' : 'Submit an engineering record'}><form className="form" onSubmit={(event) => {
    const form = event.currentTarget; const d = values(event);
    void action.run(async () => {
      const path = record ? `${base}/memories/${encodeURIComponent(record.id)}` : `${base}/memories`;
      const saved = await send<RecordItem>(path, record ? 'PATCH' : 'POST', {
        ...d, type: kind, confidence: d.confidence === '' ? null : Number(d.confidence), related_memories: lines(d.related_memories),
      });
      if (finished) finished(saved);
      else form.reset();
    }, 'Geniffy accepted the record. Check its learning status in Memory Explorer.');
  }}>
    <div className="form-row"><label>Category<select name="type" disabled={Boolean(record)} value={kind} onChange={(event) => setKind(event.target.value)}>
      {categories.filter((item) => item !== 'HANDOFF').map((item) => <option key={item} value={item}>{label(item)}</option>)}
    </select></label><label>Title<input name="title" defaultValue={record?.title} maxLength={200} required /></label></div>
    <label>Summary<textarea name="summary" defaultValue={record?.summary} maxLength={1200} required /></label>
    <label>Details<textarea name="details" defaultValue={record?.details} maxLength={4000} placeholder={prompt} /></label>
    <label>Evidence<textarea name="evidence" defaultValue={record?.evidence} maxLength={2000} required={kind === 'VERIFIED_FIX' || kind === 'FAILED_APPROACH'} /></label>
    <div className="form-row"><label>Source agent<input name="source_agent" defaultValue={record?.source_agent} readOnly={Boolean(record)} maxLength={200} required /></label>
      <label>Source session<input name="source_session" defaultValue={record?.source_session} maxLength={200} /></label></div>
    <div className="form-row"><label>File or issue reference<input name="source_reference" defaultValue={record?.source_reference} maxLength={500} /></label>
      <label>Confidence (optional)<input name="confidence" defaultValue={record?.confidence} type="number" min="0" max="1" step=".01" /></label></div>
    <label>Related source IDs, one per line<textarea name="related_memories" defaultValue={record?.related_memories?.join('\n')} rows={2} /></label>
    <button className="button primary" disabled={action.pending}>{record ? 'Save in Geniffy' : 'Submit to Geniffy'}</button><ActionResult {...action} />
  </form></Panel>;
}

export function Handoffs({ base }: { base: string }) {
  const available = useContext(ProjectMemoryAvailability);
  const projectPath = useProjectPath();
  const [cursor, setCursor] = useState(0);
  const [showForm, setShowForm] = useState(false);
  const handoffs = useMemoryApi<Records>(`${base}/handoffs?cursor=${cursor}`);
  return <>
    <Heading title="Agent Handoffs" subtitle="Keep track of completed work, blockers, and the next task a fresh agent can pick up."
      action={<button className="button primary" disabled={!available} onClick={() => setShowForm(!showForm)}><Plus size={17} />{showForm ? 'Close form' : 'New handoff'}</button>} />
    {available && showForm && <Dialog title="New agent handoff" close={() => setShowForm(false)}><HandoffForm path={`${base}/handoffs`} finished={() => setShowForm(false)} /></Dialog>}
    <Panel title="Shared handoffs" description="Open a handoff to see what changed, what’s blocked, and what to do next.">
      <Feedback {...handoffs} empty={handoffs.data?.items.length === 0 ? 'No handoffs have been recorded for this project.' : undefined} />
      <ul className="handoff-rows" aria-label="Project handoffs">{handoffs.data?.items.map((item) => <li key={item.id}>
        <Link to={projectPath(`/handoffs/${item.id}`)}><GitPullRequest size={18} /><div><strong>{item.title}</strong>
          <p>{item.source_agent} <ArrowRight size={12} /> {item.handoff?.receiving_agent || 'Unassigned'}</p>
          <small>{item.handoff?.next_steps[0] ? <>Next · {item.handoff.next_steps[0]}</> : item.handoff?.completed.at(-1) || 'Open task details'}</small></div>
          <StatusTag value={item.handoff?.status} /></Link>
      </li>)}</ul>
      <div className="actions">{cursor > 0 && <button className="button small" onClick={() => setCursor(0)}>First page</button>}
        {handoffs.data?.next != null && <button className="button small" onClick={() => setCursor(handoffs.data!.next!)}>Next page</button>}</div>
    </Panel>
  </>;
}

const handoffFields = [
  ['completed', 'Completed work'], ['verified_findings', 'Verified findings'], ['files_modified', 'Files modified'],
  ['blockers', 'Blockers'], ['next_steps', 'Next steps'], ['related_memories', 'Related source IDs'],
] as const;

function HandoffForm({ path, previous, finished }: { path: string; previous?: Handoff; finished: () => void }) {
  const action = useAction();
  return <Panel title={previous ? 'Update handoff' : 'Create handoff'}><form className="form" onSubmit={(event) => {
    const d = values(event);
    const attempts = lines(d.failed_attempts).map((line) => {
      const index = line.indexOf('|');
      return { approach: index < 0 ? line : line.slice(0, index).trim(), reason: index < 0 ? '' : line.slice(index + 1).trim() };
    });
    const payload = { task: d.task, source_agent: d.source_agent, receiving_agent: d.receiving_agent, status: d.status, failed_attempts: attempts,
      ...Object.fromEntries(handoffFields.map(([key]) => [key, lines(d[key])])) };
    void action.run(async () => { await send(path, previous ? 'PATCH' : 'POST', payload); finished(); }, 'Geniffy accepted the handoff.');
  }}>
    <div className="form-row"><label>Task<input name="task" defaultValue={previous?.task} maxLength={200} required /></label>
      <label>Source agent<input name="source_agent" defaultValue={previous?.source_agent} readOnly={Boolean(previous)} maxLength={200} required /></label></div>
    <label>Receiving agent<input name="receiving_agent" defaultValue={previous?.receiving_agent} maxLength={200} /></label>
    <label>Status<select name="status" defaultValue={previous?.status ?? 'handoff_pending'}>
      <option value="handoff_pending">Pending handoff</option><option value="in_progress">In progress</option><option value="completed">Completed</option>
    </select></label>
    <label>Failed approaches, “approach | reason” per line<textarea name="failed_attempts" defaultValue={previous?.failed_attempts.map((item) => `${item.approach} | ${item.reason}`).join('\n')} /></label>
    <div className="form-row">{handoffFields.map(([key, title]) => <label key={key}>{title}, one per line<textarea name={key} defaultValue={previous?.[key]?.join('\n')} /></label>)}</div>
    <button className="button primary" disabled={action.pending}>Save handoff</button><ActionResult {...action} />
  </form></Panel>;
}

export function MemoryDetail({ base }: { base: string }) {
  const projectPath = useProjectPath();
  const { id } = useParams();
  const path = `${base}/memories/${encodeURIComponent(id ?? '')}`;
  const state = useMemoryApi<RecordItem>(path);
  const action = useAction();
  const [remove, setRemove] = useState(false);
  const [editHandoff, setEditHandoff] = useState(false);
  const [editRecord, setEditRecord] = useState(false);
  const navigate = useNavigate();
  const item = state.data;
  if (!item) return <Feedback {...state} />;
  return <>
    <Heading title={item.title} subtitle={`${label(item.type)} · ${item.source_agent} · ${date(item.created_at)}`}
      action={item.handoff ? <button className="button primary" onClick={() => setEditHandoff(true)}>Update handoff</button>
        : !item.workflow && !item.source_text_unavailable && <button className="button primary" onClick={() => setEditRecord(true)}>Edit record</button>} />
    {item.handoff && <Panel title="Transfer briefing"><div className="handoff-banner">
      <div><small>Source agent</small><strong>{item.source_agent}</strong></div><ArrowRight size={18} />
      <div><small>Receiving agent</small><strong>{item.handoff.receiving_agent || 'Unassigned'}</strong></div>
      <StatusTag value={item.handoff.status} />
    </div><dl className="kv"><dt>Created</dt><dd>{date(item.created_at)}</dd>
      <dt>Completed</dt><dd>{item.completed_at ? date(item.completed_at) : item.handoff.status === 'completed' ? 'Time unavailable' : 'Still open'}</dd></dl>
      <div className="handoff-sections">{handoffFields.filter(([key]) => key !== 'related_memories').map(([key, title]) =>
        item.handoff![key].length > 0 && <section key={key}><h3>{title}</h3><ul>{item.handoff![key].map((line, i) => <li key={i}>{line}</li>)}</ul></section>)}
        {item.handoff.failed_attempts.length > 0 && <section><h3>Failed approaches</h3><ul>{item.handoff.failed_attempts.map((attempt, i) =>
          <li key={i}><strong>{attempt.approach}</strong> · {attempt.reason}</li>)}</ul></section>}</div>
    </Panel>}
    {item.workflow && <Panel title="Structured workflow evidence"><dl className="kv">
      {Object.entries(item.workflow.fields).map(([key, value]) => <div className="kv-pair" key={key}><dt>{label(key)}</dt><dd>
        {Array.isArray(value) ? <ul>{value.map((entry, i) => <li key={i}>{entry}</li>)}</ul> : value}</dd></div>)}</dl></Panel>}
    <Panel title="Source and evidence">
      {!item.handoff && <p>{item.summary}</p>}
      {!item.handoff && !item.workflow && item.details && <pre className="output">{item.details}</pre>}
      {item.evidence && <p className="evidence">{item.evidence}</p>}
      <dl className="kv"><dt>Geniffy source</dt><dd>{item.id}</dd><dt>Learning status</dt><dd>{label(item.learning_status)}</dd>
        <dt>Review</dt><dd>Engineering source note</dd><dt>Source session</dt><dd>{item.source_session || 'Unavailable'}</dd>
        <dt>Reference</dt><dd>{item.source_reference || 'Unavailable'}</dd><dt>Confidence</dt><dd>{item.confidence ?? 'Unavailable'}</dd></dl>
      <div className="actions">{item.related_memories?.map((ref) => <Link key={ref} to={projectPath(`/memory/${ref}`)}>{ref}</Link>)}</div>
      {item.attributions && <ul className="records">{item.attributions.map((source, index) => <li className="native-row" key={index}>
        <strong>{source.source_agent}</strong><span className="muted">{[source.source_session, source.source_reference].filter(Boolean).join(' · ')}</span>
        {source.evidence && <p>{source.evidence}</p>}
      </li>)}</ul>}
      <button className="button danger" onClick={() => setRemove(true)}>Delete Geniffy source</button>
    </Panel>
    {remove && <Dialog title="Delete Geniffy source?" close={() => setRemove(false)}>
      <p>Geniffy will remove this source and knowledge learned solely from it.</p>
      <div className="actions"><button className="button" onClick={() => setRemove(false)}>Cancel</button>
        <button className="button danger" disabled={action.pending} onClick={() => void action.run(async () => {
          await send(path, 'DELETE'); navigate(projectPath(item.handoff ? '/handoffs' : '/memory'));
        })}>Confirm source deletion</button></div><ActionResult {...action} />
    </Dialog>}
    {item.handoff && editHandoff && <Dialog title="Update handoff" close={() => setEditHandoff(false)}>
      <HandoffForm key={item.updated_at} path={`${base}/handoffs/${item.id}`} previous={item.handoff}
        finished={() => setEditHandoff(false)} />
    </Dialog>}
    {editRecord && <Dialog title="Edit record" close={() => setEditRecord(false)}>
      <RecordForm base={base} record={item} finished={(saved) => {
        setEditRecord(false);
        if (saved.id !== item.id) navigate(projectPath(`/memory/${saved.id}`), { replace: true });
      }} />
    </Dialog>}
  </>;
}

export function FactDetail({ base }: { base: string }) {
  const projectPath = useProjectPath();
  const { id } = useParams();
  const path = `${base}/facts/${encodeURIComponent(id ?? '')}`;
  const fact = useMemoryApi<Record<string, unknown>>(path);
  const action = useAction();
  const [remove, setRemove] = useState(false);
  const navigate = useNavigate();
  return <><Heading title="Learned fact" subtitle={`Geniffy memory ${id}`} />
    <Panel title="Fact, source, and history"><Feedback {...fact} />
      {fact.data && <><details open><summary>Geniffy fact, provenance, and correction history</summary>
        <pre className="output">{JSON.stringify(fact.data, null, 2)}</pre></details>
        <form className="form" onSubmit={(event) => {
          const data = values(event);
          void action.run(async () => { await send(path, 'PATCH', data); }, 'Geniffy applied the correction.');
        }}><label>Corrected statement<textarea name="text" required maxLength={2000} /></label>
          <div className="actions"><button className="button primary" disabled={action.pending}>Correct in Geniffy</button>
            <button type="button" className="button danger" disabled={action.pending} onClick={() => setRemove(true)}>Forget fact</button></div><ActionResult {...action} />
        </form></>}
    </Panel>
    {remove && <Dialog title="Forget learned fact?" close={() => setRemove(false)}>
      <p>Geniffy will remove this learned fact. Its source is managed separately.</p>
      <div className="actions"><button className="button" onClick={() => setRemove(false)}>Cancel</button>
        <button className="button danger" disabled={action.pending} onClick={() => void action.run(async () => { await send(path, 'DELETE'); navigate(projectPath('/memory')); })}>Confirm forget</button></div>
      <ActionResult {...action} />
    </Dialog>}
  </>;
}
