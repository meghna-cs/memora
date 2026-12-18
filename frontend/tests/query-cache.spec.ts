import { expect, test } from '@playwright/test';
import { ApiError, QueryCache } from '../src/query-cache';

const path = '/projects/memora/memories';
const scope = '["memora","team_nova"]';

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

test('invalidation removes deleted items before rereading and ignores an outdated response', async () => {
  const cache = new QueryCache();
  const row = cache.entry(path, scope)!;
  const other = cache.entry(path, '["memora","other_space"]')!;
  const otherProject = cache.entry(path, '["other","team_nova"]')!;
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
  expect(cache.snapshot(row)).toEqual({ loading: false, error: 'Denied', data: undefined });
  expect(cache.snapshot(related).data).toBeUndefined();
  expect(cache.snapshot(local).data).toEqual(['loaded']);
});
