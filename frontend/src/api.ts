import { createContext, useCallback, useContext, useEffect, useRef, useSyncExternalStore } from 'react';
import { ApiError, defaultPolicy, QueryCache, queryScope } from './query-cache';
import type { QueryAccess, QueryPolicy } from './query-cache';

export const QueryContext = createContext<{
  spaces: Readonly<Record<string, string>>; access?: QueryAccess;
}>({ spaces: {} });
export const queries = new QueryCache();
export const ProjectMemoryAvailability = createContext(true);
const projectBase = (path: string) => path.match(/^\/(?:workspaces\/[^/?]+\/)?projects\/[^/?]+/)?.[0];
const getProjectId = (path: string) => projectBase(path)?.split('/').at(-1);

if (typeof window !== 'undefined') {
  window.addEventListener('focus', () => {
    if (!document.hidden) queries.refreshStale();
  });
}

export const categories = [
  'DECISION', 'FAILED_APPROACH', 'VERIFIED_FIX', 'BUG', 'ARCHITECTURE', 'CONVENTION',
  'HANDOFF', 'INCIDENT', 'REVIEW_FEEDBACK', 'PROJECT_CONTEXT',
] as const;
export type Category = typeof categories[number];
export interface Project {
  id: string; name: string; repository: string; space: string; credential_configured: boolean; created_at: string;
}
export interface Status { space: string; connected: boolean; key_configured: boolean; message?: string; expires_at?: string; expiry_source?: string; auth_failed?: boolean }
export interface Handoff {
  task: string; source_agent: string; status: string; completed: string[]; verified_findings: string[];
  failed_attempts: { approach: string; reason: string }[]; files_modified: string[]; blockers: string[];
  next_steps: string[]; related_memories: string[];
  receiving_agent?: string;
}
export interface RecordItem {
  id: string; type: Category; title: string; summary: string; details?: string; evidence?: string;
  source_agent: string; source_session?: string; source_reference?: string; confidence?: number;
  learning_status?: string; created_at?: string; updated_at?: string; handoff?: Handoff;
  related_memories?: string[]; duplicate?: boolean;
  completed_at?: string;
  workflow?: { kind: string; fields: Record<string, string | string[]> };
  source_text_unavailable?: boolean;
  attributions?: { source_agent: string; source_session: string; source_reference: string; evidence: string }[];
}
export interface Records { items: RecordItem[]; total: number | null; next?: number | null }
export interface NativeItem {
  id?: number | string; title?: string; text?: string; statement?: string; summary?: string; status?: string;
  created_at?: string; learned_at?: string; tool?: string; subject?: string; kind?: string; proof?: unknown; source?: unknown;
  line?: string; card?: string; passage?: string;
  decision?: string; proposal?: string;
}
export interface NativeResult {
  memories?: NativeItem[]; attempts?: NativeItem[]; items?: NativeItem[]; saved?: NativeItem[]; skills?: NativeItem[];
  sessions?: NativeItem[]; total?: number; next?: number | null; drafts?: number; waiting?: number;
  review_first?: boolean; briefing?: string; context?: string;
  findings?: NativeItem[];
  lessons?: NativeItem[]; episodes?: NativeItem[]; intentions?: NativeItem[];
}

export function recallItems(result: NativeResult) {
  return [...(result.memories ?? []), ...(result.saved ?? []), ...(result.lessons ?? []),
    ...(result.episodes ?? []), ...(result.intentions ?? [])];
}
export interface Retrievals {
  average_ms: number | null; sample_size: number;
  items: { id: number | string; mode: string; milliseconds: number; succeeded: boolean; created_at: string }[];
}
export interface Benchmark {
  id: number | string; trial: string; task: string; condition: 'off' | 'on'; seconds: number; attempts: number;
  repeated_failures: number; tool_calls?: number; completed: boolean; notes: string; measurement_source: 'manual' | 'automated fixture';
}

