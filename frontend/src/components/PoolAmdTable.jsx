import React, { useState } from 'react';

const n = (value) => Number(value || 0).toLocaleString('ru-RU');
const pct = (value) => value === null || value === undefined ? '—' : `${Number(value).toLocaleString('ru-RU')}%`;

export default function PoolAmdTable({ rows, minimum }) {
  const [sort, setSort] = useState('most_robots');
  const ordered = [...rows].sort((a, b) => {
    const eligibility = Number(!!b.amd_eligible) - Number(!!a.amd_eligible);
    if (eligibility) return eligibility;
    if (sort === 'coverage') return (b.amd_coverage || 0) - (a.amd_coverage || 0);
    const left = a.amd_robot_share;
    const right = b.amd_robot_share;
    if (left == null || right == null) return Number(left == null) - Number(right == null);
    return (sort === 'fewest_robots' ? left - right : right - left) || (b.amd_determined || 0) - (a.amd_determined || 0);
  });
  return <div className="space-y-4">
    <div className="flex justify-between gap-3 flex-wrap items-end">
      <p className="text-xs text-muted max-w-3xl">Доля роботов = «вероятно робот» / («вероятно робот» + «вероятно человек»). Неопределённые ответы и звонки без проверки показаны отдельно. Для сравнения нужно минимум {minimum} определённых ответов на номер.</p>
      <label className="text-xs text-muted flex flex-col gap-1">Сортировка ответов AMD<select aria-label="Сортировка ответов AMD" value={sort} onChange={(event) => setSort(event.target.value)} className="bg-[#0b1728] border border-line rounded-lg px-2 py-2 text-white"><option value="most_robots">Больше роботов</option><option value="fewest_robots">Меньше роботов</option><option value="coverage">Больше проверенных ответов</option></select></label>
    </div>
    <div className="overflow-x-auto"><table className="w-full text-left text-xs"><thead><tr className="border-b border-line text-muted">{['А-номер из пула','Ответы сети','Проверено AMD','Вероятно человек','Вероятно робот','Не определено','Без проверки / в процессе','Роботы среди определённых','Выборка'].map((label) => <th key={label} className="py-2 pr-3">{label}</th>)}</tr></thead><tbody>
      {ordered.map((row) => <tr key={row.id || row.number} className="border-b border-line/40"><td className="font-mono py-3 pr-3 text-white">{row.number}</td><td>{n(row.network_answers)}</td><td>{n(row.amd_checked)}<small className="block text-dim">{pct(row.amd_coverage)} ответов</small></td><td>{n(row.amd_humans)}</td><td className="text-warn">{n(row.amd_robots)}</td><td>{n(row.amd_unknown)}</td><td>{n(Math.max(0, (row.network_answers || 0) - (row.amd_checked || 0) - (row.amd_checking || 0)))} / {n(row.amd_checking)}</td><td>{pct(row.amd_robot_share)}<small className="block text-dim">{n(row.amd_robots)} / {n(row.amd_determined)}</small></td><td className={row.amd_eligible ? 'text-muted' : 'text-dim'}>{row.amd_eligible ? 'Можно сравнивать' : 'Мало данных'}</td></tr>)}
    </tbody></table></div>
    <p className="text-[11px] text-dim">Это один из признаков «нагрева», а не подтверждение блокировки номера. AMD оценивает речь и паузы и может ошибаться. Сравнивайте одинаковые периоды и похожие базы клиентов, учитывая охват проверки.</p>
  </div>;
}
