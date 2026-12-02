import React, { useEffect, useId, useRef, useState } from 'react';
import { ChevronDown, Download } from 'lucide-react';
import { openWithTicket } from '../api';

export default function ExportMenu({ path, query = '', disabled = false }) {
  const [open, setOpen] = useState(false);
  const root = useRef(null);
  const trigger = useRef(null);
  const menuId = useId();
  useEffect(() => {
    if (!open) return undefined;
    const close = (event) => { if (!root.current?.contains(event.target)) setOpen(false); };
    document.addEventListener('pointerdown', close);
    return () => document.removeEventListener('pointerdown', close);
  }, [open]);
  const focusItem = (index) => root.current?.querySelectorAll('[role="menuitem"]')[index]?.focus();
  const keys = (event) => {
    if (event.key === 'Escape') { setOpen(false); trigger.current?.focus(); }
    if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
      event.preventDefault();
      const items = [...root.current.querySelectorAll('[role="menuitem"]')];
      const index = items.indexOf(document.activeElement);
      focusItem((index + (event.key === 'ArrowDown' ? 1 : -1) + items.length) % items.length);
    }
    if (event.key === 'Tab') setOpen(false);
  };
  return <div ref={root} className="relative shrink-0" onKeyDown={keys}>
    <button ref={trigger} type="button" disabled={disabled} aria-haspopup="menu" aria-expanded={open && !disabled} aria-controls={menuId}
      onClick={() => setOpen((value) => !value)} onKeyDown={(event) => { if (['ArrowDown', 'ArrowUp'].includes(event.key)) { event.preventDefault(); event.stopPropagation(); setOpen(true); window.setTimeout(() => focusItem(event.key === 'ArrowDown' ? 0 : 1), 0); } }}
      className="px-3 py-2 rounded-xl bg-acc hover:bg-acc2 text-xs text-white disabled:opacity-40 flex items-center gap-1.5 whitespace-nowrap">
      <Download className="w-4 h-4" />Экспорт<ChevronDown className="w-3.5 h-3.5" />
    </button>
    {open && !disabled && <div id={menuId} role="menu" aria-label="Формат выгрузки" className="absolute right-0 top-full mt-2 min-w-40 rounded-xl bg-[#142239] border border-line shadow-xl p-1 z-30">
      {[['csv', 'CSV'], ['xlsx', 'Excel (.xlsx)']].map(([format, label]) => <button key={format} type="button" role="menuitem"
        onClick={() => { openWithTicket(`${path}.${format}${query ? `?${query}` : ''}`); setOpen(false); trigger.current?.focus(); }}
        className="block w-full text-left px-3 py-2 rounded-lg text-xs text-white hover:bg-line focus:bg-line">{label}</button>)}
    </div>}
  </div>;
}
