import { useContext, useState } from 'react';
import { BookOpenText, Crosshair, GitPullRequest, Landmark, Search } from 'lucide-react';
import { Link, Navigate, useParams } from 'react-router-dom';
import { send, useMemoryApi, ProjectMemoryAvailability } from './api';
import type { NativeResult, Records } from './api';
import { ActionResult, Dialog, Feedback, Heading, NativeList, Panel, RecordList, lines, useAction, values } from './components';
import { useProjectPath } from './routes';

type Field = { key: string; label: string; lines?: boolean; options?: string[] };
const studio = {
  architecture: { title: 'Architecture Guardian', icon: Landmark, description: 'Trace design decisions and their trade-offs.',
    fields: [{ key: 'decision', label: 'Decision' }, { key: 'context', label: 'Context' },
      { key: 'alternatives', label: 'Alternatives, one per line', lines: true }, { key: 'tradeoffs', label: 'Trade-offs' },
      { key: 'consequences', label: 'Consequences' }, { key: 'state', label: 'Decision status', options: ['proposed', 'accepted', 'superseded'] }] },
  repo: { title: 'RepoMentor', icon: BookOpenText, description: 'Find an entry point, the owning team, and how to verify an operation.',
    fields: [{ key: 'component', label: 'Component' }, { key: 'entry_point', label: 'File or entry point' }, { key: 'purpose', label: 'Purpose' },
      { key: 'procedure', label: 'Runbook steps, one per line', lines: true }, { key: 'verification', label: 'Verification command or check' },
      { key: 'owner', label: 'Owner' }] },
  review: { title: 'ReviewDNA', icon: GitPullRequest, description: 'Turn recurring review findings into actionable checks.',
    fields: [{ key: 'finding', label: 'Review finding' }, { key: 'trigger', label: 'When this rule applies' },
      { key: 'expected_change', label: 'Expected change' }, { key: 'verification', label: 'How to verify it' },
      { key: 'severity', label: 'Severity', options: ['advisory', 'major', 'blocking'] }] },
  incident: { title: 'IncidentMemory', icon: Crosshair, description: 'Recover what failed, what fixed it, and how to prevent recurrence.',
    fields: [{ key: 'component', label: 'Affected component' }, { key: 'symptom', label: 'Observed symptom' },
      { key: 'root_cause', label: 'Root cause or current hypothesis' }, { key: 'resolution', label: 'Resolution or mitigation so far' },
      { key: 'verification', label: 'Verification' }, { key: 'prevention', label: 'Prevention' },
      { key: 'state', label: 'Incident status', options: ['investigating', 'mitigated', 'resolved'] }] },
} satisfies Record<string, { title: string; icon: typeof Landmark; description: string; fields: Field[] }>;
type Kind = keyof typeof studio;

export function WorkflowStudio({ base }: { base: string }) {
  const projectPath = useProjectPath();
  const { kind } = useParams();
  if (kind && !Object.hasOwn(studio, kind)) return <Navigate to={projectPath('/workflows')} replace />;
  return <>
    {!kind && <Heading title="Workflow Studio" subtitle="Capture evidence in a format that fits the engineering decision." />}
    <nav className="studio-nav" aria-label="Engineering workflows">{(Object.keys(studio) as Kind[]).map((key) => {
      const { icon: Icon, title, description } = studio[key];
      return <Link key={key} to={projectPath(`/workflows/${key}`)} aria-current={key === kind ? 'page' : undefined}>
        <Icon size={18} /><strong>{title}</strong>{!kind && <span>{description}</span>}
      </Link>;
    })}</nav>
    {kind && <Workflow key={kind} base={base} kind={kind as Kind} />}
  </>;
}

function Workflow({ base, kind }: { base: string; kind: Kind }) {
  const available = useContext(ProjectMemoryAvailability);
  const { title, description } = studio[kind];
  const fields: Field[] = studio[kind].fields;
  const [editing, setEditing] = useState(false);
  const [cursor, setCursor] = useState(0);
  const [recall, setRecall] = useState<NativeResult>();
  const save = useAction();
  const search = useAction();
  const path = `${base}/workflows/${kind}`;
  const entries = useMemoryApi<Records>(`${path}?cursor=${cursor}`);
  return <>
    <Heading title={title} subtitle={description} action={<button className="button primary" disabled={!available} onClick={() => setEditing(true)}>Create record</button>} />
    {kind === 'repo' && <p className="muted">Runbooks link to evidence supplied by contributors. Repository contents and history are not ingested.</p>}
    <Panel title="Retrieve from this workflow">
      <form className="action-form" onSubmit={(event) => {
        const data = values(event);
        if (!available) return;
        setRecall(undefined);
        void search.run(async () => setRecall(await send<NativeResult>(`${path}/recall`, 'POST', data)));
      }}><label className="grow">Question<input name="cue" required maxLength={2000} /></label>
        <button className="button primary" disabled={!available || search.pending}><Search size={16} /> Retrieve</button></form>
      <Feedback loading={search.pending} /><ActionResult {...search} />
      {available && recall && <><pre className="output">{recall.context}</pre><NativeList items={recall.memories ?? []} empty="No learned facts matched." factLinks /></>}
    </Panel>
    <Panel title="Evidence ledger"><Feedback {...entries} />{entries.data && <RecordList items={entries.data.items} />}
      <div className="actions">{cursor > 0 && <button className="button" onClick={() => setCursor(0)}>First page</button>}
        {entries.data?.next != null && <button className="button" onClick={() => setCursor(entries.data!.next!)}>Next page</button>}</div>
      <ActionResult error={editing ? '' : save.error} notice={save.notice} />
    </Panel>
    {available && editing && <Dialog title={`Create ${title} record`} close={() => setEditing(false)}>
      <form className="form" onSubmit={(event) => {
        const data = values(event);
        const payload: Record<string, string | string[]> = { ...data, workflow: kind, related_memories: lines(data.related_memories) };
        for (const field of fields) if (field.lines) payload[field.key] = lines(data[field.key]);
        void save.run(async () => { await send(`${base}/workflows`, 'POST', payload); setEditing(false); },
          'Source saved to Geniffy. Learning status appears in the evidence ledger.');
      }}>
        <label>Title<input name="title" required maxLength={200} /></label>
        {fields.map((field) => <label key={field.key}>{field.label}{field.options
          ? <select name={field.key}>{field.options.map((option) => <option key={option}>{option}</option>)}</select>
          : <textarea name={field.key} required maxLength={field.lines ? 6000 : 500} rows={field.lines ? 3 : 2} />}</label>)}
        <div className="form-row"><label>Source agent<input name="source_agent" required maxLength={200} /></label>
          <label>File, issue or review reference<input name="source_reference" required maxLength={500} /></label></div>
        <label>Evidence<textarea name="evidence" required maxLength={500} /></label>
        <label>Related source IDs, one per line<textarea name="related_memories" rows={2} /></label>
        <ActionResult error={save.error} notice="" /><button className="button primary" disabled={save.pending}>Save to Geniffy</button>
      </form>
    </Dialog>}
  </>;
}
