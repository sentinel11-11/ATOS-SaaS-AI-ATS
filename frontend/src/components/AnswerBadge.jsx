import React from 'react';
import { ShadowBadge } from './AmdShadow';

const labels = { human: 'Вероятно человек', robot: 'Вероятно робот', unknown: 'Не определено', checking: 'Проверка AMD…', not_checked: 'Без проверки AMD' };
const reasons = {
  HUMAN: 'Пауза после короткого приветствия', LONGGREETING: 'Длинное приветствие',
  INITIALSILENCE: 'Начальное молчание; оно не доказывает ответ робота', MAXWORDS: 'Много речевых фрагментов',
  MAXWORDLENGTH: 'Длинный непрерывный речевой фрагмент', TOOLONG: 'Лимит времени анализа',
  NOAUDIODATA: 'Недостаточно аудио', NO_RESULT: 'Результат проверки отсутствует',
  APP_UNAVAILABLE: 'Модуль AMD недоступен', CHANNEL_HANGUP: 'Звонок завершён во время проверки',
};

export function amdReason(cause) { return reasons[(cause || 'NO_RESULT').split('-')[0]] || 'Результат AMD'; }

export default function AnswerBadge({ call, detail = false }) {
  const type = call.answer_type || 'not_checked';
  return <div className="text-[11px] mt-1">
    <span title={type === 'not_checked' ? 'Проверка не выполнялась; это не подтверждает ответ человека' : amdReason(call.amd_cause)}
      className={type === 'robot' ? 'text-warn' : type === 'human' ? 'text-ok' : 'text-dim'}>{labels[type] || labels.not_checked}</span>
    {!detail && <ShadowBadge call={call} />}
    {detail && type !== 'not_checked' && type !== 'checking' && <span className="block text-dim mt-1">{amdReason(call.amd_cause)}{call.amd_cause ? ` · ${call.amd_cause}` : ''}</span>}
  </div>;
}
