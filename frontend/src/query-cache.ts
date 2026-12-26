export interface QueryState<T> {
  data?: T;
  error?: string;
  errorStatus?: number;
  loading: boolean;
  refreshing?: boolean;
}

export interface QueryPolicy {
  staleMs: number;
  expireMs: number;
}

export interface QueryAccess {
  userId: string;
  workspaceId?: string;
  authorizationVersion: string;
}

export function queryScope(projectId: string | null, space: string | null, access?: QueryAccess) {
  // Use non-secret identifiers. The access fields are empty in the local prototype.
  return JSON.stringify([
    access?.userId ?? null, access?.workspaceId ?? null, access?.authorizationVersion ?? null, projectId, space,
  ]);
}

type Loader = (signal: AbortSignal) => Promise<unknown>;
type Listener = () => void;
const pending: QueryState<never> = { loading: true };
const disabled: QueryState<never> = { loading: false };

interface Entry {
  key: string;
  path: string;
  scope: string;
  state: QueryState<unknown>;
  updatedAt: number | null;
  invalidated?: boolean;
  generation: number;
  policy: QueryPolicy;
  listeners: Set<Listener>;
  load?: Loader;
  flight?: Promise<void>;
  controller?: AbortController;
}

export class ApiError extends Error {
  constructor(message: string, public status: number) { super(message); }
}

export function normalizeQuery(path: string) {
  const url = new URL(path, 'http://memora.local');
  const projectPath = url.pathname.replace(/^\/(?:workspaces\/[^/]+\/)?projects\/[^/]+/, '');
  if (/^\/(?:memories|facts|handoffs|workflows\/[^/]+)$/.test(projectPath)) {
    if (url.searchParams.get('cursor') === '0') url.searchParams.delete('cursor');
  }
  if (projectPath === '/memories' && url.searchParams.get('limit') === '20') url.searchParams.delete('limit');
  url.searchParams.sort();
  return url.pathname + url.search;
}

export const defaultPolicy: QueryPolicy = { staleMs: 30_000, expireMs: 300_000 };
const localRead = (path: string) => /^\/projects(?:\/[^/]+(?:\/(?:benchmarks|retrievals))?)?(?:\?|$)/.test(path);

export class QueryCache {
  private entries = new Map<string, Entry>();

  constructor(private now = Date.now, private capacity = 256) {}

  clear() {
    const entries = [...this.entries.values()];
    this.entries.clear();
    for (const entry of entries) {
      this.reset(entry);
      this.publish(entry, pending);
    }
  }

  entry(path: string | null, scope: string, policy = defaultPolicy): Entry | undefined {
    if (!path) return;
    const normalized = normalizeQuery(path);
    const key = JSON.stringify([scope, normalized]);
    let item = this.entries.get(key);
    if (!item) {
      for (const [oldKey, old] of this.entries) {
        if (!old.listeners.size && !old.flight &&
            (this.expired(old) || this.entries.size >= this.capacity)) this.entries.delete(oldKey);
        if (this.entries.size < this.capacity) break;
      }
      item = { key, path: normalized, scope, state: pending, updatedAt: null, generation: 0, policy, listeners: new Set() };
      this.entries.set(key, item);
    }
    return item;
  }

  snapshot<T>(entry?: Entry): QueryState<T> {
    if (!entry) return disabled;
    return (this.expired(entry) ? pending : entry.state) as QueryState<T>;
  }

  subscribe(entry: Entry | undefined, listener: Listener) {
    if (!entry) return () => {};
    entry.listeners.add(listener);
    return () => { entry.listeners.delete(listener); };
  }

