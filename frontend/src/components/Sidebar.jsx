import React, { useEffect, useRef, useState } from 'react';
import { LayoutDashboard, PlayCircle, Inbox, PhoneCall, Headphones, BarChart3, Settings, LogOut, X } from 'lucide-react';
import logo from '../assets/rats-logo.svg?no-inline';

export const NAV_ITEMS = [
  { id: 'dashboard', label: 'Обзор', icon: LayoutDashboard },
  { id: 'campaigns', label: 'Кампании', icon: PlayCircle },
  { id: 'journal', label: 'Журнал звонков', icon: Inbox },
  { id: 'numbers', label: 'Пул номеров', icon: PhoneCall },
  { id: 'acd', label: 'Операторы / ACD', icon: Headphones },
  { id: 'reports', label: 'Отчёты', icon: BarChart3, adminOnly: true },
  { id: 'settings', label: 'Настройки', icon: Settings, adminOnly: true },
];

export default function Sidebar({ activeTab, setActiveTab, user, onLogout, menuOpen, onCloseMenu }) {
  const menu = useRef(null);
  const [railDismissed, setRailDismissed] = useState(false);
  useEffect(() => {
    const element = menu.current;
    if (menuOpen && !element.open) element.showModal();
    if (!menuOpen && element.open) element.close();
    if (!menuOpen) return undefined;
    const previous = document.body.style.overflow;
    document.body.style.overflow = 'hidden';
    return () => { document.body.style.overflow = previous; };
  }, [menuOpen]);
  const navigate = (id) => { setActiveTab(id); setRailDismissed(true); onCloseMenu?.(); };
  const panel = (drawer) => <div className="rn-panel">
    <div className="rn-brand"><img src={logo} alt="RATS ATS" /><span>RATS <em>ATS</em></span>{drawer && <button aria-label="Закрыть меню" onClick={onCloseMenu}><X size={20} /></button>}</div>
    <nav aria-label="Разделы">{NAV_ITEMS.filter(item => !item.adminOnly || user?.role === 'admin').map(({ id, label, icon: Icon }) =>
      <button key={id} type="button" data-tab={id} aria-label={label} aria-current={activeTab === id ? 'page' : undefined} onClick={() => navigate(id)}><Icon size={20} /><span>{label}</span></button>)}</nav>
    <button className="rn-exit" type="button" onClick={onLogout} aria-label="Выйти из системы"><LogOut size={20} /><span>Выйти из системы</span></button>
  </div>;
  return <aside className="rn-side">
    <div className={`rn-rail${railDismissed ? ' is-dismissed' : ''}`} onMouseLeave={() => setRailDismissed(false)}>{panel(false)}</div>
    <dialog ref={menu} id="rn-menu" aria-label="Меню АТС" onCancel={onCloseMenu} onClose={onCloseMenu} onClick={event => { if (event.target === menu.current) onCloseMenu?.(); }}>{panel(true)}</dialog>
  </aside>;
}
