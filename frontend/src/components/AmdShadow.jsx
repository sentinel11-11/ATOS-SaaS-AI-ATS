import React, { useState } from 'react';
import { api } from '../api';

const guesses = { human: 'Вероятно человек', robot: 'Вероятно робот', unknown: 'Не определено' };
const verdicts = {
  human: 'Человек', robot: 'Робот или автоответчик', silence: 'Тишина',
  ringback: 'Гудки', one_way: 'Слышна одна сторона', unknown: 'Невозможно оценить',
};
const reasons = {
  dialogue: 'Стороны обменялись репликами', human_after_automation: 'После автоматического ответа слышен диалог',
  long_uninterrupted_speech: 'Длинная речь продолжается поверх голоса оператора',
  assistant: 'Фраза голосового помощника', voicemail: 'Предложение оставить сообщение',
  announcement: 'Автоматическое сообщение сети', ivr: 'Голосовое меню',
  operator_only: 'Слышен только оператор', customer_only: 'Сигнал только со стороны клиента',
  no_customer_signal: 'Нет сигнала клиента', tone: 'Тональный сигнал', silence: 'Тишина',
  ringback: 'Повторяющиеся гудки', busy_tone: 'Короткие гудки', overlap: 'Речь перекрывается',
  insufficient_audio: 'Короткие или несинхронные дорожки', insufficient_dialogue: 'Мало реплик',
  unclear_signal: 'Нет разборчивой речи', invalid_audio: 'Дорожки отсутствуют или повреждены',
};
const seconds = ms => (ms / 1000).toLocaleString('ru-RU', { maximumFractionDigits: 1 });
const percent = n => n == null ? '—' : n.toLocaleString('ru-RU') + '%';

export function ShadowBadge({ call }) {
  if (!call.amd2_label) return null;
  return <span className="block text-cy" title={reasons[call.amd2_reason]}>
    AMD 2.0 · {guesses[call.amd2_label]}
  </span>;
}

export function AnswerReview({ call }) {
  const key = call.amd_review_key;
  const [saved, setSaved] = useState(call[key] || '');
  const [choice, setChoice] = useState(saved);
  const [state, setState] = useState('');
  if (!key && !call.amd2) return null;
  const admin = key === 'amd_verified';
  const analysis = call.amd2;
  const save = async () => {
    setState('saving');
    const result = await api('/calls/' + call.id + '/amd-review', {body: {label: choice}});
    if (!result?.ok) return setState('error');
    setSaved(choice);
    setState('done');
  };
  return <section className="p-4 rounded-xl border border-line space-y-3 text-xs">
    <strong className="text-white">Проверка ответа клиента</strong>
    {analysis ? <div className="space-y-1">
      <p className="text-cy">AMD 2.0 · {guesses[analysis.label] || 'Нет оценки'} · {reasons[analysis.reason]}</p>
      {analysis.window_ms > 0 && <p className="text-muted">
        За первые {seconds(analysis.window_ms)} с речевая активность клиента составила {seconds(analysis.customer_ms)} с,
        оператора — {seconds(analysis.operator_ms)} с.
      </p>}
      {analysis.asr === 'error' && <p className="text-warn">Не удалось распознать фразы. Учтена только акустика.</p>}
    </div> : call.amd2_capture === 'offline' ? <p className="text-warn">AMD 2.0 пропустил звонок. Проверьте службу анализа и свободное место.</p>
      : call.amd2_capture === 'requested' && <p className="text-muted">Оценка AMD 2.0 пока не поступила. Если прошло больше пяти минут, проверьте наличие дорожек и службу анализа.</p>}
    {admin && call.amd_operator && <p>Оператор отметил «{verdicts[call.amd_operator]}»</p>}
    {!admin && call.amd_verified && <p>Администратор отметил «{verdicts[call.amd_verified]}»</p>}
    {key && <>
      <div className="flex flex-wrap items-end gap-2">
        <label className="flex flex-col gap-1 text-muted">
          {admin ? 'Проверка администратора' : 'Моя оценка'}
          <select value={choice} disabled={state === 'saving'} onChange={event => { setChoice(event.target.value); setState(''); }}
            className="bg-[#0b1728] border border-line rounded-lg px-3 py-2 text-white">
            <option value="">Без отметки</option>
            {Object.entries(verdicts).map(([id, name]) => <option key={id} value={id}>{name}</option>)}
          </select>
        </label>
        <button type="button" className="px-3 py-2 bg-acc rounded-lg disabled:opacity-50"
          disabled={saved === choice || state === 'saving'} onClick={save}>Сохранить оценку</button>
      </div>
      {state === 'error' && <p role="alert" className="text-bad">Оценка не сохранена. Повторите попытку.</p>}
      {state === 'done' && <p role="status" className="text-ok">Оценка сохранена</p>}
      <p className="text-dim">Отметка нужна для проверки AMD. Итог звонка и данные в CRM сохранятся без изменений.</p>
    </>}
  </section>;
}

export function AmdQuality({ data }) {
  if (!data) return null;
  return <section className="space-y-3 text-xs">
    <h3 className="text-base font-bold text-white">Качество AMD 2.0</h3>
    <p>Из {data.requested} ответов сети с запросом анализа обработано {data.analyzed}.
      Расхождений с Asterisk AMD с учётом неопределённых ответов — {data.disagreements}.</p>
    {data.offline > 0 && <p className="text-warn">Пропущено при недоступности анализатора или нехватке места — {data.offline}</p>}
    <div className="flex flex-wrap gap-2">
      {Object.entries(data.diagnostics).map(([reason, count]) =>
        <span key={reason} className="rounded-lg border border-line p-2">{reasons[reason] || reason} · {count}</span>)}
    </div>
    <p>Отметок операторов — {data.marked}. Проверено администратором — {data.verified}. Для сравнения подходят {data.paired}.</p>
    {data.paired > 0 ? <div className="overflow-x-auto">
      <table className="w-full text-left">
        <thead><tr>{['Метод', 'Верно', 'Человек принят за робота', 'Робот принят за человека', 'Не определено', 'Покрытие', 'Точность'].map(label =>
          <th className="p-2" key={label}>{label}</th>)}</tr></thead>
        <tbody>{data.models.map(row => <tr key={row.model} className="border-t border-line">
          {[row.model, row.correct, row.missed_human, row.false_human, row.abstained, percent(row.coverage), percent(row.accuracy)].map((value, i) =>
            <td key={i} className="p-2">{value}</td>)}
        </tr>)}</tbody>
      </table>
    </div> : <p className="text-warn">В журнале откройте хронологию звонка с AMD 2.0, прослушайте запись и сохраните оценку администратора.</p>}
    <p className="text-muted">Оба метода сравниваются на одних и тех же звонках с проверкой «Человек» или «Робот». Покрытие показывает долю звонков с определённым ответом. Точность показывает долю верных оценок среди определённых.</p>
  </section>;
}
