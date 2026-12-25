import React, { useEffect, useMemo, useState } from 'react';
import { api } from '../api';
import { useAutoCallFilters, useCallData } from '../useCallData';
import TimelineModal from '../components/TimelineModal';
import RecordingPlayer from '../components/RecordingPlayer';
import ExportMenu from '../components/ExportMenu';
import AnswerBadge from '../components/AnswerBadge';
import CallFilterFields, { callFilterParams, initialCallFilters } from '../components/CallFilterFields';

const defaults = { ...initialCallFilters, amd2_filter: '', from: '', to: '', q: '', scope: 'all', only_campaigns: false, campaign_id: '' };
const directions = { out: 'Исходящий', in: 'Входящий', internal: 'Внутренний' };
const outcomes = { reached: 'Дозвон', not_reached: 'Не дозвон', unknown: 'Ожидание / неизвестно' };

export default function Journal({ addToast, refreshKey, isAdmin=true }) {
  const [draft, setDraft] = useState(defaults);
  const { filters, error: filterError, pending } = useAutoCallFilters(draft);
  const [options, setOptions] = useState({});
  const [page, setPage] = useState({ query: '', offset: 0 });
  const [timelineCallId, setTimelineCallId] = useState(null);
  const [reload, setReload] = useState(0);
  const limit = 50;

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
  const pagination = (top=false) => <div className="pager"><span>{total ? `${offset+1}–${Math.min(offset+limit,total)}` : '0'} из {total}</span><div className="actions"><button type="button" aria-label={top?'Предыдущая страница':'Назад'} disabled={loading||pending||offset===0} onClick={()=>setPage({query,offset:Math.max(0,offset-limit)})}>← Назад</button><button type="button" aria-label={top?'Следующая страница':'Далее'} disabled={loading||pending||offset+limit>=total} onClick={()=>setPage({query,offset:offset+limit})}>Далее →</button></div></div>;
  return <div className="rats-journal">
    <div className="row"><div><h1>Журнал звонков</h1><small>{isAdmin?'Все операторы организации':'Только мои звонки'} · {timezone}</small></div><div className="actions">{isAdmin&&<button type="button" onClick={clear} className="del">Очистить журнал</button>}<ExportMenu path="/api/v2/export/calls" query={new URLSearchParams([...callFilterParams(draft), ['include_amd2', 'true']]).toString()} disabled={!!filterError}/></div></div>
    <form onSubmit={event=>event.preventDefault()} className="fields card">
      <label>Клиент<input aria-label="Поиск по имени или номеру" value={draft.q} onChange={event=>setDraft(current=>({...current,q:event.target.value}))} placeholder="Поиск по имени или номеру"/></label>
      <label>От<input type="date" value={draft.from} onChange={event=>setDraft(current=>({...current,from:event.target.value}))}/></label>
      <label>До<input type="date" value={draft.to} onChange={event=>setDraft(current=>({...current,to:event.target.value}))}/></label>
      <CallFilterFields value={draft} onChange={setDraft} options={options} customer={false} recordings personal={!isAdmin}/>
      <div className="line"><button type="button" onClick={reset}>Сбросить</button><span className="filter-status" role="status">{pending||loading?'Обновление…':''}</span><details className="journal-extra"><summary>Дополнительно</summary><div className="edit">
        <label>Проверка AMD 2.0
          <select aria-label="Проверка AMD 2.0" value={draft.amd2_filter}
            onChange={event => setDraft(current => ({...current, amd2_filter: event.target.value}))}>
            <option value="">Все звонки</option><option value="analyzed">С анализом AMD 2.0</option>
            <option value="unreviewed">{isAdmin ? 'Без проверки администратора' : 'Без моей оценки'}</option>
            <option value="disagree">Оценки AMD расходятся</option>
            <option value="audio">Тишина, гудки или одна сторона</option>
            <option value="human">Вероятно человек</option><option value="robot">Вероятно робот</option>
            <option value="unknown">Не определено</option><option value="missing">Нет результата AMD 2.0</option>
          </select>
        </label>
        <label>Телефон клиента<input value={draft.number} onChange={event=>setDraft(current=>({...current,number:event.target.value}))} placeholder="Номер или часть номера"/></label>
        <label>Область<select value={draft.scope} onChange={event=>setDraft(current=>({...current,scope:event.target.value}))}><option value="all">{isAdmin?'Все звонки':'Мои звонки'}</option><option value="external">Внешние</option><option value="internal">Внутренние</option>{isAdmin&&<option value="mine">Мои звонки</option>}</select></label>
        <label>ID кампании<input value={draft.campaign_id} onChange={event=>setDraft(current=>({...current,campaign_id:event.target.value}))}/></label>
        <label><input type="checkbox" checked={draft.only_campaigns} onChange={event=>setDraft(current=>({...current,only_campaigns:event.target.checked}))}/>Только кампании</label>
      </div></details></div>
    </form>
    {error&&<p role="alert" className="bad">{error}</p>}
    {pagination(true)}
    <article className="card"><div className="scroll"><table className="journal-table"><thead><tr>{['Время','Контакт','Направление','Оператор','Номер пула / DID','Длительность','Результат','Запись','Хронология'].map(label=><th key={label}>{label}</th>)}</tr></thead><tbody>
      {calls.map(call=><tr key={`${call.source}:${call.id}`}>
        <td title={`ID: ${call.id} · ${call.camp_name||''}`}>{call.started_at?new Date(call.started_at).toLocaleTimeString('ru-RU',{timeZone:timezone}):'—'}<small>{call.started_at?new Date(call.started_at).toLocaleDateString('ru-RU',{timeZone:timezone}):'—'}</small></td>
        <td>{call.contact_name||'Клиент'}<small>{call.contact_phone}</small></td><td>{directions[call.direction]||call.direction} <span className={call.direction==='in'?'good':'out'}>{call.direction==='in'?'↓':'↑'}</span></td><td>{call.operator_name||'—'}</td><td>{call.caller_id||'—'}</td><td>{Math.floor((call.duration_sec||0)/60).toString().padStart(2,'0')}:{Math.floor((call.duration_sec||0)%60).toString().padStart(2,'0')}</td>
        <td><span className={call.outcome==='reached'?'good':call.outcome==='not_reached'?'bad':'muted'}>{outcomes[call.outcome]||'Не определён'}</span>{call.direction==='out'&&<AnswerBadge call={call}/>}</td>
        <td><RecordingPlayer source={call.recording} durationHint={call.duration_sec}/></td><td><button type="button" className="link" title={`ВАТС Логи: ${call.id}`} onClick={()=>setTimelineCallId(call.id)}>Посмотреть</button></td>
      </tr>)}
      {!calls.length&&<tr><td colSpan="9" className="empty-state">{loading?'Загрузка журнала…':'Записи не найдены'}</td></tr>}
    </tbody></table></div></article>
    {pagination()}
    {timelineCallId&&<TimelineModal callId={timelineCallId} onClose={()=>setTimelineCallId(null)}/>}
  </div>;
}
