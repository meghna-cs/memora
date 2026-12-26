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

test('cached data survives a failed manual refresh and stays available on return', async () => {
  const cache = new QueryCache();
  const row = cache.entry(path, scope)!;
  await cache.ensure(row, async () => ['saved']);
  const background = cache.ensure(row, async () => { throw new Error('Unavailable'); }, true);
  expect(cache.snapshot(row)).toEqual({ data: ['saved'], loading: false, refreshing: true });
  await background;
  expect(cache.snapshot(row)).toEqual({ data: ['saved'], loading: false, error: 'Unavailable' });
  await cache.ensure(row, async () => ['new']);
  expect(cache.snapshot(row).data).toEqual(['saved']);
  await cache.ensure(row, async () => ['new'], true);
  expect(cache.snapshot(row).data).toEqual(['new']);
});

test('returning from another project reuses its own cached data', async () => {
  const cache = new QueryCache();
  const page = cache.entry(path, scope)!;
  const other = cache.entry('/projects/other/memories', queryScope('other', 'other_space'))!;
  await cache.ensure(page, async () => ['first']);
  await cache.ensure(other, async () => ['second']);
  const returned = cache.entry(path, scope)!;
  await cache.ensure(returned, async () => ['unexpected read']);
  expect(cache.snapshot(returned).data).toEqual(['first']);
  expect(cache.snapshot(other).data).toEqual(['second']);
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

test('an inactive view reloads on return after a relevant mutation invalidates it', async () => {
  const cache = new QueryCache();
  const row = cache.entry(path, scope)!;
  await cache.ensure(row, async () => ['saved']);
  cache.invalidate(() => true);
  expect(cache.snapshot(row).data).toEqual(['saved']);
  await cache.ensure(row, async () => ['changed']);
  expect(cache.snapshot(row).data).toEqual(['changed']);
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
