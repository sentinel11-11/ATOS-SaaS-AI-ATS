import { act, cleanup, renderHook } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { useAutoCallFilters, useCallData } from './useCallData';

beforeEach(() => vi.useFakeTimers());
afterEach(() => { cleanup(); vi.useRealTimers(); });
const deferred = () => { let resolve; const promise = new Promise((done) => { resolve = done; }); return { promise, resolve }; };

it('lets a slow read finish despite continuous live invalidations and coalesces the follow-up', async () => {
  const first = deferred();
  const next = deferred();
  const fetcher = vi.fn().mockReturnValueOnce(first.promise).mockReturnValue(next.promise);
  const view = renderHook(({ refresh }) => useCallData('same-filter', fetcher, refresh), { initialProps: { refresh: 0 } });
  for (let refresh = 1; refresh < 6; refresh++) view.rerender({ refresh });
  expect(fetcher).toHaveBeenCalledTimes(1);
  expect(fetcher.mock.calls[0][0].aborted).toBe(false);
  await act(async () => first.resolve({ ok: true, value: 'ready' }));
  expect(view.result.current.data.value).toBe('ready');
  expect(view.result.current.loading).toBe(false);
  await act(async () => vi.advanceTimersByTimeAsync(5000));
  expect(fetcher).toHaveBeenCalledTimes(2);
  expect(view.result.current.loading).toBe(false);
  for (let refresh = 6; refresh < 10; refresh++) view.rerender({ refresh });
  expect(fetcher).toHaveBeenCalledTimes(2);
  await act(async () => next.resolve({ ok: true, value: 'updated' }));
  expect(view.result.current.data.value).toBe('updated');
});

it('cancels the obsolete request on a filter change and ignores its late response', async () => {
  const old = deferred();
  const current = deferred();
  const fetcher = vi.fn().mockReturnValueOnce(old.promise).mockReturnValueOnce(current.promise);
  const view = renderHook(({ filter }) => useCallData(filter, fetcher, 0), { initialProps: { filter: '30-days' } });
  const previousSignal = fetcher.mock.calls[0][0];
  view.rerender({ filter: 'today' });
  expect(previousSignal.aborted).toBe(true);
  await act(async () => current.resolve({ ok: true, period: 'today' }));
  await act(async () => old.resolve({ ok: true, period: '30-days' }));
  expect(view.result.current.data.period).toBe('today');
  const currentSignal = fetcher.mock.calls[1][0];
  view.unmount();
  expect(currentSignal.aborted).toBe(true);
});

it('applies a complete date edit once and keeps invalid intermediate ranges out of requests', async () => {
  const draft = { from: '2026-11-01', to: '2026-12-01', number: '' };
  const view = renderHook(({ filters }) => useAutoCallFilters(filters, true), { initialProps: { filters: draft } });
  view.rerender({ filters: { ...draft, from: '2026-12-02' } });
  await act(async () => vi.advanceTimersByTimeAsync(500));
  expect(view.result.current.filters).toEqual(draft);
  expect(view.result.current.error).toContain('Начало периода');
  view.rerender({ filters: { ...draft, from: '2026-12-02', to: '2026-12-02', number: '999' } });
  view.rerender({ filters: { ...draft, from: '2026-12-02', to: '2026-12-02', number: '99955' } });
  await act(async () => vi.advanceTimersByTimeAsync(250));
  expect(view.result.current.filters).toEqual({ from: '2026-12-02', to: '2026-12-02', number: '99955' });
  expect(view.result.current.error).toBe('');
});