export async function api<T>(path: string, init?: RequestInit): Promise<T> {
  const headers = new Headers(init?.headers);
  if (init?.body) headers.set('Content-Type', 'application/json');
  const response = await fetch(`/api${path}`, {
    ...init, headers, credentials: 'same-origin',
  });
  if (!init?.signal?.aborted && response.headers.get('X-MEMORA-Session') === 'invalid' && path !== '/auth/me') {
    window.dispatchEvent(new Event('memora:session-invalid'));
  }
  if (response.status === 204) return undefined as T;
  const data = await response.json().catch(() => null);
  if (!response.ok) {
    const detail = data?.detail;
    throw new ApiError(typeof detail === 'string' ? detail
      : Array.isArray(detail) ? detail.map((entry) => `${entry.field}: ${entry.message}`).join(' ')
      : `Request failed (HTTP ${response.status}). Is the backend running?`, response.status);
  }
  if (data === null) throw new Error('The backend returned an unreadable response.');
  return data as T;
}

export async function send<T>(path: string, method: string, data?: unknown) {
  const base = projectBase(path) ?? '';
  const id = getProjectId(path);
  let result: T;
  try {
    result = await api<T>(path, { method, body: data === undefined ? undefined : JSON.stringify(data) });
  } catch (error) {
    if (error instanceof ApiError && [401, 403].includes(error.status)) queries.clearAuthorization();
    throw error;
  }
  if (!id && path === '/projects' || id && path === base) {
    queries.invalidate((key) => key === '/projects' || key === base);
    return result;
  }
  if (!id) return result;
  const endpoint = path.slice(base.length);
  const matches = (key: string, pattern: RegExp) => key.startsWith(`${base}/`) && pattern.test(key.slice(base.length));
  if (/^\/(?:briefing|context|search|dead-ends|workflows\/[^/]+\/recall)$/.test(endpoint)) {
    queries.invalidate((key) => key === `${base}/retrievals`);
  } else if (endpoint === '/benchmarks') {
    queries.invalidate((key) => key === `${base}/benchmarks`);
  } else if (endpoint.startsWith('/facts/')) {
    const factId = endpoint.split('/').at(-1);
    queries.invalidate((key) => key === path, () => undefined, method !== 'DELETE');
    queries.invalidate((key) => matches(key, /^\/facts(?:\?|$)/),
      (old) => removeRow(old, 'memories', (row) => String(row.id) === factId));
    if (method === 'DELETE') {
      // Forgetting can also redact the underlying source. Drop hydrated details until reread.
      queries.invalidate((key) => matches(key, /^\/memories\/[^/?]+$/), () => undefined);
      queries.invalidate((key) => matches(key, /^\/(?:memories|workflows\/[^/?]+|handoffs)(?:\?|$)/));
    }
  } else if (/^\/(?:memories|handoffs|workflows)(?:\/|$)/.test(endpoint)) {
    const record = result as RecordItem | undefined;
    const deleted = method === 'DELETE' ? endpoint.split('/').at(-1) : undefined;
    const previous = method === 'PATCH' && endpoint.startsWith('/memories/') ? endpoint.split('/').at(-1) : undefined;
    const recordId = deleted || record?.id;
    const handoff = endpoint.startsWith('/handoffs');
    const workflow = record?.workflow?.kind;
    const category = record?.type;
    queries.invalidate((key) => {
      if (!key.startsWith(`${base}/`)) return false;
      const suffix = key.slice(base.length);
      if (recordId && suffix === `/memories/${recordId}`) return !deleted;
      if (suffix === '/analytics' || suffix === '/summary' || /^\/facts(?:\?|$)/.test(suffix)) return true;
      if (/^\/memories(?:\?|$)/.test(suffix)) {
        const filter = new URL(key, 'http://memora.local').searchParams.get('category');
        return !filter || !category || filter === category;
      }
      if (/^\/handoffs(?:\?|$)/.test(suffix)) return handoff || !!deleted;
      return /^\/workflows\/[^/?]+(?:\?|$)/.test(suffix) &&
        (!!deleted || suffix.split('?')[0] === `/workflows/${workflow}`);
    }, (old, key) => {
      if (recordId && key === `${base}/memories/${recordId}`) return deleted ? undefined : record;
      if (!deleted) return old;
      if (matches(key, /^\/facts(?:\?|$)/)) return removeRow(old, 'memories', (row) => {
        return isFromSource(row, deleted);
      });
      return removeRow(old, 'items', (row) => row.id === deleted);
    });
    if (deleted) {
      queries.invalidate((key) => key === `${base}/memories/${deleted}`, () => undefined, false);
      queries.invalidate((key) => matches(key, /^\/facts\/\d+$/), (old) => {
        if (!old || typeof old !== 'object') return old;
        const fact = old as Record<string, unknown>;
        return isFromSource(fact, deleted) ? undefined : fact;
      }, false);
    }
    if (previous && previous !== recordId) {
      queries.invalidate((key) => key === `${base}/memories/${previous}`, () => undefined, false);
    }
  }
  return result;
}

