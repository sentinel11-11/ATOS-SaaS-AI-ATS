import React, { useEffect, useState } from 'react';
import { Database, RefreshCw, Save } from 'lucide-react';
import { api } from '../api';

const endpoint = '/api/v1/workspace/settings/retention';
const fields = [
  ['contacts_days', 'Базы контактов, дней', 'От последнего изменения или звонка. Удаляются неиспользуемые контакты и опустевшие базы.'],
  ['callback_affinity_days', 'Привязка для обратного звонка, дней', 'От последнего исходящего звонка. Новый срок применяется и к ещё действующим привязкам.'],
  ['recordings_days', 'Аудиозаписи, дней', 'От сохранения записи. Удаляются файл, исходная копия Asterisk и ссылки на запись.'],
  ['call_history_days', 'Журнал звонков, дней', 'От завершения звонка. Удаляются строки журнала и их хронология; отчёты учитывают оставшиеся звонки.'],
  ['service_data_days', 'Служебные данные, дней', 'Технические логи, обработанные события, завершённые задания и синхронизации; старые завершённые кампании после очистки их журнала.'],
];

export default function RetentionSettings({ addToast }) {
  const [values, setValues] = useState(null);
  const [status, setStatus] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  useEffect(() => {
    const controller = new AbortController();
    api(endpoint, { signal: controller.signal, cache: false }).then((result) => {
      if (controller.signal.aborted) return;
      if (result.ok && result.settings) {
        setValues(result.settings);
        setStatus(result);
      } else setError('Не удалось загрузить сроки хранения. Обновите страницу.');
    });
    return () => controller.abort();
  }, []);

  const save = async (event) => {
    event.preventDefault();
    const body = Object.fromEntries(fields.map(([key]) => [key, Number(values[key])]));
    if (fields.some(([key]) => values[key] === '' || !Number.isInteger(body[key]) ||
      body[key] < (key === 'callback_affinity_days' ? 1 : 0) || body[key] > 3650)) {
      setError('Введите целое число от 0 до 3650; для обратного звонка — от 1 до 3650.');
      return;
    }
    setError(''); setBusy(true);
    const result = await api(endpoint, { method: 'PUT', body });
    setBusy(false);
    if (result.ok && result.settings) {
      setValues(result.settings); setStatus(result);
      addToast?.('Сроки хранения сохранены', 'ok');
    } else setError('Не удалось сохранить сроки хранения. Изменения не применены.');
  };

  const refresh = async () => {
    setBusy(true);
    const result = await api(endpoint, { cache: false });
    setBusy(false);
    if (result.ok && result.settings) { setStatus(result); setError(''); }
    else setError('Не удалось обновить результат очистки.');
  };

  return <section aria-label="Хранение данных" className="glass-panel min-w-0 p-4 md:p-6 rounded-2xl space-y-4">
    <h2 className="text-base font-bold text-white flex items-center gap-2"><Database className="w-5 h-5 shrink-0 text-acc2" />Хранение данных</h2>
    <p className="text-xs text-muted">Укажите сроки в днях. 0 — хранить бессрочно; для привязки обратного звонка укажите от 1 дня. По умолчанию данные хранятся бессрочно, привязка — 7 дней. Этот раздел сохраняется отдельной кнопкой «Сохранить сроки хранения».</p>
    {error && <p role="alert" className="text-xs text-bad">{error}</p>}
    {!values ? <p className="text-xs text-muted">Загрузка настроек хранения…</p> : <form onSubmit={save} className="space-y-4">
      <div className="grid gap-4" style={{gridTemplateColumns: 'repeat(auto-fit, minmax(min(100%, 16rem), 1fr))'}}>
        {fields.map(([key, label, hint]) => <label key={key} className="min-w-0 text-xs text-muted flex flex-col gap-1.5">
          <span className="font-semibold">{label}</span>
          <input type="number" required min={key === 'callback_affinity_days' ? 1 : 0} max="3650" step="1" value={values[key]}
            onChange={(event) => setValues((current) => ({...current, [key]: event.target.value}))}
            className="w-full min-w-0 bg-[#0a1628] border border-line2 rounded-xl px-3 py-2 text-white outline-none focus:border-acc" />
          <span className="text-[11px] text-dim">{hint}</span>
        </label>)}
      </div>
      <p className="text-xs text-muted">Очистка выполняется автоматически раз в час, большие объёмы обрабатываются небольшими порциями. Активные звонки, незавершённые кампании и задания пропускаются. Сроки аудио и журнала независимы: аудио не удаляется вместе с журналом, если срок хранения записи ещё не истёк.</p>
      <p className="text-xs text-warn">После сохранения сроков начнётся автоматическая очистка устаревших данных. Удалённые данные не восстановятся при увеличении срока. Копии в amoCRM и резервные копии сервера управляются отдельно.</p>
      <button type="submit" disabled={busy} className="px-4 py-2 rounded-xl bg-acc text-white text-xs font-semibold flex items-center gap-2 disabled:opacity-50"><Save className="w-4 h-4" />{busy ? 'Сохранение…' : 'Сохранить сроки хранения'}</button>
    </form>}
    {status && <div className="border-t border-line pt-3 space-y-2 text-xs text-muted">
      <div className="flex flex-wrap gap-3 items-center justify-between">
        <span>Последняя очистка: {status.last_run_at ? new Date(status.last_run_at).toLocaleString('ru-RU') : 'ещё не выполнялась'}</span>
        <button type="button" disabled={busy} onClick={refresh} className="flex items-center gap-1.5 text-acc2 disabled:opacity-50"><RefreshCw className="w-3.5 h-3.5" />Обновить результат</button>
      </div>
      {status.last_result?.error ? <p className="text-bad">Очистка не завершена. Подробности доступны в журнале службы планировщика.</p> : status.last_run_at && <p>Удалено за последний проход: контактов — {status.last_result?.contacts || 0}, баз — {status.last_result?.lists || 0}, записей — {status.last_result?.recordings || 0}, звонков — {status.last_result?.calls || 0}, служебных записей — {status.last_result?.service_data || 0}.</p>}
      {status.pending_file_deletions > 0 && <p>Файлов ожидают удаления: {status.pending_file_deletions}.</p>}
      {status.failed_file_deletions > 0 && <p className="text-bad">Не удалось удалить файлов: {status.failed_file_deletions}. Проверьте права на каталоги записей; удаление будет повторено автоматически.</p>}
    </div>}
  </section>;
}