  ensure(entry: Entry, load: Loader, force = false): Promise<void> {
    entry.load = load;
    if (entry.flight) return entry.flight;
    if (!force && !entry.invalidated && entry.updatedAt !== null && !this.expired(entry) &&
        this.now() - entry.updatedAt < entry.policy.staleMs) return Promise.resolve();
    const generation = entry.generation;
    const controller = new AbortController();
    entry.controller = controller;
    const data = this.expired(entry) ? undefined : entry.state.data;
    if (data === undefined) entry.updatedAt = null;
    this.publish(entry, { data, loading: data === undefined, refreshing: data !== undefined });
    const flight = Promise.resolve().then(() => {
      if (entry.generation !== generation) return;
      return load(controller.signal);
    }).then((result) => {
      if (entry.generation !== generation) return;
      entry.updatedAt = this.now();
      entry.invalidated = false;
      this.publish(entry, { data: result, loading: false });
    }, (error: unknown) => {
      if (entry.generation !== generation) return;
      const workspaceQuery = /^\/workspaces(?:\/|$)/.test(entry.path);
      const workspaceDenied = workspaceQuery && error instanceof ApiError && [401, 403, 404].includes(error.status);
      if (!workspaceQuery && error instanceof ApiError && [401, 403].includes(error.status)) {
        this.clearAuthorization(entry.scope);
      }
      if (workspaceDenied) {
        entry.updatedAt = null;
        if (/^\/workspaces\/[^/]+(?:\/projects\/[^/?]+)?$/.test(entry.path)) {
          this.invalidate((path, scope) => scope === entry.scope && path.startsWith(`${entry.path}/`),
            () => undefined, false);
        }
      }
      this.publish(entry, {
        data: workspaceDenied ? undefined : entry.state.data, loading: false,
        error: error instanceof Error ? error.message : 'The request failed.',
        errorStatus: error instanceof ApiError ? error.status : undefined,
      });
    }).finally(() => {
      if (entry.flight === flight) {
        entry.flight = undefined;
        entry.controller = undefined;
      }
    });
    entry.flight = flight;
    return flight;
  }

  invalidate(match: (path: string, scope: string) => boolean, update?: (data: unknown, path: string) => unknown,
    refresh = true) {
    for (const entry of this.entries.values()) {
      if (!match(entry.path, entry.scope)) continue;
      const previous = this.expired(entry) ? undefined : entry.state.data;
      const data = update ? update(previous, entry.path) : previous;
      const updatedAt = data === undefined ? null : data === previous ? entry.updatedAt : this.now();
      this.reset(entry);
      entry.updatedAt = updatedAt;
      entry.invalidated = true;
      this.publish(entry, { data, loading: data === undefined });
      if (refresh && entry.listeners.size && entry.load) void this.ensure(entry, entry.load, true);
    }
  }

  clearAuthorization(scope?: string) {
    for (const entry of this.entries.values()) {
      if ((scope && entry.scope !== scope) || localRead(entry.path) || entry.path === '/geniffy/status') continue;
      this.reset(entry);
      this.publish(entry, { loading: false, error: 'Geniffy authorization must be rechecked.' });
    }
  }

  refreshStale(match?: (path: string) => boolean) {
    for (const entry of this.entries.values()) {
      if (entry.listeners.size && entry.load && (!match || match(entry.path))
          && (entry.path !== '/geniffy/status' || this.expired(entry))) {
        void this.ensure(entry, entry.load);
      }
    }
  }

  refreshActive(match: (path: string) => boolean) {
    for (const entry of this.entries.values()) {
      if (entry.listeners.size && entry.load && match(entry.path)) void this.ensure(entry, entry.load, true);
    }
  }

  private expired(entry: Entry) {
    return entry.updatedAt !== null && this.now() - entry.updatedAt >= entry.policy.expireMs;
  }

  private reset(entry: Entry) {
    entry.generation++;
    entry.updatedAt = null;
    entry.invalidated = false;
    entry.flight = undefined;
    entry.controller?.abort();
    entry.controller = undefined;
  }

  private publish(entry: Entry, state: QueryState<unknown>) {
    entry.state = state;
    for (const listener of entry.listeners) listener();
  }
}
