import { useEffect, useState } from 'react';

export const categories = [
  'DECISION', 'FAILED_APPROACH', 'VERIFIED_FIX', 'BUG', 'ARCHITECTURE', 'CONVENTION',
  'HANDOFF', 'INCIDENT', 'REVIEW_FEEDBACK', 'PROJECT_CONTEXT',
] as const;
export type Category = typeof categories[number];
export interface Project {
  id: string; name: string; repository: string; space: string; credential_configured: boolean; created_at: string;
}
export interface Status { space: string; connected: boolean; key_configured: boolean; message?: string; expires_at?: string; expiry_source?: string }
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
  line?: string; card?: string;
  decision?: string; proposal?: string;
}
export interface NativeResult {
  memories?: NativeItem[]; attempts?: NativeItem[]; items?: NativeItem[]; saved?: NativeItem[]; skills?: NativeItem[];
  sessions?: NativeItem[]; total?: number; next?: number | null; drafts?: number; waiting?: number;
  review_first?: boolean; briefing?: string; context?: string;
  findings?: NativeItem[];
}
export interface Retrievals {
  average_ms: number | null; sample_size: number;
  items: { id: number; mode: string; milliseconds: number; succeeded: boolean; created_at: string }[];
}
export interface Benchmark {
  id: number; trial: string; task: string; condition: 'off' | 'on'; seconds: number; attempts: number;
  repeated_failures: number; tool_calls?: number; completed: boolean; notes: string; measurement_source: 'manual' | 'automated fixture';
}

export async function api<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`/api${path}`, {
    ...init, headers: init?.body ? { 'Content-Type': 'application/json' } : undefined,
  });
  if (response.status === 204) return undefined as T;
  const data = await response.json().catch(() => null);
  if (!response.ok) {
    const detail = data?.detail;
    throw new Error(typeof detail === 'string' ? detail
      : Array.isArray(detail) ? detail.map((entry) => `${entry.field}: ${entry.message}`).join(' ')
      : `Request failed (HTTP ${response.status}). Is the backend running?`);
  }
  if (data === null) throw new Error('The backend returned an unreadable response.');
  return data as T;
}

export function send<T>(path: string, method: string, data?: unknown) {
  return api<T>(path, { method, body: data === undefined ? undefined : JSON.stringify(data) });
}

export function useApi<T>(path: string | null, revision = 0) {
  const [state, setState] = useState<{ data?: T; error?: string; loading: boolean }>({ loading: true });
  useEffect(() => {
    const controller = new AbortController();
    if (!path) return;
    setState({ loading: true });
    api<T>(path, { signal: controller.signal }).then(
      (data) => { if (!controller.signal.aborted) setState({ data, loading: false }); },
      (error: Error) => { if (!controller.signal.aborted) setState({ error: error.message, loading: false }); },
    );
    return () => controller.abort();
  }, [path, revision]);
  return state;
}

export const date = (value?: string) => value ? new Date(value).toLocaleString(undefined, {
  dateStyle: 'medium', timeStyle: 'short',
}) : 'Date unavailable';

export const label = (value?: string) => value?.toLowerCase().replaceAll('_', ' ') ?? 'Unknown';
