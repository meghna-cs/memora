import { useEffect, useRef, useState } from 'react';
import type { FormEvent, ReactNode } from 'react';
import { AlertTriangle, ArrowUpRight, CheckCircle2, Database, RefreshCw, X } from 'lucide-react';
import { Link } from 'react-router-dom';
import { date, label } from './api';
import type { NativeItem, RecordItem } from './api';
import { useProjectPath } from './routes';

export function Panel({ title, children, action, description }: { title: string; children: ReactNode; action?: ReactNode; description?: string }) {
  return <section className="panel"><header className="panel-head"><div><h2>{title}</h2>
    {description && <p>{description}</p>}
  </div>{action}</header>{children}</section>;
}

export function Heading({ title, subtitle, action, context = false }: { title: string; subtitle: string; action?: ReactNode; context?: boolean }) {
  return <div className={context ? 'heading context-heading' : 'heading'}><div><h1>{title}</h1><p>{subtitle}</p></div>{action}</div>;
}

export function Feedback({ loading, refreshing, data, error, empty }: {
  loading?: boolean; refreshing?: boolean; data?: unknown; error?: string; empty?: string;
}) {
  if (loading) return <div className="skeleton" role="status" aria-label="Loading section">
    <span /><span /><span />
  </div>;
  if (error) return <p className={`feedback ${data === undefined ? 'error' : 'stale'}`} role={data === undefined ? 'alert' : 'status'}>
    <AlertTriangle size={17} aria-hidden="true" />{data === undefined ? error : `Showing last loaded data. ${error}`}
  </p>;
  if (refreshing) return <p className="feedback refreshing" role="status"><RefreshCw size={13} aria-hidden="true" />Refreshing…</p>;
  if (empty) return <p className="feedback empty"><Database size={17} aria-hidden="true" />{empty}</p>;
  return null;
}

export function Dialog({ title, close, children, backdrop = false, wide = false }: { title: string; close: () => void; children: ReactNode; backdrop?: boolean; wide?: boolean }) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const node = ref.current;
    node?.showModal();
    return () => node?.close();
  }, []);
  const outside = (event: React.PointerEvent<HTMLDialogElement>) => {
    const rect = event.currentTarget.getBoundingClientRect();
    return event.target === event.currentTarget && (event.clientX < rect.left || event.clientX > rect.right ||
      event.clientY < rect.top || event.clientY > rect.bottom);
  };
  const pressedOutside = useRef(false);
  return <dialog ref={ref} className={wide ? "dialog connection-dialog" : "dialog"}
    onPointerDown={(event) => { pressedOutside.current = outside(event); }}
    onPointerUp={(event) => { if (backdrop && pressedOutside.current && outside(event)) close(); }} aria-label={title} onCancel={(event) => { event.preventDefault(); close(); }}>
    <header className="panel-head"><h2>{title}</h2><button type="button" aria-label="Close dialog" className="icon-button" onClick={close}><X size={19} /></button></header>
    {children}
  </dialog>;
}

export function StatusTag({ value }: { value?: string }) {
  const tone = ['learned', 'completed', 'resolved', 'accepted', 'connected', 'approved', 'active', 'enabled'].includes(value ?? '') ? 'mint'
    : ['failed', 'rejected', 'unavailable'].includes(value ?? '') ? 'red'
      : ['reading', 'handoff_pending', 'draft', 'proposed', 'investigating', 'pending', 'off'].includes(value ?? '') ? 'amber' : '';
  return <span className={`tag ${tone}`}>{label(value)}</span>;
}

const recordTones: Partial<Record<RecordItem['type'], string>> = {
  DECISION: 'decision', ARCHITECTURE: 'decision', FAILED_APPROACH: 'amber', VERIFIED_FIX: 'mint',
  BUG: 'red', INCIDENT: 'red', HANDOFF: 'handoff',
};

export function RecordList({ items, empty = 'No engineering records match this view.' }: { items: RecordItem[]; empty?: string }) {
  const projectPath = useProjectPath();
  if (!items.length) return <Feedback empty={empty} />;
  return <ul className="records engineering-records">{items.map((item) =>
    <li key={item.id}><Link to={projectPath(`/memory/${item.id}`)}><div>
      <span className={`tag ${recordTones[item.type] ?? ''}`}>{label(item.type)}</span>
      <strong>{item.title}</strong>{(item.handoff || item.summary) && <span className="muted">{item.handoff ? label(item.handoff.status) : item.summary}</span>}
    </div><div className="record-meta"><span>{item.source_agent}</span><time>{date(item.created_at)}</time>
      <StatusTag value={item.handoff?.status || item.learning_status} />
      {item.confidence != null && <small>Confidence {item.confidence}</small>}
      <ArrowUpRight size={15} /></div></Link></li>,
  )}</ul>;
}

export function NativeList({ items, empty, factLinks = false }: { items: NativeItem[]; empty: string; factLinks?: boolean }) {
  const projectPath = useProjectPath();
  if (!items.length) return <Feedback empty={empty} />;
  return <ul className="records">{items.map((item, index) => {
    const text = item.text || item.passage;
    const heading = item.title || item.subject || item.statement || text || item.line || item.summary || item.tool || `Geniffy item ${item.id ?? index + 1}`;
    const factId = String(item.id ?? '');
    return <li key={`${factId}-${index}`} className="native-row memory-result">
      <div className="memory-result-heading">
        {factLinks && /^\d+$/.test(factId) ? <Link to={projectPath(`/facts/${factId}`)}><strong>{heading}</strong><ArrowUpRight size={15} /></Link> : <strong>{heading}</strong>}
        {(item.kind || item.status) && <StatusTag value={item.status || item.kind} />}
      </div>
      {text && text !== heading && <p>{text}</p>}
      {item.card && <pre className="output">{item.card}</pre>}
      {(item.created_at || item.learned_at) && <small>{date(item.created_at || item.learned_at)}</small>}
    </li>;
  })}</ul>;
}

export function useAction() {
  const [pending, setPending] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  async function run(operation: () => Promise<void>, success = '') {
    setPending(true); setError(''); setNotice('');
    try { await operation(); setNotice(success); }
    catch (failure) { setError(failure instanceof Error ? failure.message : 'The operation failed.'); }
    finally { setPending(false); }
  }
  return { pending, error, notice, run };
}

export function ActionResult({ error, notice }: { error: string; notice: string }) {
  return <>{error && <Feedback error={error} />}{notice && <p className="notice" role="status"><CheckCircle2 size={16} aria-hidden="true" />{notice}</p>}</>;
}

export const values = (event: FormEvent<HTMLFormElement>) => {
  event.preventDefault();
  return Object.fromEntries(new FormData(event.currentTarget).entries()) as { [key: string]: string };
};
export const lines = (value: string) => value.split('\n').map((line) => line.trim()).filter(Boolean);
