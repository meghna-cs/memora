import { expect, test } from '@playwright/test';
import { ApiError, QueryCache, queryScope } from '../src/query-cache';

const path = '/projects/memora/memories';
const scope = queryScope('memora', 'team_nova');

test('a shared project URL cannot reuse another access context’s response', async () => {
  const cache = new QueryCache();
  const access = { userId: 'member-a', workspaceId: 'workspace-a', authorizationVersion: '1' };
  const entry = cache.entry(path, queryScope('memora', 'team_nova', access))!;
  await cache.ensure(entry, async () => ['restricted']);
  for (const update of [{ userId: 'member-b' }, { workspaceId: 'workspace-b' }, { authorizationVersion: '2' }]) {
    const other = cache.entry(path, queryScope('memora', 'team_nova', { ...access, ...update }));
    expect(cache.snapshot(other).data).toBeUndefined();
  }
  expect(cache.snapshot(entry).data).toEqual(['restricted']);
});

test('equivalent URLs share an in-flight read and fresh response', async () => {
  const cache = new QueryCache();
  const first = cache.entry(`${path}?limit=20&cursor=0&agent=A&category=BUG`, scope)!;
  const same = cache.entry(`${path}?category=BUG&agent=A`, scope)!;
  expect(first).toBe(same);
  let calls = 0;
  const load = async () => ++calls;
  const flight = cache.ensure(first, load);
  expect(cache.ensure(same, load)).toBe(flight);
  await flight;
  await cache.ensure(same, load);
  expect(calls).toBe(1);
  expect(cache.snapshot(same).data).toBe(1);
});

test('stale data survives background refresh failure until expiry', async () => {
  let time = 0;
  const cache = new QueryCache(() => time);
  const row = cache.entry(path, scope, { staleMs: 30, expireMs: 90 })!;
  await cache.ensure(row, async () => ['saved']);
  time = 30;
  const background = cache.ensure(row, async () => { throw new Error('Unavailable'); });
  expect(cache.snapshot(row)).toEqual({ data: ['saved'], loading: false, refreshing: true });
  await background;
  expect(cache.snapshot(row)).toEqual({ data: ['saved'], loading: false, error: 'Unavailable' });
  time = 90;
  expect(cache.snapshot(row)).toEqual({ loading: true });
  await cache.ensure(row, async () => ['new']);
  expect(cache.snapshot(row).data).toEqual(['new']);
});

test('navigation refreshes only the shell while focus can refresh stale page reads', async () => {
  let time = 0;
  const cache = new QueryCache(() => time);
  const registry = cache.entry('/projects', scope)!;
  const page = cache.entry(path, scope)!;
  const calls = { registry: 0, page: 0 };
  const loadRegistry = async () => ++calls.registry;
  const loadPage = async () => ++calls.page;
  cache.subscribe(registry, () => {});
  cache.subscribe(page, () => {});
  await Promise.all([cache.ensure(registry, loadRegistry), cache.ensure(page, loadPage)]);
  time = 30_000;
  cache.refreshStale((key) => key === '/projects');
  await cache.ensure(registry, loadRegistry);
  expect(calls).toEqual({ registry: 2, page: 1 });
  cache.refreshStale();
  await cache.ensure(page, loadPage);
  expect(calls).toEqual({ registry: 2, page: 2 });
});

test('invalidation removes deleted items before rereading and ignores an outdated response', async () => {
  const cache = new QueryCache();
  const row = cache.entry(path, scope)!;
  const other = cache.entry(path, queryScope('memora', 'other_space'))!;
  const otherProject = cache.entry(path, queryScope('other', 'team_nova'))!;
  await cache.ensure(row, async () => [1, 2]);
  await cache.ensure(other, async () => [3]);
  await cache.ensure(otherProject, async () => [4]);
  let finish!: (items: number[]) => void;
  const deferred = new Promise<number[]>((resolve) => { finish = resolve; });
  const old = cache.ensure(row, () => deferred, true);
  await Promise.resolve();
  cache.invalidate((_, candidate) => candidate === scope, (data) => (data as number[]).filter((id) => id !== 1));
  expect(cache.snapshot(row).data).toEqual([2]);
  finish([1, 2]);
  await old;
  expect(cache.snapshot(row).data).toEqual([2]);
  expect(cache.snapshot(other).data).toEqual([3]);
  expect(cache.snapshot(otherProject).data).toEqual([4]);
});

