import React, { useEffect, useMemo, useState } from 'react';
import { Trash2 } from 'lucide-react';
import { api } from '../api';
import { useAutoCallFilters, useCallData } from '../useCallData';
import TimelineModal from '../components/TimelineModal';
import RecordingPlayer from '../components/RecordingPlayer';
import ExportMenu from '../components/ExportMenu';
import AnswerBadge from '../components/AnswerBadge';
import AdaptiveTable from '../components/AdaptiveTable';
import CallFilterFields, { callFilterParams, initialCallFilters } from '../components/CallFilterFields';

const defaults = { ...initialCallFilters, from: '', to: '', q: '', scope: 'all', only_campaigns: false, campaign_id: '' };
const directions = { out: 'Исходящий', in: 'Входящий', internal: 'Внутренний' };
const outcomes = { reached: 'Дозвон', not_reached: 'Не дозвон', unknown: 'Ожидание / неизвестно' };

export default function Journal({ addToast, refreshKey }) {
  const [draft, setDraft] = useState(defaults);
  const { filters, error: filterError, pending } = useAutoCallFilters(draft);
  const [options, setOptions] = useState({});
  const [page, setPage] = useState({ query: '', offset: 0 });
  const [timelineCallId, setTimelineCallId] = useState(null);
  const [reload, setReload] = useState(0);
  const limit = 100;

  useEffect(() => {
    let active = true;
    api('/call-filter-options').then((result) => { if (active && result?.ok) setOptions(result); });
    return () => { active = false; };
  }, []);

  const query = useMemo(() => callFilterParams(filters).toString(), [filters]);
  const offset = page.query === query ? page.offset : 0;
  const body = { ...filters, from: filters.from || null, to: filters.to || null, campaign_id: filters.campaign_id || null, operator_id: filters.operator_id || null, limit, offset };
  const { data, loading, error: loadError } = useCallData(`${query}:${offset}:${reload}`,
    (signal) => api('/calls', { method: 'POST', readOnly: true, cache: false, signal, body }), refreshKey);
  const calls = data?.calls || [];
  const total = data?.total || 0;
  const timezone = data?.timezone || 'Europe/Moscow';
  const error = filterError || (loadError ? loadError === 'bad_range' ? 'Проверьте даты: период должен быть не больше 367 дней.' : 'Не удалось загрузить журнал' : '');
  const reset = () => { setDraft(defaults); setPage({ query: '', offset: 0 }); };
  const clear = async () => {
    if (!window.confirm('Очистить журнал завершённых звонков? История и записи разговоров сохранятся в системе.')) return;
    const result = await api('/calls/clear-journal', { body: {} });
    if (result?.ok) { addToast?.(`Скрыто записей: ${result.cleared || 0}`, 'ok'); setPage({ query, offset: 0 }); setReload((value) => value + 1); }
    else addToast?.(result?.error === 'active_calls_must_be_reconciled' ? 'Сначала завершите активные вызовы' : 'Ошибка очистки журнала', 'err');
  };
  const timestamp = (value) => value ? new Date(value).toLocaleString('ru-RU', { timeZone: timezone }) : '—';
  const field = 'bg-[#0b1728] border border-line rounded-lg px-2.5 py-2 text-xs text-white';
  return <div className="flex flex-col gap-5 animate-in fade-in duration-200">
    <div className="flex items-center justify-between flex-wrap gap-3">
      <div><h1 className="text-xl font-bold text-white">Журнал звонков</h1><p className="text-xs text-muted">Часовой пояс: {timezone}. Экспорт содержит всю выборку по применённым фильтрам.</p></div>
      <div className="flex gap-2 flex-wrap">
        <button onClick={clear} className="px-3 py-2 rounded-xl bg-line/60 text-xs text-muted flex items-center gap-1"><Trash2 className="w-4 h-4" />Очистить журнал</button>
        <ExportMenu path="/api/v2/export/calls" query={callFilterParams(draft).toString()} disabled={!!filterError} />
      </div>
    </div>
    <form onSubmit={(event) => event.preventDefault()} className="call-filters glass-panel p-4 rounded-2xl">
      <label className="text-[11px] text-muted flex flex-col gap-1">От<input type="date" className={field} value={draft.from} onChange={(e) => setDraft((s) => ({...s,from:e.target.value}))} /></label>
      <label className="text-[11px] text-muted flex flex-col gap-1">До<input type="date" className={field} value={draft.to} onChange={(e) => setDraft((s) => ({...s,to:e.target.value}))} /></label>
      <CallFilterFields value={draft} onChange={setDraft} options={options} recordings />
      <label className="text-[11px] text-muted flex flex-col gap-1">Поиск по имени или номеру<input className={field} value={draft.q} onChange={(e) => setDraft((s) => ({...s,q:e.target.value}))} /></label>
      <label className="text-[11px] text-muted flex flex-col gap-1">Область<select className={field} value={draft.scope} onChange={(e) => setDraft((s) => ({...s,scope:e.target.value}))}><option value="all">Все звонки</option><option value="external">Внешние</option><option value="internal">Внутренние</option><option value="mine">Мои звонки</option></select></label>
      <label className="text-[11px] text-muted flex flex-col gap-1">ID кампании<input className={field} value={draft.campaign_id} onChange={(e) => setDraft((s) => ({...s,campaign_id:e.target.value}))} placeholder="Необязательно" /></label>
      <label className="text-xs text-muted flex gap-2 pb-2"><input type="checkbox" checked={draft.only_campaigns} onChange={(e) => setDraft((s) => ({...s,only_campaigns:e.target.checked}))} />Только кампании</label>
      <div className="filter-actions"><button type="button" onClick={reset} className="px-3 py-2 rounded-lg bg-line text-muted text-xs">Сбросить</button>
      <span role="status" className="text-[11px] text-dim">{pending || loading ? 'Обновление…' : 'Фильтры применяются автоматически'}</span></div>
    </form>
    {error && <p role="alert" className="text-bad text-sm">{error}</p>}
    <AdaptiveTable className="glass-panel p-3 md:p-5 rounded-2xl" headings={['ID','Время','Контакт','Направление','Оператор','Номер пула / DID','Кампания','Длительность','Результат','Запись','Хронология']} widths={[6,8,12,9,9,9,9,6,9,16,7]}>
      {loading && !calls.length ? <tr><td colSpan={11} className="py-8 text-center text-muted">Загрузка журнала…</td></tr> : !calls.length ? <tr><td colSpan={11} className="py-8 text-center text-dim">Записи не найдены</td></tr> : calls.map((call) => <tr key={`${call.source}:${call.id}`} className="border-b border-line/40">
        <td className="py-3 px-2 font-mono text-[11px] text-dim"><span className="call-id-short" title={call.id}>{String(call.id).slice(0,8)}</span><span className="call-id-full">{call.id}</span></td><td className="px-2 text-muted">{timestamp(call.started_at)}</td>
        <td className="px-2"><span className="block text-white">{call.contact_name || 'Клиент'}</span><span className="font-mono text-muted">{call.contact_phone}</span></td>
        <td className="px-2 text-muted">{directions[call.direction] || call.direction}</td><td className="px-2 text-muted">{call.operator_name || '—'}</td><td className="px-2 text-muted font-mono">{call.caller_id || '—'}</td>
        <td className="px-2 text-muted">{call.camp_name || '—'}</td><td className="px-2 text-muted">{call.duration_sec || 0} с</td>
        <td className="px-2"><span className={`block ${call.outcome === 'reached' ? 'text-ok' : call.outcome === 'not_reached' ? 'text-bad' : 'text-muted'}`}>{outcomes[call.outcome] || 'Не определён'}</span>{call.direction === 'out' && <AnswerBadge call={call} />}</td>
        <td className="px-2"><RecordingPlayer source={call.recording} /></td>
        <td className="px-2"><button onClick={() => setTimelineCallId(call.id)} className="rounded-lg bg-line px-2 py-1 text-white">ВАТС Логи</button></td>
      </tr>)}
    </AdaptiveTable>
    <div className="flex flex-wrap gap-3 justify-between items-center text-xs text-muted"><span>Найдено: {total}. Показано: {calls.length ? `${offset + 1}–${offset + calls.length}` : '0'}</span><div className="flex gap-2"><button disabled={loading || pending || offset === 0} onClick={() => setPage({ query, offset: Math.max(0,offset-limit) })} className="px-3 py-2 bg-line rounded-lg disabled:opacity-40">Назад</button><button disabled={loading || pending || offset + limit >= total} onClick={() => setPage({ query, offset: offset + limit })} className="px-3 py-2 bg-line rounded-lg disabled:opacity-40">Далее</button></div></div>
    {timelineCallId && <TimelineModal callId={timelineCallId} onClose={() => setTimelineCallId(null)} />}
  </div>;
}
