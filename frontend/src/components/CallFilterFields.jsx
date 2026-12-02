import React from 'react';

export const initialCallFilters = { direction: '', result: '', operator_id: '', pool_number: '', number: '', status: '', recording_state: '' };

export function callFilterParams(filters) {
  const params = new URLSearchParams();
  Object.entries(filters).forEach(([key, value]) => {
    if (value !== '' && value !== null && value !== undefined && value !== false) params.set(key, String(value));
  });
  return params;
}

export default function CallFilterFields({ value, onChange, options = {}, technical = false, customer = true }) {
  const set = (key) => (event) => onChange((current) => ({ ...current, [key]: event.target.value }));
  const style = 'bg-[#0b1728] border border-line rounded-lg px-2.5 py-2 text-xs text-white';
  const label = 'text-[11px] text-muted flex flex-col gap-1';
  return <>
    <label className={label}>Направление<select aria-label="Направление" className={style} value={value.direction} onChange={set('direction')}><option value="">Все направления</option><option value="out">Исходящие</option><option value="in">Входящие</option><option value="missed">Пропущенные входящие</option><option value="internal">Внутренние</option></select></label>
    <label className={label}>Результат<select aria-label="Результат" className={style} value={value.result} onChange={set('result')}><option value="">Все результаты</option><option value="reached">Дозвон — ответ сети</option><option value="not_reached">Не дозвон</option><option value="unknown">Ожидание / неизвестно</option></select></label>
    <label className={label}>Оператор<select aria-label="Оператор" className={style} value={value.operator_id} onChange={set('operator_id')}><option value="">Все операторы</option>{(options.operators || []).map((operator) => <option key={operator.id} value={operator.id}>{operator.name}</option>)}</select></label>
    <label className={label}>Номер из пула<select aria-label="Номер из пула" className={style} value={value.pool_number} onChange={set('pool_number')}><option value="">Все номера пула</option>{(options.numbers || []).map((item) => <option key={item.id} value={item.phone}>{item.phone}{item.label ? ` · ${item.label}` : ''}</option>)}</select></label>
    {customer && <label className={label}>Телефон клиента<input className={style} value={value.number} onChange={set('number')} placeholder="Номер или часть номера" /></label>}
    {technical && <label className={label}>Технический статус<select aria-label="Технический статус" className={style} value={value.status} onChange={set('status')}><option value="">Все статусы</option>{[['prepared','Подготовлен'],['dispatching','Отправляется'],['accepted','Принят провайдером'],['answered','Отвечен'],['completed','Завершён'],['failed','Ошибка'],['unknown','Требует сверки'],['busy','Занято'],['no_answer','Нет ответа']].map(([key,title]) => <option key={key} value={key}>{title}</option>)}</select></label>}
    {technical && <label className={label}>Запись<select aria-label="Запись" className={style} value={value.recording_state} onChange={set('recording_state')}><option value="">Все вызовы</option><option value="available">С записью</option><option value="missing">Без записи</option></select></label>}
  </>;
}
