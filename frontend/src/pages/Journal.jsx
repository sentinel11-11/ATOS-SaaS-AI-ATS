import React, { useEffect, useMemo, useState } from 'react';
import { Download, Filter, Trash2 } from 'lucide-react';
import { api, openWithTicket } from '../api';
import TimelineModal from '../components/TimelineModal';
import RecordingPlayer from '../components/RecordingPlayer';
import CallFilterFields, { callFilterParams, initialCallFilters } from '../components/CallFilterFields';

const defaults = { ...initialCallFilters, from: '', to: '', q: '', scope: 'all', only_campaigns: false, campaign_id: '' };
const directions = { out: 'Исходящий', in: 'Входящий', internal: 'Внутренний' };
const outcomes = { reached: 'Дозвон', not_reached: 'Не дозвон', unknown: 'Ожидание / неизвестно' };

export default function Journal({ addToast, refreshKey }) {
  const [draft, setDraft] = useState(defaults);
  const [filters, setFilters] = useState(defaults);
  const [options, setOptions] = useState({});
  const [calls, setCalls] = useState([]);
  const [total, setTotal] = useState(0);
  const [offset, setOffset] = useState(0);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [timezone, setTimezone] = useState('Europe/Moscow');
  const [timelineCallId, setTimelineCallId] = useState(null);
  const [reload, setReload] = useState(0);
  const limit = 100;

  useEffect(() => {
    let active = true;
    api('/call-filter-options', { cache: false }).then((result) => { if (active && result?.ok) setOptions(result); });
    return () => { active = false; };
  }, [refreshKey]);

  useEffect(() => {
    let active = true;
    setLoading(true); setError('');
    api('/calls', { method: 'POST', readOnly: true, cache: false, body: { ...filters, from: filters.from || null, to: filters.to || null, campaign_id: filters.campaign_id || null, operator_id: filters.operator_id || null, limit, offset } }).then((result) => {
      if (!active) return;
      if (result?.ok) { setCalls(result.calls || []); setTotal(result.total || 0); setTimezone(result.timezone || 'Europe/Moscow'); }
      else { setCalls([]); setTotal(0); setError(result?.error === 'bad_range' ? 'Проверьте даты: период должен быть не больше 367 дней.' : 'Не удалось загрузить журнал'); }
      setLoading(false);
    });
    return () => { active = false; };
  }, [filters, offset, refreshKey, reload]);

  const query = useMemo(() => callFilterParams(filters).toString(), [filters]);
  const apply = (event) => { event.preventDefault(); setOffset(0); setFilters({ ...draft }); };
  const reset = () => { setDraft(defaults); setFilters(defaults); setOffset(0); };
  const clear = async () => {
    if (!window.confirm('Очистить журнал завершённых звонков? История и записи разговоров сохранятся в системе.')) return;
    const result = await api('/calls/clear-journal', { body: {} });
    if (result?.ok) { addToast?.(`Скрыто записей: ${result.cleared || 0}`, 'ok'); setOffset(0); setReload((value) => value + 1); }
    else addToast?.(result?.error === 'active_calls_must_be_reconciled' ? 'Сначала завершите активные вызовы' : 'Ошибка очистки журнала', 'err');
  };
  const timestamp = (value) => value ? new Date(value).toLocaleString('ru-RU', { timeZone: timezone }) : '—';
  const field = 'bg-[#0b1728] border border-line rounded-lg px-2.5 py-2 text-xs text-white';
  return <div className="flex flex-col gap-5 animate-in fade-in duration-200">
    <div className="flex items-center justify-between flex-wrap gap-3">
      <div><h1 className="text-xl font-bold text-white">Журнал звонков</h1><p className="text-xs text-muted">Часовой пояс: {timezone}. Экспорт содержит всю выборку по применённым фильтрам.</p></div>
      <div className="flex gap-2 flex-wrap">
        <button onClick={clear} className="px-3 py-2 rounded-xl bg-line/60 text-xs text-muted flex items-center gap-1"><Trash2 className="w-4 h-4" />Очистить журнал</button>
        {['csv','xlsx'].map((format) => <button key={format} disabled={loading || !!error} onClick={() => openWithTicket(`/api/v2/export/calls.${format}${query ? `?${query}` : ''}`)} className="px-3 py-2 rounded-xl bg-acc text-xs text-white disabled:opacity-40 flex items-center gap-1"><Download className="w-4 h-4" />Экспорт {format === 'xlsx' ? 'Excel' : 'CSV'}</button>)}
      </div>
    </div>
    <form onSubmit={apply} className="glass-panel p-4 rounded-2xl flex items-end flex-wrap gap-3">
      <label className="text-[11px] text-muted flex flex-col gap-1">От<input type="date" className={field} value={draft.from} onChange={(e) => setDraft((s) => ({...s,from:e.target.value}))} /></label>
      <label className="text-[11px] text-muted flex flex-col gap-1">До<input type="date" className={field} value={draft.to} onChange={(e) => setDraft((s) => ({...s,to:e.target.value}))} /></label>
      <CallFilterFields value={draft} onChange={setDraft} options={options} technical />
      <label className="text-[11px] text-muted flex flex-col gap-1">Поиск по имени или номеру<input className={field} value={draft.q} onChange={(e) => setDraft((s) => ({...s,q:e.target.value}))} /></label>
      <label className="text-[11px] text-muted flex flex-col gap-1">Область<select className={field} value={draft.scope} onChange={(e) => setDraft((s) => ({...s,scope:e.target.value}))}><option value="all">Все звонки</option><option value="external">Внешние</option><option value="internal">Внутренние</option><option value="mine">Мои звонки</option></select></label>
      <label className="text-[11px] text-muted flex flex-col gap-1">ID кампании<input className={field} value={draft.campaign_id} onChange={(e) => setDraft((s) => ({...s,campaign_id:e.target.value}))} placeholder="Необязательно" /></label>
      <label className="text-xs text-muted flex gap-2 pb-2"><input type="checkbox" checked={draft.only_campaigns} onChange={(e) => setDraft((s) => ({...s,only_campaigns:e.target.checked}))} />Только кампании</label>
      <button type="submit" className="px-3 py-2 rounded-lg bg-acc text-white text-xs flex items-center gap-1"><Filter className="w-4 h-4" />Применить</button>
      <button type="button" onClick={reset} className="px-3 py-2 rounded-lg bg-line text-muted text-xs">Сбросить</button>
    </form>
    {error && <p role="alert" className="text-bad text-sm">{error}</p>}
    <div className="glass-panel p-5 rounded-2xl overflow-x-auto"><table className="w-full text-left text-xs"><thead><tr className="border-b border-line text-muted">{['ID','Время','Контакт','Направление','Оператор','Номер пула / DID','Кампания','Длительность','Результат','Запись','Хронология'].map((heading) => <th key={heading} className="py-2 px-2">{heading}</th>)}</tr></thead><tbody>
      {loading && !calls.length ? <tr><td colSpan={11} className="py-8 text-center text-muted">Загрузка журнала…</td></tr> : !calls.length ? <tr><td colSpan={11} className="py-8 text-center text-dim">Записи не найдены</td></tr> : calls.map((call) => <tr key={`${call.source}:${call.id}`} className="border-b border-line/40">
        <td className="py-3 px-2 font-mono text-dim">{call.id}</td><td className="px-2 text-muted">{timestamp(call.started_at)}</td>
        <td className="px-2"><span className="block text-white">{call.contact_name || 'Клиент'}</span><span className="font-mono text-muted">{call.contact_phone}</span></td>
        <td className="px-2 text-muted">{directions[call.direction] || call.direction}</td><td className="px-2 text-muted">{call.operator_name || '—'}</td><td className="px-2 text-muted font-mono">{call.caller_id || '—'}</td>
        <td className="px-2 text-muted">{call.camp_name || '—'}</td><td className="px-2 text-muted">{call.duration_sec || 0} с</td>
        <td className="px-2"><span className={`block ${call.outcome === 'reached' ? 'text-ok' : call.outcome === 'not_reached' ? 'text-bad' : 'text-muted'}`}>{outcomes[call.outcome] || 'Не определён'}</span><small className="text-dim">{call.result || call.status}</small></td>
        <td className="px-2"><RecordingPlayer source={call.recording} /></td>
        <td className="px-2"><button onClick={() => setTimelineCallId(call.id)} className="rounded-lg bg-line px-2 py-1 text-white">ВАТС Логи</button></td>
      </tr>)}
    </tbody></table></div>
    <div className="flex justify-between items-center text-xs text-muted"><span>Найдено: {total}. Показано: {calls.length ? `${offset + 1}–${offset + calls.length}` : '0'}</span><div className="flex gap-2"><button disabled={loading || offset === 0} onClick={() => setOffset((value) => Math.max(0,value-limit))} className="px-3 py-2 bg-line rounded-lg disabled:opacity-40">Назад</button><button disabled={loading || offset + limit >= total} onClick={() => setOffset((value) => value + limit)} className="px-3 py-2 bg-line rounded-lg disabled:opacity-40">Далее</button></div></div>
    {timelineCallId && <TimelineModal callId={timelineCallId} onClose={() => setTimelineCallId(null)} />}
  </div>;
}