function isFromSource(row: Record<string, unknown>, id: string) {
  const source = row.source as { id?: string; source_id?: string } | undefined;
  return [id, `source:${id}`].some((key) => [source?.id, source?.source_id, row.source_id].includes(key));
}

function removeRow(data: unknown, field: string, matches: (row: Record<string, unknown>) => boolean) {
  if (!data || typeof data !== 'object') return data;
  const page = data as Record<string, unknown>;
  const rows = page[field];
  if (!Array.isArray(rows)) return data;
  const remaining = rows.filter((row) => !matches(row));
  return remaining.length === rows.length ? data : {
    ...page, [field]: remaining, total: typeof page.total === 'number' ? page.total - (rows.length - remaining.length) : page.total,
  };
}

export function refreshReviewOnReturn(base: string) {
  function refresh() {
    window.removeEventListener('focus', refresh, true);
    queries.invalidate((key) => key === `${base}/review` || key === `${base}/review/decided`);
  }
  window.addEventListener('focus', refresh, true);
}

export function useMemoryApi<T>(path: string | null) {
  const available = useContext(ProjectMemoryAvailability);
  const policy = path && /\/(?:memories|facts|handoffs|analytics|activity|workflows)(?:\/|\?|$)/.test(path)
    ? memoryReadPolicy : defaultPolicy;
  return useApi<T>(available ? path : null, 0, policy);
}

const memoryReadPolicy: QueryPolicy = { staleMs: 60_000, expireMs: defaultPolicy.expireMs };

export function useApi<T>(path: string | null, revision = 0, policy: QueryPolicy = defaultPolicy) {
  const { spaces, access } = useContext(QueryContext);
  const project = (path?.startsWith('/projects/') && getProjectId(path)) || null;
  const scope = queryScope(project, project ? spaces[project] ?? null : null, access);
  const entry = queries.entry(path, scope, policy);
  const last = useRef({ entry, revision });
  const subscribe = useCallback((listener: () => void) => queries.subscribe(entry, listener), [entry]);
  const snapshot = useCallback(() => queries.snapshot<T>(entry), [entry]);
  useEffect(() => {
    const force = last.current.entry === entry && last.current.revision !== revision;
    last.current = { entry, revision };
    if (!entry) return;
    void queries.ensure(entry, async (signal) => {
      if (entry.path !== '/geniffy/status') return api<T>(entry.path, { signal });
      // The backend only returns health fields for the authorized demo account.
      const { connected, space, key_configured, message, expires_at, expiry_source, auth_failed } =
        await api<Status>(entry.path, { signal });
      if (auth_failed && !signal.aborted) queries.clearAuthorization();
      return { connected, space, key_configured, message, expires_at, expiry_source, auth_failed };
    }, force);
  }, [entry, revision]);
  return useSyncExternalStore(subscribe, snapshot);
}

export const date = (value?: string) => value ? new Date(value).toLocaleString(undefined, {
  dateStyle: 'medium', timeStyle: 'short',
}) : 'Date unavailable';

export const label = (value?: string) => value?.toLowerCase().replaceAll('_', ' ') ?? 'Unknown';