test('confirmed authorization failure clears only protected data', async () => {
  const cache = new QueryCache();
  const row = cache.entry(path, scope)!;
  const related = cache.entry('/projects/memora/facts', scope)!;
  const local = cache.entry('/projects/memora/benchmarks', scope)!;
  for (const entry of [row, related, local]) await cache.ensure(entry, async () => ['loaded']);
  await cache.ensure(row, async () => { throw new ApiError('Denied', 403); }, true);
  expect(cache.snapshot(row)).toEqual({ loading: false, error: 'Denied', errorStatus: 403, data: undefined });
  expect(cache.snapshot(related).data).toBeUndefined();
  expect(cache.snapshot(local).data).toEqual(['loaded']);
});

test('membership loss clears cached roster and projects for the affected workspace only', async () => {
  const cache = new QueryCache();
  const workspace = cache.entry('/workspaces/first', scope)!;
  const members = cache.entry('/workspaces/first/members', scope)!;
  const projects = cache.entry('/workspaces/first/projects', scope)!;
  const unrelated = cache.entry('/workspaces/second/members', scope)!;
  for (const entry of [workspace, members, projects, unrelated]) await cache.ensure(entry, async () => ['loaded']);
  let finish!: (data: string[]) => void;
  const deferred = new Promise<string[]>((resolve) => { finish = resolve; });
  const olderProjectRead = cache.ensure(projects, () => deferred, true);
  await cache.ensure(workspace, async () => { throw new ApiError('Workspace not found.', 404); }, true);
  finish(['obsolete']);
  await olderProjectRead;
  expect(cache.snapshot(workspace)).toEqual({ loading: false, error: 'Workspace not found.', errorStatus: 404, data: undefined });
  expect(cache.snapshot(members).data).toBeUndefined();
  expect(cache.snapshot(projects).data).toBeUndefined();
  expect(cache.snapshot(unrelated).data).toEqual(['loaded']);
});

test('explicit refresh deduplicates while a visible request is in flight', async () => {
  const cache = new QueryCache();
  const row = cache.entry(path, scope)!;
  cache.subscribe(row, () => {});
  let calls = 0;
  let finish!: (data: string[]) => void;
  const deferred = new Promise<string[]>((resolve) => { finish = resolve; });
  await cache.ensure(row, async () => ['saved']);
  const flight = cache.ensure(row, () => { calls++; return deferred; }, true);
  cache.refreshActive(() => true);
  cache.refreshActive(() => true);
  expect(cache.snapshot(row)).toEqual({ data: ['saved'], loading: false, refreshing: true });
  finish(['updated']);
  await flight;
  expect(calls).toBe(1);
  expect(cache.snapshot(row).data).toEqual(['updated']);
});

test('invalidation keeps the original expiry when refresh fails', async () => {
  let now = 0;
  const cache = new QueryCache(() => now);
  const row = cache.entry(path, scope, { staleMs: 30, expireMs: 90 })!;
  await cache.ensure(row, async () => ['saved']);
  now = 25;
  cache.invalidate(() => true);
  await cache.ensure(row, async () => { throw new Error('Unavailable'); });
  expect(cache.snapshot(row).data).toEqual(['saved']);
  now = 90;
  expect(cache.snapshot(row)).toEqual({ loading: true });
});

test('ending an account scope aborts outstanding reads and discards their results', async () => {
  const cache = new QueryCache();
  const row = cache.entry(path, queryScope('memora', null, { userId: 'old', authorizationVersion: '1' }))!;
  let signal!: AbortSignal;
  let finish!: (data: string[]) => void;
  const deferred = new Promise<string[]>((resolve) => { finish = resolve; });
  const flight = cache.ensure(row, (requestSignal) => { signal = requestSignal; return deferred; });
  await Promise.resolve();
  cache.clear();
  expect(signal.aborted).toBe(true);
  finish(['private']);
  await flight;
  const next = cache.entry(path, queryScope('memora', null, { userId: 'new', authorizationVersion: '1' }))!;
  expect(cache.snapshot(row).data).toBeUndefined();
  expect(cache.snapshot(next).data).toBeUndefined();
});
