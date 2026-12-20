import React from 'react';
import { Menu, Radio } from 'lucide-react';
import { NAV_ITEMS } from './Sidebar';

export default function Topbar({ user, opStatus, onStatusChange, activeCallsCount, activeTab, onOpenMenu }) {
  const name = user?.name || user?.login || 'Пользователь';
  return <header className="rn-top">
    <button type="button" onClick={onOpenMenu} aria-label="Открыть меню"><Menu size={21} /></button>
    <strong>{NAV_ITEMS.find(item => item.id === activeTab)?.label || 'Обзор'}</strong>
    <div className="rn-live" aria-label={`Активных вызовов: ${activeCallsCount}`}><Radio size={17} /><span>Активных вызовов</span><b aria-live="polite">{activeCallsCount}</b></div>
    {user?.role === 'operator' && <div className="rn-status" aria-label="Мой статус">
      <button type="button" aria-pressed={opStatus === 'free'} onClick={() => onStatusChange?.('free')}>Свободен</button>
      <button type="button" aria-pressed={opStatus === 'break'} onClick={() => onStatusChange?.('break')}>Перерыв</button>
    </div>}
    <div className="rn-user"><b aria-hidden="true">{name[0]?.toUpperCase()}</b><span title={name}>{name}<small>{user?.role === 'admin' ? 'Администратор' : 'Оператор'}</small></span></div>
  </header>;
}
