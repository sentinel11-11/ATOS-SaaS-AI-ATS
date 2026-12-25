import React from 'react';

const basic = [
  ['amd_initial_silence_ms','Начальная тишина, мс',2500,100,10000],
  ['amd_greeting_ms','Длина приветствия, мс',1500,100,10000],
  ['amd_after_greeting_silence_ms','Пауза после приветствия, мс',800,100,5000],
  ['amd_total_analysis_ms','Лимит проверки, мс',5000,500,10000],
];
const advanced = [
  ['amd_min_word_ms','Минимальный речевой фрагмент, мс',100,20,1000],
  ['amd_between_words_ms','Пауза между фрагментами, мс',50,10,1000],
  ['amd_max_words','Максимум речевых фрагментов',3,1,50],
  ['amd_silence_threshold','Порог тишины',256,1,32767],
  ['amd_max_word_ms','Максимальный речевой фрагмент, мс',5000,100,15000],
];

export default function AmdSettings({ value, onChange }) {
  const fields = (items) => <div className="grid sm:grid-cols-2 lg:grid-cols-4 gap-3">{items.map(([key,label,initial,min,max]) => <label key={key} className="text-xs text-muted flex flex-col gap-1">{label}<input type="number" min={min} max={max} step="1" value={value[key] ?? initial} disabled={!value.amd_enabled} onChange={(event) => onChange(key, event.target.value === '' ? '' : Number(event.target.value))} className="bg-[#0b1728] border border-line rounded-lg px-3 py-2 text-white disabled:opacity-50" /></label>)}</div>;
  return <div className="rounded-2xl border border-line2 p-4 flex flex-col gap-3">
    <h3 className="text-sm font-bold text-white">Определение ответа робота — Asterisk AMD</h3>
    <label className="text-xs text-white flex items-center gap-2"><input type="checkbox" checked={!!value.amd_enabled} onChange={(event) => onChange('amd_enabled', event.target.checked)} />Проверять ответ клиента через AMD</label>
    <p className="text-xs text-muted">После установки параллельного AMD-диалплана проверка идёт в фоне до {Number(value.amd_total_analysis_ms ?? 5000) / 1000} с, без ожидания перед разговором. Анализируется только голос клиента. Результат вероятностный; звонки не сбрасываются автоматически.</p>
    <label className="text-xs text-white flex items-center gap-2">
      <input type="checkbox" checked={!!value.amd2_enabled}
        disabled={!value.amd2_enabled && (!value.amd_enabled || value.record_calls === false)}
        onChange={event => onChange('amd2_enabled', event.target.checked)} />
      AMD 2.0 · сравнивать оценки после звонка
    </label>
    <p className="text-xs text-muted">Для звонков через браузер и обратных звонков на мобильный. Нужны запись звонков, Asterisk AMD, диалплан версии 8 и локальная служба анализа. Две временные дорожки удаляются после обработки. Результат не управляет звонками.</p>
    {value.amd2_enabled && (!value.amd_enabled || value.record_calls === false) && <p className="text-xs text-warn">Сбор приостановлен до включения AMD и записи.</p>}
    {fields(basic)}
    <details className="text-xs text-muted"><summary className="cursor-pointer">Расширенные параметры AMD</summary><div className="mt-3">{fields(advanced)}</div></details>
  </div>;
}
