import { useEffect, useMemo, useRef, useState } from 'react';

export function callFilterError(filters, requireDates = false) {
  const { from, to, min_attempts, campaign_id } = filters;
  if (requireDates && (!from || !to)) return 'Укажите начало и конец периода.';
  for (const value of [from, to]) {
    if (value && (!/^\d{4}-\d{2}-\d{2}$/.test(value) || Number.isNaN(Date.parse(value)))) return 'Укажите корректные даты.';
  }
  if (from && to && (from > to || (Date.parse(to) - Date.parse(from)) / 86400000 > 366)) {
    return 'Начало периода должно быть раньше окончания. Максимальный период — 367 дней.';
  }
  if (min_attempts !== undefined && (!Number.isInteger(Number(min_attempts)) || Number(min_attempts) < 1 || Number(min_attempts) > 100000)) {
    return 'Минимум попыток: целое число от 1 до 100000.';
  }
  if (campaign_id && !/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(campaign_id)) return 'Введите полный ID кампании.';
  return '';
}

// Let a date or search term finish changing before fetching. Invalid intermediate
// ranges keep the previous result visible and never start an expensive request.
export function useAutoCallFilters(draft, requireDates = false) {
  const encoded = JSON.stringify(draft);
  const error = callFilterError(draft, requireDates);
  const [settled, setSettled] = useState(encoded);
  useEffect(() => {
    if (error || encoded === settled) return undefined;
    const timer = window.setTimeout(() => setSettled(encoded), 250);
    return () => window.clearTimeout(timer);
  }, [encoded, error, settled]);
  return { filters: useMemo(() => JSON.parse(settled), [settled]), error, pending: !error && encoded !== settled };
}

// User filter changes cancel obsolete reads. Live invalidations, in contrast,
// coalesce behind the current read instead of abandoning every response. A slow
// server can still finish a request and export buttons never depend on polling.
export function useCallData(key, fetcher, refreshKey) {
  const [state, setState] = useState({ key, data: null, error: '', loading: true });
  const loader = useRef(fetcher);
  const refresh = useRef(null);
  const lastRefresh = useRef({ key, refreshKey });
  loader.current = fetcher;

  useEffect(() => {
    let active = true;
    let running = false;
    let queued = false;
    let timer;
    let controller;
    let lastStarted = 0;
    setState((previous) => ({ ...previous, key, error: '', loading: true }));

    const schedule = () => {
      if (!active) return;
      if (running) { queued = true; return; }
      if (timer !== undefined) return;
      timer = window.setTimeout(() => { timer = undefined; read(); }, Math.max(0, lastStarted + 5000 - Date.now()));
    };
    const read = async () => {
      running = true;
      lastStarted = Date.now();
      controller = new AbortController();
      let result;
      try { result = await loader.current(controller.signal); }
      catch (error) { result = { ok: false, error: error.name === 'AbortError' ? 'cancelled' : 'network_unavailable' }; }
      if (!active) return;
      if (result?.ok) setState({ key, data: result, error: '', loading: false });
      else if (result?.error !== 'cancelled') setState((previous) => ({ ...previous, key, error: result?.error || 'network_unavailable', loading: false }));
      running = false;
      if (queued) { queued = false; schedule(); }
    };
    refresh.current = schedule;
    read();
    return () => {
      active = false;
      controller?.abort();
      window.clearTimeout(timer);
      if (refresh.current === schedule) refresh.current = null;
    };
  }, [key]);

  useEffect(() => {
    const previous = lastRefresh.current;
    lastRefresh.current = { key, refreshKey };
    if (previous.key === key && previous.refreshKey !== refreshKey) refresh.current?.();
  }, [key, refreshKey]);

  return { ...state, loading: state.key !== key || state.loading };
}
